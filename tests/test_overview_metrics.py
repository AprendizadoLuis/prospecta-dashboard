import pytest

from services.overview_metrics import (
    KPI_TYPES,
    OTHER_ACTIONS_GROUP,
    build_balance,
    build_kpi,
    classify_kpi,
    compute_columns,
    format_metric,
    group_references,
    list_columns,
    parse_available_balance,
    pick_action,
)


def totals(**overrides):
    data = {
        "spend": 1000.0,
        "impressions": 50000,
        "clicks": 800,
        "link_clicks": 500.0,
        "conversations": 0.0,
        "reach": 20000,
        "actions": {},
        "action_values": {},
    }
    data.update(overrides)
    return data


# ------------------------------------------------------------
# Ações da Meta
# ------------------------------------------------------------

def test_overlapping_purchase_types_are_not_double_counted():
    # omni_purchase já inclui as compras do pixel.
    actions = {
        "omni_purchase": 10,
        "purchase": 10,
        "offsite_conversion.fb_pixel_purchase": 10,
    }

    assert pick_action(actions, "purchase") == 10


def test_falls_back_to_the_next_purchase_type():
    assert pick_action({"offsite_conversion.fb_pixel_purchase": 4}, "purchase") == 4
    assert pick_action({}, "purchase") == 0
    assert pick_action({"video_view": 7}, "video_view") == 7


# ------------------------------------------------------------
# Formatação
# ------------------------------------------------------------

@pytest.mark.parametrize(
    "value, kind, expected",
    [
        (1234.5, "money", "R$ 1.234,50"),
        (1234.4, "int", "1.234"),
        (1.305, "pct", "1,30%"),
        (3.256, "ratio", "3,26x"),
        (2.5, "decimal", "2,50"),
        (None, "money", "–"),
    ],
)
def test_format_metric(value, kind, expected):
    assert format_metric(value, kind) == expected


# ------------------------------------------------------------
# Colunas extras
# ------------------------------------------------------------

def test_catalog_metrics():
    data = totals(
        actions={"omni_purchase": 20, "lead": 50, "omni_add_to_cart": 80},
        action_values={"omni_purchase": 4000.0},
    )

    columns = list_columns([])
    values = compute_columns(data, columns)

    assert values["purchases"] == {"value": 20, "text": "20"}
    assert values["purchase_value"]["text"] == "R$ 4.000,00"
    assert values["roas"] == {"value": 4.0, "text": "4,00x"}
    assert values["cost_per_purchase"]["text"] == "R$ 50,00"
    assert values["average_ticket"]["text"] == "R$ 200,00"
    assert values["leads"]["text"] == "50"
    assert values["cost_per_lead"]["text"] == "R$ 20,00"
    assert values["add_to_cart"]["text"] == "80"
    assert values["clicks"]["text"] == "800"
    assert values["cpc"]["text"] == "R$ 1,25"
    assert values["ctr_all"]["text"] == "1,60%"
    assert values["frequency"]["text"] == "2,50"


def test_metrics_without_data_are_zero_not_errors():
    values = compute_columns(
        totals(spend=0.0, impressions=0, clicks=0, link_clicks=0.0),
        list_columns([]),
    )

    assert values["roas"]["value"] == 0
    assert values["cost_per_purchase"]["text"] == "R$ 0,00"
    assert values["ctr_all"]["text"] == "0,00%"


def test_frequency_waits_for_the_period_reach():
    values = compute_columns(totals(reach=None), list_columns([]))

    assert values["frequency"] == {"value": 0, "text": "–"}


def test_any_other_meta_action_becomes_a_column():
    found = ["omni_purchase", "link_click", "onsite_conversion.messaging_first_reply"]

    columns = list_columns(found)
    extra = [c for c in columns if c["group"] == OTHER_ACTIONS_GROUP]

    # As já cobertas pelo catálogo ou pelas colunas fixas não se repetem.
    assert [c["label"] for c in extra] == [
        "onsite_conversion.messaging_first_reply"
    ]

    values = compute_columns(
        totals(actions={"onsite_conversion.messaging_first_reply": 33}),
        columns,
    )

    assert values[extra[0]["key"]] == {"value": 33.0, "text": "33"}


def test_column_keys_are_unique():
    keys = [c["key"] for c in list_columns(["a.b", "c.d"])]

    assert len(keys) == len(set(keys))


