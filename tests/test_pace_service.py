"""Pace de investimento: contas, notificações e a tela /pace."""

from contextlib import nullcontext
from datetime import date, datetime, timedelta
from unittest.mock import patch

import pytest

import app as appmod
import routes.pace as pace_routes
import services.notification_service as notifications
import services.pace_service as service
from services.settings_service import parse_settings, DEFAULT_SETTINGS
from services.task_service import APP_TZ

CLIENT = "11111111-1111-1111-1111-111111111111"
GESTOR = "22222222-2222-2222-2222-222222222222"
THRESHOLDS = {"warning": 100, "critical": 300}
TODAY = date(2026, 11, 12)


class FakeConn:
    def cursor(self, **kwargs):
        return nullcontext(None)

    def transaction(self):
        return nullcontext()


def account(account_id="act_1", **overrides):
    data = {
        "id": account_id,
        "connected": True,
        "currency_ok": True,
        "synced_until": TODAY,
        "synced_at": datetime.now(APP_TZ),
        "last_error": None,
        "clients_sharing": 1,
    }
    data.update(overrides)
    return data


def every_day(since, until, value):
    return {
        since + timedelta(days=offset): value
        for offset in range((until - since).days + 1)
    }


def client_row(meta=3000.0, google=0.0, responsible=GESTOR):
    return {
        "id": CLIENT,
        "name": "Clínica Sorriso",
        "avatar_url": None,
        "responsible_user_id": responsible,
        "responsible_name": "Luiz",
        "budgets": {"meta": meta, "google": google},
    }


def patched(clients, accounts, spend):
    return (
        patch.object(service, "today", return_value=TODAY),
        patch.object(service, "get_thresholds", return_value=THRESHOLDS),
        patch.object(service, "_list_clients", return_value=clients),
        patch.object(service, "_list_accounts", return_value=accounts),
        patch.object(service, "_daily_spend", return_value=spend),
    )


# ------------------------------------------------------------
# Contas da plataforma
# ------------------------------------------------------------

def test_spend_is_summed_across_every_account_of_the_client():
    spend = {"meta": {
        "act_1": {TODAY: 100.0},
        "act_2": {TODAY: 50.0},
    }}

    daily, incomplete, notes = service.platform_inputs(
        "meta", [account("act_1"), account("act_2")], spend, TODAY
    )

    assert daily == {TODAY: 150.0}
    assert incomplete is None
    assert notes == []


def test_account_in_another_currency_is_left_out_with_a_note():
    spend = {"google": {"1": {TODAY: 100.0}, "2": {TODAY: 900.0}}}

    daily, incomplete, notes = service.platform_inputs(
        "google",
        [account("1"), account("2", currency_ok=False)],
        spend,
        TODAY,
    )

    assert daily == {TODAY: 100.0}
    assert incomplete is None
    assert "outra moeda" in notes[0]


def test_shared_account_gets_a_warning():
    _, _, notes = service.platform_inputs(
        "meta", [account(clients_sharing=2)], {"meta": {}}, TODAY
    )

    assert "mais de um cliente" in notes[0]


@pytest.mark.parametrize(
    ("accounts", "reason"),
    [
        ([], "Nenhuma conta"),
        ([account(connected=False)], "Nenhuma conta"),
        ([account(last_error="token expirado")], "Erro na última"),
        ([account(synced_until=TODAY - timedelta(days=3))], "não sincronizado"),
        ([account(synced_until=None)], "não sincronizado"),
    ],
)
def test_incomplete_data_explains_why(accounts, reason):
    _, incomplete, _ = service.platform_inputs(
        "meta", accounts, {"meta": {}}, TODAY - timedelta(days=1)
    )

    assert reason in incomplete


# ------------------------------------------------------------
# Tela
# ------------------------------------------------------------

def get_pace(clients, accounts, spend, month=date(2026, 11, 1)):
    patches = patched(clients, accounts, spend)

    with patches[0], patches[1], patches[2], patches[3], patches[4]:
        return service.get_pace(month, conn=FakeConn())


def test_page_lists_clients_worst_first_with_total_row():
    on_pace = {**client_row(meta=3000.0), "id": "a", "name": "Ana"}
    off_pace = {
        **client_row(meta=3000.0, google=1500.0), "id": "b", "name": "Bia",
    }
    yesterday = TODAY - timedelta(days=1)

    data = get_pace(
        [on_pace, off_pace],
        {
            "a": {"meta": [account("act_a")], "google": []},
            "b": {"meta": [account("act_b")], "google": [account("g_b")]},
        },
        {
            "meta": {
                "act_a": every_day(date(2026, 11, 1), yesterday, 100.0),
                "act_b": every_day(date(2026, 11, 1), yesterday, 200.0),
            },
            "google": {"g_b": every_day(date(2026, 11, 1), yesterday, 50.0)},
        },
    )

    assert [client["name"] for client in data["clients"]] == ["Bia", "Ana"]
    assert data["clients"][0]["total"]["budget"] == 4500
    assert data["clients"][1]["total"] is None
    assert data["is_current"] is True
    assert data["reference_day"] == yesterday
    assert len(data["weeks"]) == 6
    assert data["summary"]["off_pace"] == 1


