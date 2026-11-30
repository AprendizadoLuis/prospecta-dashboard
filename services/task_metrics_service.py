"""
Métricas de gestão das tarefas: carga e ocupação dos gestores,
% no prazo e flags dos clientes.

Este é o único lugar onde essas regras existem. As telas apenas exibem
o que sai daqui.

Definições:
  - Gestor de uma TAREFA  = quem executa (task_assignees). Uma tarefa
                            pode ter várias pessoas: cada uma conta a
                            tarefa e a estimativa inteira.
  - Gestor de um CLIENTE  = o responsável (clients.responsible_user_id).
  - Carga da semana       = horas estimadas das tarefas abertas com prazo
                            até o fim da semana atual (inclui as atrasadas,
                            que continuam sendo trabalho a fazer).
  - Ocupação              = carga da semana / capacidade semanal.
  - Atividade do gestor   = último registro dele no histórico das tarefas
                            (criou, comentou, mudou status, responsável
                            ou prazo).

O período escolhido no painel vale para as métricas de entrega
(concluídas, % no prazo, tempo médio). A carga é sempre a da semana atual.
"""

from datetime import date, datetime, timedelta

from psycopg.rows import dict_row

from services.settings_service import use_connection
from services.task_service import (
    APP_TZ,
    OPEN_STATUSES,
    TASK_PRIORITIES,
    TASK_STATUS_LABELS,
    TASK_TYPES,
    describe_due,
    format_hours,
    plural,
    to_local,
)

PERIODS = {
    "this_week": "Esta semana",
    "last_week": "Semana passada",
    "this_month": "Este mês",
    "last_month": "Mês passado",
    "custom": "Personalizado",
}

FLAGS = {
    "red": "Red flag",
    "yellow": "Yellow flag",
    "green": "Green flag",
}

LOAD_LEVELS = {
    "idle": "Ocioso",
    "healthy": "Saudável",
    "limit": "No limite",
    "overloaded": "Sobrecarregado",
}

WEEKS_IN_TREND = 8

DELIVERY_HISTORY_LIMIT = 30

WEEKDAY_LABELS = ("Seg", "Ter", "Qua", "Qui", "Sex", "Sáb", "Dom")


# ============================================================
# DATAS
# ============================================================

def start_of_day(value):
    return value.astimezone(APP_TZ).replace(
        hour=0, minute=0, second=0, microsecond=0
    )


def week_bounds(now):
    """Segunda 00h até a segunda seguinte 00h (fim exclusivo)."""
    start = start_of_day(now)
    start -= timedelta(days=start.weekday())

    return start, start + timedelta(days=7)


def _month_start(value):
    return start_of_day(value).replace(day=1)


def _next_month(value):
    return (value + timedelta(days=32)).replace(day=1)


def _parse_date(value):
    try:
        return date.fromisoformat(str(value))
    except (ValueError, TypeError):
        return None


def resolve_period(key, since, until, now):
    """
    Transforma o filtro de período em um intervalo [start, end).

    Um período personalizado inválido cai em "Esta semana".
    """
    week_start, week_end = week_bounds(now)

    start, end = week_start, week_end

    if key == "last_week":
        start, end = week_start - timedelta(days=7), week_start

    elif key == "this_month":
        start = _month_start(now)
        end = _next_month(start)

    elif key == "last_month":
        end = _month_start(now)
        start = _month_start(end - timedelta(days=1))

    elif key == "custom":
        since_date = _parse_date(since)
        until_date = _parse_date(until)

        if since_date and until_date and since_date <= until_date:
            start = datetime.combine(
                since_date, datetime.min.time(), tzinfo=APP_TZ
            )
            end = datetime.combine(
                until_date, datetime.min.time(), tzinfo=APP_TZ
            ) + timedelta(days=1)
        else:
            key = "this_week"

    else:
        key = "this_week"

    last_day = end - timedelta(days=1)

    return {
        "key": key,
        "label": PERIODS[key],
        "start": start,
        "end": end,
        "since": start.strftime("%Y-%m-%d"),
        "until": last_day.strftime("%Y-%m-%d"),
        "display": (
            f"{start.strftime('%d/%m')} a {last_day.strftime('%d/%m/%Y')}"
        ),
    }


