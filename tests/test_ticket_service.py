from datetime import datetime

import pytest

from services.task_service import APP_TZ
from services.ticket_service import (
    can_edit,
    number_queue,
    queue_neighbor,
    read_ticket_form,
    status_fields,
    validate_ticket,
)

NOW = datetime(2026, 11, 10, 15, 0, tzinfo=APP_TZ)
AUTHOR = "11111111-1111-1111-1111-111111111111"
OTHER = "22222222-2222-2222-2222-222222222222"


def form(**overrides):
    data = {
        "title": "  Relatório   não carrega ",
        "description": "  Gráfico em branco.\n\nPassos: ...  ",
        "kind": "bug",
        "urgency": "alta",
    }
    data.update(overrides)
    return data


def validate(**overrides):
    return validate_ticket(read_ticket_form(form(**overrides)))


# ------------------------------------------------------------
# Formulário
# ------------------------------------------------------------

def test_form_is_read_and_normalized():
    data = read_ticket_form(form())

    assert data["title"] == "Relatório não carrega"
    # A descrição mantém as quebras de linha.
    assert data["description"].startswith("Gráfico em branco")
    assert "\n\nPassos" in data["description"]
    assert data["kind"] == "bug"
    assert data["urgency"] == "alta"


def test_urgency_defaults_to_medium():
    data = read_ticket_form({k: v for k, v in form().items() if k != "urgency"})

    assert data["urgency"] == "media"


def test_valid_ticket_has_no_error():
    assert validate() is None


@pytest.mark.parametrize(
    "overrides",
    [
        {"title": "   "},
        {"description": "  \n "},
        {"kind": ""},
        {"kind": "outro"},
        {"urgency": "critica"},
    ],
)
def test_invalid_ticket_is_rejected(overrides):
    assert validate(**overrides) is not None


def test_long_title_is_truncated():
    data = read_ticket_form(form(title="x" * 500))

    assert len(data["title"]) == 150


# ------------------------------------------------------------
# Permissões
# ------------------------------------------------------------

def ticket(status="aberto", author_id=AUTHOR):
    return {"status": status, "author_id": author_id}


def test_author_edits_only_before_triage():
    assert can_edit(ticket("aberto"), AUTHOR, admin=False)
    assert not can_edit(ticket("na_fila"), AUTHOR, admin=False)
    assert not can_edit(ticket("concluido"), AUTHOR, admin=False)


def test_other_users_cannot_edit():
    assert not can_edit(ticket("aberto"), OTHER, admin=False)
    # Pedido de quem saiu da equipe.
    assert not can_edit(ticket("aberto", author_id=None), OTHER, admin=False)


def test_admin_always_edits():
    assert can_edit(ticket("em_andamento", author_id=OTHER), AUTHOR, admin=True)


# ------------------------------------------------------------
# Status
# ------------------------------------------------------------

def test_closing_sets_closed_at():
    assert status_fields("concluido", NOW)["closed_at"] == NOW
    assert status_fields("recusado", NOW)["closed_at"] == NOW


def test_reopening_clears_closed_at():
    assert status_fields("na_fila", NOW)["closed_at"] is None


def test_starting_sets_started_at():
    assert status_fields("em_andamento", NOW)["started_at"] == NOW
    assert "started_at" not in status_fields("na_fila", NOW)


# ------------------------------------------------------------
# Fila
# ------------------------------------------------------------

def test_queue_neighbor():
    ids = ["a", "b", "c"]

    assert queue_neighbor(ids, "b", "up") == "a"
    assert queue_neighbor(ids, "b", "down") == "c"
    assert queue_neighbor(ids, "a", "up") is None
    assert queue_neighbor(ids, "c", "down") is None
    assert queue_neighbor(ids, "fora", "up") is None


def test_queue_rank_skips_tickets_in_progress():
    tickets = number_queue([
        {"status": "em_andamento"},
        {"status": "na_fila"},
        {"status": "na_fila"},
    ])

    assert [t["queue_rank"] for t in tickets] == [None, 1, 2]
