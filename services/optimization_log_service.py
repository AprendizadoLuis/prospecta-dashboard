"""
Log de otimizações: o que foi mudado em cada conta de anúncio, quando,
por quem e por quê.

Os registros aparecem na aba Log do cliente e como marcadores no
gráfico diário do relatório.
"""

from datetime import date, datetime, timedelta

from psycopg.rows import dict_row

from services.auth_service import get_db_connection
from services.task_service import APP_TZ, is_uuid, to_local

# ============================================================
# DOMÍNIO
# ============================================================

# A ordem é fixa: ela define a cor de cada categoria no gráfico, que
# não muda quando uma categoria é filtrada.
CATEGORIES = {
    "orcamento": {"label": "Orçamento", "icon": "bi-cash-coin"},
    "publico": {"label": "Público", "icon": "bi-people"},
    "criativo": {"label": "Criativo", "icon": "bi-image"},
    "lance_objetivo": {"label": "Lance e objetivo", "icon": "bi-bullseye"},
    "estrutura": {"label": "Estrutura", "icon": "bi-diagram-3"},
    "pausa_ativacao": {"label": "Pausa e ativação", "icon": "bi-pause-circle"},
    "pagina_oferta": {"label": "Página e oferta", "icon": "bi-window"},
    "rastreamento": {"label": "Rastreamento", "icon": "bi-broadcast"},
}

# Paleta categórica validada para daltonismo, na ordem de CATEGORIES.
CATEGORY_COLORS = (
    "#2a78d6", "#eb6834", "#1baf7a", "#eda100",
    "#e87ba4", "#008300", "#6250d6", "#e34948",
)

for _index, _category in enumerate(CATEGORIES.values()):
    _category["color"] = CATEGORY_COLORS[_index]

# Categorias em que o porquê da mudança é obrigatório.
HYPOTHESIS_REQUIRED = ("orcamento", "publico", "criativo")

LEVELS = {
    "account": "Conta",
    "campaign": "Campanha",
    "adset": "Conjunto de anúncios",
    "ad": "Anúncio",
}

SOURCES = {
    "manual": "Manual",
    "meta": "Meta Ads",
    "google": "Google Ads",
}

MAX_SUMMARY_LENGTH = 200
MAX_TEXT_LENGTH = 1000
MAX_SHORT_LENGTH = 200


# ============================================================
# FORMULÁRIO
# ============================================================

def parse_occurred_at(value):
    """Data e hora do formulário (horário de Brasília) -> datetime com fuso."""
    try:
        parsed = datetime.fromisoformat((value or "").strip())
    except ValueError:
        return None

    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=APP_TZ)

    return parsed.astimezone(APP_TZ)


def _clean(value, limit):
    text = " ".join((value or "").split())

    return text[:limit] or None


def _clean_multiline(value, limit):
    text = (value or "").strip()

    return text[:limit] or None


def read_log_form(form):
    """Lê e normaliza os campos do formulário de registro."""
    return {
        "ad_account_id": (form.get("ad_account_id") or "").strip() or None,
        "occurred_at": parse_occurred_at(form.get("occurred_at")),
        "level": (form.get("level") or "account").strip(),
        "entity_name": _clean(form.get("entity_name"), MAX_SHORT_LENGTH),
        "category": (form.get("category") or "").strip(),
        "change_summary": _clean(
            form.get("change_summary"), MAX_SUMMARY_LENGTH
        ),
        "before_value": _clean(form.get("before_value"), MAX_SHORT_LENGTH),
        "after_value": _clean(form.get("after_value"), MAX_SHORT_LENGTH),
        "hypothesis": _clean_multiline(
            form.get("hypothesis"), MAX_TEXT_LENGTH
        ),
        "client_visible": form.get("client_visible") in ("1", "on", "true"),
        "task_id": (form.get("task_id") or "").strip() or None,
    }


def validate_log(data, account_ids, now):
    """
    Retorna a mensagem de erro ou None quando o registro é válido.

    account_ids: contas de anúncio que pertencem ao cliente.
    """
    if not data["occurred_at"]:
        return "Informe a data e a hora da mudança."

    if data["occurred_at"] > now + timedelta(minutes=5):
        return "A data da mudança não pode estar no futuro."

    if data["ad_account_id"] and data["ad_account_id"] not in account_ids:
        return "Selecione uma conta de anúncio deste cliente."

    if data["level"] not in LEVELS:
        return "Selecione o nível da mudança."

    if data["category"] not in CATEGORIES:
        return "Selecione a categoria da mudança."

    if not data["change_summary"]:
        return "Descreva o que mudou."

    if data["category"] in HYPOTHESIS_REQUIRED and not data["hypothesis"]:
        return (
            "Informe a hipótese: em mudanças de "
            f"{CATEGORIES[data['category']]['label'].lower()} "
            "o porquê é obrigatório."
        )

    if data["task_id"] and not is_uuid(data["task_id"]):
        return "Tarefa de origem inválida."

    return None