def days_since(value, now):
    """Dias corridos (no calendário de Brasília) desde `value`."""
    if not value:
        return None

    return (
        now.astimezone(APP_TZ).date() - value.astimezone(APP_TZ).date()
    ).days


# ============================================================
# REGRAS (funções puras)
# ============================================================

def occupancy_pct(week_hours, capacity_hours):
    """Ocupação em %. None quando o gestor não tem capacidade definida."""
    if not capacity_hours:
        return None

    return float(week_hours) / float(capacity_hours) * 100


def classify_load(occupancy, settings):
    """Selo de carga a partir da ocupação (%)."""
    if occupancy is None:
        return None

    if occupancy < settings["load_idle_below"]:
        return "idle"

    if occupancy <= settings["load_healthy_until"]:
        return "healthy"

    if occupancy <= settings["load_limit_until"]:
        return "limit"

    return "overloaded"


def is_truly_idle(load_level, last_activity_at, settings, now):
    """
    Ocupação baixa E nenhuma atividade nos últimos X dias.

    Ocupação baixa sozinha não basta: pode ser só falta de estimativa.
    """
    if load_level != "idle":
        return False

    if not last_activity_at:
        return True

    return last_activity_at < now - timedelta(days=settings["idle_days"])


def classify_client_flag(stats, settings, now):
    """
    Flag do cliente e os motivos, em texto.

    Retorna (flag, [motivos]). Os motivos são os do nível vencedor.
    """
    red = []
    yellow = []

    overdue = stats["overdue_tasks"]
    long_overdue = stats["long_overdue_tasks"]
    overdue_days = settings["flag_red_overdue_days"]

    # ---------------- RED ----------------

    if long_overdue:
        red.append(
            f"{plural(long_overdue, 'tarefa atrasada', 'tarefas atrasadas')} "
            f"há mais de {plural(overdue_days, 'dia', 'dias')}"
        )

    if overdue >= settings["flag_red_overdue_count"] and overdue > long_overdue:
        red.append(plural(overdue, "tarefa atrasada", "tarefas atrasadas"))

    if stats["urgent_overdue_tasks"]:
        red.append("Tarefa urgente atrasada")

    no_delivery_days = settings["flag_red_no_delivery_days"]
    last_completed = stats["last_completed_at"]

    if not last_completed:
        red.append("Nenhuma tarefa concluída até hoje")

    elif last_completed < now - timedelta(days=no_delivery_days):
        red.append(
            f"Nenhuma tarefa concluída nos últimos {no_delivery_days} dias"
        )

    if red:
        return "red", red

    # ---------------- YELLOW ----------------

    if overdue:
        yellow.append(
            f"{plural(overdue, 'tarefa atrasada', 'tarefas atrasadas')} "
            f"há até {plural(overdue_days, 'dia', 'dias')}"
        )

    waiting_days = days_since(stats["waiting_since"], now)

    if (
        stats["waiting_since"]
        and stats["waiting_since"]
        < now - timedelta(days=settings["flag_yellow_waiting_days"])
    ):
        yellow.append(
            f"Tarefa aguardando cliente há {plural(waiting_days, 'dia', 'dias')}"
        )

    no_activity_days = settings["flag_yellow_no_activity_days"]
    last_activity = stats["last_activity_at"]

    if not last_activity:
        yellow.append("Sem nenhuma atividade registrada")

    elif last_activity < now - timedelta(days=no_activity_days):
        yellow.append(
            f"Sem atividade há {plural(days_since(last_activity, now), 'dia', 'dias')}"
        )

    if stats["important_due_today"]:
        yellow.append("Tarefa de prioridade alta ou urgente vencendo hoje")

    if yellow:
        return "yellow", yellow

    return "green", []


# ============================================================
# FILTROS
# ============================================================

