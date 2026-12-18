"""
Permissões baseadas no papel do usuário logado.

O papel fica na sessão e é carregado no login, então uma troca de
papel só vale a partir do próximo login do usuário.
"""

from flask import g, session

from services.auth_service import get_db_connection

from services.user_service import DIRECT_EDIT_ROLES, TEAM_MANAGER_ROLES


def current_user_id():
    return str(session.get("user_id")) if session.get("user_id") else None


def current_role():
    return session.get("user_role")


def is_admin():
    return session.get("user_role") == "admin"


def can_manage_team():
    """Admin, coordenador e supervisor enxergam e gerenciam a operação."""
    return session.get("user_role") in TEAM_MANAGER_ROLES


def has_supervisor():
    """A pessoa logada tem supervisor definido (Configurações > Usuários)."""
    if "has_supervisor" not in g:
        user_id = current_user_id()
        value = False
        if user_id:
            try:
                with get_db_connection() as conn:
                    with conn.cursor() as cur:
                        cur.execute(
                            """
                            SELECT 1
                            FROM users u
                            JOIN users s ON s.id = u.supervisor_id AND s.is_active
                            WHERE u.id = %s AND s.id <> u.id
                            """,
                            (user_id,),
                        )
                        value = cur.fetchone() is not None
            except Exception as exc:  # noqa: BLE001
                print(f"ERRO AO LER O SUPERVISOR: {exc}")
        g.has_supervisor = value
    return g.has_supervisor


def can_edit_directly():
    """
    Ticket #8: muda responsáveis, prazos, etapas e aprovador sem pedir
    aprovação (admin, coordenador e supervisor). Quem tem supervisor
    definido pede aprovação a ele, mesmo sendo administrador: prorrogar
    um prazo, por exemplo, só vale depois que o supervisor aprova.
    """
    return session.get("user_role") in DIRECT_EDIT_ROLES and not has_supervisor()
