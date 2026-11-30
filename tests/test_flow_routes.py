"""Rotas das etapas (routes/tasks.py) com o fluxo simulado."""

from unittest.mock import patch

import pytest

import app as appmod
import routes.tasks as rt

ELIAS = "22222222-2222-2222-2222-222222222222"
ANA = "33333333-3333-3333-3333-333333333333"
TASK_ID = "44444444-4444-4444-4444-444444444444"
FETCH = {"X-Requested-With": "fetch"}


def board_task(**overrides):
    data = {
        "id": TASK_ID, "board_id": "b1", "status": "in_progress",
        "assigned_to": ELIAS, "assigned_to_name": "Elias", "created_by": ANA,
        "stage_name": "Copy", "stage_kind": "work", "task_type": "campaign",
        "title": "Campanha",
    }
    data.update(overrides)
    return data


def login(client, user_id, role="user"):
    with client.session_transaction() as session:
        session["user_id"] = user_id
        session["user_role"] = role
        session["user_name"] = "Teste"


@pytest.fixture
def client():
    return appmod.app.test_client()


def test_checkbox_concludes_the_stage(client):
    login(client, ELIAS)
    nxt = {"name": "Aprovação da Copy", "kind": "approval", "responsible_name": "Ana"}

    with patch.object(rt, "get_task", return_value=board_task()), \
         patch.object(rt.fs, "advance", return_value=nxt) as advance:
        response = client.post(
            f"/tarefas/{TASK_ID}/status", data={"status": "completed"}, headers=FETCH
        )

    assert response.get_json()["ok"] is True
    assert response.get_json()["reload"] is True
    assert "Aprovação da Copy" in response.get_json()["message"]
    advance.assert_called_once()


def test_only_the_stage_owner_concludes(client):
    login(client, ANA)

    with patch.object(rt, "get_task", return_value=board_task()), \
         patch.object(rt.fs, "advance") as advance:
        response = client.post(
            f"/tarefas/{TASK_ID}/status", data={"status": "completed"}, headers=FETCH
        )

    assert response.status_code == 403
    advance.assert_not_called()


def test_coordinator_can_conclude_for_someone(client):
    login(client, ANA, role="coordenador")

    with patch.object(rt, "get_task", return_value=board_task()), \
         patch.object(rt.fs, "advance", return_value={
             "name": "Fim", "kind": "final", "responsible_name": None,
         }) as advance:
        response = client.post(
            f"/tarefas/{TASK_ID}/status", data={"status": "completed"}, headers=FETCH
        )

    assert response.get_json()["ok"] is True
    advance.assert_called_once()


def test_other_statuses_are_refused_on_board_tasks(client):
    login(client, ELIAS)

    with patch.object(rt, "get_task", return_value=board_task()):
        response = client.post(
            f"/tarefas/{TASK_ID}/status", data={"status": "in_review"}, headers=FETCH
        )

    assert response.status_code == 400
    assert "etapas do board" in response.get_json()["error"]


def test_return_needs_a_reason(client):
    login(client, ELIAS)
    task = board_task(stage_kind="approval", status="awaiting_approval")

    with patch.object(rt, "get_task", return_value=task), \
         patch.object(rt.fs, "return_stage", side_effect=rt.fs.StageError(
             "Escreva o que precisa ser ajustado.")):
        response = client.post(
            f"/tarefas/{TASK_ID}/etapa/devolver", data={"reason": ""}, headers=FETCH
        )

    assert response.status_code == 400
    assert "ajustado" in response.get_json()["error"]


def test_plan_api_needs_fetch(client):
    login(client, ELIAS)

    assert client.get("/api/tarefas/plano?board=b1").status_code == 403