def _task_where(filters, client_ids=None, ignore_status=False):
    """
    Monta o WHERE das tarefas a partir dos filtros do painel. As
    consultas que usam este WHERE contam por pessoa: trazem as tarefas
    com `JOIN task_assignees ta` (uma linha para cada pessoa).

    client_ids, quando informado, restringe as tarefas a esses clientes
    (já considerando o filtro de cliente e o de flag).
    """
    clauses = ["t.status <> 'cancelled'"]
    params = {}

    if filters.get("gestores"):
        clauses.append("ta.user_id = ANY(%(f_gestores)s::uuid[])")
        params["f_gestores"] = list(filters["gestores"])

    if client_ids is not None:
        clauses.append("t.client_id = ANY(%(f_clients)s::uuid[])")
        params["f_clients"] = list(client_ids)

    if filters.get("task_type"):
        clauses.append("t.task_type = %(f_task_type)s")
        params["f_task_type"] = filters["task_type"]

    if filters.get("priority"):
        clauses.append("t.priority = %(f_priority)s")
        params["f_priority"] = filters["priority"]

    if filters.get("status") and not ignore_status:
        clauses.append("t.status = %(f_status)s")
        params["f_status"] = filters["status"]

    return " AND ".join(clauses), params


# ============================================================
# SAÚDE DOS CLIENTES (FLAGS)
# ============================================================

_CLIENT_HEALTH_SQL = """
    WITH task_agg AS (
        SELECT
            t.client_id,
            COUNT(*) FILTER (
                WHERE t.status = ANY(%(open)s)
            ) AS open_tasks,
            COUNT(*) FILTER (
                WHERE t.status = ANY(%(open)s)
                  AND t.due_date < %(now)s
            ) AS overdue_tasks,
            COUNT(*) FILTER (
                WHERE t.status = ANY(%(open)s)
                  AND t.due_date < %(long_overdue_before)s
            ) AS long_overdue_tasks,
            COUNT(*) FILTER (
                WHERE t.status = ANY(%(open)s)
                  AND t.due_date < %(now)s
                  AND t.priority = 'urgent'
            ) AS urgent_overdue_tasks,
            COUNT(*) FILTER (
                WHERE t.status = ANY(%(open)s)
                  AND t.priority IN ('high', 'urgent')
                  AND t.due_date >= %(today_start)s
                  AND t.due_date < %(today_end)s
            ) AS important_due_today,
            MIN(t.due_date) FILTER (
                WHERE t.status = ANY(%(open)s)
                  AND t.due_date >= %(now)s
            ) AS next_due_date,
            MAX(t.completed_at) FILTER (
                WHERE t.status = 'completed'
            ) AS last_completed_at
        FROM tasks t
        WHERE t.status <> 'cancelled'
        GROUP BY t.client_id
    ),
    waiting AS (
        SELECT
            t.client_id,
            MIN(COALESCE(w.entered_at, t.updated_at)) AS waiting_since
        FROM tasks t
        LEFT JOIN LATERAL (
            SELECT MAX(e.created_at) AS entered_at
            FROM task_events e
            WHERE e.task_id = t.id
              AND e.event_type = 'status'
              AND e.new_value = 'waiting_client'
        ) w ON TRUE
        WHERE t.status = 'waiting_client'
        GROUP BY t.client_id
    ),
    activity AS (
        -- Mudanças registradas e comentários contam como atividade.
        SELECT
            t.client_id,
            MAX(x.created_at) AS last_activity_at
        FROM (
            SELECT task_id, created_at FROM task_events
            UNION ALL
            SELECT task_id, created_at FROM task_comments
        ) x
        JOIN tasks t ON t.id = x.task_id
        GROUP BY t.client_id
    )
    SELECT
        c.id,
        c.name,
        c.avatar_url,
        c.responsible_user_id,
        u.name AS responsible_name,
        COALESCE(a.open_tasks, 0) AS open_tasks,
        COALESCE(a.overdue_tasks, 0) AS overdue_tasks,
        COALESCE(a.long_overdue_tasks, 0) AS long_overdue_tasks,
        COALESCE(a.urgent_overdue_tasks, 0) AS urgent_overdue_tasks,
        COALESCE(a.important_due_today, 0) AS important_due_today,
        a.next_due_date,
        a.last_completed_at,
        w.waiting_since,
        act.last_activity_at
    FROM clients c
    LEFT JOIN users u ON u.id = c.responsible_user_id
    LEFT JOIN task_agg a ON a.client_id = c.id
    LEFT JOIN waiting w ON w.client_id = c.id
    LEFT JOIN activity act ON act.client_id = c.id
    WHERE c.status = 'active'
    ORDER BY c.name
"""


