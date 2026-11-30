import pytest

from services.task_service import (
    MAX_COMMENT_LENGTH,
    clean_comment,
    describe_event,
)

USERS = {"id-ana": "Ana", "id-bruno": "Bruno"}


def test_comment_is_trimmed():
    assert clean_comment("  Avisei o cliente, estou no aguardo!  ") == (
        "Avisei o cliente, estou no aguardo!"
    )


def test_line_breaks_inside_the_comment_are_kept():
    assert clean_comment("linha 1\nlinha 2") == "linha 1\nlinha 2"


@pytest.mark.parametrize(
    "body", ["", "   ", "\n\n", None, "x" * (MAX_COMMENT_LENGTH + 1)]
)
def test_empty_or_too_long_comment_is_rejected(body):
    assert clean_comment(body) is None


def test_comment_at_the_limit_is_accepted():
    assert clean_comment("x" * MAX_COMMENT_LENGTH) is not None


@pytest.mark.parametrize(
    "event, expected",
    [
        (("created", None, "pending"), "criou a tarefa"),
        (
            ("status", "pending", "waiting_client"),
            "mudou o status de A fazer para Aguardando cliente",
        ),
        (
            ("status", "in_progress", "completed"),
            "mudou o status de Em andamento para Concluída",
        ),
        (
            ("assigned_to", "id-ana", "id-bruno"),
            "trocou o responsável de Ana para Bruno",
        ),
        (
            ("assigned_to", "id-ana", "id-removido"),
            "trocou o responsável de Ana para outro usuário",
        ),
        (
            ("due_date", "2026-12-01T18:00-03:00", "2026-12-03T10:30-03:00"),
            "mudou o prazo de 01/12/2026 às 18h para 03/12/2026 às 10h30",
        ),
        (
            ("due_date", None, "2026-12-01T18:00-03:00"),
            "mudou o prazo de sem prazo para 01/12/2026 às 18h",
        ),
        (("algo_novo", "a", "b"), "atualizou a tarefa"),
    ],
)
def test_history_entries_are_described_in_plain_portuguese(event, expected):
    assert describe_event(*event, USERS) == expected