# ============================================================
# LEITURA
# ============================================================

_LOG_SELECT = """
    SELECT
        l.id,
        l.client_id,
        l.ad_account_id,
        a.meta_account_name AS ad_account_name,
        l.occurred_at,
        l.level,
        l.entity_id,
        l.entity_name,
        l.category,
        l.change_summary,
        l.before_value,
        l.after_value,
        l.hypothesis,
        l.author_id,
        u.name AS author_name,
        u.avatar_url AS author_avatar_url,
        l.source,
        l.status,
        l.client_visible,
        l.task_id,
        t.title AS task_title,
        l.impact_kpi,
        l.impact_before,
        l.impact_after,
        l.impact_status,
        l.created_at
    FROM optimization_logs l
    LEFT JOIN users u ON u.id = l.author_id
    LEFT JOIN tasks t ON t.id = l.task_id
    LEFT JOIN LATERAL (
        SELECT meta_account_name
        FROM client_meta_ad_accounts
        WHERE client_id = l.client_id
          AND meta_account_id = l.ad_account_id
        LIMIT 1
    ) a ON TRUE
"""


def _serialize_log(row):
    occurred_at = to_local(row["occurred_at"])
    category = CATEGORIES.get(row["category"], {})

    return {
        "id": str(row["id"]),
        "client_id": str(row["client_id"]),
        "ad_account_id": row["ad_account_id"],
        "ad_account_name": row["ad_account_name"],
        "occurred_at": occurred_at,
        "occurred_at_input": occurred_at.strftime("%Y-%m-%dT%H:%M"),
        "day": occurred_at.date(),
        "level": row["level"],
        "level_label": LEVELS.get(row["level"], row["level"]),
        "entity_id": row["entity_id"],
        "entity_name": row["entity_name"],
        "category": row["category"],
        "category_label": category.get("label", row["category"]),
        "category_icon": category.get("icon", "bi-circle"),
        "category_color": category.get("color", "#898781"),
        "change_summary": row["change_summary"],
        "before_value": row["before_value"],
        "after_value": row["after_value"],
        "hypothesis": row["hypothesis"],
        "author_id": str(row["author_id"]) if row["author_id"] else None,
        "author_name": row["author_name"] or "Usuário removido",
        "author_avatar_url": row["author_avatar_url"],
        "source": row["source"],
        "source_label": SOURCES.get(row["source"], row["source"]),
        "status": row["status"],
        "client_visible": row["client_visible"],
        "task_id": str(row["task_id"]) if row["task_id"] else None,
        "task_title": row["task_title"],
        "impact_status": row["impact_status"],
    }


def list_logs(client_id, category=None, author_id=None, since=None,
              until=None, only_confirmed=False):
    """
    Registros do cliente, do mais recente para o mais antigo.

    since/until são datas (date) no calendário de Brasília, inclusive.
    """
    clauses = ["l.client_id = %(client_id)s"]
    params = {"client_id": client_id}

    if category:
        clauses.append("l.category = %(category)s")
        params["category"] = category

    if author_id:
        clauses.append("l.author_id = %(author_id)s")
        params["author_id"] = author_id

    if since:
        clauses.append("l.occurred_at >= %(since)s")
        params["since"] = datetime.combine(
            since, datetime.min.time(), tzinfo=APP_TZ
        )

    if until:
        clauses.append("l.occurred_at < %(until)s")
        params["until"] = datetime.combine(
            until, datetime.min.time(), tzinfo=APP_TZ
        ) + timedelta(days=1)

    if only_confirmed:
        clauses.append("l.status = 'confirmed'")

    query = (
        _LOG_SELECT
        + " WHERE " + " AND ".join(clauses)
        + " ORDER BY l.occurred_at DESC, l.created_at DESC"
    )

    with get_db_connection() as conn:
        with conn.cursor(row_factory=dict_row) as cur:
            cur.execute(query, params)
            rows = cur.fetchall()

    return [_serialize_log(row) for row in rows]


def get_log(log_id):
    with get_db_connection() as conn:
        with conn.cursor(row_factory=dict_row) as cur:
            cur.execute(_LOG_SELECT + " WHERE l.id = %s", (log_id,))
            row = cur.fetchone()

    return _serialize_log(row) if row else None


