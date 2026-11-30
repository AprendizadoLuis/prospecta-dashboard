from datetime import date, datetime, timedelta, timezone

import pytest

from services.optimization_log_service import (
    CATEGORIES,
    HYPOTHESIS_REQUIRED,
    build_chart_markers,
    chart_categories,
    fill_daily_gaps,
    group_by_day,
    parse_occurred_at,
    read_log_form,
    validate_log,
)
from services.task_service import APP_TZ

NOW = datetime(2026, 10, 12, 15, 0, tzinfo=APP_TZ)
ACCOUNTS = {"act_111", "act_222"}


def form(**overrides):
    data = {
        "ad_account_id": "act_111",
        "occurred_at": "2026-10-10T14:30",
        "level": "campaign",
        "entity_name": "  [Conversas]   Público frio ",
        "category": "orcamento",
        "change_summary": " Aumentei o orçamento diário ",
        "before_value": "R$ 50,00/dia",
        "after_value": "R$ 80,00/dia",
        "hypothesis": "CPA estável há 7 dias; há espaço para escalar.",
        "client_visible": "1",
        "task_id": "",
    }
    data.update(overrides)
    return data


def validate(**overrides):
    return validate_log(read_log_form(form(**overrides)), ACCOUNTS, NOW)


# ------------------------------------------------------------
# Formulário
# ------------------------------------------------------------

def test_form_is_read_and_normalized():
    data = read_log_form(form())

    assert data["occurred_at"] == datetime(2026, 10, 10, 14, 30, tzinfo=APP_TZ)
    assert data["entity_name"] == "[Conversas] Público frio"
    assert data["change_summary"] == "Aumentei o orçamento diário"
    assert data["client_visible"] is True
    assert data["task_id"] is None


def test_date_typed_in_the_form_is_brasilia_time():
    parsed = parse_occurred_at("2026-10-10T14:30")

    assert parsed.astimezone(timezone.utc) == datetime(
        2026, 10, 10, 17, 30, tzinfo=timezone.utc
    )
    assert parse_occurred_at("") is None
    assert parse_occurred_at("ontem") is None


def test_client_visible_defaults_to_false():
    data = read_log_form({k: v for k, v in form().items() if k != "client_visible"})

    assert data["client_visible"] is False


def test_valid_log_has_no_error():
    assert validate() is None


def test_account_is_optional_but_must_belong_to_the_client():
    assert validate(ad_account_id="") is None
    assert validate(ad_account_id="act_de_outro_cliente") is not None


@pytest.mark.parametrize(
    "overrides",
    [
        {"occurred_at": ""},
        {"occurred_at": "isto não é data"},
        # Mudança no futuro não faz sentido.
        {"occurred_at": "2026-10-13T09:00"},
        {"level": "pixel"},
        {"category": ""},
        {"category": "outra"},
        {"change_summary": "   "},
        {"task_id": "nao-e-uuid"},
    ],
)
def test_invalid_log_is_rejected(overrides):
    assert validate(**overrides) is not None


# ------------------------------------------------------------
# Hipótese
# ------------------------------------------------------------

@pytest.mark.parametrize("category", HYPOTHESIS_REQUIRED)
def test_hypothesis_is_required_for_budget_audience_and_creative(category):
    error = validate(category=category, hypothesis="   ")

    assert error is not None and "hipótese" in error.lower()
    assert validate(category=category, hypothesis="Teste de escala.") is None


@pytest.mark.parametrize(
    "category", [key for key in CATEGORIES if key not in HYPOTHESIS_REQUIRED]
)
def test_hypothesis_is_optional_for_the_other_categories(category):
    assert validate(category=category, hypothesis="") is None


def test_the_three_required_categories_are_the_ones_requested():
    assert set(HYPOTHESIS_REQUIRED) == {"orcamento", "publico", "criativo"}


# ------------------------------------------------------------
# Categorias
# ------------------------------------------------------------

def test_categories_match_the_spec_and_have_distinct_colors():
    assert list(CATEGORIES) == [
        "orcamento", "publico", "criativo", "lance_objetivo",
        "estrutura", "pausa_ativacao", "pagina_oferta", "rastreamento",
    ]

    colors = [category["color"] for category in chart_categories()]

    assert len(set(colors)) == len(CATEGORIES)


