"""Pace de investimento: cálculo puro (services/pace_metrics.py)."""

from datetime import date, timedelta

import pytest

from services import pace_metrics as pace

THRESHOLDS = {"warning": 100, "critical": 300}


def every_day(since, until, value):
    days = {}
    day = since

    while day <= until:
        days[day] = value
        day += timedelta(days=1)

    return days


# ------------------------------------------------------------
# Datas
# ------------------------------------------------------------

def test_weeks_run_monday_to_sunday_and_are_cut_at_the_month():
    weeks = pace.month_weeks(date(2026, 11, 18))

    assert weeks[0] == (date(2026, 11, 1), date(2026, 11, 1))
    assert weeks[1] == (date(2026, 11, 2), date(2026, 11, 8))
    assert weeks[-1] == (date(2026, 11, 30), date(2026, 11, 30))
    assert sum((end - start).days + 1 for start, end in weeks) == 30


def test_last_closed_week_is_the_previous_monday_to_sunday():
    assert pace.last_closed_week(date(2026, 11, 2)) == (
        date(2026, 10, 26), date(2026, 11, 1)
    )
    # Quinta-feira: ainda vale a semana que fechou no domingo passado.
    assert pace.last_closed_week(date(2026, 11, 12)) == (
        date(2026, 11, 2), date(2026, 11, 8)
    )


def test_daily_target_follows_the_days_of_each_month():
    # Seis dias de outubro (31 dias) e um de novembro (30 dias).
    expected = pace.expected_between(
        3100, date(2026, 10, 26), date(2026, 11, 1)
    )

    assert expected == pytest.approx(600 + 3100 / 30)


# ------------------------------------------------------------
# Faixas
# ------------------------------------------------------------

@pytest.mark.parametrize(
    ("diff", "level", "direction"),
    [
        (0, "ok", None),
        (100, "ok", None),
        (-100, "ok", None),
        (100.01, "warning", "over"),
        (-150, "warning", "under"),
        (300, "warning", "over"),
        (301, "critical", "over"),
        (-450, "critical", "under"),
    ],
)
def test_classify_uses_the_amounts_in_both_directions(diff, level, direction):
    assert pace.classify(diff, 100, 300) == {
        "level": level, "direction": direction,
    }


def test_status_label_says_level_and_side():
    assert pace.status_label({"level": "critical", "direction": "over"}) == (
        "Crítico · acima"
    )
    assert pace.status_label({"level": "warning", "direction": "under"}) == (
        "Atenção · abaixo"
    )
    assert pace.status_label({"level": "ok", "direction": None}) == "No pace"


# ------------------------------------------------------------
# Linha da tabela
# ------------------------------------------------------------

def test_platform_on_pace_counts_until_yesterday():
    start = date(2026, 11, 1)
    reference = date(2026, 11, 11)
    daily = every_day(start, reference, 100.0)
    # O dia de hoje não conta, mesmo que já tenha gasto.
    daily[date(2026, 11, 12)] = 999.0

    row = pace.build_platform(
        "meta", 3000, daily, start, reference, THRESHOLDS
    )

    assert row["expected"] == pytest.approx(1100)
    assert row["spend"] == pytest.approx(1100)
    assert row["status"]["level"] == "ok"
    assert row["elapsed_days"] == 11


def test_week_states_closed_in_progress_and_future():
    start = date(2026, 11, 1)
    reference = date(2026, 11, 11)
    row = pace.build_platform(
        "meta", 3000, every_day(start, reference, 100.0), start, reference,
        THRESHOLDS,
    )

    states = [week["state"] for week in row["weeks"]]

    assert states == [
        "closed", "closed", "in_progress", "future", "future", "future",
    ]

    in_progress = row["weeks"][2]
    # Semana de 09/11 a 15/11 comparada só até ontem (09, 10 e 11).
    assert in_progress["expected"] == pytest.approx(300)
    assert in_progress["spend"] == pytest.approx(300)

    future = row["weeks"][3]
    assert future["spend"] is None
    assert future["expected"] == pytest.approx(700)