def list_client_ad_accounts(client_id):
    """Contas de anúncio selecionadas do cliente: [{"id", "name"}]."""
    with get_db_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT meta_account_id, meta_account_name
                FROM client_meta_ad_accounts
                WHERE client_id = %s
                  AND is_selected = TRUE
                ORDER BY meta_account_name
                """,
                (client_id,),
            )
            rows = cur.fetchall()

    return [{"id": row[0], "name": row[1] or row[0]} for row in rows]


def list_log_authors(client_id):
    """Quem já registrou algo para o cliente (para o filtro por autor)."""
    with get_db_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT DISTINCT u.id, u.name
                FROM optimization_logs l
                JOIN users u ON u.id = l.author_id
                WHERE l.client_id = %s
                ORDER BY u.name
                """,
                (client_id,),
            )
            rows = cur.fetchall()

    return [{"id": str(row[0]), "name": row[1]} for row in rows]


def group_by_day(logs):
    """[{"day": date, "logs": [...]}], mantendo a ordem recebida."""
    groups = []

    for log in logs:
        if not groups or groups[-1]["day"] != log["day"]:
            groups.append({"day": log["day"], "logs": []})

        groups[-1]["logs"].append(log)

    return groups


# ============================================================
# ESCRITA
# ============================================================

_WRITE_FIELDS = (
    "ad_account_id",
    "occurred_at",
    "level",
    "entity_name",
    "category",
    "change_summary",
    "before_value",
    "after_value",
    "hypothesis",
    "client_visible",
)


def create_log(client_id, data, author_id):
    values = {field: data[field] for field in _WRITE_FIELDS}

    values.update({
        "client_id": client_id,
        "author_id": author_id,
        "task_id": data.get("task_id"),
    })

    columns = ", ".join(values)
    placeholders = ", ".join(f"%({name})s" for name in values)

    with get_db_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                f"""
                INSERT INTO optimization_logs ({columns})
                VALUES ({placeholders})
                RETURNING id
                """,
                values,
            )
            log_id = cur.fetchone()[0]

        conn.commit()

    return str(log_id)


def update_log(log_id, data):
    """Atualiza o registro. Autor, origem e tarefa de origem não mudam."""
    values = {field: data[field] for field in _WRITE_FIELDS}
    values["log_id"] = log_id

    assignments = ", ".join(
        f"{field} = %({field})s" for field in _WRITE_FIELDS
    )

    with get_db_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                f"""
                UPDATE optimization_logs
                SET {assignments}, updated_at = now()
                WHERE id = %(log_id)s
                """,
                values,
            )

        conn.commit()


def delete_log(log_id):
    with get_db_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "DELETE FROM optimization_logs WHERE id = %s",
                (log_id,),
            )

        conn.commit()


def task_has_log(task_id):
    """A tarefa já foi registrada no log?"""
    with get_db_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT 1 FROM optimization_logs WHERE task_id = %s LIMIT 1",
                (task_id,),
            )

            return cur.fetchone() is not None


# ============================================================
# GRÁFICO DO RELATÓRIO
# ============================================================

def fill_daily_gaps(daily, since, until, today):
    """
    Uma linha para cada dia do período, com zero onde a Meta não
    devolveu nada (dia sem veiculação). Sem isso o gráfico liga direto
    os dias vizinhos e esconde as paradas.

    daily: [{"date": "aaaa-mm-dd", ...números}], since/until: date.
    Dias depois de hoje não são criados.
    """
    by_date = {row.get("date"): row for row in daily if row.get("date")}

    # As chaves numéricas vêm das linhas existentes, para a linha zerada
    # ter exatamente o mesmo formato das demais.
    keys = [key for key in (daily[0] if daily else {}) if key != "date"]

    if not keys:
        keys = ["spend", "impressions", "reach", "conversations"]

    last = min(until, today)
    filled = []
    current = since

    while current <= last:
        key = current.isoformat()

        filled.append(
            by_date.get(key) or {"date": key, **{name: 0 for name in keys}}
        )

        current += timedelta(days=1)

    return filled


def build_chart_markers(logs):
    """
    Marcadores do gráfico: um por dia com mudança, do mais antigo para
    o mais recente. Vários registros no mesmo dia viram um marcador só.

    Retorna [{"date": "aaaa-mm-dd", "items": [{...}]}].
    """
    days = {}

    for log in sorted(logs, key=lambda item: item["occurred_at"]):
        days.setdefault(log["day"].isoformat(), []).append({
            "time": log["occurred_at"].strftime("%H:%M"),
            "author": log["author_name"],
            "category": log["category"],
            "category_label": log["category_label"],
            "summary": log["change_summary"],
            "hypothesis": log["hypothesis"],
            "entity": log["entity_name"],
        })

    return [
        {"date": day, "items": items} for day, items in sorted(days.items())
    ]


def chart_categories():
    """Categorias na ordem fixa, com rótulo, ícone e cor, para os chips."""
    return [
        {"key": key, **value} for key, value in CATEGORIES.items()
    ]


def parse_filter_date(value):
    try:
        return date.fromisoformat((value or "").strip())
    except ValueError:
        return None
