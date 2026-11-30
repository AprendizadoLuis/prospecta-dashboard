"""
Testes das queries do painel contra o Postgres de verdade.

Só rodam com RUN_DB_TESTS=1. Tudo acontece dentro de uma transação que
é desfeita no final (rollback): nenhum dado é gravado no banco.

    $env:RUN_DB_TESTS = "1"; python -m pytest tests/test_task_metrics_db.py
"""

import os
from datetime import datetime
from uuid import uuid4

import pytest

from services.settings_service import DEFAULT_SETTINGS
from services.task_metrics_service import (
    get_dashboard,
    get_gestor_detail,
    resolve_period,
)
from services.task_service import APP_TZ

pytestmark = pytest.mark.skipif(
    os.getenv("RUN_DB_TESTS") != "1",
    reason="defina RUN_DB_TESTS=1 para rodar os testes com banco",
)

SETTINGS = dict(DEFAULT_SETTINGS)

# Quarta-feira, 14/10/2026, meio-dia em Brasília. Semana: 12/10 a 18/10.
NOW = datetime(2026, 10, 14, 12, 0, tzinfo=APP_TZ)
PERIOD = resolve_period("this_week", None, None, NOW)

U1, U2 = str(uuid4()), str(uuid4())
C1, C2, C3 = str(uuid4()), str(uuid4()), str(uuid4())


def at(day, hour=18, month=10):
    return datetime(2026, month, day, hour, 0, tzinfo=APP_TZ)


# (chave, cliente, gestor, status, prioridade, tipo, horas, prazo,
#  criada em, concluída em)
TASKS = [
    ("A", C1, U1, "pending", "medium", "campaign", 10, at(15), at(12, 9), None),
    ("B", C1, U1, "in_progress", "medium", "optimization", 6, at(9), at(5, 9), None),
    ("C", C2, U1, "pending", "medium", "report", None, at(16), at(12, 9), None),
    ("D", C2, U1, "pending", "low", "campaign", 8, at(20), at(12, 9), None),
    ("E", C1, U1, "completed", "medium", "report", 4, at(13), at(11, 10), at(13, 10)),
    ("F", C2, U1, "completed", "medium", "creative", 2, at(10), at(10, 10), at(12, 10)),
    ("G", C2, U1, "completed", "medium", "other", 1, at(30, month=9), at(29, 9, month=9), at(30, 10, month=9)),
    ("H", C3, U2, "pending", "urgent", "support", 12, at(14), at(13, 9), None),
    ("I", C3, U2, "completed", "medium", "meeting", 1, at(13), at(12, 9), at(13, 11)),
]


@pytest.fixture(scope="module")
def conn():
    from dotenv import load_dotenv

    from services.auth_service import get_db_connection

    load_dotenv()

    connection = get_db_connection()
    task_ids = {}

    try:
        with connection.cursor() as cur:
            for user_id, name, capacity in ((U1, "Teste Um", 40), (U2, "Teste Dois", 10)):
                cur.execute(
                    """
                    INSERT INTO users (
                        id, name, email, password_hash, role, is_active,
                        weekly_capacity_hours
                    )
                    VALUES (%s, %s, %s, 'x', 'user', TRUE, %s)
                    """,
                    (user_id, name, f"{user_id}@teste.invalid", capacity),
                )

            for client_id, name, gestor in (
                (C1, "Cliente Red", U1),
                (C2, "Cliente Green", U1),
                (C3, "Cliente Yellow", U2),
            ):
                cur.execute(
                    """
                    INSERT INTO clients (
                        id, name, status, is_active, responsible_user_id
                    )
                    VALUES (%s, %s, 'active', TRUE, %s)
                    """,
                    (client_id, name, gestor),
                )

            for key, client_id, gestor, status, priority, task_type, hours, due, created, completed in TASKS:
                task_ids[key] = str(uuid4())

                cur.execute(
                    """
                    INSERT INTO tasks (
                        id, client_id, created_by, assigned_to, title, status,
                        priority, task_type, estimated_hours, due_date,
                        created_at, completed_at, updated_at
                    )
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                    """,
                    (
                        task_ids[key], client_id, gestor, gestor,
                        f"Tarefa {key}", status, priority, task_type, hours,
                        due, created, completed, completed or created,
                    ),
                )

            # Histórico: U1 mexeu ontem em tarefas dos dois clientes dele;
            # o cliente de U2 teve atividade ontem, feita por outra pessoa.
            for key, actor, when in (
                ("E", U1, at(13, 10)),
                ("F", U1, at(13, 10)),
                ("I", None, at(13, 11)),
            ):
                cur.execute(
                    """
                    INSERT INTO task_events (
                        task_id, actor_id, event_type, old_value, new_value,
                        created_at
                    )
                    VALUES (%s, %s, 'status', 'in_progress', 'completed', %s)
                    """,
                    (task_ids[key], actor, when),
                )

        yield connection

    finally:
        connection.rollback()
        connection.close()