# ------------------------------------------------------------
# Saldo da conta
# ------------------------------------------------------------

@pytest.mark.parametrize(
    "display, expected",
    [
        # Textos reais devolvidos pela Meta (com espaço não separável).
        ("Saldo disponível (R$2,06\xa0BRL)", 2.06),
        ("Saldo disponível (R$529,24\xa0BRL)", 529.24),
        ("Saldo disponível (R$0,00\xa0BRL)", 0.0),
        ("Saldo disponível (R$1.234,56 BRL)", 1234.56),
        # Token em inglês.
        ("Available balance (R$1,234.56 BRL)", 1234.56),
        ("Available balance (R$12.50 BRL)", 12.5),
        ("Saldo disponível (R$1.500 BRL)", 1500.0),
        # Cartão não tem saldo.
        ("VISA *8808", 8808.0),
        ("Mastercard", None),
        (None, None),
        ("", None),
    ],
)
def test_parse_available_balance(display, expected):
    assert parse_available_balance(display) == expected


def test_card_account_never_shows_a_balance():
    # A bandeira ("VISA *8808") tem números, mas só conta pré-paga é lida.
    balance = build_balance(1, False, None, "VISA *8808", 100.0)

    assert (balance["kind"], balance["text"], balance["level"]) == (
        "card", "Cartão", "none"
    )
    assert balance["hint"] == "VISA *8808"


def test_prepaid_without_balance_is_critical():
    balance = build_balance(1, True, 0, "Saldo disponível (R$0,00 BRL)", 80.0)

    assert (balance["text"], balance["level"]) == ("R$ 0,00", "critical")
    assert "Sem saldo" in balance["hint"]


@pytest.mark.parametrize(
    "value, daily, level, hint",
    [
        (50.0, 100.0, "warning", "Dura menos de 1 dia no ritmo atual"),
        (150.0, 100.0, "warning", "Dura cerca de 2 dias no ritmo atual"),
        (290.0, 100.0, "warning", "Dura cerca de 3 dias no ritmo atual"),
        (300.0, 100.0, "ok", "Dura cerca de 3 dias no ritmo atual"),
        (1000.0, 100.0, "ok", "Dura cerca de 10 dias no ritmo atual"),
        (500.0, 0.0, "ok", "Sem gasto nos últimos 7 dias"),
        # Parada e com uns poucos reais: na prática, sem verba.
        (2.06, 0.0, "warning", "Saldo quase zerado"),
    ],
)
def test_prepaid_balance_is_judged_by_how_long_it_lasts(value, daily, level, hint):
    balance = build_balance(1, True, value, None, daily)

    assert (balance["level"], balance["hint"]) == (level, hint)
    assert balance["sort"] == value


def test_payment_problem_reported_by_meta_is_critical_even_on_card():
    # Situação 3 = pagamento pendente: a Meta para de veicular.
    card = build_balance(3, False, None, "Mastercard *2091", 50.0)
    prepaid = build_balance(3, True, 900.0, None, 50.0)

    assert (card["level"], card["hint"]) == (
        "critical", "Pagamento pendente na Meta"
    )
    assert prepaid["level"] == "critical"


def test_balance_not_fetched_yet():
    balance = build_balance(None, None, None, None, 0.0)

    assert (balance["kind"], balance["text"], balance["level"]) == (
        "unknown", "–", "none"
    )


def test_sorting_puts_cards_below_any_prepaid_balance():
    card = build_balance(1, False, None, "VISA", 0.0)["sort"]
    empty = build_balance(1, True, 0, None, 0.0)["sort"]
    unknown = build_balance(None, None, None, None, 0.0)["sort"]

    assert unknown < card < empty


# ------------------------------------------------------------
# Status pelo KPI
# ------------------------------------------------------------

@pytest.mark.parametrize(
    "value, expected",
    [
        (10.0, "healthy"),
        (11.5, "healthy"),
        (11.6, "warning"),
        (15.0, "warning"),
        (15.1, "critical"),
    ],
)
def test_cost_kpi_against_reference(value, expected):
    # Mesma régua de sempre: até 15% acima é saudável; até 50%, atenção.
    assert classify_kpi("conversations", value, 20, 10.0) == expected