def test_previous_month_is_fully_closed():
    data = get_pace(
        [client_row()],
        {CLIENT: {"meta": [account()], "google": []}},
        {"meta": {"act_1": every_day(date(2026, 10, 1), date(2026, 10, 31), 100.0)}},
        month=date(2026, 10, 1),
    )

    assert data["is_current"] is False
    assert data["reference_day"] == date(2026, 10, 31)
    assert {week["state"] for week in data["weeks"]} == {"closed"}


def test_only_current_and_previous_months_are_offered():
    with patch.object(service, "today", return_value=TODAY):
        assert service.available_months() == [
            date(2026, 11, 1), date(2026, 10, 1),
        ]


# ------------------------------------------------------------
# Notificações
# ------------------------------------------------------------

def pace_alerts(clients, accounts, spend, now=TODAY):
    patches = patched(clients, accounts, spend)

    with patches[0], patches[1], patches[2], patches[3], patches[4]:
        return service.get_pace_notifications(GESTOR, FakeConn(), now=now)


def test_off_pace_week_creates_an_alert_keyed_by_week():
    spend = every_day(date(2026, 11, 1), date(2026, 11, 8), 100.0)
    spend[date(2026, 11, 4)] = 600.0

    items = pace_alerts(
        [client_row()],
        {CLIENT: {"meta": [account()], "google": []}},
        {"meta": {"act_1": spend}, "google": {}},
    )

    assert len(items) == 1
    assert items[0]["kind"] == "pace_over"
    assert items[0]["level"] == "critical"
    assert items[0]["ad_account_id"] == f"pace:{CLIENT}:meta:2026-11-02"
    assert len(items[0]["ad_account_id"]) <= 64


def test_incomplete_platform_does_not_alert():
    items = pace_alerts(
        [client_row()],
        {CLIENT: {"meta": [account(last_error="erro")], "google": []}},
        {"meta": {}, "google": {}},
    )

    assert items == []


def test_unbudgeted_platform_with_spend_alerts():
    items = pace_alerts(
        [client_row(meta=3000.0, google=0.0)],
        {CLIENT: {
            "meta": [account()],
            "google": [account("g1")],
        }},
        {
            "meta": {"act_1": every_day(date(2026, 11, 1), date(2026, 11, 8), 100.0)},
            "google": {"g1": {date(2026, 11, 5): 250.0}},
        },
    )

    assert [item["kind"] for item in items] == ["pace_unbudgeted"]
    assert items[0]["platform"] == "google"


def test_pace_alerts_join_the_notification_list():
    pace_item = {
        "kind": "pace_under",
        "level": "critical",
        "title": "Meta Ads R$ 400,00 abaixo do pace",
        "detail": "...",
        "client_id": CLIENT,
        "client_name": "Clínica Sorriso",
        "client_avatar_url": None,
        "account_id": None,
        "ad_account_id": f"pace:{CLIENT}:meta:2026-11-02",
        "platform": "meta",
    }

    with patch.object(
        notifications, "get_pace_notifications", return_value=[pace_item]
    ):
        items = notifications.pace_notifications(GESTOR, FakeConn())

    assert items[0]["kind_label"] == "Abaixo do pace"
    assert items[0]["icon"]


def test_pace_failure_returns_none_and_keeps_other_alerts():
    with patch.object(
        notifications, "get_pace_notifications", side_effect=RuntimeError("x")
    ):
        assert notifications.pace_notifications(GESTOR, FakeConn()) is None


def test_critical_pace_comes_before_warnings():
    low_balance = {
        "kind": "low_balance", "level": "warning", "client_name": "A",
    }
    pace_critical = {
        "kind": "pace_over", "level": "critical", "client_name": "B",
    }
    pace_warning = {
        "kind": "pace_under", "level": "warning", "client_name": "C",
    }

    ordered = notifications.sort_notifications(
        [pace_warning, low_balance, pace_critical]
    )

    assert [item["client_name"] for item in ordered] == ["B", "A", "C"]


def test_pace_kinds_can_be_dismissed():
    for kind in ("pace_over", "pace_under", "pace_unbudgeted"):
        assert kind in notifications.KINDS


# ------------------------------------------------------------
# Configurações
# ------------------------------------------------------------

