"""Notificações: sem saldo, conta com problema, estado crítico e saldo baixo."""

from services.notification_service import (
    build_notifications,
    count_by_level,
    split_dismissed,
)
from services.overview_metrics import build_balance, build_kpi

ME = "11111111-1111-1111-1111-111111111111"
OTHER = "22222222-2222-2222-2222-222222222222"


def make_account(name="Cliente", owner=ME, spend=300.0, conversations=30.0,
                 target=10, balance=500.0, is_prepay=True, account_status=1,
                 daily_spend=10.0):
    totals = {
        "spend": spend,
        "conversations": conversations,
        "actions": {},
        "action_values": {},
    }

    return {
        "id": f"act_{name}",
        "name": name,
        "client_id": f"id-{name}",
        "client_avatar_url": None,
        "account_id": "123",
        "responsible_user_id": owner,
        "spend": spend,
        "kpi": build_kpi("conversations", target, totals, {}),
        "balance": build_balance(
            account_status, is_prepay, balance, None, daily_spend
        ),
    }


def kinds(accounts, user_id=ME):
    return [item["kind"] for item in build_notifications(accounts, user_id)]


# ---------- o que vira notificação ----------

def test_healthy_account_has_no_notification():
    assert kinds([make_account()]) == []


def test_prepaid_account_without_balance():
    items = build_notifications([make_account(balance=0)], ME)

    assert [item["kind"] for item in items] == ["no_balance"]
    assert items[0]["level"] == "critical"
    assert items[0]["kind_label"] == "Sem saldo"


def test_account_blocked_by_meta():
    items = build_notifications([make_account(account_status=3)], ME)

    assert items[0]["kind"] == "account_problem"
    assert items[0]["title"] == "Pagamento pendente na Meta"


def test_blocked_card_account_also_notifies():
    assert kinds([make_account(is_prepay=False, account_status=2)]) == [
        "account_problem"
    ]


def test_card_account_in_good_standing_does_not_notify():
    assert kinds([make_account(is_prepay=False)]) == []


def test_balance_not_fetched_yet_does_not_notify():
    assert kinds([make_account(is_prepay=None)]) == []


def test_low_balance_is_a_warning():
    items = build_notifications(
        [make_account(balance=20, daily_spend=10)], ME
    )

    assert [item["kind"] for item in items] == ["low_balance"]
    assert items[0]["level"] == "warning"
    assert "R$ 20,00" in items[0]["title"]


def test_spend_without_results_is_critical():
    items = build_notifications([make_account(conversations=0)], ME)

    assert items[0]["kind"] == "critical"
    assert items[0]["title"] == "Nenhum resultado no período"
    assert "R$ 300,00" in items[0]["detail"]


def test_no_spend_and_no_results_is_critical_without_delivery():
    items = build_notifications(
        [make_account(spend=0, conversations=0)], ME
    )

    assert items[0]["title"] == "Sem veiculação"


def test_cost_far_above_target_is_critical():
    # R$ 300 / 10 conversas = R$ 30, com meta de R$ 10.
    items = build_notifications([make_account(conversations=10)], ME)

    assert items[0]["kind"] == "critical"
    assert "R$ 30,00" in items[0]["title"]
    assert "acima" in items[0]["detail"]
    assert "meta do cliente" in items[0]["detail"]


def test_attention_status_does_not_notify():
    # R$ 300 / 24 = R$ 12,50: 25% acima da meta, só "Atenção".
    assert kinds([make_account(conversations=24)]) == []


def test_same_client_can_have_two_notifications():
    assert kinds([make_account(balance=0, conversations=0)]) == [
        "no_balance", "critical"
    ]


# ---------- só os meus clientes ----------

def test_other_manager_clients_are_hidden():
    accounts = [
        make_account("Meu", balance=0),
        make_account("Do outro", owner=OTHER, balance=0),
        make_account("Sem gestor", owner=None, balance=0),
    ]

    mine = build_notifications(accounts, ME)

    assert [item["client_name"] for item in mine] == ["Meu"]
    assert [
        item["client_name"] for item in build_notifications(accounts, OTHER)
    ] == ["Do outro"]


def test_without_user_nothing_is_shown():
    assert build_notifications([make_account(owner=None, balance=0)], None) == []


# ---------- ordem e contagem ----------

def test_what_stops_the_ads_comes_first_then_client_name():
    accounts = [
        make_account("Zeca", balance=20),
        make_account("Bia", conversations=0),
        make_account("Ana", conversations=0),
        make_account("Caio", balance=0),
    ]

    items = build_notifications(accounts, ME)

    assert [(item["kind"], item["client_name"]) for item in items] == [
        ("no_balance", "Caio"),
        ("critical", "Ana"),
        ("critical", "Bia"),
        ("low_balance", "Zeca"),
    ]


def test_counts_by_level():
    items = build_notifications([
        make_account("A", balance=0, conversations=0),
        make_account("B", balance=20),
    ], ME)

    assert count_by_level(items) == {"critical": 2, "warning": 1}


# ---------- notificações removidas pelo usuário ----------

def test_dismissed_notification_is_hidden():
    items = build_notifications([
        make_account("Ana", balance=0),
        make_account("Bia", balance=0),
    ], ME)

    visible, hidden, resolved = split_dismissed(
        items, {("act_Ana", "no_balance")}
    )

    assert [item["client_name"] for item in visible] == ["Bia"]
    assert [item["client_name"] for item in hidden] == ["Ana"]
    assert resolved == set()


def test_dismissing_one_kind_keeps_the_other():
    items = build_notifications(
        [make_account("Ana", balance=0, conversations=0)], ME
    )

    visible, hidden, _ = split_dismissed(items, {("act_Ana", "no_balance")})

    assert [item["kind"] for item in visible] == ["critical"]
    assert len(hidden) == 1


def test_resolved_problem_frees_the_dismissal():
    # A Ana recarregou: a remoção antiga é apagada, e se o saldo
    # zerar de novo a notificação volta.
    items = build_notifications([make_account("Ana")], ME)

    visible, hidden, resolved = split_dismissed(
        items, {("act_Ana", "no_balance")}
    )

    assert visible == [] and hidden == []
    assert resolved == {("act_Ana", "no_balance")}


def test_nothing_dismissed_shows_everything():
    items = build_notifications([make_account("Ana", balance=0)], ME)

    assert split_dismissed(items, set()) == (items, [], set())
