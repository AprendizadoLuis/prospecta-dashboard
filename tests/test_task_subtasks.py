"""Subtarefas (checklist da tarefa) e renomear a tarefa pela lista."""

from datetime import datetime
from decimal import Decimal
from unittest.mock import patch

import pytest

import app as appmod
import routes.tasks as rt
from services import recurrence_service, task_service
from services.subtask_service import (
    clean_subtask_title,
    serialize_subtasks,
    split_subtask_titles,
    subtask_counts,
)
from services.task_service import APP_TZ, describe_event

LUIZ = "11111111-1111-1111-1111-111111111111"
TASK_ID = "44444444-4444-4444-4444-444444444444"
SUB_A = "55555555-5555-5555-5555-555555555555"
SUB_B = "66666666-6666-6666-6666-666666666666"
JONES = "77777777-7777-7777-7777-777777777777"
MARIA = "88888888-8888-8888-8888-888888888888"
FETCH = {"X-Requested-With": "fetch"}


def item(subtask_id, title, done=False, client_id=None):
    return {
        "id": subtask_id, "title": title, "done": done, "client_id": client_id,
        "client_name": None, "client_avatar_url": None,
        "done_by_name": None, "done_label": None,
    }


# ------------------------------------------------------------
# Regras
# ------------------------------------------------------------

def test_title_is_trimmed_and_limited():
    assert clean_subtask_title("  Vídeo   do  Jones ") == "Vídeo do Jones"
    assert clean_subtask_title("   ") is None
    assert clean_subtask_title("x" * 256) is None


def test_pasted_list_becomes_one_subtask_per_line():
    titles, error = split_subtask_titles("Jones\n\n  Dra Maria \r\nArte")

    assert error is None
    assert titles == ["Jones", "Dra Maria", "Arte"]


def test_empty_or_too_long_lines_are_rejected():
    assert split_subtask_titles(" \n ")[1]
    assert split_subtask_titles("ok\n" + "x" * 256)[1]


def test_serialize_and_count():
    rows = [item(SUB_A, "A", done=True, client_id=JONES), item(SUB_B, "B")]

    subtasks = serialize_subtasks(rows)

    assert subtasks[0]["client_id"] == JONES
    assert subtask_counts(subtasks) == (1, 2)
    assert serialize_subtasks(None) == []


def test_title_history_text():
    assert describe_event("title", "Velho", "Novo", {}) == (
        'renomeou a tarefa de "Velho" para "Novo"'
    )


def test_recurrence_keeps_future_occurrence_with_subtasks():
    """Ocorrência futura com checklist não é apagada ao editar a recorrência."""
    class Cursor:
        def execute(self, sql, params):
            self.sql = sql

    cur = Cursor()
    recurrence_service._remove_untouched_future(cur, "r1", None)

    assert "task_subtasks" in cur.sql


# ------------------------------------------------------------
# Rotas
# ------------------------------------------------------------

@pytest.fixture
def client():
    client = appmod.app.test_client()

    with client.session_transaction() as session:
        session["user_id"] = LUIZ
        session["user_role"] = "user"
        session["user_name"] = "Luiz"

    return client


def task(subtasks=()):
    return {"id": TASK_ID, "title": "Alavancar vídeos", "subtasks": list(subtasks)}


def post_subtasks(client, current, **fields):
    with patch.object(rt, "get_task", return_value=task(current)), \
         patch.object(rt, "list_subtasks", return_value=list(current)):
        return client.post(f"/tarefas/{TASK_ID}/subtarefas", data=fields, headers=FETCH)


def test_rename_task(client):
    with patch.object(rt, "get_task", return_value=task()), \
         patch.object(rt, "change_task_title") as change:
        response = client.post(
            f"/tarefas/{TASK_ID}/titulo",
            data={"title": "  Alavancar   vídeos de novembro "},
            headers=FETCH,
        )

    assert response.get_json() == {"ok": True, "title": "Alavancar vídeos de novembro"}
    assert change.call_args.args[1] == "Alavancar vídeos de novembro"