def dashboard(conn, **filters):
    filters.setdefault("gestores", [U1, U2])

    return get_dashboard(filters, PERIOD, SETTINGS, NOW, conn=conn)


def by_name(data):
    return {gestor["name"]: gestor for gestor in data["gestores"]}


def test_gestor_numbers(conn):
    gestores = by_name(dashboard(conn))

    one = gestores["Teste Um"]

    assert one["active_clients"] == 2
    assert one["open_tasks"] == 4
    assert one["overdue_tasks"] == 1
    assert one["completed_tasks"] == 2
    assert one["on_time_pct"] == 50
    assert one["avg_completion_days"] == pytest.approx(2.0)
    # A (10h) + B (6h, atrasada). D vence na semana que vem e C não tem estimativa.
    assert one["week_hours"] == 16
    assert one["capacity_hours"] == 40
    assert one["occupancy_pct"] == 40
    assert one["idle_hours"] == 24
    assert one["load_level"] == "idle"
    assert one["days_since_activity"] == 1
    # Ocupação baixa, mas movimentou tarefa ontem.
    assert one["truly_idle"] is False
    assert one["open_without_estimate"] == 1
    assert one["without_estimate_pct"] == 25
    assert one["flags"] == {"red": 1, "yellow": 0, "green": 1}

    two = gestores["Teste Dois"]

    assert two["week_hours"] == 12
    assert two["occupancy_pct"] == 120
    assert two["idle_hours"] == 0
    assert two["load_level"] == "overloaded"
    assert two["days_since_activity"] is None
    assert two["truly_idle"] is False
    assert two["on_time_pct"] == 100
    assert two["flags"] == {"red": 0, "yellow": 1, "green": 0}


def test_team_kpis(conn):
    kpis = dashboard(conn)["kpis"]

    assert kpis["open_tasks"] == 5
    assert kpis["overdue_tasks"] == 1
    assert kpis["completed_tasks"] == 3
    assert kpis["on_time_pct"] == pytest.approx(200 / 3)
    assert kpis["occupancy_pct"] == pytest.approx(56)
    assert kpis["red_clients"] == 1
    assert kpis["total_clients"] == 3
    assert kpis["without_estimate_pct"] == 20


def test_client_flags_and_reasons(conn):
    clients = {c["name"]: c for c in dashboard(conn)["clients"]}

    assert clients["Cliente Red"]["flag"] == "red"
    assert clients["Cliente Red"]["flag_reasons"] == [
        "1 tarefa atrasada há mais de 3 dias"
    ]
    assert clients["Cliente Green"]["flag"] == "green"
    assert clients["Cliente Yellow"]["flag"] == "yellow"
    assert clients["Cliente Yellow"]["flag_reasons"] == [
        "Tarefa de prioridade alta ou urgente vencendo hoje"
    ]


