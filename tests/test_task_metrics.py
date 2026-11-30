from datetime import datetime, timedelta

import pytest

from services.settings_service import DEFAULT_SETTINGS, parse_settings
from services.task_metrics_service import (
    classify_client_flag,
    classify_load,
    daily_load,
    days_since,
    group_open_tasks,
    is_truly_idle,
    occupancy_pct,
    resolve_period,
    week_bounds,
)
from services.task_service import APP_TZ, describe_due, due_alert

SETTINGS = dict(DEFAULT_SETTINGS)

# Quarta-feira, 14/10/2026, meio-dia em Brasília.
NOW = datetime(2026, 10, 14, 12, 0, tzinfo=APP_TZ)


def at(day, hour=18, month=10):
    return datetime(2026, month, day, hour, 0, tzinfo=APP_TZ)


# ------------------------------------------------------------
# Períodos
# ------------------------------------------------------------

def test_week_runs_from_monday_to_next_monday():
    start, end = week_bounds(NOW)

    assert start == at(12, 0)
    assert end == at(19, 0)


@pytest.mark.parametrize(
    "key, start, end",
    [
        ("this_week", at(12, 0), at(19, 0)),
        ("last_week", at(5, 0), at(12, 0)),
        ("this_month", at(1, 0), at(1, 0, month=11)),
        ("last_month", at(1, 0, month=9), at(1, 0)),
    ],
)
def test_preset_periods(key, start, end):
    period = resolve_period(key, None, None, NOW)

    assert (period["key"], period["start"], period["end"]) == (key, start, end)


def test_custom_period_includes_the_last_day():
    period = resolve_period("custom", "2026-10-01", "2026-10-10", NOW)

    assert period["start"] == at(1, 0)
    assert period["end"] == at(11, 0)
    assert period["display"] == "01/10 a 10/10/2026"


@pytest.mark.parametrize(
    "key, since, until",
    [
        ("custom", "2026-10-10", "2026-10-01"),
        ("custom", "ontem", "hoje"),
        ("custom", None, None),
        ("qualquer-coisa", None, None),
    ],
)
def test_invalid_period_falls_back_to_this_week(key, since, until):
    assert resolve_period(key, since, until, NOW)["key"] == "this_week"


def test_days_since_uses_brasilia_calendar():
    # 23h30 de terça em Brasília já é quarta em UTC.
    assert days_since(at(13, 23), NOW) == 1
    assert days_since(None, NOW) is None


# ------------------------------------------------------------
# Carga
# ------------------------------------------------------------

def test_occupancy():
    assert occupancy_pct(20, 40) == 50
    assert occupancy_pct(44, 40) == pytest.approx(110)
    assert occupancy_pct(10, 0) is None


@pytest.mark.parametrize(
    "occupancy, level",
    [
        (0, "idle"),
        (49.9, "idle"),
        (50, "healthy"),
        (90, "healthy"),
        (90.1, "limit"),
        (110, "limit"),
        (110.1, "overloaded"),
        (300, "overloaded"),
        (None, None),
    ],
)
def test_load_levels(occupancy, level):
    assert classify_load(occupancy, SETTINGS) == level


def test_load_levels_follow_the_settings():
    settings = {**SETTINGS, "load_idle_below": 30, "load_limit_until": 150}

    assert classify_load(40, settings) == "healthy"
    assert classify_load(140, settings) == "limit"


def test_truly_idle_needs_low_load_and_no_recent_activity():
    old = NOW - timedelta(days=4)
    recent = NOW - timedelta(days=2)

    assert is_truly_idle("idle", old, SETTINGS, NOW) is True
    assert is_truly_idle("idle", None, SETTINGS, NOW) is True
    # Ocupação baixa, mas está movimentando tarefas: não é ocioso de verdade.
    assert is_truly_idle("idle", recent, SETTINGS, NOW) is False
    # Sem atividade, mas com carga: também não.
    assert is_truly_idle("healthy", old, SETTINGS, NOW) is False


# ------------------------------------------------------------
# Flags dos clientes
# ------------------------------------------------------------

def client(**overrides):
    stats = {
        "overdue_tasks": 0,
        "long_overdue_tasks": 0,
        "urgent_overdue_tasks": 0,
        "important_due_today": 0,
        "last_completed_at": NOW - timedelta(days=2),
        "waiting_since": None,
        "last_activity_at": NOW - timedelta(days=1),
    }
    stats.update(overrides)
    return stats


def flag(**overrides):
    return classify_client_flag(client(**overrides), SETTINGS, NOW)


def test_green_when_nothing_is_wrong():
    assert flag() == ("green", [])


def test_red_task_overdue_for_more_than_three_days():
    assert flag(overdue_tasks=1, long_overdue_tasks=1) == (
        "red",
        ["1 tarefa atrasada há mais de 3 dias"],
    )


def test_red_two_or_more_overdue_tasks():
    assert flag(overdue_tasks=2) == ("red", ["2 tarefas atrasadas"])


def test_red_urgent_task_overdue():
    assert flag(overdue_tasks=1, urgent_overdue_tasks=1) == (
        "red",
        ["Tarefa urgente atrasada"],
    )


def test_red_nothing_completed_in_fourteen_days():
    assert flag(last_completed_at=NOW - timedelta(days=15)) == (
        "red",
        ["Nenhuma tarefa concluída nos últimos 14 dias"],
    )
    assert flag(last_completed_at=None)[0] == "red"


def test_red_lists_every_reason():
    level, reasons = flag(
        overdue_tasks=3,
        long_overdue_tasks=1,
        urgent_overdue_tasks=1,
        last_completed_at=None,
    )

    assert level == "red"
    assert reasons == [
        "1 tarefa atrasada há mais de 3 dias",
        "3 tarefas atrasadas",
        "Tarefa urgente atrasada",
        "Nenhuma tarefa concluída até hoje",
    ]


