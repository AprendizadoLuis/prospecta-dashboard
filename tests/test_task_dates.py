"""Planejada x realizada e o "Em breve" (services/task_dates.py)."""

from datetime import date, datetime
from zoneinfo import ZoneInfo

from services import task_dates as td

TODAY = date(2026, 12, 2)


def test_delivery_on_time_compares_only_the_day():
    # Entregar às 19h do dia planejado não é atraso.
    done = datetime(2026, 11, 28, 19, 0, tzinfo=ZoneInfo("America/Sao_Paulo"))

    assert td.delivery_state(date(2026, 11, 28), done, "completed", TODAY) == "on_time"
    assert td.delivery_state(date(2026, 11, 27), done, "completed", TODAY) == "late"


def test_delivery_of_open_tasks():
    assert td.delivery_state(date(2026, 12, 1), None, "in_progress", TODAY) == "overdue"
    assert td.delivery_state(date(2026, 12, 2), None, "pending", TODAY) == "on_track"


def test_delivery_without_plan_or_cancelled():
    assert td.delivery_state(None, None, "pending", TODAY) is None
    assert td.delivery_state(date(2026, 11, 1), None, "cancelled", TODAY) is None
    # Concluída sem data realizada: não dá para medir.
    assert td.delivery_state(date(2026, 11, 1), None, "completed", TODAY) is None


def test_delivery_text():
    planned = date(2026, 11, 28)

    late = td.delivery_text("late", planned, date(2026, 12, 1), TODAY)
    overdue = td.delivery_text("overdue", date(2026, 12, 1), None, TODAY)

    assert late == "3 dias de atraso"
    assert overdue == "1 dia de atraso"
    assert td.delivery_text("on_time", planned, planned, TODAY) == "No prazo"
    assert td.delivery_text(None, None, None, TODAY) == ""


def test_late_days_never_negative():
    assert td.late_days("2026-12-05", "2026-12-01") == 0
    assert td.late_days(None, "2026-12-01") == 0


STAGES = [
    {"id": "s1", "name": "Copy", "kind": "work", "responsible_id": "elias",
     "due_date": "2026-12-01", "completed_at": "2026-11-30"},
    {"id": "s2", "name": "Aprovação da Copy", "kind": "approval",
     "responsible_id": "ana", "due_date": "2026-12-02", "completed_at": None},
    {"id": "s3", "name": "Design", "kind": "work", "responsible_id": "bia",
     "due_date": "2026-12-04", "completed_at": None},
    {"id": "s4", "name": "Aprovação do Design", "kind": "approval",
     "responsible_id": "ana", "due_date": "2026-12-05", "completed_at": None},
    {"id": "s5", "name": "Veiculação", "kind": "work", "responsible_id": "elias",
     "due_date": "2026-12-08", "completed_at": None},
    {"id": "s6", "name": "Finalizada", "kind": "final", "responsible_id": None,
     "due_date": None, "completed_at": None},
]


def test_upcoming_shows_the_first_future_stage_and_its_arrival():
    upcoming = td.upcoming_by_person(STAGES, "s2")

    # A Bia recebe quando a Aprovação da Copy (prazo 02/12) terminar.
    assert upcoming["bia"] == {
        "stage": "Design", "arrival": date(2026, 12, 2),
        "current": "Aprovação da Copy",
    }
    # O Elias já fez a Copy, mas ainda tem a Veiculação.
    assert upcoming["elias"]["stage"] == "Veiculação"
    assert upcoming["elias"]["arrival"] == date(2026, 12, 5)


def test_upcoming_skips_the_current_owner():
    # A Ana está com a etapa atual: para ela não é "Em breve".
    assert "ana" not in td.upcoming_by_person(STAGES, "s2")


def test_upcoming_is_empty_at_the_end_or_without_stages():
    assert td.upcoming_by_person(STAGES, "s6") == {}
    assert td.upcoming_by_person([], None) == {}
    assert td.upcoming_by_person(STAGES, "outra") == {}


def test_stage_on_time():
    assert td.stage_on_time({"planned_date": date(2026, 12, 1),
                             "completed_at": "2026-12-01"}) is True
    assert td.stage_on_time({"planned_date": date(2026, 12, 1),
                             "completed_at": "2026-12-02"}) is False
    assert td.stage_on_time({"planned_date": None, "completed_at": None}) is None


# Avançar etapa: a próxima etapa é a da TAREFA, não a próxima coluna do
# board (aqui a tarefa não tem Copy nem Design).
SKIPPING = [
    {"id": "a", "board_stage_id": "b1", "name": "À fazer", "kind": "work",
     "responsible_id": "w", "responsible_name": "William", "completed_at": None},
    {"id": "b", "board_stage_id": "b5", "name": "Aprovação do Design",
     "kind": "approval", "responsible_id": "e", "responsible_name": "Ester Lima",
     "responsible_avatar_url": "https://x/e.png", "completed_at": None},
    {"id": "c", "board_stage_id": "b8", "name": "Finalizada", "kind": "final",
     "responsible_id": None, "completed_at": None},
]


def test_next_stage_skips_board_columns_the_task_does_not_have():
    path = td.stage_path(SKIPPING, "a")

    assert path["next"]["board_stage_id"] == "b5"
    assert path["next"]["name"] == "Aprovação do Design"
    assert path["next"]["responsible_name"] == "Ester Lima"
    assert path["next"]["responsible_avatar_url"] == "https://x/e.png"
    assert path["back"] is None


def test_last_stage_points_to_the_final_and_approval_goes_back():
    path = td.stage_path(SKIPPING, "b")

    assert path["next"]["kind"] == "final"
    assert path["back"]["board_stage_id"] == "b1"


def test_next_stage_ignores_stages_already_done():
    assert td.stage_path(STAGES, "s2")["next"]["id"] == "s3"

    # Design já concluído: a próxima aberta é a Aprovação do Design.
    stages = [dict(stage) for stage in STAGES]
    stages[2]["completed_at"] = "2026-12-01"

    assert td.stage_path(stages, "s2")["next"]["id"] == "s4"


def test_no_next_stage_at_the_end_or_without_stages():
    assert td.stage_path(SKIPPING, "c") == {"next": None, "back": None}
    assert td.stage_path([], None) == {"next": None, "back": None}
    assert td.stage_path(SKIPPING, "outra") == {"next": None, "back": None}
