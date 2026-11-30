"""
Rota do Pace de investimento.

  /pace   orçamento x gasto de cada cliente, semana a semana, no mês

Filtros na URL: ?mes=AAAA-MM (o mês atual ou o anterior) e
?gestor=<id>. O cálculo fica em services/pace_metrics.py e a leitura do
banco em services/pace_service.py.
"""

from flask import render_template, request

from services.pace_metrics import (
    budget_input_value,
    format_brl,
    format_diff,
    is_valid_month,
)
from services.pace_service import available_months, get_pace
from services.task_service import APP_TZ, is_uuid
from services.user_service import list_active_users

MONTH_NAMES = (
    "janeiro", "fevereiro", "março", "abril", "maio", "junho", "julho",
    "agosto", "setembro", "outubro", "novembro", "dezembro",
)


def month_label(day):
    return f"{MONTH_NAMES[day.month - 1]} de {day.year}"


def register_pace_routes(app, login_required):

    app.add_template_filter(format_brl, "brl")
    app.add_template_filter(format_diff, "brl_diff")
    app.add_template_filter(budget_input_value, "budget_input")
    app.add_template_filter(month_label, "month_label")

    @app.route("/pace")
    @login_required
    def pace_investimento():
        months = available_months()

        selected = is_valid_month(request.args.get("mes"))

        if selected not in months:
            selected = months[0]

        gestor = request.args.get("gestor", "").strip()

        if not is_uuid(gestor):
            gestor = ""

        try:
            data = get_pace(selected, gestor or None)
            error = None
        except Exception as exc:
            print(f"ERRO AO CARREGAR O PACE: {exc}")
            data = None
            error = "Não foi possível carregar o pace. Tente novamente."

        try:
            gestores = list_active_users()
        except Exception as exc:
            print(f"ERRO AO LISTAR GESTORES DO PACE: {exc}")
            gestores = []

        synced_at = data["synced_at"] if data else None

        return render_template(
            "pace.html",
            active_page="pace",
            pace=data,
            error=error,
            months=months,
            selected_month=selected,
            gestores=gestores,
            selected_gestor=gestor,
            synced_at=synced_at.astimezone(APP_TZ) if synced_at else None,
        )
