"""
Quem criou a tarefa: aviso de conclusão sem aprovação, aprovador
padrão = quem criou, e o destaque "Adicionada por" na lista/Kanban.
"""

from unittest.mock import MagicMock, patch

import pytest

import app as appmod
import routes.tasks as rt
from services.inbox_service import KINDS, describe
from services.task_service import AWAITING_APPROVAL, _status_notifications

CREATOR = "11111111-1111-1111-1111-111111111111"
ELIAS = "22222222-2222-2222-2222-222222222222"
OTHER = "33333333-3333-3333-3333-333333333333"


def task(**overrides):
    data = {
        "id": "task-1",
        "status": "in_progress",
        "created_by": CREATOR,
        "assigned_to": ELIAS,
        "assignee_ids": [ELIAS],
        "requires_approval": False,
        "approver_id": None,
    }
    data.update(overrides)
    return data


def notifications(old, new, actor, current):
    with patch("services.inbox_service.notify") as notify_mock, \
         patch("services.inbox_service.mark_task_read"):
        _status_notifications(MagicMock(), current, old, new, actor)

    return [call.args[1:4] for call in notify_mock.call_args_list]


# ------------------------------------------------------------
# CONCLUSÃO COM AVISO
# ------------------------------------------------------------

def test_completing_without_approval_tells_the_creator():
    sent = notifications("in_progress", "completed", ELIAS, task(status="completed"))

    assert sent == [(CREATOR, ELIAS, "task_completed")]


def test_creator_completing_is_passed_to_notify_which_skips_self():
    # notify() descarta quem avisa a si mesmo (testado em test_task_approval).
    sent = notifications("pending", "completed", CREATOR, task(status="completed"))

    assert sent == [(CREATOR, CREATOR, "task_completed")]


def test_creator_does_not_receive_their_own_notice():
    cur = MagicMock()

    from services.inbox_service import notify

    notify(cur, CREATOR, CREATOR, "task_completed", "task-1")

    cur.execute.assert_not_called()


def test_with_approval_completion_goes_to_the_approver_not_the_creator():
    current = task(
        status=AWAITING_APPROVAL, requires_approval=True, approver_id=CREATOR
    )

    sent = notifications("in_progress", AWAITING_APPROVAL, ELIAS, current)

    assert sent == [(CREATOR, ELIAS, "approval_requested")]


def test_approving_does_not_send_a_second_completion_notice():
    current = task(status="completed", requires_approval=True, approver_id=CREATOR)

    sent = notifications(AWAITING_APPROVAL, "completed", CREATOR, current)

    assert sent == [(ELIAS, CREATOR, "task_approved")]


@pytest.mark.parametrize("old, new", [
    ("completed", "completed"),
    ("completed", "pending"),
    ("pending", "in_progress"),
])
def test_no_completion_notice_for_other_changes(old, new):
    assert notifications(old, new, ELIAS, task(status=new)) == []


def test_notice_text():
    assert KINDS["task_completed"]["label"] == "Concluída"
    assert describe("task_completed", "Elias") == "Elias concluiu a tarefa"


# ------------------------------------------------------------
# ROTAS: aprovador padrão e destaque
# ------------------------------------------------------------

@pytest.fixture
def client():
    client = appmod.app.test_client()

    with client.session_transaction() as session:
        session["user_id"] = CREATOR
        session["user_role"] = "admin"
        session["user_name"] = "William"

    return client


USERS = [
    {"id": CREATOR, "name": "William", "avatar_url": None, "role": "admin"},
    {"id": ELIAS, "name": "Elias Emanuel", "avatar_url": None, "role": "user"},
    {"id": OTHER, "name": "Ana", "avatar_url": None, "role": "coordenador"},
]


def form(**overrides):
    data = {
        "title": "Ajustar orçamento", "client_id": "c1", "task_type": "campaign",
        "priority": "medium", "due_date": "2026-11-30T18:00",
        "estimated_hours": "1", "planning": "planned",
        "assignee_ids": ELIAS,
    }
    data.update(overrides)
    return data


def create(client, **overrides):
    with patch.object(rt, "get_client", return_value={"id": "c1"}), \
         patch.object(rt, "list_products", return_value=[]), \
         patch.object(rt, "list_active_users", return_value=USERS), \
         patch.object(rt, "get_active_user", side_effect=lambda uid: next(
             (u for u in USERS if u["id"] == uid), None)), \
         patch.object(rt, "validate_task_data", return_value=None), \
         patch.object(rt, "create_task") as create_mock:
        response = client.post("/tarefas/criar", data=form(**overrides))

    return response, create_mock


def test_new_task_does_not_require_approval_by_default(client):
    response, create_mock = create(client)

    data, actor = create_mock.call_args.args
    assert response.status_code == 302
    assert actor == CREATOR
    assert data["requires_approval"] is False
    assert data["approver_id"] is None


def test_turning_approval_on_defaults_the_approver_to_the_creator(client):
    _, create_mock = create(client, requires_approval="1")

    data, _ = create_mock.call_args.args
    assert data["requires_approval"] is True
    assert data["approver_id"] == CREATOR


def test_chosen_approver_wins(client):
    _, create_mock = create(client, requires_approval="1", approver_id=OTHER)

    assert create_mock.call_args.args[0]["approver_id"] == OTHER


def listed(**overrides):
    base = {
        "id": "44444444-4444-4444-4444-444444444444",
        "created_by": CREATOR, "created_by_name": "William",
        "created_by_avatar_url": None,
        "assignee_ids": [ELIAS],
    }
    base.update(overrides)
    return base


def render_list(client, user_id, tasks):
    """Renderiza só os macros do destaque, com o usuário dado."""
    template = appmod.app.jinja_env.get_template("components/task_added_by.html")
    module = template.make_module({"current_user_id": user_id})

    return [
        (str(module.added_for_me(item)).strip(), str(module.added_by_badge(item)))
        for item in tasks
    ]


def test_task_someone_else_created_for_me_is_highlighted(client):
    [(css, badge)] = render_list(client, ELIAS, [listed()])

    assert css == "is-added-for-me"
    assert "Adicionada por <strong>William</strong>" in badge
    assert "hidden" not in badge.split(">")[0]


def test_task_i_created_for_myself_is_not_highlighted(client):
    [(css, badge)] = render_list(client, ELIAS, [listed(created_by=ELIAS)])

    assert css == ""
    assert badge.strip() == ""


def test_task_i_created_for_someone_else_is_not_highlighted(client):
    [(css, badge)] = render_list(client, CREATOR, [listed()])

    assert css == ""
    assert badge.strip() == ""


def test_task_of_someone_else_seen_by_a_third_person_is_not_highlighted(client):
    [(css, badge)] = render_list(client, OTHER, [listed()])

    assert css == ""
    # O selo vai na página escondido: aparece se a pessoa entrar na tarefa.
    assert "hidden" in badge


def test_task_without_creator_is_not_highlighted(client):
    [(css, badge)] = render_list(client, ELIAS, [listed(created_by=None)])

    assert css == ""
    assert badge.strip() == ""
