"""
Social Media: "Gerar mês" (cronograma + peças), padrões do cliente e
integração com o módulo de Tarefas.

Tarefas criadas aqui são tarefas comuns do Hub (cliente, produto Social
media, prazo às 18h, "Planejada"): aparecem na lista, nos filtros por
pessoa e no Sprint. O vínculo com o módulo fica em social_task_links.

Rotina mensal: cada cliente tem um "dia útil do cronograma" (o Nº dia
útil do mês anterior à competência) e as horas estimadas da tarefa. O
sistema cria sozinho o cronograma (com as peças, pelos padrões do
cliente) e a tarefa "Cronograma de <mês>" para o social media, com
prazo nesse dia útil. A tarefa aparece ROUTINE_LEAD_BUSINESS_DAYS dias
úteis antes do prazo, para o social media poder antecipar.

A tarefa acompanha o cronograma: muda de responsável e de prazo junto
com ele e é concluída quando ele vai para a aprovação interna; concluir
a tarefa em Tarefas leva o cronograma para a aprovação interna.

As tarefas fixas do antigo playbook (planejamento, legendas, aprovação,
programação e check-in) não são mais criadas.
"""

from datetime import datetime, time, timedelta
from decimal import Decimal

from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from services import social_service as ss
from services.auth_service import get_db_connection
from services.task_service import APP_TZ, insert_task

DEFAULT_COUNTS = {"video": 4, "static": 4, "carousel": 0, "stories": 0, "organic": 0}
DEFAULT_WEEKDAYS = [2, 4]  # terça e quinta
DEFAULT_TIME = time(12, 5)
MAX_PER_FORMAT = 60

APPROVER_KEY = "social_default_approver_id"
DEFAULT_APPROVER_NAME = "ester"

TASK_DUE_TIME = time(18, 0)

CALENDAR_TASK = "calendar"
CALENDAR_TASK_HOURS = "4"
# Cronograma gerado na hora (fora da rotina): prazo de 3 dias úteis.
MANUAL_DEVELOP_BUSINESS_DAYS = 3
# Etapas em que o cronograma ainda está sendo feito (a tarefa fica aberta).
CALENDAR_TASK_OPEN_STATUSES = ("to_develop", "developing")
# A tarefa do cronograma aparece estes dias úteis antes do prazo.
ROUTINE_LEAD_BUSINESS_DAYS = 10
MAX_DEVELOP_BUSINESS_DAY = 20

POST_TASK_KINDS = ("post_design", "post_edit", "post_adjust")
ADJUST_TASK_HOURS = 24
CLIENT_ADJUST_TASK_HOURS = 48
# Peça programada: um dia útil depois da postagem, o responsável confere
# se ela foi para o feed. Concluir a tarefa marca a peça como Publicada.
CHECK_TASK_KIND = "post_check"
# Prazo de gravação na peça de vídeo: o responsável acompanha se gravou.
RECORDING_TASK_KIND = "post_recording"
CLOSED_TASK_STATUSES = ("completed", "cancelled", "not_done")


# ============================================================
# APROVADOR PADRÃO (Ester)
# ============================================================


def get_default_approver_id(cur=None):
    """
    Aprovador interno padrão: o escolhido nas configurações do módulo ou,
    se ninguém foi escolhido, a usuária ativa chamada Ester.
    """

    def run(c):
        c.execute(
            """
            SELECT u.id
            FROM app_settings s
            JOIN users u ON u.id::text = s.value #>> '{}'
            WHERE s.key = %s AND u.is_active
            """,
            (APPROVER_KEY,),
        )
        row = c.fetchone()
        if row:
            return str(row["id"] if isinstance(row, dict) else row[0])

        c.execute(
            """
            SELECT id FROM users
            WHERE is_active AND lower(name) LIKE %s
            ORDER BY lower(name) LIMIT 1
            """,
            (DEFAULT_APPROVER_NAME + "%",),
        )
        row = c.fetchone()
        return str(row["id"] if isinstance(row, dict) else row[0]) if row else None

    if cur is not None:
        return run(cur)

    with get_db_connection() as conn:
        with conn.cursor(row_factory=dict_row) as c:
            return run(c)


def save_default_approver_id(user_id, actor_id):
    with get_db_connection() as conn:
        with conn.cursor() as cur:
            if user_id:
                cur.execute(
                    """
                    INSERT INTO app_settings (key, value, updated_by)
                    VALUES (%s, %s, %s)
                    ON CONFLICT (key) DO UPDATE SET
                        value = EXCLUDED.value,
                        updated_by = EXCLUDED.updated_by,
                        updated_at = now()
                    """,
                    (APPROVER_KEY, Jsonb(str(user_id)), actor_id),
                )
            else:
                cur.execute("DELETE FROM app_settings WHERE key = %s", (APPROVER_KEY,))
        conn.commit()


# ============================================================
# PADRÕES DO CLIENTE
# ============================================================


def _social_product(cur):
    cur.execute(
        """
        SELECT id FROM products
        WHERE default_role = 'social_media' OR lower(name) LIKE '%%social%%'
        ORDER BY (default_role = 'social_media') DESC NULLS LAST, sort_order
        LIMIT 1
        """
    )
    row = cur.fetchone()
    return str(row["id"]) if row else None


def _client_social_responsible(cur, client_id):
    """Responsável pelo produto Social media no cadastro do cliente."""
    cur.execute(
        """
        SELECT cp.responsible_user_id
        FROM client_products cp
        JOIN products p ON p.id = cp.product_id
        WHERE cp.client_id = %s
          AND (p.default_role = 'social_media' OR lower(p.name) LIKE '%%social%%')
        ORDER BY (p.default_role = 'social_media') DESC NULLS LAST
        LIMIT 1
        """,
        (str(client_id),),
    )
    row = cur.fetchone()
    return (
        str(row["responsible_user_id"]) if row and row["responsible_user_id"] else None
    )


def get_client_settings(client_id):
    """Padrões do "Gerar mês" do cliente (os salvos ou os do Hub)."""
    with get_db_connection() as conn:
        with conn.cursor(row_factory=dict_row) as cur:
            cur.execute(
                "SELECT * FROM social_client_settings WHERE client_id = %s",
                (str(client_id),),
            )
            row = cur.fetchone()
            responsible = _client_social_responsible(cur, client_id)
            approver = get_default_approver_id(cur)

    if not row:
        return {
            "saved": False,
            "counts": dict(DEFAULT_COUNTS),
            "weekdays": list(DEFAULT_WEEKDAYS),
            "post_time": DEFAULT_TIME.strftime("%H:%M"),
            "owner_id": responsible,
            "designer_id": None,
            "editor_id": None,
            "approver_id": approver,
            "hashtags": None,
            "drive_folder_url": None,
            "develop_day": None,
        }

    return {
        "saved": True,
        "counts": {
            "video": row["video_count"],
            "static": row["static_count"],
            "carousel": row["carousel_count"],
            "stories": row["stories_count"],
            "organic": row.get("organic_count") or 0,
        },
        "weekdays": sorted(row["weekdays"] or DEFAULT_WEEKDAYS),
        "post_time": row["post_time"].strftime("%H:%M"),
        "owner_id": str(row["owner_id"]) if row["owner_id"] else responsible,
        "designer_id": str(row["designer_id"]) if row["designer_id"] else None,
        "editor_id": str(row["editor_id"]) if row["editor_id"] else None,
        "approver_id": approver,
        "hashtags": row["hashtags"],
        "drive_folder_url": row["drive_folder_url"],
        "develop_day": row.get("develop_day"),
    }


