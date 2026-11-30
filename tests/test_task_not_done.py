"""Ticket #13: ocorrência recorrente "Não realizada"."""

from datetime import date

from services import flow_service as fs
from services import sprint_service as sp
from services.task_dates import delivery_state
from services.task_service import (
    NOT_DONE,
    OPEN_STATUSES,
    TASK_STATUS_LABELS,
    TASK_STATUSES,
    change_not_done,
)


def test_not_done_is_a_label_but_not_a_free_choice():
    assert TASK_STATUS_LABELS[NOT_DONE] == "Não realizada"
    assert NOT_DONE not in TASK_STATUSES
    assert NOT_DONE not in OPEN_STATUSES


def test_stages_do_not_override_not_done():
    assert fs.derive_status("work", True, NOT_DONE) == NOT_DONE
    assert fs.derive_status("final", False, NOT_DONE) == NOT_DONE


def test_not_done_has_no_delivery_state():
    assert delivery_state(date(2026, 11, 1), None, NOT_DONE, date(2026, 11, 30)) is None


def test_only_recurring_tasks_can_be_not_done():
    changed, error = change_not_done(
        {"id": "x", "status": "pending", "recurrence_id": None}, True, "u"
    )
    assert not changed and "recorrentes" in error


def test_nothing_changes_when_already_in_that_state():
    task = {"id": "x", "status": NOT_DONE, "recurrence_id": "r"}
    assert change_not_done(task, True, "u") == (False, None)


def test_kanban_hides_not_done():
    board = {"id": "b", "stages": [
        {"id": "s1", "kind": "work", "optional": False},
        {"id": "s2", "kind": "final", "optional": False},
    ]}
    tasks = [
        {"board_id": "b", "stage_board_stage_id": "s1", "status": NOT_DONE,
         "due_date": None, "title": "A", "completed_at": None},
        {"board_id": "b", "stage_board_stage_id": "s1", "status": "pending",
         "due_date": None, "title": "B", "completed_at": None},
    ]
    columns = fs.group_by_board(tasks, [board])[0]["columns"]
    assert [t["title"] for t in columns[0]["tasks"]] == ["B"]


def test_sprint_counts_not_done_apart():
    since, until, today = date(2026, 11, 23), date(2026, 11, 29), date(2026, 12, 2)
    base = {
        "planning": "planned", "created_on": date(2026, 11, 20),
        "completed_on": None, "people": ["e"], "client_name": "C",
        "board_name": "B", "stage_name": "S", "current_name": "E",
        "planned": date(2026, 11, 25),
    }
    tasks = [
        {**base, "id": "1", "title": "Feita", "status": "completed",
         "completed_on": date(2026, 11, 25)},
        {**base, "id": "2", "title": "Pulada", "status": NOT_DONE},
        {**base, "id": "3", "title": "Aberta", "status": "pending"},
    ]
    result = sp.summarize(tasks, [], since, until, today)

    assert result["kpis"]["planned"] == 3
    assert result["kpis"]["planned_done"] == 1
    assert result["kpis"]["planned_not_done"] == 1
    assert [t["title"] for t in result["pending"]] == ["Aberta"]
