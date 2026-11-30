"""
Permissões baseadas no papel do usuário logado.

O papel fica na sessão e é carregado no login, então uma troca de
papel só vale a partir do próximo login do usuário.
"""

from flask import session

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


def can_edit_directly():
    """
    Ticket #8: muda responsáveis, prazos, etapas e aprovador sem pedir
    aprovação (admin, coordenador e supervisor).
    """
    return session.get("user_role") in DIRECT_EDIT_ROLES
