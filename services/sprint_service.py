"""
Dashboard de sprint: por período, board e responsável.

"Sprint" é um período de datas (semana, duas semanas, mês ou datas
livres), sem cadastro de sprints. Tarefas canceladas não contam em nada.

Definições (as datas são dias de Brasília):
  criadas          criadas no período
  planejadas       data planejada de entrega (fixa, da criação) no período
  % finalizado     planejadas que já foram finalizadas ÷ planejadas
  finalizadas      finalizadas no período (pela data realizada)
  no prazo         finalizadas até a data planejada (a hora não conta);
                   atrasadas, depois dela. Sem data planejada não entra
                   na conta.
  surgiram         criadas no período marcadas "Surgiu na semana"
  etapas           etapas concluídas no período, agrupadas pelo nome da
                   etapa no mesmo template: % atrasadas, atraso médio
                   (dias corridos sobre a data planejada, contando 0 para
                   as no prazo) e devoluções; mais as etapas atuais que
                   já passaram da data planejada.

Responsável: a pessoa tem alguma etapa da tarefa (ou está na tarefa).
Nas etapas, o responsável da própria etapa.

As contas ficam em summarize(), sem banco (testes).
"""

from datetime import datetime, timedelta

from psycopg.rows import dict_row

from services.settings_service import use_connection
from services.task_dates import late_days
from services.task_metrics_service import resolve_period, week_bounds
from services.task_service import APP_TZ
from services.task_timer_service import TRACKED_SECONDS_SQL

SPRINT_PERIODS = {
    "this_week": "Esta semana",
    "last_week": "Semana passada",
    "two_weeks": "Últimas 2 semanas",
    "this_month": "Este mês",
    "last_month": "Mês passado",
    "custom": "Personalizado",
}

PENDING_LIMIT = 50


def resolve_sprint_period(key, since, until, now):
    """Como resolve_period do Painel, mais "Últimas 2 semanas"."""
    if key != "two_weeks":
        period = resolve_period(key, since, until, now)
    else:
        start, end = week_bounds(now)
        start -= timedelta(days=7)
        last_day = end - timedelta(days=1)
        period = {
            "key": key,
            "start": start,
            "end": end,
            "since": start.strftime("%Y-%m-%d"),
            "until": last_day.strftime("%Y-%m-%d"),
            "display": (
                f"{start.strftime('%d/%m')} a {last_day.strftime('%d/%m/%Y')}"
            ),
        }

    period["label"] = SPRINT_PERIODS[period["key"]]
    period["since_date"] = period["start"].date()
    period["until_date"] = (period["end"] - timedelta(days=1)).date()

    return period


def pct(part, total):
    return round(part * 100 / total, 1) if total else None


# ============================================================
# CONTAS (sem banco)
# ============================================================

def _in(day, since, until):
    return day is not None and since <= day <= until


def _on_time(task):
    return task["completed_on"] is not None and task["completed_on"] <= task["planned"]


def _task_numbers(tasks, since, until):
    created = [t for t in tasks if _in(t["created_on"], since, until)]
    planned = [t for t in tasks if _in(t["planned"], since, until)]
    planned_done = [t for t in planned if t["status"] == "completed"]
    # Ticket #13: ocorrência recorrente não realizada. Continua entre as
    # planejadas (não foi feita), mas é contada à parte e sai das pendentes.
    planned_not_done = [t for t in planned if t["status"] == "not_done"]
    finalized = [
        t for t in tasks
        if t["status"] == "completed" and _in(t["completed_on"], since, until)
    ]
    measured = [t for t in finalized if t["planned"]]
    on_time = [t for t in measured if _on_time(t)]

    return {
        "created": len(created),
        "unplanned": sum(1 for t in created if t["planning"] == "unplanned"),
        "planned": len(planned),
        "planned_done": len(planned_done),
        "planned_done_on_time": sum(1 for t in planned_done if _on_time(t)),
        "done_pct": pct(len(planned_done), len(planned)),
        "planned_not_done": len(planned_not_done),
        "finalized": len(finalized),
        "measured": len(measured),
        "on_time": len(on_time),
        "late": len(measured) - len(on_time),
        "without_plan": len(finalized) - len(measured),
        "on_time_pct": pct(len(on_time), len(measured)),
        # Ticket #9: horas das planejadas, estimadas x realizadas (timer).
        "hours_estimated": round(sum(
            float(t.get("estimated_hours") or 0) for t in planned
        ), 2),
        "hours_tracked": round(sum(
            int(t.get("tracked_seconds") or 0) for t in planned
        ) / 3600, 2),
        "_planned": planned,
    }


def _stage_groups(stages, since, until, today):
    groups = {}

    for stage in stages:
        done_in_period = _in(stage["completed_on"], since, until)
        open_late = (
            stage["completed_on"] is None
            and stage["is_current"]
            and stage["planned_date"] is not None
            and stage["planned_date"] < today
        )

        if not done_in_period and not open_late:
            continue

        key = (str(stage["group_key"]), stage["name"])
        group = groups.setdefault(key, {
            "name": stage["name"],
            "boards": set(),
            "completed": 0,
            "late": 0,
            "late_days": 0,
            "returns": 0,
            "open_late": 0,
        })
        group["boards"].add(stage["board_name"])

        if open_late:
            group["open_late"] += 1
            continue

        group["returns"] += stage["return_count"] or 0

        if stage["planned_date"] is None:
            continue

        group["completed"] += 1
        days = late_days(stage["planned_date"], stage["completed_on"])

        if days:
            group["late"] += 1
            group["late_days"] += days

    result = []

    for group in groups.values():
        group["boards"] = ", ".join(sorted(b for b in group["boards"] if b))
        group["late_pct"] = pct(group["late"], group["completed"])
        group["avg_delay"] = (
            round(group["late_days"] / group["completed"], 1)
            if group["completed"] else None
        )
        result.append(group)

    result.sort(key=lambda g: (
        -(g["late_pct"] or 0), -(g["avg_delay"] or 0), -g["open_late"],
        g["name"],
    ))

    return result


