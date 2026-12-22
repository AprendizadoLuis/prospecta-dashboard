"""
Rotas de acesso que complementam o login e o cadastro do app.py:

  /esqueci-senha             pedir uma nova senha
  /redefinir-senha/<token>   definir a nova senha pelo link de uso único
  /login/google              entrar com a conta Google
"""

import secrets
import time
from datetime import timedelta

from flask import redirect, render_template, request, session, url_for

from services.auth_service import get_active_user_by_email, get_db_connection
from services.google_calendar_service import (
    GoogleCalendarError,
    build_login_url,
    callback_host,
    exchange_login_code,
)
from services.password_reset_service import (
    MIN_PASSWORD_LENGTH,
    get_token_user,
    request_password_reset,
    reset_password,
    validate_new_password,
)

# "Lembrar de mim": quanto tempo a sessão dura sem novo login.
REMEMBER_ME_DAYS = 30


def configure_sessions(app):
    app.config["PERMANENT_SESSION_LIFETIME"] = timedelta(
        days=REMEMBER_ME_DAYS
    )
    app.config["SESSION_COOKIE_HTTPONLY"] = True
    app.config["SESSION_COOKIE_SAMESITE"] = "Lax"


def start_user_session(user, remember=False):
    """
    Inicia a sessão do usuário autenticado.

    remember=True mantém o acesso por 30 dias neste navegador; sem ele,
    a sessão termina quando o navegador é fechado. Só o cookie assinado
    da sessão é guardado, nunca a senha.
    """
    session.clear()

    session.permanent = bool(remember)

    session["user_id"] = user["id"]
    session["user_name"] = user["name"]
    session["user_email"] = user["email"]
    session["user_role"] = user["role"]
    session["user_avatar_url"] = user.get("avatar_url")


ROLE_REFRESH_SECONDS = 60


def refresh_user_session():
    """
    Relê o papel do usuário no banco (no máximo uma vez por minuto): quem
    teve o acesso mudado não precisa sair e entrar de novo. Retorna False
    se o usuário foi desativado (a sessão é encerrada).
    """
    now = time.time()
    if now - (session.get("role_checked_at") or 0) < ROLE_REFRESH_SECONDS:
        return True
    try:
        with get_db_connection() as conn:
            row = conn.execute(
                "SELECT role, is_active FROM users WHERE id::text = %s",
                (str(session.get("user_id")),),
            ).fetchone()
    except Exception as exc:  # noqa: BLE001
        print(f"ERRO AO ATUALIZAR A SESSÃO: {exc}")
        return True
    session["role_checked_at"] = now
    if not row:
        return True
    role, is_active = row
    if not is_active:
        session.clear()
        return False
    if role and session.get("user_role") != role:
        session["user_role"] = role
    return True


def login_notice(error=None, message=None):
    """
    Leva um aviso para a tela de login. Fica na sessão (assinada), e
    não na URL, para ninguém montar um link com um texto falso.
    """
    if error:
        session["auth_error"] = error

    if message:
        session["auth_message"] = message

    return redirect(url_for("login"))


def pop_login_notice():
    """(erro, mensagem) deixados por login_notice(), consumidos uma vez."""
    return session.pop("auth_error", None), session.pop("auth_message", None)


def google_login_available():
    """O botão do Google só aparece onde o retorno do Google funciona."""
    return callback_host() == request.host


def finish_google_login(saved_state):
    """
    Retorno do Google no fluxo de login (chamado pelo callback único
    registrado no Google Cloud, em routes/agenda.py).
    """
    received_state = request.args.get("state") or ""
    remember = bool(session.pop("google_login_remember", False))

    def back(message):
        return login_notice(error=message)

    if not secrets.compare_digest(saved_state, received_state):
        return back("O login com o Google expirou. Tente de novo.")

    if request.args.get("error") or not request.args.get("code"):
        return back("O login com o Google foi cancelado.")

    try:
        email = exchange_login_code(request.args["code"])
    except GoogleCalendarError as exc:
        return back(str(exc))
    except Exception as exc:
        print(f"ERRO NO LOGIN COM GOOGLE: {exc}")
        return back("Não foi possível entrar com o Google.")

    user = get_active_user_by_email(email)

    # O Google só identifica a pessoa: a conta precisa existir e estar
    # ativa aqui. Nenhuma conta é criada por este caminho.
    if not user:
        return back(
            f"Não existe uma conta ativa para {email}. "
            "Peça o acesso a um administrador."
        )

    start_user_session(user, remember)

    return redirect(url_for("home"))


def register_auth_routes(app):

    configure_sessions(app)

    @app.route("/login/google")
    def login_google():
        if "user_id" in session:
            return redirect(url_for("home"))

        if not google_login_available():
            return login_notice(
                error="O login com o Google não está disponível "
                      "neste endereço."
            )

        state = secrets.token_urlsafe(32)

        session["google_login_state"] = state
        session["google_login_remember"] = request.args.get("lembrar") == "1"

        return redirect(build_login_url(state))

    @app.route("/esqueci-senha", methods=["GET", "POST"])
    def esqueci_senha():
        if "user_id" in session:
            return redirect(url_for("home"))

        sent = False
        email = ""

        if request.method == "POST":
            email = request.form.get("email", "").strip()

            try:
                request_password_reset(email)
            except Exception as exc:
                print(f"ERRO AO REGISTRAR PEDIDO DE NOVA SENHA: {exc}")

            # A resposta é a mesma existindo ou não a conta.
            sent = True

        return render_template(
            "esqueci_senha.html",
            sent=sent,
            email=email,
        )

    @app.route("/redefinir-senha/<token>", methods=["GET", "POST"])
    def redefinir_senha(token):
        try:
            user = get_token_user(token)
        except Exception as exc:
            print(f"ERRO AO VALIDAR LINK DE SENHA: {exc}")
            user = None

        if not user:
            return render_template(
                "redefinir_senha.html",
                invalid=True,
                error=None,
                user=None,
                min_password_length=MIN_PASSWORD_LENGTH,
            )

        error = None

        if request.method == "POST":
            password = request.form.get("password", "")

            error = validate_new_password(
                password, request.form.get("confirm_password", "")
            )

            if not error:
                if reset_password(token, password):
                    # Sessões abertas neste navegador terminam; a pessoa
                    # entra de novo com a senha nova.
                    session.clear()

                    return login_notice(
                        message="Senha redefinida. Entre com a nova senha."
                    )

                error = "Este link não é mais válido. Peça um novo."

        return render_template(
            "redefinir_senha.html",
            invalid=False,
            error=error,
            user=user,
            min_password_length=MIN_PASSWORD_LENGTH,
        )
