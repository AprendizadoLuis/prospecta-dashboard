"""
Modelos de tarefa (services/task_model_service.py).

  /configuracoes/modelos                      lista (admin e coordenador)
  /configuracoes/modelos/novo                 criar
  /configuracoes/modelos/<id>/editar          editar
  /configuracoes/modelos/<id>/duplicar        "Cópia de ..."
  /configuracoes/modelos/<id>/arquivar        arquivar / reativar
  /configuracoes/modelos/<id>/excluir         excluir (as tarefas ficam)
  /tarefas/modelos/iniciar                    iniciar um modelo para um
                                              cliente (qualquer usuário)
"""

import json
from datetime import date, datetime

from flask import redirect, render_template, request, url_for

from routes.permissions import can_manage_team, current_user_id, is_admin
from services import flow_service as fs
from services import task_model_service as tm
from services.auth_service import get_db_connection
from services.client_service import list_clients
from services.product_service import list_products
from services.subtask_service import MAX_SUBTASKS
from services.task_service import (
    APP_TZ,
    TASK_PRIORITIES,
    TASK_TYPES,
    UNPLANNED_REASONS,
    is_uuid,
)
from services.user_service import list_active_users


def _boards_for_editor(boards):
    return [
        {
            "id": board["id"],
            "name": board["name"],
            "stages": [
                {
                    "id": stage["id"],
                    "name": stage["name"],
                    "kind": stage["kind"],
                    "default_kind": stage["default_kind"],
                    "default_user_id": stage["default_user_id"],
                    "default_product_id": stage["default_product_id"],
                    "default_days": stage["default_days"],
                    "optional": stage["optional"],
                }
                for stage in board["stages"]
            ],
        }
        for board in boards
        if not board["is_archived"]
    ]


def _items_for_editor(items):
    return [
        {
            **item,
            "estimated_hours": (
                str(item["estimated_hours"]).rstrip("0").rstrip(".")
                if item.get("estimated_hours") is not None else ""
            ),
        }
        for item in items
    ]


def _read_items():
    try:
        raw = json.loads(request.form.get("items_json") or "[]")
    except ValueError:
        raw = []

    return [tm.clean_item(item) for item in raw if isinstance(raw, list)]


