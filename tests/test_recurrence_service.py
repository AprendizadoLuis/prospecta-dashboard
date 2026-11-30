from datetime import date, datetime
from decimal import Decimal

import pytest

from services.recurrence_service import (
    describe_frequency,
    first_on_or_after,
    next_after,
    occurrences_to_create,
    validate_recurrence_data,
)
from services.task_service import APP_TZ

CLIENT_ID = "11111111-1111-1111-1111-111111111111"
USER_ID = "22222222-2222-2222-2222-222222222222"

# Segunda-feira.
MONDAY = date(2026, 10, 5)


# ------------------------------------------------------------
# Próximas datas
# ------------------------------------------------------------

@pytest.mark.parametrize("frequency, day, expected", [
    ("weekly", date(2026, 10, 1), MONDAY),
    ("weekly", MONDAY, MONDAY),
    ("weekly", date(2026, 10, 6), date(2026, 10, 12)),
    ("weekly", date(2026, 10, 12), date(2026, 10, 12)),
    ("biweekly", date(2026, 10, 6), date(2026, 10, 19)),
    ("biweekly", date(2026, 10, 19), date(2026, 10, 19)),
    ("biweekly", date(2026, 10, 20), date(2026, 11, 2)),
    ("monthly", date(2026, 10, 6), date(2026, 11, 5)),
    ("monthly", date(2026, 11, 5), date(2026, 11, 5)),
    ("monthly", date(2027, 1, 1), date(2027, 1, 5)),
])
def test_first_on_or_after(frequency, day, expected):
    assert first_on_or_after(MONDAY, frequency, day) == expected


def test_monthly_on_day_31_uses_last_day_without_drifting():
    start = date(2026, 1, 31)
    dates = [start]

    for _ in range(4):
        dates.append(next_after(start, "monthly", dates[-1]))

    assert dates == [
        date(2026, 1, 31),
        date(2026, 2, 28),
        date(2026, 3, 31),
        date(2026, 4, 30),
        date(2026, 5, 31),
    ]


def test_weekly_keeps_the_weekday():
    day = MONDAY

    for _ in range(10):
        day = next_after(MONDAY, "weekly", day)
        assert day.weekday() == 0


# ------------------------------------------------------------
# O que a geração cria
# ------------------------------------------------------------

def test_creates_this_week_and_next_ahead_of_time():
    # Hoje: quarta 07/10. Gera até 14/10 (7 dias à frente).
    dates, next_occurrence = occurrences_to_create(
        MONDAY, "weekly", date(2026, 10, 12), date(2026, 10, 7)
    )

    assert dates == [date(2026, 10, 12)]
    assert next_occurrence == date(2026, 10, 19)


def test_includes_today():
    dates, next_occurrence = occurrences_to_create(
        MONDAY, "weekly", MONDAY, MONDAY
    )

    assert dates == [MONDAY, date(2026, 10, 12)]
    assert next_occurrence == date(2026, 10, 19)


def test_nothing_to_create_before_the_window():
    dates, next_occurrence = occurrences_to_create(
        MONDAY, "monthly", date(2026, 11, 5), date(2026, 10, 7)
    )

    assert dates == []
    assert next_occurrence == date(2026, 11, 5)


def test_skips_past_dates_instead_of_creating_overdue_tasks():
    # Ficou um mês sem gerar (pausada, responsável inativo).
    dates, next_occurrence = occurrences_to_create(
        MONDAY, "weekly", MONDAY, date(2026, 11, 4)
    )

    assert dates == [date(2026, 11, 9)]
    assert next_occurrence == date(2026, 11, 16)


# ------------------------------------------------------------
# Texto
# ------------------------------------------------------------

@pytest.mark.parametrize("frequency, start, expected", [
    ("weekly", MONDAY, "Toda segunda-feira"),
    ("weekly", date(2026, 10, 10), "Todo sábado"),
    ("biweekly", date(2026, 10, 7), "A cada 2 semanas, na quarta-feira"),
    ("biweekly", date(2026, 10, 11), "A cada 2 semanas, no domingo"),
    ("monthly", date(2026, 10, 15), "Todo dia 15"),
    ("monthly", date(2026, 10, 31), "Todo dia 31 (ou o último dia do mês)"),
])
def test_describe_frequency(frequency, start, expected):
    assert describe_frequency(frequency, start) == expected


# ------------------------------------------------------------
# Validação
# ------------------------------------------------------------

def valid_data(**overrides):
    data = {
        "title": "Otimização semanal",
        "client_id": CLIENT_ID,
        "assigned_to": USER_ID,
        "task_type": "optimization",
        "priority": "medium",
        "frequency": "weekly",
        "estimated_hours": Decimal("1"),
        "due_date": datetime(2026, 10, 12, 18, 0, tzinfo=APP_TZ),
    }
    data.update(overrides)
    return data


def test_valid_recurrence():
    assert validate_recurrence_data(valid_data()) is None


def test_planning_is_not_required():
    assert validate_recurrence_data(valid_data(planning=None)) is None


@pytest.mark.parametrize("field, value", [
    ("title", ""),
    ("client_id", "x"),
    ("assigned_to", None),
    ("task_type", "nope"),
    ("priority", "nope"),
    ("frequency", "daily"),
    ("frequency", None),
    ("due_date", None),
    ("estimated_hours", None),
])
def test_invalid_recurrence(field, value):
    assert validate_recurrence_data(valid_data(**{field: value}))


# ------------------------------------------------------------
# Previsão do calendário
# ------------------------------------------------------------

def test_projection_starts_after_what_was_already_created():
    from services.recurrence_service import project_dates

    # 05/10 e 12/10 já viraram tarefa (next_occurrence = 19/10).
    assert project_dates(
        MONDAY, "weekly", date(2026, 10, 19), date(2026, 10, 1), date(2026, 11, 2)
    ) == [date(2026, 10, 19), date(2026, 10, 26), date(2026, 11, 2)]


def test_projection_respects_the_period():
    from services.recurrence_service import project_dates

    assert project_dates(
        MONDAY, "monthly", MONDAY, date(2026, 12, 1), date(2027, 1, 31)
    ) == [date(2026, 12, 5), date(2027, 1, 5)]
    assert project_dates(
        MONDAY, "biweekly", MONDAY, date(2026, 10, 6), date(2026, 10, 18)
    ) == []
