from unittest.mock import MagicMock, patch

import pytest

from services.inbox_service import describe, notify
from services.task_service import (
    AWAITING_APPROVAL,
    _status_notifications,
    can_approve,
    clean_approval,
    describe_event,
    due_alert,
    resolve_status,
    validate_approval,
)

ASSIGNEE = "11111111-1111-1111-1111-111111111111"
APPROVER = "22222222-2222-2222-2222-222222222222"
OTHER = "33333333-3333-3333-3333-333333333333"


def task(**overrides):
    data = {
        "id": "task-1",
        "status": "in_progress",
        "assigned_to": ASSIGNEE,
        "requires_approval": True,
        "approver_id": APPROVER,
    }
    data.update(overrides)
    return data


# ------------------------------------------------------------
# Campos do formulário
# ------------------------------------------------------------

def test_without_approval_clears_the_approver():
    data = clean_approval({"requires_approval": False, "approver_id": APPROVER})

    assert data["requires_approval"] is False
    assert data["approver_id"] is None


def test_uses_default_approver_when_none_is_chosen():
    data = clean_approval({"requires_approval": True, "approver_id": None}, APPROVER)

    assert data["approver_id"] == APPROVER


def test_chosen_approver_wins_over_default():
    data = clean_approval({"requires_approval": True, "approver_id": OTHER}, APPROVER)

    assert data["approver_id"] == OTHER


@pytest.mark.parametrize("requires, approver, ok", [
    (False, None, True),
    (True, APPROVER, True),
    (True, None, False),
    (True, ASSIGNEE, False),
])
def test_validate_approval(requires, approver, ok):
    data = {
        "requires_approval": requires,
        "approver_id": approver,
        "assigned_to": ASSIGNEE,
    }

    assert (validate_approval(data) is None) is ok


# ------------------------------------------------------------
# Quem aprova e para onde vai o status
# ------------------------------------------------------------

def test_only_the_chosen_approver_can_approve():
    assert can_approve(task(), APPROVER)
    assert not can_approve(task(), ASSIGNEE)
    assert not can_approve(task(), OTHER)
    assert not can_approve(task(approver_id=None), OTHER)


def test_nobody_but_the_approver_completes():
    # Coordenador, admin ou o próprio responsável: vai para aprovação.
    for user in (ASSIGNEE, OTHER):
        assert resolve_status(task(), "completed", user) == (AWAITING_APPROVAL, None)


def test_completing_sends_to_approval():
    assert resolve_status(task(), "completed", ASSIGNEE) == (AWAITING_APPROVAL, None)


def test_approver_completes_directly():
    assert resolve_status(task(), "completed", APPROVER) == ("completed", None)
    assert resolve_status(
        task(status=AWAITING_APPROVAL), "completed", APPROVER
    ) == ("completed", None)


def test_assignee_cannot_skip_approval_while_awaiting():
    assert resolve_status(
        task(status=AWAITING_APPROVAL), "completed", ASSIGNEE
    ) == (AWAITING_APPROVAL, None)


def test_assignee_can_take_it_back_to_work():
    assert resolve_status(
        task(status=AWAITING_APPROVAL), "in_progress", ASSIGNEE
    ) == ("in_progress", None)


def test_task_without_approval_completes_normally():
    plain = task(requires_approval=False, approver_id=None)

    assert resolve_status(plain, "completed", ASSIGNEE) == ("completed", None)
    status, error = resolve_status(plain, AWAITING_APPROVAL, ASSIGNEE)
    assert status is None and error


def test_awaiting_approval_does_not_alert_due_date():
    from datetime import datetime, timedelta

    from services.task_service import APP_TZ

    now = datetime(2026, 10, 18, 12, tzinfo=APP_TZ)

    assert due_alert(AWAITING_APPROVAL, now - timedelta(days=2), now) == (None, "")


# ------------------------------------------------------------
# Avisos
# ------------------------------------------------------------

def run_notifications(old, new, actor, current=None, old_approver=None):
    with patch("services.inbox_service.notify") as notify_mock, \
         patch("services.inbox_service.mark_task_read") as read_mock:
        _status_notifications(
            MagicMock(), current or task(status=new), old, new, actor,
            old_approver_id=old_approver,
        )

    return notify_mock, read_mock


def test_request_notifies_the_approver():
    notify_mock, read_mock = run_notifications(
        "in_progress", AWAITING_APPROVAL, ASSIGNEE
    )

    notify_mock.assert_called_once()
    assert notify_mock.call_args.args[1:4] == (APPROVER, ASSIGNEE, "approval_requested")
    read_mock.assert_not_called()


def test_approval_notifies_assignee_and_closes_request():
    notify_mock, read_mock = run_notifications(AWAITING_APPROVAL, "completed", APPROVER)

    assert notify_mock.call_args.args[1:4] == (ASSIGNEE, APPROVER, "task_approved")
    read_mock.assert_called_once()


def test_withdrawing_closes_request_without_notifying():
    notify_mock, read_mock = run_notifications(
        AWAITING_APPROVAL, "in_progress", ASSIGNEE
    )

    notify_mock.assert_not_called()
    read_mock.assert_called_once()


def test_changing_approver_while_awaiting_moves_the_request():
    notify_mock, read_mock = run_notifications(
        AWAITING_APPROVAL,
        AWAITING_APPROVAL,
        OTHER,
        current=task(status=AWAITING_APPROVAL, approver_id=OTHER),
        old_approver=APPROVER,
    )

    read_mock.assert_called_once()
    assert notify_mock.call_args.args[1] == OTHER


def test_nobody_is_notified_about_their_own_action():
    cur = MagicMock()

    notify(cur, APPROVER, APPROVER, "task_approved", "task-1")

    cur.execute.assert_not_called()


# ------------------------------------------------------------
# Textos
# ------------------------------------------------------------

def test_history_texts():
    def text(old, new):
        return describe_event("status", old, new, {})

    assert text("in_progress", AWAITING_APPROVAL) == "enviou para aprovação"
    assert text(AWAITING_APPROVAL, "completed") == "aprovou a tarefa"
    assert text(AWAITING_APPROVAL, "in_progress").startswith("tirou da aprovação")


def test_inbox_texts():
    assert describe("task_approved", "William") == "William aprovou sua tarefa"
    assert describe("approval_requested", None) == "Alguém pediu sua aprovação"


def test_approval_changes_go_to_history():
    from services.task_service import diff_events

    base = {"status": "pending", "assigned_to": ASSIGNEE, "due_date": None}
    off = {**base, "requires_approval": False, "approver_id": None}
    on = {**base, "requires_approval": True, "approver_id": APPROVER}
    other = {**base, "requires_approval": True, "approver_id": OTHER}

    assert diff_events(off, on) == [("approver", None, APPROVER)]
    assert diff_events(on, other) == [("approver", APPROVER, OTHER)]
    assert diff_events(on, off) == [("approver", APPROVER, None)]
    assert diff_events(on, on) == []

    names = {APPROVER: "William", OTHER: "Ana"}
    assert describe_event("approver", None, APPROVER, names) == (
        "passou a exigir a aprovação de William"
    )
    assert describe_event("approver", APPROVER, OTHER, names) == (
        "trocou o aprovador de William para Ana"
    )
    assert describe_event("approver", APPROVER, None, names) == (
        "tirou a aprovação da tarefa"
    )
