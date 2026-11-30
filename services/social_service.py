"""
Módulo de Social Media: cronogramas mensais, peças, histórico de
aprovação e as regras do Kanban das peças.

A data de postagem (post_at) é a fonte da verdade: o mês (competência)
e a semana de cada peça saem dela, nunca de texto.

O "Gerar mês" e a integração com Tarefas ficam em social_planning.py.
"""

import calendar as calmod
from datetime import date, datetime, time, timedelta

from psycopg.rows import dict_row

from services.auth_service import get_db_connection
from services.task_service import APP_TZ, is_uuid


# ============================================================
# DOMÍNIO
# ============================================================

# Ordem das colunas do Kanban.
POST_STATUSES = {
    "pauta": "Pauta",
    "script": "Roteiro e copy",
    "recording": "Gravação",
    "design": "Design e edição",
    "internal_review": "Revisão interna",
    "client": "Com o cliente",
    "adjustments": "Ajustes",
    "approved": "Aprovado/Programado",
    "published": "Publicado",
}
STATUS_ORDER = list(POST_STATUSES)

FORMATS = {
    "static": "Estático",
    "carousel": "Carrossel",
    "video": "Vídeo/Reels",
    "stories": "Stories",
}
FORMAT_ICONS = {
    "static": "bi-image",
    "carousel": "bi-images",
    "video": "bi-camera-reels",
    "stories": "bi-phone",
}

PILLARS = {
    "authority": "Autoridade",
    "connection": "Conexão",
    "social_proof": "Prova social",
    "offer": "Oferta/Conversão",
    "seasonal": "Data comemorativa",
    "backstage": "Bastidores",
}

ORIGINS = {
    "organic": "Orgânico",
    "paid": "Tráfego pago",
    "both": "Ambos",
}

CALENDAR_STATUSES = {
    "draft": "Rascunho",
    "internal_review": "Em revisão interna",
    "sent": "Enviado ao cliente",
    "adjusting": "Ajustes",
    "approved": "Aprovado",
}

EVENT_KINDS = {
    "sent_to_client": "Enviado ao cliente",
    "client_requested_changes": "Cliente pediu ajuste",
    "changes_sent": "Ajuste enviado",
    "client_approved": "Aprovado pelo cliente",
    "internal_approved": "Aprovado internamente",
    "internal_rejected": "Reprovado internamente",
}

# Prazo interno que vale em cada etapa (alerta de atraso no card).
STAGE_DUE_FIELD = {
    "script": "script_due",
    "recording": "recording_due",
    "design": "design_due",
    "internal_review": "client_due",
}

# Quem pode mexer no módulo. Os demais (ex.: gestor de tráfego) só veem.
EDIT_ROLES = {"admin", "coordenador", "manager", "social_media", "designer"}
# Quem decide a revisão interna quando a peça não tem aprovador.
FALLBACK_APPROVER_ROLES = {"admin", "coordenador", "manager"}

MONTH_ABBR = (
    "JAN",
    "FEV",
    "MAR",
    "ABR",
    "MAI",
    "JUN",
    "JUL",
    "AGO",
    "SET",
    "OUT",
    "NOV",
    "DEZ",
)
MONTH_NAMES = (
    "janeiro",
    "fevereiro",
    "março",
    "abril",
    "maio",
    "junho",
    "julho",
    "agosto",
    "setembro",
    "outubro",
    "novembro",
    "dezembro",
)
WEEKDAY_NAMES = {
    1: "Segunda",
    2: "Terça",
    3: "Quarta",
    4: "Quinta",
    5: "Sexta",
    6: "Sábado",
    7: "Domingo",
}

MAX_TEXT = 20000
MAX_URL = 2000
MAX_COMMENT = 2000

# Atalhos de período (sempre calculados pela data de hoje).
PERIODS = {
    "current": "Mês atual",
    "next": "Próximo mês",
    "plus2": "Daqui a 2 meses",
    "overdue": "Atrasadas",
    "published": "Publicadas",
}


def can_edit(role):
    return role in EDIT_ROLES


def now_local():
    return datetime.now(APP_TZ)


def local(value):
    return value.astimezone(APP_TZ) if value else None


def month_start(value):
    return date(value.year, value.month, 1)


