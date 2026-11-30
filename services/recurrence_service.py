"""
Tarefas recorrentes.

Uma recorrência é o molde de uma tarefa que se repete ("toda segunda,
otimização do cliente X"). Cada ocorrência vira uma tarefa comum, que
o responsável abre, preenche e conclui como qualquer outra.

As tarefas são criadas com GENERATE_AHEAD_DAYS de antecedência, para
a semana seguinte já aparecer no planejamento. A geração roda na
rotina diária e também ao abrir a lista de tarefas (se a rotina
falhar, a lista continua certa). Pode rodar quantas vezes for preciso:
o índice único (recurrence_id, occurrence_date) impede duplicadas.

Ocorrências que ficaram no passado (recorrência pausada, responsável
inativo) não são criadas depois: a recorrência segue da data de hoje.
"""

import calendar
from datetime import date, datetime, timedelta

from psycopg.rows import dict_row

from services import flow_service
from services.auth_service import get_db_connection
from services.task_service import (
    APP_TZ,
    assignee_ids,
    TASK_PRIORITIES,
    TASK_TYPES,
    format_hours,
    is_uuid,
    to_local,
)


FREQUENCIES = {
    "weekly": "Toda semana",
    "biweekly": "A cada 2 semanas",
    "monthly": "Todo mês",
}

GENERATE_AHEAD_DAYS = 7

_PERIOD_DAYS = {"weekly": 7, "biweekly": 14}

_WEEKDAYS = (
    "segunda-feira",
    "terça-feira",
    "quarta-feira",
    "quinta-feira",
    "sexta-feira",
    "sábado",
    "domingo",
)


# ============================================================
# DATAS
# ============================================================

def _add_months(start, months):
    """Mesmo dia do mês; em mês mais curto, o último dia (31 -> 30, 28)."""
    month_index = start.month - 1 + months
    year = start.year + month_index // 12
    month = month_index % 12 + 1
    day = min(start.day, calendar.monthrange(year, month)[1])

    return date(year, month, day)


