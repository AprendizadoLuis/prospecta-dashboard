"""
Serviço de Usuários: equipe, papéis e capacidade semanal.
"""

from decimal import Decimal, InvalidOperation

from psycopg.rows import dict_row
from werkzeug.security import generate_password_hash

from services.auth_service import get_db_connection


# Papéis que podem ser atribuídos pela tela de Configurações.
# 'user' é o gestor de tráfego. Social media e designer têm as mesmas
# permissões dele; o tipo define o produto que já vem marcado nas
# tarefas que a pessoa cria (products.default_role).
USER_ROLES = {
    "admin": "Administrador",
    "coordenador": "Coordenador",
    "user": "Gestor de tráfego",
    "social_media": "Social media",
    "designer": "Designer",
    # Ticket #8: o código 'manager' já existia na constraint do banco.
    "manager": "Supervisor",
}

ROLE_LABELS = dict(USER_ROLES)

# Papéis que enxergam e gerenciam a operação inteira.
TEAM_MANAGER_ROLES = {"admin", "coordenador", "manager"}

# Ticket #8: quem altera responsáveis, prazos e etapas direto. Os
# demais fazem um pedido de alteração para o supervisor aprovar
# (services/change_request_service.py).
DIRECT_EDIT_ROLES = {"admin", "coordenador", "manager"}

DEFAULT_WEEKLY_CAPACITY = Decimal("40")
MAX_WEEKLY_CAPACITY = Decimal("168")


def parse_weekly_capacity(value):
    """Aceita '40', '37,5' e '37.5'. Retorna None quando inválido."""
    if value is None:
        return None

    text = str(value).strip().replace(",", ".")

    if not text:
        return None

    try:
        hours = Decimal(text)
    except InvalidOperation:
        return None

    if not hours.is_finite():
        return None

    if hours < 0 or hours > MAX_WEEKLY_CAPACITY:
        return None

    return hours.quantize(Decimal("0.1"))


def _serialize_user(row):
    return {
        "id": str(row["id"]),
        "name": row["name"],
        "email": row["email"],
        "role": row["role"],
        "role_label": ROLE_LABELS.get(row["role"], row["role"]),
        "avatar_url": row["avatar_url"],
        "weekly_capacity_hours": row["weekly_capacity_hours"],
    }


def list_active_users():
    with get_db_connection() as conn:
        with conn.cursor(row_factory=dict_row) as cur:
            cur.execute("""
                SELECT
                    id,
                    name,
                    email,
                    role,
                    avatar_url,
                    weekly_capacity_hours
                FROM users
                WHERE is_active = TRUE
                ORDER BY name
            """)
            rows = cur.fetchall()

    return [_serialize_user(row) for row in rows]


def get_active_user(user_id):
    with get_db_connection() as conn:
        with conn.cursor(row_factory=dict_row) as cur:
            cur.execute(
                """
                SELECT
                    id,
                    name,
                    email,
                    role,
                    avatar_url,
                    weekly_capacity_hours
                FROM users
                WHERE id = %s
                  AND is_active = TRUE
                """,
                (user_id,),
            )
            row = cur.fetchone()

    return _serialize_user(row) if row else None


def update_user_name(user_id, name):
    with get_db_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                UPDATE users
                SET
                    name = %s,
                    updated_at = now()
                WHERE id = %s
                """,
                (name, user_id),
            )

        conn.commit()


def update_user_capacity(user_id, weekly_capacity_hours):
    with get_db_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                UPDATE users
                SET
                    weekly_capacity_hours = %s,
                    updated_at = now()
                WHERE id = %s
                """,
                (weekly_capacity_hours, user_id),
            )

        conn.commit()


# ============================================================
# GESTÃO DE USUÁRIOS (somente admin)
# ============================================================

MIN_PASSWORD_LENGTH = 8


def validate_new_user(data):
    """Retorna a mensagem de erro ou None quando os dados são válidos."""
    if not data.get("name"):
        return "Informe o nome do colaborador."

    email = data.get("email") or ""
    local, _, domain = email.partition("@")

    if not local or "." not in domain or " " in email:
        return "Informe um e-mail válido."

    if data.get("role") not in USER_ROLES:
        return "Selecione um papel válido."

    if data.get("weekly_capacity_hours") is None:
        return "Informe uma capacidade semanal entre 0 e 168 horas."

    if len(data.get("password") or "") < MIN_PASSWORD_LENGTH:
        return (
            f"A senha provisória deve ter pelo menos "
            f"{MIN_PASSWORD_LENGTH} caracteres."
        )

    return None


def list_users():
    """Todos os usuários, ativos primeiro."""
    with get_db_connection() as conn:
        with conn.cursor(row_factory=dict_row) as cur:
            cur.execute("""
                SELECT
                    id,
                    name,
                    email,
                    role,
                    is_active,
                    avatar_url,
                    weekly_capacity_hours,
                    created_at,
                    password_reset_requested_at,
                    supervisor_id
                FROM users
                ORDER BY is_active DESC, name
            """)
            rows = cur.fetchall()

    return [
        {
            **_serialize_user(row),
            "is_active": row["is_active"],
            "created_at": row["created_at"],
            # Pediu uma nova senha na tela de login e ainda não recebeu o link.
            "password_reset_requested": bool(
                row["password_reset_requested_at"]
            ),
            # Ticket #8: quem aprova os pedidos de alteração da pessoa.
            "supervisor_id": (
                str(row["supervisor_id"]) if row.get("supervisor_id") else None
            ),
        }
        for row in rows
    ]


def get_user(user_id):
    with get_db_connection() as conn:
        with conn.cursor(row_factory=dict_row) as cur:
            cur.execute(
                """
                SELECT
                    id,
                    name,
                    email,
                    role,
                    is_active,
                    avatar_url,
                    weekly_capacity_hours
                FROM users
                WHERE id = %s
                """,
                (user_id,),
            )
            row = cur.fetchone()

    if not row:
        return None

    return {**_serialize_user(row), "is_active": row["is_active"]}


def create_user_account(data):
    """
    Cria um usuário já ativo. `data` deve ter passado por validate_new_user.

    Retorna o id, ou None quando o e-mail já está cadastrado.
    """
    email = data["email"].strip().lower()

    with get_db_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT 1 FROM users WHERE LOWER(email) = %s",
                (email,),
            )

            if cur.fetchone():
                return None

            cur.execute(
                """
                INSERT INTO users (
                    name,
                    email,
                    password_hash,
                    role,
                    is_active,
                    weekly_capacity_hours
                )
                VALUES (%s, %s, %s, %s, TRUE, %s)
                RETURNING id
                """,
                (
                    data["name"],
                    email,
                    generate_password_hash(data["password"]),
                    data["role"],
                    data["weekly_capacity_hours"],
                ),
            )
            user_id = cur.fetchone()[0]

        conn.commit()

    return str(user_id)


def update_user_supervisor(user_id, supervisor_id):
    """Ticket #8: define (ou tira, com None) o supervisor da pessoa."""
    with get_db_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                UPDATE users
                SET supervisor_id = %s, updated_at = now()
                WHERE id = %s
                """,
                (supervisor_id, user_id),
            )

        conn.commit()


def update_user_access(user_id, role=None, is_active=None):
    """Altera o papel e/ou o acesso (ativo ou desativado) de um usuário."""
    with get_db_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                UPDATE users
                SET
                    role = COALESCE(%s, role),
                    is_active = COALESCE(%s, is_active),
                    updated_at = now()
                WHERE id = %s
                """,
                (role, is_active, user_id),
            )

        conn.commit()
