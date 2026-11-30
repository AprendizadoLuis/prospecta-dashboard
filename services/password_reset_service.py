"""
Redefinição de senha sem envio de e-mail.

  1. Na tela de login a pessoa informa o e-mail em "Esqueceu sua senha?".
     O pedido fica marcado no cadastro dela.
  2. Um administrador gera um link de uso único em Configurações >
     Usuários e permissões, e o repassa à pessoa.
  3. A pessoa abre o link e define a nova senha.

Só o hash do token fica no banco. O link vale 24 horas e uma única vez.
"""

import hashlib
import secrets
from datetime import datetime, timedelta, timezone

from werkzeug.security import generate_password_hash

from services.auth_service import get_db_connection

TOKEN_VALID_HOURS = 24

MIN_PASSWORD_LENGTH = 8
MAX_PASSWORD_LENGTH = 200


def _hash(token):
    return hashlib.sha256(token.encode()).hexdigest()


def validate_new_password(password, confirmation):
    """Retorna a mensagem de erro ou None quando a senha é válida."""
    if len(password or "") < MIN_PASSWORD_LENGTH:
        return f"A senha deve ter pelo menos {MIN_PASSWORD_LENGTH} caracteres."

    if len(password) > MAX_PASSWORD_LENGTH:
        return "A senha é longa demais."

    if password != confirmation:
        return "As senhas não coincidem."

    return None


def request_password_reset(email):
    """
    Marca o pedido de nova senha, se o e-mail for de um usuário ativo.

    Não devolve nada: a tela responde igual existindo ou não a conta,
    para não revelar quais e-mails estão cadastrados.
    """
    email = (email or "").strip().lower()

    if not email:
        return

    with get_db_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                UPDATE users
                SET password_reset_requested_at = now()
                WHERE LOWER(email) = %s
                  AND is_active = TRUE
                """,
                (email,),
            )

        conn.commit()


def create_reset_token(user_id, created_by):
    """
    Gera o token de uso único e devolve o valor em texto puro, que só
    existe neste momento. Links anteriores do usuário deixam de valer.
    """
    token = secrets.token_urlsafe(32)

    expires_at = datetime.now(timezone.utc) + timedelta(
        hours=TOKEN_VALID_HOURS
    )

    with get_db_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                UPDATE password_reset_tokens
                SET used_at = now()
                WHERE user_id = %s
                  AND used_at IS NULL
                """,
                (user_id,),
            )

            cur.execute(
                """
                INSERT INTO password_reset_tokens (
                    user_id, token_hash, expires_at, created_by
                )
                VALUES (%s, %s, %s, %s)
                """,
                (user_id, _hash(token), expires_at, created_by),
            )

            cur.execute(
                """
                UPDATE users
                SET password_reset_requested_at = NULL
                WHERE id = %s
                """,
                (user_id,),
            )

        conn.commit()

    return token


def get_token_user(token):
    """Usuário dono de um token válido: {"id", "name", "email"} ou None."""
    with get_db_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT u.id, u.name, u.email
                FROM password_reset_tokens t
                JOIN users u ON u.id = t.user_id
                WHERE t.token_hash = %s
                  AND t.used_at IS NULL
                  AND t.expires_at > now()
                  AND u.is_active = TRUE
                """,
                (_hash(token or ""),),
            )
            row = cur.fetchone()

    if not row:
        return None

    return {"id": str(row[0]), "name": row[1], "email": row[2]}


def reset_password(token, password):
    """
    Troca a senha e inutiliza o token, tudo na mesma transação.
    Retorna False se o token não for mais válido.
    """
    with get_db_connection() as conn:
        with conn.cursor() as cur:
            # O token é consumido primeiro: dois envios simultâneos do
            # formulário não trocam a senha duas vezes.
            cur.execute(
                """
                UPDATE password_reset_tokens t
                SET used_at = now()
                FROM users u
                WHERE u.id = t.user_id
                  AND t.token_hash = %s
                  AND t.used_at IS NULL
                  AND t.expires_at > now()
                  AND u.is_active = TRUE
                RETURNING t.user_id
                """,
                (_hash(token or ""),),
            )
            row = cur.fetchone()

            if not row:
                conn.rollback()
                return False

            cur.execute(
                """
                UPDATE users
                SET
                    password_hash = %s,
                    password_reset_requested_at = NULL,
                    updated_at = now()
                WHERE id = %s
                """,
                (generate_password_hash(password), row[0]),
            )

        conn.commit()

    return True
