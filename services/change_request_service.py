"""
Pedidos de alteração (ticket #8).

Admin, coordenador e supervisor (DIRECT_EDIT_ROLES) mudam responsáveis,
prazos, etapas e aprovador direto. Para os demais, essas mudanças viram
um pedido: fica pendente até o supervisor de quem pediu aprovar (aí a
mudança é aplicada, em nome de quem pediu e com "aprovado por" no
histórico), recusar, ou quem pediu retirar. Sem supervisor definido em
Configurações > Usuários, qualquer admin ou coordenador decide.

O resto da edição (título, descrição, prioridade...) continua livre e é
salvo na hora.

`changes` (JSONB) é uma lista; cada item tem `field`:

  assignees     old/new: {"principal", "ids"}
  due_date      old/new: data e hora ISO
  approver      old/new: {"requires", "approver_id"}
  stage         stage_id, stage_name, old/new: {"responsible_id",
                "due_date" (AAAA-MM-DD)} (só o que muda)
  stage_add     board_stage_id, stage_name, new: {"responsible_id",
                "due_date"}
  stage_remove  stage_id, stage_name
"""

from datetime import date, datetime

from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from services import flow_service as fs
from services.auth_service import get_db_connection
from services.inbox_service import mark_task_read, notify
from services.task_service import (
    APP_TZ,
    change_task_approver,
    change_task_assignees,
    change_task_due,
    get_task,
    to_local,
)

# Quem decide um pedido sem supervisor (e qualquer pedido, se quiser).
FALLBACK_DECIDER_ROLES = ("admin", "coordenador")

MAX_NOTE_LENGTH = 500


class ChangeRequestError(Exception):
    pass


# ============================================================
# MONTAR AS MUDANÇAS
# ============================================================

def _day(value):
    if isinstance(value, datetime):
        return value.astimezone(APP_TZ).date().isoformat()
    if isinstance(value, date):
        return value.isoformat()
    return value or None


def assignee_change(task, principal, ids):
    """Mudança de pessoas, ou None se for igual."""
    if principal == task["assigned_to"] and set(ids) == set(task["assignee_ids"]):
        return None

    return {
        "field": "assignees",
        "old": {"principal": task["assigned_to"], "ids": list(task["assignee_ids"])},
        "new": {"principal": principal, "ids": list(ids)},
    }


def _due_iso(value):
    if not value:
        return None
    return value.astimezone(APP_TZ).isoformat(timespec="minutes")


def due_change(task, due_date):
    """Mudança de prazo (tarefa sem board), ou None se for igual."""
    old, new = _due_iso(task.get("due_date")), _due_iso(due_date)

    if old == new:
        return None

    return {"field": "due_date", "old": old, "new": new}


def approver_change(task, requires, approver_id):
    old = {
        "requires": bool(task.get("requires_approval")),
        "approver_id": task.get("approver_id") if task.get("requires_approval") else None,
    }
    new = {
        "requires": bool(requires),
        "approver_id": approver_id if requires else None,
    }

    if old == new:
        return None

    return {"field": "approver", "old": old, "new": new}


def stage_changes(stages, changes, additions, removals, board_stages):
    """
    Transforma a edição de etapas do formulário (mesmo formato de
    flow_service.update_stages) na lista de mudanças, sem as que não
    mudam nada.
    """
    by_id = {stage["id"]: stage for stage in stages}
    names = {str(stage["id"]): stage["name"] for stage in board_stages}
    result = []

    for stage_id, change in changes.items():
        stage = by_id.get(stage_id)

        if not stage or stage.get("completed_at") or stage.get("kind") == "final":
            continue

        old, new = {}, {}
        responsible = change.get("responsible_id")
        day = _day(change.get("due_date"))

        if responsible and responsible != stage["responsible_id"]:
            old["responsible_id"] = stage["responsible_id"]
            new["responsible_id"] = responsible

        if day and day != _day(stage["due_date"]):
            old["due_date"] = _day(stage["due_date"])
            new["due_date"] = day

        if new:
            result.append({
                "field": "stage",
                "stage_id": stage_id,
                "stage_name": stage["name"],
                "old": old,
                "new": new,
            })

    for item in additions:
        result.append({
            "field": "stage_add",
            "board_stage_id": item["board_stage_id"],
            "stage_name": names.get(item["board_stage_id"], "etapa"),
            "new": {
                "responsible_id": item.get("responsible_id"),
                "due_date": _day(item.get("due_date")),
            },
        })

    for stage_id in removals:
        stage = by_id.get(stage_id)

        if stage:
            result.append({
                "field": "stage_remove",
                "stage_id": stage_id,
                "stage_name": stage["name"],
            })

    return result


