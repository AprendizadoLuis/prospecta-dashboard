"""
Configurações > Fluxos de Kanban: templates e boards.

  /configuracoes/fluxos                          templates e boards
  /configuracoes/fluxos/templates/novo           criar template
  /configuracoes/fluxos/templates/<id>/editar    editar template
  /configuracoes/fluxos/templates/<id>/duplicar  "Cópia de ..."
  /configuracoes/fluxos/templates/<id>/arquivar  arquivar / reativar
  /configuracoes/fluxos/templates/<id>/excluir   só se nenhum board usa
  /configuracoes/fluxos/boards/novo              board a partir de um template
  /configuracoes/fluxos/boards/<id>              nome, produto, padrão, arquivar

Só admin e coordenador. As regras ficam em services/flow_service.py.
"""

from flask import redirect, render_template, request, url_for

from routes.permissions import can_manage_team, current_user_id, is_admin
from services import flow_service as fs
from services.product_service import list_products
from services.user_service import list_active_users


def _read_template_form(form):
    """Etapas do formulário, na ordem das linhas."""
    names = form.getlist("stage_name")
    kinds = form.getlist("stage_kind")
    default_kinds = form.getlist("stage_default_kind")
    users = form.getlist("stage_default_user")
    products = form.getlist("stage_default_product")
    days = form.getlist("stage_days")
    optional = form.getlist("stage_optional")

    stages = []

    def value_at(values, index, default=""):
        return values[index] if index < len(values) else default

    for index, name in enumerate(names):
        def at(values, default="", index=index):
            return value_at(values, index, default)

        try:
            stage_days = int(at(days, "0") or 0)
        except ValueError:
            stage_days = -1

        default_kind = at(default_kinds) or None

        stages.append({
            "name": name,
            "kind": at(kinds, "work"),
            "default_kind": default_kind,
            "default_user_id": at(users) if default_kind == "user" else None,
            "default_product_id": (
                at(products) if default_kind == "client_product" else None
            ),
            "default_days": stage_days,
            "optional": at(optional) == "1",
        })

    return stages


