"""
Timer das tarefas (ticket #9).

Cada "Iniciar" grava uma linha em task_time_entries; "Pausar" grava o
fim. O tempo realizado é a soma das linhas, e a que está rodando conta
até agora. Cada pessoa tem no máximo um timer rodando: iniciar numa
tarefa pausa o que estava rodando em outra (o banco também garante,
com o índice único parcial da migration 034). Concluir, cancelar ou
marcar como não realizada pausa os timers da tarefa (gatilho da 034).

O SELECT das tarefas já traz o total e quem está com o timer rodando
(TRACKED_SECONDS_SQL e RUNNING_USERS_SQL, em task_service._TASK_SELECT).
"""

from datetime import datetime

from psycopg.rows import dict_row

from services.auth_service import get_db_connection


# Subconsultas do SELECT das tarefas (t é a tarefa).
TRACKED_SECONDS_SQL = """
    (
        SELECT COALESCE(SUM(
            EXTRACT(EPOCH FROM COALESCE(te.ended_at, now()) - te.started_at)
        ), 0)::bigint
        FROM task_time_entries te
        WHERE te.task_id = t.id
    )
"""

RUNNING_USERS_SQL = """
    (
        SELECT string_agg(te.user_id::text, ' ')
        FROM task_time_entries te
        WHERE te.task_id = t.id AND te.ended_at IS NULL
    )
"""

# Status em que dá para iniciar o timer.
_STOPPED_STATUSES = ("completed", "cancelled", "not_done")


def format_duration(seconds):
    """3725 -> "1h 02min"; 300 -> "5min"; 0 -> "0min"."""
    seconds = int(seconds or 0)
    hours, rest = divmod(seconds, 3600)
    minutes = rest // 60

    if hours:
        return f"{hours}h {minutes:02d}min"

    return f"{minutes}min"


def hours_of(seconds):
    """Segundos em horas, com duas casas (para comparar com a estimativa)."""
    return round(int(seconds or 0) / 3600, 2)


def serialize(row):
    """Campos do timer para a tarefa serializada."""
    seconds = int(row.get("tracked_seconds") or 0)
    running = (row.get("timer_running_users") or "").split()
    estimated = row.get("estimated_hours")

    return {
        "tracked_seconds": seconds,
        "tracked_label": format_duration(seconds),
        "tracked_hours": hours_of(seconds),
        "timer_running_ids": running,
        "tracked_over_estimate": bool(
            estimated and seconds > float(estimated) * 3600
        ),
    }


def can_track(task):
    return task.get("status") not in _STOPPED_STATUSES


def _stop_running(cur, user_id, now):
    cur.execute(
        """
        UPDATE task_time_entries
        SET ended_at = GREATEST(%s, started_at)
        WHERE user_id = %s AND ended_at IS NULL
        RETURNING task_id
        """,
        (now, user_id),
    )
    return [str(row["task_id"]) for row in cur.fetchall()]


def start(task, user_id, now=None):
    """
    Inicia o timer da pessoa nesta tarefa. Retorna (paused_task_ids,
    erro). Se já estava rodando nesta tarefa, não faz nada.
    """
    if not can_track(task):
        return [], "Tarefa encerrada: não dá para iniciar o timer."

    now = now or datetime.now().astimezone()

    with get_db_connection() as conn:
        with conn.cursor(row_factory=dict_row) as cur:
            cur.execute(
                """
                SELECT task_id FROM task_time_entries
                WHERE user_id = %s AND ended_at IS NULL
                """,
                (user_id,),
            )
            running = cur.fetchone()

            if running and str(running["task_id"]) == str(task["id"]):
                return [], None

            paused = _stop_running(cur, user_id, now)
            cur.execute(
                """
                INSERT INTO task_time_entries (task_id, user_id, started_at)
                VALUES (%s, %s, %s)
                """,
                (task["id"], user_id, now),
            )
        conn.commit()

    return paused, None


def stop(user_id, task_id=None, now=None):
    """Pausa o timer da pessoa (só nesta tarefa, se task_id vier)."""
    now = now or datetime.now().astimezone()

    with get_db_connection() as conn:
        with conn.cursor(row_factory=dict_row) as cur:
            if task_id:
                cur.execute(
                    """
                    UPDATE task_time_entries
                    SET ended_at = GREATEST(%s, started_at)
                    WHERE user_id = %s AND task_id = %s AND ended_at IS NULL
                    """,
                    (now, user_id, task_id),
                )
                stopped = cur.rowcount
            else:
                stopped = len(_stop_running(cur, user_id, now))
        conn.commit()

    return stopped > 0


def task_summary(task_id):
    """
    Tempo da tarefa para a tela dela: total e por pessoa.
    [{"user_id", "name", "seconds", "label", "running"}]
    """
    with get_db_connection() as conn:
        with conn.cursor(row_factory=dict_row) as cur:
            cur.execute(
                """
                SELECT
                    u.id AS user_id,
                    u.name,
                    SUM(EXTRACT(EPOCH FROM
                        COALESCE(te.ended_at, now()) - te.started_at
                    ))::bigint AS seconds,
                    bool_or(te.ended_at IS NULL) AS running,
                    max(te.started_at) FILTER (WHERE te.ended_at IS NULL)
                        AS running_since
                FROM task_time_entries te
                JOIN users u ON u.id = te.user_id
                WHERE te.task_id = %s
                GROUP BY u.id, u.name
                ORDER BY seconds DESC
                """,
                (task_id,),
            )
            rows = cur.fetchall()

    return [
        {
            "user_id": str(row["user_id"]),
            "name": row["name"],
            "seconds": int(row["seconds"] or 0),
            "label": format_duration(row["seconds"]),
            "running": bool(row["running"]),
            "running_since": row["running_since"],
        }
        for row in rows
    ]


def tracked_hours_by_task(cur, task_ids):
    """{task_id: horas realizadas} (para o Sprint)."""
    if not task_ids:
        return {}

    cur.execute(
        """
        SELECT task_id, SUM(EXTRACT(EPOCH FROM
            COALESCE(ended_at, now()) - started_at))::bigint AS seconds
        FROM task_time_entries
        WHERE task_id = ANY(%s::uuid[])
        GROUP BY task_id
        """,
        ([str(task_id) for task_id in task_ids],),
    )
    return {
        str(row["task_id"]): hours_of(row["seconds"])
        for row in cur.fetchall()
    }
