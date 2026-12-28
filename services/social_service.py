"""
Módulo de Social Media: cronogramas mensais, peças, histórico de
aprovação e as regras do Kanban das peças.

A data de postagem (post_at) é a fonte da verdade: o mês (competência)
e a semana de cada peça saem dela, nunca de texto.

O "Gerar mês" e a integração com Tarefas ficam em social_planning.py.
"""

import calendar as calmod
import re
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
    "plan_client": "Cronograma em aprovação",
    "plan_approved": "Cronograma aprovado",
    "recording": "Gravação",
    "design": "Design e edição",
    "internal_review": "Revisão interna",
    "client": "Com o cliente",
    "adjustments": "Ajustes",
    "approved": "Aprovado",
    "scheduled": "Programado",
    "published": "Publicado",
}
STATUS_ORDER = list(POST_STATUSES)

FORMATS = {
    "static": "Estático",
    "carousel": "Carrossel",
    "video": "Vídeo/Reels",
    "stories": "Stories",
    "organic": "Orgânico",
}
FORMAT_ICONS = {
    "static": "bi-image",
    "carousel": "bi-images",
    "video": "bi-camera-reels",
    "stories": "bi-phone",
    "organic": "bi-person-square",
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

# Uma cor por etapa: Kanban, calendário, listas e botão de etapa.
POST_STATUS_COLORS = {
    "pauta": "#8a94a6",
    "script": "#4c8bf5",
    "plan_client": "#ae3ec9",
    "plan_approved": "#c2255c",
    "recording": "#ffa94d",
    "design": "#1769e0",
    "internal_review": "#7048e8",
    "client": "#e8590c",
    "adjustments": "#f2b700",
    "approved": "#f06595",
    "scheduled": "#51cf66",
    "published": "#1b7a2f",
}

# Etapas do cronograma (planejamento do mês), na ordem do Kanban.
CALENDAR_STATUSES = {
    "to_develop": "Falta desenvolver",
    "developing": "Em desenvolvimento",
    "internal_review": "Aguardando aprovação interna",
    "client": "Em aprovação pelo cliente",
    "adjusting": "Em ajuste",
    "approved": "Aprovado",
}
CALENDAR_STATUS_ORDER = list(CALENDAR_STATUSES)
CALENDAR_STATUS_COLORS = {
    "to_develop": "#8a94a6",
    "developing": "#1769e0",
    "internal_review": "#7048e8",
    "client": "#d99a00",
    "adjusting": "#e8590c",
    "approved": "#2b8a3e",
}

EVENT_KINDS = {
    "sent_to_client": "Enviado ao cliente",
    "client_requested_changes": "Cliente pediu ajuste",
    "changes_sent": "Ajuste enviado",
    "client_approved": "Aprovado pelo cliente",
    "internal_approved": "Aprovado internamente",
    "internal_rejected": "Reprovado internamente",
    "auto_approved": "Aprovado automaticamente",
    "status_changed": "Etapa alterada",
    "created": "Criado",
    "edited": "Editado",
    "rescheduled": "Data alterada",
    "owner_changed": "Responsável alterado",
}
# Eventos que encerram um período "com o cliente".
CLIENT_ANSWER_KINDS = ("client_requested_changes", "client_approved", "auto_approved")

# Aprovação automática: sem resposta do cliente em N dias úteis.
DEFAULT_APPROVAL_DAYS = 2
MAX_APPROVAL_DAYS = 30
APPROVAL_DAYS_KEY = "social_approval_days"

# Marcos da barra de progresso do cronograma (pesos iguais, 20% cada,
# divididos pelo número de peças).
MILESTONES = {
    "art": "Artes prontas",
    "caption": "Legendas prontas",
    "sent": "Enviado para aprovação",
    "scheduled": "Programado",
    "published": "Publicado",
}
# Etapas da peça antes do cronograma ser enviado ao cliente.
PRE_PLAN_STATUSES = ("pauta", "script")
# Esperando o cliente aprovar (cronograma ou criativo): aprovação automática.
CLIENT_WAIT_STATUSES = ("plan_client", "client")
AUTO_APPROVE_TARGET = {"plan_client": "plan_approved", "client": "approved"}
SENT_STATUSES = ("client", "adjustments", "approved", "scheduled", "published")
ADJUSTING_STATUSES = ("internal_review", "adjustments")

# Nomes dos campos da peça no histórico de edições.
POST_FIELD_LABELS = {
    "format": "Formato",
    "pillar": "Pilar",
    "origin": "Origem",
    "title": "Título",
    "support_text": "Texto de apoio",
    "script": "Roteiro",
    "edit_notes": "Orientações do criativo",
    "caption": "Legenda",
    "hashtags": "Hashtags",
    "cta": "CTA",
    "references_text": "Referências",
    "file_url": "Pasta do Drive",
    "cover_link": "Capa",
    "video_url": "Vídeo",
    "edit_card_url": "Card de edição",
    "published_url": "Link do post publicado",
    "script_due": "Prazo do roteiro",
    "recording_due": "Prazo da gravação",
    "design_due": "Prazo do design",
    "client_due": "Prazo de envio ao cliente",
}
PERSON_LABELS = {
    "owner_id": "Social media responsável",
    "designer_id": "Designer",
    "editor_id": "Editor de vídeo",
    "approver_id": "Aprovador interno",
}

IMAGE_EXTENSIONS = (".jpg", ".jpeg", ".png", ".webp", ".gif")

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


def internal_adjust(post):
    """Em Ajustes por reprovação na Revisão interna (não foi ao cliente)."""
    return post.get("status") == "adjustments" and post.get("adjust_source") == "internal"


def arrow_status(post):
    """
    Seta "avançar" do botão de etapa da peça. Com o cliente, o caminho
    natural é a aprovação (Ajustes pede o comentário do cliente); em
    Ajustes, é reenviar ao cliente.
    """
    if post["status"] == "client":
        return "approved"
    if post["status"] == "adjustments":
        return "internal_review" if internal_adjust(post) else "client"
    return next_status(post)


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


def calendar_status_index(status):
    return (
        CALENDAR_STATUS_ORDER.index(status) if status in CALENDAR_STATUS_ORDER else -1
    )


# Seta "avançar" do botão de etapa. "Em ajuste" só existe depois de um
# pedido do cliente, então quem está com o cliente avança para Aprovado.
_NEXT_CALENDAR_STATUS = {
    "to_develop": "developing",
    "developing": "internal_review",
    "internal_review": "client",
    "client": "approved",
    "adjusting": "client",
}


def next_calendar_status(status):
    return _NEXT_CALENDAR_STATUS.get(status)


_DRIVE_FILE_RE = re.compile(
    r"(?:drive|docs)\.google\.com/(?:file/d/|(?:open|uc)\?(?:.*&)?id=|"
    r"(?:document|presentation|spreadsheets)/d/)([\w-]{10,})"
)
_DRIVE_FOLDER_RE = re.compile(r"drive\.google\.com/drive/(?:u/\d+/)?folders/([\w-]{10,})")
_INSTAGRAM_RE = re.compile(
    r"instagram\.com/(?:[\w.]+/)?(?:p|reel|reels|tv)/([\w-]+)", re.IGNORECASE
)


def drive_file_id(url):
    match = _DRIVE_FILE_RE.search(url or "")
    return match.group(1) if match else None


def drive_folder_id(url):
    match = _DRIVE_FOLDER_RE.search(url or "")
    return match.group(1) if match else None


def instagram_code(url):
    match = _INSTAGRAM_RE.search(url or "")
    return match.group(1) if match else None


def cover_url(url):
    """
    Imagem que serve de capa no feed, ou None: link direto de imagem ou
    miniatura de um arquivo do Google Drive (aparece para quem tem acesso
    ao arquivo no Google).
    """
    if not url:
        return None
    file_id = drive_file_id(url)
    if file_id:
        return f"https://drive.google.com/thumbnail?id={file_id}&sz=w1000"
    path = url.split("?", 1)[0].split("#", 1)[0].lower()
    return url if path.endswith(IMAGE_EXTENSIONS) else None


VIDEO_EXTENSIONS = (".mp4", ".mov", ".webm", ".m4v")


def _media_from_link(url):
    """Um link (Drive, imagem ou vídeo direto) como mídia mostrável."""
    if not url:
        return None
    file_id = drive_file_id(url)
    if file_id:
        return {
            "kind": "drive",
            "thumb": f"https://drive.google.com/thumbnail?id={file_id}&sz=w1000",
            "embed_full": f"https://drive.google.com/file/d/{file_id}/preview",
            "open": url,
        }
    folder_id = drive_folder_id(url)
    if folder_id:
        return {
            "kind": "folder",
            "embed_full": f"https://drive.google.com/embeddedfolderview?id={folder_id}#grid",
            "open": url,
        }
    path = url.split("?", 1)[0].split("#", 1)[0].lower()
    if path.endswith(IMAGE_EXTENSIONS):
        return {"kind": "image", "thumb": url, "open": url}
    if path.endswith(VIDEO_EXTENSIONS):
        return {"kind": "video", "src": url, "open": url}
    return None


def media_preview(file_url, published_url, is_video=False, cover_link=None, video_url=None):
    """
    Como mostrar o criativo no feed e no popup. Ordem: post publicado no
    Instagram, vídeo (com a capa como miniatura), capa, pasta do Drive.
    kind: instagram | drive | video | image | folder | None.
    """
    code = instagram_code(published_url)
    if code:
        base = f"https://www.instagram.com/p/{code}/embed"
        # Se o Instagram recusar mostrar o post (música, collab...), a tela
        # troca pelo criativo do Drive.
        fallback = media_preview(
            file_url, None, is_video, cover_link=cover_link, video_url=video_url
        )
        return {
            "fallback": fallback if fallback and fallback.get("kind") else None,
            "kind": "instagram",
            "embed": f"{base}/",
            # No popup a legenda já fica ao lado: sem a do Instagram o post
            # cabe inteiro na altura da tela.
            "embed_full": f"{base}/",
            "open": published_url,
            # Vídeo vertical (9:16) aparece com faixas pretas no quadro 4:5.
            "reel": bool(re.search(r"/(?:reels?|tv)/", published_url, re.IGNORECASE))
            or is_video,
        }

    cover = _media_from_link(cover_link)
    cover_thumb = cover.get("thumb") if cover else None

    video = _media_from_link(video_url) if is_video else None
    if video and video["kind"] in ("drive", "video"):
        if cover_thumb:
            video["thumb"] = cover_thumb
        video["is_video"] = True
        return video

    if cover and cover["kind"] != "folder":
        return cover

    media = _media_from_link(file_url)
    if media:
        return media
    if video or cover:
        return video or cover
    links = published_url or video_url or cover_link or file_url
    return {"kind": None, "open": links} if links else None


# ============================================================
# DIAS ÚTEIS E APROVAÇÃO AUTOMÁTICA
# ============================================================


def easter(year):
    """Domingo de Páscoa (algoritmo de Meeus/Jones/Butcher)."""
    a = year % 19
    b, c = divmod(year, 100)
    d, e = divmod(b, 4)
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i, k = divmod(c, 4)
    m = (32 + 2 * e + 2 * i - h - k) % 7
    n = (a + 11 * h + 22 * m) // 451
    month, day = divmod(h + m - 7 * n + 114, 31)
    return date(year, month, day + 1)


def holidays(year):
    """Feriados nacionais, com Carnaval e Corpus Christi."""
    fixed = {
        date(year, 1, 1),
        date(year, 4, 21),
        date(year, 5, 1),
        date(year, 9, 7),
        date(year, 10, 12),
        date(year, 11, 2),
        date(year, 11, 15),
        date(year, 11, 20),
        date(year, 12, 25),
    }
    sunday = easter(year)
    moving = {
        sunday - timedelta(days=48),  # segunda de Carnaval
        sunday - timedelta(days=47),  # terça de Carnaval
        sunday - timedelta(days=2),  # Sexta-feira Santa
        sunday + timedelta(days=60),  # Corpus Christi
    }
    return fixed | moving


def is_business_day(day):
    return day.weekday() < 5 and day not in holidays(day.year)


def add_business_days(start, days):
    """
    O mesmo horário N dias úteis depois. Enviado no fim de semana ou num
    feriado, conta a partir do próximo dia útil.
    """
    moment = start
    counted = 0
    while counted < days:
        moment += timedelta(days=1)
        if is_business_day(moment.date()):
            counted += 1
    return moment


def approval_deadline(client_since, days):
    if not client_since or not days:
        return None
    return add_business_days(local(client_since), days)


def _clean_days(value):
    try:
        days = int(str(value).strip())
    except (TypeError, ValueError):
        return None
    return days if 1 <= days <= MAX_APPROVAL_DAYS else None


def get_default_approval_days(cur=None):
    def run(c):
        c.execute("SELECT value FROM app_settings WHERE key = %s", (APPROVAL_DAYS_KEY,))
        row = c.fetchone()
        value = (row["value"] if isinstance(row, dict) else row[0]) if row else None
        return _clean_days(value) or DEFAULT_APPROVAL_DAYS

    if cur is not None:
        return run(cur)

    with get_db_connection() as conn:
        with conn.cursor(row_factory=dict_row) as c:
            return run(c)


def save_default_approval_days(value, actor_id):
    """Salva o prazo padrão; devolve o erro ou None."""
    days = _clean_days(value)
    if not days:
        return f"Use de 1 a {MAX_APPROVAL_DAYS} dias úteis."

    from psycopg.types.json import Jsonb

    with get_db_connection() as conn:
        conn.execute(
            """
            INSERT INTO app_settings (key, value, updated_by)
            VALUES (%s, %s, %s)
            ON CONFLICT (key) DO UPDATE SET
                value = EXCLUDED.value,
                updated_by = EXCLUDED.updated_by,
                updated_at = now()
            """,
            (APPROVAL_DAYS_KEY, Jsonb(days), actor_id),
        )
        conn.commit()
    return None


def get_client_approval_days(client_id):
    """Prazo próprio do cliente (None = usa o padrão)."""
    with get_db_connection() as conn:
        row = conn.execute(
            "SELECT approval_days FROM social_client_settings WHERE client_id = %s",
            (str(client_id),),
        ).fetchone()
    return row[0] if row else None


def save_client_approval_days(client_id, value, actor_id):
    """Vazio volta ao padrão. Devolve o erro ou None."""
    days = None
    if str(value or "").strip():
        days = _clean_days(value)
        if not days:
            return f"Use de 1 a {MAX_APPROVAL_DAYS} dias úteis, ou deixe vazio."

    with get_db_connection() as conn:
        conn.execute(
            """
            INSERT INTO social_client_settings (client_id, approval_days, updated_by)
            VALUES (%s, %s, %s)
            ON CONFLICT (client_id) DO UPDATE SET
                approval_days = EXCLUDED.approval_days,
                updated_by = EXCLUDED.updated_by,
                updated_at = now()
            """,
            (str(client_id), days, actor_id),
        )
        conn.commit()
    return None


_last_auto_check = None


def apply_auto_approvals(now=None, force=False):
    """
    Aprova o que está com o cliente há mais do que o prazo (dias úteis).
    Roda ao abrir as telas do módulo (no máximo uma vez por minuto) e na
    rotina diária. Devolve quantos itens foram aprovados.
    """
    global _last_auto_check
    now = now or now_local()

    if (
        not force
        and _last_auto_check
        and (now - _last_auto_check).total_seconds() < 60
    ):
        return 0
    _last_auto_check = now

    approved = 0
    with get_db_connection() as conn:
        with conn.cursor(row_factory=dict_row) as cur:
            default_days = get_default_approval_days(cur)
            cur.execute(
                """
                SELECT 'calendar' AS target, cal.id, cal.client_since,
                       s.approval_days
                FROM social_calendars cal
                LEFT JOIN social_client_settings s ON s.client_id = cal.client_id
                WHERE cal.status = 'client' AND cal.client_since IS NOT NULL
                  -- Cronograma só de collab segue o principal.
                  AND EXISTS (SELECT 1 FROM social_posts own WHERE own.calendar_id = cal.id)
                UNION ALL
                SELECT 'post:' || p.status, p.id, p.client_since, s.approval_days
                FROM social_posts p
                LEFT JOIN social_client_settings s ON s.client_id = p.client_id
                WHERE p.status IN ('client', 'plan_client')
                  AND p.client_since IS NOT NULL
                """
            )
            rows = cur.fetchall()

            for row in rows:
                days = row["approval_days"] or default_days
                due = approval_deadline(row["client_since"], days)
                if not due or due > now:
                    continue

                is_calendar = row["target"] == "calendar"
                table = "social_calendars" if is_calendar else "social_posts"
                source = "client" if is_calendar else row["target"].split(":", 1)[1]
                target_status = "approved" if is_calendar else AUTO_APPROVE_TARGET[source]
                extra = (
                    ", approved_at = %(due)s, approved_by = NULL" if is_calendar else ""
                )
                # Cronograma aprovado sozinho não é "aprovação automática"
                # do criativo (o selo da peça).
                auto_flag = "FALSE" if source == "plan_client" else "TRUE"
                cur.execute(
                    f"""
                    UPDATE {table}
                    SET status = %(target)s, auto_approved = {auto_flag},
                        client_since = NULL, status_changed_at = %(due)s,
                        updated_at = now(){extra}
                    WHERE id = %(id)s AND status = %(source)s
                    """,
                    {"id": row["id"], "due": due, "target": target_status, "source": source},
                )
                if not cur.rowcount:
                    continue
                if is_calendar:
                    sync_calendar_posts(cur, str(row["id"]), "approved", None, at=due)
                    sync_collab_calendars(cur, str(row["id"]))

                target = {
                    ("calendar_id" if is_calendar else "post_id"): str(row["id"])
                }
                _insert_event(
                    cur,
                    None,
                    "status_changed" if source == "plan_client" else "auto_approved",
                    f"Sem resposta do cliente em {days} dia(s) útil(eis)"
                    + (": cronograma aprovado." if source == "plan_client" else "."),
                    from_value=source,
                    to_value=target_status,
                    at=due,
                    **target,
                )
                approved += 1
        conn.commit()

    return approved


# ============================================================
# PROGRESSO DO CRONOGRAMA
# ============================================================


def post_milestones(post):
    """Marcos cumpridos por uma peça. Publicada conta todos."""
    published = post["status"] == "published"
    # A etapa "Programado" já conta como programado.
    scheduled = (
        bool(post.get("scheduled")) or post["status"] in ("scheduled", "published")
    )
    return {
        # Arte pronta: o link do arquivo final (vídeo no Reels, imagem nos
        # demais). A pasta do Drive sozinha não conta.
        "art": bool(
            post.get("video_url")
            if post.get("format") == "video"
            else post.get("cover_link")
        )
        or published,
        "caption": bool(post.get("caption_ready")) or published,
        "sent": scheduled
        or (post["status"] in SENT_STATUSES and not internal_adjust(post)),
        "scheduled": scheduled,
        "published": published,
    }


def progress_from_counts(total, counts):
    """
    Barra de progresso: cada marco vale 100/len(MILESTONES)% e é dividido
    pelo número de peças. counts = {marco: peças que cumpriram}.
    """
    weight = 100 / len(MILESTONES)
    milestones = []
    percent = 0.0

    for key, label in MILESTONES.items():
        done = min(counts.get(key) or 0, total) if total else 0
        share = weight * done / total if total else 0
        percent += share
        milestones.append(
            {
                "key": key,
                "label": label,
                "done": done,
                "total": total,
                "percent": round(100 * done / total) if total else 0,
            }
        )

    return {"percent": round(percent, 1), "total": total, "milestones": milestones}


def progress_from_posts(posts):
    counts = {key: 0 for key in MILESTONES}
    for post in posts:
        for key, done in post_milestones(post).items():
            counts[key] += int(done)
    progress = progress_from_counts(len(posts), counts)
    # Fora da barra: quantas peças estão em ajuste/revisão agora.
    progress["adjusting"] = sum(1 for post in posts if post.get("in_adjustment"))
    return progress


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
        cs.approval_days AS client_approval_days,
        COALESCE(ev.rounds, 0) AS rounds,
        COALESCE(ev.had_changes, FALSE) AS had_changes,
        EXISTS (
            SELECT 1
            FROM social_task_links l
            JOIN tasks t ON t.id = l.task_id
            WHERE l.post_id = p.id
              AND l.kind = 'post_adjust'
              AND t.status NOT IN ('completed', 'cancelled', 'not_done')
        ) AS has_open_adjust,
        COALESCE((
            SELECT array_agg(pc.client_id::text ORDER BY cc.name)
            FROM social_post_collabs pc
            JOIN clients cc ON cc.id = pc.client_id
            WHERE pc.post_id = p.id
        ), '{}') AS collab_ids,
        COALESCE((
            SELECT array_agg(cc.name ORDER BY cc.name)
            FROM social_post_collabs pc
            JOIN clients cc ON cc.id = pc.client_id
            WHERE pc.post_id = p.id
        ), '{}') AS collab_names
    FROM social_posts p
    JOIN clients c ON c.id = p.client_id
    LEFT JOIN social_calendars cal ON cal.id = p.calendar_id
    LEFT JOIN social_client_settings cs ON cs.client_id = p.client_id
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


def serialize_post(row, now=None, default_days=DEFAULT_APPROVAL_DAYS):
    now = now or now_local()
    post_at = local(row["post_at"])
    status = row["status"]
    published = status == "published"
    competence = month_start(post_at)

    due_field = STAGE_DUE_FIELD.get(status)
    stage_due = row.get(due_field) if due_field else None

    waiting_days = None
    if (
        status in ("client", "adjustments", "plan_client", "plan_approved")
        and row.get("adjust_source") != "internal"
        and row.get("status_changed_at")
    ):
        waiting_days = (now - local(row["status_changed_at"])).days

    approval_days = row.get("client_approval_days") or default_days
    auto_approve_at = (
        approval_deadline(row.get("client_since"), approval_days)
        if status in CLIENT_WAIT_STATUSES
        else None
    )

    post = {
        "id": str(row["id"]),
        "client_id": str(row["client_id"]),
        "client_name": row.get("client_name"),
        "client_color": _client_color(row["client_id"]),
        "collab_ids": list(row.get("collab_ids") or []),
        "collab_names": list(row.get("collab_names") or []),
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
        "adjust_source": row.get("adjust_source") if status == "adjustments" else None,
        "status_color": POST_STATUS_COLORS.get(status, "#8a94a6"),
        "title": row.get("title"),
        "support_text": row.get("support_text"),
        "script": row.get("script"),
        "edit_notes": row.get("edit_notes"),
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
        "late": bool(post_at < now and status not in ("scheduled", "published")),
        "published_at": local(row.get("published_at")),
        "rounds": row.get("rounds") or 0,
        "had_changes": bool(row.get("had_changes")),
        "waiting_days": waiting_days,
        "status_changed_at": local(row.get("status_changed_at")),
        "caption_ready": bool(row.get("caption_ready")),
        "scheduled": bool(row.get("scheduled")),
        "auto_approved": bool(row.get("auto_approved")),
        "approval_days": approval_days,
        "auto_approve_at": auto_approve_at,
        "cover_link": row.get("cover_link"),
        "video_url": row.get("video_url"),
        "preview": media_preview(
            row.get("file_url"),
            row.get("published_url"),
            row["format"] == "video",
            row.get("cover_link"),
            row.get("video_url"),
        ),
    }
    # Em ajuste: na revisão interna, com ajuste pedido pelo cliente ou com
    # tarefa de ajuste aberta (reprovada). A arte ainda vai mudar.
    post["in_adjustment"] = status in ADJUSTING_STATUSES or bool(
        row.get("has_open_adjust")
    )
    # Miniatura nas listas (capa, vídeo do Drive ou arquivo).
    post["cover_url"] = (post["preview"] or {}).get("thumb")
    # Prévia na página da peça: a pasta do Drive (cards do carrossel) e a capa.
    folder = _media_from_link(row.get("file_url"))
    post["folder_embed"] = folder["embed_full"] if folder and folder["kind"] == "folder" else None
    cover = _media_from_link(row.get("cover_link"))
    post["cover_thumb"] = cover.get("thumb") if cover else None
    post["milestones"] = post_milestones(post)
    return post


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
        # O cliente da peça ou um cliente em collab nela.
        where.append(
            "(p.client_id = %s OR EXISTS (SELECT 1 FROM social_post_collabs pc "
            "WHERE pc.post_id = p.id AND pc.client_id = %s))"
        )
        params += [filters["client_id"], filters["client_id"]]

    if _uuid_or_none(filters.get("calendar_id")):
        if filters.get("with_collabs"):
            # Cronograma: as peças dele e as collabs do cliente no mesmo mês.
            where.append(
                """(p.calendar_id = %s OR EXISTS (
                    SELECT 1 FROM social_post_collabs pc
                    JOIN social_calendars oc ON oc.id = %s
                    WHERE pc.post_id = p.id AND pc.client_id = oc.client_id
                      AND p.post_at >= oc.competence::timestamp AT TIME ZONE 'America/Sao_Paulo'
                      AND p.post_at < (oc.competence + interval '1 month')::timestamp
                                      AT TIME ZONE 'America/Sao_Paulo'
                ))"""
            )
            params += [filters["calendar_id"], filters["calendar_id"]]
        else:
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
        where.append("p.post_at < now() AND p.status NOT IN ('scheduled', 'published')")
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
            default_days = get_default_approval_days(cur)

    now = now_local()
    return [serialize_post(row, now, default_days) for row in rows]


def get_post(post_id, cur=None):
    if not _uuid_or_none(str(post_id)):
        return None

    query = _POST_SELECT + " WHERE p.id = %s"

    if cur is not None:
        cur.execute(query, (str(post_id),))
        row = cur.fetchone()
        default_days = get_default_approval_days(cur)
    else:
        with get_db_connection() as conn:
            with conn.cursor(row_factory=dict_row) as c:
                c.execute(query, (str(post_id),))
                row = c.fetchone()
                default_days = get_default_approval_days(c)

    return serialize_post(row, default_days=default_days) if row else None


_CALENDAR_SELECT = """
    SELECT
        cal.*,
        c.name AS client_name,
        u.name AS approved_by_name,
        ow.name AS owner_name,
        cs.approval_days AS client_approval_days,
        COALESCE(pc.total, 0) AS post_count,
        COALESCE(pc.approved, 0) AS post_approved,
        COALESCE(pc.published, 0) AS post_published,
        COALESCE(pc.m_art, 0) AS m_art,
        COALESCE(pc.m_caption, 0) AS m_caption,
        COALESCE(pc.m_sent, 0) AS m_sent,
        COALESCE(pc.m_scheduled, 0) AS m_scheduled,
        last_sent.created_at AS last_sent_at
    FROM social_calendars cal
    JOIN clients c ON c.id = cal.client_id
    LEFT JOIN users u ON u.id = cal.approved_by
    LEFT JOIN users ow ON ow.id = cal.owner_id
    LEFT JOIN social_client_settings cs ON cs.client_id = cal.client_id
    LEFT JOIN LATERAL (
        -- Mesmas regras de post_milestones().
        SELECT
            count(*)::int AS total,
            count(*) FILTER (
                WHERE status IN ('approved', 'scheduled', 'published')
            )::int AS approved,
            count(*) FILTER (WHERE status = 'published')::int AS published,
            count(*) FILTER (
                WHERE (format = 'video' AND NULLIF(video_url, '') IS NOT NULL)
                   OR (format <> 'video' AND NULLIF(cover_link, '') IS NOT NULL)
                   OR status = 'published'
            )::int AS m_art,
            count(*) FILTER (
                WHERE caption_ready OR status = 'published'
            )::int AS m_caption,
            count(*) FILTER (
                WHERE scheduled
                   OR status IN ('client', 'approved', 'scheduled', 'published')
                   OR (status = 'adjustments' AND adjust_source IS DISTINCT FROM 'internal')
            )::int AS m_sent,
            count(*) FILTER (
                WHERE scheduled OR status IN ('scheduled', 'published')
            )::int AS m_scheduled
        FROM social_posts sp
        WHERE sp.calendar_id = cal.id
           OR (sp.id IN (SELECT post_id FROM social_post_collabs
                         WHERE client_id = cal.client_id)
               AND sp.post_at >= cal.competence::timestamp AT TIME ZONE 'America/Sao_Paulo'
               AND sp.post_at < (cal.competence + interval '1 month')::timestamp
                                AT TIME ZONE 'America/Sao_Paulo')
    ) pc ON TRUE
    LEFT JOIN LATERAL (
        SELECT created_at FROM social_approval_events
        WHERE calendar_id = cal.id
          AND kind IN ('sent_to_client', 'changes_sent')
        ORDER BY created_at DESC LIMIT 1
    ) last_sent ON TRUE
"""


def calendar_is_late(status, competence, develop_on, today):
    """
    Atrasado: passou o dia de desenvolver e ele nem foi para aprovação,
    ou o mês do cronograma começou e ele ainda não foi aprovado.
    """
    if status == "approved":
        return False
    if develop_on and develop_on < today and status in ("to_develop", "developing"):
        return True
    return today >= competence


def serialize_calendar(row, now=None, default_days=DEFAULT_APPROVAL_DAYS):
    now = now or now_local()
    today = now.date()
    competence = row["competence"]
    status = row["status"]
    waiting_days = None

    if status in ("internal_review", "client", "adjusting"):
        since = row.get("status_changed_at") or row.get("updated_at")
        if status == "client":
            since = row.get("client_since") or since
        if since:
            waiting_days = (now - local(since)).days

    total = row.get("post_count") or 0
    published = row.get("post_published") or 0
    progress = progress_from_counts(
        total,
        {
            "art": row.get("m_art"),
            "caption": row.get("m_caption"),
            "sent": row.get("m_sent"),
            "scheduled": row.get("m_scheduled"),
            "published": published,
        },
    )
    approval_days = row.get("client_approval_days") or default_days
    develop_on = row.get("develop_on")

    return {
        "id": str(row["id"]),
        "client_id": str(row["client_id"]),
        "client_name": row.get("client_name"),
        "client_color": _client_color(row["client_id"]),
        "competence": competence,
        "competence_label": competence_label(competence),
        "competence_name": competence_name(competence),
        "competence_input": competence.strftime("%Y-%m"),
        "status": status,
        "status_label": CALENDAR_STATUSES.get(status, status),
        "status_color": CALENDAR_STATUS_COLORS.get(status, "#8a94a6"),
        "next_status": next_calendar_status(status),
        "approved": status == "approved",
        "auto_approved": bool(row.get("auto_approved")),
        "owner_id": str(row["owner_id"]) if row.get("owner_id") else None,
        "owner_name": row.get("owner_name"),
        "develop_on": develop_on,
        "late": calendar_is_late(status, competence, develop_on, today),
        "sent_at": local(row.get("sent_at")),
        "approved_at": local(row.get("approved_at")),
        "approved_by_name": row.get("approved_by_name"),
        "status_changed_at": local(row.get("status_changed_at")),
        "approval_days": approval_days,
        "auto_approve_at": (
            approval_deadline(row.get("client_since"), approval_days)
            if status == "client"
            else None
        ),
        "editorial_line_url": row.get("editorial_line_url"),
        "notes": row.get("notes"),
        "post_count": total,
        "post_approved": row.get("post_approved") or 0,
        "post_published": published,
        "progress": progress,
        "waiting_days": waiting_days,
    }


CALENDAR_PERIODS = {
    "abertos": "Em aberto",
    "atual": "Mês atual",
    "proximo": "Próximo mês",
    "daqui2": "Daqui a 2 meses",
    "concluidos": "Concluídos",
}
DEFAULT_CALENDAR_PERIOD = "abertos"


def calendar_is_done(calendar):
    """Concluído: aprovado e com 100% (todas as peças publicadas)."""
    progress = calendar.get("progress") or {}
    return bool(
        calendar.get("approved")
        and progress.get("total")
        and progress.get("percent", 0) >= 100
    )


def filter_calendar_period(calendars, period, today):
    """Aplica o período (Em aberto, Mês atual, Próximo mês, Concluídos)."""
    current = month_start(today)
    if period == "atual":
        return [c for c in calendars if c["competence"] == current]
    if period == "proximo":
        nxt = add_months(current, 1)
        return [c for c in calendars if c["competence"] == nxt]
    if period == "daqui2":
        later = add_months(current, 2)
        return [c for c in calendars if c["competence"] == later]
    if period == "concluidos":
        return [c for c in calendars if calendar_is_done(c)]
    return [c for c in calendars if not calendar_is_done(c)]


def list_calendars(
    client_id=None,
    competences=None,
    statuses=None,
    owner_id=None,
    since=None,
    until=None,
    develop_from=None,
    develop_to=None,
    late=False,
):
    """
    Cronogramas com os filtros. since/until limitam a competência;
    develop_from/develop_to, o dia de desenvolvimento.
    """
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

    if _uuid_or_none(owner_id):
        where.append("cal.owner_id = %s")
        params.append(str(owner_id))

    if since:
        where.append("cal.competence >= %s")
        params.append(since)

    if until:
        where.append("cal.competence <= %s")
        params.append(until)

    if develop_from:
        where.append("cal.develop_on >= %s")
        params.append(develop_from)

    if develop_to:
        where.append("cal.develop_on <= %s")
        params.append(develop_to)

    query = _CALENDAR_SELECT
    if where:
        query += " WHERE " + " AND ".join(where)
    query += " ORDER BY cal.competence DESC, lower(c.name)"

    with get_db_connection() as conn:
        with conn.cursor(row_factory=dict_row) as cur:
            cur.execute(query, params)
            rows = cur.fetchall()
            default_days = get_default_approval_days(cur)

    now = now_local()
    calendars = [serialize_calendar(row, now, default_days) for row in rows]
    if late:
        calendars = [c for c in calendars if c["late"]]
    return calendars


def get_calendar(calendar_id, cur=None):
    if not _uuid_or_none(str(calendar_id)):
        return None

    query = _CALENDAR_SELECT + " WHERE cal.id = %s"

    if cur is not None:
        cur.execute(query, (str(calendar_id),))
        row = cur.fetchone()
        default_days = get_default_approval_days(cur)
    else:
        with get_db_connection() as conn:
            with conn.cursor(row_factory=dict_row) as c:
                c.execute(query, (str(calendar_id),))
                row = c.fetchone()
                default_days = get_default_approval_days(c)

    return serialize_calendar(row, default_days=default_days) if row else None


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

    names = POST_STATUSES if post_id else CALENDAR_STATUSES
    colors = POST_STATUS_COLORS if post_id else CALENDAR_STATUS_COLORS

    def stage(value):
        return {"label": names.get(value, value), "color": colors.get(value)}

    return [
        {
            "id": str(row["id"]),
            "kind": row["kind"],
            "label": EVENT_KINDS.get(row["kind"], row["kind"]),
            "round": row["round"],
            "comment": row.get("comment"),
            # Mudança de etapa: from/to são chaves de etapa; nas demais
            # (datas, pessoas, campos) já são texto pronto.
            "from": stage(row["from_value"]) if row.get("from_value") else None,
            "to": stage(row["to_value"]) if row.get("to_value") else None,
            "approval": row["kind"]
            in (
                "sent_to_client",
                "changes_sent",
                "client_requested_changes",
                "client_approved",
                "auto_approved",
            ),
            "created_by_name": row.get("created_by_name")
            or ("Automático" if row["kind"] == "auto_approved" else None),
            "created_at": local(row["created_at"]),
        }
        for row in rows
    ]


# ============================================================
# CHAT INTERNO (peça e cronograma)
# ============================================================

MAX_MESSAGE = 4000


def _message_target(post_id=None, calendar_id=None):
    if post_id:
        return "post_id", str(post_id)
    return "calendar_id", str(calendar_id)


def list_messages(post_id=None, calendar_id=None):
    """Mensagens do chat, da mais antiga para a mais recente."""
    column, value = _message_target(post_id, calendar_id)
    with get_db_connection() as conn:
        with conn.cursor(row_factory=dict_row) as cur:
            cur.execute(
                f"""
                SELECT m.id, m.body, m.created_at, m.author_id,
                       u.name AS author_name, u.avatar_url AS author_avatar
                FROM social_messages m
                LEFT JOIN users u ON u.id = m.author_id
                WHERE m.{column} = %s
                ORDER BY m.created_at, m.id
                """,
                (value,),
            )
            rows = cur.fetchall()

    return [
        {
            "id": str(row["id"]),
            "body": row["body"],
            "author_id": str(row["author_id"]) if row["author_id"] else None,
            "author_name": row["author_name"] or "Usuário removido",
            "author_avatar": row["author_avatar"],
            "created_at": local(row["created_at"]),
        }
        for row in rows
    ]


def add_message(body, author_id, post_id=None, calendar_id=None):
    """Grava a mensagem. Retorna a mensagem de erro ou None."""
    body = (body or "").strip()
    if not body:
        return "Escreva a mensagem."
    if len(body) > MAX_MESSAGE:
        return f"A mensagem passou de {MAX_MESSAGE} caracteres."

    column, value = _message_target(post_id, calendar_id)
    with get_db_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                f"""
                INSERT INTO social_messages ({column}, author_id, body)
                VALUES (%s, %s, %s)
                """,
                (value, author_id, body),
            )
        conn.commit()
    return None