def parse_generate_form(form, valid_user_ids):
    """Dados do "Gerar mês": (params, erro)."""
    competence = ss.parse_competence(form.get("competence"))
    if not competence:
        return None, "Escolha o mês (competência)."

    counts = {}
    for fmt in ss.FORMATS:
        raw = str(form.get(f"count_{fmt}", "0") or "0").strip()
        try:
            value = int(raw)
        except ValueError:
            return None, f"Quantidade inválida em {ss.FORMATS[fmt]}."
        if value < 0 or value > MAX_PER_FORMAT:
            return None, f"Use de 0 a {MAX_PER_FORMAT} peças em {ss.FORMATS[fmt]}."
        counts[fmt] = value

    duplicate = form.get("duplicate") == "1"

    if not duplicate and sum(counts.values()) == 0:
        return None, "Informe quantas peças o mês terá."

    weekdays = sorted(
        {
            int(value)
            for value in form.getlist("weekdays")
            if str(value).isdigit() and 1 <= int(value) <= 7
        }
    )
    if not weekdays:
        return None, "Escolha pelo menos um dia de postagem."

    try:
        hour, minute = (
            int(part) for part in str(form.get("post_time") or DEFAULT_TIME.strftime("%H:%M")).split(":")[:2]
        )
        post_time = time(hour, minute)
    except ValueError:
        return None, "Horário inválido."

    develop_raw = (form.get("develop_on") or "").strip()
    develop_on = ss.parse_date(develop_raw)
    if develop_raw and not develop_on:
        return None, "Dia de desenvolvimento inválido."

    people = {}
    for field in ("owner_id", "designer_id", "editor_id", "approver_id"):
        value = (form.get(field) or "").strip() or None
        if value and value not in valid_user_ids:
            return None, "Pessoa inválida."
        people[field] = value

    return {
        "competence": competence,
        "counts": counts,
        "weekdays": weekdays,
        "post_time": post_time,
        "duplicate": duplicate,
        "save_defaults": form.get("save_defaults") == "1",
        "create_tasks": "1" in form.getlist("create_tasks")
        if "create_tasks" in form
        else True,
        "hashtags": ss.clean_text(form.get("hashtags"), 2000),
        "drive_folder_url": ss.clean_url(form.get("drive_folder_url")),
        "editorial_line_url": ss.clean_url(form.get("editorial_line_url")),
        "develop_on": develop_on,
        **people,
    }, None


def save_client_settings(cur, client_id, params, actor_id):
    counts = params["counts"]
    cur.execute(
        """
        INSERT INTO social_client_settings (
            client_id, video_count, static_count, carousel_count, stories_count, organic_count,
            weekdays, post_time, owner_id, designer_id, editor_id,
            hashtags, drive_folder_url, updated_by, updated_at
        )
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, now())
        ON CONFLICT (client_id) DO UPDATE SET
            video_count = EXCLUDED.video_count,
            static_count = EXCLUDED.static_count,
            carousel_count = EXCLUDED.carousel_count,
            stories_count = EXCLUDED.stories_count,
            organic_count = EXCLUDED.organic_count,
            weekdays = EXCLUDED.weekdays,
            post_time = EXCLUDED.post_time,
            owner_id = EXCLUDED.owner_id,
            designer_id = EXCLUDED.designer_id,
            editor_id = EXCLUDED.editor_id,
            hashtags = EXCLUDED.hashtags,
            drive_folder_url = EXCLUDED.drive_folder_url,
            updated_by = EXCLUDED.updated_by,
            updated_at = now()
        """,
        (
            str(client_id),
            counts["video"],
            counts["static"],
            counts["carousel"],
            counts["stories"],
            counts.get("organic", 0),
            params["weekdays"],
            params["post_time"],
            params.get("owner_id"),
            params.get("designer_id"),
            params.get("editor_id"),
            params.get("hashtags"),
            params.get("drive_folder_url"),
            actor_id,
        ),
    )


# ============================================================
# DISTRIBUIÇÃO DAS PEÇAS
# ============================================================


def format_sequence(counts):
    """
    Formatos intercalados (4 vídeos + 4 estáticos -> V E V E ...):
    cada formato se espalha de forma uniforme pelo mês.
    """
    slots = []
    order = list(ss.FORMATS)

    for fmt in order:
        count = counts.get(fmt, 0)
        for i in range(count):
            slots.append(((i + 0.5) / count, order.index(fmt), fmt))

    return [fmt for _, _, fmt in sorted(slots)]


