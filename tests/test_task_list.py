"""Lista de tarefas por cliente, alerta de prazo e regras de nova senha."""

from datetime import datetime, timedelta

from services.password_reset_service import (
    MIN_PASSWORD_LENGTH,
    validate_new_password,
)
from services.task_service import (
    APP_TZ,
    ARCHIVE_AFTER_DAYS,
    OPEN_STATUSES,
    due_alert,
    group_tasks_by_client,
    group_tasks_by_status,
)

NOW = datetime(2026, 10, 13, 12, 0, tzinfo=APP_TZ)


def make_task(title, client="Cliente A", status="pending", due_in_days=3):
    due_date = NOW + timedelta(days=due_in_days)
    alert, _ = due_alert(status, due_date, NOW)

    return {
        "title": title,
        "client_id": client,
        "client_name": client,
        "client_avatar_url": None,
        "responsible_user_id": None,
        "responsible_name": None,
        "status": status,
        "is_open": status in OPEN_STATUSES,
        "due_date": due_date,
        "due_alert": alert,
        "completed_at": None,
    }


# ---------- agrupamento ----------

def test_groups_tasks_by_client_with_counts():
    groups = group_tasks_by_client([
        make_task("a", client="Alfa"),
        make_task("b", client="Alfa", status="completed"),
        make_task("c", client="Alfa", status="in_progress", due_in_days=-2),
        make_task("d", client="Beta"),
    ])

    alfa = next(g for g in groups if g["client_name"] == "Alfa")

    assert len(groups) == 2
    assert len(alfa["tasks"]) == 3
    assert alfa["open_count"] == 2
    assert alfa["completed_count"] == 1
    assert alfa["overdue_count"] == 1


def test_client_with_overdue_task_comes_first():
    groups = group_tasks_by_client([
        make_task("a", client="Alfa"),
        make_task("b", client="Alfa"),
        make_task("c", client="Zeta", due_in_days=-1),
    ])

    assert [g["client_name"] for g in groups] == ["Zeta", "Alfa"]


def test_then_more_open_tasks_then_name():
    groups = group_tasks_by_client([
        make_task("a", client="Alfa"),
        make_task("b", client="Beta"),
        make_task("c", client="Gama"),
        make_task("d", client="Gama"),
    ])

    assert [g["client_name"] for g in groups] == ["Gama", "Alfa", "Beta"]


def test_open_tasks_first_by_due_date_and_completed_last():
    groups = group_tasks_by_client([
        make_task("concluida", status="completed", due_in_days=-5),
        make_task("depois", due_in_days=5),
        make_task("antes", due_in_days=1),
    ])

    assert [t["title"] for t in groups[0]["tasks"]] == [
        "antes", "depois", "concluida"
    ]


def test_task_without_due_date_goes_after_dated_ones():
    without_due = make_task("sem prazo")
    without_due["due_date"] = None

    groups = group_tasks_by_client([without_due, make_task("com prazo")])

    assert [t["title"] for t in groups[0]["tasks"]] == [
        "com prazo", "sem prazo"
    ]


def test_cancelled_task_is_neither_open_nor_completed():
    groups = group_tasks_by_client([make_task("x", status="cancelled")])

    assert groups[0]["open_count"] == 0
    assert groups[0]["completed_count"] == 0


def test_no_tasks_no_groups():
    assert group_tasks_by_client([]) == []


# ---------- Kanban ----------

def test_kanban_has_one_column_per_status_in_flow_order():
    columns = group_tasks_by_status([])

    assert [c["status"] for c in columns] == [
        "pending", "in_progress", "waiting_client", "in_review",
        "awaiting_approval", "completed",
    ]
    assert all(c["tasks"] == [] for c in columns)


def test_kanban_puts_each_task_in_its_status_column():
    columns = {c["status"]: c for c in group_tasks_by_status([
        make_task("a", client="Alfa"),
        make_task("b", client="Beta", status="in_review"),
        make_task("c", client="Gama", status="in_review"),
    ])}

    assert [t["title"] for t in columns["pending"]["tasks"]] == ["a"]
    assert {t["title"] for t in columns["in_review"]["tasks"]} == {"b", "c"}


def test_kanban_has_no_column_for_cancelled_tasks():
    columns = group_tasks_by_status([make_task("x", status="cancelled")])

    assert sum(len(c["tasks"]) for c in columns) == 0


def test_kanban_open_columns_sorted_by_due_date_across_clients():
    without_due = make_task("sem prazo", client="Alfa")
    without_due["due_date"] = None

    columns = group_tasks_by_status([
        make_task("depois", client="Alfa", due_in_days=5),
        without_due,
        make_task("antes", client="Zeta", due_in_days=1),
    ])

    assert [t["title"] for t in columns[0]["tasks"]] == [
        "antes", "depois", "sem prazo"
    ]


def test_kanban_completed_column_shows_most_recent_first():
    old = make_task("antiga", status="completed")
    old["completed_at"] = NOW - timedelta(days=3)
    recent = make_task("recente", status="completed")
    recent["completed_at"] = NOW - timedelta(hours=1)

    completed = group_tasks_by_status([old, recent])[-1]

    assert [t["title"] for t in completed["tasks"]] == ["recente", "antiga"]


# ---------- alerta de prazo ----------

def test_overdue_text_says_how_many_days():
    assert due_alert("pending", NOW - timedelta(days=3), NOW) == (
        "overdue", "Atrasada há 3 dias"
    )
    assert due_alert("in_progress", NOW - timedelta(days=1), NOW) == (
        "overdue", "Atrasada há 1 dia"
    )


def test_completed_task_is_never_overdue():
    assert due_alert("completed", NOW - timedelta(days=30), NOW) == (None, "")
    assert due_alert("cancelled", NOW - timedelta(days=30), NOW) == (None, "")


# ---------- arquivamento ----------

def test_tasks_are_archived_after_seven_days():
    assert ARCHIVE_AFTER_DAYS == 7


# ---------- nova senha ----------

def test_password_must_have_minimum_length():
    short = "a" * (MIN_PASSWORD_LENGTH - 1)

    assert "pelo menos" in validate_new_password(short, short)
    assert "pelo menos" in validate_new_password("", "")
    assert "pelo menos" in validate_new_password(None, None)


def test_password_and_confirmation_must_match():
    assert validate_new_password("senha-boa-1", "senha-boa-2") == (
        "As senhas não coincidem."
    )


def test_valid_password_has_no_error():
    assert validate_new_password("senha-boa-1", "senha-boa-1") is None


def test_password_too_long_is_rejected():
    long_password = "a" * 201

    assert validate_new_password(long_password, long_password) == (
        "A senha é longa demais."
    )