def add_months(first_day, months):
    index = first_day.year * 12 + first_day.month - 1 + months
    return date(index // 12, index % 12 + 1, 1)


def month_end(first_day):
    """Último dia do mês."""
    return add_months(first_day, 1) - timedelta(days=1)


def competence_of(post_at):
    return month_start(local(post_at))


def competence_label(first_day):
    return f"{MONTH_ABBR[first_day.month - 1]}/{first_day.year % 100:02d}"


def competence_name(first_day):
    return f"{MONTH_NAMES[first_day.month - 1]} de {first_day.year}"


def parse_competence(value):
    """'2026-12' (ou '2026-12-01') -> date(2026, 12, 1); inválido -> None."""
    try:
        parts = str(value or "").strip().split("-")
        return date(int(parts[0]), int(parts[1]), 1)
    except (ValueError, IndexError):
        return None


def post_code(number, competence):
    return f"CRIATIVO {number} {competence_label(competence)}"


def week_ranges(first_day):
    """
    Semanas do mês (segunda a domingo), cortadas nos limites do mês:
    [(1, início, fim), ...].
    """
    last = month_end(first_day)
    weeks = []
    start = first_day
    number = 1

    while start <= last:
        end = min(start + timedelta(days=6 - start.weekday()), last)
        weeks.append((number, start, end))
        start = end + timedelta(days=1)
        number += 1

    return weeks


def week_of(day):
    """Número da semana do mês (as semanas começam na segunda)."""
    for number, start, end in week_ranges(month_start(day)):
        if start <= day <= end:
            return number
    return 1


def period_range(key, today=None):
    """
    (início, fim) em datas locais do atalho de período. 'overdue' e
    'published' não têm intervalo fixo (None, None).
    """
    today = today or now_local().date()
    first = month_start(today)

    offsets = {"current": 0, "next": 1, "plus2": 2}

    if key in offsets:
        start = add_months(first, offsets[key])
        return start, month_end(start)

    return None, None


def status_index(status):
    return STATUS_ORDER.index(status) if status in STATUS_ORDER else -1


def next_status(post):
    """Próxima etapa; a Gravação é pulada quando a peça não é vídeo."""
    index = status_index(post["status"])

    for status in STATUS_ORDER[index + 1 :]:
        if status == "recording" and post["format"] != "video":
            continue
        return status

    return None


def previous_status(post):
    index = status_index(post["status"])

    for status in reversed(STATUS_ORDER[:index]):
        if status == "recording" and post["format"] != "video":
            continue
        return status

    return None


def clean_url(value):
    value = (value or "").strip()

    if not value:
        return None

    if len(value) > MAX_URL:
        value = value[:MAX_URL]

    if not value.lower().startswith(("http://", "https://")):
        value = "https://" + value

    return value


def clean_text(value, limit=MAX_TEXT):
    value = (value or "").strip()
    return value[:limit] or None


def parse_date(value):
    try:
        return date.fromisoformat(str(value).strip()[:10]) if value else None
    except ValueError:
        return None


def parse_post_at(value):
    """'2026-12-08T18:00' (datetime-local) -> datetime com fuso."""
    try:
        parsed = datetime.fromisoformat(str(value).strip())
    except (TypeError, ValueError):
        return None

    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=APP_TZ)

    return parsed


def _uuid_or_none(value):
    value = (value or "").strip() if isinstance(value, str) else value
    return str(value) if value and is_uuid(str(value)) else None


# ============================================================
# LEITURA
# ============================================================

_POST_SELECT = """
    SELECT
        p.*,
        c.name AS client_name,
        c.avatar_url AS client_avatar_url,
        cal.status AS calendar_status,
        cal.competence AS calendar_competence,
        o.name AS owner_name,
        d.name AS designer_name,
        e.name AS editor_name,
        a.name AS approver_name,
        COALESCE(ev.rounds, 0) AS rounds,
        COALESCE(ev.had_changes, FALSE) AS had_changes
    FROM social_posts p
    JOIN clients c ON c.id = p.client_id
    LEFT JOIN social_calendars cal ON cal.id = p.calendar_id
    LEFT JOIN users o ON o.id = p.owner_id
    LEFT JOIN users d ON d.id = p.designer_id
    LEFT JOIN users e ON e.id = p.editor_id
    LEFT JOIN users a ON a.id = p.approver_id
    LEFT JOIN LATERAL (
        SELECT
            count(*) FILTER (
                WHERE kind = 'client_requested_changes'
            )::int AS rounds,
            bool_or(kind = 'client_requested_changes') AS had_changes
        FROM social_approval_events
        WHERE post_id = p.id
    ) ev ON TRUE
"""


def _client_color(client_id):
    """Cor fixa por cliente (calendário e grade)."""
    palette = (
        "#1769e0",
        "#d6336c",
        "#168448",
        "#bd7410",
        "#7048e8",
        "#0c8599",
        "#e8590c",
        "#5c7cfa",
        "#2b8a3e",
        "#a61e4d",
    )
    key = str(client_id)
    return palette[sum(key.encode("utf-8")) % len(palette)]


