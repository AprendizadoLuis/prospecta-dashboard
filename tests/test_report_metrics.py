"""Relatório do cliente: métricas, modelo, ajustes, cache e busca na Meta."""

from datetime import date, datetime, timedelta

import pytest

from services import client_report_service
from services.report_metrics import (
    DATA_VERSION,
    KPI_PRESET,
    METRICS,
    PRESETS,
    LayoutError,
    build_blocks,
    clean_layout,
    clean_overrides,
    compute,
    default_layout,
    empty_metrics,
    is_stale,
    merge_rows,
    parse_row,
    preset_layout,
    total_value,
    variation_tone,
)
from services.task_service import APP_TZ

NOW = datetime(2026, 10, 18, 15, 0, tzinfo=APP_TZ)
TODAY = NOW.date()


def metrics(**values):
    return {**empty_metrics(), **values}


def snapshot_data(**overrides):
    data = {
        "version": DATA_VERSION,
        "since": "2026-10-01",
        "until": "2026-10-03",
        "previous_since": "2026-09-28",
        "previous_until": "2026-09-30",
        "totals": metrics(spend=300, purchases=10, purchase_value=1500,
                          impressions=10000, link_clicks=200, conversations=30),
        "previous_totals": metrics(spend=200, purchases=5, purchase_value=600,
                                   impressions=8000, link_clicks=100,
                                   conversations=40),
        "daily": [
            {"date": "2026-10-01", **metrics(spend=100, purchases=4)},
            {"date": "2026-10-03", **metrics(spend=200, purchases=6)},
        ],
        "campaign": [
            {"id": "1", "label": "Fundo", **metrics(spend=50, purchases=8)},
            {"id": "2", "label": "Topo", **metrics(spend=250, purchases=2)},
        ],
        "ad": [],
        "age": [
            {"label": "45-54", **metrics(purchases=1)},
            {"label": "18-24", **metrics(purchases=3)},
            {"label": "Não informado", **metrics(purchases=1)},
        ],
        "gender": [],
        "platform": [],
    }
    data.update(overrides)
    return data


# ------------------------------------------------------------
# Linhas da Meta
# ------------------------------------------------------------

def test_parse_row_reads_sales_leads_and_conversations():
    row = parse_row({
        "spend": "120.50",
        "impressions": "1000",
        "inline_link_clicks": "40",
        "actions": [
            {"action_type": "onsite_conversion.messaging_conversation_started_7d",
             "value": "7"},
            # omni_purchase já inclui as compras do pixel: não soma as duas.
            {"action_type": "omni_purchase", "value": "3"},
            {"action_type": "offsite_conversion.fb_pixel_purchase", "value": "3"},
            {"action_type": "lead", "value": "2"},
        ],
        "action_values": [{"action_type": "omni_purchase", "value": "450"}],
        "video_p25_watched_actions": [{"action_type": "video_view", "value": "9"}],
    })

    assert row["spend"] == 120.5
    assert row["conversations"] == 7
    assert row["purchases"] == 3
    assert row["purchase_value"] == 450
    assert row["leads"] == 2
    assert row["video_25"] == 9


def test_merge_rows_sums_same_key_across_accounts():
    merged = merge_rows([
        [{"date": "2026-10-01", **metrics(spend=10)}],
        [{"date": "2026-10-01", **metrics(spend=5)},
         {"date": "2026-10-02", **metrics(spend=1)}],
    ], "date")

    by_date = {row["date"]: row["spend"] for row in merged}

    assert by_date == {"2026-10-01": 15, "2026-10-02": 1}


# ------------------------------------------------------------
# Métricas calculadas
# ------------------------------------------------------------

def test_derived_metrics():
    totals = metrics(spend=300, purchases=10, purchase_value=1500,
                     impressions=10000, link_clicks=200, reach=5000)

    assert compute("cost_per_purchase", totals) == 30
    assert compute("roas", totals) == 5
    assert compute("average_ticket", totals) == 150
    assert compute("ctr", totals) == 2
    assert compute("cpm", totals) == 30
    assert compute("frequency", totals) == 2


def test_cost_without_results_is_not_zero():
    assert compute("cost_per_lead", metrics(spend=100)) is None


def test_lower_cost_is_good_and_neutral_spend():
    assert variation_tone("cost_per_purchase", -10) == "positive"
    assert variation_tone("purchases", -10) == "negative"
    assert variation_tone("spend", 50) == "neutral"


# ------------------------------------------------------------
# Ajustes manuais
# ------------------------------------------------------------

def test_adjusting_a_base_metric_recalculates_dependents():
    totals = metrics(spend=300, purchases=10)
    overrides = {"metrics": {"purchases": 15}}

    assert total_value("purchases", totals, overrides) == 15
    assert total_value("cost_per_purchase", totals, overrides) == 20