def register_flow_routes(app, login_required):

    def _guard():
        if not can_manage_team():
            return redirect(url_for("home"))
        return None

    def _back(message):
        return redirect(url_for("fluxos_configuracoes", message=message))

    def _render_template_form(template, error=None, status=200):
        return render_template(
            "fluxo_template_form.html",
            active_page="configuracoes",
            active_tab="fluxos",
            template=template,
            stage_kinds=fs.STAGE_KINDS,
            default_kinds=fs.DEFAULT_KINDS,
            users=list_active_users(),
            products=list_products(),
            max_stages=fs.MAX_STAGES,
            is_admin=is_admin(),
            error=error,
        ), status

    @app.route("/configuracoes/fluxos")
    @login_required
    def fluxos_configuracoes():
        blocked = _guard()
        if blocked:
            return blocked

        return render_template(
            "fluxos.html",
            active_page="configuracoes",
            active_tab="fluxos",
            templates=fs.list_templates(),
            boards=fs.list_boards(include_archived=True),
            products=list_products(),
            is_admin=is_admin(),
            message=request.args.get("message"),
        )

    @app.route("/configuracoes/fluxos/templates/novo", methods=["GET", "POST"])
    @login_required
    def novo_template_fluxo():
        blocked = _guard()
        if blocked:
            return blocked

        if request.method == "GET":
            blank = {
                "id": None,
                "name": "",
                "stages": [
                    {"name": "À fazer", "kind": "work", "default_kind": None,
                     "default_user_id": None, "default_product_id": None,
                     "default_days": 1, "optional": False},
                    {"name": "Finalizada", "kind": "final", "default_kind": None,
                     "default_user_id": None, "default_product_id": None,
                     "default_days": 0, "optional": False},
                ],
            }
            return _render_template_form(blank)

        name = request.form.get("name", "")
        stages = _read_template_form(request.form)
        error = fs.validate_template(name, stages)

        if error:
            return _render_template_form(
                {"id": None, "name": name, "stages": stages}, error, 400
            )

        fs.save_template(None, name, stages, current_user_id())

        return _back("Template criado. Crie um board a partir dele para usar.")

    @app.route(
        "/configuracoes/fluxos/templates/<uuid:template_id>/editar",
        methods=["GET", "POST"],
    )
    @login_required
    def editar_template_fluxo(template_id):
        blocked = _guard()
        if blocked:
            return blocked

        template = fs.get_template(template_id)

        if not template:
            return _back("Template não encontrado.")

        if request.method == "GET":
            return _render_template_form(template)

        name = request.form.get("name", "")
        stages = _read_template_form(request.form)
        error = fs.validate_template(name, stages)

        if error:
            return _render_template_form(
                {**template, "name": name, "stages": stages}, error, 400
            )

        fs.save_template(template["id"], name, stages, current_user_id())

        return _back(
            "Template salvo. Os boards que já existem continuam com as "
            "etapas que tinham; os novos usam o template atualizado."
        )

    @app.route(
        "/configuracoes/fluxos/templates/<uuid:template_id>/duplicar",
        methods=["POST"],
    )
    @login_required
    def duplicar_template_fluxo(template_id):
        blocked = _guard()
        if blocked:
            return blocked

        template = fs.get_template(template_id)

        if not template:
            return _back("Template não encontrado.")

        new_id = fs.duplicate_template(template, current_user_id())

        return redirect(url_for("editar_template_fluxo", template_id=new_id))

    @app.route(
        "/configuracoes/fluxos/templates/<uuid:template_id>/arquivar",
        methods=["POST"],
    )
    @login_required
    def arquivar_template_fluxo(template_id):
        blocked = _guard()
        if blocked:
            return blocked

        template = fs.get_template(template_id)

        if not template:
            return _back("Template não encontrado.")

        archived = not template["is_archived"]
        fs.set_template_archived(template["id"], archived)

        return _back(
            "Template arquivado: não aparece mais para novos boards."
            if archived else "Template reativado."
        )

    @app.route(
        "/configuracoes/fluxos/templates/<uuid:template_id>/excluir",
        methods=["POST"],
    )
    @login_required
    def excluir_template_fluxo(template_id):
        blocked = _guard()
        if blocked:
            return blocked

        if fs.delete_template(template_id):
            return _back("Template excluído.")

        return _back(
            "Este template é usado por um board e não pode ser excluído. "
            "Arquive para tirá-lo da lista de novos boards."
        )

    @app.route("/configuracoes/fluxos/boards/novo", methods=["POST"])
    @login_required
    def novo_board():
        blocked = _guard()
        if blocked:
            return blocked

        name = " ".join(request.form.get("name", "").split())
        template = fs.get_template(request.form.get("template_id", ""))

        if not name:
            return _back("Dê um nome ao board.")

        if not template or template["is_archived"]:
            return _back("Escolha um template ativo para o board.")

        fs.create_board(
            name[:fs.MAX_TEMPLATE_NAME_LENGTH],
            template,
            request.form.get("product_id") or None,
            request.form.get("is_default") == "1",
        )

        return _back(f"Board {name} criado com as etapas de {template['name']}.")

    @app.route("/configuracoes/fluxos/boards/<uuid:board_id>", methods=["POST"])
    @login_required
    def editar_board(board_id):
        blocked = _guard()
        if blocked:
            return blocked

        board = fs.get_board(board_id)

        if not board:
            return _back("Board não encontrado.")

        name = " ".join(request.form.get("name", "").split()) or board["name"]
        archived = request.form.get("is_archived") == "1"

        if archived and board["is_default"]:
            return _back(
                "Escolha outro board como padrão antes de arquivar este."
            )

        fs.update_board(
            board["id"],
            name[:fs.MAX_TEMPLATE_NAME_LENGTH],
            request.form.get("product_id") or None,
            request.form.get("is_default") == "1",
            archived,
        )

        return _back(f"Board {name} salvo.")