def first_on_or_after(start_date, frequency, day):
    """
    Primeira ocorrência da série que começa em start_date e cai em
    `day` ou depois. As datas são sempre contadas a partir da primeira,
    para o mensal não "andar" depois de um mês curto (31 -> 30 -> 30).
    """
    if day <= start_date:
        return start_date

    if frequency == "monthly":
        months = (day.year - start_date.year) * 12 + day.month - start_date.month
        candidate = _add_months(start_date, months)

        if candidate < day:
            candidate = _add_months(start_date, months + 1)

        return candidate

    period = _PERIOD_DAYS[frequency]
    steps = -(-(day - start_date).days // period)

    return start_date + timedelta(days=steps * period)


def next_after(start_date, frequency, day):
    """Ocorrência seguinte a `day`."""
    return first_on_or_after(start_date, frequency, day + timedelta(days=1))


def occurrences_to_create(start_date, frequency, next_occurrence, today,
                          ahead_days=GENERATE_AHEAD_DAYS):
    """
    Datas que devem virar tarefa agora e a próxima que fica pendente:
    (datas, nova_next_occurrence).

    Vai de next_occurrence até hoje + ahead_days. Datas que já passaram
    são puladas: não se cria tarefa atrasada de semana que não existiu.
    """
    limit = today + timedelta(days=ahead_days)
    day = next_occurrence
    dates = []

    while day <= limit:
        if day >= today:
            dates.append(day)

        day = next_after(start_date, frequency, day)

    return dates, day


def describe_frequency(frequency, start_date):
    """'Toda segunda-feira' | 'A cada 2 semanas, na quarta-feira' | 'Todo dia 15'"""
    weekday = _WEEKDAYS[start_date.weekday()]
    article = "Todo" if start_date.weekday() >= 5 else "Toda"

    if frequency == "weekly":
        return f"{article} {weekday}"

    if frequency == "biweekly":
        prefix = "no" if start_date.weekday() >= 5 else "na"
        return f"A cada 2 semanas, {prefix} {weekday}"

    if start_date.day > 28:
        return f"Todo dia {start_date.day} (ou o último dia do mês)"

    return f"Todo dia {start_date.day}"


# ============================================================
# VALIDAÇÃO
# ============================================================

def validate_recurrence_data(data):
    """Retorna a mensagem de erro ou None."""
    if not data.get("title"):
        return "Informe o título da tarefa."

    if not is_uuid(data.get("client_id")):
        return "Selecione um cliente."

    if not is_uuid(data.get("assigned_to")):
        return "Selecione um responsável."

    if data.get("task_type") not in TASK_TYPES:
        return "Selecione o tipo da tarefa."

    if data.get("priority") not in TASK_PRIORITIES:
        return "Prioridade inválida."

    if data.get("frequency") not in FREQUENCIES:
        return "Escolha com que frequência a tarefa se repete."

    if not data.get("due_date"):
        return "Informe o prazo da primeira ocorrência."

    if not data.get("estimated_hours"):
        return "Informe a estimativa de horas (maior que zero)."

    return None


# ============================================================
# GERAÇÃO DAS TAREFAS
# ============================================================

def generate_recurring_tasks(today=None):
    """Cria as tarefas que já estão no prazo. Retorna quantas criou."""
    with get_db_connection() as conn:
        with conn.cursor(row_factory=dict_row) as cur:
            created = generate_due_occurrences(cur, today)

        conn.commit()

    return created


def generate_due_occurrences(cur, today=None, recurrence_id=None):
    """
    Gera as ocorrências de todas as recorrências ativas (ou só de
    `recurrence_id`). FOR UPDATE SKIP LOCKED: se duas gerações rodarem
    ao mesmo tempo, cada recorrência é processada por uma só.

    Recorrência de responsável inativo fica parada até ele voltar.
    """
    today = today or datetime.now(APP_TZ).date()
    limit = today + timedelta(days=GENERATE_AHEAD_DAYS)

    query = """
        SELECT r.*
        FROM task_recurrences r
        JOIN users u ON u.id = r.assigned_to
        WHERE r.is_active
          AND u.is_active
          AND r.next_occurrence <= %(limit)s
    """
    params = {"limit": limit}

    if recurrence_id:
        query += " AND r.id = %(recurrence_id)s"
        params["recurrence_id"] = recurrence_id

    cur.execute(query + " FOR UPDATE OF r SKIP LOCKED", params)
    rules = cur.fetchall()

    created = 0

    for rule in rules:
        dates, next_occurrence = occurrences_to_create(
            rule["start_date"],
            rule["frequency"],
            rule["next_occurrence"],
            today,
        )

        for day in dates:
            created += _insert_occurrence(cur, rule, day)

        cur.execute(
            """
            UPDATE task_recurrences
            SET next_occurrence = %s
            WHERE id = %s
            """,
            (next_occurrence, rule["id"]),
        )

    return created


def _insert_occurrence(cur, rule, day):
    """Cria a tarefa da ocorrência. Retorna 1, ou 0 se ela já existia."""
    due_date = datetime.combine(day, rule["due_time"], tzinfo=APP_TZ)

    cur.execute(
        """
        INSERT INTO tasks (
            board_id,
            client_id,
            created_by,
            assigned_to,
            title,
            description,
            status,
            priority,
            task_type,
            estimated_hours,
            due_date,
            planning,
            requires_approval,
            approver_id,
            product_id,
            recurrence_id,
            occurrence_date
        )
        VALUES (
            %(board_id)s,
            %(client_id)s,
            %(created_by)s,
            %(assigned_to)s,
            %(title)s,
            %(description)s,
            'pending',
            %(priority)s,
            %(task_type)s,
            %(estimated_hours)s,
            %(due_date)s,
            'planned',
            %(requires_approval)s,
            %(approver_id)s,
            %(product_id)s,
            %(recurrence_id)s,
            %(occurrence_date)s
        )
        ON CONFLICT (recurrence_id, occurrence_date)
            WHERE recurrence_id IS NOT NULL
            DO NOTHING
        RETURNING id
        """,
        {
            "board_id": rule.get("board_id"),
            "client_id": rule["client_id"],
            "created_by": rule["created_by"],
            "assigned_to": rule["assigned_to"],
            "title": rule["title"],
            "description": rule["description"],
            "priority": rule["priority"],
            "task_type": rule["task_type"],
            "estimated_hours": rule["estimated_hours"],
            "due_date": due_date,
            "requires_approval": rule["requires_approval"],
            "approver_id": rule["approver_id"],
            "product_id": rule["product_id"],
            "recurrence_id": rule["id"],
            "occurrence_date": day,
        },
    )
    row = cur.fetchone()

    if not row:
        return 0

    # A principal já entra pelo gatilho do banco; as outras pessoas da
    # recorrência (só as ativas) entram aqui.
    cur.execute(
        """
        INSERT INTO task_assignees (task_id, user_id)
        SELECT %s, ra.user_id
        FROM task_recurrence_assignees ra
        JOIN users u ON u.id = ra.user_id AND u.is_active
        WHERE ra.recurrence_id = %s
        ON CONFLICT DO NOTHING
        """,
        (row["id"], rule["id"]),
    )

    _insert_occurrence_stages(cur, rule, row["id"], day)

    # Sem autor: no histórico aparece "Sistema criou a tarefa".
    cur.execute(
        """
        INSERT INTO task_events (task_id, actor_id, event_type, new_value)
        VALUES (%s, NULL, 'created', 'pending')
        """,
        (row["id"],),
    )

    return 1


def _insert_occurrence_stages(cur, rule, task_id, day):
    """
    Etapas da ocorrência: as da recorrência, com as datas calculadas
    para trás a partir do prazo (a última etapa termina no dia da
    ocorrência). Sem aviso: ninguém "passou" a etapa.
    """
    cur.execute(
        """
        SELECT rs.board_stage_id, rs.responsible_id, rs.days, bs.kind
        FROM recurrence_stages rs
        JOIN board_stages bs ON bs.id = rs.board_stage_id
        WHERE rs.recurrence_id = %s
        ORDER BY bs.position
        """,
        (rule["id"],),
    )
    stages = cur.fetchall()

    if not stages:
        return

    working = [stage for stage in stages if stage["kind"] != "final"]
    dates = flow_service.backward_dates(
        [stage["days"] for stage in working], day
    )
    planned = dict(zip((str(s["board_stage_id"]) for s in working), dates))

    plan = [
        {
            "board_stage_id": str(stage["board_stage_id"]),
            "kind": stage["kind"],
            "include": True,
            "responsible_id": stage["responsible_id"],
            "planned_date": planned.get(str(stage["board_stage_id"])),
        }
        for stage in stages
    ]

    flow_service.insert_plan(cur, task_id, plan)

    if working:
        cur.execute(
            "UPDATE tasks SET planned_due_date = %s WHERE id = %s",
            (dates[-1], task_id),
        )

    flow_service.sync_task(cur, task_id)


def _replace_recurrence_stages(cur, recurrence_id, stages):
    """[{"board_stage_id", "responsible_id", "days"}] incluídas + final."""
    cur.execute(
        "DELETE FROM recurrence_stages WHERE recurrence_id = %s",
        (recurrence_id,),
    )

    for stage in stages:
        cur.execute(
            """
            INSERT INTO recurrence_stages
                (recurrence_id, board_stage_id, responsible_id, days)
            VALUES (%s, %s, %s, %s)
            """,
            (
                recurrence_id,
                stage["board_stage_id"],
                stage.get("responsible_id") or None,
                stage.get("days") or 0,
            ),
        )


def list_recurrence_stages(recurrence_id):
    with get_db_connection() as conn:
        with conn.cursor(row_factory=dict_row) as cur:
            cur.execute(
                """
                SELECT rs.board_stage_id, rs.responsible_id, rs.days
                FROM recurrence_stages rs
                JOIN board_stages bs ON bs.id = rs.board_stage_id
                WHERE rs.recurrence_id = %s
                ORDER BY bs.position
                """,
                (recurrence_id,),
            )
            rows = cur.fetchall()

    return [
        {
            "board_stage_id": str(row["board_stage_id"]),
            "responsible_id": (
                str(row["responsible_id"]) if row["responsible_id"] else None
            ),
            "days": row["days"],
        }
        for row in rows
    ]


def _remove_untouched_future(cur, recurrence_id, today):
    """
    Apaga as ocorrências de depois de hoje que ninguém mexeu ainda
    (A fazer, sem comentário, sem subtarefa e sem nenhuma mudança no
    histórico). Elas
    são recriadas com os dados novos da recorrência, ou deixam de
    existir se ela foi pausada ou excluída. O que alguém já mexeu fica.
    """
    cur.execute(
        """
        DELETE FROM tasks t
        WHERE t.recurrence_id = %(recurrence_id)s
          AND t.occurrence_date > %(today)s
          AND t.status = 'pending'
          AND NOT EXISTS (
              SELECT 1 FROM task_comments c WHERE c.task_id = t.id
          )
          AND NOT EXISTS (
              SELECT 1 FROM task_subtasks s WHERE s.task_id = t.id
          )
          AND NOT EXISTS (
              SELECT 1 FROM task_events e
              WHERE e.task_id = t.id AND e.event_type <> 'created'
          )
        """,
        {"recurrence_id": recurrence_id, "today": today},
    )


# ============================================================
# LEITURA
# ============================================================

_RECURRENCE_SELECT = """
    SELECT
        r.*,
        c.name AS client_name,
        c.avatar_url AS client_avatar_url,
        c.responsible_user_id,
        assignee.name AS assigned_to_name,
        assignee.is_active AS assignee_active,
        ARRAY(
            SELECT ra.user_id::text
            FROM task_recurrence_assignees ra
            JOIN users ru ON ru.id = ra.user_id
            WHERE ra.recurrence_id = r.id
            ORDER BY (ra.user_id = r.assigned_to) DESC, ru.name
        ) AS assignee_ids,
        (
            SELECT string_agg(
                ru.name, ' e '
                ORDER BY (ra.user_id = r.assigned_to) DESC, ru.name
            )
            FROM task_recurrence_assignees ra
            JOIN users ru ON ru.id = ra.user_id
            WHERE ra.recurrence_id = r.id
        ) AS assignee_names,
        approver.name AS approver_name,
        rec_product.name AS product_name,
        account.id AS account_responsible_id,
        (
            SELECT COUNT(*)
            FROM tasks t
            WHERE t.recurrence_id = r.id
              AND t.status NOT IN ('completed', 'cancelled', 'not_done')
        ) AS open_count
    FROM task_recurrences r
    JOIN clients c ON c.id = r.client_id
    JOIN users assignee ON assignee.id = r.assigned_to
    LEFT JOIN users approver ON approver.id = r.approver_id
    LEFT JOIN products rec_product ON rec_product.id = r.product_id
    LEFT JOIN client_products rec_client_product
        ON rec_client_product.client_id = r.client_id
       AND rec_client_product.product_id = r.product_id
    LEFT JOIN users account ON account.id = CASE
        WHEN rec_product.id IS NULL OR rec_product.uses_client_manager
            THEN c.responsible_user_id
        ELSE rec_client_product.responsible_user_id
    END
"""


def _serialize(row):
    start_date = row["start_date"]
    due_time = row["due_time"]
    first_due = datetime.combine(start_date, due_time, tzinfo=APP_TZ)

    return {
        "id": str(row["id"]),
        "client_id": str(row["client_id"]),
        "client_name": row["client_name"],
        "client_avatar_url": row["client_avatar_url"],
        "created_by": str(row["created_by"]),
        "board_id": str(row["board_id"]) if row.get("board_id") else None,
        "assigned_to": str(row["assigned_to"]),
        "assigned_to_name": row["assigned_to_name"],
        "assignee_ids": row["assignee_ids"] or [str(row["assigned_to"])],
        "assignee_names": row["assignee_names"] or row["assigned_to_name"],
        "assignee_active": row["assignee_active"],
        "title": row["title"],
        "description": row["description"],
        "task_type": row["task_type"],
        "task_type_label": TASK_TYPES.get(row["task_type"], row["task_type"]),
        "priority": row["priority"],
        "priority_label": TASK_PRIORITIES.get(row["priority"], row["priority"]),
        "estimated_hours": row["estimated_hours"],
        "estimated_hours_label": format_hours(row["estimated_hours"]),
        "frequency": row["frequency"],
        "frequency_label": describe_frequency(row["frequency"], start_date),
        "start_date": start_date,
        "due_time": due_time,
        "due_time_label": due_time.strftime("%Hh%M").replace("h00", "h"),
        "due_date_input": first_due.strftime("%Y-%m-%dT%H:%M"),
        "next_occurrence": row["next_occurrence"],
        "is_active": row["is_active"],
        "requires_approval": row["requires_approval"],
        "approver_id": str(row["approver_id"]) if row["approver_id"] else None,
        "approver_name": row["approver_name"],
        "product_id": str(row["product_id"]) if row["product_id"] else None,
        "product_name": row["product_name"],
        "account_responsible_id": (
            str(row["account_responsible_id"])
            if row["account_responsible_id"]
            else None
        ),
        "open_count": row["open_count"],
        "created_at": to_local(row["created_at"]),
    }


def list_recurrences():
    """Ativas primeiro; depois por cliente e título."""
    with get_db_connection() as conn:
        with conn.cursor(row_factory=dict_row) as cur:
            cur.execute(
                _RECURRENCE_SELECT
                + " ORDER BY r.is_active DESC, c.name, r.title"
            )
            rows = cur.fetchall()

    return [_serialize(row) for row in rows]


def get_recurrence(recurrence_id):
    with get_db_connection() as conn:
        with conn.cursor(row_factory=dict_row) as cur:
            cur.execute(
                _RECURRENCE_SELECT + " WHERE r.id = %s",
                (recurrence_id,),
            )
            row = cur.fetchone()

    return _serialize(row) if row else None


# ============================================================
# ESCRITA
# ============================================================

def _schedule_params(data):
    due_date = data["due_date"].astimezone(APP_TZ)

    return {
        "client_id": data["client_id"],
        "assigned_to": data["assigned_to"],
        "title": data["title"],
        "description": data.get("description"),
        "task_type": data["task_type"],
        "priority": data["priority"],
        "estimated_hours": data["estimated_hours"],
        "frequency": data["frequency"],
        "start_date": due_date.date(),
        "due_time": due_date.time().replace(second=0, microsecond=0),
        "requires_approval": bool(data.get("requires_approval")),
        "approver_id": data.get("approver_id"),
        "product_id": data.get("product_id"),
        "board_id": data.get("board_id"),
    }


def _replace_recurrence_assignees(cur, recurrence_id, ids):
    cur.execute(
        "DELETE FROM task_recurrence_assignees WHERE recurrence_id = %s",
        (recurrence_id,),
    )

    for user_id in ids:
        cur.execute(
            """
            INSERT INTO task_recurrence_assignees (recurrence_id, user_id)
            VALUES (%s, %s)
            ON CONFLICT DO NOTHING
            """,
            (recurrence_id, user_id),
        )


def create_recurrence(data, actor_id, today=None):
    """
    Grava a recorrência e já cria as ocorrências que estão no prazo
    (a primeira inclusive, se for nos próximos dias).
    """
    today = today or datetime.now(APP_TZ).date()
    params = _schedule_params(data)
    params["created_by"] = actor_id

    # Primeira data informada no passado: começa na próxima a partir de hoje.
    params["next_occurrence"] = first_on_or_after(
        params["start_date"], params["frequency"], today
    )

    with get_db_connection() as conn:
        with conn.cursor(row_factory=dict_row) as cur:
            cur.execute(
                """
                INSERT INTO task_recurrences (
                    client_id, created_by, assigned_to, title, description,
                    task_type, priority, estimated_hours, frequency,
                    start_date, due_time, next_occurrence,
                    requires_approval, approver_id, product_id, board_id
                )
                VALUES (
                    %(client_id)s, %(created_by)s, %(assigned_to)s,
                    %(title)s, %(description)s, %(task_type)s, %(priority)s,
                    %(estimated_hours)s, %(frequency)s, %(start_date)s,
                    %(due_time)s, %(next_occurrence)s,
                    %(requires_approval)s, %(approver_id)s, %(product_id)s,
                    %(board_id)s
                )
                RETURNING id
                """,
                params,
            )
            recurrence_id = cur.fetchone()["id"]

            _replace_recurrence_assignees(cur, recurrence_id, assignee_ids(data))

            if data.get("stages"):
                _replace_recurrence_stages(cur, recurrence_id, data["stages"])

            created = generate_due_occurrences(cur, today, recurrence_id)

        conn.commit()

    return str(recurrence_id), created


def update_recurrence(recurrence, data, today=None):
    """
    Salva a recorrência. Vale para as próximas ocorrências: as de depois
    de hoje que ninguém mexeu são refeitas com os dados novos; as que já
    começaram, e as de hoje ou antes, ficam como estão.
    """
    today = today or datetime.now(APP_TZ).date()
    params = _schedule_params(data)
    params["id"] = recurrence["id"]
    params["next_occurrence"] = first_on_or_after(
        params["start_date"], params["frequency"], today
    )

    with get_db_connection() as conn:
        with conn.cursor(row_factory=dict_row) as cur:
            _remove_untouched_future(cur, recurrence["id"], today)

            cur.execute(
                """
                UPDATE task_recurrences
                SET
                    client_id = %(client_id)s,
                    assigned_to = %(assigned_to)s,
                    title = %(title)s,
                    description = %(description)s,
                    task_type = %(task_type)s,
                    priority = %(priority)s,
                    estimated_hours = %(estimated_hours)s,
                    frequency = %(frequency)s,
                    start_date = %(start_date)s,
                    due_time = %(due_time)s,
                    next_occurrence = %(next_occurrence)s,
                    requires_approval = %(requires_approval)s,
                    approver_id = %(approver_id)s,
                    product_id = %(product_id)s,
                    board_id = COALESCE(%(board_id)s, board_id),
                    updated_at = now()
                WHERE id = %(id)s
                """,
                params,
            )

            _replace_recurrence_assignees(
                cur, recurrence["id"], assignee_ids(data)
            )

            if data.get("stages"):
                _replace_recurrence_stages(cur, recurrence["id"], data["stages"])

            generate_due_occurrences(cur, today, recurrence["id"])

        conn.commit()


def set_recurrence_active(recurrence, active, today=None):
    """
    Pausar apaga as ocorrências futuras que ninguém mexeu. Retomar segue
    a partir de hoje, sem criar as semanas em que ficou pausada.
    """
    today = today or datetime.now(APP_TZ).date()

    with get_db_connection() as conn:
        with conn.cursor(row_factory=dict_row) as cur:
            if active:
                cur.execute(
                    """
                    UPDATE task_recurrences
                    SET is_active = TRUE,
                        next_occurrence = %s,
                        updated_at = now()
                    WHERE id = %s
                    """,
                    (
                        first_on_or_after(
                            recurrence["start_date"],
                            recurrence["frequency"],
                            today,
                        ),
                        recurrence["id"],
                    ),
                )
                generate_due_occurrences(cur, today, recurrence["id"])
            else:
                _remove_untouched_future(cur, recurrence["id"], today)
                cur.execute(
                    """
                    UPDATE task_recurrences
                    SET is_active = FALSE, updated_at = now()
                    WHERE id = %s
                    """,
                    (recurrence["id"],),
                )

        conn.commit()


def delete_recurrence(recurrence, today=None):
    """
    Exclui a recorrência e as ocorrências futuras que ninguém mexeu. As
    demais tarefas continuam, só sem o vínculo (ON DELETE SET NULL).
    """
    today = today or datetime.now(APP_TZ).date()

    with get_db_connection() as conn:
        with conn.cursor() as cur:
            _remove_untouched_future(cur, recurrence["id"], today)
            cur.execute(
                "DELETE FROM task_recurrences WHERE id = %s",
                (recurrence["id"],),
            )

        conn.commit()


# ============================================================
# PREVISÃO PARA O CALENDÁRIO
# ============================================================

# Até onde o calendário mostra as ocorrências que ainda não viraram tarefa.
MAX_PROJECTION_DAYS = 400


def project_dates(start_date, frequency, next_occurrence, since, until):
    """
    Datas da série entre since e until (inclusive) que ainda não viraram
    tarefa: as anteriores a next_occurrence já foram criadas.
    """
    day = first_on_or_after(start_date, frequency, max(since, next_occurrence))
    dates = []

    while day <= until:
        dates.append(day)
        day = next_after(start_date, frequency, day)

    return dates


def list_projected_occurrences(since, until, today=None):
    """
    Ocorrências previstas das recorrências ativas no período, para o
    calendário mostrar as tarefas futuras que ainda não foram criadas.
    O período é limitado a MAX_PROJECTION_DAYS a partir de hoje.
    """
    today = today or datetime.now(APP_TZ).date()
    since = max(since, today)
    until = min(until, today + timedelta(days=MAX_PROJECTION_DAYS))

    if since > until:
        return []

    with get_db_connection() as conn:
        with conn.cursor(row_factory=dict_row) as cur:
            cur.execute(
                _RECURRENCE_SELECT
                + " WHERE r.is_active AND assignee.is_active"
            )
            rows = cur.fetchall()

    occurrences = []

    for row in rows:
        rule = _serialize(row)

        for day in project_dates(
            row["start_date"],
            row["frequency"],
            row["next_occurrence"],
            since,
            until,
        ):
            occurrences.append({
                "recurrence_id": rule["id"],
                "date": day.isoformat(),
                "time": row["due_time"].strftime("%H:%M"),
                "title": rule["title"],
                "client_id": rule["client_id"],
                "client_name": rule["client_name"],
                "account_id": rule["account_responsible_id"] or "",
                "assigned_to": rule["assigned_to"],
                "assigned_to_name": rule["assignee_names"],
                "assignee_ids": rule["assignee_ids"],
                "task_type_label": rule["task_type_label"],
                "priority": rule["priority"],
                "requires_approval": rule["requires_approval"],
                "frequency_label": rule["frequency_label"],
                # Quem criou a recorrência é o criador de cada ocorrência.
                "created_by": rule["created_by"],
            })

    occurrences.sort(key=lambda item: (item["date"], item["time"], item["title"]))

    return occurrences