def summarize(tasks, stages, since, until, today, person=None, users=None):
    """
    tasks: dicts com id, title, status, planning, created_on, planned,
           completed_on, people (ids), client_name, board_name,
           stage_name, current_name.
    stages: dicts com responsible_id, planned_date, completed_on,
            return_count, name, board_name, group_key, is_current.
    """
    tasks = [t for t in tasks if t["status"] != "cancelled"]

    if person:
        tasks = [t for t in tasks if person in t["people"]]
        stages = [s for s in stages if s["responsible_id"] == person]

    numbers = _task_numbers(tasks, since, until)
    planned = numbers.pop("_planned")

    pending = sorted(
        (t for t in planned if t["status"] not in ("completed", "not_done")),
        key=lambda t: (t["planned"], t["title"].lower()),
    )

    people = []

    if not person:
        names = {str(u["id"]): u["name"] for u in (users or [])}
        ids = sorted(
            {p for t in tasks for p in t["people"] if p in names},
            key=lambda p: names[p].lower(),
        )

        for person_id in ids:
            mine = [t for t in tasks if person_id in t["people"]]
            row = _task_numbers(mine, since, until)
            row.pop("_planned")

            if row["planned"] or row["finalized"] or row["created"]:
                people.append({"id": person_id, "name": names[person_id], **row})

    return {
        "kpis": numbers,
        "stages": _stage_groups(stages, since, until, today),
        "pending": [
            {**t, "late_days": late_days(t["planned"], today)}
            for t in pending[:PENDING_LIMIT]
        ],
        "pending_total": len(pending),
        "people": people,
    }


# ============================================================
# BANCO
# ============================================================

_LOCAL = "AT TIME ZONE 'America/Sao_Paulo'"

_TASKS_SQL = f"""
    SELECT
        t.id::text AS id,
        t.title,
        t.status,
        t.planning,
        (t.created_at {_LOCAL})::date AS created_on,
        t.planned_due_date AS planned,
        (t.completed_at {_LOCAL})::date AS completed_on,
        c.name AS client_name,
        b.name AS board_name,
        bs.name AS stage_name,
        owner.name AS current_name,
        t.estimated_hours,
        {TRACKED_SECONDS_SQL} AS tracked_seconds,
        ARRAY(
            SELECT ts.responsible_id::text FROM task_stages ts
            WHERE ts.task_id = t.id AND ts.responsible_id IS NOT NULL
            UNION
            SELECT ta.user_id::text FROM task_assignees ta
            WHERE ta.task_id = t.id
        ) AS people
    FROM tasks t
    JOIN clients c ON c.id = t.client_id
    LEFT JOIN boards b ON b.id = t.board_id
    LEFT JOIN task_stages cs ON cs.id = t.current_stage_id
    LEFT JOIN board_stages bs ON bs.id = cs.board_stage_id
    LEFT JOIN users owner ON owner.id = t.assigned_to
    WHERE t.status <> 'cancelled'
      AND (%(board)s::uuid IS NULL OR t.board_id = %(board)s::uuid)
      AND (
            (t.created_at {_LOCAL})::date BETWEEN %(since)s AND %(until)s
         OR t.planned_due_date BETWEEN %(since)s AND %(until)s
         OR (t.completed_at {_LOCAL})::date BETWEEN %(since)s AND %(until)s
      )
"""

_STAGES_SQL = f"""
    SELECT
        ts.responsible_id::text AS responsible_id,
        ts.planned_date,
        (ts.completed_at {_LOCAL})::date AS completed_on,
        ts.return_count,
        bs.name,
        b.name AS board_name,
        COALESCE(b.template_id, b.id)::text AS group_key,
        (t.current_stage_id = ts.id) AS is_current
    FROM task_stages ts
    JOIN board_stages bs ON bs.id = ts.board_stage_id
    JOIN boards b ON b.id = bs.board_id
    JOIN tasks t ON t.id = ts.task_id
    WHERE bs.kind <> 'final'
      AND t.status <> 'cancelled'
      AND (%(board)s::uuid IS NULL OR b.id = %(board)s::uuid)
      AND (
            (ts.completed_at {_LOCAL})::date BETWEEN %(since)s AND %(until)s
         OR (ts.completed_at IS NULL AND t.current_stage_id = ts.id
             AND ts.planned_date < %(today)s)
      )
"""


def get_sprint(period, board_id=None, person_id=None, users=None, conn=None):
    """Tudo o que a dashboard de sprint mostra, em uma conexão."""
    today = datetime.now(APP_TZ).date()
    params = {
        "board": board_id,
        "since": period["since_date"],
        "until": period["until_date"],
        "today": today,
    }

    with use_connection(conn) as active_conn:
        with active_conn.cursor(row_factory=dict_row) as cur:
            cur.execute(_TASKS_SQL, params)
            tasks = cur.fetchall()
            cur.execute(_STAGES_SQL, params)
            stages = cur.fetchall()

    return summarize(
        tasks, stages, period["since_date"], period["until_date"], today,
        person=person_id, users=users,
    )
