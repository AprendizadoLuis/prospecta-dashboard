"""
Rotas de Tarefas.

As regras e o acesso ao banco ficam em services/task_service.py.
"""

import os
import re
from datetime import date, datetime, timedelta
from urllib.parse import parse_qsl, urlencode, urlsplit

from flask import jsonify, redirect, render_template, request, url_for

from routes.permissions import (
    can_edit_directly,
    can_manage_team,
    current_role,
    current_user_id,
    is_admin,
)
from services import change_request_service as cr
from services import flow_service as fs
from services import task_timer_service as timer
from services.auth_service import get_db_connection
from services.client_service import get_client, list_clients
from services.optimization_log_service import task_has_log
from services.product_service import list_client_products, list_products
from services.rich_text import (
    clean_description,
    linkify,
    plain_text,
    render_description,
)
from services.task_image_service import (
    get_image_path,
    image_url,
    save_image,
    validate_image,
)
from services.ticket_attachment_service import MAX_FILE_BYTES
from services.task_dates import stage_path
from services.subtask_service import (
    MAX_SUBTASK_TITLE_LENGTH,
    MAX_SUBTASKS,
    add_subtasks,
    clean_subtask_title,
    delete_subtask,
    list_subtasks,
    rename_subtask,
    set_subtask_done,
    split_subtask_titles,
    subtask_counts,
)
from services.recurrence_service import (
    FREQUENCIES,
    create_recurrence,
    delete_recurrence,
    get_recurrence,
    list_projected_occurrences,
    list_recurrence_stages,
    list_recurrences,
    set_recurrence_active,
    update_recurrence,
    validate_recurrence_data,
)
from services.task_service import (
    APP_TZ,
    AWAITING_APPROVAL,
    NOT_DONE,
    BLOCK_REASONS,
    ESTIMATE_SHORTCUTS,
    MAX_BLOCK_NOTE_LENGTH,
    MAX_COMMENT_LENGTH,
    MAX_REJECTION_LENGTH,
    MAX_TITLE_LENGTH,
    MAX_UNPLANNED_NOTE_LENGTH,
    TASK_PLANNING,
    TASK_PRIORITIES,
    TASK_STATUS_LABELS,
    TASK_STATUSES,
    TASK_TYPES,
    UNPLANNED_REASONS,
    add_task_comment,
    archive_completed_tasks,
    can_approve,
    change_task_assignees,
    change_task_block,
    change_task_due,
    change_task_estimate,
    duplicate_task,
    renew_task,
    MAX_RENEW_REASON_LENGTH,
    format_hours,
    change_task_priority,
    change_not_done,
    change_task_status,
    change_task_title,
    clean_approval,
    clean_assignees,
    clean_block,
    clean_comment,
    create_task,
    delete_task,
    delete_task_comment,
    due_alert,
    get_task,
    get_task_comment,
    group_tasks_by_client,
    group_tasks_by_due,
    group_tasks_by_status,
    is_uuid,
    list_awaiting_approval,
    list_task_timeline,
    load_task_list,
    parse_due_date,
    parse_estimated_hours,
    reject_task,
    resolve_status,
    update_task,
    validate_approval,
    validate_block,
    validate_task_data,
    validate_title,
)
from services.user_service import get_active_user, list_active_users


# Parâmetros que valem só para uma exibição (avisos) e não fazem parte
# do estado da lista; os demais (filtros, período, busca, visão) voltam.
_ONE_TIME_PARAMS = {"message", "log_task", "comment_message", "next", "nova"}


# Aba "Tarefas" do cliente (ticket #6): também é uma tela de Tarefas.
_CLIENT_TASKS_PATH = re.compile(r"/clientes/[0-9a-fA-F-]{36}/tarefas")


def _return_target():
    """
    Para onde voltar depois de uma ação: o `next` enviado pela tela (a
    lista com os filtros na URL), se for uma página de Tarefas do
    próprio app. Sem os avisos da exibição anterior. None se não vier.
    """
    target = (
        request.form.get("next") or request.args.get("next") or ""
    ).strip()
    base = url_for("tarefas")
    parts = urlsplit(target)

    if (
        parts.scheme
        or parts.netloc
        or "\\" in target
        or not (
            parts.path == base
            or parts.path.startswith(base + "/")
            or _CLIENT_TASKS_PATH.fullmatch(parts.path)
            # Tarefa aberta a partir do Social media volta para a peça.
            or parts.path == "/social"
            or parts.path.startswith("/social/")
        )
    ):
        return None

    query = [
        (key, value)
        for key, value in parse_qsl(parts.query, keep_blank_values=False)
        if key not in _ONE_TIME_PARAMS
    ]

    return parts.path + (f"?{urlencode(query)}" if query else "")


def _back_url(endpoint="tarefas"):
    """Endereço do "Voltar": a tela de onde a pessoa veio, com os filtros."""
    return _return_target() or url_for(endpoint)


def _back_to_list(message=None, endpoint="tarefas", **params):
    """
    Redirect pós-ação que preserva o estado da tela de origem (filtros,
    período, busca, visão), acrescentando o aviso e `params`.
    """
    target = _back_url(endpoint)
    extra = {"message": message, **params}
    extra = {key: value for key, value in extra.items() if value is not None}

    if not extra:
        return redirect(target)

    separator = "&" if "?" in target else "?"

    return redirect(f"{target}{separator}{urlencode(extra)}")


def _task_options():
    """Listas usadas pelos formulários e filtros."""
    return {
        "task_statuses": TASK_STATUSES,
        "task_status_labels": TASK_STATUS_LABELS,
        "task_types": TASK_TYPES,
        "task_priorities": TASK_PRIORITIES,
        "estimate_shortcuts": ESTIMATE_SHORTCUTS,
        "task_planning": TASK_PLANNING,
        "unplanned_reasons": UNPLANNED_REASONS,
        "max_unplanned_note_length": MAX_UNPLANNED_NOTE_LENGTH,
        "frequencies": FREQUENCIES,
        "max_rejection_length": MAX_REJECTION_LENGTH,
        "block_reasons": BLOCK_REASONS,
        "max_block_note_length": MAX_BLOCK_NOTE_LENGTH,
        "max_title_length": MAX_TITLE_LENGTH,
        "max_subtask_title_length": MAX_SUBTASK_TITLE_LENGTH,
    }


def _subtask_clients(clients):
    """Clientes que a checklist oferece em "Uma por cliente" (task_subtasks.js)."""
    return [
        {
            "id": client["id"],
            "name": client["name"],
            "avatar_url": client.get("avatar_url"),
        }
        for client in clients
    ]


def _client_subtasks(task, client_ids):
    """
    [(nome do cliente, id)] para "Uma por cliente": só clientes que
    existem e que ainda não têm item nesta checklist, na ordem escolhida.
    """
    taken = {item["client_id"] for item in task["subtasks"]}
    wanted = []

    for client_id in client_ids:
        if client_id not in taken and client_id not in wanted:
            wanted.append(client_id)

    if not wanted:
        return []

    names = {client["id"]: client["name"] for client in list_clients()}

    return [
        (names[client_id], client_id)
        for client_id in wanted
        if client_id in names
    ]


def _change_subtasks(task, action, actor_id):
    """Aplica a mudança pedida na checklist. Retorna a mensagem de erro ou None."""
    existing = {item["id"] for item in task["subtasks"]}

    if action in ("add", "add_clients"):
        if action == "add":
            titles, error = split_subtask_titles(request.form.get("title"))

            if error:
                return error

            items = [(title, None) for title in titles]
        else:
            items = _client_subtasks(task, request.form.getlist("client_ids"))

            if not items:
                return "Escolha pelo menos um cliente que ainda não está na lista."

        if len(existing) + len(items) > MAX_SUBTASKS:
            return f"Uma tarefa aceita até {MAX_SUBTASKS} subtarefas."

        add_subtasks(task["id"], items, actor_id)
        return None

    subtask_id = request.form.get("subtask_id", "").strip()

    if subtask_id not in existing:
        return "Essa subtarefa não existe mais. A lista foi atualizada."

    if action in ("done", "undone"):
        set_subtask_done(task["id"], subtask_id, action == "done", actor_id)
    elif action == "rename":
        title = clean_subtask_title(request.form.get("title"))

        if not title:
            return (
                "Escreva a subtarefa (até "
                f"{MAX_SUBTASK_TITLE_LENGTH} caracteres)."
            )

        rename_subtask(task["id"], subtask_id, title)
    elif action == "delete":
        delete_subtask(task["id"], subtask_id)
    else:
        return "Ação inválida."

    return None


def _get_task_form_data(default_status="pending", principal=None):
    """
    Dados do formulário. As pessoas vêm em assignee_ids (várias); a
    principal é `principal` se continuar marcada (na edição, a atual) ou
    quem está criando; senão, a primeira marcada.
    """
    ids = request.form.getlist("assignee_ids") or [
        request.form.get("assigned_to", "")
    ]
    assigned_to, assignees = clean_assignees(
        ids, principal or current_user_id()
    )

    return {
        "title": request.form.get("title", "").strip(),
        # Rich text do editor (limpo pelo nh3) ou texto simples.
        "description": clean_description(request.form.get("description")),
        "client_id": request.form.get("client_id", "").strip(),
        "assigned_to": assigned_to or "",
        "assignee_ids": assignees,
        "task_type": request.form.get("task_type", "").strip(),
        "priority": request.form.get("priority", "medium"),
        "status": request.form.get("status", default_status),
        "estimated_hours": parse_estimated_hours(
            request.form.get("estimated_hours")
        ),
        "due_date": parse_due_date(
            request.form.get("due_date", "").strip()
        ),
        "planning": request.form.get("planning", "").strip() or None,
        "unplanned_reason": (
            request.form.get("unplanned_reason", "").strip() or None
        ),
        "unplanned_note": (
            request.form.get("unplanned_note", "").strip() or None
        ),
        # Vazio: tarefa única. weekly, biweekly ou monthly: recorrente.
        "frequency": request.form.get("frequency", "").strip() or None,
        "requires_approval": request.form.get("requires_approval") == "1",
        "approver_id": request.form.get("approver_id", "").strip() or None,
        "product_id": request.form.get("product_id", "").strip() or None,
        "blocked_reason": request.form.get("blocked_reason", "").strip() or None,
        "blocked_note": request.form.get("blocked_note", "").strip() or None,
        "drive_url": (request.form.get("drive_url") or "").strip()[:1000] or None,
        "client_followup": request.form.get("client_followup") == "1",
    }