@pytest.mark.parametrize("title", ["", "   ", "x" * 256])
def test_rename_rejects_empty_or_long_title(client, title):
    with patch.object(rt, "get_task", return_value=task()), \
         patch.object(rt, "change_task_title") as change:
        response = client.post(
            f"/tarefas/{TASK_ID}/titulo", data={"title": title}, headers=FETCH
        )

    assert response.status_code == 400
    change.assert_not_called()


def test_add_one_per_line(client):
    with patch.object(rt, "add_subtasks") as add:
        response = post_subtasks(client, [], action="add", title="Jones\nArte")

    assert response.get_json()["ok"] is True
    assert add.call_args.args[1] == [("Jones", None), ("Arte", None)]


def test_add_clients_skips_the_ones_already_listed_and_unknown(client):
    clients = [{"id": JONES, "name": "Jones"}, {"id": MARIA, "name": "Dra Maria"}]
    current = [item(SUB_A, "Jones", client_id=JONES)]

    with patch.object(rt, "list_clients", return_value=clients), \
         patch.object(rt, "add_subtasks") as add:
        response = post_subtasks(
            client, current, action="add_clients",
            client_ids=[JONES, MARIA, "99999999-9999-9999-9999-999999999999"],
        )

    assert response.status_code == 200
    assert add.call_args.args[1] == [("Dra Maria", MARIA)]


def test_add_clients_without_new_client_is_rejected(client):
    current = [item(SUB_A, "Jones", client_id=JONES)]

    with patch.object(rt, "list_clients", return_value=[]), \
         patch.object(rt, "add_subtasks") as add:
        response = post_subtasks(
            client, current, action="add_clients", client_ids=[JONES]
        )

    assert response.status_code == 400
    add.assert_not_called()


def test_limit_of_subtasks(client):
    current = [item(f"{i:08d}-0000-0000-0000-000000000000", "x") for i in range(100)]

    with patch.object(rt, "add_subtasks") as add:
        response = post_subtasks(client, current, action="add", title="mais uma")

    assert response.status_code == 400
    add.assert_not_called()


@pytest.mark.parametrize("action, service, extra", [
    ("done", "set_subtask_done", {}),
    ("undone", "set_subtask_done", {}),
    ("rename", "rename_subtask", {"title": " Novo nome "}),
    ("delete", "delete_subtask", {}),
])
def test_change_one_subtask(client, action, service, extra):
    with patch.object(rt, service) as change:
        response = post_subtasks(
            client, [item(SUB_A, "A")], action=action, subtask_id=SUB_A, **extra
        )

    assert response.get_json()["ok"] is True
    assert change.call_args.args[:2] == (TASK_ID, SUB_A)

    if action in ("done", "undone"):
        assert change.call_args.args[2] is (action == "done")
    if action == "rename":
        assert change.call_args.args[2] == "Novo nome"


def test_unknown_subtask_answers_with_the_current_list(client):
    current = [item(SUB_A, "A")]

    with patch.object(rt, "delete_subtask") as delete:
        response = post_subtasks(client, current, action="delete", subtask_id=SUB_B)

    body = response.get_json()
    assert response.status_code == 400
    assert body["subtasks"][0]["id"] == SUB_A
    assert (body["done"], body["total"]) == (0, 1)
    delete.assert_not_called()


# ------------------------------------------------------------
# Telas
# ------------------------------------------------------------