def plan_slots(competence, weekdays, post_time, total):
    """Datas de postagem de `total` peças nos dias escolhidos do mês."""
    days = ss.month_days_on(competence, set(weekdays))

    if not days or total <= 0:
        return []

    if total <= len(days):
        picked = [days[(i * len(days)) // total] for i in range(total)]
    else:
        picked = sorted(days[i % len(days)] for i in range(total))

    return [datetime.combine(day, post_time, APP_TZ) for day in picked]


def _same_weekday_position(day, competence):
    """
    O mesmo "n-ésimo dia da semana" no novo mês (2ª terça -> 2ª terça).
    Se não existir (5ª terça), usa a última.
    """
    nth = (day.day - 1) // 7
    matches = ss.month_days_on(competence, {day.isoweekday()})
    return matches[min(nth, len(matches) - 1)]


def _previous_posts(cur, client_id, competence):
    previous = ss.add_months(competence, -1)
    start = datetime.combine(previous, time.min, APP_TZ)
    end = datetime.combine(competence, time.min, APP_TZ)
    cur.execute(
        """
        SELECT * FROM social_posts
        WHERE client_id = %s AND post_at >= %s AND post_at < %s
        ORDER BY post_at, number
        """,
        (str(client_id), start, end),
    )
    return cur.fetchall()


def plan_posts(cur, client_id, params):
    """Peças a criar: [{format, post_at, ...}] (sem número ainda)."""
    competence = params["competence"]
    base = {
        "owner_id": params.get("owner_id"),
        "designer_id": params.get("designer_id"),
        "editor_id": params.get("editor_id"),
        "approver_id": params.get("approver_id"),
        "hashtags": params.get("hashtags"),
    }

    if params.get("duplicate"):
        previous = _previous_posts(cur, client_id, competence)
        planned = []

        for row in previous:
            old_at = ss.local(row["post_at"])
            day = _same_weekday_position(old_at.date(), competence)
            planned.append(
                {
                    **base,
                    "format": row["format"],
                    "post_at": datetime.combine(
                        day, old_at.timetz().replace(tzinfo=None), APP_TZ
                    ),
                    "pillar": row["pillar"],
                    "origin": row["origin"],
                    "title": row["title"],
                    "cta": row["cta"],
                    "hashtags": row["hashtags"] or base["hashtags"],
                    "owner_id": str(row["owner_id"])
                    if row["owner_id"]
                    else base["owner_id"],
                    "designer_id": str(row["designer_id"])
                    if row["designer_id"]
                    else base["designer_id"],
                    "editor_id": str(row["editor_id"])
                    if row["editor_id"]
                    else base["editor_id"],
                    "approver_id": str(row["approver_id"])
                    if row["approver_id"]
                    else base["approver_id"],
                }
            )

        if planned:
            return planned, None

        if sum(params["counts"].values()) == 0:
            return None, "O mês anterior não tem peças para duplicar."

    formats = format_sequence(params["counts"])
    slots = plan_slots(
        competence, params["weekdays"], params["post_time"], len(formats)
    )

    return [
        {**base, "format": fmt, "post_at": post_at}
        for fmt, post_at in zip(formats, slots)
    ], None


def generate_month(client_id, params, actor_id):
    """
    Cria o cronograma, as peças (em Pauta, com códigos e datas) e, se
    pedido, a tarefa do cronograma. Retorna (calendar_id, resumo, erro).
    """
    with get_db_connection() as conn:
        with conn.cursor(row_factory=dict_row) as cur:
            result = _generate(cur, client_id, params, actor_id, "Gerar mês")
            if result[2]:
                return result
        conn.commit()

    return result


def _generate(cur, client_id, params, actor_id, source):
    """generate_month dentro de uma transação aberta (quem chama faz o commit)."""
    competence = params["competence"]

    if ss.find_calendar(client_id, competence, cur):
        return (
            None,
            None,
            (
                f"Já existe um cronograma de {ss.competence_name(competence)} "
                "para este cliente."
            ),
        )

    planned, error = plan_posts(cur, client_id, params)
    if error:
        return None, None, error

    develop_on = params.get("develop_on")
    if source == "Gerar mês" and (
        not develop_on or develop_on < ss.now_local().date()
    ):
        develop_on = manual_develop_on(competence)
    develop_on = develop_on or default_develop_on(competence)
    cur.execute(
        """
        INSERT INTO social_calendars
            (client_id, competence, status, editorial_line_url,
             owner_id, develop_on, created_by)
        VALUES (%s, %s, 'to_develop', %s, %s, %s, %s)
        RETURNING id
        """,
        (
            str(client_id),
            competence,
            params.get("editorial_line_url"),
            params.get("owner_id"),
            develop_on,
            actor_id,
        ),
    )
    calendar_id = str(cur.fetchone()["id"])
    ss._insert_event(
        cur,
        actor_id,
        "created",
        source,
        calendar_id=calendar_id,
        to_value="to_develop",
    )

    # Peças avulsas que já existiam no mês passam a ser do cronograma.
    start = datetime.combine(competence, time.min, APP_TZ)
    end = datetime.combine(ss.add_months(competence, 1), time.min, APP_TZ)
    cur.execute(
        """
        UPDATE social_posts SET calendar_id = %s
        WHERE client_id = %s AND calendar_id IS NULL
          AND post_at >= %s AND post_at < %s
        """,
        (calendar_id, str(client_id), start, end),
    )

    number = ss.next_number(cur, client_id, competence)
    for post in sorted(planned, key=lambda p: p["post_at"]):
        ss.insert_post(
            cur,
            {
                **post,
                "client_id": str(client_id),
                "calendar_id": calendar_id,
                "number": number,
                "code": ss.post_code(number, competence),
                "status": "pauta",
            },
            actor_id,
            comment=source,
        )
        number += 1

    if params.get("save_defaults"):
        save_client_settings(cur, client_id, params, actor_id)

    tasks, task_note = 0, None
    if params.get("create_tasks", True):
        tasks = ensure_calendar_task(cur, calendar_id, actor_id)
        if not tasks and not params.get("owner_id"):
            task_note = (
                "A tarefa do cronograma não foi criada: falta o social media "
                "responsável (defina no cadastro do cliente ou no cronograma)."
            )

    return (
        calendar_id,
        {"posts": len(planned), "tasks": tasks, "task_note": task_note},
        None,
    )


# ============================================================
# TAREFAS
# ============================================================


def fridays(first_day):
    return ss.month_days_on(first_day, {5})


def nth_business_day(first_day, n):
    """O Nº dia útil do mês (sem sábados, domingos e feriados)."""
    day = first_day
    count = 0
    while True:
        if ss.is_business_day(day):
            count += 1
            if count >= n:
                return day
        nxt = day + timedelta(days=1)
        if nxt.month != first_day.month:
            return day
        day = nxt


def business_days_before(day, count):
    """`count` dias úteis antes de `day`."""
    while count > 0:
        day -= timedelta(days=1)
        if ss.is_business_day(day):
            count -= 1
    return day


def routine_develop_on(competence, develop_day):
    """Dia de desenvolvimento da rotina: o Nº dia útil do mês anterior."""
    return nth_business_day(ss.add_months(competence, -1), int(develop_day))


def default_develop_on(competence, develop_day=None):
    """Sem dia do cliente: a 1ª sexta do mês anterior."""
    if develop_day:
        return routine_develop_on(competence, develop_day)
    return fridays(ss.add_months(competence, -1))[0]


def manual_develop_on(competence, develop_day=None, today=None):
    """
    Cronograma gerado na hora: o dia padrão, mas nunca antes de 3 dias
    úteis a partir de hoje (o dia padrão costuma já ter passado).
    """
    today = today or ss.now_local().date()
    minimum = business_due(
        datetime.combine(today, time.min), MANUAL_DEVELOP_BUSINESS_DAYS * 24
    ).date()
    return max(default_develop_on(competence, develop_day), minimum)


def routine_competences(today, develop_day):
    """
    Meses que a rotina cria hoje para um cliente: os que têm o prazo
    (dia útil do cronograma) entre hoje e os próximos
    ROUTINE_LEAD_BUSINESS_DAYS dias úteis. Prazo que já passou fica de
    fora (esse mês se gera à mão, em "Gerar mês").
    """
    first = ss.month_start(today)
    months = []
    for ahead in (1, 2, 3):
        competence = ss.add_months(first, ahead)
        due = routine_develop_on(competence, develop_day)
        if business_days_before(due, ROUTINE_LEAD_BUSINESS_DAYS) <= today <= due:
            months.append(competence)
    return months


def _due_at(day, now=None):
    """Prazo às 18h; prazo que já passou vira o próximo 18h possível."""
    now = now or ss.now_local()
    due = datetime.combine(day, TASK_DUE_TIME, APP_TZ)

    if due < now:
        due = datetime.combine(now.date(), TASK_DUE_TIME, APP_TZ)
        if due < now:
            due += timedelta(days=1)

    return due


def _create_task(
    cur,
    *,
    client_id,
    product_id,
    owner_id,
    approver_id,
    title,
    task_type,
    hours,
    due_at,
    description,
    needs_approval,
    actor_id,
    link,
    unplanned_reason=None,
    client_followup=False,
):
    requires = bool(needs_approval and approver_id and approver_id != owner_id)
    drive_url = None
    if link.get("post_id"):
        # Tarefa da peça já leva a pasta do Drive dela.
        cur.execute(
            "SELECT file_url FROM social_posts WHERE id = %s", (str(link["post_id"]),)
        )
        row = cur.fetchone()
        drive_url = (row["file_url"] if isinstance(row, dict) else row[0]) if row else None
    task_id = insert_task(
        cur,
        {
            "client_id": str(client_id),
            "assigned_to": owner_id,
            "assignee_ids": [owner_id],
            "title": title[:200],
            "description": description,
            "status": "pending",
            "priority": "medium",
            "task_type": task_type,
            "estimated_hours": Decimal(hours),
            "due_date": due_at,
            # Ajuste pedido: "Surgiu durante a semana · Solicitação de ajuste".
            "planning": "unplanned" if unplanned_reason else "planned",
            "unplanned_reason": unplanned_reason,
            "client_followup": client_followup,
            "requires_approval": requires,
            "approver_id": approver_id if requires else None,
            "product_id": product_id,
            "drive_url": drive_url,
            # Entrega planejada: é o que põe a tarefa no Sprint da semana do
            # prazo (o Sprint conta pela data planejada, não pelo prazo).
            "planned_due_date": due_at.astimezone(APP_TZ).date(),
        },
        actor_id,
    )
    cur.execute(
        """
        INSERT INTO social_task_links (task_id, calendar_id, post_id, kind)
        VALUES (%s, %s, %s, %s)
        """,
        (task_id, link.get("calendar_id"), link.get("post_id"), link["kind"]),
    )
    return task_id


def _calendar_row(cur, calendar_id):
    cur.execute(
        """
        SELECT c.id, c.client_id, c.competence, c.status, c.owner_id,
               c.develop_on, cl.name AS client_name,
               cs.calendar_task_hours
        FROM social_calendars c
        JOIN clients cl ON cl.id = c.client_id
        LEFT JOIN social_client_settings cs ON cs.client_id = c.client_id
        WHERE c.id = %s
        """,
        (str(calendar_id),),
    )
    return cur.fetchone()


def _calendar_tasks(cur, calendar_id, open_only=True):
    cur.execute(
        """
        SELECT t.id, t.status, t.requires_approval, t.approver_id,
               t.created_by, t.assigned_to, t.due_date
        FROM tasks t
        JOIN social_task_links l ON l.task_id = t.id
        WHERE l.calendar_id = %s AND l.kind = %s
          AND (NOT %s OR t.status <> ALL(%s))
        """,
        (
            str(calendar_id),
            CALENDAR_TASK,
            open_only,
            list(CLOSED_TASK_STATUSES),
        ),
    )
    return cur.fetchall()


def calendar_task_title(competence):
    return f"Cronograma de {ss.competence_name(competence)} · Social media"


def ensure_calendar_task(cur, calendar_id, actor_id=None):
    """
    Cria a tarefa "Cronograma de <mês>" para o responsável, se o
    cronograma ainda está sendo feito e não tem a tarefa. Retorna 1 ou 0.
    """
    row = _calendar_row(cur, calendar_id)
    if (
        not row
        or not row["owner_id"]
        or row["status"] not in CALENDAR_TASK_OPEN_STATUSES
        or _calendar_tasks(cur, calendar_id, open_only=False)
    ):
        return 0

    owner_id = str(row["owner_id"])
    month = ss.competence_name(row["competence"])
    _create_task(
        cur,
        client_id=row["client_id"],
        product_id=_social_product(cur),
        owner_id=owner_id,
        approver_id=None,
        title=calendar_task_title(row["competence"]),
        task_type="other",
        hours=str(row.get("calendar_task_hours") or CALENDAR_TASK_HOURS),
        due_at=_due_at(row["develop_on"] or ss.now_local().date()),
        description=(
            f"Desenvolver o cronograma de Social media de {month} "
            f"({row['client_name']}).\n\n"
            f"Cronograma: /social/cronogramas/{row['id']}\n\n"
            "Concluir esta tarefa leva o cronograma para a aprovação interna."
        ),
        needs_approval=False,
        actor_id=actor_id or owner_id,
        link={"calendar_id": str(row["id"]), "kind": CALENDAR_TASK},
    )
    return 1


def sync_calendar_task(cur, calendar_id, actor_id, owner=False, due=False):
    """
    Depois de mudar o cronograma (mesma transação), a tarefa acompanha:
      - foi para a aprovação interna ou adiante: conclui a tarefa aberta;
      - ainda em desenvolvimento: cria a tarefa se faltar e, se `owner`
        ou `due` mudaram no cronograma, leva a mudança para a tarefa.
    """
    from services.task_service import (
        _insert_events,
        _replace_assignees,
        _set_status,
        diff_events,
    )

    row = _calendar_row(cur, calendar_id)
    if not row:
        return

    open_tasks = _calendar_tasks(cur, calendar_id)

    if row["status"] not in CALENDAR_TASK_OPEN_STATUSES:
        for task in open_tasks:
            _set_status(
                cur,
                {
                    "id": str(task["id"]),
                    "status": task["status"],
                    "requires_approval": False,
                    "approver_id": None,
                    "created_by": task["created_by"],
                    "assigned_to": task["assigned_to"],
                },
                "completed",
                actor_id,
            )
        return

    if not open_tasks:
        ensure_calendar_task(cur, calendar_id, actor_id)
        return

    owner_id = str(row["owner_id"]) if owner and row["owner_id"] else None
    due_at = (
        datetime.combine(row["develop_on"], TASK_DUE_TIME, APP_TZ)
        if due and row["develop_on"]
        else None
    )

    for task in open_tasks:
        old = {
            "assigned_to": str(task["assigned_to"]),
            "assignee_ids": [str(task["assigned_to"])],
            "due_date": task["due_date"],
        }
        new = dict(old)
        if owner_id and owner_id != old["assigned_to"]:
            new["assigned_to"] = owner_id
            new["assignee_ids"] = [owner_id]
        if due_at and ss.local(task["due_date"]).date() != due_at.date():
            new["due_date"] = due_at

        events = diff_events(old, new)
        if not events:
            continue

        cur.execute(
            """
            UPDATE tasks
            SET assigned_to = %s, due_date = %s, updated_at = now()
            WHERE id = %s
            """,
            # A data planejada é travada no banco: só o prazo muda.
            (new["assigned_to"], new["due_date"], str(task["id"])),
        )
        if new["assigned_to"] != old["assigned_to"]:
            _replace_assignees(cur, str(task["id"]), new["assignee_ids"])
        _insert_events(cur, str(task["id"]), actor_id, events)


def _post_task_specs(post):
    """Tarefas da peça ao entrar em Design e edição."""
    label = post["title"] or post["format_label"]

    if post["format"] == "video":
        if post.get("editor_id"):
            yield (
                "post_edit",
                post["editor_id"],
                "creative",
                f"{post['code']} · Edição do vídeo: {label}",
            )
    elif post.get("designer_id"):
        yield (
            "post_design",
            post["designer_id"],
            "design",
            f"{post['code']} · Design: {label}",
        )


def sync_design_tasks(cur, post_id, actor_id):
    """
    Peça em Design e edição: cria a tarefa do designer/editor que ainda
    não existe (ex.: a pessoa foi escolhida depois de mudar a etapa).
    """
    post = ss.get_post(post_id, cur)
    if not post or post["status"] != "design":
        return 0
    return create_post_tasks(cur, post, actor_id)


def create_post_tasks(cur, post, actor_id):
    cur.execute(
        "SELECT kind FROM social_task_links WHERE post_id = %s",
        (post["id"],),
    )
    existing = {row["kind"] for row in cur.fetchall()}
    product_id = _social_product(cur)

    due_day = post.get("design_due") or max(
        post["post_date"] - timedelta(days=7), ss.now_local().date()
    )
    created = 0

    for kind, person, task_type, title in _post_task_specs(post):
        if kind in existing:
            continue

        lines = [
            f"Peça {post['code']} ({post['format_label']}) de {post['client_name']}.",
            f"Postagem: {post['post_at'].strftime('%d/%m/%Y %H:%M')}.",
        ]
        if post.get("file_url"):
            lines.append(f"Arquivo: {post['file_url']}")
        if post.get("edit_card_url"):
            lines.append(f"Card de edição: {post['edit_card_url']}")
        if post.get("edit_notes"):
            lines.append(f"\nOrientações para o criativo:\n{post['edit_notes']}")
        lines.append("\nConcluir esta tarefa leva a peça para a Revisão interna.")

        _create_task(
            cur,
            client_id=post["client_id"],
            product_id=product_id,
            owner_id=person,
            approver_id=None,
            title=title,
            task_type=task_type,
            hours="2",
            due_at=_due_at(due_day),
            description="\n".join(lines),
            needs_approval=False,
            actor_id=actor_id,
            link={"post_id": post["id"], "kind": kind},
        )
        created += 1

    return created


def business_due(start, hours):
    """
    Prazo de N horas contando só dias úteis: 24h = próximo dia útil no
    mesmo horário, 48h = dois dias úteis (sábado, domingo e feriados
    não contam).
    """
    due = start
    for _ in range(max(1, round(hours / 24))):
        due += timedelta(days=1)
        while not ss.is_business_day(due.date()):
            due += timedelta(days=1)
    return due


def create_adjust_task(cur, post, comment, actor_id, hours=ADJUST_TASK_HOURS, source="internal"):
    """
    Reprovação na Revisão interna: tarefa de ajuste para quem faz a peça
    (editor no vídeo, designer nos outros formatos), com prazo de 24h e
    o motivo na descrição. Concluir a tarefa devolve a peça para a
    Revisão interna (on_task_completed). Retorna 1 se criou, senão 0.
    """
    if post["format"] == "video":
        person = post.get("editor_id") or post.get("designer_id")
    else:
        person = post.get("designer_id") or post.get("editor_id")
    person = person or post.get("owner_id")
    if not person:
        return 0

    label = post["title"] or post["format_label"]
    lines = [
        f"Ajuste pedido {'pelo cliente' if source == 'client' else 'na Revisão interna'} "
        f"na peça {post['code']} "
        f"({post['format_label']}) de {post['client_name']}.",
        f"\nO que ajustar:\n{comment}",
        f"\nPostagem: {post['post_at'].strftime('%d/%m/%Y %H:%M')}.",
    ]
    for field, name in (
        ("file_url", "Pasta do Drive"),
        ("cover_link", "Capa"),
        ("video_url", "Vídeo"),
        ("edit_card_url", "Card de edição"),
    ):
        if post.get(field):
            lines.append(f"{name}: {post[field]}")
    lines.append("\nConcluir esta tarefa devolve a peça para a Revisão interna.")

    _create_task(
        cur,
        client_id=post["client_id"],
        product_id=_social_product(cur),
        owner_id=person,
        approver_id=None,
        title=f"{post['code']} · {'Ajuste do cliente' if source == 'client' else 'Ajuste'}: {label}",
        task_type="creative" if post["format"] == "video" else "design",
        hours="1",
        due_at=business_due(ss.now_local(), hours),
        description="\n".join(lines),
        needs_approval=False,
        actor_id=actor_id,
        link={"post_id": post["id"], "kind": "post_adjust"},
        unplanned_reason="adjustment_request",
    )
    return 1


def check_task_due(post_at, now=None):
    """Um dia útil depois da postagem, às 18h (nunca no passado)."""
    day = business_due(post_at.astimezone(APP_TZ), 24).date()
    return _due_at(day, now)


def _open_check_tasks(cur, post_id):
    cur.execute(
        """
        SELECT t.id, t.status, t.requires_approval, t.approver_id,
               t.created_by, t.assigned_to
        FROM tasks t
        JOIN social_task_links l ON l.task_id = t.id
        WHERE l.post_id = %s
          AND l.kind = %s
          AND t.status <> ALL(%s)
        """,
        (str(post_id), CHECK_TASK_KIND, list(CLOSED_TASK_STATUSES)),
    )
    return cur.fetchall()


def create_check_task(cur, post, actor_id):
    """
    Peça em Programado: tarefa para o responsável da peça
    conferir se o post foi para o feed. Retorna 1 se criou, senão 0.
    """
    person = post.get("owner_id")
    if not person or not post.get("post_at") or _open_check_tasks(cur, post["id"]):
        return 0

    label = post["title"] or post["format_label"]
    lines = [
        f"Peça {post['code']} ({post['format_label']}) de {post['client_name']}.",
        f"Postagem programada: {post['post_at'].astimezone(APP_TZ).strftime('%d/%m/%Y %H:%M')}.",
        "\nConfira no Instagram se o post foi para o feed.",
        "Concluir esta tarefa marca a peça como Publicada "
        "(o link do post pode ser colocado na peça).",
    ]

    _create_task(
        cur,
        client_id=post["client_id"],
        product_id=_social_product(cur),
        owner_id=person,
        approver_id=None,
        title=f"{post['code']} · Conferir no feed: {label}",
        task_type="other",
        hours="0.25",
        due_at=check_task_due(post["post_at"]),
        description="\n".join(lines),
        needs_approval=False,
        # Aprovação automática não tem autor: a tarefa sai em nome do responsável.
        actor_id=actor_id or person,
        link={"post_id": post["id"], "kind": CHECK_TASK_KIND},
    )
    return 1


def close_check_tasks(cur, post_id, actor_id, status="completed"):
    """Fecha a tarefa de conferir (peça publicada ou voltou de etapa)."""
    from services.task_service import _set_status

    for task in _open_check_tasks(cur, post_id):
        _set_status(
            cur,
            {
                "id": str(task["id"]),
                "status": task["status"],
                "requires_approval": False,
                "approver_id": None,
                "created_by": task["created_by"],
                "assigned_to": task["assigned_to"],
            },
            status,
            actor_id,
        )


def reschedule_check_task(cur, post_id, post_at):
    """A data da postagem mudou: o prazo da conferência acompanha."""
    due = check_task_due(post_at)
    for task in _open_check_tasks(cur, post_id):
        cur.execute(
            # A data planejada é travada no banco: só o prazo acompanha.
            "UPDATE tasks SET due_date = %s, updated_at = now() WHERE id = %s",
            (due, str(task["id"])),
        )


def _recording_tasks(cur, post_id):
    cur.execute(
        """
        SELECT t.id, t.status, t.requires_approval, t.approver_id,
               t.created_by, t.assigned_to, t.due_date
        FROM tasks t
        JOIN social_task_links l ON l.task_id = t.id
        WHERE l.post_id = %s AND l.kind = %s
        """,
        (str(post_id), RECORDING_TASK_KIND),
    )
    return cur.fetchall()


def recording_task_due(recording_day):
    """Conferir a gravação: no próximo dia útil depois dela, às 18h."""
    day = recording_day + timedelta(days=1)
    while not ss.is_business_day(day):
        day += timedelta(days=1)
    return _due_at(day)


def sync_recording_task(cur, post_id, actor_id, date_changed=True):
    """
    Peça de vídeo com prazo de gravação: tarefa para o responsável da
    peça acompanhar se a gravação foi feita, com prazo no dia da gravação.
    Mudou o prazo ou o responsável: a tarefa aberta acompanha. Tirou o
    prazo (ou deixou de ser vídeo): a tarefa aberta é cancelada.
    Retorna 1 se criou, senão 0.
    """
    from services.task_service import _replace_assignees, _set_status

    cur.execute(
        """
        SELECT p.id, p.client_id, p.code, p.title, p.format, p.status,
               p.post_at, p.owner_id, p.recording_due, p.edit_notes,
               c.name AS client_name, e.name AS editor_name
        FROM social_posts p
        JOIN clients c ON c.id = p.client_id
        LEFT JOIN users e ON e.id = p.editor_id
        WHERE p.id = %s
        """,
        (str(post_id),),
    )
    post = cur.fetchone()
    if not post:
        return 0

    tasks = _recording_tasks(cur, post_id)
    open_tasks = [t for t in tasks if t["status"] not in CLOSED_TASK_STATUSES]
    wanted = post["format"] == "video" and post["recording_due"] and post["owner_id"]

    if not wanted:
        for task in open_tasks:
            _set_status(
                cur,
                {
                    "id": str(task["id"]),
                    "status": task["status"],
                    "requires_approval": False,
                    "approver_id": None,
                    "created_by": task["created_by"],
                    "assigned_to": task["assigned_to"],
                },
                "cancelled",
                actor_id,
            )
        return 0

    due = recording_task_due(post["recording_due"])
    owner = str(post["owner_id"])

    if open_tasks:
        for task in open_tasks:
            # A data planejada é travada no banco: só o prazo acompanha, e
            # só quando a data da gravação mudou (senão vale a renovação).
            if date_changed:
                cur.execute(
                    "UPDATE tasks SET due_date = %s WHERE id = %s",
                    (due, str(task["id"])),
                )
            cur.execute(
                "UPDATE tasks SET assigned_to = %s, updated_at = now() WHERE id = %s",
                (owner, str(task["id"])),
            )
            if str(task["assigned_to"]) != owner:
                _replace_assignees(cur, str(task["id"]), [owner])
        return 0

    if any(t["status"] == "completed" for t in tasks):
        return 0

    label = post["title"] or ss.FORMATS.get(post["format"], post["format"])
    lines = [
        f"Peça {post['code']} (Vídeo/Reels) de {post['client_name']}.",
        f"Gravação prevista para {post['recording_due'].strftime('%d/%m/%Y')}.",
        f"Postagem: {post['post_at'].astimezone(APP_TZ).strftime('%d/%m/%Y %H:%M')}.",
    ]
    if post.get("editor_name"):
        lines.append(f"Editor do vídeo: {post['editor_name']}.")
    if post.get("edit_notes"):
        lines.append(f"\nOrientações para o criativo:\n{post['edit_notes']}")
    lines.append(
        "\nConfira se a gravação foi feita e se o material chegou para a edição. "
        "Se não chegou, cobre o cliente e use Renovar com a nova data: a tarefa "
        "continua aberta até o material chegar."
    )

    _create_task(
        cur,
        client_id=post["client_id"],
        product_id=_social_product(cur),
        owner_id=owner,
        approver_id=None,
        title=f"{post['code']} · Acompanhar gravação: {label}",
        task_type="other",
        hours="0.25",
        due_at=due,
        description="\n".join(lines),
        needs_approval=False,
        actor_id=actor_id or owner,
        link={"post_id": str(post["id"]), "kind": RECORDING_TASK_KIND},
        client_followup=True,
    )
    return 1


def _open_post_tasks(cur, post_id):
    cur.execute(
        """
        SELECT t.id, t.status, t.requires_approval, t.approver_id,
               t.created_by, t.assigned_to
        FROM tasks t
        JOIN social_task_links l ON l.task_id = t.id
        WHERE l.post_id = %s
          AND l.kind = ANY(%s)
          AND t.status <> ALL(%s)
        """,
        (post_id, list(POST_TASK_KINDS), list(CLOSED_TASK_STATUSES)),
    )
    return cur.fetchall()


def sync_post_tasks(cur, post, old, new, actor_id, comment=None):
    """
    Chamado ao mudar a etapa da peça (mesma transação):
      - entrou em Design e edição: cria as tarefas de designer/editor;
      - passou de Design e edição: conclui as tarefas abertas da peça.
    Retorna quantas tarefas foram criadas.
    """
    design = ss.status_index("design")
    created = 0

    if new == "design" and ss.status_index(old) < design:
        created = create_post_tasks(cur, post, actor_id)

    leaving_design = ss.status_index(new) > design >= 0 and ss.status_index(old) <= design
    # Saiu de Ajustes sem a tarefa concluída (ex.: "Ajuste enviado ao
    # cliente"): a tarefa de ajuste fecha junto.
    leaving_adjustments = old == "adjustments" and new != "adjustments"

    if new == "adjustments" and old != "adjustments":
        created += create_adjust_task(
            cur,
            post,
            comment or "Veja o pedido no histórico da peça.",
            actor_id,
            hours=CLIENT_ADJUST_TASK_HOURS,
            source="client",
        )

    # Chegou ao Design e edição (ou além): a gravação já aconteceu.
    if ss.status_index(new) >= design >= 0:
        from services.task_service import _set_status as _close

        for task in _recording_tasks(cur, post["id"]):
            if task["status"] not in CLOSED_TASK_STATUSES:
                _close(
                    cur,
                    {
                        "id": str(task["id"]),
                        "status": task["status"],
                        "requires_approval": False,
                        "approver_id": None,
                        "created_by": task["created_by"],
                        "assigned_to": task["assigned_to"],
                    },
                    "completed",
                    actor_id,
                )

    if new == "scheduled" and old != "scheduled":
        created += create_check_task(cur, post, actor_id)
    elif old == "scheduled" and new != "scheduled":
        close_check_tasks(
            cur,
            post["id"],
            actor_id,
            "completed" if new == "published" else "cancelled",
        )

    if leaving_design or leaving_adjustments:
        from services.task_service import _set_status

        for task in _open_post_tasks(cur, post["id"]):
            _set_status(
                cur,
                {
                    "id": str(task["id"]),
                    "status": task["status"],
                    "requires_approval": False,
                    "approver_id": None,
                    "created_by": task["created_by"],
                    "assigned_to": task["assigned_to"],
                },
                "completed",
                actor_id,
            )

    return created


def on_task_completed(conn, task_id, actor_id):
    """
    Uma tarefa foi concluída (status 'completed'). Se é a última tarefa
    aberta de design/edição de uma peça em "Design e edição", a peça vai
    para a Revisão interna.
    """
    with conn.cursor(row_factory=dict_row) as cur:
        if _calendar_task_completed(cur, task_id, actor_id):
            return True

        if _check_task_completed(cur, task_id, actor_id):
            return True

        cur.execute(
            """
            SELECT l.post_id, p.status
            FROM social_task_links l
            JOIN social_posts p ON p.id = l.post_id
            WHERE l.task_id = %s AND l.kind = ANY(%s)
            """,
            (str(task_id), list(POST_TASK_KINDS)),
        )
        row = cur.fetchone()

        # Design e edição (tarefas de design ou ajuste da revisão interna) ou
        # Ajustes (ajuste pedido pelo cliente): tudo feito, volta para a
        # Revisão interna.
        if not row or row["status"] not in ("design", "adjustments"):
            return False

        if _open_post_tasks(cur, row["post_id"]):
            return False

        cur.execute(
            """
            UPDATE social_posts
            SET status = 'internal_review',
                status_changed_at = now(),
                updated_at = now(),
                client_since = NULL,
                adjust_source = NULL
            WHERE id = %s AND status = %s
            RETURNING (SELECT adjust_source FROM social_posts WHERE id = %s) AS source
            """,
            (row["post_id"], row["status"], row["post_id"]),
        )
        updated = cur.fetchone() if cur.rowcount else None
        if updated:
            ss._insert_event(
                cur,
                actor_id,
                "status_changed",
                (
                    "Ajuste interno feito."
                    if updated["source"] == "internal"
                    else "Ajuste do cliente feito."
                )
                if row["status"] == "adjustments"
                else "Tarefas de design/edição concluídas.",
                post_id=str(row["post_id"]),
                from_value=row["status"],
                to_value="internal_review",
            )
        return True


def _check_task_completed(cur, task_id, actor_id):
    """Conferiu no feed: a peça programada vira Publicada."""
    cur.execute(
        """
        SELECT l.post_id, p.status
        FROM social_task_links l
        JOIN social_posts p ON p.id = l.post_id
        WHERE l.task_id = %s AND l.kind = %s
        """,
        (str(task_id), CHECK_TASK_KIND),
    )
    row = cur.fetchone()
    if not row:
        return False

    if row["status"] in ("approved", "scheduled"):
        cur.execute(
            """
            UPDATE social_posts
            SET status = 'published',
                published_at = now(),
                status_changed_at = now(),
                updated_at = now()
            WHERE id = %s AND status IN ('approved', 'scheduled')
            """,
            (row["post_id"],),
        )
        if cur.rowcount:
            ss._insert_event(
                cur,
                actor_id,
                "status_changed",
                "Conferido no feed.",
                post_id=str(row["post_id"]),
                from_value=row["status"],
                to_value="published",
            )
    return True


def _calendar_task_completed(cur, task_id, actor_id):
    """Concluir a tarefa do cronograma leva-o para a aprovação interna."""
    cur.execute(
        """
        SELECT c.id, c.status
        FROM social_task_links l
        JOIN social_calendars c ON c.id = l.calendar_id
        WHERE l.task_id = %s AND l.kind = %s
        """,
        (str(task_id), CALENDAR_TASK),
    )
    row = cur.fetchone()
    if not row or row["status"] not in CALENDAR_TASK_OPEN_STATUSES:
        return False

    cur.execute(
        """
        UPDATE social_calendars
        SET status = 'internal_review', status_changed_at = now(),
            updated_at = now()
        WHERE id = %s AND status = ANY(%s)
        """,
        (row["id"], list(CALENDAR_TASK_OPEN_STATUSES)),
    )
    if cur.rowcount:
        ss._insert_event(
            cur,
            actor_id,
            "status_changed",
            "Tarefa do cronograma concluída.",
            calendar_id=str(row["id"]),
            from_value=row["status"],
            to_value="internal_review",
        )
    return True


# ============================================================
# ROTINA MENSAL (dia do cronograma de cada cliente)
# ============================================================

_last_routine_run = None


def list_routine_clients():
    """
    Clientes de Social media (produto no cadastro ou padrões salvos),
    com o dia do cronograma e o responsável.
    """
    with get_db_connection() as conn:
        with conn.cursor(row_factory=dict_row) as cur:
            cur.execute(
                """
                SELECT c.id, c.name, s.develop_day, s.calendar_task_hours,
                       u.id AS owner_id, u.name AS owner_name
                FROM clients c
                LEFT JOIN social_client_settings s ON s.client_id = c.id
                LEFT JOIN LATERAL (
                    SELECT cp.responsible_user_id
                    FROM client_products cp
                    JOIN products p ON p.id = cp.product_id
                    WHERE cp.client_id = c.id
                      AND (p.default_role = 'social_media'
                           OR lower(p.name) LIKE '%%social%%')
                    LIMIT 1
                ) sp ON TRUE
                LEFT JOIN users u
                       ON u.id = COALESCE(s.owner_id, sp.responsible_user_id)
                WHERE c.is_active
                  AND (s.client_id IS NOT NULL OR EXISTS (
                      SELECT 1 FROM client_products cp
                      JOIN products p ON p.id = cp.product_id
                      WHERE cp.client_id = c.id
                        AND (p.default_role = 'social_media'
                             OR lower(p.name) LIKE '%%social%%')
                  ))
                ORDER BY s.develop_day NULLS LAST, lower(c.name)
                """
            )
            rows = cur.fetchall()

    return [
        {
            "id": str(row["id"]),
            "name": row["name"],
            "develop_day": row["develop_day"],
            "hours": row["calendar_task_hours"],
            "owner_id": str(row["owner_id"]) if row["owner_id"] else None,
            "owner_name": row["owner_name"],
        }
        for row in rows
    ]


def parse_develop_day(value):
    """'' -> (None, None); '5' -> (5, None); inválido -> (None, erro)."""
    raw = str(value or "").strip()
    if not raw:
        return None, None
    if not raw.isdigit() or not 1 <= int(raw) <= MAX_DEVELOP_BUSINESS_DAY:
        return None, f"O dia útil do cronograma vai de 1 a {MAX_DEVELOP_BUSINESS_DAY}."
    return int(raw), None


def parse_calendar_hours(value):
    """Horas da tarefa do cronograma: '' -> padrão; '6' ou '1,5' -> Decimal."""
    raw = str(value or "").strip().replace(",", ".")
    if not raw:
        return None, None
    try:
        hours = Decimal(raw)
    except Exception:  # noqa: BLE001
        return None, "Horas inválidas."
    if not Decimal("0.25") <= hours <= Decimal("40"):
        return None, "As horas vão de 0,25 a 40."
    return hours, None


def save_develop_days(days, actor_id, hours=None, owners=None):
    """
    {client_id: dia ou None}: grava o dia útil do cronograma de cada
    cliente; `hours` ({client_id: horas ou None}) e `owners`
    ({client_id: social media ou None}) junto, quando vierem.
    """
    hours = hours or {}
    owners = owners or {}
    with get_db_connection() as conn:
        with conn.cursor() as cur:
            for client_id, day in days.items():
                cur.execute(
                    """
                    INSERT INTO social_client_settings
                        (client_id, develop_day, calendar_task_hours, owner_id,
                         updated_by, updated_at)
                    VALUES (%s, %s, %s, %s, %s, now())
                    ON CONFLICT (client_id) DO UPDATE SET
                        develop_day = EXCLUDED.develop_day,
                        calendar_task_hours = EXCLUDED.calendar_task_hours,
                        owner_id = COALESCE(EXCLUDED.owner_id, social_client_settings.owner_id),
                        updated_by = EXCLUDED.updated_by,
                        updated_at = now()
                    WHERE social_client_settings.develop_day
                              IS DISTINCT FROM EXCLUDED.develop_day
                       OR social_client_settings.calendar_task_hours
                              IS DISTINCT FROM EXCLUDED.calendar_task_hours
                       OR (EXCLUDED.owner_id IS NOT NULL
                           AND social_client_settings.owner_id
                               IS DISTINCT FROM EXCLUDED.owner_id)
                    """,
                    (client_id, day, hours.get(client_id), owners.get(client_id), actor_id),
                )
        conn.commit()


def _routine_params(cur, row, competence, approver_id):
    return {
        "competence": competence,
        "counts": {
            "video": row["video_count"],
            "static": row["static_count"],
            "carousel": row["carousel_count"],
            "stories": row["stories_count"],
            "organic": row.get("organic_count") or 0,
        },
        "weekdays": sorted(row["weekdays"] or DEFAULT_WEEKDAYS),
        "post_time": row["post_time"],
        "duplicate": False,
        "save_defaults": False,
        "create_tasks": True,
        "hashtags": row["hashtags"],
        "drive_folder_url": row["drive_folder_url"],
        "editorial_line_url": None,
        "develop_on": routine_develop_on(competence, row["develop_day"]),
        "owner_id": str(row["owner_id"])
        if row["owner_id"]
        else _client_social_responsible(cur, row["client_id"]),
        "designer_id": str(row["designer_id"]) if row["designer_id"] else None,
        "editor_id": str(row["editor_id"]) if row["editor_id"] else None,
        "approver_id": approver_id,
    }


def run_calendar_routine(today=None, force=False):
    """
    Cria os cronogramas (e as tarefas) dos clientes com dia do
    cronograma. Roda na rotina diária, ao abrir as telas do módulo e a
    lista de tarefas (no máximo uma vez por minuto) e ao salvar os dias.
    Cada mês de cada cliente é criado uma vez só: excluir o cronograma
    não o traz de volta. Retorna quantos cronogramas foram criados.
    """
    global _last_routine_run
    now = ss.now_local()
    if (
        not force
        and _last_routine_run
        and (now - _last_routine_run).total_seconds() < 60
    ):
        return 0
    _last_routine_run = now
    today = today or now.date()
    created = 0

    with get_db_connection() as conn:
        with conn.cursor(row_factory=dict_row) as cur:
            cur.execute(
                """
                SELECT s.*
                FROM social_client_settings s
                JOIN clients c ON c.id = s.client_id
                WHERE s.develop_day IS NOT NULL
                  AND (c.is_active OR c.status = 'draft')
                """
            )
            rows = cur.fetchall()
            approver_id = get_default_approver_id(cur)

            for row in rows:
                for competence in routine_competences(today, row["develop_day"]):
                    cur.execute("SAVEPOINT social_routine")
                    try:
                        created += _routine_month(cur, row, competence, approver_id)
                    except Exception as exc:  # noqa: BLE001
                        cur.execute("ROLLBACK TO SAVEPOINT social_routine")
                        print(f"ERRO NA ROTINA DE CRONOGRAMAS: {exc}")
                    else:
                        cur.execute("RELEASE SAVEPOINT social_routine")
        conn.commit()

    return created


def _routine_month(cur, row, competence, approver_id):
    client_id = str(row["client_id"])
    cur.execute(
        """
        INSERT INTO social_calendar_routine_runs (client_id, competence)
        VALUES (%s, %s)
        ON CONFLICT DO NOTHING
        """,
        (client_id, competence),
    )
    if not cur.rowcount:
        return 0

    existing = ss.find_calendar(client_id, competence, cur)
    if existing:
        # Cronograma feito à mão antes da rotina: só garante a tarefa.
        calendar_id = existing
        ensure_calendar_task(cur, calendar_id)
        created = 0
    else:
        params = _routine_params(cur, row, competence, approver_id)
        calendar_id, _, error = _generate(
            cur,
            client_id,
            params,
            None,
            f"Criado automaticamente ({row['develop_day']}º dia útil do cliente)",
        )
        if error:
            raise RuntimeError(error)
        created = 1

    cur.execute(
        """
        UPDATE social_calendar_routine_runs SET calendar_id = %s
        WHERE client_id = %s AND competence = %s
        """,
        (calendar_id, client_id, competence),
    )
    return created


def sync_post_drive(cur, post_id, old_url, new_url):
    """A pasta do Drive da peça mudou: as tarefas abertas dela acompanham."""
    if not new_url or new_url == old_url:
        return
    cur.execute(
        """
        UPDATE tasks t SET drive_url = %s, updated_at = now()
        FROM social_task_links l
        WHERE l.task_id = t.id AND l.post_id = %s
          AND t.status <> ALL(%s)
          AND (t.drive_url IS NULL OR t.drive_url = %s)
        """,
        (new_url, str(post_id), list(CLOSED_TASK_STATUSES), old_url or ""),
    )


def latest_adjust_task_id(post_id):
    """A tarefa de ajuste aberta mais recente da peça (para abrir logo depois)."""
    with get_db_connection() as conn:
        with conn.cursor(row_factory=dict_row) as cur:
            cur.execute(
                """
                SELECT t.id
                FROM social_task_links l
                JOIN tasks t ON t.id = l.task_id
                WHERE l.post_id = %s AND l.kind = 'post_adjust'
                  AND t.status <> ALL(%s)
                ORDER BY t.created_at DESC
                LIMIT 1
                """,
                (str(post_id), list(CLOSED_TASK_STATUSES)),
            )
            row = cur.fetchone()
    return str(row["id"]) if row else None


def task_social_link(task_id):
    """Peça ou cronograma do Social media ligado à tarefa (para a tela da tarefa)."""
    with get_db_connection() as conn:
        with conn.cursor(row_factory=dict_row) as cur:
            cur.execute(
                """
                SELECT l.post_id, l.calendar_id, p.code, p.title,
                       c.competence
                FROM social_task_links l
                LEFT JOIN social_posts p ON p.id = l.post_id
                LEFT JOIN social_calendars c ON c.id = l.calendar_id
                WHERE l.task_id = %s
                LIMIT 1
                """,
                (str(task_id),),
            )
            row = cur.fetchone()
    if not row:
        return None
    if row["post_id"] and row["code"]:
        return {
            "kind": "post",
            "url": f"/social/pecas/{row['post_id']}",
            "label": row["code"] + (f" · {row['title']}" if row["title"] else ""),
        }
    if row["calendar_id"] and row["competence"]:
        return {
            "kind": "calendar",
            "url": f"/social/cronogramas/{row['calendar_id']}",
            "label": f"Cronograma de {ss.competence_name(row['competence'])}",
        }
    return None


def linked_tasks(calendar_id=None, post_id=None):
    """Tarefas vinculadas a um cronograma ou peça (para mostrar na tela)."""
    column = "l.post_id" if post_id else "l.calendar_id"
    value = str(post_id or calendar_id)

    with get_db_connection() as conn:
        with conn.cursor(row_factory=dict_row) as cur:
            cur.execute(
                f"""
                SELECT t.id, t.title, t.status, t.due_date,
                       u.name AS assignee_name, l.kind
                FROM social_task_links l
                JOIN tasks t ON t.id = l.task_id
                LEFT JOIN users u ON u.id = t.assigned_to
                WHERE {column} = %s
                ORDER BY t.due_date
                """,
                (value,),
            )
            rows = cur.fetchall()

    from services.task_service import TASK_STATUS_LABELS

    return [
        {
            "id": str(row["id"]),
            "title": row["title"],
            "status": row["status"],
            "status_label": TASK_STATUS_LABELS.get(row["status"], row["status"]),
            "due_date": ss.local(row["due_date"]),
            "assignee_name": row["assignee_name"],
            "kind": row["kind"],
        }
        for row in rows
    ]


def create_missing_calendar_task(calendar, actor_id):
    """Botão "Criar a tarefa" na tela do cronograma. Retorna (criadas, aviso)."""
    if not calendar.get("owner_id"):
        return 0, "Defina o responsável pelo cronograma para criar a tarefa."
    if calendar["status"] not in CALENDAR_TASK_OPEN_STATUSES:
        return 0, "O cronograma já passou do desenvolvimento."

    with get_db_connection() as conn:
        with conn.cursor(row_factory=dict_row) as cur:
            created = ensure_calendar_task(cur, calendar["id"], actor_id)
        conn.commit()

    return created, None


def first_competence_choices(today=None):
    """Meses oferecidos no Gerar mês: o atual e os 3 seguintes."""
    today = today or ss.now_local().date()
    first = ss.month_start(today)
    return [
        {"value": m.strftime("%Y-%m"), "label": ss.competence_name(m)}
        for m in (ss.add_months(first, i) for i in range(0, 4))
    ]


def default_competence(today=None):
    today = today or ss.now_local().date()
    return ss.add_months(ss.month_start(today), 1)
