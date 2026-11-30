"""
Rotas do Google Ads: conexão de cada cliente e a aba Google Ads do
Overview.

  /clientes/<id>/google-ads/conectar      autorizar no Google
  /clientes/<id>/google-ads/contas        escolher as contas do cliente
  /clientes/<id>/google-ads/desconectar   remover a conexão
  /overview/google                        aba Google Ads do Overview
  /api/overview/google/refresh            sincronizar com o Google Ads

O Google só devolve o usuário para os endereços cadastrados, então o
retorno da autorização passa pelo callback único do Google
(routes/agenda.py), que reconhece o state com STATE_PREFIX e chama
finish_google_ads_connection.
"""

import secrets
from datetime import datetime, timedelta

from flask import jsonify, redirect, render_template, request, session, url_for

from services.client_report_service import default_period, parse_period
from services.client_service import get_client
from services.google_ads_metrics import build_summary
from services.google_ads_overview_service import (
    get_campaigns,
    get_google_overview,
    refresh_google_overview,
)
from services.google_ads_service import (
    GoogleAdsError,
    build_authorization_url,
    disconnect_client,
    exchange_code,
    format_customer_id,
    get_client_connection,
    get_selected_account_ids,
    list_ad_accounts,
    save_connection,
    save_selected_accounts,
)
from services.google_calendar_service import callback_host
from services.overview_metrics import requested_columns
from services.task_service import APP_TZ

# Os states do login e da Agenda são token_urlsafe, que nunca tem ponto.
STATE_PREFIX = "ads."


def _back_to_client(client_id, message=None, error=None):
    return redirect(url_for(
        "editar_cliente",
        client_id=client_id,
        google_ads_message=message,
        google_ads_error=error,
    ))


def finish_google_ads_connection():
    """Retorno do Google na conexão do Google Ads de um cliente."""
    context = session.pop("google_ads_oauth", None) or {}
    received_state = request.args.get("state") or ""

    if "user_id" not in session:
        return redirect(url_for("login"))

    if not context or not secrets.compare_digest(
        context.get("state", ""), received_state
    ):
        return redirect(url_for(
            "clientes",
            message="A autorização do Google Ads expirou ou é inválida. "
                    "Tente conectar de novo.",
        ))

    client_id = context["client_id"]

    if request.args.get("error") or not request.args.get("code"):
        return _back_to_client(
            client_id, error="A autorização do Google Ads foi cancelada."
        )

    try:
        refresh_token, email = exchange_code(request.args["code"])
        save_connection(client_id, refresh_token, email)

    except GoogleAdsError as exc:
        return _back_to_client(client_id, error=str(exc))

    except Exception as exc:
        print(f"ERRO NA CONEXÃO COM O GOOGLE ADS: {exc}")
        return _back_to_client(
            client_id, error="Não foi possível conectar o Google Ads."
        )

    return redirect(url_for("selecionar_contas_google_ads", client_id=client_id))


def _overview_period():
    """Período da tela e o anterior, de mesma duração (como na aba Meta)."""
    since, until = parse_period(
        request.args.get("since"), request.args.get("until")
    ) or default_period()

    previous_until = since - timedelta(days=1)
    previous_since = previous_until - (until - since)

    return since, until, previous_since, previous_until


def _period_label(since, until):
    return f"{since.strftime('%d/%m/%Y')} - {until.strftime('%d/%m/%Y')}"