def _product_error(data, products, current_product_id=None):
    """
    O produto é opcional; se vier, precisa ser um produto ativo (ou o
    que a tarefa já tinha, mesmo que tenha sido desativado depois).
    """
    product_id = data.get("product_id")

    if not product_id or product_id == current_product_id:
        return None

    if product_id not in {product["id"] for product in products}:
        return "Produto inválido."

    return None


def _product_data(clients, products, by_client=None):
    """
    Dados que static/js/task_product.js usa para montar o campo Produto
    e já marcar o padrão: o tipo de usuário de quem está criando, os
    produtos de cada cliente e quem é o responsável por eles.
    """
    if by_client is None:
        by_client = list_client_products()

    user = get_active_user(current_user_id()) or {}

    return {
        "user": {"id": current_user_id(), "role": user.get("role")},
        "products": [
            {
                "id": product["id"],
                "name": product["name"],
                "default_role": product["default_role"],
            }
            for product in products
        ],
        "clients": {
            client["id"]: {
                "manager": client["responsible_user_id"],
                "products": {
                    item["id"]: item["responsible_user_id"]
                    for item in by_client.get(client["id"], [])
                },
            }
            for client in clients
        },
    }


def _client_people(clients, by_client):
    """
    {client_id: " id id "}: gestor e responsáveis pelos produtos. O
    filtro "Responsável pela conta" usa para limitar a lista de clientes.
    """
    people = {}

    for client in clients:
        ids = {client["responsible_user_id"]} | {
            item["responsible_user_id"] for item in by_client.get(client["id"], [])
        }
        people[client["id"]] = " " + " ".join(sorted(i for i in ids if i)) + " "

    return people


def _can_change_assignees(task):
    """
    Quem mexe nas pessoas de uma tarefa (ou recorrência): admin,
    coordenador, quem criou e quem já está nela (para chamar alguém
    que vai fazer junto).
    """
    user_id = current_user_id()

    return (
        can_manage_team()
        or task.get("created_by") == user_id
        or user_id in task.get("assignee_ids", [])
    )


def _assignees_error(data, keep=()):
    """
    Toda pessoa da tarefa precisa ser um usuário ativo. `keep`: quem já
    estava na tarefa continua valendo, mesmo que tenha sido desativado.
    """
    active = {user["id"] for user in list_active_users()} | set(keep)

    if not data["assignee_ids"] or not set(data["assignee_ids"]) <= active:
        return "Responsável inválido."

    return None


def _approval_error(data):
    """Valida a aprovação (já com clean_approval) e o aprovador no banco."""
    error = validate_approval(data)

    if not error and data["requires_approval"]:
        if not get_active_user(data["approver_id"]):
            error = "Aprovador inválido."

    return error


def _can_change_approval(task):
    """
    Quem pode mexer na aprovação de uma tarefa (ou recorrência) que já
    existe.

    Se ela já precisa de aprovação, só o aprovador ou um admin tiram a
    trava ou trocam o aprovador; senão, bastaria desmarcar a caixa para
    concluir sem aprovação. Para ligar a aprovação: admin, coordenador
    e quem criou.
    """
    if task.get("requires_approval"):
        return is_admin() or task.get("approver_id") == current_user_id()

    return can_manage_team() or task.get("created_by") == current_user_id()


def _approval_message(task, status, default):
    if status == AWAITING_APPROVAL:
        name = task.get("approver_name")
        return (
            f"Tarefa enviada para aprovação de {name}."
            if name
            else "Tarefa enviada para aprovação."
        )

    return default


def _can_view_task(task):
    """
    Neste momento todos os usuários autenticados
    podem visualizar qualquer tarefa.
    """
    return bool(task)


def _can_manage_task(task):
    """
    Neste momento todos os usuários autenticados
    podem editar, concluir, alterar status e excluir
    qualquer tarefa.
    """
    return bool(task)


def _log_task_id(task):
    """
    Id da tarefa quando ela merece a pergunta "Registrar no log de
    otimizações?": é de otimização e ainda não tem registro.
    """
    if task["task_type"] != "optimization":
        return None

    try:
        return None if task_has_log(task["id"]) else task["id"]
    except Exception as exc:
        print(f"ERRO AO CONSULTAR O LOG DE OTIMIZAÇÕES: {exc}")
        return None


def _after_completing(task, message):
    """
    Volta para a lista depois de concluir uma tarefa. Se for uma tarefa
    de otimização ainda sem registro, a lista pergunta se a pessoa quer
    registrar a mudança no log de otimizações.
    """
    return _back_to_list(message, log_task=_log_task_id(task))


def _wants_json():
    """A lista muda o status pelo navegador, sem recarregar a página."""
    return request.headers.get("X-Requested-With") == "fetch"


def _status_json(task, status, changed):
    """Resposta da mudança de status feita pela própria lista."""
    log_prompt = None

    if changed and status in ("completed", AWAITING_APPROVAL):
        log_task = _log_task_id(task)

        if log_task:
            log_prompt = {
                "title": task["title"],
                "client_name": task["client_name"],
                "url": url_for(
                    "cliente_log",
                    client_id=task["client_id"],
                    tarefa=log_task,
                ),
            }

    # Reabrir uma tarefa vencida devolve o aviso de atraso.
    alert, alert_text = due_alert(
        status, task["due_date"], datetime.now(APP_TZ)
    )

    return jsonify({
        "ok": True,
        "status": status,
        "status_label": TASK_STATUS_LABELS[status],
        "message": (
            _approval_message(task, status, None) if changed else None
        ),
        "due_alert": alert,
        "due_alert_text": alert_text,
        "log_prompt": log_prompt,
    })


# ============================================================
# FLUXO (boards e etapas: services/flow_service.py)
# ============================================================

def _boards_for_js(boards):
    """O que o planejador de etapas (task_stage_planner.js) precisa."""
    return [
        {
            "id": board["id"],
            "name": board["name"],
            "product_id": board["product_id"],
            "is_default": board["is_default"],
            "stages": [
                {
                    "id": stage["id"],
                    "name": stage["name"],
                    "kind": stage["kind"],
                    "optional": stage["optional"],
                    "default_days": stage["default_days"],
                }
                for stage in board["stages"]
            ],
        }
        for board in boards
        if not board["is_archived"]
    ]


def _read_flow_plan(boards):
    """(board, plano, erro) do formulário de nova tarefa."""
    board = fs.get_board(request.form.get("board_id", "").strip(), boards)

    if not board or board["is_archived"]:
        return None, None, "Escolha o board da tarefa."

    plan = fs.read_plan(request.form, board)
    error = fs.validate_plan(plan)

    if not error:
        active = {str(user["id"]) for user in list_active_users()}

        for stage in plan:
            if (
                stage["include"]
                and stage["kind"] != "final"
                and stage["responsible_id"] not in active
            ):
                error = f"Responsável inválido na etapa {stage['name']}."
                break

    return board, plan, error


def _apply_plan(data, board, plan):
    """Campos da tarefa que vêm do plano: a primeira etapa manda."""
    first = next(
        stage for stage in plan
        if stage["include"] and stage["kind"] != "final"
    )
    first_day = date.fromisoformat(first["planned_date"])

    data.update({
        "board_id": board["id"],
        "assigned_to": first["responsible_id"],
        "assignee_ids": [first["responsible_id"]],
        "due_date": fs.stage_due_datetime(first_day),
        "status": "pending",
        "requires_approval": False,
        "approver_id": None,
        "planned_due_date": fs.planned_due(plan),
    })

    return data


def _stage_message(stage):
    """Aviso depois de concluir ou aprovar uma etapa."""
    if stage["kind"] == "final":
        return "Tarefa finalizada."

    name = stage.get("responsible_name") or "o responsável"

    return f"Etapa concluída. A tarefa passou para {stage['name']}, com {name}."


def _is_earlier(task, due_date):
    """Antecipar (prazo novo no mesmo dia ou antes) não precisa de aprovação."""
    current = task.get("due_date")
    if not (current and due_date):
        return False
    return due_date.astimezone(APP_TZ).date() <= current.astimezone(APP_TZ).date()


def _split_proposal(task, data):
    """
    Ticket #8: para quem não edita direto, tira de `data` as mudanças de
    responsáveis, prazo e aprovador (que voltam ao valor atual) e devolve
    (data, mudanças) para virarem um pedido de alteração.
    """
    changes = [
        change for change in (
            cr.assignee_change(task, data["assigned_to"], data["assignee_ids"]),
            None if _is_earlier(task, data["due_date"])
            else cr.due_change(task, data["due_date"]),
            cr.approver_change(
                task, data["requires_approval"], data["approver_id"]
            ),
        )
        if change
    ]
    fields = {
        "assignees": ("assigned_to", "assignee_ids"),
        "due_date": ("due_date",),
        "approver": ("requires_approval", "approver_id"),
    }
    data = dict(data)

    for change in changes:
        for field in fields[change["field"]]:
            data[field] = task[field]

    return data, changes


