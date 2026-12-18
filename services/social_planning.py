"""
Social Media: "Gerar mês" (cronograma + peças), padrões do cliente e
integração com o módulo de Tarefas.

Tarefas criadas aqui são tarefas comuns do Hub (cliente, produto Social
media, prazo às 18h, "Planejada"): aparecem na lista, nos filtros por
pessoa e no Sprint. O vínculo com o módulo fica em social_task_links.

Playbook (mês anterior à competência):
  1ª sexta   Planejamento e linha editorial    (entrega: aprovação)
  2ª sexta   Legendas e criativos              (entrega: aprovação)
  3ª sexta   Aprovação com o cliente
  última     Programação das postagens         (entrega: aprovação)
  e, no mês da competência, 1ª sexta: Check-in de insights e crescimento.
"""

from datetime import datetime, time, timedelta
from decimal import Decimal

from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from services import social_service as ss
from services.auth_service import get_db_connection
from services.task_service import APP_TZ, insert_task

DEFAULT_COUNTS = {"video": 4, "static": 4, "carousel": 0, "stories": 0}
DEFAULT_WEEKDAYS = [2, 4]  # terça e quinta
DEFAULT_TIME = time(18, 0)
MAX_PER_FORMAT = 60

APPROVER_KEY = "social_default_approver_id"
DEFAULT_APPROVER_NAME = "ester"

TASK_DUE_TIME = time(18, 0)

# kind -> (título, tipo da tarefa, horas, entrega com aprovação)
PLAYBOOK = (
    ("planning", "Planejamento e linha editorial", "other", "2", True),
    ("captions", "Legendas e criativos", "creative", "4", True),
    ("approval", "Aprovação do cronograma com o cliente", "other", "1", False),
    ("scheduling", "Programação das postagens", "other", "1", True),
)
CHECKIN = ("checkin", "Check-in de insights e crescimento", "report", "1", False)

POST_TASK_KINDS = ("post_design", "post_edit")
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
        }

    return {
        "saved": True,
        "counts": {
            "video": row["video_count"],
            "static": row["static_count"],
            "carousel": row["carousel_count"],
            "stories": row["stories_count"],
        },
        "weekdays": sorted(row["weekdays"] or DEFAULT_WEEKDAYS),
        "post_time": row["post_time"].strftime("%H:%M"),
        "owner_id": str(row["owner_id"]) if row["owner_id"] else responsible,
        "designer_id": str(row["designer_id"]) if row["designer_id"] else None,
        "editor_id": str(row["editor_id"]) if row["editor_id"] else None,
        "approver_id": approver,
        "hashtags": row["hashtags"],
        "drive_folder_url": row["drive_folder_url"],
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
            int(part) for part in str(form.get("post_time") or "18:00").split(":")[:2]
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
            client_id, video_count, static_count, carousel_count, stories_count,
            weekdays, post_time, owner_id, designer_id, editor_id,
            hashtags, drive_folder_url, updated_by, updated_at
        )
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, now())
        ON CONFLICT (client_id) DO UPDATE SET
            video_count = EXCLUDED.video_count,
            static_count = EXCLUDED.static_count,
            carousel_count = EXCLUDED.carousel_count,
            stories_count = EXCLUDED.stories_count,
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
    pedido, as tarefas do playbook. Retorna (calendar_id, resumo, erro).
    """
    competence = params["competence"]

    with get_db_connection() as conn:
        with conn.cursor(row_factory=dict_row) as cur:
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

            develop_on = params.get("develop_on") or playbook_dues(competence)[
                "planning"
            ]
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
                "Gerar mês",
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
                    comment="Gerar mês",
                )
                number += 1

            if params.get("save_defaults"):
                save_client_settings(cur, client_id, params, actor_id)

            tasks, task_note = 0, None
            if params.get("create_tasks", True):
                tasks, task_note = create_playbook_tasks(
                    cur,
                    client_id,
                    calendar_id,
                    competence,
                    params.get("owner_id"),
                    params.get("approver_id"),
                    actor_id,
                )

        conn.commit()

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


def playbook_dues(competence):
    """{kind: data} dos prazos do playbook (sextas do mês anterior)."""
    previous = fridays(ss.add_months(competence, -1))
    return {
        "planning": previous[0],
        "captions": previous[1],
        "approval": previous[2],
        "scheduling": previous[-1],
        "checkin": fridays(competence)[0],
    }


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
):
    requires = bool(needs_approval and approver_id and approver_id != owner_id)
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
            "planning": "planned",
            "requires_approval": requires,
            "approver_id": approver_id if requires else None,
            "product_id": product_id,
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


def create_playbook_tasks(
    cur, client_id, calendar_id, competence, owner_id, approver_id, actor_id
):
    """As 4 tarefas do playbook + o Check-in. Retorna (quantas, aviso)."""
    if not owner_id:
        return 0, (
            "As tarefas não foram criadas: o cliente não tem social media "
            "responsável (defina no cadastro do cliente ou no Gerar mês)."
        )

    product_id = _social_product(cur)
    cur.execute(
        "SELECT kind FROM social_task_links WHERE calendar_id = %s AND post_id IS NULL",
        (calendar_id,),
    )
    existing = {row["kind"] for row in cur.fetchall()}
    cur.execute("SELECT name FROM clients WHERE id = %s", (str(client_id),))
    client_name = cur.fetchone()["name"]

    dues = playbook_dues(competence)
    month = ss.competence_name(competence)
    label = ss.competence_label(competence)
    created = 0

    for kind, title, task_type, hours, needs_approval in (*PLAYBOOK, CHECKIN):
        if kind in existing:
            continue

        _create_task(
            cur,
            client_id=client_id,
            product_id=product_id,
            owner_id=owner_id,
            approver_id=approver_id,
            title=f"{title} · Social {label}",
            task_type=task_type,
            hours=hours,
            due_at=_due_at(dues[kind]),
            description=(
                f"{title} do cronograma de Social media de {month} "
                f"({client_name}).\n\nCriada pelo módulo Social media."
            ),
            needs_approval=needs_approval,
            actor_id=actor_id,
            link={"calendar_id": calendar_id, "kind": kind},
        )
        created += 1

    return created, None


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


def sync_post_tasks(cur, post, old, new, actor_id):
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

    if ss.status_index(new) > design >= 0 and ss.status_index(old) <= design:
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

        if not row or row["status"] != "design":
            return False

        if _open_post_tasks(cur, row["post_id"]):
            return False

        cur.execute(
            """
            UPDATE social_posts
            SET status = 'internal_review',
                status_changed_at = now(),
                updated_at = now()
            WHERE id = %s AND status = 'design'
            """,
            (row["post_id"],),
        )
        if cur.rowcount:
            ss._insert_event(
                cur,
                actor_id,
                "status_changed",
                "Tarefas de design/edição concluídas.",
                post_id=str(row["post_id"]),
                from_value="design",
                to_value="internal_review",
            )
        return True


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


def create_missing_playbook_tasks(calendar, owner_id, actor_id):
    """Botão "Criar tarefas do mês" na tela do cronograma."""
    with get_db_connection() as conn:
        with conn.cursor(row_factory=dict_row) as cur:
            approver_id = get_default_approver_id(cur)
            owner = owner_id or _client_social_responsible(cur, calendar["client_id"])
            created, note = create_playbook_tasks(
                cur,
                calendar["client_id"],
                calendar["id"],
                calendar["competence"],
                owner,
                approver_id,
                actor_id,
            )
        conn.commit()

    return created, note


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
