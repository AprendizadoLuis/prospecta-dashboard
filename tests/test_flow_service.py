"""Regras dos fluxos de Kanban (services/flow_service.py), sem banco."""

from datetime import date, datetime

import pytest

from services import flow_service as fs
from services.task_service import APP_TZ

FRI = date(2026, 12, 4)
MON = date(2026, 12, 7)
GESTOR = "11111111-1111-1111-1111-111111111111"
SOCIAL = "22222222-2222-2222-2222-222222222222"
ANA = "33333333-3333-3333-3333-333333333333"
CREATOR = "44444444-4444-4444-4444-444444444444"
PRODUCT = "pppppppp-0000-0000-0000-000000000001"


# ------------------------------------------------------------
# DIAS ÚTEIS
# ------------------------------------------------------------

def test_business_days_skip_weekends():
    assert fs.add_business_days(FRI, 1) == MON
    assert fs.add_business_days(FRI, 0) == FRI
    assert fs.add_business_days(date(2026, 12, 5), 0) == MON  # sábado -> segunda
    assert fs.subtract_business_days(MON, 1) == FRI
    assert fs.business_days_between(FRI, date(2026, 12, 8)) == 2


def test_forward_dates_accumulate():
    wed = date(2026, 12, 9)

    assert fs.forward_dates([1, 2, 0], FRI) == [MON, wed, wed]


def test_backward_dates_end_on_the_day():
    # Última termina na segunda; a anterior 1 dia útil antes (sexta),
    # e a primeira 2 dias úteis antes dela.
    assert fs.backward_dates([5, 2, 1], MON) == [
        date(2026, 12, 2), FRI, MON,
    ]


# ------------------------------------------------------------
# RESPONSÁVEL PADRÃO E STATUS
# ------------------------------------------------------------

@pytest.mark.parametrize("stage, expected", [
    ({"default_kind": "user", "default_user_id": ANA}, ANA),
    ({"default_kind": "client_manager"}, GESTOR),
    ({"default_kind": "client_product", "default_product_id": PRODUCT}, SOCIAL),
    ({"default_kind": "creator"}, CREATOR),
    ({"default_kind": None}, None),
    ({"default_kind": "client_product", "default_product_id": "outro"}, None),
])
def test_default_responsible(stage, expected):
    client = {"responsible_user_id": GESTOR}
    products = {PRODUCT: SOCIAL}

    assert fs.resolve_default(stage, client, products, CREATOR) == expected


@pytest.mark.parametrize("kind, first, current, expected", [
    ("work", True, "in_progress", "pending"),
    ("work", False, "pending", "in_progress"),
    ("approval", False, "in_progress", "awaiting_approval"),
    ("final", False, "awaiting_approval", "completed"),
    ("work", False, "cancelled", "cancelled"),
])
def test_status_comes_from_the_stage(kind, first, current, expected):
    assert fs.derive_status(kind, first, current) == expected


# ------------------------------------------------------------
# PLANO DA TAREFA NOVA
# ------------------------------------------------------------

def stage(name, kind="work", **extra):
    return {
        "id": name.lower(), "name": name, "kind": kind,
        "default_kind": extra.get("default_kind"),
        "default_user_id": extra.get("default_user_id"),
        "default_product_id": extra.get("default_product_id"),
        "default_days": extra.get("days", 1),
        "optional": extra.get("optional", False),
        "position": extra.get("position", 0),
    }


BOARD = {
    "id": "b1",
    "stages": [
        stage("Fazer", default_kind="client_manager", days=1),
        stage("Copy", default_kind="client_manager", days=2),
        stage("AprovCopy", "approval", default_kind="creator", days=1),
        stage("Design", days=2),
        stage("Extra", "approval", default_kind="creator", optional=True),
        stage("Fim", "final", days=0),
    ],
}


def test_default_plan_fills_people_and_business_dates():
    plan = fs.default_plan(
        BOARD, {"responsible_user_id": GESTOR}, {}, CREATOR, FRI,
        active_user_ids={GESTOR, CREATOR},
    )
    by_name = {item["name"]: item for item in plan}

    assert by_name["Fazer"]["planned_date"] == "2026-12-07"
    assert by_name["Copy"]["planned_date"] == "2026-12-09"
    assert by_name["AprovCopy"]["responsible_id"] == CREATOR
    assert by_name["Design"]["responsible_id"] is None
    assert by_name["Extra"]["include"] is False
    assert by_name["Extra"]["planned_date"] is None
    assert by_name["Fim"]["include"] is True


def test_default_plan_drops_inactive_people():
    plan = fs.default_plan(
        BOARD, {"responsible_user_id": GESTOR}, {}, CREATOR, FRI,
        active_user_ids={CREATOR},
    )

    assert plan[0]["responsible_id"] is None