def list_client_health(settings, now, conn=None):
    """Todos os clientes ativos com os números e a flag de cada um."""
    today_start = start_of_day(now)

    params = {
        "open": list(OPEN_STATUSES),
        "now": now,
        "long_overdue_before": now - timedelta(
            days=settings["flag_red_overdue_days"]
        ),
        "today_start": today_start,
        "today_end": today_start + timedelta(days=1),
    }

    with use_connection(conn) as active_conn:
        with active_conn.cursor(row_factory=dict_row) as cur:
            cur.execute(_CLIENT_HEALTH_SQL, params)
            rows = cur.fetchall()

    clients = []

    for row in rows:
        flag, reasons = classify_client_flag(row, settings, now)

        clients.append({
            "id": str(row["id"]),
            "name": row["name"],
            "avatar_url": row["avatar_url"],
            "responsible_user_id": (
                str(row["responsible_user_id"])
                if row["responsible_user_id"]
                else None
            ),
            "responsible_name": row["responsible_name"],
            "open_tasks": row["open_tasks"],
            "overdue_tasks": row["overdue_tasks"],
            "next_due_date": to_local(row["next_due_date"]),
            "last_completed_at": to_local(row["last_completed_at"]),
            "flag": flag,
            "flag_label": FLAGS[flag],
            "flag_reasons": reasons,
        })

    return clients


def _filter_clients(clients, filters):
    """Aplica os filtros de cliente, gestor responsável e flag."""
    selected_clients = set(filters.get("clients") or [])
    selected_gestores = set(filters.get("gestores") or [])
    flag = filters.get("flag")

    result = []

    for client in clients:
        if selected_clients and client["id"] not in selected_clients:
            continue

        if (
            selected_gestores
            and client["responsible_user_id"] not in selected_gestores
        ):
            continue

        if flag and client["flag"] != flag:
            continue

        result.append(client)

    return result


def _task_client_ids(clients, filters):
    """
    Clientes aos quais as tarefas ficam restritas, ou None (sem restrição).

    O filtro de flag restringe as tarefas aos clientes com aquela flag.
    """
    selected = filters.get("clients")
    flag = filters.get("flag")

    if not selected and not flag:
        return None

    allowed = set(selected) if selected else None

    if flag:
        flagged = {
            client["id"] for client in clients if client["flag"] == flag
        }
        allowed = flagged if allowed is None else allowed & flagged

    return sorted(allowed)


# ============================================================
# GESTORES
# ============================================================