@pytest.mark.parametrize(
    "value, expected",
    [
        (4.0, "healthy"),
        (3.0, "healthy"),
        (2.7, "healthy"),
        (2.5, "warning"),
        (2.0, "warning"),
        (1.9, "critical"),
        (0.0, "critical"),
    ],
)
def test_roas_is_judged_the_other_way_around(value, expected):
    # ROAS: quanto maior, melhor. Referência 3,0x.
    assert classify_kpi("roas", value, 5, 3.0) == expected


@pytest.mark.parametrize("kpi_type", list(KPI_TYPES))
def test_no_results_is_always_critical(kpi_type):
    assert classify_kpi(kpi_type, 0, 0, 10.0) == "critical"


def test_without_reference_a_delivering_account_is_healthy():
    assert classify_kpi("roas", 0.5, 3, None) == "healthy"
    assert classify_kpi("cost_per_lead", 999, 3, 0) == "healthy"


# ------------------------------------------------------------
# KPI do cliente
# ------------------------------------------------------------

def test_group_reference_is_weighted_by_spend_and_separate_per_kpi():
    accounts = [
        {"kpi_type": "conversations", "totals": totals(spend=100.0, conversations=20.0)},
        {"kpi_type": "conversations", "totals": totals(spend=900.0, conversations=30.0)},
        {
            "kpi_type": "roas",
            "totals": totals(
                spend=500.0,
                actions={"omni_purchase": 10},
                action_values={"omni_purchase": 2000.0},
            ),
        },
    ]

    references = group_references(accounts)

    # (100 + 900) / (20 + 30): o gasto do cliente de ROAS não entra.
    assert references["conversations"] == 20
    assert references["roas"] == 4
    assert "cost_per_lead" not in references


def test_client_target_wins_over_the_group_average():
    data = totals(spend=600.0, conversations=20.0)   # R$ 30 por conversa

    by_average = build_kpi("conversations", None, data, {"conversations": 30.0})
    by_target = build_kpi("conversations", 15, data, {"conversations": 30.0})

    assert by_average["status"]["class"] == "healthy"
    assert by_average["has_target"] is False
    assert by_average["reference_text"] == "R$ 30,00"

    # Com meta de R$ 15, os mesmos R$ 30 passam a ser críticos.
    assert by_target["status"]["class"] == "critical"
    assert by_target["has_target"] is True
    assert by_target["reference_text"] == "R$ 15,00"


def test_roas_client():
    data = totals(
        spend=1000.0,
        actions={"omni_purchase": 25},
        action_values={"omni_purchase": 3500.0},
    )

    kpi = build_kpi("roas", 3, data, {})

    assert kpi["label"] == "ROAS"
    assert kpi["text"] == "3,50x"
    assert kpi["results"] == 25
    assert kpi["status"]["label"] == "Saudável"


def test_cost_per_purchase_and_cost_per_lead_clients():
    data = totals(
        spend=1000.0, actions={"omni_purchase": 10, "lead": 40}
    )

    assert build_kpi("cost_per_purchase", None, data, {})["text"] == "R$ 100,00"
    assert build_kpi("cost_per_lead", None, data, {})["text"] == "R$ 25,00"


def test_kpi_results_feed_the_top_cards_for_both_periods():
    # Os cards "KPI" e "Custo por KPI" somam o resultado do KPI de cada
    # cliente: conversas para um, compras para outro, leads para outro.
    current = totals(conversations=40.0, actions={"omni_purchase": 9, "lead": 30})
    previous = {"conversations": 35.0, "actions": {"omni_purchase": 6, "lead": 20}}

    def results(kpi_type):
        kpi = build_kpi(kpi_type, None, current, {}, previous)
        return kpi["results"], kpi["previous_results"]

    assert results("conversations") == (40.0, 35.0)
    assert results("roas") == (9.0, 6.0)
    assert results("cost_per_purchase") == (9.0, 6.0)
    assert results("cost_per_lead") == (30.0, 20.0)


def test_previous_results_default_to_zero():
    assert build_kpi("roas", None, totals(), {})["previous_results"] == 0.0


def test_roas_client_without_sales_is_critical():
    kpi = build_kpi("roas", 3, totals(), {})

    assert (kpi["text"], kpi["status"]["class"]) == ("0,00x", "critical")


def test_unknown_kpi_type_falls_back_to_conversations():
    kpi = build_kpi("inexistente", None, totals(conversations=10.0), {})

    assert kpi["type"] == "conversations"