def test_adjusted_derived_metric_wins():
    totals = metrics(spend=300, purchases=10)
    overrides = {"metrics": {"purchases": 15, "cost_per_purchase": 99}}

    assert total_value("cost_per_purchase", totals, overrides) == 99


def test_clean_overrides_accepts_comma_and_drops_empty():
    cleaned = clean_overrides(
        {"metrics": {"purchases": "12,5", "leads": "", "inexistente": "3"},
         "texts": {"texto1": " Ótimo mês ", "outro": "x"}},
        {"texto1"},
    )

    assert cleaned == {"metrics": {"purchases": 12.5},
                       "texts": {"texto1": "Ótimo mês"}}


@pytest.mark.parametrize("value", ["abc", "-1", "nan"])
def test_clean_overrides_rejects_invalid_numbers(value):
    with pytest.raises(LayoutError):
        clean_overrides({"metrics": {"spend": value}}, set())


def test_cards_show_adjusted_value_and_comparison():
    block = {"id": "c", "type": "cards", "size": "large", "title": "",
             "metrics": ["purchases", "cost_per_purchase"]}

    view = build_blocks([block], snapshot_data(),
                        {"metrics": {"purchases": 20}}, TODAY)[0]
    purchases, cost = view["cards"]

    assert purchases["display"] == "20"
    assert purchases["edited"] is True
    assert purchases["meta_display"] == "10"
    assert purchases["variation"] == 300  # 5 -> 20
    assert purchases["tone"] == "positive"
    assert cost["display"] == "R$ 15,00"
    assert cost["edited"] is False


# ------------------------------------------------------------
# Blocos
# ------------------------------------------------------------

def test_daily_chart_fills_days_without_delivery():
    block = clean_layout([{"type": "chart", "chart": "bar", "dimension": "day",
                           "metrics": ["purchases"]}])[0]

    view = build_blocks([block], snapshot_data(), {}, TODAY)[0]["view"]

    assert view["dates"] == ["2026-10-01", "2026-10-02", "2026-10-03"]
    assert view["datasets"][0]["values"] == [4, 0, 6]


def test_campaign_table_sorted_by_first_metric():
    block = clean_layout([{"type": "table", "dimension": "campaign",
                           "metrics": ["purchases", "spend"]}])[0]

    rows = build_blocks([block], snapshot_data(), {}, TODAY)[0]["view"]["rows"]

    assert [row["label"] for row in rows] == ["Fundo", "Topo"]
    assert rows[0]["cells"] == ["8", "R$ 50,00"]


def test_age_in_natural_order_unknown_last():
    block = clean_layout([{"type": "chart", "chart": "bar", "dimension": "age",
                           "metrics": ["purchases"]}])[0]

    view = build_blocks([block], snapshot_data(), {}, TODAY)[0]["view"]

    assert view["labels"] == ["18-24", "45-54", "Não informado"]


def test_text_block_uses_adjusted_text():
    block = {"id": "t1", "type": "text", "title": "Análise", "body": "Padrão"}

    view = build_blocks([block], snapshot_data(),
                        {"texts": {"t1": "Deste mês"}}, TODAY)[0]

    assert view["body"] == "Deste mês"
    assert view["edited"] is True


# ------------------------------------------------------------
# Modelo
# ------------------------------------------------------------

@pytest.mark.parametrize("preset", list(PRESETS))
def test_presets_are_valid(preset):
    assert clean_layout(preset_layout(preset)) == preset_layout(preset)


def test_default_layout_follows_client_kpi():
    sales = default_layout("cost_per_purchase")

    assert KPI_PRESET["roas"] == "sales"
    assert "purchases" in sales[0]["metrics"]
    assert "leads" in default_layout("cost_per_lead")[0]["metrics"]
    assert "conversations" in default_layout(None)[0]["metrics"]


@pytest.mark.parametrize("block, message", [
    ({"type": "nada"}, "Tipo"),
    ({"type": "cards", "metrics": []}, "pelo menos uma"),
    ({"type": "cards", "metrics": ["inexistente"]}, "inválida"),
    ({"type": "cards", "metrics": list(METRICS)[:9]}, "no máximo"),
    # Vídeo só existe no total do período, não por dia.
    ({"type": "chart", "dimension": "day", "metrics": ["video_25"]}, "inválida"),
    ({"type": "chart", "dimension": "day", "chart": "doughnut",
      "metrics": ["spend"]}, "rosca"),
    ({"type": "table", "dimension": "semana", "metrics": ["spend"]}, "abrir"),
])
def test_invalid_blocks_are_rejected(block, message):
    with pytest.raises(LayoutError, match=message):
        clean_layout([block])