def delete_message(message_id, user_id, role):
    """Apaga a mensagem: o autor ou quem administra. Retorna o alvo."""
    with get_db_connection() as conn:
        with conn.cursor(row_factory=dict_row) as cur:
            cur.execute(
                "SELECT post_id, calendar_id, author_id FROM social_messages WHERE id = %s",
                (str(message_id),),
            )
            row = cur.fetchone()
            if not row:
                return None, "Mensagem não encontrada."
            is_author = row["author_id"] and str(row["author_id"]) == str(user_id)
            if not is_author and role not in FALLBACK_APPROVER_ROLES:
                return row, "Só quem escreveu pode apagar a mensagem."
            cur.execute("DELETE FROM social_messages WHERE id = %s", (str(message_id),))
        conn.commit()
    return row, None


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
        elif event["kind"] in CLIENT_ANSWER_KINDS:
            if sent_at is not None:
                total += event["created_at"] - sent_at
                sent_at = None

    if sent_at is not None:
        total += now - sent_at

    return round(total.total_seconds() / 86400, 1)


# ============================================================
# HISTÓRICO
# ============================================================


def _insert_event(
    cur,
    actor_id,
    kind,
    comment=None,
    post_id=None,
    calendar_id=None,
    from_value=None,
    to_value=None,
    at=None,
):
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
            ({column}, kind, round, comment, from_value, to_value,
             created_by, created_at)
        -- clock_timestamp: dois eventos da mesma ação (ex.: aprovado
        -- internamente + enviado ao cliente) ficam na ordem em que aconteceram.
        VALUES (%s, %s, %s, %s, %s, %s, %s, COALESCE(%s, clock_timestamp()))
        """,
        (
            target,
            kind,
            round_number,
            comment,
            from_value,
            to_value,
            actor_id,
            at,
        ),
    )


def _record_transition(cur, actor_id, events, old, new, comment, **target):
    """
    Grava a mudança de etapa. `events` são os eventos de aprovação da
    transição [(kind, comment)]; sem nenhum, vira "Etapa alterada". O
    último evento leva o de/para.
    """
    events = events or [("status_changed", comment)]
    for index, (kind, text) in enumerate(events):
        last = index == len(events) - 1
        _insert_event(
            cur,
            actor_id,
            kind,
            text,
            from_value=old if last else None,
            to_value=new if last else None,
            **target,
        )


def _user_names(cur, ids):
    ids = [i for i in ids if i]
    if not ids:
        return {}
    cur.execute("SELECT id, name FROM users WHERE id = ANY(%s::uuid[])", (ids,))
    return {
        str(row["id"] if isinstance(row, dict) else row[0]): (
            row["name"] if isinstance(row, dict) else row[1]
        )
        for row in cur.fetchall()
    }


def _fmt_moment(value):
    return local(value).strftime("%d/%m/%Y %H:%M") if value else "—"


def _fmt_day(value):
    return value.strftime("%d/%m/%Y") if value else "—"


def _log_people_changes(cur, actor_id, before, after, labels, **target):
    """Um evento por pessoa trocada (de/para com os nomes)."""
    changed = [f for f in labels if (before.get(f) or None) != (after.get(f) or None)]
    if not changed:
        return
    names = _user_names(
        cur, [before.get(f) for f in changed] + [after.get(f) for f in changed]
    )
    for field in changed:
        _insert_event(
            cur,
            actor_id,
            "owner_changed",
            labels[field],
            from_value=names.get(before.get(field) or "", "ninguém"),
            to_value=names.get(after.get(field) or "", "ninguém"),
            **target,
        )


# ============================================================
# ESCRITA: PEÇA
# ============================================================

POST_TEXT_FIELDS = (
    "title",
    "support_text",
    "script",
    "edit_notes",
    "caption",
    "hashtags",
    "cta",
    "references_text",
)
POST_HIDDEN_TEXT_FIELDS = ("hashtags", "cta")
POST_URL_FIELDS = (
    "file_url",
    "cover_link",
    "video_url",
    "edit_card_url",
    "published_url",
)
POST_PERSON_FIELDS = ("owner_id", "designer_id", "editor_id", "approver_id")
POST_DUE_FIELDS = ("script_due", "recording_due", "design_due", "client_due")
POST_FLAG_FIELDS = ("caption_ready", "scheduled")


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
        # Hashtags e CTA saíram do formulário: o que já havia fica guardado.
        if field in POST_HIDDEN_TEXT_FIELDS:
            continue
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

    for field in POST_FLAG_FIELDS:
        data[field] = form.get(field) == "1"

    if form.get("collab_present") == "1":
        data["collab_ids"] = sorted(
            {
                cid
                for cid in (_uuid_or_none(v) for v in form.getlist("collab_ids"))
                if cid and cid != data.get("client_id")
            }
        )

    if form.get("number") is not None:
        try:
            number = int(str(form.get("number")).strip())
        except ValueError:
            number = 0
        if not 1 <= number <= 999:
            return None, "Informe o número do criativo (de 1 a 999)."
        data["number"] = number

    return data, None


def rename_post_code(cur, post_id, old_code, new_code, actor_id, note):
    """Registra a troca de código e renomeia as tarefas da peça."""
    _insert_event(
        cur,
        actor_id,
        "rescheduled",
        f"Novo código: {new_code} ({note})",
        post_id=str(post_id),
        from_value=old_code,
        to_value=new_code,
    )
    cur.execute(
        """
        UPDATE tasks t SET title = replace(t.title, %s, %s), updated_at = now()
        FROM social_task_links l
        WHERE l.task_id = t.id AND l.post_id = %s AND t.title LIKE %s
        """,
        (old_code + " ", new_code + " ", str(post_id), old_code + " %"),
    )


def change_post_number(cur, post, number, actor_id):
    """
    Muda o número do criativo no mesmo mês; se outro criativo do cliente
    já tinha esse número, os dois trocam.
    """
    competence = post["competence"]
    start = datetime.combine(competence, time.min, APP_TZ)
    end = datetime.combine(add_months(competence, 1), time.min, APP_TZ)
    cur.execute(
        """
        SELECT id, code FROM social_posts
        WHERE client_id = %s AND number = %s AND id <> %s
          AND post_at >= %s AND post_at < %s
        """,
        (str(post["client_id"]), number, str(post["id"]), start, end),
    )
    others = cur.fetchall()
    new_code = post_code(number, competence)
    old_code = post_code(post["number"], competence)
    for other in others:
        cur.execute(
            "UPDATE social_posts SET number = %s, code = %s, updated_at = now() WHERE id = %s",
            (post["number"], old_code, other["id"]),
        )
        rename_post_code(cur, other["id"], other["code"], old_code, actor_id,
                         f"trocou de número com o {new_code}")
    cur.execute(
        "UPDATE social_posts SET number = %s, code = %s, updated_at = now() WHERE id = %s",
        (number, new_code, str(post["id"])),
    )
    rename_post_code(cur, post["id"], post["code"], new_code, actor_id,
                     "número ajustado à mão")


def save_collabs(cur, post, collab_ids, actor_id):
    """Troca os clientes em collab da peça (o cliente principal fica fora)."""
    wanted = {c for c in collab_ids if c and c != str(post["client_id"])}
    current = set(post.get("collab_ids") or [])
    if wanted != current:
        _replace_collabs(cur, post, wanted, actor_id)
    if wanted and post.get("post_at"):
        ensure_collab_calendars(cur, post, wanted, actor_id)


def _replace_collabs(cur, post, wanted, actor_id):
    cur.execute("DELETE FROM social_post_collabs WHERE post_id = %s", (post["id"],))
    for client_id in sorted(wanted):
        cur.execute(
            "INSERT INTO social_post_collabs (post_id, client_id) VALUES (%s, %s) "
            "ON CONFLICT DO NOTHING",
            (post["id"], client_id),
        )
    cur.execute(
        "SELECT string_agg(name, ', ' ORDER BY name) AS names FROM clients WHERE id = ANY(%s::uuid[])",
        (sorted(wanted),),
    )
    row = cur.fetchone()
    names = (row["names"] if isinstance(row, dict) else row[0]) if row else None
    _insert_event(
        cur,
        actor_id,
        "edited",
        f"Collab com: {names}" if names else "Collab removida",
        post_id=post["id"],
    )


_COLLAB_CALENDAR_FIELDS = (
    "status", "status_changed_at", "sent_at", "client_since",
    "approved_at", "approved_by", "auto_approved",
)


def ensure_collab_calendars(cur, post, client_ids, actor_id):
    """
    Cada cliente em collab tem o cronograma do mês da peça: quando não
    tem, nasce um (sem tarefas, as peças são do cronograma principal),
    na mesma etapa do cronograma da peça.
    """
    competence = competence_of(post["post_at"])
    main_id = post.get("calendar_id")
    created = 0
    for client_id in sorted(client_ids):
        if find_calendar(client_id, competence, cur):
            continue
        cur.execute(
            """
            INSERT INTO social_calendars
                (client_id, competence, status, owner_id, develop_on, created_by)
            SELECT %(client)s, %(competence)s, COALESCE(m.status, 'to_develop'),
                   m.owner_id, m.develop_on, %(actor)s
            FROM (SELECT 1) one
            LEFT JOIN social_calendars m ON m.id = %(main)s::uuid
            RETURNING id
            """,
            {"client": client_id, "competence": competence,
             "actor": actor_id, "main": str(main_id) if main_id else None},
        )
        new_id = str(cur.fetchone()["id"])
        _insert_event(
            cur, actor_id, "created",
            "Criado pela collab: as peças são do cronograma do cliente principal.",
            calendar_id=new_id,
        )
        created += 1
    if main_id:
        sync_collab_calendars(cur, main_id)
    return created


def sync_collab_calendars(cur, calendar_id):
    """
    Cronogramas só de collab (sem peças próprias) acompanham a etapa do
    cronograma de onde vêm as peças deles (mesmo mês).
    """
    sets = ", ".join(f"{f} = m.{f}" for f in _COLLAB_CALENDAR_FIELDS)
    cur.execute(
        f"""
        UPDATE social_calendars oc
        SET {sets}, updated_at = now()
        FROM social_calendars m
        WHERE m.id = %(id)s
          AND oc.id <> m.id
          AND oc.competence = m.competence
          AND oc.status IS DISTINCT FROM m.status
          AND NOT EXISTS (SELECT 1 FROM social_posts own WHERE own.calendar_id = oc.id)
          AND EXISTS (
              SELECT 1 FROM social_posts p
              JOIN social_post_collabs pc ON pc.post_id = p.id
              WHERE p.calendar_id = m.id AND pc.client_id = oc.client_id
          )
        """,
        {"id": str(calendar_id)},
    )
    return cur.rowcount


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
            if data.get("collab_ids"):
                save_collabs(
                    cur,
                    {"id": post_id, "client_id": data["client_id"], "collab_ids": [],
                     "post_at": data["post_at"], "calendar_id": calendar_id},
                    data["collab_ids"],
                    actor_id,
                )
            from services import social_planning as sp

            sp.sync_recording_task(cur, post_id, actor_id)
        conn.commit()

    return post_id


def insert_post(cur, data, actor_id, comment=None):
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
        *POST_FLAG_FIELDS,
    )
    values = {field: data.get(field) for field in fields}
    values["status"] = values["status"] or "pauta"
    values["origin"] = values["origin"] or "organic"
    for field in POST_FLAG_FIELDS:
        values[field] = bool(values[field])
    values["created_by"] = actor_id

    columns = ", ".join((*fields, "created_by"))
    placeholders = ", ".join(f"%({f})s" for f in (*fields, "created_by"))

    cur.execute(
        f"INSERT INTO social_posts ({columns}) VALUES ({placeholders}) RETURNING id",
        values,
    )
    row = cur.fetchone()
    post_id = str(row["id"] if isinstance(row, dict) else row[0])
    _insert_event(
        cur,
        actor_id,
        "created",
        comment,
        post_id=post_id,
        to_value=values["status"],
    )
    return post_id


def _changed_fields(post, data):
    """Rótulos dos campos que mudaram no formulário da peça."""
    labels = []
    for field, label in POST_FIELD_LABELS.items():
        if field not in data:
            continue
        before = post.get(field)
        after = data.get(field)
        if (before or None) != (after or None):
            labels.append(label)
    return labels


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
        *POST_FLAG_FIELDS,
    ]
    values = {field: data.get(field) for field in fields}
    values["id"] = post["id"]

    with get_db_connection() as conn:
        with conn.cursor(row_factory=dict_row) as cur:
            extra = ""
            new_status = None

            if competence_of(data["post_at"]) != post["competence"]:
                number, code, calendar_id = _renumber(
                    cur, post["id"], post["client_id"], data["post_at"]
                )
                values.update(number=number, code=code, calendar_id=calendar_id)
                extra = _RENUMBER_SQL

            # Peça que deixou de ser vídeo não fica parada na Gravação.
            if post["status"] == "recording" and data["format"] != "video":
                extra += ", status = 'design', status_changed_at = now()"
                new_status = "design"

            assignments = ", ".join(f"{f} = %({f})s" for f in fields)
            cur.execute(
                f"""
                UPDATE social_posts
                SET {assignments}{extra}, updated_at = now()
                WHERE id = %(id)s
                """,
                values,
            )

            target = {"post_id": post["id"]}

            if data["post_at"] != post["post_at"]:
                comment = None
                if values.get("code"):
                    comment = f"Novo código: {values['code']}"
                _insert_event(
                    cur,
                    actor_id,
                    "rescheduled",
                    comment,
                    from_value=_fmt_moment(post["post_at"]),
                    to_value=_fmt_moment(data["post_at"]),
                    **target,
                )
                from services import social_planning as sp

                sp.reschedule_check_task(cur, post["id"], data["post_at"])

            from services import social_planning as sp

            sp.sync_recording_task(
                cur,
                post["id"],
                actor_id,
                date_changed=data.get("recording_due") != post.get("recording_due"),
            )
            sp.sync_post_drive(cur, post["id"], post.get("file_url"), data.get("file_url"))

            if "collab_ids" in data:
                save_collabs(
                    cur,
                    {**post, "post_at": data["post_at"],
                     "calendar_id": values.get("calendar_id", post.get("calendar_id"))},
                    data["collab_ids"],
                    actor_id,
                )

            _log_people_changes(cur, actor_id, post, data, PERSON_LABELS, **target)

            # Número ajustado à mão (só no mesmo mês; mudar de mês renumera).
            if (
                not extra.startswith(_RENUMBER_SQL)
                and data.get("number")
                and data["number"] != post.get("number")
            ):
                change_post_number(cur, post, data["number"], actor_id)

            # Já em Design e edição: designer/editor definido depois de mudar
            # a etapa também ganha a tarefa (a etapa só cria na entrada).
            if (new_status or post["status"]) == "design":
                sp.sync_design_tasks(cur, post["id"], actor_id)

            notes = _changed_fields(post, data)
            for field, on, off in (
                ("caption_ready", "Legenda marcada como pronta", "Legenda desmarcada"),
                ("scheduled", "Marcada como programada", "Programação desmarcada"),
            ):
                if bool(data.get(field)) != bool(post.get(field)):
                    notes.append(on if data.get(field) else off)
            if notes:
                _insert_event(cur, actor_id, "edited", ", ".join(notes), **target)

            if new_status:
                _record_transition(
                    cur,
                    actor_id,
                    None,
                    post["status"],
                    new_status,
                    "A peça deixou de ser vídeo.",
                    **target,
                )
        conn.commit()


INLINE_FIELDS = ("title", "format", "post_at", "owner_id")


def update_post_field(post, field, value, actor_id, valid_user_ids):
    """
    Edição rápida de uma coluna na Lista por cliente: muda só o campo
    pedido e salva pelo mesmo caminho do formulário (histórico, novo
    código quando muda de mês). Retorna a mensagem de erro ou None.
    """
    if field not in INLINE_FIELDS:
        return "Campo inválido."

    data = {
        f: post.get(f)
        for f in (
            "format",
            "post_at",
            "pillar",
            "origin",
            *POST_URL_FIELDS,
            *POST_PERSON_FIELDS,
            *POST_DUE_FIELDS,
            *POST_FLAG_FIELDS,
        )
    }

    if field == "title":
        data["title"] = clean_text(value)
    elif field == "format":
        if value not in FORMATS:
            return "Selecione o formato."
        data["format"] = value
    elif field == "post_at":
        post_at = parse_post_at(value)
        if not post_at:
            return "Informe a data e a hora de postagem."
        data["post_at"] = post_at
    else:
        owner = _uuid_or_none(value)
        if owner and owner not in valid_user_ids:
            return "Pessoa inválida."
        data["owner_id"] = owner

    update_post(post, data, actor_id)
    return None


def transfer_targets(post):
    """Outros cronogramas do mesmo cliente, para transferir a peça."""
    with get_db_connection() as conn:
        rows = conn.execute(
            """
            SELECT id, competence FROM social_calendars
            WHERE client_id = %s AND competence <> %s
            ORDER BY competence
            """,
            (str(post["client_id"]), post["competence"]),
        ).fetchall()

    targets = []
    for row in rows:
        competence = row[1]
        day = min(local(post["post_at"]).day, month_end(competence).day)
        targets.append(
            {
                "id": str(row[0]),
                "label": competence_name(competence).capitalize(),
                "first": competence.isoformat(),
                "last": month_end(competence).isoformat(),
                "suggested": competence.replace(day=day).isoformat(),
            }
        )
    return targets


def transfer_post(post, calendar_id, new_day, actor_id):
    """
    Passa a peça para outro cronograma do mesmo cliente: a data vai para
    o mês dele (horário mantido) e a peça ganha o código do novo mês.
    Retorna (post_at, erro).
    """
    calendar = get_calendar(calendar_id) if calendar_id else None
    if not calendar or calendar["client_id"] != str(post["client_id"]):
        return None, "Escolha um cronograma do mesmo cliente."
    if calendar["id"] == post.get("calendar_id"):
        return None, "A peça já está nesse cronograma."
    if not new_day:
        return None, "Escolha o dia da postagem."
    if month_start(new_day) != calendar["competence"]:
        return None, (
            "O dia precisa ser de "
            f"{competence_name(calendar['competence'])}."
        )
    return reschedule_post(post, new_day, actor_id, transfer_to=calendar), None


def reschedule_post(post, new_day, actor_id, transfer_to=None):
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
            notes = []
            if transfer_to:
                notes.append(
                    "Transferida para o cronograma de "
                    f"{competence_name(transfer_to['competence'])}"
                )
            if values.get("code"):
                notes.append(f"Novo código: {values['code']}")
            _insert_event(
                cur,
                actor_id,
                "rescheduled",
                ". ".join(notes) or None,
                post_id=post["id"],
                from_value=_fmt_moment(post["post_at"]),
                to_value=_fmt_moment(post_at),
            )
            from services import social_planning as sp

            sp.reschedule_check_task(cur, post["id"], post_at)

            # Collab: o cliente da collab ganha o cronograma do novo mês.
            if values.get("code") and post.get("collab_ids"):
                ensure_collab_calendars(
                    cur,
                    {**post, "post_at": post_at,
                     "calendar_id": values.get("calendar_id")},
                    post["collab_ids"],
                    actor_id,
                )
        conn.commit()

    return post_at


def delete_post(post_id):
    with get_db_connection() as conn:
        conn.execute("DELETE FROM social_posts WHERE id = %s", (str(post_id),))
        conn.commit()


def can_decide_review(post, user_id, role):
    """
    Quem passa a peça da Revisão interna adiante (ou reprova): o aprovador
    da peça e, sempre, os administradores.
    """
    if role == "admin":
        return True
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

    # Voltar de "Com o cliente" para a Revisão interna (ou antes): quando
    # a equipe viu algo a melhorar antes do cliente responder. Só quem
    # aprova a peça, admin, coordenador ou gestor.
    if old == "client" and new_status not in ("adjustments", "approved", "scheduled"):
        backward = status_index(new_status) < status_index(old)
        if not backward or not (
            role in FALLBACK_APPROVER_ROLES or can_decide_review(post, actor_id, role)
        ):
            return None, (
                'De "Com o cliente" a peça só vai para Ajustes '
                "ou para Aprovado ou Programado. Voltar para a Revisão interna "
                "é com quem aprova a peça, admin ou coordenador."
            )

    if new_status == "adjustments" and old == "internal_review":
        return reject_review(post, actor_id, role, comment)

    if new_status == "adjustments":
        if old != "client":
            return None, (
                "Só peças na Revisão interna (reprovadas) ou com o cliente "
                "vão para Ajustes."
            )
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
            events = []

            if old == "internal_review" and forward:
                events.append(("internal_approved", comment))

            if new_status == "client":
                kind = (
                    "changes_sent"
                    if old == "adjustments" and not internal_adjust(post)
                    else "sent_to_client"
                )
                events.append((kind, comment))
                sets += ["client_since = now()", "auto_approved = FALSE"]
            elif new_status == "plan_client":
                # Etapa do cronograma: não conta como rodada do criativo.
                sets.append("client_since = now()")
            elif old in CLIENT_WAIT_STATUSES:
                sets.append("client_since = NULL")

            if new_status == "adjustments":
                events.append(("client_requested_changes", comment))
                sets.append("adjust_source = 'client'")
            elif old == "adjustments":
                sets.append("adjust_source = NULL")

            if new_status in ("approved", "scheduled") and (
                old == "client" or (old == "adjustments" and not internal_adjust(post))
            ):
                events.append(("client_approved", comment))

            # Etapa Programado marca o "Programado" da peça (barra de progresso).
            if new_status == "scheduled":
                sets.append("scheduled = TRUE")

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
            _record_transition(
                cur, actor_id, events, old, new_status, comment, post_id=post["id"]
            )

            tasks = sp.sync_post_tasks(
                cur, post, old, new_status, actor_id, comment=comment
            )

        conn.commit()

    return {
        "status": new_status,
        "warning": warning,
        "tasks": tasks,
        "adjust": new_status == "adjustments",
    }, None


def reject_review(post, actor_id, role, comment):
    """Reprovação interna: a peça vai para Ajustes (ajuste interno), com comentário."""
    if post["status"] != "internal_review":
        return None, "A peça não está na Revisão interna."

    if not can_decide_review(post, actor_id, role):
        who = post.get("approver_name") or "quem aprova"
        return None, f"Só {who} pode reprovar a peça."

    comment = clean_text(comment, MAX_COMMENT)
    if not comment:
        return None, "Escreva o motivo da reprovação."

    back = "adjustments"

    with get_db_connection() as conn:
        with conn.cursor(row_factory=dict_row) as cur:
            _insert_event(
                cur,
                actor_id,
                "internal_rejected",
                comment,
                post_id=post["id"],
                from_value="internal_review",
                to_value=back,
            )
            cur.execute(
                """
                UPDATE social_posts
                SET status = %s, adjust_source = 'internal',
                    status_changed_at = now(), updated_at = now(),
                    client_since = NULL
                WHERE id = %s
                """,
                (back, post["id"]),
            )

            from services import social_planning as sp

            tasks = sp.create_adjust_task(cur, post, comment, actor_id)
        conn.commit()

    warning = None
    if not tasks:
        warning = (
            "A peça não tem designer, editor nem responsável: "
            "a tarefa de ajuste não foi criada."
        )
    return {"status": back, "warning": warning, "tasks": tasks, "adjust": True}, None


# ============================================================
# ESCRITA: CRONOGRAMA
# ============================================================


def can_decide_calendar_review(user_id, role, approver_id=None):
    """Quem aprova o cronograma internamente (supervisor)."""
    if role == "admin" or (approver_id and str(approver_id) == str(user_id)):
        return True
    return role in FALLBACK_APPROVER_ROLES


def parse_calendar_form(form, valid_user_ids):
    """Campos editáveis do cronograma: (dados, erro)."""
    owner = _uuid_or_none(form.get("owner_id"))
    if owner and owner not in valid_user_ids:
        return None, "Pessoa inválida."

    develop_raw = (form.get("develop_on") or "").strip()
    develop_on = parse_date(develop_raw)
    if develop_raw and not develop_on:
        return None, "Data de desenvolvimento inválida."

    return {
        "owner_id": owner,
        "develop_on": develop_on,
        "editorial_line_url": clean_url(form.get("editorial_line_url")),
        "notes": clean_text(form.get("notes")),
    }, None


def update_calendar(calendar, data, actor_id, role):
    """Salva responsável, dia de desenvolvimento, linha editorial e notas."""
    if not can_edit(role):
        return "Você não tem permissão para mexer nos cronogramas."

    if not data.get("owner_id") and calendar["status"] != "to_develop":
        return (
            "O cronograma precisa de um responsável depois de "
            '"Falta desenvolver".'
        )

    with get_db_connection() as conn:
        with conn.cursor(row_factory=dict_row) as cur:
            cur.execute(
                """
                UPDATE social_calendars
                SET owner_id = %(owner_id)s,
                    develop_on = %(develop_on)s,
                    editorial_line_url = %(editorial_line_url)s,
                    notes = %(notes)s,
                    updated_at = now()
                WHERE id = %(id)s
                """,
                {**data, "id": calendar["id"]},
            )

            target = {"calendar_id": calendar["id"]}
            _log_people_changes(
                cur,
                actor_id,
                calendar,
                data,
                {"owner_id": "Responsável pelo cronograma"},
                **target,
            )
            if data["develop_on"] != calendar["develop_on"]:
                _insert_event(
                    cur,
                    actor_id,
                    "rescheduled",
                    "Dia de desenvolvimento",
                    from_value=_fmt_day(calendar["develop_on"]),
                    to_value=_fmt_day(data["develop_on"]),
                    **target,
                )
            notes = [
                label
                for field, label in (
                    ("editorial_line_url", "Linha editorial"),
                    ("notes", "Observações"),
                )
                if (calendar.get(field) or None) != (data.get(field) or None)
            ]
            if notes:
                _insert_event(cur, actor_id, "edited", ", ".join(notes), **target)

            from services import social_planning as sp

            sp.sync_calendar_task(
                cur,
                calendar["id"],
                actor_id,
                owner=(calendar.get("owner_id") or None)
                != (data.get("owner_id") or None),
                due=data["develop_on"] != calendar["develop_on"],
            )
        conn.commit()

    return None


def set_develop_on(calendar, day, actor_id, role):
    """Arrastar no calendário: muda o dia de desenvolvimento."""
    if not can_edit(role):
        return "Você não tem permissão para mexer nos cronogramas."

    with get_db_connection() as conn:
        with conn.cursor(row_factory=dict_row) as cur:
            cur.execute(
                """
                UPDATE social_calendars
                SET develop_on = %s, updated_at = now()
                WHERE id = %s
                """,
                (day, calendar["id"]),
            )
            _insert_event(
                cur,
                actor_id,
                "rescheduled",
                "Dia de desenvolvimento",
                calendar_id=calendar["id"],
                from_value=_fmt_day(calendar["develop_on"]),
                to_value=_fmt_day(day),
            )

            from services import social_planning as sp

            sp.sync_calendar_task(cur, calendar["id"], actor_id, due=True)
        conn.commit()

    return None


def check_calendar_move(calendar, new_status, actor_id, role, comment, approver_id):
    """Regras de mudança de etapa do cronograma. Devolve o erro ou None."""
    old = calendar["status"]

    if not can_edit(role):
        return "Você não tem permissão para mexer nos cronogramas."

    if new_status not in CALENDAR_STATUSES:
        return "Etapa inválida."

    if new_status != "to_develop" and not calendar.get("owner_id"):
        return (
            "Defina o responsável pelo cronograma antes de tirá-lo de "
            '"Falta desenvolver".'
        )

    if old == "client" and new_status not in ("adjusting", "approved"):
        return (
            'De "Em aprovação pelo cliente" o cronograma só vai para '
            '"Em ajuste" ou "Aprovado".'
        )

    if new_status == "adjusting":
        if old != "client":
            return 'Só cronogramas que estão com o cliente vão para "Em ajuste".'
        if not comment:
            return "Escreva o que o cliente pediu de ajuste no cronograma."

    forward = calendar_status_index(new_status) > calendar_status_index(old)
    if (
        old == "internal_review"
        and forward
        and not can_decide_calendar_review(actor_id, role, approver_id)
    ):
        return (
            "Só o supervisor (aprovador padrão do módulo, admin, coordenador "
            "ou supervisor) aprova o cronograma internamente."
        )

    return None


def move_calendar(calendar, new_status, actor_id, role, comment=None):
    """Muda a etapa do cronograma. Retorna (resultado, erro)."""
    from services import social_planning as sp

    old = calendar["status"]
    if new_status == old:
        return {"status": old}, None

    comment = clean_text(comment, MAX_COMMENT)
    error = check_calendar_move(
        calendar, new_status, actor_id, role, comment, sp.get_default_approver_id()
    )
    if error:
        return None, error

    forward = calendar_status_index(new_status) > calendar_status_index(old)

    with get_db_connection() as conn:
        with conn.cursor(row_factory=dict_row) as cur:
            sets = [
                "status = %(status)s",
                "status_changed_at = now()",
                "updated_at = now()",
            ]
            values = {"status": new_status, "id": calendar["id"], "actor": actor_id}
            events = []

            if old == "internal_review":
                kind = "internal_approved" if forward else "internal_rejected"
                events.append((kind, comment))

            if new_status == "client":
                kind = "changes_sent" if old == "adjusting" else "sent_to_client"
                events.append((kind, comment))
                sets += [
                    "sent_at = now()",
                    "client_since = now()",
                    "auto_approved = FALSE",
                ]
            elif old == "client":
                sets.append("client_since = NULL")

            if new_status == "adjusting":
                events.append(("client_requested_changes", comment))

            if new_status == "approved":
                sets += [
                    "approved_at = now()",
                    "approved_by = %(actor)s",
                    "auto_approved = FALSE",
                ]
                if old in ("client", "adjusting"):
                    events.append(("client_approved", comment))
            elif old == "approved":
                sets += [
                    "approved_at = NULL",
                    "approved_by = NULL",
                    "auto_approved = FALSE",
                ]

            cur.execute(
                f"UPDATE social_calendars SET {', '.join(sets)} WHERE id = %(id)s",
                values,
            )
            _record_transition(
                cur,
                actor_id,
                events,
                old,
                new_status,
                comment,
                calendar_id=calendar["id"],
            )
            sync_calendar_posts(cur, calendar["id"], new_status, actor_id)
            sync_collab_calendars(cur, calendar["id"])
            sp.sync_calendar_task(cur, calendar["id"], actor_id)
        conn.commit()

    return {"status": new_status}, None


def sync_calendar_posts(cur, calendar_id, calendar_status, actor_id, at=None):
    """
    As peças acompanham o cronograma (mesma transação):
      - cronograma com o cliente: Pauta/Roteiro -> Cronograma em aprovação;
      - cronograma em ajuste: Cronograma em aprovação -> Roteiro e copy;
      - cronograma aprovado: Pauta/Roteiro/Cronograma em aprovação ->
        Cronograma aprovado (o tempo parado ali conta a partir daqui).
    """
    moves = {
        "client": (PRE_PLAN_STATUSES, "plan_client"),
        "adjusting": (("plan_client",), "script"),
        "approved": (PRE_PLAN_STATUSES + ("plan_client",), "plan_approved"),
    }
    if calendar_status not in moves:
        return 0
    sources, target = moves[calendar_status]
    cur.execute(
        """
        UPDATE social_posts
        SET status = %(target)s::text,
            client_since = CASE WHEN %(target)s::text = 'plan_client'
                                THEN COALESCE(%(at)s::timestamptz, now()) END,
            status_changed_at = COALESCE(%(at)s::timestamptz, now()),
            updated_at = now()
        WHERE calendar_id = %(cal)s AND status = ANY(%(sources)s)
        RETURNING id, status
        """,
        {"target": target, "at": at, "cal": str(calendar_id), "sources": list(sources)},
    )
    rows = cur.fetchall()
    for row in rows:
        _insert_event(
            cur,
            actor_id,
            "status_changed",
            "Acompanhou o cronograma.",
            post_id=str(row["id"] if isinstance(row, dict) else row[0]),
            to_value=target,
            at=at,
        )
    return len(rows)


def delete_calendar(calendar_id, actor_id=None):
    """
    Apaga o cronograma e as peças, e cancela as tarefas abertas ligadas a
    eles. Peça já publicada (foi para o feed) bloqueia: mude a data dela
    para outro mês (outro cronograma) antes. A rotina mensal não cria de
    novo o mesmo mês. Devolve o erro ou None.
    """
    from services.task_service import _set_status

    with get_db_connection() as conn:
        with conn.cursor(row_factory=dict_row) as cur:
            cur.execute(
                """
                SELECT code FROM social_posts
                WHERE calendar_id = %s AND status = 'published'
                ORDER BY number
                """,
                (str(calendar_id),),
            )
            published = [row["code"] for row in cur.fetchall()]
            if published:
                return (
                    f"Não dá para excluir: {len(published)} criativo(s) já foram "
                    f"para o feed ({', '.join(published)}). Mude a data deles para "
                    "outro mês (outro cronograma) e exclua de novo."
                )

            cur.execute(
                """
                SELECT DISTINCT t.id, t.status, t.created_by, t.assigned_to
                FROM social_task_links l
                JOIN tasks t ON t.id = l.task_id
                WHERE (l.calendar_id = %(id)s
                       OR l.post_id IN (SELECT id FROM social_posts
                                        WHERE calendar_id = %(id)s))
                  AND t.status NOT IN ('completed', 'cancelled', 'not_done')
                """,
                {"id": str(calendar_id)},
            )
            for task in cur.fetchall():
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

            cur.execute("DELETE FROM social_calendars WHERE id = %s", (str(calendar_id),))
        conn.commit()
    return None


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


SHORT_WEEKDAYS = ("Seg", "Ter", "Qua", "Qui", "Sex", "Sáb", "Dom")


def group_by_date(posts, today=None):
    """
    Lista por data: as peças em aberto e as publicadas, cada grupo em ordem
    de postagem e separado por dia (todos os clientes juntos).
    """
    today = today or now_local().date()

    def by_day(items):
        days = {}
        for post in sorted(items, key=lambda p: p["post_at"]):
            day = post["post_date"]
            label = f"{SHORT_WEEKDAYS[day.weekday()]}, {day.strftime('%d/%m')}"
            if day == today:
                label += " · Hoje"
            elif day == today + timedelta(days=1):
                label += " · Amanhã"
            days.setdefault(
                day,
                {"label": label, "is_today": day == today, "is_past": day < today, "posts": []},
            )["posts"].append(post)
        return list(days.values())

    published = [p for p in posts if p["status"] == "published"]
    return {
        "days": by_day(p for p in posts if p["status"] != "published"),
        "published_days": by_day(published),
        "published": published,
    }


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
    """
    Clientes com Social media contratado (e o responsável): ativos e em
    rascunho (cliente ainda em cadastro já entra no Social media).
    """
    with get_db_connection() as conn:
        with conn.cursor(row_factory=dict_row) as cur:
            cur.execute(
                """
                SELECT DISTINCT ON (c.id)
                    c.id, c.name, cp.responsible_user_id
                FROM clients c
                JOIN client_products cp ON cp.client_id = c.id
                JOIN products p ON p.id = cp.product_id
                WHERE (COALESCE(c.is_active, TRUE) OR c.status = 'draft')
                  AND (
                      p.default_role = 'social_media'
                      OR lower(p.name) LIKE '%%social%%'
                  )
                ORDER BY c.id, (p.default_role = 'social_media') DESC
                """
            )
            rows = cur.fetchall()
            # Clientes que só aparecem em collab (ex.: sem Social media
            # contratado) também entram no filtro.
            seen = {row["id"] for row in rows}
            cur.execute(
                """
                SELECT DISTINCT c.id, c.name, NULL::uuid AS responsible_user_id
                FROM social_post_collabs pc JOIN clients c ON c.id = pc.client_id
                """
            )
            rows += [row for row in cur.fetchall() if row["id"] not in seen]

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


def calendar_kanban(calendars):
    """Colunas do Kanban de cronogramas (uma por etapa)."""
    columns = [
        {
            "status": status,
            "label": label,
            "color": CALENDAR_STATUS_COLORS[status],
            "calendars": [],
        }
        for status, label in CALENDAR_STATUSES.items()
    ]
    by_status = {column["status"]: column for column in columns}

    for calendar in sorted(
        calendars,
        key=lambda c: (c["competence"], (c["client_name"] or "").lower()),
    ):
        by_status[calendar["status"]]["calendars"].append(calendar)

    return columns


def post_approval_queue(filters=None):
    """Peças com o cliente ou em ajustes, por dias esperando."""
    filters = dict(filters or {})
    filters.pop("status", None)
    filters.pop("period", None)
    posts = list_posts({**filters, "statuses": ["client", "adjustments"]})
    posts = [p for p in posts if not internal_adjust(p)]
    items = [{"item": p, "days": p["waiting_days"] or 0} for p in posts]
    items.sort(key=lambda entry: entry["days"], reverse=True)
    return items


def calendar_approval_queue(client_id=None, owner_id=None):
    """
    Cronogramas esperando aprovação: a interna (supervisor) e a do
    cliente, do que espera há mais tempo para o mais recente.
    """
    calendars = list_calendars(
        client_id=client_id,
        owner_id=owner_id,
        statuses=["internal_review", "client"],
    )
    calendars.sort(key=lambda c: c["waiting_days"] or 0, reverse=True)
    return {
        "internal": [c for c in calendars if c["status"] == "internal_review"],
        "client": [c for c in calendars if c["status"] == "client"],
    }


def calendar_neighbors(calendar):
    """Cronograma anterior e seguinte do mesmo cliente (por mês)."""
    calendars = sorted(
        list_calendars(client_id=calendar["client_id"]),
        key=lambda c: c["competence"],
    )
    ids = [c["id"] for c in calendars]
    index = ids.index(calendar["id"]) if calendar["id"] in ids else -1
    previous = calendars[index - 1] if index > 0 else None
    following = calendars[index + 1] if 0 <= index < len(calendars) - 1 else None
    return previous, following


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
    pending = [
        p
        for p in posts
        if p["status"] in ("client", "adjustments") and not internal_adjust(p)
    ]

    approved = [p for p in posts if p["status"] in ("approved", "scheduled", "published")]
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