def register_google_ads_routes(app, login_required):

    app.add_template_filter(format_customer_id, "google_customer_id")

    # ========================================================
    # CONEXÃO DO CLIENTE
    # ========================================================

    @app.route("/clientes/<uuid:client_id>/google-ads/conectar")
    @login_required
    def conectar_google_ads_cliente(client_id):
        if not get_client(client_id):
            return redirect(url_for("clientes", message="Cliente não encontrado."))

        # O Google devolve o usuário sempre para o endereço cadastrado.
        # Começar em outro endereço perderia a sessão no retorno.
        host = callback_host()

        if host and host != request.host:
            return _back_to_client(
                client_id,
                error=f"A conexão com o Google só funciona pelo endereço "
                      f"{host}. Abra o sistema por lá para conectar ou "
                      f"reconectar este cliente.",
            )

        state = STATE_PREFIX + secrets.token_urlsafe(32)
        session["google_ads_oauth"] = {
            "state": state,
            "client_id": str(client_id),
        }

        try:
            return redirect(build_authorization_url(state))
        except GoogleAdsError as exc:
            return _back_to_client(client_id, error=str(exc))

    @app.route(
        "/clientes/<uuid:client_id>/google-ads/contas",
        methods=["GET", "POST"],
    )
    @login_required
    def selecionar_contas_google_ads(client_id):
        client = get_client(client_id)

        if not client:
            return redirect(url_for("clientes", message="Cliente não encontrado."))

        try:
            connection = get_client_connection(client_id, include_token=True)

            if not connection:
                raise GoogleAdsError(
                    "Conecte o Google Ads antes de escolher as contas."
                )

            accounts = list_ad_accounts(connection["refresh_token"])

            if request.method == "POST":
                save_selected_accounts(
                    client_id,
                    connection["id"],
                    accounts,
                    request.form.getlist("account_ids"),
                )

                return _back_to_client(
                    client_id,
                    message="Contas do Google Ads vinculadas com sucesso.",
                )

            selected_account_ids = get_selected_account_ids(client_id)

        except GoogleAdsError as exc:
            return _back_to_client(client_id, error=str(exc))

        except Exception as exc:
            print(f"ERRO AO LISTAR CONTAS GOOGLE ADS: {exc}")
            return _back_to_client(
                client_id,
                error="Não foi possível listar as contas do Google Ads.",
            )

        return render_template(
            "google_ads_accounts.html",
            active_page="clientes",
            client=client,
            accounts=accounts,
            connection=connection,
            selected_account_ids=selected_account_ids,
        )

    @app.route(
        "/clientes/<uuid:client_id>/google-ads/desconectar",
        methods=["POST"],
    )
    @login_required
    def desconectar_google_ads_cliente(client_id):
        try:
            disconnect_client(client_id)
        except Exception as exc:
            print(f"ERRO AO DESCONECTAR GOOGLE ADS: {exc}")
            return _back_to_client(
                client_id, error="Não foi possível remover a conexão Google Ads."
            )

        return _back_to_client(
            client_id, message="Conexão Google Ads removida com sucesso."
        )

    # ========================================================
    # ABA GOOGLE ADS DO OVERVIEW
    # ========================================================

    @app.route("/overview/google")
    @login_required
    def overview_google():
        since, until, previous_since, previous_until = _overview_period()

        page = {
            "active_page": "overview",
            "since": since.isoformat(),
            "until": until.isoformat(),
            "period_label": _period_label(since, until),
            "previous_period_label": _period_label(
                previous_since, previous_until
            ),
        }

        try:
            overview = get_google_overview(
                since, until, previous_since, previous_until
            )
        except Exception as exc:
            print(f"ERRO AO CARREGAR O OVERVIEW GOOGLE ADS: {exc}")

            return render_template(
                "overview_google.html",
                **page,
                error="Não foi possível carregar as contas do Google Ads.",
                accounts=[],
            )

        accounts = overview["accounts"]
        synced_at = overview["synced_at"]

        return render_template(
            "overview_google.html",
            **page,
            error=None,
            accounts=accounts,
            columns=overview["columns"],
            gestores=overview["gestores"],
            summary=build_summary(
                [account["totals"] for account in accounts],
                [account["previous"] for account in accounts],
            ),
            status_counts={
                status: sum(
                    1 for account in accounts
                    if account["kpi"]["status"]["class"] == status
                )
                for status in ("healthy", "warning", "critical")
            },
            yesterday=overview["yesterday"],
            synced_at=synced_at.astimezone(APP_TZ) if synced_at else None,
            age_minutes=(
                int((datetime.now(APP_TZ) - synced_at).total_seconds() // 60)
                if synced_at
                else None
            ),
            is_stale=overview["is_stale"],
            sync_errors=overview["errors"],
        )

    @app.route("/api/overview/google/refresh", methods=["POST"])
    @login_required
    def api_refresh_google_overview():
        """
        Chamado pela própria tela: em segundo plano quando os dados estão
        velhos, ou pelo botão "Atualizar agora" (force).
        """

        # Cabeçalho que um formulário de outro site não consegue enviar.
        if request.headers.get("X-Requested-With") != "fetch":
            return jsonify({"success": False, "error": "Forbidden"}), 403

        payload = request.get_json(silent=True) or {}
        period = parse_period(payload.get("since"), payload.get("until"))

        try:
            result = refresh_google_overview(
                since=period[0] if period else None,
                force=bool(payload.get("force")),
            )

            return jsonify({"success": True, **result}), 200

        except Exception as exc:
            print(f"ERRO AO ATUALIZAR OVERVIEW GOOGLE ADS: {exc}")

            return jsonify({
                "success": False,
                "error": "Não foi possível atualizar os dados do Google Ads.",
            }), 500

    @app.route("/api/overview/google/campaigns", methods=["POST"])
    @login_required
    def api_google_overview_campaigns():
        """
        Campanhas de uma conta (botão "Detalhar" do Overview), buscadas
        no Google na hora, já como linhas da tabela.
        """
        if request.headers.get("X-Requested-With") != "fetch":
            return jsonify({"success": False, "error": "Forbidden"}), 403

        payload = request.get_json(silent=True) or {}
        period = parse_period(payload.get("since"), payload.get("until"))
        columns = requested_columns(payload.get("columns"))

        if not period or columns is None:
            return jsonify({"success": False, "error": "Pedido inválido."}), 400

        try:
            campaigns = get_campaigns(
                str(payload.get("account_id") or ""),
                str(payload.get("client_id") or ""),
                *period,
                columns,
            )

        except GoogleAdsError as exc:
            return jsonify({"success": False, "error": str(exc)}), 502

        except Exception as exc:
            print(f"ERRO AO DETALHAR CAMPANHAS DO GOOGLE ADS: {exc}")

            return jsonify({
                "success": False,
                "error": "Não foi possível buscar as campanhas no Google Ads.",
            }), 500

        if campaigns is None:
            return jsonify({
                "success": False,
                "error": "Conta não encontrada no Overview.",
            }), 404

        return jsonify({
            "success": True,
            "count": len(campaigns),
            "html": render_template(
                "components/overview_google_campaign_rows.html",
                campaigns=campaigns,
                columns=columns,
            ),
        }), 200
