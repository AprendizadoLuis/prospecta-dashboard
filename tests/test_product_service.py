from unittest.mock import MagicMock

from services.product_service import (
    clean_product_name,
    parse_client_products,
    replace_client_products,
)

TRAFFIC = {
    "id": "p-traffic", "name": "Gestão de tráfego pago", "uses_client_manager": True,
}
SOCIAL = {"id": "p-social", "name": "Social media", "uses_client_manager": False}
CRM = {"id": "p-crm", "name": "Implementação de CRM", "uses_client_manager": False}
PRODUCTS = [TRAFFIC, SOCIAL, CRM]

ALEX = "user-alex"
USERS = {ALEX, "user-luis"}


def test_only_checked_products_are_saved():
    form = {"product_p-social": "1", "product_responsible_p-social": ALEX}

    assert parse_client_products(form, PRODUCTS, USERS) == ({"p-social": ALEX}, None)


def test_traffic_product_never_stores_a_responsible():
    # O responsável é o gestor do cliente, mesmo que algo venha no form.
    form = {"product_p-traffic": "1", "product_responsible_p-traffic": ALEX}

    assert parse_client_products(form, PRODUCTS, USERS) == ({"p-traffic": None}, None)


def test_product_without_responsible_is_allowed():
    form = {"product_p-crm": "1", "product_responsible_p-crm": ""}

    assert parse_client_products(form, PRODUCTS, USERS) == ({"p-crm": None}, None)


def test_unknown_responsible_is_rejected():
    form = {"product_p-social": "1", "product_responsible_p-social": "intruso"}

    selected, error = parse_client_products(form, PRODUCTS, USERS)

    assert selected is None
    assert "Social media" in error


def test_unchecked_product_ignores_its_responsible():
    form = {"product_responsible_p-social": "intruso"}

    assert parse_client_products(form, PRODUCTS, USERS) == ({}, None)


def test_replace_only_touches_active_products():
    cur = MagicMock()

    replace_client_products(cur, "client-1", {"p-social": ALEX}, ["p-social", "p-crm"])

    delete_sql, delete_params = cur.execute.call_args_list[0].args
    assert "DELETE FROM client_products" in delete_sql
    assert delete_params == ("client-1", ["p-social", "p-crm"])
    assert cur.execute.call_args_list[1].args[1] == ("client-1", "p-social", ALEX)


def test_clean_product_name():
    assert clean_product_name("  Social   media ") == "Social media"
    assert clean_product_name("   ") is None
    assert clean_product_name("x" * 81) is None


def test_task_product_must_be_active_unless_it_was_already_there():
    from routes.tasks import _product_error

    active = [{"id": "p-social"}, {"id": "p-traffic"}]

    assert _product_error({"product_id": None}, active) is None
    assert _product_error({"product_id": "p-social"}, active) is None
    assert _product_error({"product_id": "p-old"}, active) == "Produto inválido."
    # Produto desativado que a tarefa já tinha continua valendo.
    assert _product_error({"product_id": "p-old"}, active, "p-old") is None


def test_new_user_types_exist():
    from services.user_service import USER_ROLES

    assert USER_ROLES["user"] == "Gestor de tráfego"
    assert {"social_media", "designer"} <= set(USER_ROLES)


def test_product_tone_traffic_and_social_differ():
    from services.product_service import product_tone

    assert product_tone("Gestão de tráfego pago", "a") == "traffic"
    assert product_tone("Mentoria de tráfego pago", "b") == "traffic"
    assert product_tone("Social media", "c") == "social"


def test_product_tone_other_products_are_stable():
    from services.product_service import product_tone

    tone = product_tone("Implementação de CRM", "123")
    assert tone not in ("traffic", "social")
    assert product_tone("Implementação de CRM", "123") == tone