def _gestor_rows(filters, client_ids, period, now, conn):
    where, params = _task_where(filters, client_ids)

    _, week_end = week_bounds(now)

    params.update({
        "open": list(OPEN_STATUSES),
        "now": now,
        "week_end": week_end,
        "period_start": period["start"],
        "period_end": period["end"],
    })

    query = f"""
        WITH ranked_users AS (
            SELECT
                u.*,
                ROW_NUMBER() OVER (ORDER BY u.created_at, u.id) - 1
                    AS color_slot
            FROM users u
            WHERE u.is_active = TRUE
        ),
        task_agg AS (
            SELECT
                ta.user_id AS assigned_to,
                COUNT(*) FILTER (
                    WHERE t.status = ANY(%(open)s)
                ) AS open_tasks,
                COUNT(*) FILTER (
                    WHERE t.status = ANY(%(open)s)
                      AND t.due_date < %(now)s
                ) AS overdue_tasks,
                COUNT(*) FILTER (
                    WHERE t.status = ANY(%(open)s)
                      AND t.estimated_hours IS NULL
                ) AS open_without_estimate,
                COALESCE(SUM(t.estimated_hours) FILTER (
                    WHERE t.status = ANY(%(open)s)
                      AND t.due_date < %(week_end)s
                ), 0) AS week_hours,
                COUNT(*) FILTER (
                    WHERE t.status = 'completed'
                      AND t.completed_at >= %(period_start)s
                      AND t.completed_at < %(period_end)s
                ) AS completed_tasks,
                COUNT(*) FILTER (
                    WHERE t.status = 'not_done'
                      AND t.not_done_at >= %(period_start)s
                      AND t.not_done_at < %(period_end)s
                ) AS not_done_tasks,
                COUNT(*) FILTER (
                    WHERE t.status = 'completed'
                      AND t.completed_at >= %(period_start)s
                      AND t.completed_at < %(period_end)s
                      AND t.due_date IS NOT NULL
                ) AS completed_with_due,
                COUNT(*) FILTER (
                    WHERE t.status = 'completed'
                      AND t.completed_at >= %(period_start)s
                      AND t.completed_at < %(period_end)s
                      AND t.completed_at <= t.due_date
                ) AS completed_on_time,
                AVG(
                    EXTRACT(EPOCH FROM (t.completed_at - t.created_at))
                ) FILTER (
                    WHERE t.status = 'completed'
                      AND t.completed_at >= %(period_start)s
                      AND t.completed_at < %(period_end)s
                ) AS avg_completion_seconds
            FROM tasks t
            JOIN task_assignees ta ON ta.task_id = t.id
            WHERE {where}
            GROUP BY ta.user_id
        ),
        activity AS (
            -- Mudanças registradas e comentários contam como atividade.
            SELECT
                x.actor_id,
                MAX(x.created_at) AS last_activity_at
            FROM (
                SELECT actor_id, created_at FROM task_events
                UNION ALL
                SELECT author_id, created_at FROM task_comments
            ) x
            GROUP BY x.actor_id
        )
        SELECT
            u.id,
            u.name,
            u.avatar_url,
            u.weekly_capacity_hours,
            u.color_slot,
            COALESCE(a.open_tasks, 0) AS open_tasks,
            COALESCE(a.overdue_tasks, 0) AS overdue_tasks,
            COALESCE(a.open_without_estimate, 0) AS open_without_estimate,
            COALESCE(a.week_hours, 0) AS week_hours,
            COALESCE(a.completed_tasks, 0) AS completed_tasks,
            COALESCE(a.not_done_tasks, 0) AS not_done_tasks,
            COALESCE(a.completed_with_due, 0) AS completed_with_due,
            COALESCE(a.completed_on_time, 0) AS completed_on_time,
            a.avg_completion_seconds,
            act.last_activity_at,
            EXISTS (
                SELECT 1 FROM task_assignees x WHERE x.user_id = u.id
            ) AS has_tasks
        FROM ranked_users u
        LEFT JOIN task_agg a ON a.assigned_to = u.id
        LEFT JOIN activity act ON act.actor_id = u.id
        ORDER BY u.name
    """

    with conn.cursor(row_factory=dict_row) as cur:
        cur.execute(query, params)

        return cur.fetchall()


def _pct(part, total):
    if not total:
        return None

    return part / total * 100


def _build_gestor(row, clients, settings, now):
    """Junta os números do banco com as regras de carga e as flags."""
    gestor_id = str(row["id"])

    own_clients = [
        client for client in clients
        if client["responsible_user_id"] == gestor_id
    ]

    capacity = float(row["weekly_capacity_hours"])
    week_hours = float(row["week_hours"])
    occupancy = occupancy_pct(week_hours, capacity)
    load_level = classify_load(occupancy, settings)
    last_activity = to_local(row["last_activity_at"])

    avg_seconds = row["avg_completion_seconds"]

    return {
        "id": gestor_id,
        "name": row["name"],
        "avatar_url": row["avatar_url"],
        "color_slot": row["color_slot"],
        "active_clients": len(own_clients),
        "open_tasks": row["open_tasks"],
        "overdue_tasks": row["overdue_tasks"],
        "completed_tasks": row["completed_tasks"],
        "not_done_tasks": row.get("not_done_tasks", 0),
        "completed_with_due": row["completed_with_due"],
        "completed_on_time": row["completed_on_time"],
        "on_time_pct": _pct(
            row["completed_on_time"], row["completed_with_due"]
        ),
        "avg_completion_days": (
            float(avg_seconds) / 86400 if avg_seconds is not None else None
        ),
        "week_hours": week_hours,
        "capacity_hours": capacity,
        "occupancy_pct": occupancy,
        "idle_hours": max(capacity - week_hours, 0),
        "load_level": load_level,
        "load_label": LOAD_LEVELS.get(load_level, "Sem capacidade"),
        "truly_idle": is_truly_idle(load_level, last_activity, settings, now),
        "last_activity_at": last_activity,
        "days_since_activity": days_since(last_activity, now),
        "open_without_estimate": row["open_without_estimate"],
        "without_estimate_pct": _pct(
            row["open_without_estimate"], row["open_tasks"]
        ),
        "flags": {
            flag: sum(1 for client in own_clients if client["flag"] == flag)
            for flag in FLAGS
        },
        "has_tasks": row["has_tasks"],
    }


