"""
Permissões baseadas no papel do usuário logado.

O papel fica na sessão e é carregado no login, então uma troca de
papel só vale a partir do próximo login do usuário.
"""

from flask import session

from services.user_service import TEAM_MANAGER_ROLES


def current_user_id():
    return str(session.get("user_id")) if session.get("user_id") else None


def is_admin():
    return session.get("user_role") == "admin"


def can_manage_team():
    """Admin e coordenador enxergam e gerenciam a operação inteira."""
    return session.get("user_role") in TEAM_MANAGER_ROLES
