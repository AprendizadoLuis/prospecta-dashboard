from datetime import date

import pytest

from services.google_ads_metrics import (
    ACTIONS_GROUP,
    DEFAULT_COLUMNS,
    build_kpi,
    build_summary,
    compute_columns,
    format_value,
    group_references,
    list_columns,
    merge_days,
    parse_action_rows,
    parse_daily_rows,
)
from services.google_ads_service import (
    SETUP_ERRORS,
    _error_message,
    format_customer_id,
    merge_accounts,
    parse_customer_clients,
)


def totals(**overrides):
    data = {
        "cost": 1000.0,
        "impressions": 50000,
        "clicks": 800,
        "conversions": 40.0,
        "conversions_value": 5000.0,
        "conversion_actions": {},
        "conversion_values": {},
    }
    data.update(overrides)
    return data


# ------------------------------------------------------------
# Linhas da API
# ------------------------------------------------------------

def test_daily_rows_convert_micros_and_int64_text():
    rows = [
        {
            "segments": {"date": "2026-10-01"},
            "metrics": {
                "costMicros": "152370000",
                "impressions": "10480",
                "clicks": "310",
                "conversions": 12.5,
                "conversionsValue": 897.5,
            },
        },
        # Métrica zerada não vem na resposta.
        {"segments": {"date": "2026-10-02"}, "metrics": {"impressions": "50"}},
    ]

    assert parse_daily_rows(rows) == [
        (date(2026, 10, 1), 152.37, 10480, 310, 12.5, 897.5),
        (date(2026, 10, 2), 0.0, 50, 0, 0.0, 0.0),
    ]


def test_action_rows_are_grouped_by_day_and_name():
    rows = [
        {
            "segments": {"date": "2026-10-01", "conversionActionName": "Lead site"},
            "metrics": {"allConversions": 3, "allConversionsValue": 0},
        },
        {
            "segments": {"date": "2026-10-01", "conversionActionName": "Compra"},
            "metrics": {"allConversions": 2, "allConversionsValue": 400.0},
        },
        {
            "segments": {"date": "2026-10-01", "conversionActionName": "Compra"},
            "metrics": {"allConversions": 1, "allConversionsValue": 100.0},
        },
        {"segments": {"date": "2026-10-02"}, "metrics": {"allConversions": 9}},
    ]

    assert parse_action_rows(rows) == {
        date(2026, 10, 1): (
            {"Lead site": 3.0, "Compra": 3.0},
            # Ação sem valor fica fora dos valores.
            {"Compra": 500.0},
        ),
    }


def test_merge_keeps_days_that_only_have_conversions():
    daily = [(date(2026, 10, 1), 10.0, 100, 5, 1.0, 0.0)]
    actions = {
        date(2026, 10, 1): ({"Lead": 1.0}, {}),
        date(2026, 10, 2): ({"Lead": 2.0}, {}),
    }

    assert merge_days(daily, actions) == [
        (date(2026, 10, 1), 10.0, 100, 5, 1.0, 0.0, {"Lead": 1.0}, {}),
        (date(2026, 10, 2), 0.0, 0, 0, 0.0, 0.0, {"Lead": 2.0}, {}),
    ]
    assert merge_days([], {}) == []


# ------------------------------------------------------------
# Contas de anúncio (inclusive dentro de uma MCC)
# ------------------------------------------------------------

def test_customer_id_is_formatted_like_google_ads():
    assert format_customer_id("1234567890") == "123-456-7890"
    assert format_customer_id(1234567890) == "123-456-7890"
    assert format_customer_id("123") == "123"


def test_direct_account_logs_in_through_itself():
    rows = [{"customerClient": {
        "id": "111", "descriptiveName": "Loja", "currencyCode": "BRL",
        "status": "ENABLED", "manager": False,
    }}]

    assert parse_customer_clients("111", rows) == [{
        "id": "111",
        "name": "Loja",
        "currency": "BRL",
        "status": "ENABLED",
        "login_customer_id": "111",
        "manager_name": None,
    }]