def _team_kpis(gestores, clients):
    open_tasks = sum(g["open_tasks"] for g in gestores)
    capacity = sum(g["capacity_hours"] for g in gestores)
    week_hours = sum(g["week_hours"] for g in gestores)

    return {
        "open_tasks": open_tasks,
        "overdue_tasks": sum(g["overdue_tasks"] for g in gestores),
        "completed_tasks": sum(g["completed_tasks"] for g in gestores),
        "not_done_tasks": sum(g.get("not_done_tasks", 0) for g in gestores),
        "on_time_pct": _pct(
            sum(g["completed_on_time"] for g in gestores),
            sum(g["completed_with_due"] for g in gestores),
        ),
        "occupancy_pct": occupancy_pct(week_hours, capacity),
        "week_hours": week_hours,
        "capacity_hours": capacity,
        "red_clients": sum(1 for c in clients if c["flag"] == "red"),
        "total_clients": len(clients),
        "without_estimate_pct": _pct(
            sum(g["open_without_estimate"] for g in gestores), open_tasks
        ),
    }


# ============================================================
# GRÁFICOS
# ============================================================

def _weekly_completed(filters, client_ids, gestores, now, conn):
    """Tarefas concluídas por semana, por gestor, nas últimas 8 semanas."""
    week_start, week_end = week_bounds(now)
    first_week = week_start - timedelta(days=7 * (WEEKS_IN_TREND - 1))

    weeks = [
        (first_week + timedelta(days=7 * index)).date()
        for index in range(WEEKS_IN_TREND)
    ]

    where, params = _task_where(filters, client_ids, ignore_status=True)
    params.update({"from": first_week, "to": week_end})

    with conn.cursor() as cur:
        cur.execute(
            f"""
            SELECT
                ta.user_id,
                date_trunc(
                    'week',
                    t.completed_at AT TIME ZONE 'America/Sao_Paulo'
                )::date AS week_start,
                COUNT(*)
            FROM tasks t
            JOIN task_assignees ta ON ta.task_id = t.id
            WHERE {where}
              AND t.status = 'completed'
              AND t.completed_at >= %(from)s
              AND t.completed_at < %(to)s
            GROUP BY 1, 2
            """,
            params,
        )
        counts = {
            (str(row[0]), row[1]): row[2] for row in cur.fetchall()
        }

    return {
        "weeks": [week.strftime("%d/%m") for week in weeks],
        "series": [
            {
                "id": gestor["id"],
                "name": gestor["name"],
                "color_slot": gestor["color_slot"],
                "data": [
                    counts.get((gestor["id"], week), 0) for week in weeks
                ],
            }
            for gestor in gestores
        ],
    }


def _hours_by_type(filters, client_ids, gestores, period, conn):
    """
    Horas estimadas por tipo de tarefa, por gestor: tarefas abertas
    agora mais as concluídas no período.
    """
    where, params = _task_where(filters, client_ids)

    params.update({
        "open": list(OPEN_STATUSES),
        "period_start": period["start"],
        "period_end": period["end"],
    })

    with conn.cursor() as cur:
        cur.execute(
            f"""
            SELECT
                ta.user_id,
                t.task_type,
                SUM(t.estimated_hours)
            FROM tasks t
            JOIN task_assignees ta ON ta.task_id = t.id
            WHERE {where}
              AND t.estimated_hours IS NOT NULL
              AND (
                  t.status = ANY(%(open)s)
                  OR (
                      t.status = 'completed'
                      AND t.completed_at >= %(period_start)s
                      AND t.completed_at < %(period_end)s
                  )
              )
            GROUP BY 1, 2
            """,
            params,
        )
        hours = {
            (str(row[0]), row[1]): float(row[2]) for row in cur.fetchall()
        }

    series = []

    # A cor acompanha o tipo (posição fixa em TASK_TYPES), não o ranking.
    for slot, (task_type, label) in enumerate(TASK_TYPES.items()):
        data = [
            hours.get((gestor["id"], task_type), 0) for gestor in gestores
        ]

        if any(data):
            series.append({
                "type": task_type,
                "label": label,
                "color_slot": slot,
                "data": data,
            })

    return {
        "gestores": [gestor["name"] for gestor in gestores],
        "series": series,
    }