def test_empty_layout_is_rejected():
    with pytest.raises(LayoutError):
        clean_layout([])


def test_layout_cleaning_fixes_ids_and_options():
    blocks = clean_layout([
        {"id": "igual", "type": "text", "body": "a"},
        {"id": "igual", "type": "text", "body": "b"},
        {"id": "<script>", "type": "chart", "dimension": "gender",
         "chart": "doughnut", "metrics": ["spend", "purchases"],
         "show_log": True, "limit": 999},
    ])

    ids = [block["id"] for block in blocks]

    assert len(set(ids)) == 3
    assert blocks[2]["id"] != "<script>"
    assert blocks[2]["metrics"] == ["spend"]  # rosca: uma métrica
    assert blocks[2]["show_log"] is False     # log só no gráfico por dia
    assert blocks[2]["limit"] == 10


# ------------------------------------------------------------
# Quando buscar de novo na Meta
# ------------------------------------------------------------

def stale(generated_minutes_ago, until, data=None):
    return is_stale(
        data or {"version": DATA_VERSION},
        NOW - timedelta(minutes=generated_minutes_ago),
        until,
        NOW,
    )


def test_recent_period_is_stale_after_one_hour():
    assert stale(30, TODAY) is False
    assert stale(61, TODAY) is True


def test_period_within_attribution_window_is_stale_after_one_day():
    until = TODAY - timedelta(days=10)

    assert stale(60 * 5, until) is False
    assert stale(60 * 25, until) is True


def test_old_period_never_goes_stale_by_itself():
    assert stale(60 * 24 * 90, TODAY - timedelta(days=60)) is False


def test_snapshot_in_old_format_is_stale():
    assert stale(1, TODAY - timedelta(days=60), {"version": 0}) is True


# ------------------------------------------------------------
# Busca na Meta (simulada)
# ------------------------------------------------------------

def fake_meta(failing=()):
    """Responde cada consulta de insights como a Meta, por conta."""
    def request(account_id, token, params):
        if account_id in failing:
            raise RuntimeError("conta bloqueada")

        spend = "100" if account_id == "act_1" else "50"
        base = {
            "spend": spend, "impressions": "1000", "inline_link_clicks": "10",
            "actions": [{"action_type": "omni_purchase", "value": "2"}],
        }

        if params.get("time_increment"):
            return [{**base, "date_start": "2026-10-01"}]

        if params.get("level") == "campaign":
            return [{**base, "campaign_id": "c1", "campaign_name": "Vendas"}]

        if params.get("level") == "ad":
            return [{**base, "ad_id": f"ad-{account_id}", "ad_name": "Criativo"}]

        if params.get("breakdowns") == "gender":
            return [{**base, "gender": "female"}]

        if params.get("breakdowns") == "age":
            return [{**base, "age": "25-34"}]

        if params.get("breakdowns") == "publisher_platform":
            return [{**base, "publisher_platform": "instagram"}]

        return [base]

    return request


@pytest.fixture
def meta(monkeypatch):
    monkeypatch.setattr(
        client_report_service, "_fetch_thumbnails", lambda ads, token: None
    )

    def install(failing=()):
        monkeypatch.setattr(
            client_report_service, "_insights_request", fake_meta(failing)
        )

    return install


def test_fetch_report_merges_accounts(meta):
    meta()

    data = client_report_service.fetch_report(
        ["act_1", "act_2"], "token", date(2026, 10, 1), date(2026, 10, 31)
    )

    assert data["totals"]["spend"] == 150
    assert data["totals"]["purchases"] == 4
    assert data["previous_totals"]["spend"] == 150
    assert data["previous_since"] == "2026-08-31"
    assert data["campaign"] == [
        {**data["campaign"][0], "label": "Vendas", "spend": 150}
    ]
    assert len(data["ad"]) == 2
    assert data["gender"][0]["label"] == "Feminino"
    assert data["platform"][0]["label"] == "Instagram"


def test_account_that_fails_is_left_out(meta):
    meta(failing={"act_2"})

    data = client_report_service.fetch_report(
        ["act_1", "act_2"], "token", date(2026, 10, 1), date(2026, 10, 31)
    )

    assert data["totals"]["spend"] == 100
    assert data["account_errors"] == ["act_2"]


def test_all_accounts_failing_raises(meta):
    meta(failing={"act_1"})

    with pytest.raises(client_report_service.ReportUnavailable):
        client_report_service.fetch_report(
            ["act_1"], "token", date(2026, 10, 1), date(2026, 10, 31)
        )