def test_yellow_one_task_overdue_for_up_to_three_days():
    assert flag(overdue_tasks=1) == (
        "yellow",
        ["1 tarefa atrasada há até 3 dias"],
    )


def test_yellow_waiting_for_client_for_more_than_five_days():
    assert flag(waiting_since=NOW - timedelta(days=6)) == (
        "yellow",
        ["Tarefa aguardando cliente há 6 dias"],
    )
    assert flag(waiting_since=NOW - timedelta(days=4))[0] == "green"


def test_yellow_no_activity_for_seven_days():
    assert flag(last_activity_at=NOW - timedelta(days=8)) == (
        "yellow",
        ["Sem atividade há 8 dias"],
    )
    assert flag(last_activity_at=None)[0] == "yellow"


def test_yellow_important_task_due_today():
    assert flag(important_due_today=1) == (
        "yellow",
        ["Tarefa de prioridade alta ou urgente vencendo hoje"],
    )


def test_red_wins_over_yellow():
    level, reasons = flag(overdue_tasks=2, important_due_today=1)

    assert level == "red"
    assert reasons == ["2 tarefas atrasadas"]


def test_flag_rules_follow_the_settings():
    settings = {
        **SETTINGS,
        "flag_red_overdue_count": 5,
        "flag_red_no_delivery_days": 30,
    }

    stats = client(overdue_tasks=2, last_completed_at=NOW - timedelta(days=20))

    assert classify_client_flag(stats, settings, NOW)[0] == "yellow"


# ------------------------------------------------------------
# Prazo relativo
# ------------------------------------------------------------

@pytest.mark.parametrize(
    "due, expected",
    [
        (None, ("Sem prazo", "none")),
        (at(11), ("atrasada há 3 dias", "overdue")),
        (at(13), ("atrasada há 1 dia", "overdue")),
        (at(14, 9), ("atrasada desde hoje", "overdue")),
        (at(14), ("vence hoje", "today")),
        (at(15), ("vence amanhã", "soon")),
        (at(17), ("vence em 3 dias", "soon")),
        (at(24), ("vence em 10 dias", "later")),
    ],
)
def test_describe_due(due, expected):
    assert describe_due(due, NOW) == expected


@pytest.mark.parametrize(
    "status, due, expected",
    [
        ("pending", at(11), ("overdue", "Atrasada há 3 dias")),
        ("in_progress", at(14, 9), ("overdue", "Atrasada desde hoje")),
        ("waiting_client", at(14), ("today", "Vence hoje")),
        # Amanhã em diante não alerta.
        ("pending", at(15), (None, "")),
        ("pending", None, (None, "")),
        # Tarefa encerrada nunca alerta, mesmo com o prazo vencido.
        ("completed", at(11), (None, "")),
        ("cancelled", at(11), (None, "")),
    ],
)
def test_due_alert(status, due, expected):
    assert due_alert(status, due, NOW) == expected


# ------------------------------------------------------------
# Visão do gestor
# ------------------------------------------------------------

def open_task(due, hours=2):
    return {"due_date": due, "estimated_hours": hours}


def test_open_tasks_are_grouped_by_deadline():
    tasks = [
        open_task(at(9)),
        open_task(at(14)),
        open_task(at(16)),
        open_task(at(20)),
        open_task(None),
    ]

    groups = group_open_tasks(tasks, NOW)

    assert [(g["label"], len(g["tasks"])) for g in groups] == [
        ("Atrasadas", 1),
        ("Hoje", 1),
        ("Esta semana", 1),
        ("Próximas", 1),
        ("Sem prazo", 1),
    ]


def test_empty_groups_are_left_out():
    groups = group_open_tasks([open_task(at(16))], NOW)

    assert [g["label"] for g in groups] == ["Esta semana"]


def test_daily_load_buckets_hours_by_due_day():
    tasks = [
        open_task(at(9), 6),        # venceu antes da semana
        open_task(at(13), 3),       # terça (atrasada, mas desta semana)
        open_task(at(15), 10),      # quinta
        open_task(at(15), 1.5),     # quinta
        open_task(at(20), 8),       # semana que vem: fora
        open_task(at(16), None),    # sem estimativa: fora
        open_task(None, 4),         # sem prazo: fora
    ]

    load = daily_load(tasks, 40, NOW)

    assert load["labels"][0] == "Atrasadas"
    assert load["labels"][1] == "Seg 12/10"
    assert load["labels"][7] == "Dom 18/10"
    assert load["hours"] == [6, 0, 3, 0, 11.5, 0, 0, 0]
    assert load["daily_capacity"] == 8
    assert load["today_index"] == 3


# ------------------------------------------------------------
# Configurações
# ------------------------------------------------------------

def form(**overrides):
    data = {key: str(value) for key, value in DEFAULT_SETTINGS.items()}
    data.update(overrides)
    return data


def test_default_settings_are_valid():
    values, error = parse_settings(form())

    assert error is None
    assert values == DEFAULT_SETTINGS


@pytest.mark.parametrize(
    "overrides",
    [
        {"idle_days": ""},
        {"idle_days": "3,5"},
        {"idle_days": "0"},
        {"load_limit_until": "9999"},
        # Os limites de carga precisam crescer.
        {"load_idle_below": "95"},
        {"load_healthy_until": "110"},
    ],
)
def test_invalid_settings_are_rejected(overrides):
    values, error = parse_settings(form(**overrides))

    assert values is None
    assert error