# ============================================================
# PAINEL
# ============================================================

def get_dashboard(filters, period, settings, now, conn=None):
    """
    Tudo o que o painel de gestores mostra, em uma única conexão.

    filters: gestores, clients, task_type, status, priority, flag.
    """
    with use_connection(conn) as active_conn:
        all_clients = list_client_health(settings, now, active_conn)

        clients = _filter_clients(all_clients, filters)
        client_ids = _task_client_ids(all_clients, filters)

        rows = _gestor_rows(filters, client_ids, period, now, active_conn)

        selected = set(filters.get("gestores") or [])

        gestores = []

        for row in rows:
            gestor = _build_gestor(row, clients, settings, now)

            if selected:
                if gestor["id"] not in selected:
                    continue

            # Sem filtro, aparece quem tem cliente ou já teve tarefa.
            elif not gestor["active_clients"] and not gestor["has_tasks"]:
                continue

            gestores.append(gestor)

        weekly = _weekly_completed(
            filters, client_ids, gestores, now, active_conn
        )
        by_type = _hours_by_type(
            filters, client_ids, gestores, period, active_conn
        )

    week_start, week_end = week_bounds(now)

    return {
        "kpis": _team_kpis(gestores, clients),
        "gestores": gestores,
        "clients": clients,
        "charts": {
            "capacity": {
                "gestores": [g["name"] for g in gestores],
                "load": [round(g["week_hours"], 2) for g in gestores],
                "capacity": [g["capacity_hours"] for g in gestores],
            },
            "weekly": weekly,
            "by_type": by_type,
        },
        "week_display": (
            f"{week_start.strftime('%d/%m')} a "
            f"{(week_end - timedelta(days=1)).strftime('%d/%m')}"
        ),
    }


# ============================================================
# VISÃO INDIVIDUAL DO GESTOR
# ============================================================

_GESTOR_TASKS_SQL = """
    SELECT
        t.id,
        t.title,
        t.status,
        t.priority,
        t.task_type,
        t.estimated_hours,
        t.due_date,
        t.completed_at,
        c.id AS client_id,
        c.name AS client_name
    FROM tasks t
    JOIN clients c ON c.id = t.client_id
    WHERE EXISTS (
        SELECT 1 FROM task_assignees ta
        WHERE ta.task_id = t.id AND ta.user_id = %(gestor_id)s
    )
"""


def _serialize_gestor_task(row, now):
    due_date = to_local(row["due_date"])
    completed_at = to_local(row["completed_at"])
    due_text, due_tone = describe_due(due_date, now)

    return {
        "id": str(row["id"]),
        "title": row["title"],
        "client_id": str(row["client_id"]),
        "client_name": row["client_name"],
        "status": row["status"],
        "status_label": TASK_STATUS_LABELS.get(row["status"], row["status"]),
        "priority": row["priority"],
        "priority_label": TASK_PRIORITIES.get(row["priority"], row["priority"]),
        "task_type_label": TASK_TYPES.get(row["task_type"], row["task_type"]),
        "estimated_hours": row["estimated_hours"],
        "estimated_hours_label": format_hours(row["estimated_hours"]),
        "due_date": due_date,
        "due_date_br": (
            due_date.strftime("%d/%m às %Hh%M").replace("h00", "h")
            if due_date
            else "Sem prazo"
        ),
        "due_text": due_text,
        "due_tone": due_tone,
        "completed_at": completed_at,
        "on_time": (
            completed_at <= due_date
            if completed_at and due_date
            else None
        ),
    }


