from unittest.mock import MagicMock, patch

from services.task_service import (
    _serialize_assignees,
    _status_notifications,
    assignee_ids,
    clean_assignees,
    describe_event,
    diff_events,
    validate_approval,
)

LUIZ = "11111111-1111-1111-1111-111111111111"
WELTER = "22222222-2222-2222-2222-222222222222"
WILLIAM = "33333333-3333-3333-3333-333333333333"


# ------------------------------------------------------------
# Quem é a principal
# ------------------------------------------------------------

def test_creator_is_principal_when_selected():
    assert clean_assignees([WELTER, LUIZ], preferred=LUIZ) == (LUIZ, [LUIZ, WELTER])


def test_first_selected_is_principal_otherwise():
    assert clean_assignees([WELTER, LUIZ], preferred=WILLIAM) == (
        WELTER, [WELTER, LUIZ]
    )


def test_repeated_and_empty_ids_are_ignored():
    assert clean_assignees([LUIZ, "", LUIZ, WELTER]) == (LUIZ, [LUIZ, WELTER])
    assert clean_assignees([]) == (None, [])


def test_assignee_ids_falls_back_to_principal():
    assert assignee_ids({"assigned_to": LUIZ}) == [LUIZ]
    assert assignee_ids({"assigned_to": LUIZ, "assignee_ids": [LUIZ, WELTER]}) == [
        LUIZ, WELTER,
    ]


def test_serialize_lists_everyone_or_just_the_principal():
    row = {
        "assigned_to": LUIZ,
        "assigned_to_name": "Luiz",
        "assigned_to_avatar_url": None,
        "assignees": [
            {"id": LUIZ, "name": "Luiz", "avatar_url": None},
            {"id": WELTER, "name": "Welter", "avatar_url": None},
        ],
    }

    assert _serialize_assignees(row)["assignee_names"] == "Luiz e Welter"
    assert _serialize_assignees({**row, "assignees": []})["assignee_ids"] == [LUIZ]


# ------------------------------------------------------------
# Histórico
# ------------------------------------------------------------

def test_adding_a_person_goes_to_history():
    old = {"status": "pending", "assigned_to": LUIZ, "assignee_ids": [LUIZ]}
    new = {**old, "assignee_ids": [LUIZ, WELTER]}

    assert diff_events(old, new) == [
        ("assigned_to", LUIZ, ",".join(sorted([LUIZ, WELTER]))),
    ]


def test_order_of_people_is_not_a_change():
    old = {"assigned_to": LUIZ, "assignee_ids": [LUIZ, WELTER]}
    new = {"assigned_to": WELTER, "assignee_ids": [WELTER, LUIZ]}

    assert diff_events(old, new) == []


def test_history_text_with_several_people():
    names = {LUIZ: "Luiz", WELTER: "Welter"}

    assert describe_event(
        "assigned_to", LUIZ, f"{LUIZ},{WELTER}", names
    ) == "trocou os responsáveis de Luiz para Luiz e Welter"
    assert describe_event(
        "assigned_to", LUIZ, WELTER, names
    ) == "trocou o responsável de Luiz para Welter"


# ------------------------------------------------------------
# Aprovação
# ------------------------------------------------------------

def test_approver_cannot_be_any_of_the_people():
    data = {
        "requires_approval": True,
        "approver_id": WELTER,
        "assigned_to": LUIZ,
        "assignee_ids": [LUIZ, WELTER],
    }

    assert validate_approval(data)
    assert validate_approval({**data, "approver_id": WILLIAM}) is None


def test_approval_notifies_everyone():
    task = {
        "id": "t1",
        "assigned_to": LUIZ,
        "assignee_ids": [LUIZ, WELTER],
        "approver_id": WILLIAM,
    }

    with patch("services.inbox_service.notify") as notify_mock, \
         patch("services.inbox_service.mark_task_read"):
        _status_notifications(
            MagicMock(), task, "awaiting_approval", "completed", WILLIAM
        )

    assert [call.args[1] for call in notify_mock.call_args_list] == [LUIZ, WELTER]
