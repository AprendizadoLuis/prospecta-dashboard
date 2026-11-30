from datetime import datetime, timezone
from decimal import Decimal

import pytest

from services.task_service import (
    APP_TZ,
    MAX_UNPLANNED_NOTE_LENGTH,
    clean_planning,
    describe_event,
    diff_events,
    format_hours,
    parse_due_date,
    parse_estimated_hours,
    validate_task_data,
)
from services.user_service import parse_weekly_capacity

CLIENT_ID = "11111111-1111-1111-1111-111111111111"
USER_ID = "22222222-2222-2222-2222-222222222222"
OTHER_USER_ID = "33333333-3333-3333-3333-333333333333"


def valid_data(**overrides):
    data = {
        "title": "Subir campanha",
        "client_id": CLIENT_ID,
        "assigned_to": USER_ID,
        "task_type": "campaign",
        "priority": "medium",
        "status": "pending",
        "estimated_hours": Decimal("2"),
        "due_date": datetime(2026, 9, 1, 18, 0, tzinfo=APP_TZ),
        "planning": "planned",
    }
    data.update(overrides)
    return data


# ------------------------------------------------------------
# Prazo
# ------------------------------------------------------------

def test_due_date_typed_in_form_is_brasilia_time():
    due = parse_due_date("2026-09-01T18:00")

    assert due.tzinfo is APP_TZ
    # 18h em Brasília = 21h UTC
    assert due.astimezone(timezone.utc) == datetime(
        2026, 9, 1, 21, 0, tzinfo=timezone.utc
    )


@pytest.mark.parametrize("value", ["", None, "amanhã", "2026-13-40T99:00"])
def test_invalid_due_date_returns_none(value):
    assert parse_due_date(value) is None


# ------------------------------------------------------------
# Estimativa
# ------------------------------------------------------------

@pytest.mark.parametrize(
    "value, expected",
    [
        ("0,5", Decimal("0.50")),
        ("0.5", Decimal("0.50")),
        ("8", Decimal("8.00")),
        (" 1,25 ", Decimal("1.25")),
    ],
)
def test_estimated_hours_accepts_comma_and_dot(value, expected):
    assert parse_estimated_hours(value) == expected


@pytest.mark.parametrize(
    "value", ["", None, "0", "-1", "abc", "1000", "NaN", "Infinity"]
)
def test_invalid_estimated_hours_returns_none(value):
    assert parse_estimated_hours(value) is None


@pytest.mark.parametrize(
    "value, expected",
    [
        (Decimal("0.50"), "0,5 h"),
        (Decimal("2.00"), "2 h"),
        (Decimal("10.00"), "10 h"),
        (Decimal("1.25"), "1,25 h"),
        (None, ""),
    ],
)
def test_format_hours(value, expected):
    assert format_hours(value) == expected


# ------------------------------------------------------------
# Validação
# ------------------------------------------------------------

def test_valid_task_has_no_error():
    assert validate_task_data(valid_data()) is None


@pytest.mark.parametrize(
    "field, value",
    [
        ("title", ""),
        ("client_id", ""),
        ("client_id", "nao-e-uuid"),
        ("assigned_to", ""),
        ("task_type", ""),
        ("task_type", "inexistente"),
        ("priority", "altissima"),
        ("status", "cancelled"),
        ("due_date", None),
        ("estimated_hours", None),
    ],
)
def test_required_and_invalid_fields_are_rejected(field, value):
    assert validate_task_data(valid_data(**{field: value})) is not None


# ------------------------------------------------------------
# Planejamento semanal
# ------------------------------------------------------------

def test_new_task_must_say_if_it_was_planned():
    assert validate_task_data(valid_data(planning=None)) is not None


def test_old_task_without_planning_can_stay_without_it():
    data = valid_data(planning=None)

    assert validate_task_data(data, planning_required=False) is None


def test_invalid_planning_is_rejected_even_when_optional():
    data = valid_data(planning="talvez")

    assert validate_task_data(data, planning_required=False) is not None


def test_unplanned_task_needs_a_reason():
    assert validate_task_data(valid_data(planning="unplanned")) is not None
    assert validate_task_data(valid_data(
        planning="unplanned", unplanned_reason="inexistente"
    )) is not None
    assert validate_task_data(valid_data(
        planning="unplanned", unplanned_reason="client_request"
    )) is None