def serialize_post(row, now=None):
    now = now or now_local()
    post_at = local(row["post_at"])
    status = row["status"]
    published = status == "published"
    competence = month_start(post_at)

    due_field = STAGE_DUE_FIELD.get(status)
    stage_due = row.get(due_field) if due_field else None

    waiting_days = None
    if status in ("client", "adjustments") and row.get("status_changed_at"):
        waiting_days = (now - local(row["status_changed_at"])).days

    return {
        "id": str(row["id"]),
        "client_id": str(row["client_id"]),
        "client_name": row.get("client_name"),
        "client_color": _client_color(row["client_id"]),
        "calendar_id": str(row["calendar_id"]) if row.get("calendar_id") else None,
        "calendar_status": row.get("calendar_status"),
        "calendar_status_label": CALENDAR_STATUSES.get(row.get("calendar_status")),
        "calendar_approved": row.get("calendar_status") == "approved",
        "number": row["number"],
        "code": row["code"],
        "format": row["format"],
        "format_label": FORMATS.get(row["format"], row["format"]),
        "format_icon": FORMAT_ICONS.get(row["format"], "bi-file-earmark"),
        "post_at": post_at,
        "post_date": post_at.date(),
        "post_at_input": post_at.strftime("%Y-%m-%dT%H:%M"),
        "competence": competence,
        "competence_label": competence_label(competence),
        "week": week_of(post_at.date()),
        "pillar": row.get("pillar"),
        "pillar_label": PILLARS.get(row.get("pillar")),
        "origin": row["origin"],
        "origin_label": ORIGINS.get(row["origin"], row["origin"]),
        "status": status,
        "status_label": POST_STATUSES.get(status, status),
        "title": row.get("title"),
        "support_text": row.get("support_text"),
        "script": row.get("script"),
        "caption": row.get("caption"),
        "hashtags": row.get("hashtags"),
        "cta": row.get("cta"),
        "references_text": row.get("references_text"),
        "file_url": row.get("file_url"),
        "edit_card_url": row.get("edit_card_url"),
        "published_url": row.get("published_url"),
        "owner_id": str(row["owner_id"]) if row.get("owner_id") else None,
        "owner_name": row.get("owner_name"),
        "designer_id": str(row["designer_id"]) if row.get("designer_id") else None,
        "designer_name": row.get("designer_name"),
        "editor_id": str(row["editor_id"]) if row.get("editor_id") else None,
        "editor_name": row.get("editor_name"),
        "approver_id": str(row["approver_id"]) if row.get("approver_id") else None,
        "approver_name": row.get("approver_name"),
        "script_due": row.get("script_due"),
        "recording_due": row.get("recording_due"),
        "design_due": row.get("design_due"),
        "client_due": row.get("client_due"),
        "stage_due": stage_due,
        "stage_late": bool(stage_due and stage_due < now.date() and not published),
        "late": bool(post_at < now and status not in ("approved", "published")),
        "published_at": local(row.get("published_at")),
        "rounds": row.get("rounds") or 0,
        "had_changes": bool(row.get("had_changes")),
        "waiting_days": waiting_days,
        "status_changed_at": local(row.get("status_changed_at")),
    }


def list_posts(filters=None, today=None):
    """
    Peças com os filtros:
      client_id, owner_id (dono, designer ou editor), format, status,
      period (current/next/plus2/overdue/published), start/end (datas),
      calendar_id, statuses (lista).
    """
    filters = filters or {}
    where = []
    params = []

    if _uuid_or_none(filters.get("client_id")):
        where.append("p.client_id = %s")
        params.append(filters["client_id"])

    if _uuid_or_none(filters.get("calendar_id")):
        where.append("p.calendar_id = %s")
        params.append(filters["calendar_id"])

    if _uuid_or_none(filters.get("owner_id")):
        where.append("%s IN (p.owner_id, p.designer_id, p.editor_id)")
        params.append(filters["owner_id"])

    if filters.get("format") in FORMATS:
        where.append("p.format = %s")
        params.append(filters["format"])

    if filters.get("status") in POST_STATUSES:
        where.append("p.status = %s")
        params.append(filters["status"])

    statuses = [s for s in (filters.get("statuses") or []) if s in POST_STATUSES]
    if statuses:
        where.append("p.status = ANY(%s)")
        params.append(statuses)

    period = filters.get("period")
    start, end = filters.get("start"), filters.get("end")

    if period in ("current", "next", "plus2"):
        start, end = period_range(period, today)
    elif period == "overdue":
        where.append("p.post_at < now() AND p.status NOT IN ('approved', 'published')")
    elif period == "published":
        where.append("p.status = 'published'")

    if start:
        where.append("p.post_at >= %s")
        params.append(datetime.combine(start, time.min, APP_TZ))

    if end:
        where.append("p.post_at < %s")
        params.append(datetime.combine(end + timedelta(days=1), time.min, APP_TZ))

    query = _POST_SELECT
    if where:
        query += " WHERE " + " AND ".join(where)

    order = "p.post_at DESC" if period == "published" else "p.post_at, p.number"
    query += f" ORDER BY {order}"

    with get_db_connection() as conn:
        with conn.cursor(row_factory=dict_row) as cur:
            cur.execute(query, params)
            rows = cur.fetchall()

    now = now_local()
    return [serialize_post(row, now) for row in rows]


def get_post(post_id, cur=None):
    if not _uuid_or_none(str(post_id)):
        return None

    query = _POST_SELECT + " WHERE p.id = %s"

    if cur is not None:
        cur.execute(query, (str(post_id),))
        row = cur.fetchone()
    else:
        with get_db_connection() as conn:
            with conn.cursor(row_factory=dict_row) as c:
                c.execute(query, (str(post_id),))
                row = c.fetchone()

    return serialize_post(row) if row else None


_CALENDAR_SELECT = """
    SELECT
        cal.*,
        c.name AS client_name,
        u.name AS approved_by_name,
        COALESCE(pc.total, 0) AS post_count,
        COALESCE(pc.approved, 0) AS post_approved,
        COALESCE(pc.published, 0) AS post_published,
        last_sent.created_at AS last_sent_at
    FROM social_calendars cal
    JOIN clients c ON c.id = cal.client_id
    LEFT JOIN users u ON u.id = cal.approved_by
    LEFT JOIN LATERAL (
        SELECT
            count(*)::int AS total,
            count(*) FILTER (
                WHERE status IN ('approved', 'published')
            )::int AS approved,
            count(*) FILTER (WHERE status = 'published')::int AS published
        FROM social_posts WHERE calendar_id = cal.id
    ) pc ON TRUE
    LEFT JOIN LATERAL (
        SELECT created_at FROM social_approval_events
        WHERE calendar_id = cal.id
          AND kind IN ('sent_to_client', 'changes_sent')
        ORDER BY created_at DESC LIMIT 1
    ) last_sent ON TRUE
"""


