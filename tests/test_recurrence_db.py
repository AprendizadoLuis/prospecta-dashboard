"""
Geração das tarefas recorrentes contra o Postgres de verdade.

Só roda com RUN_DB_TESTS=1. Tudo acontece dentro de uma transação que
é desfeita no final (rollback): nenhum dado é gravado no banco. Se a
migration 016 ainda não foi aplicada, ela roda dentro da mesma
transação e também é desfeita.

    $env:RUN_DB_TESTS = "1"; python -m pytest tests/test_recurrence_db.py
"""

import os
from datetime import date, time
from pathlib import Path
from uuid import uuid4

import pytest
from psycopg.rows import dict_row

from services.recurrence_service import (
    _remove_untouched_future,
    generate_due_occurrences,
)

pytestmark = pytest.mark.skipif(
    os.getenv("RUN_DB_TESTS") != "1",
    reason="defina RUN_DB_TESTS=1 para rodar os testes com banco",
)

MIGRATION = Path(__file__).parent.parent / "migrations" / "016_task_recurrences.sql"

# Quarta-feira. A recorrência é toda segunda, começando em 05/10.
TODAY = date(2026, 10, 7)
MONDAY = date(2026, 10, 5)

U1, C1, R1 = str(uuid4()), str(uuid4()), str(uuid4())


@pytest.fixture
def cur():
    from dotenv import load_dotenv

    from services.auth_service import get_db_connection

    load_dotenv()

    connection = get_db_connection()

    try:
        with connection.cursor(row_factory=dict_row) as cursor:
            cursor.execute("SELECT to_regclass('task_recurrences') AS name")

            if cursor.fetchone()["name"] is None:
                cursor.execute(MIGRATION.read_text(encoding="utf-8"))

            cursor.execute(
                """
                INSERT INTO users (id, name, email, password_hash, role, is_active)
                VALUES (%s, 'Teste', %s, 'x', 'user', TRUE)
                """,
                (U1, f"{U1}@teste.invalid"),
            )
            cursor.execute(
                """
                INSERT INTO clients (id, name, status, is_active, responsible_user_id)
                VALUES (%s, 'Cliente Teste', 'active', TRUE, %s)
                """,
                (C1, U1),
            )
            cursor.execute(
                """
                INSERT INTO task_recurrences (
                    id, client_id, created_by, assigned_to, title, task_type,
                    priority, estimated_hours, frequency, start_date,
                    due_time, next_occurrence
                )
                VALUES (
                    %s, %s, %s, %s, 'Otimização semanal', 'optimization',
                    'medium', 1, 'weekly', %s, %s, %s
                )
                """,
                (R1, C1, U1, U1, MONDAY, time(18, 0), MONDAY),
            )

            yield cursor

    finally:
        connection.rollback()
        connection.close()


def _occurrences(cur):
    cur.execute(
        """
        SELECT id, occurrence_date, due_date, status, planning
        FROM tasks
        WHERE recurrence_id = %s
        ORDER BY occurrence_date
        """,
        (R1,),
    )
    return cur.fetchall()


def test_creates_next_occurrence_once(cur):
    # 05/10 já passou: só a de 12/10 (dentro dos 7 dias) é criada.
    assert generate_due_occurrences(cur, TODAY, R1) == 1
    assert generate_due_occurrences(cur, TODAY, R1) == 0

    rows = _occurrences(cur)

    assert [row["occurrence_date"] for row in rows] == [date(2026, 10, 12)]
    assert rows[0]["status"] == "pending"
    assert rows[0]["planning"] == "planned"
    assert rows[0]["due_date"].hour in (18, 21)  # 18h em Brasília (21h UTC)

    cur.execute("SELECT next_occurrence FROM task_recurrences WHERE id = %s", (R1,))
    assert cur.fetchone()["next_occurrence"] == date(2026, 10, 19)

    cur.execute(
        "SELECT actor_id, event_type FROM task_events WHERE task_id = %s",
        (rows[0]["id"],),
    )
    assert cur.fetchall() == [{"actor_id": None, "event_type": "created"}]


def test_inactive_assignee_creates_nothing(cur):
    cur.execute("UPDATE users SET is_active = FALSE WHERE id = %s", (U1,))

    assert generate_due_occurrences(cur, TODAY, R1) == 0


def test_remove_future_keeps_what_someone_touched(cur):
    generate_due_occurrences(cur, date(2026, 10, 12), R1)

    rows = _occurrences(cur)
    assert [row["occurrence_date"] for row in rows] == [
        date(2026, 10, 12),
        date(2026, 10, 19),
    ]

    # Alguém comentou na de 19/10: ela fica; a de 12/10 é apagada.
    cur.execute(
        "INSERT INTO task_comments (task_id, author_id, body) VALUES (%s, %s, 'ok')",
        (rows[1]["id"], U1),
    )

    _remove_untouched_future(cur, R1, TODAY)
    assert [row["occurrence_date"] for row in _occurrences(cur)] == [
        date(2026, 10, 19),
    ]

    # Hoje e antes nunca são apagadas.
    cur.execute("DELETE FROM task_comments WHERE task_id = %s", (rows[1]["id"],))

    _remove_untouched_future(cur, R1, date(2026, 10, 19))
    assert len(_occurrences(cur)) == 1