# ============================================================
# TEXTO
# ============================================================

def _br_day(value):
    try:
        return date.fromisoformat(value).strftime("%d/%m/%Y")
    except (TypeError, ValueError):
        return "sem data"


def _br_due(value):
    try:
        return datetime.fromisoformat(value).astimezone(APP_TZ).strftime(
            "%d/%m/%Y %H:%M"
        )
    except (TypeError, ValueError):
        return "sem prazo"


def describe_change(change, names):
    """Uma linha de/para, para a tela, o aviso e o histórico."""
    def name(user_id):
        return names.get(str(user_id), "outro usuário") if user_id else "ninguém"

    field = change["field"]

    if field == "assignees":
        def people(value):
            ids = value.get("ids") or []
            return " e ".join(name(i) for i in ids) or "ninguém"

        return (
            f"responsáveis: de {people(change['old'])} "
            f"para {people(change['new'])}"
        )

    if field == "due_date":
        return (
            f"prazo: de {_br_due(change['old'])} para {_br_due(change['new'])}"
        )

    if field == "approver":
        old, new = change["old"], change["new"]

        if not new["requires"]:
            return "aprovação: deixar de exigir"
        if not old["requires"]:
            return f"aprovação: passar a exigir a de {name(new['approver_id'])}"
        return (
            f"aprovador: de {name(old['approver_id'])} "
            f"para {name(new['approver_id'])}"
        )

    if field == "stage":
        parts = []
        if "responsible_id" in change["new"]:
            parts.append(
                f"responsável de {name(change['old'].get('responsible_id'))} "
                f"para {name(change['new']['responsible_id'])}"
            )
        if "due_date" in change["new"]:
            parts.append(
                f"prazo de {_br_day(change['old'].get('due_date'))} "
                f"para {_br_day(change['new']['due_date'])}"
            )
        return f"etapa {change['stage_name']}: " + "; ".join(parts)

    if field == "stage_add":
        return (
            f"incluir a etapa {change['stage_name']} "
            f"({name(change['new'].get('responsible_id'))}, "
            f"{_br_day(change['new'].get('due_date'))})"
        )

    if field == "stage_remove":
        return f"tirar a etapa {change['stage_name']}"

    return "alteração"


def summary(changes, names):
    return "; ".join(describe_change(change, names) for change in changes)


def _user_names(cur):
    cur.execute("SELECT id, name FROM users")
    return {str(row["id"]): row["name"] for row in cur.fetchall()}


# ============================================================
# BANCO
# ============================================================

def _approver_for(cur, requester_id):
    """Supervisor ativo de quem pediu, ou None (admin/coordenador)."""
    cur.execute(
        """
        SELECT s.id
        FROM users u
        JOIN users s ON s.id = u.supervisor_id AND s.is_active
        WHERE u.id = %s AND s.id <> u.id
        """,
        (requester_id,),
    )
    row = cur.fetchone()
    return str(row["id"]) if row else None


def _fallback_deciders(cur):
    cur.execute(
        "SELECT id FROM users WHERE is_active AND role = ANY(%s)",
        (list(FALLBACK_DECIDER_ROLES),),
    )
    return [str(row["id"]) for row in cur.fetchall()]


def create(task, requester_id, changes, note=None):
    """
    Grava o pedido, registra no histórico e avisa quem decide.
    Retorna {"id", "approver_name"} (approver_name None = admins e
    coordenadores).
    """
    note = (note or "").strip()[:MAX_NOTE_LENGTH] or None

    with get_db_connection() as conn:
        with conn.cursor(row_factory=dict_row) as cur:
            approver_id = _approver_for(cur, requester_id)
            names = _user_names(cur)
            text = summary(changes, names)

            cur.execute(
                """
                INSERT INTO task_change_requests
                    (task_id, requested_by, approver_id, changes, note)
                VALUES (%s, %s, %s, %s, %s)
                RETURNING id
                """,
                (task["id"], requester_id, approver_id, Jsonb(changes), note),
            )
            request_id = str(cur.fetchone()["id"])

            cur.execute(
                """
                INSERT INTO task_events (task_id, actor_id, event_type,
                    new_value, change_request_id)
                VALUES (%s, %s, 'change_requested', %s, %s)
                """,
                (task["id"], requester_id, text, request_id),
            )

            deciders = [approver_id] if approver_id else _fallback_deciders(cur)

            for user_id in deciders:
                notify(cur, user_id, requester_id, "change_requested",
                       task["id"], text)

        conn.commit()

    return {
        "id": request_id,
        "approver_name": names.get(approver_id) if approver_id else None,
    }