def test_accounts_under_a_manager_skip_managers_and_closed_accounts():
    rows = [
        {"customerClient": {"id": "900", "descriptiveName": "Agência", "manager": True, "status": "ENABLED"}},
        {"customerClient": {"id": "901", "descriptiveName": "Sub-MCC", "manager": True, "status": "ENABLED"}},
        {"customerClient": {"id": "111", "descriptiveName": "Cliente A", "status": "ENABLED"}},
        {"customerClient": {"id": "222", "descriptiveName": "Antiga", "status": "CANCELED"}},
        {"customerClient": {"id": "1234567890", "status": "SUSPENDED"}},
    ]

    accounts = parse_customer_clients("900", rows)

    assert [account["id"] for account in accounts] == ["111", "1234567890"]
    assert {account["login_customer_id"] for account in accounts} == {"900"}
    assert {account["manager_name"] for account in accounts} == {"Agência"}
    # Conta sem nome aparece pelo ID.
    assert accounts[1]["name"] == "123-456-7890"


def test_direct_access_wins_over_access_through_a_manager():
    via_manager = {"id": "111", "name": "Loja", "manager_name": "Agência", "login_customer_id": "900"}
    direct = {"id": "111", "name": "Loja", "manager_name": None, "login_customer_id": "111"}
    other = {"id": "222", "name": "alfa", "manager_name": "Agência", "login_customer_id": "900"}

    merged = merge_accounts([[via_manager, other], [direct]])

    # Ordem alfabética, sem repetir a conta.
    assert [account["id"] for account in merged] == ["222", "111"]
    assert merged[1]["login_customer_id"] == "111"

    assert merge_accounts([[direct], [via_manager]])[0] == direct


# ------------------------------------------------------------
# Erros da API
# ------------------------------------------------------------

class FakeResponse:
    def __init__(self, data, status_code=403):
        self.data = data
        self.status_code = status_code

    def json(self):
        if self.data is None:
            raise ValueError
        return self.data


def failure(error_code, message="Google says no."):
    return {"error": {
        "message": "The caller does not have permission",
        "details": [{"errors": [{"errorCode": error_code, "message": message}]}],
    }}


def test_project_still_in_test_access_gets_a_setup_message():
    response = FakeResponse(failure(
        {"authorizationError": "CLOUD_PROJECT_NOT_APPROVED_FOR_PRODUCTION"}
    ))

    assert "Explorer" in _error_message(response)
    assert SETUP_ERRORS["DEVELOPER_TOKEN_NOT_APPROVED"] == _error_message(response)


def test_other_errors_keep_the_google_explanation():
    response = FakeResponse(failure({"authorizationError": "USER_PERMISSION_DENIED"}))

    assert _error_message(response) == "Google says no."
    assert _error_message(FakeResponse({"error": {"message": "Bad"}})) == "Bad"
    assert _error_message(FakeResponse(None, 500)) == "código 500"


# ------------------------------------------------------------
# Colunas
# ------------------------------------------------------------

def test_columns_are_the_catalog_plus_one_per_conversion_action():
    columns = list_columns(["Lead site", "compra", "Lead site"])
    keys = [column["key"] for column in columns]

    assert keys[:3] == ["cost", "conversions", "cost_per_conversion"]
    assert keys[-2:] == ["action:compra", "action:Lead site"]
    assert columns[-1]["group"] == ACTIONS_GROUP
    assert {c["key"] for c in columns if c["default"]} == set(DEFAULT_COLUMNS) - {"kpi"}


def test_computed_columns():
    data = totals(conversion_actions={"Lead site": 7.0})
    columns = list_columns(["Lead site", "Outra"])
    result = compute_columns(data, columns)

    assert result["cost"]["text"] == "R$ 1.000,00"
    assert result["cost_per_conversion"]["value"] == 25.0
    assert result["roas"]["text"] == "5,00x"
    assert result["ctr"]["text"] == "1,60%"
    assert result["cpc"]["text"] == "R$ 1,25"
    assert result["cpm"]["value"] == 20.0
    assert result["conversion_rate"]["text"] == "5,00%"
    assert result["action:Lead site"] == {"value": 7.0, "text": "7"}
    assert result["action:Outra"] == {"value": 0.0, "text": "0"}


