"""
Depois de uma ação, a tela volta como estava: o formulário manda o
endereço atual em "next" (filtros na query string) e o redirect o
preserva, trocando só o aviso.
"""

from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

import pytest

import app as appmod
import routes.tasks as rt

LUIZ = "11111111-1111-1111-1111-111111111111"
ELIAS = "22222222-2222-2222-2222-222222222222"
TASK_ID = "44444444-4444-4444-4444-444444444444"

LIST_STATE = (
    f"/tarefas?pessoas={LUIZ}&periodo=semana&busca=relat%C3%B3rio"
    "&status=not_completed&visao=kanban"
)


def task(**overrides):
    data = {
        "id": TASK_ID,
        "title": "Relatório",
        "client_id": "c1",
        "client_name": "Cliente",
        "created_by": ELIAS,
        "assigned_to": ELIAS,
        "assignee_ids": [ELIAS],
        "assignee_names": "Elias",
        "approver_id": LUIZ,
        "approver_name": "Luiz",
        "requires_approval": True,
        "task_type": "report",
        "priority": "medium",
        "due_date": None,
        "status": "awaiting_approval",
    }
    data.update(overrides)
    return data


@pytest.fixture
def client():
    client = appmod.app.test_client()

    with client.session_transaction() as session:
        session["user_id"] = LUIZ
        session["user_role"] = "user"
        session["user_name"] = "Luiz"

    return client


def location(response):
    parts = urlsplit(response.headers["Location"])
    return parts.path, parse_qs(parts.query)


def assert_keeps_list_state(response, message):
    assert response.status_code == 302
    path, query = location(response)

    assert path == "/tarefas"
    assert query["pessoas"] == [LUIZ]
    assert query["periodo"] == ["semana"]
    assert query["busca"] == ["relatório"]
    assert query["status"] == ["not_completed"]
    assert query["visao"] == ["kanban"]
    assert query["message"] == [message]


def test_approving_from_the_list_keeps_filters(client):
    with patch.object(rt, "get_task", return_value=task()), \
         patch.object(rt, "change_task_status"):
        response = client.post(
            f"/tarefas/{TASK_ID}/aprovar", data={"next": LIST_STATE}
        )

    assert_keeps_list_state(response, "Tarefa aprovada. Elias foi avisado(a).")


def test_completing_keeps_filters(client):
    with patch.object(rt, "get_task", return_value=task(
        status="pending", requires_approval=False, approver_id=None
    )), patch.object(rt, "change_task_status", return_value=True):
        response = client.post(
            f"/tarefas/{TASK_ID}/concluir", data={"next": LIST_STATE}
        )

    assert_keeps_list_state(response, "Tarefa concluída com sucesso.")


def test_status_change_keeps_filters(client):
    with patch.object(rt, "get_task", return_value=task(
        status="pending", requires_approval=False, approver_id=None
    )), patch.object(rt, "change_task_status", return_value=True):
        response = client.post(
            f"/tarefas/{TASK_ID}/status",
            data={"status": "in_progress", "next": LIST_STATE},
        )

    assert_keeps_list_state(response, "Status atualizado com sucesso.")


def test_deleting_keeps_filters(client):
    with patch.object(rt, "get_task", return_value=task()), \
         patch.object(rt, "delete_task"):
        response = client.post(
            f"/tarefas/{TASK_ID}/excluir", data={"next": LIST_STATE}
        )

    assert_keeps_list_state(response, "Tarefa excluída com sucesso.")


def test_previous_message_is_replaced_not_repeated(client):
    with patch.object(rt, "get_task", return_value=task()), \
         patch.object(rt, "delete_task"):
        response = client.post(
            f"/tarefas/{TASK_ID}/excluir",
            data={"next": LIST_STATE + "&message=antigo&log_task=x&nova=recorrente"},
        )

    _, query = location(response)
    assert query["message"] == ["Tarefa excluída com sucesso."]
    assert "log_task" not in query
    assert "nova" not in query


@pytest.mark.parametrize("target", [
    "https://evil.example/tarefas",
    "//evil.example/tarefas",
    "/\\evil.example",
    "/clientes?x=1",
])
def test_next_outside_tasks_is_ignored(client, target):
    with patch.object(rt, "get_task", return_value=task()), \
         patch.object(rt, "delete_task"):
        response = client.post(
            f"/tarefas/{TASK_ID}/excluir", data={"next": target}
        )

    assert location(response) == (
        "/tarefas", {"message": ["Tarefa excluída com sucesso."]}
    )


def test_without_next_goes_to_the_plain_list(client):
    with patch.object(rt, "get_task", return_value=task()), \
         patch.object(rt, "delete_task"):
        response = client.post(f"/tarefas/{TASK_ID}/excluir")

    assert location(response) == (
        "/tarefas", {"message": ["Tarefa excluída com sucesso."]}
    )


def test_approving_from_approvals_tab_goes_back_there(client):
    with patch.object(rt, "get_task", return_value=task()), \
         patch.object(rt, "change_task_status"):
        response = client.post(f"/tarefas/{TASK_ID}/aprovar")

    path, _ = location(response)
    assert path == "/tarefas/aprovacoes"


def test_comment_keeps_the_way_back(client):
    with patch.object(rt, "get_task", return_value=task()), \
         patch.object(rt, "add_task_comment"):
        response = client.post(
            f"/tarefas/{TASK_ID}/comentarios",
            data={"body": "ok", "next": LIST_STATE},
        )

    path, query = location(response)
    assert path == f"/tarefas/{TASK_ID}/editar"
    assert parse_qs(urlsplit(query["next"][0]).query)["pessoas"] == [LUIZ]


@pytest.mark.parametrize("target, expected", [
    # Ticket #6: a aba "Tarefas" do cliente também é uma tela de Tarefas.
    (
        "/clientes/aaaaaaaa-0000-0000-0000-000000000001/tarefas?visao=kanban&message=x",
        "/clientes/aaaaaaaa-0000-0000-0000-000000000001/tarefas?visao=kanban",
    ),
    ("/clientes/aaaaaaaa-0000-0000-0000-000000000001/editar", None),
    ("/clientes/nao-e-uuid/tarefas", None),
])
def test_client_tasks_tab_is_a_valid_return(target, expected):
    with appmod.app.test_request_context(
        "/tarefas/criar", method="POST", data={"next": target}
    ):
        assert rt._return_target() == expected