_SELECT = """
    SELECT
        cr.*,
        requester.name AS requested_by_name,
        approver.name AS approver_name,
        decider.name AS decided_by_name,
        t.title AS task_title,
        c.name AS client_name
    FROM task_change_requests cr
    JOIN tasks t ON t.id = cr.task_id
    JOIN clients c ON c.id = t.client_id
    JOIN users requester ON requester.id = cr.requested_by
    LEFT JOIN users approver ON approver.id = cr.approver_id
    LEFT JOIN users decider ON decider.id = cr.decided_by
"""


def _serialize(row, names):
    changes = row["changes"] or []

    return {
        "id": str(row["id"]),
        "task_id": str(row["task_id"]),
        "task_title": row["task_title"],
        "client_name": row["client_name"],
        "requested_by": str(row["requested_by"]),
        "requested_by_name": row["requested_by_name"],
        "approver_id": str(row["approver_id"]) if row["approver_id"] else None,
        "approver_name": row["approver_name"],
        "status": row["status"],
        "changes": changes,
        "lines": [describe_change(change, names) for change in changes],
        "note": row["note"],
        "decided_by_name": row["decided_by_name"],
        "decided_at": to_local(row["decided_at"]),
        "decision_note": row["decision_note"],
        "created_at": to_local(row["created_at"]),
    }


def get(request_id):
    with get_db_connection() as conn:
        with conn.cursor(row_factory=dict_row) as cur:
            cur.execute(_SELECT + " WHERE cr.id = %s", (request_id,))
            row = cur.fetchone()
            names = _user_names(cur) if row else {}

    return _serialize(row, names) if row else None


def list_pending_for_task(task_id):
    with get_db_connection() as conn:
        with conn.cursor(row_factory=dict_row) as cur:
            cur.execute(
                _SELECT + " WHERE cr.task_id = %s AND cr.status = 'pending' "
                "ORDER BY cr.created_at",
                (task_id,),
            )
            rows = cur.fetchall()
            names = _user_names(cur) if rows else {}

    return [_serialize(row, names) for row in rows]


def list_pending_to_decide(user_id, role):
    """Pedidos que esta pessoa pode decidir (fila de Aprovações)."""
    with get_db_connection() as conn:
        with conn.cursor(row_factory=dict_row) as cur:
            cur.execute(
                _SELECT + """
                WHERE cr.status = 'pending'
                  AND cr.requested_by <> %(user)s
                  AND (cr.approver_id = %(user)s OR %(fallback)s)
                ORDER BY cr.created_at
                """,
                {"user": user_id, "fallback": role in FALLBACK_DECIDER_ROLES},
            )
            rows = cur.fetchall()
            names = _user_names(cur) if rows else {}

    return [_serialize(row, names) for row in rows]


def list_pending_by_requester(user_id):
    """Pedidos desta pessoa ainda sem decisão."""
    with get_db_connection() as conn:
        with conn.cursor(row_factory=dict_row) as cur:
            cur.execute(
                _SELECT + " WHERE cr.status = 'pending' "
                "AND cr.requested_by = %s ORDER BY cr.created_at",
                (user_id,),
            )
            rows = cur.fetchall()
            names = _user_names(cur) if rows else {}

    return [_serialize(row, names) for row in rows]


def with_permissions(requests, user_id, role):
    """Marca em cada pedido se esta pessoa decide ou pode retirar."""
    for request in requests:
        request["can_decide"] = can_decide(request, user_id, role)
        request["can_cancel"] = request["requested_by"] == str(user_id)

    return requests


def can_decide(request, user_id, role):
    return (
        request["status"] == "pending"
        and request["requested_by"] != str(user_id)
        and (
            request["approver_id"] == str(user_id)
            or role in FALLBACK_DECIDER_ROLES
        )
    )


def _claim(request_id, status, decider_id, note=None):
    """Marca a decisão se o pedido ainda estiver pendente."""
    with get_db_connection() as conn:
        with conn.cursor(row_factory=dict_row) as cur:
            cur.execute(
                """
                UPDATE task_change_requests
                SET status = %s, decided_by = %s, decided_at = now(),
                    decision_note = %s
                WHERE id = %s AND status = 'pending'
                RETURNING now() AS at
                """,
                (status, decider_id, note, request_id),
            )
            row = cur.fetchone()
        conn.commit()

    return row["at"] if row else None


