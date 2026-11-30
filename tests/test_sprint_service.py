"""Contas da dashboard de sprint (services/sprint_service.py)."""

from datetime import date, datetime
from zoneinfo import ZoneInfo

from services import sprint_service as sp

SINCE, UNTIL, TODAY = date(2026, 11, 23), date(2026, 11, 29), date(2026, 12, 2)
ELIAS, ANA = "e", "a"
USERS = [{"id": ELIAS, "name": "Elias"}, {"id": ANA, "name": "Ana"}]


def task(**data):
    base = {
        "id": "t", "title": "Tarefa", "status": "in_progress",
        "planning": "planned", "created_on": date(2026, 11, 20),
        "planned": None, "completed_on": None, "people": [ELIAS],
        "client_name": "Cliente", "board_name": "Tráfego",
        "stage_name": "Copy", "current_name": "Elias",
    }
    base.update(data)
    return base


def stage(**data):
    base = {
        "responsible_id": ELIAS, "planned_date": date(2026, 11, 25),
        "completed_on": None, "return_count": 0, "name": "Copy",
        "board_name": "Tráfego", "group_key": "tpl", "is_current": False,
    }
    base.update(data)
    return base


TASKS = [
    # Planejada no período e finalizada no prazo.
    task(id="1", title="A", planned=date(2026, 11, 25), status="completed",
         completed_on=date(2026, 11, 25)),
    # Planejada no período, finalizada com atraso (depois do período).
    task(id="2", title="B", planned=date(2026, 11, 26), status="completed",
         completed_on=date(2026, 12, 1)),
    # Planejada no período e ainda aberta.
    task(id="3", title="C", planned=date(2026, 11, 27), people=[ANA]),
    # Criada no período, surgiu na semana, planejada depois.
    task(id="4", title="D", created_on=date(2026, 11, 24),
         planning="unplanned", planned=date(2026, 12, 10)),
    # Cancelada: não conta em nada.
    task(id="5", title="E", status="cancelled", planned=date(2026, 11, 25),
         created_on=date(2026, 11, 24)),
    # Finalizada no período, planejada antes (atrasada).
    task(id="6", title="F", planned=date(2026, 11, 20), status="completed",
         completed_on=date(2026, 11, 24)),
]


def test_planned_done_pct():
    k = sp.summarize(TASKS, [], SINCE, UNTIL, TODAY)["kpis"]

    assert k["planned"] == 3
    assert k["planned_done"] == 2
    assert k["done_pct"] == 66.7
    assert k["planned_done_on_time"] == 1


def test_created_and_unplanned_skip_cancelled():
    k = sp.summarize(TASKS, [], SINCE, UNTIL, TODAY)["kpis"]

    assert k["created"] == 1
    assert k["unplanned"] == 1


def test_finalized_on_time_by_realized_date():
    k = sp.summarize(TASKS, [], SINCE, UNTIL, TODAY)["kpis"]

    # Finalizadas no período: A (no prazo) e F (atrasada). B foi depois.
    assert k["finalized"] == 2
    assert (k["on_time"], k["late"]) == (1, 1)
    assert k["on_time_pct"] == 50.0


def test_pending_lists_the_open_planned_tasks():
    result = sp.summarize(TASKS, [], SINCE, UNTIL, TODAY)

    assert [t["title"] for t in result["pending"]] == ["C"]
    assert result["pending"][0]["late_days"] == 5


def test_person_filter():
    result = sp.summarize(TASKS, [], SINCE, UNTIL, TODAY, person=ANA)

    assert result["kpis"]["planned"] == 1
    assert result["kpis"]["done_pct"] == 0.0
    assert result["people"] == []


def test_people_table():
    people = sp.summarize(TASKS, [], SINCE, UNTIL, TODAY, users=USERS)["people"]

    assert [p["name"] for p in people] == ["Ana", "Elias"]
    assert people[1]["planned"] == 2
    assert people[1]["done_pct"] == 100.0


def test_stage_delays_group_by_template_and_name():
    stages = [
        stage(completed_on=date(2026, 11, 25)),                      # no prazo
        stage(completed_on=date(2026, 11, 28), return_count=2),      # 3 dias
        stage(name="Design", completed_on=date(2026, 11, 27),
              planned_date=date(2026, 11, 26)),                       # 1 dia
        stage(name="Design", is_current=True,
              planned_date=date(2026, 11, 30)),                       # atrasada agora
        stage(completed_on=date(2026, 11, 10)),                       # fora do período
    ]

    groups = sp.summarize([], stages, SINCE, UNTIL, TODAY)["stages"]
    by_name = {g["name"]: g for g in groups}

    assert by_name["Copy"]["completed"] == 2
    assert by_name["Copy"]["late_pct"] == 50.0
    assert by_name["Copy"]["avg_delay"] == 1.5
    assert by_name["Copy"]["returns"] == 2
    assert by_name["Design"]["late_pct"] == 100.0
    assert by_name["Design"]["open_late"] == 1
    # Mais atraso primeiro.
    assert groups[0]["name"] == "Design"


def test_two_weeks_period():
    now = datetime(2026, 11, 26, 10, 0, tzinfo=ZoneInfo("America/Sao_Paulo"))
    period = sp.resolve_sprint_period("two_weeks", None, None, now)

    assert period["since_date"] == date(2026, 11, 16)
    assert period["until_date"] == date(2026, 11, 29)
    assert period["label"] == "Últimas 2 semanas"


def test_custom_period_falls_back_to_this_week():
    now = datetime(2026, 11, 26, 10, 0, tzinfo=ZoneInfo("America/Sao_Paulo"))
    period = sp.resolve_sprint_period("custom", "2026-12-10", "2026-12-01", now)

    assert period["key"] == "this_week"
    assert period["since_date"] == date(2026, 11, 23)