def test_columns_without_volume_do_not_divide_by_zero():
    result = compute_columns(
        totals(cost=0.0, impressions=0, clicks=0, conversions=0.0, conversions_value=0.0),
        list_columns([]),
    )

    assert all(column["value"] == 0 for column in result.values())


@pytest.mark.parametrize(
    "value, expected",
    [(3.0, "3"), (2.5, "2,50"), (1.33 + 1.67, "3"), (0, "0")],
)
def test_fractional_conversions_keep_the_decimals(value, expected):
    assert format_value(value, "count") == expected


# ------------------------------------------------------------
# KPI do cliente
# ------------------------------------------------------------

def test_roas_clients_are_judged_by_roas_and_the_others_by_cost():
    assert build_kpi("roas", None, totals(), {})["label"] == "ROAS"

    for kpi_type in ("conversations", "cost_per_lead", "cost_per_purchase"):
        kpi = build_kpi(kpi_type, None, totals(), {})
        assert kpi["type"] == "cost_per_conversion"
        assert kpi["text"] == "R$ 25,00"


def test_target_from_the_client_applies_to_comparable_kpis():
    kpi = build_kpi("cost_per_lead", 20, totals(), {"cost_per_conversion": 100})

    assert kpi["has_target"] is True
    assert kpi["reference"] == 20
    # 25 / 20 = 1,25: acima de 15% e até 50% = atenção.
    assert kpi["status"]["class"] == "warning"


def test_conversation_target_is_meta_only_so_google_uses_the_average():
    kpi = build_kpi("conversations", 5, totals(), {"cost_per_conversion": 25})

    assert kpi["has_target"] is False
    assert kpi["reference"] == 25
    assert kpi["reference_text"] == "R$ 25,00"
    assert kpi["status"]["class"] == "healthy"


def test_roas_below_target_is_critical_and_no_conversion_is_critical():
    # ROAS 5 contra meta 10: duas vezes pior.
    assert build_kpi("roas", 10, totals(), {})["status"]["class"] == "critical"
    assert build_kpi("roas", 3, totals(), {})["status"]["class"] == "healthy"

    no_results = totals(conversions=0.0)
    assert build_kpi("cost_per_lead", None, no_results, {})["status"]["class"] == "critical"


def test_group_reference_is_weighted_by_cost():
    references = group_references([
        {"kpi_type": "cost_per_conversion", "totals": totals(cost=100.0, conversions=10.0)},
        {"kpi_type": "cost_per_conversion", "totals": totals(cost=900.0, conversions=10.0)},
        {"kpi_type": "roas", "totals": totals(cost=100.0, conversions_value=400.0)},
    ])

    assert references == {"cost_per_conversion": 50.0, "roas": 4.0}


# ------------------------------------------------------------
# Cards do topo
# ------------------------------------------------------------

def test_summary_compares_with_the_previous_period():
    current = [totals(), totals(cost=500.0, clicks=200, impressions=50000, conversions=10.0)]
    previous = [totals(cost=1000.0, conversions=25.0, clicks=500, impressions=100000)]

    cards = {card["key"]: card for card in build_summary(current, previous)}

    assert cards["cost"]["text"] == "R$ 1.500,00"
    assert cards["cost"]["change"] == pytest.approx(50.0)
    assert cards["conversions"]["text"] == "50"
    assert cards["conversions"]["good"] is True

    # Custo por conversão caiu de 40 para 30: melhor.
    assert cards["cost_per_conversion"]["change"] == pytest.approx(-25.0)
    assert cards["cost_per_conversion"]["good"] is True

    assert cards["ctr"]["text"] == "1,00%"
    assert cards["cpc"]["previous_text"] == "R$ 2,00"


def test_summary_without_previous_period_has_no_comparison():
    cards = build_summary([totals()], [])

    assert all(card["change"] is None and card["good"] is None for card in cards)
    assert build_summary([], [])[0]["text"] == "R$ 0,00"