def _unclaim(request_id):
    with get_db_connection() as conn:
        conn.execute(
            """
            UPDATE task_change_requests
            SET status = 'pending', decided_by = NULL, decided_at = NULL,
                decision_note = NULL
            WHERE id = %s
            """,
            (request_id,),
        )
        conn.commit()


def _apply(request):
    """Aplica as mudanças em nome de quem pediu."""
    actor = request["requested_by"]
    task = get_task(request["task_id"])

    if not task:
        raise ChangeRequestError("A tarefa não existe mais.")

    stage_edits, additions, removals = {}, [], []

    for change in request["changes"]:
        field = change["field"]

        if field == "assignees":
            change_task_assignees(
                task, change["new"]["ids"], actor,
                principal=change["new"]["principal"],
            )
            task = get_task(task["id"])
        elif field == "due_date":
            change_task_due(
                task, datetime.fromisoformat(change["new"]), actor
            )
            task = get_task(task["id"])
        elif field == "approver":
            change_task_approver(
                task, change["new"]["requires"], change["new"]["approver_id"],
                actor,
            )
            task = get_task(task["id"])
        elif field == "stage":
            stage_edits[change["stage_id"]] = dict(change["new"])
        elif field == "stage_add":
            additions.append({
                "board_stage_id": change["board_stage_id"],
                **change["new"],
            })
        elif field == "stage_remove":
            removals.append(change["stage_id"])

    if stage_edits or additions or removals:
        try:
            fs.update_stages(task, stage_edits, additions, removals, actor)
        except fs.StageError as exc:
            raise ChangeRequestError(str(exc)) from exc


def approve(request, decider_id):
    """
    Aplica o pedido e marca como aprovado. Os registros do histórico
    gerados ganham "aprovado por". Retorna o erro, ou None.
    """
    started = _claim(request["id"], "approved", decider_id)

    if started is None:
        return "Este pedido já foi decidido."

    try:
        _apply(request)
    except ChangeRequestError as exc:
        _unclaim(request["id"])
        return f"Não foi possível aplicar: {exc}"

    with get_db_connection() as conn:
        with conn.cursor(row_factory=dict_row) as cur:
            cur.execute(
                """
                UPDATE task_events
                SET approved_by = %s, change_request_id = %s
                WHERE task_id = %s AND actor_id = %s
                  AND created_at >= %s
                  AND change_request_id IS NULL
                """,
                (
                    decider_id, request["id"], request["task_id"],
                    request["requested_by"], started,
                ),
            )
            _close_notices(cur, request["task_id"])
            notify(cur, request["requested_by"], decider_id, "change_approved",
                   request["task_id"], "; ".join(request["lines"]))
        conn.commit()

    return None


def reject(request, decider_id, note=None):
    note = (note or "").strip()[:MAX_NOTE_LENGTH] or None

    if _claim(request["id"], "rejected", decider_id, note) is None:
        return "Este pedido já foi decidido."

    with get_db_connection() as conn:
        with conn.cursor(row_factory=dict_row) as cur:
            cur.execute(
                """
                INSERT INTO task_events (task_id, actor_id, event_type,
                    old_value, new_value, change_request_id)
                VALUES (%s, %s, 'change_rejected', %s, %s, %s)
                """,
                (
                    request["task_id"], decider_id, note,
                    "; ".join(request["lines"]), request["id"],
                ),
            )
            _close_notices(cur, request["task_id"])
            detail = "; ".join(request["lines"]) + (f" (motivo: {note})" if note else "")
            notify(cur, request["requested_by"], decider_id, "change_rejected",
                   request["task_id"], detail)
        conn.commit()

    return None


def cancel(request, user_id):
    """Quem pediu retira o pedido."""
    if request["requested_by"] != str(user_id):
        return "Só quem pediu pode retirar o pedido."

    if _claim(request["id"], "cancelled", user_id) is None:
        return "Este pedido já foi decidido."

    with get_db_connection() as conn:
        with conn.cursor(row_factory=dict_row) as cur:
            _close_notices(cur, request["task_id"])
        conn.commit()

    return None


def _close_notices(cur, task_id):
    """Sem pedido pendente na tarefa, o aviso some da caixa de quem decide."""
    cur.execute(
        "SELECT 1 FROM task_change_requests WHERE task_id = %s "
        "AND status = 'pending' LIMIT 1",
        (task_id,),
    )

    if not cur.fetchone():
        mark_task_read(cur, task_id, "change_requested")
