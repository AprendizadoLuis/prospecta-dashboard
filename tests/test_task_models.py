"""Modelos de tarefa (services/task_model_service.py), sem banco."""

from datetime import date
from decimal import Decimal

from services import task_model_service as tm

ELIAS, ANA, BIA = "e", "a", "b"

BOARD = {
    "id": "board", "name": "Tráfego", "is_archived": False, "product_id": None,
    "stages": [
        {"id": "s1", "name": "À fazer", "kind": "work", "position": 0},
        {"id": "s2", "name": "Copy", "kind": "work", "position": 1},
        {"id": "s3", "name": "Aprovação da Copy", "kind": "approval", "position": 2},
        {"id": "s4", "name": "Finalizada", "kind": "final", "position": 3},
    ],
}


def raw_item(**data):
    base = {
        "title": "Reunião de kickoff", "board_id": "board", "task_type": "meeting",
        "priority": "medium", "estimated_hours": "1,5", "offset_days": "2",
        "checklist": "Agendar\n\n  Enviar pauta  \n",
        "stages": [
            {"board_stage_id": "s1", "default_kind": "client_manager", "days": "0"},
        ],
    }
    base.update(data)
    return base


def test_clean_item():
    item = tm.clean_item(raw_item())

    assert item["estimated_hours"] == Decimal("1.5")
    assert item["offset_days"] == 2
    assert item["checklist"] == "Agendar\nEnviar pauta"
    # Pessoa/produto só ficam quando o tipo de padrão pede.
    assert item["stages"][0]["default_user_id"] is None


def test_validate_model_ok():
    assert tm.validate_model("Onboarding", [tm.clean_item(raw_item())], [BOARD]) is None


def error_for(**changes):
    return tm.validate_model("X", [tm.clean_item(raw_item(**changes))], [BOARD])


def test_validate_model_errors():
    item = tm.clean_item(raw_item())

    assert tm.validate_model("", [item], [BOARD]) == "Dê um nome ao modelo."
    assert tm.validate_model("X", [], [BOARD]) == (
        "O modelo precisa de pelo menos uma tarefa."
    )
    assert "título" in error_for(title=" ")
    assert "board" in error_for(board_id="?")
    assert "estimativa" in error_for(estimated_hours="0")
    assert "D+" in error_for(offset_days="-1")


def test_first_stage_cannot_leave():
    item = tm.clean_item(raw_item(stages=[{"board_stage_id": "s2", "days": "1"}]))

    assert "não pode sair" in tm.validate_model("X", [item], [BOARD])


def test_approval_needs_work_before_and_person_needs_user():
    item = tm.clean_item(raw_item(stages=[
        {"board_stage_id": "s1", "days": "0", "default_kind": "user"},
    ]))
    assert "escolha a pessoa" in tm.validate_model("X", [item], [BOARD])


def test_plan_run_dates_and_people():
    model = {"items": [tm.clean_item(raw_item(stages=[
        {"board_stage_id": "s1", "default_kind": "client_manager", "days": "0"},
        {"board_stage_id": "s2", "default_kind": "user",
         "default_user_id": BIA, "days": "1"},
        {"board_stage_id": "s3", "default_kind": "creator", "days": "1"},
    ]))]}
    model["items"][0]["id"] = "i1"

    # Início numa sexta: D+2 cai na terça.
    planned = tm.plan_run(
        model, [BOARD], {"responsible_user_id": ELIAS}, {}, ANA,
        date(2026, 11, 27), {ELIAS, ANA, BIA},
    )
    item = planned[0]

    assert item["due"] == date(2026, 12, 1)
    stages = {s["name"]: s for s in item["stages"]}
    assert stages["Aprovação da Copy"]["planned_date"] == "2026-12-01"
    assert stages["Copy"]["planned_date"] == "2026-11-30"
    assert stages["À fazer"]["planned_date"] == "2026-11-27"
    assert stages["À fazer"]["responsible_id"] == ELIAS
    assert stages["Copy"]["responsible_id"] == BIA
    assert stages["Aprovação da Copy"]["responsible_id"] == ANA
    assert stages["Finalizada"]["include"] is True
    assert item["checklist_items"] == ["Agendar", "Enviar pauta"]


def test_plan_run_drops_inactive_people():
    model = {"items": [dict(tm.clean_item(raw_item()), id="i1")]}
    planned = tm.plan_run(model, [BOARD], {"responsible_user_id": ELIAS}, {}, ANA,
                          date(2026, 11, 27), {ANA})

    assert planned[0]["stages"][0]["responsible_id"] is None


def test_apply_run_form():
    model = {"items": [dict(tm.clean_item(raw_item()), id="i1"),
                       dict(tm.clean_item(raw_item(title="Acessos")), id="i2")]}
    planned = tm.plan_run(model, [BOARD], {}, {}, ANA, date(2026, 11, 27), {ANA, BIA})

    # Sem responsável na primeira etapa: erro com o nome da tarefa.
    chosen, error = tm.apply_run_form(planned, {"run_i1_include": "1"})
    assert chosen is None and error.startswith("Reunião de kickoff:")

    chosen, error = tm.apply_run_form(planned, {
        "run_i1_include": "1", "run_i1_s1_responsible": BIA,
    })
    assert error is None
    assert [item["id"] for item in chosen] == ["i1"]
    assert chosen[0]["stages"][0]["responsible_id"] == BIA

    assert tm.apply_run_form(planned, {})[1] == (
        "Escolha pelo menos uma tarefa do modelo."
    )