def serialize_calendar(row, now=None):
    now = now or now_local()
    competence = row["competence"]
    waiting_days = None

    if row["status"] in ("sent", "adjusting"):
        since = row.get("last_sent_at") or row.get("sent_at") or row.get("updated_at")
        if since:
            waiting_days = (now - local(since)).days

    return {
        "id": str(row["id"]),
        "client_id": str(row["client_id"]),
        "client_name": row.get("client_name"),
        "competence": competence,
        "competence_label": competence_label(competence),
        "competence_name": competence_name(competence),
        "competence_input": competence.strftime("%Y-%m"),
        "status": row["status"],
        "status_label": CALENDAR_STATUSES.get(row["status"], row["status"]),
        "approved": row["status"] == "approved",
        "sent_at": local(row.get("sent_at")),
        "approved_at": local(row.get("approved_at")),
        "approved_by_name": row.get("approved_by_name"),
        "editorial_line_url": row.get("editorial_line_url"),
        "notes": row.get("notes"),
        "post_count": row.get("post_count") or 0,
        "post_approved": row.get("post_approved") or 0,
        "post_published": row.get("post_published") or 0,
        "waiting_days": waiting_days,
    }


def list_calendars(client_id=None, competences=None, statuses=None):
    where, params = [], []

    if _uuid_or_none(client_id):
        where.append("cal.client_id = %s")
        params.append(str(client_id))

    if competences:
        where.append("cal.competence = ANY(%s)")
        params.append(list(competences))

    if statuses:
        where.append("cal.status = ANY(%s)")
        params.append(list(statuses))

    query = _CALENDAR_SELECT
    if where:
        query += " WHERE " + " AND ".join(where)
    query += " ORDER BY cal.competence DESC, lower(c.name)"

    with get_db_connection() as conn:
        with conn.cursor(row_factory=dict_row) as cur:
            cur.execute(query, params)
            rows = cur.fetchall()

    now = now_local()
    return [serialize_calendar(row, now) for row in rows]


def get_calendar(calendar_id, cur=None):
    if not _uuid_or_none(str(calendar_id)):
        return None

    query = _CALENDAR_SELECT + " WHERE cal.id = %s"

    if cur is not None:
        cur.execute(query, (str(calendar_id),))
        row = cur.fetchone()
    else:
        with get_db_connection() as conn:
            with conn.cursor(row_factory=dict_row) as c:
                c.execute(query, (str(calendar_id),))
                row = c.fetchone()

    return serialize_calendar(row) if row else None


def find_calendar(client_id, competence, cur=None):
    """Cronograma do cliente no mês, ou None."""
    query = "SELECT id FROM social_calendars WHERE client_id = %s AND competence = %s"

    if cur is not None:
        cur.execute(query, (str(client_id), competence))
        row = cur.fetchone()
    else:
        with get_db_connection() as conn:
            row = conn.execute(query, (str(client_id), competence)).fetchone()

    if not row:
        return None

    return str(row["id"] if isinstance(row, dict) else row[0])


def list_events(post_id=None, calendar_id=None):
    if post_id:
        where, value = "e.post_id = %s", str(post_id)
    else:
        where, value = "e.calendar_id = %s", str(calendar_id)

    with get_db_connection() as conn:
        with conn.cursor(row_factory=dict_row) as cur:
            cur.execute(
                f"""
                SELECT e.*, u.name AS created_by_name
                FROM social_approval_events e
                LEFT JOIN users u ON u.id = e.created_by
                WHERE {where}
                ORDER BY e.created_at DESC, e.id
                """,
                (value,),
            )
            rows = cur.fetchall()

    return [
        {
            "id": str(row["id"]),
            "kind": row["kind"],
            "label": EVENT_KINDS.get(row["kind"], row["kind"]),
            "round": row["round"],
            "comment": row.get("comment"),
            "created_by_name": row.get("created_by_name"),
            "created_at": local(row["created_at"]),
        }
        for row in rows
    ]


def days_with_client(events, now=None):
    """
    Dias (com fração) que a peça passou com o cliente: de cada envio até
    a resposta seguinte (ou até agora, se ainda não respondeu).
    `events` em qualquer ordem.
    """
    now = now or now_local()
    total = timedelta()
    sent_at = None

    for event in sorted(events, key=lambda e: e["created_at"]):
        if event["kind"] in ("sent_to_client", "changes_sent"):
            if sent_at is None:
                sent_at = event["created_at"]
        elif event["kind"] in ("client_requested_changes", "client_approved"):
            if sent_at is not None:
                total += event["created_at"] - sent_at
                sent_at = None

    if sent_at is not None:
        total += now - sent_at

    return round(total.total_seconds() / 86400, 1)


# ============================================================
# ESCRITA: PEÇA
# ============================================================