def test_each_week_has_its_own_status():
    start = date(2026, 11, 1)
    reference = date(2026, 11, 15)
    daily = every_day(start, reference, 100.0)

    # Semana de 02 a 08: R$ 200 acima (atenção).
    daily[date(2026, 11, 3)] += 200
    # Semana de 09 a 15: R$ 400 abaixo (crítico).
    for day in (9, 10, 11, 12):
        daily[date(2026, 11, day)] = 0.0

    row = pace.build_platform("meta", 3000, daily, start, reference, THRESHOLDS)

    assert row["weeks"][1]["status"]["level"] == "warning"
    assert row["weeks"][1]["status"]["direction"] == "over"
    assert row["weeks"][2]["status"]["level"] == "critical"
    assert row["weeks"][2]["status"]["direction"] == "under"


def test_month_band_grows_with_the_days_elapsed():
    start = date(2026, 11, 1)

    # Dia 14 (14 dias decorridos): faixas de R$ 200 e R$ 600 no mês.
    reference = date(2026, 11, 14)
    daily = every_day(start, reference, 100.0)
    daily[date(2026, 11, 2)] += 250

    row = pace.build_platform("meta", 3000, daily, start, reference, THRESHOLDS)

    # R$ 250 acima passa da faixa de atenção do mês (R$ 200).
    assert row["diff"] == pytest.approx(250)
    assert row["status"]["level"] == "warning"

    # R$ 150 acima seria atenção numa semana, mas no mês ainda é pace.
    daily[date(2026, 11, 2)] -= 100
    row = pace.build_platform("meta", 3000, daily, start, reference, THRESHOLDS)

    assert row["diff"] == pytest.approx(150)
    assert row["status"]["level"] == "ok"


def test_incomplete_data_never_gets_a_pace_status():
    start = date(2026, 11, 1)
    reference = date(2026, 11, 11)

    row = pace.build_platform(
        "google", 3000, {}, start, reference, THRESHOLDS,
        incomplete="Erro na última sincronização do Google Ads.",
    )

    assert row["status"]["level"] == "incomplete"
    assert {week["status"]["level"] for week in row["weeks"] if week["status"]} == {
        "incomplete"
    }


def test_platform_without_budget_or_spend_is_hidden():
    start = date(2026, 11, 1)

    assert pace.build_platform(
        "google", 0, {}, start, date(2026, 11, 11), THRESHOLDS
    ) is None


def test_spend_without_budget_shows_up():
    start = date(2026, 11, 1)
    row = pace.build_platform(
        "google", None, {date(2026, 11, 3): 80.0}, start, date(2026, 11, 11),
        THRESHOLDS,
    )

    assert row["status"]["level"] == "unbudgeted"
    assert row["spend"] == 80.0


def test_first_day_of_the_month_waits_for_data():
    start = date(2026, 11, 1)
    row = pace.build_platform(
        "meta", 3000, {}, start, date(2026, 10, 31), THRESHOLDS
    )

    assert row["status"]["level"] == "pending"
    assert row["expected"] == 0
    assert all(week["state"] == "future" for week in row["weeks"])


def test_total_sums_platforms_without_status():
    start = date(2026, 11, 1)
    reference = date(2026, 11, 11)
    meta = pace.build_platform(
        "meta", 3000, every_day(start, reference, 100.0), start, reference,
        THRESHOLDS,
    )
    google = pace.build_platform(
        "google", 1500, every_day(start, reference, 50.0), start, reference,
        THRESHOLDS,
    )

    total = pace.build_total([meta, google])

    assert total["budget"] == 4500
    assert total["spend"] == pytest.approx(1650)
    assert total["weeks"][3]["spend"] is None
    assert "status" not in total


def test_one_platform_off_pace_is_not_hidden_by_the_total():
    start = date(2026, 11, 1)
    reference = date(2026, 11, 7)
    meta = pace.build_platform(
        "meta", 3000, every_day(start, reference, 160.0), start, reference,
        THRESHOLDS,
    )
    google = pace.build_platform(
        "google", 3000, every_day(start, reference, 40.0), start, reference,
        THRESHOLDS,
    )

    assert pace.build_total([meta, google])["diff"] == pytest.approx(0)
    assert meta["status"]["level"] == "critical"
    assert google["status"]["level"] == "critical"
    assert pace.severity([meta, google]) == 0


def test_summary_counts_platforms_by_status():
    start = date(2026, 11, 1)
    reference = date(2026, 11, 7)
    ok = pace.build_platform(
        "meta", 3000, every_day(start, reference, 100.0), start, reference,
        THRESHOLDS,
    )
    critical = pace.build_platform(
        "google", 3000, {}, start, reference, THRESHOLDS
    )

    summary = pace.summarize([{"platforms": [ok, critical]}])

    assert summary["counts"]["ok"] == 1
    assert summary["counts"]["critical"] == 1
    assert summary["off_pace"] == 1
    assert summary["budget"] == 6000