def _propose(task, changes):
    """Grava o pedido e devolve o aviso para quem pediu (ou None)."""
    if not changes:
        return None

    created = cr.create(task, current_user_id(), changes)
    who = created["approver_name"] or "um admin ou coordenador"
    names = {user["id"]: user["name"] for user in list_active_users()}

    return (
        f"A mudança ({cr.summary(changes, names)}) ficou pendente de "
        f"aprovação de {who}."
    )


def register_task_routes(app, login_required):

    # Descrição rich text e links clicáveis (services/rich_text.py).
    app.add_template_filter(render_description, "rich_description")
    app.add_template_filter(plain_text, "plain_text")
    app.add_template_filter(linkify, "linkify")

    @app.route("/tarefas/imagens", methods=["POST"])
    @login_required
    def enviar_imagem_tarefa():
        """Imagem colada ou arrastada no editor da descrição (via fetch)."""
        if request.headers.get("X-Requested-With") != "fetch":
            return jsonify({"ok": False, "error": "Forbidden"}), 403

        file = request.files.get("file")

        if not file:
            return jsonify({"ok": False, "error": "Nenhuma imagem enviada."}), 400

        # Um byte a mais para saber se passou do limite sem ler tudo.
        data = file.read(MAX_FILE_BYTES + 1)
        content_type, error = validate_image(data)

        if error:
            return jsonify({"ok": False, "error": error}), 400

        try:
            image_id = save_image(data, content_type, current_user_id())
        except Exception as exc:
            print(f"ERRO AO ENVIAR IMAGEM DE TAREFA: {exc}")
            return jsonify({
                "ok": False,
                "error": "Não foi possível enviar a imagem. Tente de novo.",
            }), 500

        return jsonify({
            "ok": True,
            "url": url_for("abrir_imagem_tarefa", image_id=image_id),
        })

    @app.route("/tarefas/imagens/<uuid:image_id>")
    @login_required
    def abrir_imagem_tarefa(image_id):
        path = get_image_path(str(image_id))

        if not path:
            return "Imagem não encontrada.", 404

        try:
            target = image_url(path)
        except Exception as exc:
            print(f"ERRO AO ABRIR IMAGEM DE TAREFA: {exc}")
            return "Não foi possível abrir a imagem agora.", 502

        response = redirect(target)
        # O link do storage vale 10 minutos.
        response.headers["Cache-Control"] = "private, max-age=300"
        return response

    @app.route("/tarefas")
    @login_required
    def tarefas():
        """
        Tela principal de tarefas.

        /tarefas?conta=<UUID> já abre com o filtro "Responsável pela conta"
        escolhido (?gestor= continua valendo, pelos links antigos). Os
        filtros rodam no navegador.
        """
        return _task_list_page()

    @app.route("/clientes/<uuid:client_id>/tarefas")
    @login_required
    def cliente_tarefas(client_id):
        """
        Aba "Tarefas" da página do cliente (ticket #6): a mesma tela de
        Tarefas (lista, Kanban, calendário e filtros), só com as tarefas
        deste cliente, e "Nova tarefa" já com ele escolhido.
        """
        try:
            client = get_client(client_id)
        except Exception as exc:
            print(f"ERRO AO BUSCAR CLIENTE: {exc}")
            client = None

        if not client:
            return redirect(url_for("clientes", message="Cliente não encontrado."))

        return _task_list_page(scope_client=client)

    def _task_list_page(scope_client=None):
        scope_id = str(scope_client["id"]) if scope_client else None
        selected_gestor = (
            request.args.get("conta", "").strip()
            or request.args.get("gestor", "").strip()
            or None
        )
        show_archived = request.args.get("arquivadas") == "1"
        archived_count = 0
        list_grouping = "cliente" if request.args.get("agrupar") == "cliente" else "prazo"

        try:
            # Também arquiva o que já passou dos 7 dias: se a rotina
            # diária falhar, a lista continua certa ao ser aberta.
            tasks, archived_count = load_task_list(
                viewer_id=current_user_id(),
                see_all=can_manage_team(),
                archived=show_archived,
                client_id=scope_id,
            )
            clients = list_clients()
            users = list_active_users()
            products = list_products()
            by_client = list_client_products()
            product_data = _product_data(clients, products, by_client)
            client_people = _client_people(clients, by_client)

            # Apenas usuários que podem ser gestores aparecem no filtro.
            gestores = users

            # Visão padrão: pelo prazo, com a coluna Cliente. ?agrupar=cliente
            # mostra os blocos por cliente.
            task_groups = (
                group_tasks_by_client(tasks)
                if list_grouping == "cliente"
                else group_tasks_by_due(tasks)
            )
            task_columns = group_tasks_by_status(tasks)
            boards = fs.list_boards()
            board_columns = fs.group_by_board(tasks, boards)
            # Quem aprova, por padrão: quem cria a tarefa.
            default_approver_id = current_user_id()

            error = None
        except Exception as exc:
            print(f"ERRO AO LISTAR TAREFAS: {exc}")
            tasks = []
            task_groups = []
            task_columns = []
            boards = []
            board_columns = []
            clients = []
            users = []
            gestores = []
            products = []
            product_data = None
            client_people = {}
            default_approver_id = None
            error = "Não foi possível carregar as tarefas. Tente novamente."

        # Tarefa de otimização recém-concluída: oferece o registro no log.
        log_prompt = None
        log_task_id = request.args.get("log_task", "")

        if is_uuid(log_task_id):
            try:
                log_prompt = get_task(log_task_id)
            except Exception as exc:
                print(f"ERRO AO CARREGAR TAREFA PARA O LOG: {exc}")

        return render_template(
            "tasks.html",
            active_page="tarefas",
            log_prompt=log_prompt,
            tasks=tasks,
            task_groups=task_groups,
            list_grouping=list_grouping,
            grouping_url=lambda value: url_for(
                request.endpoint,
                **{
                    **request.view_args,
                    **{k: v for k, v in request.args.items() if k not in ("agrupar", "message")},
                    **({"agrupar": "cliente"} if value == "cliente" else {}),
                },
            ),
            task_columns=task_columns,
            boards=boards,
            board_columns=board_columns,
            flow_boards=_boards_for_js(boards),
            flow_users=[
                {"id": str(user["id"]), "name": user["name"]}
                for user in sorted(users, key=lambda user: user["name"])
            ],
            clients=clients,
            users=users,
            gestores=gestores,
            selected_gestor=selected_gestor,
            show_archived=show_archived,
            archived_count=archived_count,
            default_approver_id=default_approver_id,
            products=products,
            product_data=product_data,
            client_people=client_people,
            subtask_clients=_subtask_clients(clients),
            current_user_id=current_user_id(),
            can_manage_team=can_manage_team(),
            error=error,
            message=request.args.get("message"),
            scope_client=scope_client,
            list_endpoint="cliente_tarefas" if scope_client else "tarefas",
            list_args={"client_id": scope_id} if scope_client else {},
            **_task_options(),
        )

    @app.route("/api/cron/archive-tasks", methods=["GET"])
    def cron_archive_tasks():
        """
        Arquiva as tarefas concluídas há 7 dias. Protegida pela mesma
        senha do cron do Overview (CRON_SECRET), para poder ser chamada
        por um agendador sem ninguém logado.
        """
        cron_secret = os.getenv("CRON_SECRET")

        if (
            not cron_secret
            or request.headers.get("Authorization", "")
            != f"Bearer {cron_secret}"
        ):
            return jsonify({"success": False, "error": "Unauthorized"}), 401

        try:
            return jsonify({
                "success": True,
                "archived": archive_completed_tasks(),
            }), 200

        except Exception as exc:
            print(f"ERRO CRON ARQUIVAMENTO DE TAREFAS: {exc}")

            return jsonify({"success": False, "error": str(exc)}), 500

    @app.route("/tarefas/criar", methods=["POST"])
    @login_required
    def criar_tarefa():
        # Tarefa de um board: responsável, prazo e status vêm das etapas.
        if request.form.get("board_id"):
            return _criar_tarefa_no_fluxo()

        data = clean_approval(_get_task_form_data(), current_user_id())

        if data["frequency"]:
            return _criar_recorrencia(data)

        # Toda tarefa nasce em "A fazer".
        data["status"] = "pending"

        error = (
            validate_task_data(data)
            or _approval_error(data)
            or _product_error(data, list_products())
        )

        if error:
            return _back_to_list(error)

        if not get_client(data["client_id"]):
            return _back_to_list("Cliente não encontrado.")

        assignees_error = _assignees_error(data)

        if assignees_error:
            return _back_to_list(assignees_error)

        create_task(data, current_user_id())

        return _back_to_list("Tarefa criada com sucesso.")

    def _criar_tarefa_no_fluxo():
        data = _get_task_form_data()
        board, plan, error = _read_flow_plan(fs.list_boards())

        if error:
            return _back_to_list(error)

        _apply_plan(data, board, plan)

        if data["frequency"]:
            # A primeira ocorrência termina no dia da última etapa; as
            # durações entre as etapas valem para todas.
            data["due_date"] = fs.stage_due_datetime(data["planned_due_date"])
            data["stages"] = fs.recurrence_days(plan)
            return _criar_recorrencia(data)

        error = validate_task_data(data) or _product_error(data, list_products())

        if not error and not get_client(data["client_id"]):
            error = "Cliente não encontrado."

        if error:
            return _back_to_list(error)

        creator = current_user_id()

        def add_stages(cur, task_id):
            fs.insert_plan(cur, task_id, plan)
            _, stage = fs.sync_task(cur, task_id)
            fs._arrival_notice(
                cur, {"id": task_id, "created_by": creator}, stage, creator
            )

        create_task(data, creator, after_insert=add_stages)

        return _back_to_list("Tarefa criada com sucesso.")

    @app.route("/api/tarefas/plano")
    @login_required
    def api_plano_tarefa():
        """
        Etapas sugeridas para uma tarefa nova: ?board=&cliente=&inicio=
        (responsável padrão de cada etapa e datas em dias úteis).
        """
        if request.headers.get("X-Requested-With") != "fetch":
            return jsonify({"ok": False, "error": "Forbidden"}), 403

        boards = fs.list_boards()
        board = fs.get_board(request.args.get("board", ""), boards)

        if not board:
            return jsonify({"ok": False, "error": "Board não encontrado."}), 404

        try:
            start = date.fromisoformat(request.args.get("inicio", ""))
        except ValueError:
            start = datetime.now(APP_TZ).date()

        client_id = request.args.get("cliente", "")
        client, products = {}, {}

        if is_uuid(client_id):
            with get_db_connection() as conn:
                client, products = fs.client_context(conn.cursor(), client_id)

        active = {str(user["id"]) for user in list_active_users()}
        plan = fs.default_plan(
            board, client, products, current_user_id(), start, active
        )

        return jsonify({
            "ok": True,
            "plan": plan,
            # Tarefa de tráfego: o prazo vai para o próximo dia de
            # otimização do cliente (task_stage_planner.js).
            "optimization_weekday": _optimization_weekday(
                client_id, request.args.get("produto", "")
            ),
        })

    def _optimization_weekday(client_id, product_id):
        """Dia de otimização do cliente, se o produto é de tráfego."""
        if not (is_uuid(client_id) and is_uuid(product_id)):
            return None
        with get_db_connection() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT c.optimization_weekday
                    FROM clients c, products p
                    WHERE c.id = %s AND p.id = %s
                      AND (lower(p.name) LIKE '%%tráfego%%'
                           OR lower(p.name) LIKE '%%trafego%%')
                    """,
                    (client_id, product_id),
                )
                row = cur.fetchone()
        return row[0] if row else None

    def _criar_recorrencia(data):
        """
        "Nova tarefa" com "Repetir" escolhido: grava a recorrência e já
        cria as ocorrências dos próximos dias. As ocorrências entram
        como planejadas, então o campo de planejamento não é cobrado.
        """
        error = (
            validate_recurrence_data(data)
            or (None if data.get("board_id") else _approval_error(data))
            or _product_error(data, list_products())
        )

        if not error and not get_client(data["client_id"]):
            error = "Cliente não encontrado."

        if not error:
            error = _assignees_error(data)

        if error:
            return _back_to_list(error)

        _, created = create_recurrence(data, current_user_id())

        if created:
            message = (
                "Tarefa recorrente criada. A primeira ocorrência já está "
                "na lista."
                if created == 1
                else f"Tarefa recorrente criada. {created} ocorrências já "
                "estão na lista."
            )
        else:
            message = (
                "Tarefa recorrente criada. Cada ocorrência aparece na lista "
                "uma semana antes do prazo."
            )

        return _back_to_list(message)

    @app.route("/api/tarefas/previstas")
    @login_required
    def api_tarefas_previstas():
        """
        Ocorrências das tarefas recorrentes que ainda não viraram tarefa,
        para o calendário. ?inicio=AAAA-MM-DD&fim=AAAA-MM-DD (até 62 dias).
        """
        if request.headers.get("X-Requested-With") != "fetch":
            return jsonify({"ok": False, "error": "Forbidden"}), 403

        try:
            since = date.fromisoformat(request.args.get("inicio", ""))
            until = date.fromisoformat(request.args.get("fim", ""))
        except ValueError:
            return jsonify({"ok": False, "error": "Período inválido."}), 400

        if until < since or until - since > timedelta(days=62):
            return jsonify({"ok": False, "error": "Período inválido."}), 400

        try:
            occurrences = list_projected_occurrences(since, until)
        except Exception as exc:
            print(f"ERRO AO PREVER TAREFAS RECORRENTES: {exc}")
            return jsonify({"ok": False, "error": "Erro ao carregar."}), 500

        for item in occurrences:
            item["url"] = url_for(
                "editar_recorrencia", recurrence_id=item["recurrence_id"]
            )

        return jsonify({"ok": True, "occurrences": occurrences})

    @app.route("/tarefas/recorrentes")
    @login_required
    def tarefas_recorrentes():
        try:
            recurrences = list_recurrences()
            error = None
        except Exception as exc:
            print(f"ERRO AO LISTAR TAREFAS RECORRENTES: {exc}")
            recurrences = []
            error = (
                "Não foi possível carregar as tarefas recorrentes. "
                "Tente novamente."
            )

        return render_template(
            "task_recurrences.html",
            active_page="tarefas",
            active_tab="recorrentes",
            recurrences=recurrences,
            can_manage_team=can_manage_team(),
            error=error,
            message=request.args.get("message"),
        )

    def _read_recurrence_stages(recurrence, data):
        """
        Etapas da recorrência (rstage_<id>_include/_responsible/_days):
        preenche data["stages"] e o responsável principal. Retorna o
        erro ou None.
        """
        board = fs.get_board(recurrence["board_id"])
        active = {str(user["id"]) for user in list_active_users()}
        stages = []

        for index, stage in enumerate(board["stages"] if board else []):
            prefix = f"rstage_{stage['id']}_"

            if stage["kind"] == "final":
                stages.append({
                    "board_stage_id": stage["id"], "responsible_id": None, "days": 0,
                })
                continue

            if index > 0 and request.form.get(prefix + "include") != "1":
                continue

            responsible = request.form.get(prefix + "responsible", "")

            if responsible not in active:
                return f"Escolha o responsável da etapa {stage['name']}."

            try:
                days = int(request.form.get(prefix + "days") or 0)
            except ValueError:
                days = -1

            if not 0 <= days <= fs.MAX_STAGE_DAYS:
                return f"Dias inválidos na etapa {stage['name']}."

            stages.append({
                "board_stage_id": stage["id"],
                "responsible_id": responsible,
                "days": days,
            })

        working = [stage for stage in stages if stage["responsible_id"]]

        if not working:
            return "Escolha pelo menos uma etapa."

        data.update({
            "stages": stages,
            "board_id": recurrence["board_id"],
            "assigned_to": working[0]["responsible_id"],
            "assignee_ids": [working[0]["responsible_id"]],
            "requires_approval": False,
            "approver_id": None,
        })

        return None

    def _back_to_recurrences(message):
        return _back_to_list(message, endpoint="tarefas_recorrentes")

    @app.route(
        "/tarefas/recorrentes/<uuid:recurrence_id>/editar",
        methods=["GET", "POST"],
    )
    @login_required
    def editar_recorrencia(recurrence_id):
        recurrence = get_recurrence(recurrence_id)

        if not recurrence:
            return _back_to_recurrences("Tarefa recorrente não encontrada.")

        error = None
        form = recurrence

        if request.method == "POST":
            data = clean_approval(
                _get_task_form_data(principal=recurrence["assigned_to"]),
                recurrence["created_by"],
            )

            # Responsáveis: admin, coordenador, quem criou e quem já está.
            if not _can_change_assignees(recurrence):
                data["assigned_to"] = recurrence["assigned_to"]
                data["assignee_ids"] = recurrence["assignee_ids"]

            # E só eles e quem criou mexem na aprovação.
            if not _can_change_approval(recurrence):
                data["requires_approval"] = recurrence["requires_approval"]
                data["approver_id"] = recurrence["approver_id"]

            stage_error = None

            # Recorrência de um board: as etapas definem os responsáveis.
            if recurrence.get("board_id"):
                stage_error = _read_recurrence_stages(recurrence, data)

            error = stage_error or (
                validate_recurrence_data(data)
                or (None if recurrence.get("board_id") else _approval_error(data))
                or _product_error(
                    data, list_products(), recurrence["product_id"]
                )
            )

            if not error and not get_client(data["client_id"]):
                error = "Cliente não encontrado."

            if not error:
                error = _assignees_error(data, recurrence["assignee_ids"])

            if not error:
                update_recurrence(recurrence, data)

                return _back_to_recurrences(
                    "Tarefa recorrente atualizada. As próximas ocorrências "
                    "já seguem os dados novos."
                )

            form = {
                **recurrence,
                **data,
                "due_date_input": request.form.get("due_date", ""),
                "estimated_hours": (
                    data["estimated_hours"]
                    or request.form.get("estimated_hours", "")
                ),
            }

        clients = list_clients()
        products = list_products()
        rec_flow = None

        if recurrence.get("board_id"):
            board = fs.get_board(recurrence["board_id"])
            chosen = {
                stage["board_stage_id"]: stage
                for stage in list_recurrence_stages(recurrence["id"])
            }
            rec_flow = {"board": board, "chosen": chosen}

        return render_template(
            "task_recurrence_form.html",
            active_page="tarefas",
            recurrence=form,
            rec_flow=rec_flow,
            back_url=_back_url("tarefas_recorrentes"),
            clients=clients,
            products=products,
            product_data=_product_data(clients, products),
            users=list_active_users(),
            can_manage_team=can_manage_team(),
            can_change_assignees=_can_change_assignees(recurrence),
            can_change_approval=_can_change_approval(recurrence),
            default_approver_id=recurrence["created_by"],
            error=error,
            **_task_options(),
        )

    @app.route(
        "/tarefas/recorrentes/<uuid:recurrence_id>/pausar",
        methods=["POST"],
    )
    @login_required
    def pausar_recorrencia(recurrence_id):
        recurrence = get_recurrence(recurrence_id)

        if not recurrence:
            return _back_to_recurrences("Tarefa recorrente não encontrada.")

        active = not recurrence["is_active"]
        set_recurrence_active(recurrence, active)

        return _back_to_recurrences(
            "Tarefa recorrente retomada."
            if active
            else "Tarefa recorrente pausada. Nenhuma ocorrência nova será "
            "criada até ela ser retomada."
        )

    @app.route(
        "/tarefas/recorrentes/<uuid:recurrence_id>/excluir",
        methods=["POST"],
    )
    @login_required
    def excluir_recorrencia(recurrence_id):
        recurrence = get_recurrence(recurrence_id)

        if not recurrence:
            return _back_to_recurrences("Tarefa recorrente não encontrada.")

        delete_recurrence(recurrence)

        return _back_to_recurrences(
            "Tarefa recorrente excluída. As tarefas que já tinham começado "
            "continuam na lista."
        )

    @app.route("/tarefas/<uuid:task_id>/editar", methods=["GET", "POST"])
    @login_required
    def editar_tarefa(task_id):
        task = get_task(task_id)

        if not task:
            return _back_to_list("Tarefa não encontrada.")

        if not _can_view_task(task):
            return _back_to_list("Você não tem acesso a esta tarefa.")

        if not _can_manage_task(task):
            return _back_to_list("Você não tem permissão para editar esta tarefa.")

        clients = list_clients()
        users = list_active_users()
        error = None
        form = task

        if request.method == "POST" and task.get("board_id"):
            response, error, form = _save_flow_task(task)

            if response is not None:
                return response

        elif request.method == "POST":
            data = clean_block(clean_approval(
                _get_task_form_data(
                    default_status=task["status"],
                    principal=task["assigned_to"],
                ),
                task["created_by"],
            ))

            # Responsáveis: admin, coordenador, quem criou e quem já está.
            if not _can_change_assignees(task):
                data["assigned_to"] = task["assigned_to"]
                data["assignee_ids"] = task["assignee_ids"]

            # E só eles e quem criou mexem na aprovação.
            if not _can_change_approval(task):
                data["requires_approval"] = task["requires_approval"]
                data["approver_id"] = task["approver_id"]

            # Tarefa criada antes do planejamento semanal pode continuar
            # sem ele; quem já tem não volta para "Não informado".
            planning_required = task["planning"] is not None

            # Tarefa cancelada mantém o status: ele não existe na tela.
            if task["status"] not in TASK_STATUSES:
                data["status"] = task["status"]
                error = validate_task_data(
                    {**data, "status": "pending"},
                    planning_required=planning_required,
                )
            else:
                error = validate_task_data(
                    data, planning_required=planning_required
                )

            if not error:
                error = _approval_error(data) or _product_error(
                    data, list_products(), task["product_id"]
                )

            # Ticket #8: responsáveis, prazo e aprovador de quem não edita
            # direto viram um pedido; o resto é salvo agora.
            proposal = []

            if not error and not can_edit_directly():
                error = _assignees_error(data, task["assignee_ids"])

                if not error:
                    data, proposal = _split_proposal(task, data)

            # Trocar o aprovador (ou tirar a aprovação) e concluir no mesmo
            # salvamento pularia a aprovação: primeiro salva, depois conclui.
            approval_changed = (
                task["requires_approval"] != data["requires_approval"]
                or task["approver_id"] != data["approver_id"]
            )

            if (
                not error
                and task["requires_approval"]
                and approval_changed
                and data["status"] == "completed"
                and task["status"] != "completed"
            ):
                error = (
                    "Salve primeiro a mudança na aprovação e só depois "
                    "conclua a tarefa."
                )

            # "Concluída" vira "Aguardando aprovação" para quem não aprova.
            if not error and data["status"] != task["status"]:
                data["status"], error = resolve_status(
                    {**task, **data, "status": task["status"]},
                    data["status"],
                    current_user_id(),
                )

            if not error and not get_client(data["client_id"]):
                error = "Cliente não encontrado."

            if not error:
                error = _assignees_error(data, task["assignee_ids"])

            if not error:
                update_task(task, data, current_user_id())
                pending = _propose(task, proposal)

                if (
                    data["status"] in ("completed", AWAITING_APPROVAL)
                    and task["status"] != data["status"]
                ):
                    approver = get_active_user(data["approver_id"]) if (
                        data["approver_id"]
                    ) else None

                    return _after_completing(
                        {**task, "task_type": data["task_type"]},
                        _approval_message(
                            {"approver_name": approver and approver["name"]},
                            data["status"],
                            "Tarefa atualizada com sucesso.",
                        ),
                    )

                return _back_to_list(
                    "Tarefa atualizada com sucesso."
                    + (f" {pending}" if pending else "")
                )

            # Reexibe o formulário com o que o usuário digitou.
            form = {
                **task,
                **data,
                "due_date_input": request.form.get("due_date", ""),
                "estimated_hours": (
                    data["estimated_hours"]
                    or request.form.get("estimated_hours", "")
                ),
            }

        try:
            timeline = list_task_timeline(task["id"])
        except Exception as exc:
            print(f"ERRO AO CARREGAR HISTÓRICO DA TAREFA: {exc}")
            timeline = []

        products = list_products()
        flow = _flow_context(task, users) if task.get("board_id") else None

        try:
            time_summary = timer.task_summary(task["id"])
        except Exception as exc:
            print(f"ERRO AO CARREGAR O TEMPO DA TAREFA: {exc}")
            time_summary = []

        try:
            change_requests = cr.with_permissions(
                cr.list_pending_for_task(task["id"]),
                current_user_id(), current_role(),
            )
        except Exception as exc:
            print(f"ERRO AO CARREGAR OS PEDIDOS DE ALTERAÇÃO: {exc}")
            change_requests = []

        try:
            from services import social_planning as sp

            social_link = sp.task_social_link(task["id"])
        except Exception as exc:
            print(f"ERRO AO CARREGAR O VÍNCULO COM O SOCIAL MEDIA: {exc}")
            social_link = None

        return render_template(
            "task_form.html",
            social_link=social_link,
            active_page="tarefas",
            task=form,
            flow=flow,
            back_url=_back_url(),
            clients=clients,
            products=products,
            product_data=_product_data(clients, products),
            subtask_clients=_subtask_clients(clients),
            users=users,
            can_manage_team=can_manage_team(),
            can_change_assignees=_can_change_assignees(task),
            can_change_approval=_can_change_approval(task),
            can_approve=can_approve(task, current_user_id()),
            default_approver_id=task["created_by"],
            error=error,
            is_edit=True,
            planning_required=task["planning"] is not None,
            timeline=timeline,
            time_summary=time_summary,
            change_requests=change_requests,
            edits_need_approval=not can_edit_directly(),
            timer_running=current_user_id() in task.get("timer_running_ids", []),
            can_track=timer.can_track(task),
            comment_count=sum(
                1 for item in timeline if item["kind"] == "comment"
            ),
            comment_message=request.args.get("comment_message"),
            message=request.args.get("message"),
            current_user_id=current_user_id(),
            max_comment_length=MAX_COMMENT_LENGTH,
            **_task_options(),
        )

    def _flow_context(task, users):
        """Etapas da tarefa para a tela de edição."""
        stages = fs.get_task_stages(task["id"])
        board = fs.get_board(task["board_id"])
        current = fs.current_of(stages)
        taken = {stage["board_stage_id"] for stage in stages}
        manage = fs.can_manage_stages(task, current_user_id(), can_manage_team())

        addable = [
            stage for stage in (board["stages"] if board else [])
            if stage["kind"] != "final"
            and stage["id"] not in taken
            and current is not None
            and stage["position"] > current["position"]
        ]

        path = stage_path(stages, current["id"] if current else None)

        return {
            "board": board,
            "stages": stages,
            "current": current,
            # A próxima etapa desta tarefa (barra "Avançar etapa").
            "next": path["next"],
            "back": path["back"],
            "today": datetime.now(APP_TZ).date(),
            "addable": addable if manage else [],
            "can_manage": manage,
            "can_advance": fs.can_advance(
                task, current_user_id(), can_manage_team()
            ),
            "users": users,
        }

    def _save_flow_task(task):
        """
        Salva a tarefa de um board: os dados (título, cliente...) e, para
        quem pode, as etapas (responsável, prazo atual, incluir e tirar).
        Status, responsável e prazo da tarefa vêm das etapas.
        Retorna (resposta, erro, dados para reexibir).
        """
        data = clean_block(_get_task_form_data(
            default_status=task["status"], principal=task["assigned_to"]
        ))
        data.update({
            "status": task["status"],
            "assigned_to": task["assigned_to"],
            "assignee_ids": task["assignee_ids"],
            "due_date": task["due_date"],
            "requires_approval": task["requires_approval"],
            "approver_id": task["approver_id"],
        })

        error = validate_task_data(
            {**data, "status": "pending"},
            planning_required=task["planning"] is not None,
        ) or _product_error(data, list_products(), task["product_id"])

        if not error and not get_client(data["client_id"]):
            error = "Cliente não encontrado."

        changes, additions, removals = {}, [], []

        if not error and fs.can_manage_stages(
            task, current_user_id(), can_manage_team()
        ):
            active = {str(user["id"]) for user in list_active_users()}

            for stage in fs.get_task_stages(task["id"]):
                prefix = f"stage_{stage['id']}_"

                if prefix + "responsible" in request.form:
                    responsible = request.form.get(prefix + "responsible", "")

                    if responsible and responsible != stage["responsible_id"] \
                            and responsible not in active:
                        error = f"Responsável inválido na etapa {stage['name']}."

                    changes[stage["id"]] = {
                        "responsible_id": responsible or None,
                        "due_date": request.form.get(prefix + "due") or None,
                    }

            removals = request.form.getlist("remove_stage")

            for stage in (fs.get_board(task["board_id"]) or {}).get("stages", []):
                prefix = f"add_{stage['id']}_"

                if request.form.get(prefix + "include") == "1":
                    responsible = request.form.get(prefix + "responsible", "")

                    if responsible not in active:
                        error = error or (
                            f"Escolha o responsável da etapa {stage['name']}."
                        )

                    additions.append({
                        "board_stage_id": stage["id"],
                        "responsible_id": responsible,
                        "due_date": request.form.get(prefix + "date"),
                    })

        proposal = []

        if not error and (changes or additions or removals):
            if can_edit_directly():
                try:
                    fs.update_stages(
                        task, changes, additions, removals, current_user_id()
                    )
                except fs.StageError as exc:
                    error = str(exc)
            else:
                # Ticket #8: vira um pedido de alteração.
                proposal = cr.stage_changes(
                    fs.get_task_stages(task["id"]), changes, additions,
                    removals,
                    (fs.get_board(task["board_id"]) or {}).get("stages", []),
                )

        if error:
            form = {
                **task,
                **data,
                "estimated_hours": (
                    data["estimated_hours"]
                    or request.form.get("estimated_hours", "")
                ),
            }
            return None, error, form

        update_task(get_task(task["id"]), data, current_user_id())
        pending = _propose(task, proposal)

        return _back_to_list(
            "Tarefa atualizada com sucesso."
            + (f" {pending}" if pending else "")
        ), None, task

    def _back_to_comments(task_id, message=None):
        return redirect(
            url_for(
                "editar_tarefa",
                task_id=task_id,
                comment_message=message,
                next=_return_target(),
                _anchor="comentarios",
            )
        )

    @app.route("/tarefas/<uuid:task_id>/comentarios", methods=["POST"])
    @login_required
    def comentar_tarefa(task_id):
        task = get_task(task_id)

        if not task:
            return _back_to_list("Tarefa não encontrada.")

        if not _can_view_task(task):
            return _back_to_list("Você não tem acesso a esta tarefa.")

        body = clean_comment(request.form.get("body"))

        if not body:
            return _back_to_comments(
                task_id,
                "Escreva um comentário com até "
                f"{MAX_COMMENT_LENGTH} caracteres.",
            )

        add_task_comment(task["id"], current_user_id(), body)

        return _back_to_comments(task_id)

    @app.route(
        "/tarefas/<uuid:task_id>/comentarios/<uuid:comment_id>/excluir",
        methods=["POST"]
    )
    @login_required
    def excluir_comentario_tarefa(task_id, comment_id):
        comment = get_task_comment(comment_id)

        if not comment or comment["task_id"] != str(task_id):
            return _back_to_comments(task_id, "Comentário não encontrado.")

        # Cada um apaga o que escreveu; admin e coordenador apagam qualquer um.
        if comment["author_id"] != current_user_id() and not can_manage_team():
            return _back_to_comments(
                task_id,
                "Você só pode excluir os seus próprios comentários.",
            )

        delete_task_comment(comment["id"])

        return _back_to_comments(task_id)

    def _flow_respond(task, action, reason=None, back=None):
        """
        Ação de etapa vinda da lista, do Kanban ou de um formulário:
        advance (conclui a etapa / aprova), return (devolve, com o
        motivo) ou reopen (tira do fim). Responde em JSON para a lista
        (que recarrega) ou volta para a tela de origem.
        """
        user_id = current_user_id()
        back = back or _back_to_list

        def fail(message, code):
            if _wants_json():
                return jsonify({"ok": False, "error": message}), code

            return back(message)

        if action is None:
            return fail(
                "Esta tarefa segue as etapas do board: conclua a etapa atual "
                "ou devolva, se for uma aprovação.",
                400,
            )

        if action in ("advance", "return") and not fs.can_advance(
            task, user_id, can_manage_team()
        ):
            return fail(
                f"Só {task['assigned_to_name']} (responsável pela etapa "
                f"{task['stage_name']}), admin ou coordenador concluem esta "
                "etapa.",
                403,
            )

        try:
            if action == "advance":
                stage = fs.advance(task, user_id)
                message = (
                    _stage_message(stage)
                    if task["stage_kind"] != "approval"
                    else "Tarefa aprovada. " + _stage_message(stage)
                    .replace("Etapa concluída. ", "")
                )
            elif action == "return":
                stage = fs.return_stage(task, user_id, reason)
                message = (
                    f"Tarefa devolvida para {stage['name']}, com "
                    f"{stage['responsible_name']}. O motivo foi no aviso."
                )
            else:
                stage = fs.reopen(task, user_id)
                message = f"Tarefa reaberta em {stage['name']}."
        except fs.StageError as exc:
            return fail(str(exc), 400)

        if _wants_json():
            return jsonify({"ok": True, "reload": True, "message": message})

        if stage["kind"] == "final":
            return _after_completing(task, message)

        return back(message)

    @app.route("/tarefas/<uuid:task_id>/etapa/<action>", methods=["POST"])
    @login_required
    def acao_etapa_tarefa(task_id, action):
        """Concluir (avancar), devolver ou reabrir, pelo Kanban ou edição."""
        task = get_task(task_id)

        if not task or not task.get("board_id"):
            return _back_to_list("Tarefa não encontrada.")

        actions = {"avancar": "advance", "devolver": "return", "reabrir": "reopen"}

        if action not in actions:
            return _back_to_list("Ação inválida.")

        return _flow_respond(
            task, actions[action], request.form.get("reason")
        )

    @app.route("/tarefas/<uuid:task_id>/status", methods=["POST"])
    @login_required
    def alterar_status_tarefa(task_id):
        task = get_task(task_id)

        if not task:
            if _wants_json():
                return jsonify({
                    "ok": False, "error": "Tarefa não encontrada."
                }), 404

            return _back_to_list("Tarefa não encontrada.")

        if not _can_manage_task(task):
            message = "Você não tem permissão para alterar esta tarefa."

            if _wants_json():
                return jsonify({"ok": False, "error": message}), 403

            return _back_to_list(message)

        status = request.form.get("status", "").strip()
        error = None

        # Ticket #13: "Não realizada" (só recorrentes). Desfazer numa
        # tarefa de board devolve o status da etapa atual.
        if status == NOT_DONE or (
            task["status"] == NOT_DONE and task.get("board_id")
        ):
            marking = status == NOT_DONE
            changed, error = change_not_done(task, marking, current_user_id())

            if error:
                if _wants_json():
                    return jsonify({"ok": False, "error": error}), 400

                return _back_to_list(error)

            message = (
                "Ocorrência marcada como não realizada. As próximas da "
                "recorrência continuam sendo criadas."
                if marking else "Tarefa reaberta."
            )

            if _wants_json():
                return jsonify({
                    "ok": True, "status": status, "changed": changed,
                    "message": message, "reload": True,
                })

            return _back_to_list(message)

        # Tarefa de um board: "Concluída" conclui a etapa atual;
        # desmarcar uma finalizada reabre. O resto é pelas etapas.
        if task.get("board_id"):
            if status == "completed":
                return _flow_respond(task, "advance")

            if task["status"] == "completed":
                return _flow_respond(task, "reopen")

            return _flow_respond(task, None)

        if status not in TASK_STATUSES:
            error = "Status de tarefa inválido."
        else:
            status, error = resolve_status(task, status, current_user_id())

        if error:
            if _wants_json():
                return jsonify({"ok": False, "error": error}), 400

            return _back_to_list(error)

        changed = change_task_status(task, status, current_user_id())

        if _wants_json():
            return _status_json(task, status, changed)

        if changed and status in ("completed", AWAITING_APPROVAL):
            return _after_completing(
                task,
                _approval_message(task, status, "Status atualizado com sucesso."),
            )

        return _back_to_list("Status atualizado com sucesso.")

    def _inline_task(task_id):
        """(tarefa, resposta de erro) para as mudanças feitas pela lista."""
        task = get_task(task_id)

        if not task:
            return None, (
                jsonify({"ok": False, "error": "Tarefa não encontrada."}), 404
            )

        if not _can_manage_task(task):
            return None, (jsonify({
                "ok": False,
                "error": "Você não tem permissão para alterar esta tarefa.",
            }), 403)

        return task, None

    @app.route("/tarefas/<uuid:task_id>/timer", methods=["POST"])
    @login_required
    def timer_tarefa(task_id):
        """
        Iniciar (action=start) ou pausar (action=stop) o timer da pessoa
        nesta tarefa (ticket #9). Pela lista responde JSON; pela tela da
        tarefa volta para ela.
        """
        task = get_task(task_id)

        if not task or not _can_view_task(task):
            message = "Tarefa não encontrada."
            if _wants_json():
                return jsonify({"ok": False, "error": message}), 404
            return _back_to_list(message)

        action = request.form.get("action")
        paused, error = [], None

        if action == "start":
            paused, error = timer.start(task, current_user_id())
        elif action == "stop":
            timer.stop(current_user_id(), task["id"])
        else:
            error = "Ação inválida."

        fresh = get_task(task_id)

        if _wants_json():
            if error:
                return jsonify({"ok": False, "error": error}), 400
            return jsonify({
                "ok": True,
                "running": current_user_id() in fresh["timer_running_ids"],
                "tracked_seconds": fresh["tracked_seconds"],
                "tracked_label": fresh["tracked_label"],
                "paused_task_ids": paused,
            })

        return redirect(url_for(
            "editar_tarefa",
            task_id=task_id,
            message=error or (
                "Timer iniciado." if action == "start" else "Timer pausado."
            ),
            next=_return_target(),
            _anchor="tempo",
        ))

    @app.route("/tarefas/<uuid:task_id>/titulo", methods=["POST"])
    @login_required
    def alterar_titulo_tarefa(task_id):
        """Renomeia a tarefa, pela própria lista."""
        task, error = _inline_task(task_id)

        if error:
            return error

        title = " ".join(request.form.get("title", "").split())
        message = validate_title(title)

        if message:
            return jsonify({"ok": False, "error": message}), 400

        change_task_title(task, title, current_user_id())

        return jsonify({"ok": True, "title": title})

    @app.route("/tarefas/<uuid:task_id>/subtarefas", methods=["POST"])
    @login_required
    def alterar_subtarefas_tarefa(task_id):
        """
        Checklist da tarefa, pela lista ou pela edição, sem recarregar.

        action: add (title; uma subtarefa por linha), add_clients
        (client_ids), done, undone, rename (title) ou delete, as três
        últimas com subtask_id. Responde com a lista inteira atualizada,
        também no erro (para a tela voltar a mostrar o que vale).
        """
        task, error = _inline_task(task_id)

        if error:
            return error

        message = _change_subtasks(
            task, request.form.get("action", "").strip(), current_user_id()
        )
        subtasks = list_subtasks(task["id"])
        done, total = subtask_counts(subtasks)
        result = {"subtasks": subtasks, "done": done, "total": total}

        if message:
            return jsonify({"ok": False, "error": message, **result}), 400

        return jsonify({"ok": True, **result})

    @app.route("/tarefas/<uuid:task_id>/impedimento", methods=["POST"])
    @login_required
    def alterar_impedimento_tarefa(task_id):
        """
        Marca, troca ou tira (motivo vazio) o impedimento, pela própria
        lista. Responde com o que a etiqueta precisa para se atualizar.
        """
        task, error = _inline_task(task_id)

        if error:
            return error

        data = clean_block({
            "blocked_reason": request.form.get("blocked_reason", "").strip(),
            "blocked_note": request.form.get("blocked_note", ""),
        })
        message = validate_block(data)

        if message:
            return jsonify({"ok": False, "error": message}), 400

        change_task_block(
            task, data["blocked_reason"], data["blocked_note"], current_user_id()
        )

        updated = get_task(task["id"])

        return jsonify({
            "ok": True,
            "blocked_reason": updated["blocked_reason"],
            "blocked_reason_label": updated["blocked_reason_label"],
            "blocked_note": updated["blocked_note"],
            "blocked_by_name": updated["blocked_by_name"],
        })

    @app.route("/tarefas/<uuid:task_id>/prioridade", methods=["POST"])
    @login_required
    def alterar_prioridade_tarefa(task_id):
        """Muda só a prioridade, pela própria lista."""
        task, error = _inline_task(task_id)

        if error:
            return error

        priority = request.form.get("priority", "").strip()

        if priority not in TASK_PRIORITIES:
            return jsonify({"ok": False, "error": "Prioridade inválida."}), 400

        change_task_priority(task, priority, current_user_id())

        return jsonify({
            "ok": True,
            "priority": priority,
            "priority_label": TASK_PRIORITIES[priority],
        })

    @app.route("/tarefas/<uuid:task_id>/duplicar", methods=["POST"])
    @login_required
    def duplicar_tarefa(task_id):
        """Cópia da tarefa; abre a cópia para ajustar o título."""
        task = get_task(task_id)

        if not task or not _can_view_task(task):
            return _back_to_list("Tarefa não encontrada.")

        new_id = duplicate_task(task_id, current_user_id())

        if not new_id:
            return _back_to_list("Tarefa não encontrada.")

        return redirect(url_for(
            "editar_tarefa",
            task_id=new_id,
            next=_back_url(),
            message="Tarefa duplicada. Ajuste o título e o que mais precisar.",
        ))

    @app.route("/tarefas/<uuid:task_id>/renovar", methods=["POST"])
    @login_required
    def renovar_tarefa(task_id):
        """
        Renovar o vencimento: novo prazo + motivo, a tarefa continua aberta.
        Cobrança ao cliente renova direto; nas outras tarefas vale a regra
        do prazo (quem tem supervisor pede aprovação).
        """
        task = get_task(task_id)

        if not task or not _can_manage_task(task):
            return _back_to_list("Tarefa não encontrada.")

        if task["status"] in ("completed", "cancelled", "not_done"):
            return _back_to_list("Só dá para renovar uma tarefa aberta.")

        raw = (request.form.get("due_date") or "").strip()
        if len(raw) == 10:
            # Só a data: mantém a hora do vencimento atual (ou 18h).
            hour = task["due_date"].strftime("%H:%M") if task.get("due_date") else "18:00"
            raw = f"{raw}T{hour}"
        due_date = parse_due_date(raw)
        reason = (request.form.get("reason") or "").strip()[:MAX_RENEW_REASON_LENGTH]

        if not due_date:
            return _back_to_list("Informe a nova data de vencimento.")
        if not reason:
            return _back_to_list("Informe o motivo da renovação.")

        new_day = due_date.astimezone(APP_TZ).strftime("%d/%m")

        if (
            task.get("client_followup")
            or can_edit_directly()
            or _is_earlier(task, due_date)
        ):
            renew_task(task, due_date, reason, current_user_id())
            return _back_to_list(f"Tarefa renovada: novo vencimento {new_day}.")

        if task.get("board_id"):
            pending = _propose_current_stage(task, {
                "due_date": due_date.astimezone(APP_TZ).date().isoformat(),
            })
        else:
            change = cr.due_change(task, due_date)
            pending = None
            if change:
                created = cr.create(task, current_user_id(), [change], note=reason)
                pending = (
                    f"A renovação para {new_day} ficou pendente de aprovação de "
                    f"{created['approver_name'] or 'um admin ou coordenador'}."
                )

        return _back_to_list(pending or "Nada mudou.")

    @app.route("/tarefas/<uuid:task_id>/estimativa", methods=["POST"])
    @login_required
    def alterar_estimativa_tarefa(task_id):
        """Muda só o tempo estimado, pela própria lista."""
        task, error = _inline_task(task_id)

        if error:
            return error

        hours = parse_estimated_hours(request.form.get("estimated_hours"))

        if hours is None:
            return jsonify({
                "ok": False,
                "error": "Informe as horas (ex.: 1, 0,5 ou 2,5).",
            }), 400

        change_task_estimate(task, hours, current_user_id())

        return jsonify({
            "ok": True,
            "estimated_hours": float(hours),
            "estimated_hours_label": format_hours(hours),
        })

    def _propose_current_stage(task, new):
        """Pedido de alteração da etapa atual (responsável ou prazo)."""
        stages = fs.get_task_stages(task["id"])
        current = fs.current_of(stages)

        if current is None:
            return None

        return _propose(task, cr.stage_changes(
            stages, {current["id"]: new}, [], [], []
        ))

    def _change_stage_owner(task):
        """Uma pessoa por etapa: troca quem está com a etapa atual."""
        if not fs.can_manage_stages(task, current_user_id(), can_manage_team()):
            return jsonify({
                "ok": False,
                "error": (
                    "Só admin, coordenador, quem criou e o responsável pela "
                    "etapa trocam o responsável."
                ),
            }), 403

        ids = [
            item for item in request.form.getlist("assignee_ids")
            if item and item != task["assigned_to"]
        ] or request.form.getlist("assignee_ids")
        active = {str(user["id"]) for user in list_active_users()}

        if len(ids) != 1 or ids[0] not in active:
            return jsonify({
                "ok": False,
                "error": f"A etapa {task['stage_name']} tem um responsável só.",
            }), 400

        pending = None

        if can_edit_directly():
            try:
                fs.change_current_responsible(task, ids[0], current_user_id())
            except fs.StageError as exc:
                return jsonify({"ok": False, "error": str(exc)}), 400
        else:
            pending = _propose_current_stage(
                task, {"responsible_id": ids[0]}
            )

        updated = get_task(task["id"])

        return jsonify({
            "ok": True,
            "pending": bool(pending),
            "message": pending,
            "assigned_to": updated["assigned_to"],
            "assignees": updated["assignees"],
            "assignee_ids": updated["assignee_ids"],
            "assignee_names": updated["assignee_names"],
        })

    @app.route("/tarefas/<uuid:task_id>/responsaveis", methods=["POST"])
    @login_required
    def alterar_responsaveis_tarefa(task_id):
        """Troca as pessoas da tarefa, pela própria lista."""
        task, error = _inline_task(task_id)

        if error:
            return error

        if task.get("board_id"):
            return _change_stage_owner(task)

        if not _can_change_assignees(task):
            return jsonify({
                "ok": False,
                "error": (
                    "Só admin, coordenador, quem criou e quem já está na "
                    "tarefa mudam os responsáveis."
                ),
            }), 403

        principal, ids = clean_assignees(
            request.form.getlist("assignee_ids"), task["assigned_to"]
        )
        data = {**task, "assigned_to": principal, "assignee_ids": ids}

        message = _assignees_error(data, task["assignee_ids"]) or (
            validate_approval(data) if task["requires_approval"] else None
        )

        if message:
            return jsonify({"ok": False, "error": message}), 400

        pending = None

        if can_edit_directly():
            change_task_assignees(task, ids, current_user_id())
        else:
            change = cr.assignee_change(task, principal, ids)
            pending = _propose(task, [change] if change else [])

        updated = get_task(task["id"])

        return jsonify({
            "ok": True,
            "pending": bool(pending),
            "message": pending,
            "assigned_to": updated["assigned_to"],
            "assignees": updated["assignees"],
            "assignee_ids": updated["assignee_ids"],
            "assignee_names": updated["assignee_names"],
        })

    @app.route("/tarefas/<uuid:task_id>/prazo", methods=["POST"])
    @login_required
    def alterar_prazo_tarefa(task_id):
        """
        Muda só o prazo, pela própria lista (sem abrir a tarefa). Responde
        em JSON com o que a linha e o cartão precisam para se atualizar.
        """
        task = get_task(task_id)

        if not task:
            return jsonify({"ok": False, "error": "Tarefa não encontrada."}), 404

        if not _can_manage_task(task):
            return jsonify({
                "ok": False,
                "error": "Você não tem permissão para alterar esta tarefa.",
            }), 403

        due_date = parse_due_date(request.form.get("due_date", "").strip())

        if not due_date:
            return jsonify({"ok": False, "error": "Informe a data e a hora."}), 400

        pending = None

        if not can_edit_directly() and not _is_earlier(task, due_date):
            # Ticket #8: vira um pedido; a linha continua com o prazo atual.
            # Antecipar não precisa de aprovação (cai no else abaixo).
            if task.get("board_id"):
                pending = _propose_current_stage(task, {
                    "due_date": due_date.astimezone(APP_TZ).date().isoformat(),
                })
            else:
                change = cr.due_change(task, due_date)
                pending = _propose(task, [change] if change else [])

            due_date = task["due_date"]
        elif task.get("board_id"):
            # O prazo atual da etapa é um dia; a hora fica a do fluxo.
            try:
                fs.change_current_due(
                    task, due_date.astimezone(APP_TZ).date(), current_user_id()
                )
            except fs.StageError as exc:
                return jsonify({"ok": False, "error": str(exc)}), 400

            due_date = get_task(task["id"])["due_date"]
        else:
            change_task_due(task, due_date, current_user_id())

        alert, alert_text = due_alert(
            task["status"], due_date, datetime.now(APP_TZ)
        )

        return jsonify({
            "ok": True,
            "pending": bool(pending),
            "message": pending,
            "due_iso": due_date.isoformat(),
            "due_input": due_date.strftime("%Y-%m-%dT%H:%M"),
            "due_long": due_date.strftime("%d/%m/%Y"),
            "due_short": due_date.strftime("%d/%m"),
            "due_alert": alert,
            "due_alert_text": alert_text,
        })

    @app.route("/tarefas/<uuid:task_id>/concluir", methods=["POST"])
    @login_required
    def concluir_tarefa(task_id):
        task = get_task(task_id)

        if not task:
            return _back_to_list("Tarefa não encontrada.")

        if not _can_manage_task(task):
            return _back_to_list("Você não tem permissão para concluir esta tarefa.")

        if task.get("board_id"):
            return _flow_respond(task, "advance")

        status, _ = resolve_status(task, "completed", current_user_id())
        changed = change_task_status(task, status, current_user_id())

        if _wants_json():
            return _status_json(task, status, changed)

        if changed:
            return _after_completing(
                task,
                _approval_message(task, status, "Tarefa concluída com sucesso."),
            )

        return _back_to_list("Tarefa concluída com sucesso.")

    # ========================================================
    # APROVAÇÕES
    # ========================================================

    @app.route("/tarefas/aprovacoes")
    @login_required
    def aprovacoes_tarefas():
        try:
            to_approve, sent = list_awaiting_approval(current_user_id())
            error = None
        except Exception as exc:
            print(f"ERRO AO LISTAR APROVAÇÕES: {exc}")
            to_approve, sent = [], []
            error = "Não foi possível carregar as aprovações. Tente novamente."

        # Ticket #8: pedidos de alteração.
        try:
            changes_to_decide = cr.with_permissions(
                cr.list_pending_to_decide(current_user_id(), current_role()),
                current_user_id(), current_role(),
            )
            changes_sent = cr.with_permissions(
                cr.list_pending_by_requester(current_user_id()),
                current_user_id(), current_role(),
            )
        except Exception as exc:
            print(f"ERRO AO LISTAR PEDIDOS DE ALTERAÇÃO: {exc}")
            changes_to_decide, changes_sent = [], []

        return render_template(
            "task_approvals.html",
            active_page="tarefas",
            active_tab="aprovacoes",
            to_approve=to_approve,
            sent=sent,
            changes_to_decide=changes_to_decide,
            changes_sent=changes_sent,
            can_manage_team=can_manage_team(),
            max_rejection_length=MAX_REJECTION_LENGTH,
            error=error,
            message=request.args.get("message"),
        )

    @app.route("/tarefas/alteracoes/<uuid:request_id>", methods=["POST"])
    @login_required
    def decidir_alteracao_tarefa(request_id):
        """
        Ticket #8: aprovar (action=approve), recusar (reject, com motivo
        opcional em note) ou retirar (cancel) um pedido de alteração.
        """
        change = cr.get(request_id)
        action = request.form.get("action")
        error = None

        if not change:
            return _back_to_list("Pedido de alteração não encontrado.")

        if change["status"] != "pending":
            error = "Este pedido já foi decidido."
        elif action in ("approve", "reject"):
            if not cr.can_decide(change, current_user_id(), current_role()):
                error = "Você não pode decidir este pedido."
            elif action == "approve":
                error = cr.approve(change, current_user_id())
            else:
                error = cr.reject(
                    change, current_user_id(), request.form.get("note")
                )
        elif action == "cancel":
            error = cr.cancel(change, current_user_id())
        else:
            error = "Ação inválida."

        message = error or {
            "approve": "Alteração aprovada e aplicada.",
            "reject": "Alteração recusada.",
            "cancel": "Pedido retirado.",
        }[action]

        if request.form.get("back") == "aprovacoes":
            return redirect(url_for("aprovacoes_tarefas", message=message))

        return redirect(url_for(
            "editar_tarefa",
            task_id=change["task_id"],
            message=message,
            next=_return_target(),
        ))

    def _approval_target(task_id):
        """(tarefa, mensagem de erro) para aprovar ou devolver."""
        task = get_task(task_id)

        if not task:
            return None, "Tarefa não encontrada."

        if task["status"] != AWAITING_APPROVAL:
            return None, "Esta tarefa não está aguardando aprovação."

        if task.get("board_id"):
            # Etapa de aprovação: o responsável dela (ou admin/coordenador).
            if not fs.can_advance(task, current_user_id(), can_manage_team()):
                return None, "Somente o responsável por esta aprovação pode responder."
        elif not can_approve(task, current_user_id()):
            return None, "Somente o aprovador desta tarefa pode responder."

        return task, None

    def _back_to_approvals(message):
        # Volta para a tela de onde veio (lista com filtros, edição ou
        # a própria aba Aprovações).
        return _back_to_list(message, endpoint="aprovacoes_tarefas")

    @app.route("/tarefas/<uuid:task_id>/aprovar", methods=["POST"])
    @login_required
    def aprovar_tarefa(task_id):
        task, error = _approval_target(task_id)

        if error:
            return _back_to_approvals(error)

        if task.get("board_id"):
            return _flow_respond(task, "advance", back=_back_to_approvals)

        change_task_status(task, "completed", current_user_id())

        return _back_to_approvals(
            f"Tarefa aprovada. {task['assignee_names']} já foram avisados."
            if len(task["assignee_ids"]) > 1
            else f"Tarefa aprovada. {task['assignee_names']} foi avisado(a)."
        )

    @app.route("/tarefas/<uuid:task_id>/devolver", methods=["POST"])
    @login_required
    def devolver_tarefa(task_id):
        task, error = _approval_target(task_id)

        if error:
            return _back_to_approvals(error)

        reason = (request.form.get("reason") or "").strip()

        if not reason or len(reason) > MAX_REJECTION_LENGTH:
            return _back_to_approvals(
                "Escreva o que precisa ser ajustado (até "
                f"{MAX_REJECTION_LENGTH} caracteres)."
            )

        if task.get("board_id"):
            return _flow_respond(
                task, "return", reason, back=_back_to_approvals
            )

        reject_task(task, current_user_id(), reason)

        return _back_to_approvals(
            f"Tarefa devolvida para {task['assignee_names']}, com o motivo "
            "no aviso."
        )

    @app.route("/tarefas/<uuid:task_id>/excluir", methods=["POST"])
    @login_required
    def excluir_tarefa(task_id):
        task = get_task(task_id)

        if not task:
            return _back_to_list("Tarefa não encontrada.")

        if not _can_manage_task(task):
            return _back_to_list("Você não tem permissão para excluir esta tarefa.")

        delete_task(task_id)

        return _back_to_list("Tarefa excluída com sucesso.")
