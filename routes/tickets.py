"""
Rotas de Tickets (pedidos para o sistema).

  /tickets                          a fila e as abas Novos, Encerrados, Meus
  /tickets/novo                     abrir um pedido
  /tickets/<id>                     o pedido e a linha do tempo
  /tickets/<id>/editar              editar (admin, ou quem pediu antes da triagem)
  /tickets/<id>/excluir             excluir (idem)
  /tickets/<id>/comentarios         comentar
  /tickets/<id>/status              mudar o status (admin)
  /tickets/<id>/mover               subir ou descer na fila (admin)
  /tickets/anexos                   enviar um anexo (pelo formulário, via fetch)
  /tickets/anexos/<id>              abrir um anexo (link temporário do storage)
  /tickets/anexos/<id>/excluir      tirar um anexo ainda não salvo
"""

from flask import jsonify, redirect, render_template, request, url_for

from routes.permissions import current_user_id, is_admin
from services.screen_map import (
    MAX_NOTE_LENGTH,
    OTHER,
    OTHER_LABEL,
    top_menus,
    tree_for_js,
)
from services.ticket_attachment_service import (
    ACCEPT,
    MAX_ATTACHMENTS,
    MAX_FILE_BYTES,
    attachment_url,
    delete_pending,
    get_attachment,
    human_size,
    list_attachments,
    list_pending,
    save_upload,
    validate_upload,
)
from services.ticket_service import (
    DEFAULT_TAB,
    KINDS,
    STATUSES,
    TABS,
    URGENCIES,
    add_comment,
    can_edit,
    change_status,
    count_by_tab,
    create_ticket,
    delete_ticket,
    get_ticket,
    list_comments,
    list_tickets,
    move_in_queue,
    read_comment,
    read_ticket_form,
    update_ticket,
    validate_ticket,
)


def _blank_form():
    return {
        "title": "", "description": "", "kind": "", "urgency": "media",
        "screen_key": "", "screen_note": "",
    }


def _attachment_json(attachment):
    """O que o formulário e a tela do pedido precisam de cada anexo."""
    return {
        "id": attachment["id"],
        "name": attachment["file_name"],
        "size": human_size(attachment["size_bytes"]),
        "is_image": attachment["is_image"],
        "url": url_for("abrir_anexo_ticket", attachment_id=attachment["id"]),
    }


def _form_attachments(data, ticket=None):
    """
    Anexos para reexibir o formulário depois de um erro, na ordem em
    que estavam: os que já eram do pedido e os pendentes desta pessoa.
    """
    ids = data.get("attachment_ids", [])

    if not ids:
        return []

    known = {a["id"]: a for a in list_pending(ids, current_user_id())}

    if ticket:
        known.update({a["id"]: a for a in list_attachments(ticket["id"])})

    return [known[item] for item in ids if item in known]


def _render_form(form, ticket=None, error=None, status=200, attachments=()):
    return render_template(
        "ticket_form.html",
        active_page="tickets",
        form=form,
        ticket=ticket,
        is_edit=ticket is not None,
        kinds=KINDS,
        urgencies=URGENCIES,
        error=error,
        screen_tree=tree_for_js(),
        screen_other=OTHER,
        screen_other_label=OTHER_LABEL,
        screen_note_max=MAX_NOTE_LENGTH,
        attachments=[_attachment_json(a) for a in attachments],
        attachment_accept=ACCEPT,
        attachment_max=MAX_ATTACHMENTS,
        attachment_max_mb=MAX_FILE_BYTES // (1024 * 1024),
    ), status