POST_TEXT_FIELDS = (
    "title",
    "support_text",
    "script",
    "caption",
    "hashtags",
    "cta",
    "references_text",
)
POST_URL_FIELDS = ("file_url", "edit_card_url", "published_url")
POST_PERSON_FIELDS = ("owner_id", "designer_id", "editor_id", "approver_id")
POST_DUE_FIELDS = ("script_due", "recording_due", "design_due", "client_due")


def parse_post_form(form, valid_user_ids, clients_ids=None):
    """Dados da peça vindos do formulário: (dados, erro)."""
    data = {}

    if clients_ids is not None:
        client_id = _uuid_or_none(form.get("client_id"))
        if not client_id or client_id not in clients_ids:
            return None, "Selecione o cliente."
        data["client_id"] = client_id

    fmt = form.get("format")
    if fmt not in FORMATS:
        return None, "Selecione o formato."
    data["format"] = fmt

    post_at = parse_post_at(form.get("post_at"))
    if not post_at:
        return None, "Informe a data e a hora de postagem."
    data["post_at"] = post_at

    pillar = form.get("pillar") or None
    if pillar and pillar not in PILLARS:
        return None, "Pilar inválido."
    data["pillar"] = pillar

    origin = form.get("origin") or "organic"
    if origin not in ORIGINS:
        return None, "Origem inválida."
    data["origin"] = origin

    for field in POST_TEXT_FIELDS:
        data[field] = clean_text(form.get(field))

    if fmt != "video":
        # Roteiro só existe para vídeo, mas não apagamos o que já havia.
        data.pop("script")

    for field in POST_URL_FIELDS:
        data[field] = clean_url(form.get(field))

    for field in POST_PERSON_FIELDS:
        value = _uuid_or_none(form.get(field))
        if value and value not in valid_user_ids:
            return None, "Pessoa inválida."
        data[field] = value

    for field in POST_DUE_FIELDS:
        data[field] = parse_date(form.get(field))

    return data, None


_RENUMBER_SQL = (
    ", number = %(number)s, code = %(code)s, calendar_id = %(calendar_id)s"
)


def _renumber(cur, post_id, client_id, post_at):
    """Novo número/código quando a peça muda de mês."""
    competence = competence_of(post_at)
    number = next_number(cur, client_id, competence, exclude_id=post_id)
    calendar_id = find_calendar(client_id, competence, cur)
    return number, post_code(number, competence), calendar_id


def next_number(cur, client_id, competence, exclude_id=None):
    start = datetime.combine(competence, time.min, APP_TZ)
    end = datetime.combine(add_months(competence, 1), time.min, APP_TZ)
    cur.execute(
        """
        SELECT COALESCE(max(number), 0) AS n
        FROM social_posts
        WHERE client_id = %s
          AND post_at >= %s AND post_at < %s
          AND (%s::uuid IS NULL OR id <> %s::uuid)
        """,
        (str(client_id), start, end, exclude_id, exclude_id),
    )
    row = cur.fetchone()
    value = row["n"] if isinstance(row, dict) else row[0]
    return (value or 0) + 1


def create_post(data, actor_id):
    with get_db_connection() as conn:
        with conn.cursor(row_factory=dict_row) as cur:
            competence = competence_of(data["post_at"])
            number = next_number(cur, data["client_id"], competence)
            calendar_id = find_calendar(data["client_id"], competence, cur)
            post_id = insert_post(
                cur,
                {
                    **data,
                    "number": number,
                    "code": post_code(number, competence),
                    "calendar_id": calendar_id,
                },
                actor_id,
            )
        conn.commit()

    return post_id


def insert_post(cur, data, actor_id):
    fields = (
        "client_id",
        "calendar_id",
        "number",
        "code",
        "format",
        "post_at",
        "pillar",
        "origin",
        "status",
        *POST_TEXT_FIELDS,
        *POST_URL_FIELDS,
        *POST_PERSON_FIELDS,
        *POST_DUE_FIELDS,
    )
    values = {field: data.get(field) for field in fields}
    values["status"] = values["status"] or "pauta"
    values["origin"] = values["origin"] or "organic"
    values["created_by"] = actor_id

    columns = ", ".join((*fields, "created_by"))
    placeholders = ", ".join(f"%({f})s" for f in (*fields, "created_by"))

    cur.execute(
        f"INSERT INTO social_posts ({columns}) VALUES ({placeholders}) RETURNING id",
        values,
    )
    row = cur.fetchone()
    return str(row["id"] if isinstance(row, dict) else row[0])


def update_post(post, data, actor_id):
    """Salva o formulário da peça (o status muda só por move_post)."""
    fields = [
        "format",
        "post_at",
        "pillar",
        "origin",
        *[f for f in POST_TEXT_FIELDS if f in data],
        *POST_URL_FIELDS,
        *POST_PERSON_FIELDS,
        *POST_DUE_FIELDS,
    ]
    values = {field: data.get(field) for field in fields}
    values["id"] = post["id"]

    with get_db_connection() as conn:
        with conn.cursor(row_factory=dict_row) as cur:
            extra = ""

            if competence_of(data["post_at"]) != post["competence"]:
                number, code, calendar_id = _renumber(
                    cur, post["id"], post["client_id"], data["post_at"]
                )
                values.update(number=number, code=code, calendar_id=calendar_id)
                extra = _RENUMBER_SQL

            # Peça que deixou de ser vídeo não fica parada na Gravação.
            if post["status"] == "recording" and data["format"] != "video":
                extra += ", status = 'design', status_changed_at = now()"

            assignments = ", ".join(f"{f} = %({f})s" for f in fields)
            cur.execute(
                f"""
                UPDATE social_posts
                SET {assignments}{extra}, updated_at = now()
                WHERE id = %(id)s
                """,
                values,
            )
        conn.commit()