def register_task_model_routes(app, login_required):

    def _guard():
        if not can_manage_team():
            return redirect(url_for("home"))
        return None

    def _back(message):
        return redirect(url_for("modelos_configuracoes", message=message))

    def _render_form(model, error=None, status=200):
        boards = fs.list_boards()

        return render_template(
            "modelo_form.html",
            active_page="configuracoes",
            active_tab="modelos",
            model=model,
            editor_data={
                "items": _items_for_editor(model["items"]),
                "boards": _boards_for_editor(boards),
                "users": [
                    {"id": str(user["id"]), "name": user["name"]}
                    for user in sorted(list_active_users(), key=lambda u: u["name"])
                ],
                "products": [
                    {"id": str(product["id"]), "name": product["name"]}
                    for product in list_products()
                ],
                "task_types": TASK_TYPES,
                "priorities": TASK_PRIORITIES,
                "default_kinds": fs.DEFAULT_KINDS,
                "max_items": tm.MAX_MODEL_ITEMS,
                "max_checklist": MAX_SUBTASKS,
            },
            is_admin=is_admin(),
            error=error,
        ), status

    @app.route("/configuracoes/modelos")
    @login_required
    def modelos_configuracoes():
        blocked = _guard()
        if blocked:
            return blocked

        return render_template(
            "modelos.html",
            active_page="configuracoes",
            active_tab="modelos",
            models=tm.list_models(),
            is_admin=is_admin(),
            message=request.args.get("message"),
        )

    @app.route("/configuracoes/modelos/novo", methods=["GET", "POST"])
    @login_required
    def novo_modelo_tarefa():
        blocked = _guard()
        if blocked:
            return blocked

        if request.method == "GET":
            return _render_form(
                {"id": None, "name": "", "description": "", "items": []}
            )

        name = request.form.get("name", "")
        description = request.form.get("description", "")
        items = _read_items()
        error = tm.validate_model(name, items, fs.list_boards())

        if error:
            return _render_form(
                {"id": None, "name": name, "description": description, "items": items},
                error, 400,
            )

        tm.save_model(None, name, description, items, current_user_id())

        return _back("Modelo criado.")

    @app.route("/configuracoes/modelos/<uuid:model_id>/editar", methods=["GET", "POST"])
    @login_required
    def editar_modelo_tarefa(model_id):
        blocked = _guard()
        if blocked:
            return blocked

        model = tm.get_model(str(model_id))

        if not model:
            return _back("Modelo não encontrado.")

        if request.method == "GET":
            return _render_form(model)

        name = request.form.get("name", "")
        description = request.form.get("description", "")
        items = _read_items()
        error = tm.validate_model(name, items, fs.list_boards())

        if error:
            return _render_form(
                {**model, "name": name, "description": description, "items": items},
                error, 400,
            )

        tm.save_model(model["id"], name, description, items, current_user_id())

        return _back("Modelo salvo.")

    @app.route("/configuracoes/modelos/<uuid:model_id>/duplicar", methods=["POST"])
    @login_required
    def duplicar_modelo_tarefa(model_id):
        blocked = _guard()
        if blocked:
            return blocked

        model = tm.get_model(str(model_id))

        if not model:
            return _back("Modelo não encontrado.")

        tm.duplicate_model(model, current_user_id())

        return _back(f"Modelo duplicado: Cópia de {model['name']}.")

    @app.route("/configuracoes/modelos/<uuid:model_id>/arquivar", methods=["POST"])
    @login_required
    def arquivar_modelo_tarefa(model_id):
        blocked = _guard()
        if blocked:
            return blocked

        model = tm.get_model(str(model_id))

        if not model:
            return _back("Modelo não encontrado.")

        tm.set_model_archived(model["id"], not model["is_archived"])

        return _back(
            "Modelo reativado." if model["is_archived"] else "Modelo arquivado."
        )

    @app.route("/configuracoes/modelos/<uuid:model_id>/excluir", methods=["POST"])
    @login_required
    def excluir_modelo_tarefa(model_id):
        blocked = _guard()
        if blocked:
            return blocked

        tm.delete_model(str(model_id))

        return _back("Modelo excluído. As tarefas já criadas com ele continuam.")

    # --------------------------------------------------------
    # INICIAR UM MODELO
    # --------------------------------------------------------

    def _run_context(model, client_id, start):
        """Plano das tarefas do modelo para o cliente e a data."""
        boards = fs.list_boards()
        client, products = {}, {}

        with get_db_connection() as conn:
            client, products = fs.client_context(conn.cursor(), client_id)

        active = {str(user["id"]) for user in list_active_users()}

        return tm.plan_run(
            model, boards, client, products, current_user_id(), start, active
        )

    @app.route("/tarefas/modelos/iniciar", methods=["GET", "POST"])
    @login_required
    def iniciar_modelo_tarefa():
        source = request.form if request.method == "POST" else request.args
        models = tm.list_models(include_archived=False)
        clients = list_clients()
        model_id = source.get("modelo", "")
        client_id = source.get("cliente", "")
        planning = source.get("planning", "planned")
        reason = source.get("unplanned_reason", "")

        try:
            start = date.fromisoformat(source.get("inicio", ""))
        except ValueError:
            start = datetime.now(APP_TZ).date()

        model = tm.get_model(model_id) if is_uuid(model_id) else None
        client_ok = is_uuid(client_id) and any(c["id"] == client_id for c in clients)
        planned, error = None, None

        if model and model["is_archived"]:
            model = None

        if model and client_ok:
            planned = _run_context(model, client_id, start)

        if request.method == "POST":
            if not planned:
                error = "Escolha o modelo e o cliente."
            elif planning not in ("planned", "unplanned"):
                error = "Diga se as tarefas entraram no planejamento da semana."
            elif planning == "unplanned" and reason not in UNPLANNED_REASONS:
                error = "Escolha por que as tarefas surgiram durante a semana."
            else:
                active = {str(user["id"]) for user in list_active_users()}
                chosen, error = tm.apply_run_form(planned, request.form)

                if not error:
                    for item in chosen:
                        for stage in item["stages"]:
                            if (
                                stage["include"]
                                and stage["kind"] != "final"
                                and stage["responsible_id"] not in active
                            ):
                                error = (
                                    f"{item['title']}: responsável inválido "
                                    f"na etapa {stage['name']}."
                                )
                                break

                if not error:
                    created = tm.start_model(
                        model, chosen, client_id, start, current_user_id(),
                        planning=planning, unplanned_reason=reason,
                    )
                    count = len(created)
                    return redirect(url_for(
                        "tarefas",
                        cliente=client_id,
                        message=(
                            f"{count} tarefa{'s' if count != 1 else ''} criada"
                            f"{'s' if count != 1 else ''} a partir do modelo "
                            f"{model['name']}."
                        ),
                    ))

        return render_template(
            "modelo_iniciar.html",
            active_page="tarefas",
            models=models,
            clients=clients,
            model=model,
            client_id=client_id if client_ok else "",
            start=start,
            planned=planned,
            planning=planning,
            unplanned_reason=reason,
            users=sorted(list_active_users(), key=lambda u: u["name"]),
            unplanned_reasons=UNPLANNED_REASONS,
            form=request.form if request.method == "POST" else None,
            error=error,
            can_manage_team=can_manage_team(),
        ), (400 if error else 200)
