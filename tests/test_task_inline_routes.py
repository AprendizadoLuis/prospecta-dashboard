"""Mudanças feitas direto na lista: prioridade e responsáveis."""

from unittest.mock import patch

import pytest

import app as appmod
import routes.tasks as rt

LUIZ = "11111111-1111-1111-1111-111111111111"
ELIAS = "22222222-2222-2222-2222-222222222222"
OTHER = "33333333-3333-3333-3333-333333333333"
TASK_ID = "44444444-4444-4444-4444-444444444444"
USERS = [{"id": LUIZ, "name": "Luiz"}, {"id": ELIAS, "name": "Elias"}]
FETCH = {"X-Requested-With": "fetch"}


def task(**overrides):
    data = {
        "id": TASK_ID,
        "created_by": OTHER,
        "assigned_to": LUIZ,
        "assignee_ids": [LUIZ],
        "priority": "medium",
        "requires_approval": False,
        "approver_id": None,
        "due_date": None,
        "status": "pending",
    }
    data.update(overrides)
    return data


@pytest.fixture
def client():
    client = appmod.app.test_client()

    def login(user_id, role="user"):
        with client.session_transaction() as session:
            session["user_id"] = user_id
            session["user_role"] = role
            session["user_name"] = "Teste"

    client.login = login
    return client


def test_priority_changes(client):
    client.login(LUIZ)

    with patch.object(rt, "get_task", return_value=task()), \
         patch.object(rt, "change_task_priority") as change:
        response = client.post(
            f"/tarefas/{TASK_ID}/prioridade", data={"priority": "urgent"}, headers=FETCH
        )

    assert response.get_json() == {
        "ok": True, "priority": "urgent", "priority_label": "Urgente",
    }
    assert change.call_args.args[1] == "urgent"


def test_invalid_priority_is_rejected(client):
    client.login(LUIZ)

    with patch.object(rt, "get_task", return_value=task()), \
         patch.object(rt, "change_task_priority") as change:
        response = client.post(
            f"/tarefas/{TASK_ID}/prioridade", data={"priority": "nope"}, headers=FETCH
        )

    assert response.status_code == 400
    change.assert_not_called()


def test_person_on_the_task_asks_to_add_someone(client):
    """Ticket #8: sem editar direto, a troca vira um pedido de alteração."""
    client.login(LUIZ)

    current = task(
        assignees=[{"id": LUIZ, "name": "Luiz"}], assignee_names="Luiz"
    )
    created = {"id": "x", "approver_name": "Ana"}

    with patch.object(rt, "get_task", return_value=current), \
         patch.object(rt, "list_active_users", return_value=USERS), \
         patch.object(rt.cr, "create", return_value=created) as create, \
         patch.object(rt, "change_task_assignees") as change:
        response = client.post(
            f"/tarefas/{TASK_ID}/responsaveis",
            data={"assignee_ids": [LUIZ, ELIAS]},
            headers=FETCH,
        )

    result = response.get_json()
    change.assert_not_called()
    assert result["pending"] is True
    assert "Ana" in result["message"]
    assert create.call_args.args[2] == [{
        "field": "assignees",
        "old": {"principal": LUIZ, "ids": [LUIZ]},
        "new": {"principal": LUIZ, "ids": [LUIZ, ELIAS]},
    }]


def test_coordinator_changes_people_directly(client):
    client.login(LUIZ, role="coordenador")
    updated = task(assignee_ids=[LUIZ, ELIAS])
    updated.update({
        "assignees": [{"id": LUIZ, "name": "Luiz"}, {"id": ELIAS, "name": "Elias"}],
        "assignee_names": "Luiz e Elias",
    })

    with patch.object(rt, "get_task", side_effect=[task(), updated]), \
         patch.object(rt, "list_active_users", return_value=USERS), \
         patch.object(rt, "change_task_assignees") as change:
        response = client.post(
            f"/tarefas/{TASK_ID}/responsaveis",
            data={"assignee_ids": [LUIZ, ELIAS]},
            headers=FETCH,
        )

    assert response.get_json()["assignee_names"] == "Luiz e Elias"
    assert change.call_args.args[1] == [LUIZ, ELIAS]


def test_outsider_cannot_change_people(client):
    client.login(OTHER.replace("3", "5"))

    with patch.object(rt, "get_task", return_value=task()), \
         patch.object(rt, "change_task_assignees") as change:
        response = client.post(
            f"/tarefas/{TASK_ID}/responsaveis",
            data={"assignee_ids": [ELIAS]},
            headers=FETCH,
        )

    assert response.status_code == 403
    change.assert_not_called()


def test_approver_cannot_join_the_task(client):
    client.login(LUIZ)

    with patch.object(
        rt, "get_task",
        return_value=task(requires_approval=True, approver_id=ELIAS),
    ), patch.object(rt, "list_active_users", return_value=USERS), \
         patch.object(rt, "change_task_assignees") as change:
        response = client.post(
            f"/tarefas/{TASK_ID}/responsaveis",
            data={"assignee_ids": [LUIZ, ELIAS]},
            headers=FETCH,
        )

    assert response.status_code == 400
    assert "aprovador" in response.get_json()["error"]
    change.assert_not_called()