def reschedule_post(post, new_day, actor_id):
    """Arrastar no calendário: muda o dia e mantém o horário."""
    post_at = datetime.combine(new_day, post["post_at"].timetz())
    post_at = post_at.replace(tzinfo=APP_TZ)

    with get_db_connection() as conn:
        with conn.cursor(row_factory=dict_row) as cur:
            values = {"id": post["id"], "post_at": post_at}
            extra = ""

            if month_start(new_day) != post["competence"]:
                number, code, calendar_id = _renumber(
                    cur, post["id"], post["client_id"], post_at
                )
                values.update(number=number, code=code, calendar_id=calendar_id)
                extra = _RENUMBER_SQL

            cur.execute(
                f"""
                UPDATE social_posts
                SET post_at = %(post_at)s{extra}, updated_at = now()
                WHERE id = %(id)s
                """,
                values,
            )
        conn.commit()

    return post_at


def delete_post(post_id):
    with get_db_connection() as conn:
        conn.execute("DELETE FROM social_posts WHERE id = %s", (str(post_id),))
        conn.commit()


def _insert_event(cur, actor_id, kind, comment=None, post_id=None, calendar_id=None):
    column = "post_id" if post_id else "calendar_id"
    target = post_id or calendar_id

    cur.execute(
        f"""
        SELECT count(*) FILTER (WHERE kind = 'client_requested_changes') AS n
        FROM social_approval_events WHERE {column} = %s
        """,
        (target,),
    )
    row = cur.fetchone()
    changes = row["n"] if isinstance(row, dict) else row[0]
    # Rodada: 1 até o primeiro pedido de ajuste (inclusive); cada pedido
    # de ajuste encerra a rodada e o próximo envio abre a seguinte.
    round_number = (changes or 0) + 1

    cur.execute(
        f"""
        INSERT INTO social_approval_events
            ({column}, kind, round, comment, created_by, created_at)
        -- clock_timestamp: dois eventos da mesma ação (ex.: aprovado
        -- internamente + enviado ao cliente) ficam na ordem em que aconteceram.
        VALUES (%s, %s, %s, %s, %s, clock_timestamp())
        """,
        (target, kind, round_number, comment, actor_id),
    )


def can_decide_review(post, user_id, role):
    """Quem passa a peça da Revisão interna adiante (ou reprova)."""
    if post.get("approver_id"):
        return post["approver_id"] == str(user_id)
    return role in FALLBACK_APPROVER_ROLES


def move_post(post, new_status, actor_id, role, comment=None, link=None):
    """
    Muda a etapa da peça com as regras do Kanban.
    Retorna (resultado, erro). resultado = {"status", "warning", "tasks"}.
    """
    if not can_edit(role):
        return None, "Você não tem permissão para mexer nas peças."

    old = post["status"]

    if new_status not in POST_STATUSES:
        return None, "Etapa inválida."

    if new_status == old:
        return {"status": old, "warning": None}, None

    comment = clean_text(comment, MAX_COMMENT)

    if new_status == "recording" and post["format"] != "video":
        return (
            None,
            "Gravação é só para vídeo; esta peça vai direto para Design e edição.",
        )

    if old == "client" and new_status not in ("adjustments", "approved"):
        return None, (
            'De "Com o cliente" a peça só vai para Ajustes '
            "ou para Aprovado/Programado."
        )

    if new_status == "adjustments":
        if old != "client":
            return None, "Só peças que estão com o cliente vão para Ajustes."
        if not comment:
            return None, "Escreva o que o cliente pediu."

    forward = status_index(new_status) > status_index(old)

    if (
        old == "internal_review"
        and forward
        and not can_decide_review(post, actor_id, role)
    ):
        who = post.get("approver_name") or "quem aprova"
        return None, f"Só {who} pode passar a peça da Revisão interna adiante."

    warning = None
    if old == "pauta" and not post.get("calendar_approved"):
        warning = (
            "O cronograma deste mês ainda não foi aprovado pelo cliente. "
            "A peça saiu da Pauta mesmo assim."
        )

    from services import social_planning as sp

    with get_db_connection() as conn:
        with conn.cursor(row_factory=dict_row) as cur:
            sets = [
                "status = %(status)s",
                "status_changed_at = now()",
                "updated_at = now()",
            ]
            values = {"status": new_status, "id": post["id"]}

            if old == "internal_review" and forward:
                _insert_event(
                    cur, actor_id, "internal_approved", comment, post_id=post["id"]
                )

            if new_status == "client":
                kind = "changes_sent" if old == "adjustments" else "sent_to_client"
                _insert_event(cur, actor_id, kind, comment, post_id=post["id"])

            if new_status == "adjustments":
                _insert_event(
                    cur,
                    actor_id,
                    "client_requested_changes",
                    comment,
                    post_id=post["id"],
                )

            if new_status == "approved" and old in ("client", "adjustments"):
                _insert_event(
                    cur, actor_id, "client_approved", comment, post_id=post["id"]
                )

            if new_status == "published":
                sets.append("published_at = now()")
                url = clean_url(link)
                if url:
                    sets.append("published_url = %(published_url)s")
                    values["published_url"] = url
            elif old == "published":
                sets.append("published_at = NULL")

            cur.execute(
                f"UPDATE social_posts SET {', '.join(sets)} WHERE id = %(id)s",
                values,
            )

            tasks = sp.sync_post_tasks(cur, post, old, new_status, actor_id)

        conn.commit()

    return {"status": new_status, "warning": warning, "tasks": tasks}, None


