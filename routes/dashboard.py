"""
Rotas do Painel de gestores (aba dentro de Tarefas).

Todas as métricas vêm de services/task_metrics_service.py.
"""

from datetime import datetime

from flask import redirect, render_template, request, url_for

from routes.permissions import can_manage_team, current_user_id
from services import flow_service as fs
from services.client_service import list_clients
from services.settings_service import get_settings
from services.sprint_service import (
    SPRINT_PERIODS,
    get_sprint,
    resolve_sprint_period,
)
from services.task_metrics_service import (
    FLAGS,
    LOAD_LEVELS,
    PERIODS,
    get_dashboard,
    get_gestor_detail,
    resolve_period,
)
from services.task_service import (
    APP_TZ,
    TASK_PRIORITIES,
    TASK_STATUSES,
    TASK_TYPES,
    is_uuid,
)
from services.user_service import list_active_users


def br_number(value, decimals=1):
    """12.5 -> '12,5' | 40.0 -> '40' | None -> '–'"""
    if value is None:
        return "–"

    text = f"{float(value):.{decimals}f}"

    if "." in text:
        text = text.rstrip("0").rstrip(".")

    return text.replace(".", ",")


def _choice(name, options):
    value = request.args.get(name, "").strip()

    return value if value in options else None


def _uuid_list(name):
    return [value for value in request.args.getlist(name) if is_uuid(value)]


def _parse_filters():
    return {
        "gestores": _uuid_list("gestor"),
        "clients": _uuid_list("cliente"),
        "task_type": _choice("tipo", TASK_TYPES),
        "status": _choice("status", TASK_STATUSES),
        "priority": _choice("prioridade", TASK_PRIORITIES),
        "flag": _choice("flag", FLAGS),
    }


def _parse_period(now):
    return resolve_period(
        request.args.get("periodo", "this_week"),
        request.args.get("de"),
        request.args.get("ate"),
        now,
    )


def _period_query(period):
    """Parâmetros de URL que preservam o período entre as telas."""
    query = {"periodo": period["key"]}

    if period["key"] == "custom":
        query["de"] = period["since"]
        query["ate"] = period["until"]

    return query


def register_dashboard_routes(app, login_required):

    app.add_template_filter(br_number, "br_number")

    @app.route("/tarefas/painel")
    @login_required
    def painel_tarefas():
        if not can_manage_team():
            return redirect(url_for("tarefas"))

        now = datetime.now(APP_TZ)
        filters = _parse_filters()
        period = _parse_period(now)

        users = []
        clients = []
        dashboard = None
        error = None

        try:
            users = list_active_users()
            clients = [
                client for client in list_clients()
                if client["status"] == "active"
            ]
            dashboard = get_dashboard(filters, period, get_settings(), now)
        except Exception as exc:
            print(f"ERRO AO CARREGAR PAINEL DE GESTORES: {exc}")
            error = "Não foi possível carregar o painel. Tente novamente."

        return render_template(
            "tasks_dashboard.html",
            active_page="tarefas",
            active_tab="painel",
            can_manage_team=True,
            dashboard=dashboard,
            filters=filters,
            period=period,
            periods=PERIODS,
            users=users,
            clients=clients,
            task_types=TASK_TYPES,
            task_statuses=TASK_STATUSES,
            task_priorities=TASK_PRIORITIES,
            flags=FLAGS,
            load_levels=LOAD_LEVELS,
            period_query=_period_query(period),
            error=error,
        )

    @app.route("/tarefas/painel/gestor/<uuid:gestor_id>")
    @login_required
    def painel_gestor(gestor_id):
        if not can_manage_team():
            return redirect(url_for("tarefas"))

        now = datetime.now(APP_TZ)
        period = _parse_period(now)

        detail = None
        error = None

        try:
            detail = get_gestor_detail(gestor_id, period, get_settings(), now)
        except Exception as exc:
            print(f"ERRO AO CARREGAR GESTOR {gestor_id}: {exc}")
            error = "Não foi possível carregar os dados do gestor."

        if not detail and not error:
            return redirect(url_for("painel_tarefas"))

        return render_template(
            "tasks_gestor.html",
            active_page="tarefas",
            active_tab="painel",
            can_manage_team=True,
            detail=detail,
            period=period,
            periods=PERIODS,
            flags=FLAGS,
            period_query=_period_query(period),
            error=error,
        )

    @app.route("/tarefas/sprint")
    @login_required
    def sprint_tarefas():
        """
        Dashboard de sprint (services/sprint_service.py). Admin e
        coordenador escolhem o responsável; os demais veem os próprios
        números.
        """
        now = datetime.now(APP_TZ)
        period = resolve_sprint_period(
            request.args.get("periodo", "this_week"),
            request.args.get("de"),
            request.args.get("ate"),
            now,
        )
        manager = can_manage_team()
        board_id = request.args.get("board", "").strip()
        person_id = request.args.get("responsavel", "").strip()

        if not is_uuid(board_id):
            board_id = None

        if not manager:
            person_id = current_user_id()
        elif not is_uuid(person_id):
            person_id = None

        users, boards, sprint, error = [], [], None, None

        try:
            users = list_active_users()
            boards = fs.list_boards()
            sprint = get_sprint(period, board_id, person_id, users)
        except Exception as exc:
            print(f"ERRO AO CARREGAR A DASHBOARD DE SPRINT: {exc}")
            error = "Não foi possível carregar a dashboard. Tente novamente."

        person = next(
            (user for user in users if str(user["id"]) == str(person_id)),
            None,
        )

        return render_template(
            "tasks_sprint.html",
            active_page="tarefas",
            active_tab="sprint",
            can_manage_team=manager,
            sprint=sprint,
            period=period,
            periods=SPRINT_PERIODS,
            boards=boards,
            board_id=board_id,
            users=users,
            person=person,
            person_id=person_id,
            error=error,
        )