# ------------------------------------------------------------
# Gráfico: dias sem dados
# ------------------------------------------------------------

def test_days_without_data_are_filled_with_zero():
    daily = [
        {"date": "2026-10-01", "spend": 50.0, "impressions": 900, "reach": 700, "conversations": 4},
        {"date": "2026-10-04", "spend": 30.0, "impressions": 500, "reach": 400, "conversations": 2},
    ]

    filled = fill_daily_gaps(daily, date(2026, 10, 1), date(2026, 10, 5), date(2026, 10, 12))

    assert [row["date"] for row in filled] == [
        "2026-10-01", "2026-10-02", "2026-10-03", "2026-10-04", "2026-10-05",
    ]
    assert filled[0] is daily[0]
    assert filled[1] == {
        "date": "2026-10-02", "spend": 0, "impressions": 0, "reach": 0, "conversations": 0,
    }
    assert filled[3]["conversations"] == 2


def test_future_days_are_not_created():
    filled = fill_daily_gaps([], date(2026, 10, 10), date(2026, 10, 20), date(2026, 10, 12))

    assert [row["date"] for row in filled] == [
        "2026-10-10", "2026-10-11", "2026-10-12",
    ]
    assert filled[0]["spend"] == 0 and filled[0]["conversations"] == 0


def test_period_already_complete_is_unchanged():
    daily = [{"date": "2026-10-01", "spend": 1.0}, {"date": "2026-10-02", "spend": 2.0}]

    assert fill_daily_gaps(daily, date(2026, 10, 1), date(2026, 10, 2), date(2026, 10, 12)) == daily


# ------------------------------------------------------------
# Gráfico: marcadores
# ------------------------------------------------------------

def log(day, hour, category="orcamento", summary="Mudança", hypothesis=None, author="Ana"):
    occurred_at = datetime(2026, 10, day, hour, 0, tzinfo=APP_TZ)

    return {
        "occurred_at": occurred_at,
        "day": occurred_at.date(),
        "author_name": author,
        "category": category,
        "category_label": CATEGORIES[category]["label"],
        "change_summary": summary,
        "hypothesis": hypothesis,
        "entity_name": None,
    }


def test_several_changes_on_the_same_day_become_one_marker():
    logs = [
        log(8, 16, "criativo", "Troquei o vídeo", "Fadiga do criativo."),
        log(8, 9, "orcamento", "Subi o orçamento", "Escalar."),
        log(5, 11, "publico", "Novo público", "Testar lookalike."),
        log(8, 12, "orcamento", "Subi de novo", "Escalar mais."),
    ]

    markers = build_chart_markers(logs)

    assert [(m["date"], len(m["items"])) for m in markers] == [
        ("2026-10-05", 1),
        ("2026-10-08", 3),
    ]
    # Dentro do dia, em ordem de horário.
    assert [item["time"] for item in markers[1]["items"]] == ["09:00", "12:00", "16:00"]
    assert markers[1]["items"][0] == {
        "time": "09:00",
        "author": "Ana",
        "category": "orcamento",
        "category_label": "Orçamento",
        "summary": "Subi o orçamento",
        "hypothesis": "Escalar.",
        "entity": None,
    }


def test_marker_day_follows_brasilia_calendar():
    # 23h30 do dia 8 em Brasília já é dia 9 em UTC.
    late = datetime(2026, 10, 9, 2, 30, tzinfo=timezone.utc).astimezone(APP_TZ)
    item = {**log(8, 23), "occurred_at": late, "day": late.date()}

    assert build_chart_markers([item])[0]["date"] == "2026-10-08"


def test_no_logs_no_markers():
    assert build_chart_markers([]) == []


# ------------------------------------------------------------
# Linha do tempo
# ------------------------------------------------------------

def test_timeline_is_grouped_by_day_keeping_the_order():
    logs = [log(8, 16), log(8, 9), log(5, 11)]

    groups = group_by_day(logs)

    assert [(g["day"], len(g["logs"])) for g in groups] == [
        (date(2026, 10, 8), 2),
        (date(2026, 10, 5), 1),
    ]
    assert groups[0]["logs"][0]["occurred_at"] - groups[0]["logs"][1]["occurred_at"] == timedelta(hours=7)