def test_charts(conn):
    charts = dashboard(conn)["charts"]

    assert charts["capacity"] == {
        "gestores": ["Teste Dois", "Teste Um"],
        "load": [12, 16],
        "capacity": [10, 40],
    }

    weekly = {s["name"]: s["data"] for s in charts["weekly"]["series"]}

    assert charts["weekly"]["weeks"][-1] == "12/10"
    assert charts["weekly"]["weeks"][5] == "28/09"
    assert weekly["Teste Um"] == [0, 0, 0, 0, 0, 1, 0, 2]
    assert weekly["Teste Dois"] == [0, 0, 0, 0, 0, 0, 0, 1]

    by_type = {s["type"]: s["data"] for s in charts["by_type"]["series"]}

    # [Teste Dois, Teste Um]; G fica fora (concluída antes do período).
    assert by_type == {
        "campaign": [0, 18],
        "creative": [0, 2],
        "optimization": [0, 6],
        "report": [0, 4],
        "meeting": [1, 0],
        "support": [12, 0],
    }


def test_filters(conn):
    only_one = dashboard(conn, gestores=[U1])
    assert [g["name"] for g in only_one["gestores"]] == ["Teste Um"]
    assert only_one["kpis"]["total_clients"] == 2

    by_client = by_name(dashboard(conn, clients=[C1]))["Teste Um"]
    assert (by_client["open_tasks"], by_client["active_clients"]) == (2, 1)

    by_type = by_name(dashboard(conn, task_type="campaign"))["Teste Um"]
    assert (by_type["open_tasks"], by_type["week_hours"]) == (2, 10)

    by_priority = by_name(dashboard(conn, priority="urgent"))
    assert by_priority["Teste Um"]["open_tasks"] == 0
    assert by_priority["Teste Dois"]["open_tasks"] == 1

    by_status = by_name(dashboard(conn, status="in_progress"))["Teste Um"]
    assert (by_status["open_tasks"], by_status["completed_tasks"]) == (1, 0)

    # A flag restringe clientes e tarefas aos clientes naquela flag.
    red = dashboard(conn, flag="red")
    assert [c["name"] for c in red["clients"]] == ["Cliente Red"]
    assert by_name(red)["Teste Um"]["open_tasks"] == 2
    assert by_name(red)["Teste Dois"]["open_tasks"] == 0


def test_period_changes_delivery_metrics_but_not_load(conn):
    last_week = resolve_period("last_week", None, None, NOW)

    data = get_dashboard(
        {"gestores": [U1]}, last_week, SETTINGS, NOW, conn=conn
    )
    one = data["gestores"][0]

    assert one["completed_tasks"] == 0
    assert one["on_time_pct"] is None
    assert one["week_hours"] == 16


def test_gestor_detail(conn):
    detail = get_gestor_detail(U1, PERIOD, SETTINGS, NOW, conn=conn)

    assert detail["gestor"]["name"] == "Teste Um"
    assert [c["name"] for c in detail["clients"]] == [
        "Cliente Red",
        "Cliente Green",
    ]

    groups = {
        g["label"]: [t["title"] for t in g["tasks"]]
        for g in detail["task_groups"]
    }

    assert groups == {
        "Atrasadas": ["Tarefa B"],
        "Esta semana": ["Tarefa A", "Tarefa C"],
        "Próximas": ["Tarefa D"],
    }

    deliveries = [(t["title"], t["on_time"]) for t in detail["deliveries"]]

    assert deliveries == [
        ("Tarefa E", True),
        ("Tarefa F", False),
        ("Tarefa G", True),
    ]

    # B venceu antes da semana (Atrasadas); A vence na quinta.
    assert detail["daily_load"]["hours"] == [6, 0, 0, 0, 10, 0, 0, 0]


def test_unknown_gestor_returns_none(conn):
    assert get_gestor_detail(uuid4(), PERIOD, SETTINGS, NOW, conn=conn) is None
