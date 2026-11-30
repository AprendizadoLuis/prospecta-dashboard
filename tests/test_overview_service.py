from datetime import date

from services.overview_service import _metrics, parse_daily_rows

CONVERSATION = "onsite_conversion.messaging_conversation_started_7d"


def test_daily_rows_are_parsed_per_day():
    rows = [
        {
            "date_start": "2026-10-01",
            "date_stop": "2026-10-01",
            "spend": "152.37",
            "impressions": "10480",
            "clicks": "310",
            "actions": [
                {"action_type": CONVERSATION, "value": "12"},
                {"action_type": "link_click", "value": "40"},
                {"action_type": "omni_purchase", "value": "3"},
            ],
            "action_values": [
                {"action_type": "omni_purchase", "value": "897.50"},
            ],
        },
        {
            "date_start": "2026-10-02",
            "date_stop": "2026-10-02",
            "spend": "80",
            "impressions": "5000",
        },
    ]

    assert parse_daily_rows(rows) == [
        (
            date(2026, 10, 1), 152.37, 10480, 40.0, 12.0, 310,
            {CONVERSATION: 12.0, "link_click": 40.0, "omni_purchase": 3.0},
            {"omni_purchase": 897.5},
        ),
        (date(2026, 10, 2), 80.0, 5000, 0.0, 0.0, 0, {}, {}),
    ]


def test_every_action_is_kept_so_any_column_can_be_built_later():
    rows = [{
        "date_start": "2026-10-01",
        "actions": [
            {"action_type": "qualquer.acao.nova", "value": "5"},
            {"action_type": "qualquer.acao.nova", "value": "2"},
            {"value": "9"},
        ],
    }]

    assert parse_daily_rows(rows)[0][6] == {"qualquer.acao.nova": 7.0}


def test_link_clicks_keep_the_same_rule_as_before():
    # O Overview sempre somou link_click e inline_link_click; a troca
    # do cache pelo banco não pode mudar os números.
    rows = [{
        "date_start": "2026-10-01",
        "spend": "10",
        "impressions": "100",
        "actions": [
            {"action_type": "link_click", "value": "7"},
            {"action_type": "inline_link_click", "value": "5"},
        ],
    }]

    assert parse_daily_rows(rows)[0][3] == 12.0


def test_missing_fields_become_zero():
    assert parse_daily_rows([{"date_start": "2026-10-01"}]) == [
        (date(2026, 10, 1), 0.0, 0, 0.0, 0.0, 0, {}, {}),
    ]
    assert parse_daily_rows([]) == []


def test_derived_metrics():
    metrics = _metrics(
        spend=200.0, impressions=10000, link_clicks=150.0, conversations=20.0
    )

    assert metrics["cost_per_conversation"] == 10
    assert metrics["ctr"] == 1.5
    assert metrics["cpm"] == 20


def test_derived_metrics_without_delivery_are_zero():
    metrics = _metrics(0.0, 0, 0.0, 0.0)

    assert (
        metrics["cost_per_conversation"], metrics["ctr"], metrics["cpm"]
    ) == (0, 0, 0)
