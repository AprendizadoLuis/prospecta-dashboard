"""Impedimento nas tarefas."""

from unittest.mock import patch

import pytest

import app as appmod
import routes.tasks as rt
from services.task_service import (
    clean_block,
    describe_event,
    diff_events,
    validate_block,
)

TASK_ID = "44444444-4444-4444-4444-444444444444"
LUIZ = "11111111-1111-1111-1111-111111111111"


# ------------------------------------------------------------
# Regras
# ------------------------------------------------------------

def test_no_reason_means_no_block_and_drops_the_note():
    assert clean_block({"blocked_reason": "", "blocked_note": "algo"}) == {
        "blocked_reason": None, "blocked_note": None,
    }


@pytest.mark.parametrize("reason, note, ok", [
    (None, None, True),
    ("client", None, True),
    ("payment", "Boleto vence sexta", True),
    ("other", None, False),
    ("other", "Fornecedor parado", True),
    ("nope", None, False),
    ("client", "x" * 301, False),
])
def test_validate_block(reason, note, ok):
    data = clean_block({"blocked_reason": reason, "blocked_note": note})

    assert (validate_block(data) is None) is ok


def test_block_changes_go_to_history():
    clear = {"blocked_reason": None}
    blocked = {"blocked_reason": "client", "blocked_note": "Sem acesso"}
    other = {"blocked_reason": "payment", "blocked_note": None}

    assert diff_events(clear, blocked) == [("blocked", None, "client|Sem acesso")]
    assert diff_events(blocked, other) == [("blocked", "client|Sem acesso", "payment|")]
    assert diff_events(blocked, clear) == [("blocked", "client|Sem acesso", None)]
    assert diff_events(blocked, dict(blocked)) == []


def test_history_texts():
    assert describe_event("blocked", None, "client|Sem acesso", {}) == (
        "marcou impedimento: Cliente (Sem acesso)"
    )
    assert describe_event("blocked", "client|", "payment|", {}) == (
        "trocou o impedimento para Pagamento"
    )
    assert describe_event("blocked", "client|", None, {}) == "tirou o impedimento"


# ------------------------------------------------------------
# Rota da lista
# ------------------------------------------------------------

@pytest.fixture
def client():
    client = appmod.app.test_client()

    with client.session_transaction() as session:
        session["user_id"] = LUIZ
        session["user_role"] = "admin"
        session["user_name"] = "Luiz"

    return client


def task(**overrides):
    data = {
        "id": TASK_ID,
        "blocked_reason": None,
        "blocked_reason_label": "",
        "blocked_note": None,
        "blocked_by_name": None,
    }
    data.update(overrides)
    return data


def post(client, **fields):
    return client.post(
        f"/tarefas/{TASK_ID}/impedimento",
        data=fields,
        headers={"X-Requested-With": "fetch"},
    )


def test_marks_block(client):
    updated = task(
        blocked_reason="payment",
        blocked_reason_label="Pagamento",
        blocked_note="Boleto",
        blocked_by_name="Luiz",
    )

    with patch.object(rt, "get_task", side_effect=[task(), updated]), \
         patch.object(rt, "change_task_block") as change:
        response = post(client, blocked_reason="payment", blocked_note=" Boleto ")

    assert response.get_json()["blocked_reason_label"] == "Pagamento"
    assert change.call_args.args[1:3] == ("payment", "Boleto")


def test_clears_block(client):
    tasks = [task(blocked_reason="client"), task()]

    with patch.object(rt, "get_task", side_effect=tasks), \
         patch.object(rt, "change_task_block") as change:
        response = post(client, blocked_reason="", blocked_note="")

    assert response.get_json()["blocked_reason"] is None
    assert change.call_args.args[1:3] == (None, None)


def test_other_without_note_is_rejected(client):
    with patch.object(rt, "get_task", return_value=task()), \
         patch.object(rt, "change_task_block") as change:
        response = post(client, blocked_reason="other", blocked_note="")

    assert response.status_code == 400
    change.assert_not_called()
