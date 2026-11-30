"""Ticket #8: pedidos de alteração (partes sem banco)."""

from datetime import date, datetime

from services import change_request_service as cr
from services.task_service import APP_TZ

ANA = "a0000000-0000-0000-0000-000000000001"
BIA = "b0000000-0000-0000-0000-000000000002"
CAU = "c0000000-0000-0000-0000-000000000003"
NAMES = {ANA: "Ana", BIA: "Bia", CAU: "Cau"}


def task(**overrides):
    data = {
        "assigned_to": ANA,
        "assignee_ids": [ANA],
        "due_date": datetime(2026, 12, 1, 18, 0, tzinfo=APP_TZ),
        "requires_approval": False,
        "approver_id": None,
    }
    data.update(overrides)
    return data


def test_assignee_change_ignores_same_people_in_other_order():
    current = task(assignee_ids=[ANA, BIA])

    assert cr.assignee_change(current, ANA, [BIA, ANA]) is None
    assert cr.assignee_change(current, ANA, [ANA]) == {
        "field": "assignees",
        "old": {"principal": ANA, "ids": [ANA, BIA]},
        "new": {"principal": ANA, "ids": [ANA]},
    }


def test_due_change_compares_to_the_minute():
    current = task()
    same = datetime(2026, 12, 1, 18, 0, 30, tzinfo=APP_TZ)
    later = datetime(2026, 12, 3, 18, 0, tzinfo=APP_TZ)

    assert cr.due_change(current, same) is None
    change = cr.due_change(current, later)
    assert change["old"] == "2026-12-01T18:00-03:00"
    assert change["new"] == "2026-12-03T18:00-03:00"
    assert cr.describe_change(change, NAMES) == (
        "prazo: de 01/12/2026 18:00 para 03/12/2026 18:00"
    )


def test_approver_change():
    assert cr.approver_change(task(), False, BIA) is None

    change = cr.approver_change(task(), True, BIA)
    assert cr.describe_change(change, NAMES) == (
        "aprovação: passar a exigir a de Bia"
    )

    current = task(requires_approval=True, approver_id=BIA)
    assert cr.describe_change(
        cr.approver_change(current, True, CAU), NAMES
    ) == "aprovador: de Bia para Cau"
    assert cr.describe_change(
        cr.approver_change(current, False, None), NAMES
    ) == "aprovação: deixar de exigir"


def stages():
    return [
        {"id": "s1", "name": "Copy", "kind": "work", "responsible_id": ANA,
         "due_date": date(2026, 12, 1), "completed_at": None},
        {"id": "s2", "name": "Design", "kind": "work", "responsible_id": BIA,
         "due_date": date(2026, 12, 3), "completed_at": None},
        {"id": "s3", "name": "Finalizada", "kind": "final",
         "responsible_id": None, "due_date": None, "completed_at": None},
    ]


def test_stage_changes_keep_only_what_changes():
    changes = cr.stage_changes(
        stages(),
        {
            # Formulário manda todas as etapas; só a s2 muda.
            "s1": {"responsible_id": ANA, "due_date": "2026-12-01"},
            "s2": {"responsible_id": CAU, "due_date": "2026-12-05"},
        },
        [{"board_stage_id": "b9", "responsible_id": BIA, "due_date": "2026-12-06"}],
        ["s2"],
        [{"id": "b9", "name": "Aprovação final"}],
    )

    assert [c["field"] for c in changes] == ["stage", "stage_add", "stage_remove"]
    assert cr.describe_change(changes[0], NAMES) == (
        "etapa Design: responsável de Bia para Cau; "
        "prazo de 03/12/2026 para 05/12/2026"
    )
    assert cr.describe_change(changes[1], NAMES) == (
        "incluir a etapa Aprovação final (Bia, 06/12/2026)"
    )
    assert cr.describe_change(changes[2], NAMES) == "tirar a etapa Design"


def test_stage_changes_from_a_date_object():
    """O prazo pela lista chega como date; sem mudança, nada."""
    assert cr.stage_changes(
        stages(), {"s1": {"due_date": date(2026, 12, 1)}}, [], [], []
    ) == []


def test_who_decides():
    request = {"status": "pending", "requested_by": ANA, "approver_id": BIA}

    assert cr.can_decide(request, BIA, "manager")
    assert cr.can_decide(request, CAU, "coordenador")
    assert not cr.can_decide(request, CAU, "manager")
    assert not cr.can_decide(request, CAU, "user")
    # Quem pediu não aprova o próprio pedido, nem sendo admin.
    assert not cr.can_decide(request, ANA, "admin")
    assert not cr.can_decide({**request, "status": "approved"}, BIA, "manager")