def reject_review(post, actor_id, role, comment):
    """Reprovação interna: volta para a etapa anterior, com comentário."""
    if post["status"] != "internal_review":
        return None, "A peça não está na Revisão interna."

    if not can_decide_review(post, actor_id, role):
        who = post.get("approver_name") or "quem aprova"
        return None, f"Só {who} pode reprovar a peça."

    comment = clean_text(comment, MAX_COMMENT)
    if not comment:
        return None, "Escreva o motivo da reprovação."

    back = previous_status(post)

    with get_db_connection() as conn:
        with conn.cursor(row_factory=dict_row) as cur:
            _insert_event(
                cur, actor_id, "internal_rejected", comment, post_id=post["id"]
            )
            cur.execute(
                """
                UPDATE social_posts
                SET status = %s, status_changed_at = now(), updated_at = now()
                WHERE id = %s
                """,
                (back, post["id"]),
            )
        conn.commit()

    return {"status": back, "warning": None}, None


# ============================================================
# ESCRITA: CRONOGRAMA
# ============================================================


def update_calendar(calendar, data, actor_id, role):
    """
    Salva status, link da linha editorial e observações. As mudanças de
    status com o cliente entram no histórico.
    """
    if not can_edit(role):
        return "Você não tem permissão para mexer nos cronogramas."

    status = data.get("status") or calendar["status"]
    if status not in CALENDAR_STATUSES:
        return "Status do cronograma inválido."

    comment = clean_text(data.get("comment"), MAX_COMMENT)
    old = calendar["status"]

    if status == "adjusting" and old != "adjusting" and not comment:
        return "Escreva o que o cliente pediu de ajuste no cronograma."

    with get_db_connection() as conn:
        with conn.cursor(row_factory=dict_row) as cur:
            sets = [
                "status = %(status)s",
                "editorial_line_url = %(editorial_line_url)s",
                "notes = %(notes)s",
                "updated_at = now()",
            ]
            values = {
                "id": calendar["id"],
                "status": status,
                # Campos fora do formulário (ex.: botões da Fila) ficam como estão.
                "editorial_line_url": (
                    clean_url(data.get("editorial_line_url"))
                    if "editorial_line_url" in data
                    else calendar["editorial_line_url"]
                ),
                "notes": (
                    clean_text(data.get("notes"))
                    if "notes" in data
                    else calendar["notes"]
                ),
            }

            if status != old:
                if status == "sent":
                    sets.append("sent_at = now()")
                    kind = "changes_sent" if old == "adjusting" else "sent_to_client"
                    _insert_event(
                        cur, actor_id, kind, comment, calendar_id=calendar["id"]
                    )

                if status == "adjusting":
                    _insert_event(
                        cur,
                        actor_id,
                        "client_requested_changes",
                        comment,
                        calendar_id=calendar["id"],
                    )

                if status == "approved":
                    sets += ["approved_at = now()", "approved_by = %(actor)s"]
                    values["actor"] = actor_id
                    _insert_event(
                        cur,
                        actor_id,
                        "client_approved",
                        comment,
                        calendar_id=calendar["id"],
                    )
                elif old == "approved":
                    sets += ["approved_at = NULL", "approved_by = NULL"]

            cur.execute(
                f"UPDATE social_calendars SET {', '.join(sets)} WHERE id = %(id)s",
                values,
            )
        conn.commit()

    return None


def delete_calendar(calendar_id):
    """Apaga o cronograma e as peças. As tarefas criadas continuam."""
    with get_db_connection() as conn:
        conn.execute("DELETE FROM social_calendars WHERE id = %s", (str(calendar_id),))
        conn.commit()


# ============================================================
# VISÕES
# ============================================================


def kanban_columns(posts):
    columns = [
        {"status": status, "label": label, "posts": []}
        for status, label in POST_STATUSES.items()
    ]
    by_status = {column["status"]: column for column in columns}

    for post in posts:
        by_status[post["status"]]["posts"].append(post)

    return columns


def group_by_client_week(posts):
    """Lista por cliente: [{client, weeks: [{label, posts}]}]."""
    clients = {}

    for post in sorted(
        posts, key=lambda p: ((p["client_name"] or "").lower(), p["post_at"])
    ):
        client = clients.setdefault(
            post["client_id"],
            {
                "id": post["client_id"],
                "name": post["client_name"],
                "color": post["client_color"],
                "weeks": {},
            },
        )
        key = (post["competence"], post["week"])
        week = client["weeks"].setdefault(
            key,
            {
                "label": (
                    f"Semana {post['week']} · "
                    f"{competence_label(post['competence'])}"
                ),
                "posts": [],
            },
        )
        week["posts"].append(post)

    return [
        {**client, "weeks": list(client["weeks"].values())}
        for client in clients.values()
    ]