def test_settings_require_critical_above_warning():
    form = {key: str(value) for key, value in DEFAULT_SETTINGS.items()}

    values, error = parse_settings(form)
    assert error is None
    assert values["pace_warning_amount"] == 100
    assert values["pace_critical_amount"] == 300

    form["pace_critical_amount"] = "100"
    values, error = parse_settings(form)
    assert values is None
    assert "crítico" in error


# ------------------------------------------------------------
# Rota
# ------------------------------------------------------------

@pytest.fixture
def client():
    client = appmod.app.test_client()

    with client.session_transaction() as session:
        session["user_id"] = GESTOR
        session["user_role"] = "admin"
        session["user_name"] = "Luiz"

    return client


def sample_page():
    yesterday = TODAY - timedelta(days=1)
    spend = every_day(date(2026, 11, 1), yesterday, 180.0)

    return get_pace(
        [client_row(meta=3000.0, google=1500.0)],
        {CLIENT: {
            "meta": [account(clients_sharing=2)],
            "google": [account("g1", last_error="token")],
        }},
        {"meta": {"act_1": spend}, "google": {}},
    )


def test_page_renders_table_cards_and_filters(client):
    data = sample_page()

    with (
        patch.object(service, "today", return_value=TODAY),
        patch.object(pace_routes, "get_pace", return_value=data) as get,
        patch.object(pace_routes, "list_active_users", return_value=[
            {"id": GESTOR, "name": "Luiz"},
        ]),
    ):
        response = client.get(f"/pace?mes=2026-11&gestor={GESTOR}")

    html = response.get_data(as_text=True)

    assert response.status_code == 200
    assert get.call_args.args == (date(2026, 11, 1), GESTOR)
    assert "Pace de investimento" in html
    assert f'id="cliente-{CLIENT}"' in html
    assert "Clínica Sorriso" in html
    assert "Crítico · acima" in html
    assert "Dados incompletos" in html
    assert "mais de um cliente" in html
    assert "Semana 6" in html
    assert "Total" in html
    assert "Novembro de 2026" in html


def test_page_ignores_months_outside_the_window_and_bad_gestor(client):
    with (
        patch.object(service, "today", return_value=TODAY),
        patch.object(pace_routes, "get_pace", return_value=sample_page()) as get,
        patch.object(pace_routes, "list_active_users", return_value=[]),
    ):
        response = client.get("/pace?mes=2025-01&gestor=nao-e-uuid")

    assert response.status_code == 200
    assert get.call_args.args == (date(2026, 11, 1), None)


def test_page_shows_an_error_when_the_database_fails(client):
    with (
        patch.object(service, "today", return_value=TODAY),
        patch.object(pace_routes, "get_pace", side_effect=RuntimeError("db")),
        patch.object(pace_routes, "list_active_users", return_value=[]),
    ):
        response = client.get("/pace")

    assert response.status_code == 200
    assert "Não foi possível carregar o pace" in response.get_data(as_text=True)


def test_empty_page_points_to_the_client_form(client):
    data = get_pace([], {}, {"meta": {}, "google": {}})

    with (
        patch.object(service, "today", return_value=TODAY),
        patch.object(pace_routes, "get_pace", return_value=data),
        patch.object(pace_routes, "list_active_users", return_value=[]),
    ):
        response = client.get("/pace")

    assert "Nenhum cliente com orçamento" in response.get_data(as_text=True)


def test_notifications_page_links_pace_alerts_to_the_pace_page(client):
    import routes.notifications as notification_routes

    item = {
        "kind": "pace_over",
        "kind_label": "Acima do pace",
        "level": "critical",
        "icon": "bi-graph-up-arrow",
        "title": "Meta Ads R$ 400,00 acima do pace",
        "detail": "Semana de 02/11 a 08/11: gastou R$ 1.100,00.",
        "client_id": CLIENT,
        "client_name": "Clínica Sorriso",
        "client_avatar_url": None,
        "account_id": None,
        "ad_account_id": f"pace:{CLIENT}:meta:2026-11-02",
    }
    data = {
        "items": [item],
        "counts": {"critical": 1, "warning": 0},
        "dismissed_count": 0,
        "synced_at": None,
        "is_stale": False,
    }

    with (
        patch.object(notification_routes, "get_notifications", return_value=data),
        patch.object(notification_routes, "list_inbox", return_value=[]),
    ):
        response = client.get("/notificacoes")

    html = response.get_data(as_text=True)

    assert response.status_code == 200
    assert f"/pace#cliente-{CLIENT}" in html
    assert "Meta Ads R$ 400,00 acima do pace" in html


def test_client_form_template_knows_the_budget_filter():
    appmod.app.jinja_env.get_template("cliente_form.html")