def serialized_task(subtasks):
    now = datetime.now(APP_TZ)

    return task_service._serialize_task({
        "id": TASK_ID, "client_id": JONES, "client_name": "Jones",
        "client_avatar_url": None, "responsible_user_id": LUIZ,
        "responsible_name": "Luiz", "created_by": LUIZ, "created_by_name": "Luiz",
        "assigned_to": LUIZ, "assigned_to_name": "Luiz", "assigned_to_avatar_url": None,
        "assignees": [{"id": LUIZ, "name": "Luiz", "avatar_url": None}],
        "subtasks": subtasks, "title": "Alavancar vídeos", "description": None,
        "status": "pending", "priority": "medium", "visibility": "public",
        "task_type": "creative", "estimated_hours": Decimal(1), "planning": "planned",
        "unplanned_reason": None, "unplanned_note": None, "due_date": now,
        "started_at": None, "completed_at": None, "archived_at": None,
        "recurrence_id": None, "requires_approval": False, "approver_id": None,
        "approver_name": None, "product_id": None, "blocked_reason": None,
        "blocked_note": None, "blocked_at": None, "blocked_by_name": None,
        "product_name": None, "product_uses_client_manager": None,
        "account_responsible_id": LUIZ, "account_responsible_name": "Luiz",
        "created_at": now, "updated_at": now, "comment_count": 0,
    })


@pytest.fixture
def pages(client):
    patches = [
        patch.object(rt, "list_clients", return_value=[
            {"id": JONES, "name": "Jones", "responsible_user_id": LUIZ,
             "avatar_url": None},
        ]),
        patch.object(rt, "list_active_users", return_value=[
            {"id": LUIZ, "name": "Luiz", "avatar_url": None, "role": "admin"},
        ]),
        patch.object(rt, "list_products", return_value=[]),
        patch.object(rt, "list_client_products", return_value={}),
        patch.object(rt, "get_active_user", return_value={"id": LUIZ, "role": "admin"}),
        patch.object(rt, "list_task_timeline", return_value=[]),
        patch.object(rt.fs, "list_boards", return_value=[]),
    ]

    for p in patches:
        p.start()

    yield client

    for p in patches:
        p.stop()


def test_list_shows_counter_and_rename_pencil(pages):
    current = serialized_task([
        item(SUB_A, "Vídeo Jones", done=True), item(SUB_B, "Legenda"),
    ])

    assert (current["subtask_done"], current["subtask_total"]) == (1, 2)

    # No Kanban, o cartão aparece na coluna da etapa, dentro do board.
    stage = {"id": "s1", "name": "À fazer", "kind": "work", "optional": False,
             "default_days": 1, "position": 1}
    board = {"id": "b1", "name": "Tráfego", "product_id": None,
             "is_default": True, "is_archived": False, "stages": [stage]}
    current.update(board_id="b1", stage_board_stage_id="s1", stage_name="À fazer")

    with patch.object(rt, "load_task_list", return_value=([current], 0)), \
         patch.object(rt.fs, "list_boards", return_value=[board]):
        html = pages.get("/tarefas").get_data(as_text=True)

    assert "data-subtasks-toggle" in html
    assert "1/2" in html
    assert 'data-search-subtasks="vídeo jones legenda"' in html
    assert html.count("data-title-edit") == 2  # linha e cartão do Kanban
    assert "task_subtasks.js" in html
    assert f'"{TASK_ID}": [' in html  # window.TASK_SUBTASKS


def test_list_without_subtasks_has_no_counter(pages):
    with patch.object(rt, "load_task_list", return_value=([serialized_task([])], 0)):
        html = pages.get("/tarefas").get_data(as_text=True)

    assert "data-subtasks-toggle" not in html
    assert "data-subtasks-open" in html  # "Subtarefas" no menu "..."


def test_edit_page_shows_checklist(pages):
    current = serialized_task([item(SUB_A, "Vídeo Jones")])

    with patch.object(rt, "get_task", return_value=current):
        html = pages.get(f"/tarefas/{TASK_ID}/editar").get_data(as_text=True)

    assert "data-subtasks-editor" in html
    assert f"/tarefas/{TASK_ID}/subtarefas" in html
    assert SUB_A in html