# ------------------------------------------------------------
# Alerta de segunda-feira
# ------------------------------------------------------------

def test_alert_covers_the_whole_week_across_months():
    # Segunda, 02/11: a semana de 26/10 a 01/11 é avaliada inteira.
    monday = date(2026, 11, 2)
    daily = every_day(date(2026, 10, 1), date(2026, 11, 1), 150.0)

    alert = pace.build_alert(3100, daily, monday, THRESHOLDS)

    assert alert["kind"] == "pace_over"
    assert alert["week_start"] == date(2026, 10, 26)
    assert alert["week_end"] == date(2026, 11, 1)
    assert alert["spend"] == pytest.approx(1050)
    assert alert["expected"] == pytest.approx(600 + 3100 / 30)
    assert alert["level"] == "critical"
    # O acumulado é do mês em que a semana termina (só o dia 01/11).
    assert alert["month_spend"] == pytest.approx(150)
    assert alert["month_expected"] == pytest.approx(3100 / 30)


def test_alert_on_pace_returns_nothing():
    monday = date(2026, 11, 9)
    daily = every_day(date(2026, 11, 1), date(2026, 11, 8), 100.0)

    assert pace.build_alert(3000, daily, monday, THRESHOLDS) is None


def test_alert_under_pace_is_a_warning_when_inside_critical():
    monday = date(2026, 11, 9)
    daily = every_day(date(2026, 11, 1), date(2026, 11, 8), 100.0)
    daily[date(2026, 11, 4)] = 0.0
    daily[date(2026, 11, 5)] = 50.0

    alert = pace.build_alert(3000, daily, monday, THRESHOLDS)

    assert alert["kind"] == "pace_under"
    assert alert["level"] == "warning"
    assert alert["diff"] == pytest.approx(-150)


def test_alert_for_spend_without_budget():
    monday = date(2026, 11, 9)

    alert = pace.build_alert(0, {date(2026, 11, 5): 40.0}, monday, THRESHOLDS)

    assert alert["kind"] == "pace_unbudgeted"
    assert alert["level"] == "warning"
    assert pace.build_alert(0, {}, monday, THRESHOLDS) is None


def test_alert_texts_mention_week_amount_and_month():
    monday = date(2026, 11, 9)
    daily = every_day(date(2026, 11, 1), date(2026, 11, 8), 100.0)
    daily[date(2026, 11, 3)] = 500.0

    title, detail = pace.alert_texts(
        pace.build_alert(3000, daily, monday, THRESHOLDS), "Meta Ads"
    )

    assert title == "Meta Ads R$ 400,00 acima do pace"
    assert "Semana de 02/11 a 08/11" in detail
    assert "gastou R$ 1.100,00 de R$ 700,00 esperados" in detail
    assert "No mês: R$ 400,00 acima do esperado" in detail


# ------------------------------------------------------------
# Formulário e texto
# ------------------------------------------------------------

@pytest.mark.parametrize(
    ("typed", "value"),
    [
        ("", None),
        ("0", None),
        ("1500", 1500.0),
        ("1.500", 1500.0),
        ("1.500,50", 1500.5),
        ("1500,5", 1500.5),
        ("1500.50", 1500.5),
        ("R$ 2.000,00", 2000.0),
        ("12.000.000", 12_000_000.0),
        ("abc", "invalid"),
        ("-10", "invalid"),
    ],
)
def test_parse_monthly_budget(typed, value):
    assert pace.parse_monthly_budget(typed) == value


def test_money_formatting():
    assert pace.format_brl(1234.5) == "R$ 1.234,50"
    assert pace.format_brl(-80) == "-R$ 80,00"
    assert pace.format_diff(120) == "+R$ 120,00"
    assert pace.format_diff(-0.001) == "R$ 0,00"
    assert pace.format_diff(None) == "–"
    assert pace.budget_input_value(1500) == "1500,00"
    assert pace.budget_input_value("invalid") == ""


def test_month_from_the_url():
    assert pace.is_valid_month("2026-11") == date(2026, 11, 1)
    assert pace.is_valid_month("2026-13") is None
    assert pace.is_valid_month("nov") is None
