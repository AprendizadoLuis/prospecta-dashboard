"""
Rotas da Agenda: painel de tempo por cliente, conexão com o Google
Agenda e configuração de tipos de tarefa e gatilhos.

  /agenda                         painel
  /agenda/configuracoes           tipos e gatilhos (admin e coordenador)
  /integracoes/google/...         conectar e desconectar a agenda
"""

import secrets
from datetime import datetime, timedelta, timezone

from flask import (
    jsonify,
    redirect,
    render_template,
    request,
    session,
    url_for,
)

from routes.auth import finish_google_login
from routes.google_ads import STATE_PREFIX as GOOGLE_ADS_STATE_PREFIX
from routes.google_ads import finish_google_ads_connection
from routes.permissions import can_manage_team, current_user_id
from services.agenda_service import (
    add_client_trigger,
    clean_code,
    clean_trigger,
    client_category_chart,
    delete_client_trigger,
    get_agenda_panel,
    list_categories,
    list_clients_with_triggers,
    load_classifier,
    reclassify_events,
    save_category,
    set_category_active,
)
from services.google_calendar_service import (
    STALE_AFTER_MINUTES,
    GoogleCalendarError,
    build_authorization_url,
    callback_host,
    disconnect,
    exchange_code,
    is_configured,
    list_connections,
    save_connection,
    sync_calendars,
)
from services.task_metrics_service import PERIODS, resolve_period
from services.task_service import APP_TZ, is_uuid
from services.user_service import list_active_users


def _is_stale(connections):
    """Alguma agenda conectada sem sincronizar há mais de uma hora?"""
    limit = datetime.now(timezone.utc) - timedelta(
        minutes=STALE_AFTER_MINUTES
    )

    return any(
        connection["status"] == "connected"
        and (
            not connection["last_synced_at"]
            or connection["last_synced_at"] < limit
        )
        for connection in connections
    )