def plan_items(**overrides):
    items = [
        {"name": "Fazer", "kind": "work", "include": True,
         "responsible_id": GESTOR, "planned_date": "2026-12-07"},
        {"name": "Copy", "kind": "work", "include": True,
         "responsible_id": GESTOR, "planned_date": "2026-12-09"},
        {"name": "AprovCopy", "kind": "approval", "include": True,
         "responsible_id": CREATOR, "planned_date": "2026-12-10"},
        {"name": "Fim", "kind": "final", "include": True,
         "responsible_id": None, "planned_date": None},
    ]
    for item in items:
        item["board_stage_id"] = item["name"].lower()
    for index, changes in overrides.items():
        items[int(index[1:])].update(changes)
    return items


def test_valid_plan():
    assert fs.validate_plan(plan_items()) is None
    assert fs.planned_due(plan_items()) == date(2026, 12, 10)


@pytest.mark.parametrize("override, message", [
    ({"i0": {"include": False}}, "primeira etapa"),
    ({"i1": {"responsible_id": ""}}, "responsável pela etapa Copy"),
    ({"i1": {"planned_date": ""}}, "data de entrega da etapa Copy"),
    ({"i1": {"planned_date": "2026-12-01"}}, "ordem do fluxo"),
    ({"i0": {"kind": "approval"}}, "precisa de uma etapa de trabalho"),
])
def test_invalid_plans(override, message):
    assert message in fs.validate_plan(plan_items(**override))


def test_skipped_stage_needs_nothing():
    plan = plan_items(i1={"include": False, "responsible_id": "", "planned_date": ""})

    assert fs.validate_plan(plan) is None


def test_recurrence_days_are_the_gaps_between_dates():
    days = fs.recurrence_days(plan_items())

    assert [item["days"] for item in days] == [0, 2, 1, 0]
    assert days[-1]["responsible_id"] is None


# ------------------------------------------------------------
# TEMPLATES
# ------------------------------------------------------------

def template_stages(*overrides):
    stages = [
        {"name": "Fazer", "kind": "work", "default_kind": None, "default_days": 1},
        {"name": "Aprovação", "kind": "approval", "default_kind": "creator",
         "default_days": 1},
        {"name": "Fim", "kind": "final", "default_days": 0},
    ]
    for index, changes in overrides:
        stages[index].update(changes)
    return stages


def test_valid_template():
    assert fs.validate_template("Novo", template_stages()) is None


@pytest.mark.parametrize("name, overrides, message", [
    ("", [], "nome ao template"),
    ("T", [(2, {"kind": "work"})], "última etapa precisa ser o fim"),
    ("T", [(0, {"kind": "approval"})], "primeira etapa precisa ser de trabalho"),
    ("T", [(1, {"name": "fazer"})], "duas etapas chamadas"),
    ("T", [(0, {"default_kind": "user", "default_user_id": None})], "pessoa da etapa"),
    ("T", [(0, {"default_kind": "client_product"})], "produto da etapa"),
    ("T", [(0, {"default_days": -1})], "Duração inválida"),
])
def test_invalid_templates(name, overrides, message):
    assert message in fs.validate_template(name, template_stages(*overrides))


# ------------------------------------------------------------
# PERMISSÕES E KANBAN
# ------------------------------------------------------------

def test_who_concludes_and_who_manages():
    task = {"assigned_to": ANA, "created_by": CREATOR}

    assert fs.can_advance(task, ANA, False)
    assert not fs.can_advance(task, CREATOR, False)
    assert fs.can_advance(task, GESTOR, True)
    assert fs.can_manage_stages(task, CREATOR, False)
    assert not fs.can_manage_stages(task, GESTOR, False)


def test_kanban_columns_per_board():
    def task(title, stage_id, status="pending", due=None, completed=None):
        return {
            "title": title, "board_id": "b1", "stage_board_stage_id": stage_id,
            "status": status, "due_date": due, "completed_at": completed,
        }

    early = datetime(2026, 12, 1, 18, tzinfo=APP_TZ)
    late = datetime(2026, 12, 9, 18, tzinfo=APP_TZ)
    tasks = [
        task("B", "fazer", due=late),
        task("A", "fazer", due=early),
        task("Cancelada", "fazer", status="cancelled"),
        task("Feita", "fim", status="completed", completed=late),
        {**task("Outro board", "fazer"), "board_id": "b2"},
    ]

    [result] = fs.group_by_board(tasks, [BOARD])
    columns = {column["stage"]["name"]: column for column in result["columns"]}

    assert [t["title"] for t in columns["Fazer"]["tasks"]] == ["A", "B"]
    assert [t["title"] for t in columns["Fim"]["tasks"]] == ["Feita"]
    assert "Extra" not in columns  # opcional e vazia: sem coluna
