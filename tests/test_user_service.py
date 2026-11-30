from decimal import Decimal

import pytest

from services.user_service import validate_new_user


def new_user(**overrides):
    data = {
        "name": "Nova Pessoa",
        "email": "nova@empresa.com",
        "role": "user",
        "password": "senha-provisoria",
        "weekly_capacity_hours": Decimal("40.0"),
    }
    data.update(overrides)
    return data


def test_valid_new_user_has_no_error():
    assert validate_new_user(new_user()) is None


@pytest.mark.parametrize("role", ["admin", "coordenador", "user"])
def test_every_assignable_role_is_accepted(role):
    assert validate_new_user(new_user(role=role)) is None


@pytest.mark.parametrize(
    "field, value",
    [
        ("name", ""),
        ("email", ""),
        ("email", "sem-arroba"),
        ("email", "@empresa.com"),
        ("email", "nome@semponto"),
        ("email", "com espaco@empresa.com"),
        ("role", ""),
        ("role", "dono"),
        # 'manager' existe no banco, mas não é um papel atribuível.
        ("role", "manager"),
        ("password", ""),
        ("password", "1234567"),
        ("weekly_capacity_hours", None),
    ],
)
def test_invalid_new_user_is_rejected(field, value):
    assert validate_new_user(new_user(**{field: value})) is not None