def register_ticket_routes(app, login_required):

    def _ticket_or_redirect(ticket_id):
        ticket = get_ticket(ticket_id)

        if not ticket:
            return None, redirect(
                url_for("tickets", message="Pedido não encontrado.")
            )

        return ticket, None

    def _back_to(ticket_id, message):
        return redirect(url_for("ver_ticket", ticket_id=ticket_id, message=message))

    @app.route("/tickets")
    @login_required
    def tickets():
        tab = request.args.get("aba", DEFAULT_TAB)

        if tab not in TABS:
            tab = DEFAULT_TAB

        menus = top_menus()
        menu = request.args.get("menu", "").strip()

        if menu not in dict(menus):
            menu = ""

        error = None

        try:
            items = list_tickets(tab, current_user_id(), menu or None)
            counts = count_by_tab(current_user_id(), menu or None)
        except Exception as exc:
            print(f"ERRO AO CARREGAR TICKETS: {exc}")
            items = []
            counts = dict.fromkeys(TABS, 0)
            error = "Não foi possível carregar os pedidos. Tente novamente."

        return render_template(
            "tickets.html",
            active_page="tickets",
            tab=tab,
            tabs=TABS,
            kinds=KINDS,
            tickets=items,
            counts=counts,
            menus=menus,
            menu=menu,
            is_admin=is_admin(),
            message=request.args.get("message"),
            error=error,
        )

    @app.route("/tickets/novo", methods=["GET", "POST"])
    @login_required
    def novo_ticket():
        if request.method == "GET":
            form = _blank_form()

            if request.args.get("tipo") in KINDS:
                form["kind"] = request.args["tipo"]

            return _render_form(form)

        data = read_ticket_form(request.form)
        error = validate_ticket(data)

        if error:
            return _render_form(
                data, error=error, status=400,
                attachments=_form_attachments(data),
            )

        ticket_id = create_ticket(data, current_user_id())

        return _back_to(
            ticket_id, "Pedido enviado. Você acompanha o andamento por aqui."
        )

    @app.route("/tickets/<uuid:ticket_id>")
    @login_required
    def ver_ticket(ticket_id):
        ticket, response = _ticket_or_redirect(ticket_id)

        if response:
            return response

        return render_template(
            "ticket_detail.html",
            active_page="tickets",
            ticket=ticket,
            comments=list_comments(ticket["id"]),
            attachments=[
                _attachment_json(a) for a in list_attachments(ticket["id"])
            ],
            statuses=STATUSES,
            is_admin=is_admin(),
            can_edit=can_edit(ticket, current_user_id(), is_admin()),
            message=request.args.get("message"),
            error=request.args.get("error"),
        )

    @app.route("/tickets/<uuid:ticket_id>/editar", methods=["GET", "POST"])
    @login_required
    def editar_ticket(ticket_id):
        ticket, response = _ticket_or_redirect(ticket_id)

        if response:
            return response

        if not can_edit(ticket, current_user_id(), is_admin()):
            return _back_to(
                ticket["id"],
                "Este pedido já entrou na triagem e não pode mais ser editado. "
                "Deixe um comentário.",
            )

        if request.method == "GET":
            return _render_form(
                ticket, ticket=ticket,
                attachments=list_attachments(ticket["id"]),
            )

        data = read_ticket_form(request.form)
        error = validate_ticket(data)

        if error:
            return _render_form(
                data, ticket=ticket, error=error, status=400,
                attachments=_form_attachments(data, ticket),
            )

        update_ticket(ticket["id"], data, current_user_id())

        return _back_to(ticket["id"], "Pedido atualizado.")

    @app.route("/tickets/<uuid:ticket_id>/excluir", methods=["POST"])
    @login_required
    def excluir_ticket(ticket_id):
        ticket, response = _ticket_or_redirect(ticket_id)

        if response:
            return response

        if not can_edit(ticket, current_user_id(), is_admin()):
            return _back_to(ticket["id"], "Você não pode excluir este pedido.")

        delete_ticket(ticket["id"])

        return redirect(url_for("tickets", message="Pedido excluído."))

    @app.route("/tickets/<uuid:ticket_id>/comentarios", methods=["POST"])
    @login_required
    def comentar_ticket(ticket_id):
        ticket, response = _ticket_or_redirect(ticket_id)

        if response:
            return response

        body = read_comment(request.form)

        if not body:
            return redirect(url_for(
                "ver_ticket", ticket_id=ticket["id"],
                error="Escreva o comentário antes de enviar.",
            ))

        add_comment(ticket["id"], current_user_id(), body)

        return redirect(
            url_for("ver_ticket", ticket_id=ticket["id"]) + "#comentarios"
        )

    @app.route("/tickets/<uuid:ticket_id>/status", methods=["POST"])
    @login_required
    def status_ticket(ticket_id):
        ticket, response = _ticket_or_redirect(ticket_id)

        if response:
            return response

        if not is_admin():
            return _back_to(
                ticket["id"], "Só o administrador muda o status dos pedidos."
            )

        new_status = request.form.get("status", "")

        if new_status not in STATUSES:
            return _back_to(ticket["id"], "Status inválido.")

        if new_status == ticket["status"]:
            return _back_to(ticket["id"], "O pedido já está com esse status.")

        change_status(
            ticket, new_status, current_user_id(), read_comment(request.form)
        )

        return _back_to(
            ticket["id"],
            f"Status alterado para “{STATUSES[new_status]['label']}”.",
        )

    @app.route("/tickets/<uuid:ticket_id>/mover", methods=["POST"])
    @login_required
    def mover_ticket(ticket_id):
        if not is_admin():
            return redirect(url_for(
                "tickets", message="Só o administrador ordena a fila."
            ))

        direction = request.form.get("direcao")

        if direction in ("up", "down"):
            move_in_queue(ticket_id, direction)

        return redirect(url_for("tickets", aba="fila") + f"#ticket-{ticket_id}")

    # ========================================================
    # ANEXOS
    # ========================================================

    @app.route("/tickets/anexos", methods=["POST"])
    @login_required
    def enviar_anexo_ticket():
        """Um arquivo por vez, assim que entra no formulário."""
        if request.headers.get("X-Requested-With") != "fetch":
            return jsonify({"ok": False, "error": "Forbidden"}), 403

        file = request.files.get("file")

        if not file:
            return jsonify({"ok": False, "error": "Nenhum arquivo enviado."}), 400

        # Um byte a mais para saber se passou do limite sem ler tudo.
        data = file.read(MAX_FILE_BYTES + 1)
        content_type, name, error = validate_upload(data, file.filename)

        if error:
            return jsonify({"ok": False, "error": error}), 400

        try:
            attachment = save_upload(data, content_type, name, current_user_id())
        except Exception as exc:
            print(f"ERRO AO ENVIAR ANEXO DE TICKET: {exc}")
            return jsonify({
                "ok": False,
                "error": "Não foi possível enviar o arquivo. Tente de novo.",
            }), 500

        return jsonify({"ok": True, "attachment": _attachment_json(attachment)})

    @app.route("/tickets/anexos/<uuid:attachment_id>")
    @login_required
    def abrir_anexo_ticket(attachment_id):
        attachment = get_attachment(attachment_id)

        # Pendente: só quem enviou enxerga, até o pedido ser salvo.
        if not attachment or (
            attachment["ticket_id"] is None
            and attachment["uploaded_by"] != current_user_id()
        ):
            return "Anexo não encontrado.", 404

        try:
            target = attachment_url(attachment)
        except Exception as exc:
            print(f"ERRO AO ABRIR ANEXO DE TICKET: {exc}")
            return "Não foi possível abrir o anexo agora.", 502

        response = redirect(target)
        # O link do storage vale 10 minutos: o navegador pode reusar
        # este redirecionamento por um pouco menos que isso.
        response.headers["Cache-Control"] = "private, max-age=300"
        return response

    @app.route("/tickets/anexos/<uuid:attachment_id>/excluir", methods=["POST"])
    @login_required
    def excluir_anexo_ticket(attachment_id):
        """Tira um anexo pendente (os já salvos saem ao salvar o pedido)."""
        if request.headers.get("X-Requested-With") != "fetch":
            return jsonify({"ok": False, "error": "Forbidden"}), 403

        delete_pending(attachment_id, current_user_id())

        return jsonify({"ok": True})