def register_agenda_routes(app, login_required):

    # ========================================================
    # PAINEL
    # ========================================================

    @app.route("/agenda")
    @login_required
    def agenda():
        now = datetime.now(APP_TZ)
        manager = can_manage_team()
        user_id = current_user_id()

        period = resolve_period(
            request.args.get("periodo", "this_month"),
            request.args.get("de"),
            request.args.get("ate"),
            now,
        )

        selected_gestores = [
            value for value in request.args.getlist("gestor")
            if is_uuid(value)
        ]
        selected_clients = [
            value for value in request.args.getlist("cliente")
            if is_uuid(value)
        ]

        # Gestor comum só enxerga a própria agenda.
        if manager:
            user_ids = selected_gestores or None
        else:
            user_ids = [user_id]
            selected_gestores = []

        panel = None
        users = []
        clients = []
        connections = []
        error = None

        try:
            panel = get_agenda_panel(
                period, user_ids, selected_clients or None
            )
            connections = list_connections(None if manager else [user_id])
            clients = list_clients_with_triggers()

            if manager:
                users = list_active_users()

        except Exception as exc:
            print(f"ERRO AO CARREGAR A AGENDA: {exc}")
            error = "Não foi possível carregar a agenda. Tente novamente."

        own_connection = next(
            (c for c in connections if c["user_id"] == user_id), None
        )

        connected_ids = {c["user_id"] for c in connections}

        return render_template(
            "agenda.html",
            active_page="agenda",
            active_tab="painel",
            can_manage_team=manager,
            panel=panel,
            chart=client_category_chart(panel) if panel else None,
            period=period,
            periods=PERIODS,
            users=users,
            clients=clients,
            selected_gestores=selected_gestores,
            selected_clients=selected_clients,
            connections=connections,
            own_connection=own_connection,
            # Gestores ativos que ainda não conectaram a agenda.
            not_connected=[
                user for user in users if user["id"] not in connected_ids
            ],
            google_configured=is_configured(),
            is_stale=_is_stale(connections),
            message=request.args.get("message"),
            error=error,
        )

    @app.route("/api/agenda/sync", methods=["POST"])
    @login_required
    def api_sync_agenda():
        """
        Chamado pela tela: sozinho quando os dados estão velhos, ou pelo
        botão "Sincronizar agora" (force).
        """

        # Cabeçalho que um formulário de outro site não consegue enviar.
        if request.headers.get("X-Requested-With") != "fetch":
            return jsonify({"success": False, "error": "Forbidden"}), 403

        payload = request.get_json(silent=True) or {}

        try:
            result = sync_calendars(
                load_classifier(),
                # Admin e coordenador atualizam as agendas de todos.
                user_ids=None if can_manage_team() else [current_user_id()],
                force=bool(payload.get("force")),
            )

            return jsonify({"success": True, **result}), 200

        except Exception as exc:
            print(f"ERRO AO SINCRONIZAR AGENDAS: {exc}")

            return jsonify({
                "success": False,
                "error": "Não foi possível sincronizar as agendas."
            }), 500

    # ========================================================
    # CONEXÃO COM O GOOGLE
    # ========================================================

    @app.route("/integracoes/google/conectar")
    @login_required
    def conectar_google_agenda():
        host = callback_host()

        if not host:
            return redirect(url_for(
                "agenda",
                message="A conexão com o Google Agenda ainda não foi "
                        "configurada no servidor.",
            ))

        # O Google devolve o usuário sempre para o endereço cadastrado.
        # Começar em outro endereço perderia a sessão no retorno.
        if host != request.host:
            return redirect(url_for(
                "agenda",
                message=f"A conexão com o Google só funciona pelo "
                        f"endereço {host}. Abra o sistema por lá.",
            ))

        state = secrets.token_urlsafe(32)
        session["google_oauth_state"] = state

        return redirect(build_authorization_url(state))

    # /oauth2callback é o endereço que já estava cadastrado no Google
    # Cloud para a máquina local.
    @app.route("/oauth2callback")
    @app.route("/integracoes/google/callback")
    def google_oauth_callback():
        # O Google só aceita os endereços de retorno cadastrados, então
        # o login com Google, a conexão da agenda e a do Google Ads de
        # cada cliente voltam pelo mesmo.
        if (request.args.get("state") or "").startswith(
            GOOGLE_ADS_STATE_PREFIX
        ):
            return finish_google_ads_connection()

        login_state = session.pop("google_login_state", None)

        if login_state:
            return finish_google_login(login_state)

        # A conexão da agenda exige estar logado.
        if "user_id" not in session:
            return redirect(url_for("login"))

        saved_state = session.pop("google_oauth_state", None)
        received_state = request.args.get("state") or ""

        if not saved_state or not secrets.compare_digest(
            saved_state, received_state
        ):
            return redirect(url_for(
                "agenda",
                message="A autorização do Google expirou ou é inválida. "
                        "Tente conectar de novo.",
            ))

        if request.args.get("error") or not request.args.get("code"):
            return redirect(url_for(
                "agenda",
                message="A autorização do Google foi cancelada.",
            ))

        try:
            refresh_token, email = exchange_code(request.args["code"])
            save_connection(current_user_id(), refresh_token, email)

            # Já traz os eventos para a pessoa ver o resultado na hora.
            sync_calendars(
                load_classifier(), [current_user_id()], force=True
            )

        except GoogleCalendarError as exc:
            return redirect(url_for("agenda", message=str(exc)))

        except Exception as exc:
            print(f"ERRO NA CONEXÃO COM O GOOGLE: {exc}")

            return redirect(url_for(
                "agenda",
                message="Não foi possível conectar o Google Agenda.",
            ))

        return redirect(url_for(
            "agenda",
            message=f"Google Agenda conectado ({email or 'conta Google'}).",
        ))

    @app.route("/integracoes/google/desconectar", methods=["POST"])
    @login_required
    def desconectar_google_agenda():
        try:
            disconnect(current_user_id())
            message = "Google Agenda desconectado."
        except Exception as exc:
            print(f"ERRO AO DESCONECTAR O GOOGLE: {exc}")
            message = "Não foi possível desconectar o Google Agenda."

        return redirect(url_for("agenda", message=message))

    # ========================================================
    # TIPOS DE TAREFA E GATILHOS (admin e coordenador)
    # ========================================================

    def _config_redirect(message):
        return redirect(url_for("agenda_configuracoes", message=message))

    def _after_change(message):
        """Toda mudança de regra reclassifica os eventos já copiados."""
        changed = reclassify_events()

        if changed:
            message += (
                f" {changed} evento{'s' if changed != 1 else ''} "
                f"reclassificado{'s' if changed != 1 else ''}."
            )

        return _config_redirect(message)

    @app.route("/agenda/configuracoes")
    @login_required
    def agenda_configuracoes():
        if not can_manage_team():
            return redirect(url_for("agenda"))

        try:
            categories = list_categories()
            clients = list_clients_with_triggers()
            error = None
        except Exception as exc:
            print(f"ERRO AO CARREGAR CONFIGURAÇÃO DA AGENDA: {exc}")
            categories = []
            clients = []
            error = "Não foi possível carregar a configuração."

        return render_template(
            "agenda_config.html",
            active_page="agenda",
            active_tab="configuracoes",
            can_manage_team=True,
            categories=categories,
            clients=clients,
            message=request.args.get("message"),
            error=error,
        )

    @app.route("/agenda/tipos", methods=["POST"])
    @login_required
    def criar_tipo_agenda():
        if not can_manage_team():
            return redirect(url_for("agenda"))

        code = clean_code(request.form.get("code"))
        name = " ".join(request.form.get("name", "").split())

        if not code:
            return _config_redirect(
                "Informe um código com até 10 letras ou números (ex.: REC)."
            )

        if not name or len(name) > 80:
            return _config_redirect("Informe o nome do tipo de tarefa.")

        if not save_category(code, name):
            return _config_redirect(f"O código {code} já existe.")

        return _after_change(f"Tipo [{code}] criado.")

    @app.route("/agenda/tipos/<uuid:category_id>/ativo", methods=["POST"])
    @login_required
    def alternar_tipo_agenda(category_id):
        if not can_manage_team():
            return redirect(url_for("agenda"))

        active = request.form.get("is_active") == "1"

        set_category_active(category_id, active)

        return _after_change(
            "Tipo reativado." if active else "Tipo desativado."
        )

    @app.route("/agenda/gatilhos", methods=["POST"])
    @login_required
    def criar_gatilho_agenda():
        if not can_manage_team():
            return redirect(url_for("agenda"))

        client_id = request.form.get("client_id", "")
        trigger = clean_trigger(request.form.get("trigger"))

        if not is_uuid(client_id):
            return _config_redirect("Cliente inválido.")

        if not trigger:
            return _config_redirect(
                "O gatilho precisa ter pelo menos 3 letras."
            )

        if not add_client_trigger(client_id, trigger):
            return _config_redirect("Este cliente já tem esse gatilho.")

        return _after_change(f"Gatilho \"{trigger}\" adicionado.")

    @app.route(
        "/agenda/gatilhos/<uuid:trigger_id>/excluir", methods=["POST"]
    )
    @login_required
    def excluir_gatilho_agenda(trigger_id):
        if not can_manage_team():
            return redirect(url_for("agenda"))

        delete_client_trigger(trigger_id)

        return _after_change("Gatilho removido.")