def test_other_reason_needs_a_note():
    data = valid_data(planning="unplanned", unplanned_reason="other")

    assert validate_task_data(data) is not None
    assert validate_task_data({**data, "unplanned_note": "Pedido do sócio"}) is None


def test_unplanned_note_has_a_maximum_length():
    data = valid_data(
        planning="unplanned",
        unplanned_reason="internal",
        unplanned_note="x" * (MAX_UNPLANNED_NOTE_LENGTH + 1),
    )

    assert validate_task_data(data) is not None


def test_planned_task_drops_the_unplanned_reason():
    cleaned = clean_planning(valid_data(
        planning="planned",
        unplanned_reason="client_request",
        unplanned_note="sobrou do formulário",
    ))

    assert cleaned["unplanned_reason"] is None
    assert cleaned["unplanned_note"] is None


def test_unplanned_task_keeps_reason_and_note():
    cleaned = clean_planning(valid_data(
        planning="unplanned",
        unplanned_reason="account_issue",
        unplanned_note="Conta bloqueada",
    ))

    assert cleaned["unplanned_reason"] == "account_issue"
    assert cleaned["unplanned_note"] == "Conta bloqueada"


# ------------------------------------------------------------
# Histórico
# ------------------------------------------------------------

def test_no_events_when_nothing_changes():
    assert diff_events(valid_data(), valid_data()) == []


def test_other_fields_are_tracked():
    """Ticket #8: prioridade, descrição e os demais campos entram no histórico."""
    old = valid_data(estimated_hours=Decimal("2.00"))
    new = valid_data(
        priority="high",
        description="Outra descrição",
        estimated_hours=Decimal("3"),
    )

    assert diff_events(old, new) == [
        ("priority", "medium", "high"),
        ("estimated_hours", "2", "3"),
        ("description", None, None),
    ]


def test_same_hours_in_other_format_is_not_a_change():
    old = valid_data(estimated_hours=Decimal("2.00"))
    new = valid_data(estimated_hours=Decimal("2"))

    assert diff_events(old, new) == []


def test_describe_tracked_fields():
    assert describe_event("priority", "medium", "high", {}) == (
        "mudou a prioridade de Média para Alta"
    )
    assert describe_event("estimated_hours", "2", "3.5", {}) == (
        "mudou a estimativa de 2 h para 3,5 h"
    )
    assert describe_event("description", None, None, {}) == "editou a descrição"


def test_title_change_is_tracked():
    old = valid_data()
    new = valid_data(title="Outro título")

    assert diff_events(old, new) == [
        ("title", old["title"], "Outro título"),
    ]


def test_status_assignee_and_due_date_changes_are_tracked():
    old = valid_data()
    new = valid_data(
        status="in_progress",
        assigned_to=OTHER_USER_ID,
        due_date=datetime(2026, 9, 3, 18, 0, tzinfo=APP_TZ),
    )

    assert diff_events(old, new) == [
        ("status", "pending", "in_progress"),
        ("assigned_to", USER_ID, OTHER_USER_ID),
        ("due_date", "2026-09-01T18:00-03:00", "2026-09-03T18:00-03:00"),
    ]


def test_same_instant_in_another_timezone_is_not_a_change():
    old = valid_data(due_date=datetime(2026, 9, 1, 21, 0, tzinfo=timezone.utc))
    new = valid_data(due_date=datetime(2026, 9, 1, 18, 0, tzinfo=APP_TZ))

    assert diff_events(old, new) == []


def test_due_date_added_to_task_without_deadline():
    old = valid_data(due_date=None)
    new = valid_data()

    assert diff_events(old, new) == [
        ("due_date", None, "2026-09-01T18:00-03:00"),
    ]


# ------------------------------------------------------------
# Capacidade semanal
# ------------------------------------------------------------

@pytest.mark.parametrize(
    "value, expected",
    [
        ("40", Decimal("40.0")),
        ("37,5", Decimal("37.5")),
        ("0", Decimal("0.0")),
        ("168", Decimal("168.0")),
    ],
)
def test_weekly_capacity_accepts_valid_values(value, expected):
    assert parse_weekly_capacity(value) == expected


@pytest.mark.parametrize("value", ["", None, "-1", "169", "muito", "NaN"])
def test_weekly_capacity_rejects_invalid_values(value):
    assert parse_weekly_capacity(value) is None