def month_grid(first_day):
    """Dias do calendário mensal (semanas completas, segunda a domingo)."""
    last = month_end(first_day)
    start = first_day - timedelta(days=first_day.weekday())
    end = last + timedelta(days=6 - last.weekday())
    weeks = []
    day = start

    while day <= end:
        weeks.append([day + timedelta(days=i) for i in range(7)])
        day += timedelta(days=7)

    return weeks


def social_clients():
    """Clientes ativos com Social media contratado (e o responsável)."""
    with get_db_connection() as conn:
        with conn.cursor(row_factory=dict_row) as cur:
            cur.execute(
                """
                SELECT DISTINCT ON (c.id)
                    c.id, c.name, cp.responsible_user_id
                FROM clients c
                JOIN client_products cp ON cp.client_id = c.id
                JOIN products p ON p.id = cp.product_id
                WHERE COALESCE(c.is_active, TRUE)
                  AND (
                      p.default_role = 'social_media'
                      OR lower(p.name) LIKE '%%social%%'
                  )
                ORDER BY c.id, (p.default_role = 'social_media') DESC
                """
            )
            rows = cur.fetchall()

    return sorted(
        (
            {
                "id": str(row["id"]),
                "name": row["name"],
                "responsible_user_id": (
                    str(row["responsible_user_id"])
                    if row["responsible_user_id"]
                    else None
                ),
            }
            for row in rows
        ),
        key=lambda c: c["name"].lower(),
    )


def grade(first_day, posts, calendars, clients):
    """
    Grade do mês: uma linha por cliente com social media, uma coluna por
    semana. Cada célula conta previstas/aprovadas/publicadas.
    """
    weeks = week_ranges(first_day)
    calendar_by_client = {c["client_id"]: c for c in calendars}
    rows = []

    for client in clients:
        cells = []
        for number, start, end in weeks:
            week_posts = [
                p
                for p in posts
                if p["client_id"] == client["id"] and start <= p["post_date"] <= end
            ]
            cells.append(
                {
                    "week": number,
                    "planned": len(week_posts),
                    "approved": sum(
                        p["status"] in ("approved", "published") for p in week_posts
                    ),
                    "published": sum(p["status"] == "published" for p in week_posts),
                }
            )

        calendar = calendar_by_client.get(client["id"])
        rows.append(
            {
                "client": client,
                "calendar": calendar,
                "approved": bool(calendar and calendar["approved"]),
                "cells": cells,
            }
        )

    return weeks, rows


def approval_queue(filters=None):
    """Peças e cronogramas com o cliente ou em ajustes, por dias esperando."""
    filters = dict(filters or {})
    filters.pop("status", None)
    filters.pop("period", None)
    posts = list_posts({**filters, "statuses": ["client", "adjustments"]})

    calendars = list_calendars(
        client_id=filters.get("client_id"), statuses=["sent", "adjusting"]
    )

    items = [{"type": "post", "item": p, "days": p["waiting_days"] or 0} for p in posts]
    items += [
        {"type": "calendar", "item": c, "days": c["waiting_days"] or 0}
        for c in calendars
    ]
    items.sort(key=lambda entry: entry["days"], reverse=True)
    return items


def client_panel(client_id, today=None):
    """Aba Social media do cliente."""
    today = today or now_local().date()
    current = month_start(today)
    following = add_months(current, 1)

    calendars = {
        c["competence"]: c
        for c in list_calendars(client_id=client_id, competences=[current, following])
    }
    posts = list_posts({"client_id": client_id})
    now = now_local()

    counts = {status: 0 for status in POST_STATUSES}
    for post in posts:
        if post["competence"] in (current, following):
            counts[post["status"]] += 1

    upcoming = [p for p in posts if p["post_at"] >= now and p["status"] != "published"][
        :5
    ]
    pending = [p for p in posts if p["status"] in ("client", "adjustments")]

    approved = [p for p in posts if p["status"] in ("approved", "published")]
    first_time = [p for p in approved if not p["had_changes"]]
    rate = round(100 * len(first_time) / len(approved)) if approved else None

    return {
        "current": {
            "competence": current,
            "label": competence_name(current),
            "calendar": calendars.get(current),
        },
        "next": {
            "competence": following,
            "label": competence_name(following),
            "calendar": calendars.get(following),
        },
        "counts": [
            {"status": s, "label": POST_STATUSES[s], "count": counts[s]}
            for s in POST_STATUSES
        ],
        "upcoming": upcoming,
        "pending": pending,
        "first_approval_rate": rate,
        "approved_total": len(approved),
        "first_time_total": len(first_time),
    }


def weekday_label(numbers):
    return ", ".join(WEEKDAY_NAMES[n] for n in sorted(numbers) if n in WEEKDAY_NAMES)


def month_days_on(first_day, weekdays):
    """Dias do mês que caem nos dias da semana (ISO) escolhidos."""
    _, days = calmod.monthrange(first_day.year, first_day.month)
    return [
        date(first_day.year, first_day.month, d)
        for d in range(1, days + 1)
        if date(first_day.year, first_day.month, d).isoweekday() in weekdays
    ]