def group_open_tasks(tasks, now):
    """Agrupa as tarefas abertas por prazo, das mais urgentes às futuras."""
    today_start = start_of_day(now)
    tomorrow = today_start + timedelta(days=1)
    _, week_end = week_bounds(now)

    groups = {
        "overdue": {"label": "Atrasadas", "tone": "overdue", "tasks": []},
        "today": {"label": "Hoje", "tone": "today", "tasks": []},
        "week": {"label": "Esta semana", "tone": "soon", "tasks": []},
        "later": {"label": "Próximas", "tone": "later", "tasks": []},
        "none": {"label": "Sem prazo", "tone": "none", "tasks": []},
    }

    for task in tasks:
        due = task["due_date"]

        if not due:
            key = "none"
        elif due < now:
            key = "overdue"
        elif due < tomorrow:
            key = "today"
        elif due < week_end:
            key = "week"
        else:
            key = "later"

        groups[key]["tasks"].append(task)

    return [group for group in groups.values() if group["tasks"]]


def daily_load(tasks, capacity_hours, now):
    """
    Carga dia a dia da semana atual: horas estimadas das tarefas abertas
    pelo dia do prazo. O que venceu antes desta semana entra em
    "Atrasadas", porque continua sendo trabalho a fazer.
    """
    week_start, week_end = week_bounds(now)

    carried_over = 0.0
    days = [0.0] * 7

    for task in tasks:
        due = task["due_date"]

        if not due or not task["estimated_hours"] or due >= week_end:
            continue

        hours = float(task["estimated_hours"])

        if due < week_start:
            carried_over += hours
        else:
            days[(due.date() - week_start.date()).days] += hours

    labels = ["Atrasadas"] + [
        f"{WEEKDAY_LABELS[index]} "
        f"{(week_start + timedelta(days=index)).strftime('%d/%m')}"
        for index in range(7)
    ]

    return {
        "labels": labels,
        "hours": [round(carried_over, 2)] + [round(day, 2) for day in days],
        # Referência: a capacidade semanal dividida em 5 dias úteis.
        "daily_capacity": round(capacity_hours / 5, 2),
        "today_index": (start_of_day(now).date() - week_start.date()).days + 1,
    }


def get_gestor_detail(gestor_id, period, settings, now, conn=None):
    """Visão individual. Retorna None se o gestor não existir ou estiver inativo."""
    gestor_id = str(gestor_id)
    filters = {"gestores": [gestor_id]}

    with use_connection(conn) as active_conn:
        all_clients = list_client_health(settings, now, active_conn)

        clients = [
            client for client in all_clients
            if client["responsible_user_id"] == gestor_id
        ]

        rows = [
            row for row
            in _gestor_rows(filters, None, period, now, active_conn)
            if str(row["id"]) == gestor_id
        ]

        if not rows:
            return None

        gestor = _build_gestor(rows[0], clients, settings, now)

        with active_conn.cursor(row_factory=dict_row) as cur:
            cur.execute(
                _GESTOR_TASKS_SQL + """
                    AND t.status = ANY(%(open)s)
                    ORDER BY t.due_date NULLS LAST, t.created_at
                """,
                {"gestor_id": gestor_id, "open": list(OPEN_STATUSES)},
            )
            open_tasks = [
                _serialize_gestor_task(row, now) for row in cur.fetchall()
            ]

            cur.execute(
                _GESTOR_TASKS_SQL + """
                    AND t.status = 'completed'
                    ORDER BY t.completed_at DESC NULLS LAST
                    LIMIT %(limit)s
                """,
                {"gestor_id": gestor_id, "limit": DELIVERY_HISTORY_LIMIT},
            )
            deliveries = [
                _serialize_gestor_task(row, now) for row in cur.fetchall()
            ]

    flag_order = {"red": 0, "yellow": 1, "green": 2}

    week_start, week_end = week_bounds(now)

    return {
        "gestor": gestor,
        "clients": sorted(
            clients, key=lambda c: (flag_order[c["flag"]], c["name"].lower())
        ),
        "task_groups": group_open_tasks(open_tasks, now),
        "deliveries": deliveries,
        "daily_load": daily_load(open_tasks, gestor["capacity_hours"], now),
        "week_display": (
            f"{week_start.strftime('%d/%m')} a "
            f"{(week_end - timedelta(days=1)).strftime('%d/%m')}"
        ),
    }
