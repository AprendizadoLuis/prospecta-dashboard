"""
Pace de investimento lido do banco.

Nada aqui chama a Meta ou o Google. O gasto diário já está em
meta_daily_insights e google_ads_daily_insights, gravado pela mesma
sincronização do Overview (cron diário e atualização em segundo plano).

  get_pace                 a tela /pace: um mês, todos os clientes
  get_pace_notifications   os alertas de segunda-feira de um gestor

O cálculo fica em services/pace_metrics.py.
"""

from datetime import datetime, timedelta

from psycopg.rows import dict_row

from services.overview_service import STALE_AFTER_MINUTES, today
from services.pace_metrics import (
    DEFAULT_THRESHOLDS,
    PLATFORMS,
    alert_texts,
    build_alert,
    build_platform,
    build_total,
    current_reference_day,
    last_closed_week,
    month_end,
    month_start,
    previous_month,
    severity,
    summarize,
)
from services.settings_service import get_settings, use_connection
from services.task_service import APP_TZ

# Moeda dos orçamentos. Conta do Google em outra moeda fica fora da soma.
BUDGET_CURRENCY = "BRL"

# Início da chave dos alertas de pace em notification_dismissals.
PACE_KEY_PREFIX = "pace:"


def get_thresholds(conn=None):
    """Faixas de tolerância em reais, das Configurações."""
    settings = get_settings(conn)

    return {
        "warning": settings.get(
            "pace_warning_amount", DEFAULT_THRESHOLDS["warning"]
        ),
        "critical": settings.get(
            "pace_critical_amount", DEFAULT_THRESHOLDS["critical"]
        ),
    }


# ============================================================
# BANCO
# ============================================================

def _list_clients(cur, responsible_user_id=None):
    """Clientes ativos com orçamento em pelo menos uma plataforma."""
    query = """
        SELECT
            c.id,
            c.name,
            c.avatar_url,
            c.responsible_user_id,
            u.name AS responsible_name,
            COALESCE(c.meta_monthly_budget, 0) AS meta_budget,
            COALESCE(c.google_monthly_budget, 0) AS google_budget
        FROM clients c
        LEFT JOIN users u ON u.id = c.responsible_user_id
        WHERE c.status = 'active'
          AND (
              COALESCE(c.meta_monthly_budget, 0) > 0
              OR COALESCE(c.google_monthly_budget, 0) > 0
          )
    """
    params = {}

    if responsible_user_id:
        query += " AND c.responsible_user_id = %(responsible_user_id)s"
        params["responsible_user_id"] = responsible_user_id

    query += " ORDER BY LOWER(c.name)"

    cur.execute(query, params)

    return [
        {
            "id": str(row["id"]),
            "name": row["name"] or "Cliente sem nome",
            "avatar_url": row["avatar_url"],
            "responsible_user_id": (
                str(row["responsible_user_id"])
                if row["responsible_user_id"] else None
            ),
            "responsible_name": row["responsible_name"] or "Sem gestor",
            "budgets": {
                "meta": float(row["meta_budget"]),
                "google": float(row["google_budget"]),
            },
        }
        for row in cur.fetchall()
    ]


def _list_accounts(cur, client_ids):
    """
    Contas de cada plataforma dos clientes, com a situação da
    sincronização e quantos clientes usam a mesma conta.

    Retorna {client_id: {"meta": [...], "google": [...]}}.
    """
    accounts = {
        client_id: {"meta": [], "google": []} for client_id in client_ids
    }

    if not client_ids:
        return accounts

    # Meta: só as contas marcadas no cadastro do cliente.
    cur.execute(
        """
        SELECT
            a.client_id,
            a.meta_account_id AS id,
            mc.status AS connection_status,
            s.synced_until,
            s.synced_at,
            s.last_error,
            (
                SELECT COUNT(DISTINCT other.client_id)
                FROM client_meta_ad_accounts other
                WHERE other.meta_account_id = a.meta_account_id
                  AND other.is_selected = TRUE
            ) AS clients_sharing
        FROM client_meta_ad_accounts a
        JOIN client_meta_connections mc ON mc.id = a.connection_id
        LEFT JOIN meta_insights_sync s
            ON s.ad_account_id = a.meta_account_id
        WHERE a.is_selected = TRUE
          AND a.client_id = ANY(%(ids)s::uuid[])
        """,
        {"ids": client_ids},
    )

    for row in cur.fetchall():
        accounts[str(row["client_id"])]["meta"].append({
            **row,
            "connected": row["connection_status"] == "connected",
            "currency_ok": True,
        })

    # Google: todas as contas escolhidas para o cliente.
    cur.execute(
        """
        SELECT
            a.client_id,
            a.customer_id AS id,
            a.currency_code,
            gc.status AS connection_status,
            s.synced_until,
            s.synced_at,
            s.last_error,
            (
                SELECT COUNT(DISTINCT other.client_id)
                FROM client_google_ads_accounts other
                WHERE other.customer_id = a.customer_id
            ) AS clients_sharing
        FROM client_google_ads_accounts a
        JOIN client_google_ads_connections gc ON gc.id = a.connection_id
        LEFT JOIN google_ads_insights_sync s
            ON s.customer_id = a.customer_id
        WHERE a.client_id = ANY(%(ids)s::uuid[])
        """,
        {"ids": client_ids},
    )

    for row in cur.fetchall():
        currency = (row["currency_code"] or BUDGET_CURRENCY).upper()

        accounts[str(row["client_id"])]["google"].append({
            **row,
            "connected": row["connection_status"] == "connected",
            "currency_ok": currency == BUDGET_CURRENCY,
        })

    return accounts


def _daily_spend(cur, accounts, since, until):
    """
    Gasto por conta e por dia.

    Retorna {"meta": {conta: {dia: gasto}}, "google": {...}}.
    """
    meta_ids = sorted({
        account["id"]
        for platforms in accounts.values()
        for account in platforms["meta"]
    })
    google_ids = sorted({
        account["id"]
        for platforms in accounts.values()
        for account in platforms["google"]
    })

    spend = {"meta": {}, "google": {}}

    queries = (
        ("meta", meta_ids, """
            SELECT ad_account_id AS id, day, spend AS value
            FROM meta_daily_insights
            WHERE ad_account_id = ANY(%(ids)s)
              AND day BETWEEN %(since)s AND %(until)s
        """),
        ("google", google_ids, """
            SELECT customer_id AS id, day, cost AS value
            FROM google_ads_daily_insights
            WHERE customer_id = ANY(%(ids)s)
              AND day BETWEEN %(since)s AND %(until)s
        """),
    )

    for platform, ids, query in queries:
        if not ids:
            continue

        cur.execute(query, {"ids": ids, "since": since, "until": until})

        for row in cur.fetchall():
            spend[platform].setdefault(row["id"], {})[row["day"]] = float(
                row["value"] or 0
            )

    return spend


# ============================================================
# CONTAS -> PLATAFORMA DO CLIENTE
# ============================================================

def platform_inputs(platform, accounts, spend, needed_until):
    """
    Gasto diário somado das contas usáveis da plataforma, o motivo de os
    dados estarem incompletos (ou None) e os avisos da linha.

    needed_until: o último dia que o cálculo usa. Conta sincronizada só
    até antes dele deixa a plataforma com dados incompletos.
    """
    label = PLATFORMS[platform]
    notes = []

    usable = [
        account for account in accounts
        if account["connected"] and account["currency_ok"]
    ]

    other_currency = [
        account for account in accounts
        if account["connected"] and not account["currency_ok"]
    ]

    if other_currency:
        notes.append(
            f"{len(other_currency)} conta(s) do {label} em outra moeda "
            "ficaram fora da soma."
        )

    if any(account["clients_sharing"] > 1 for account in usable):
        notes.append(
            "Conta de anúncio ligada a mais de um cliente: o gasto pode "
            "estar contado em dobro."
        )

    incomplete = None

    if not usable:
        incomplete = f"Nenhuma conta do {label} conectada a este cliente."

    elif any(account["last_error"] for account in usable):
        incomplete = (
            f"Erro na última sincronização do {label}. "
            "Confira a conexão no cadastro do cliente."
        )

    elif any(
        not account["synced_until"] or account["synced_until"] < needed_until
        for account in usable
    ):
        incomplete = (
            f"Gasto do {label} ainda não sincronizado até "
            f"{needed_until:%d/%m}."
        )

    daily = {}

    # Uma conta conta uma vez por cliente, mesmo se aparecer duas vezes.
    for account_id in {account["id"] for account in usable}:
        for day, value in spend[platform].get(account_id, {}).items():
            daily[day] = daily.get(day, 0.0) + value

    return daily, incomplete, notes


# ============================================================
# TELA
# ============================================================

def available_months(reference=None):
    """O mês atual e o anterior (o orçamento é fixo, sem histórico)."""
    current = month_start(reference or today())

    return [current, previous_month(current)]


def get_pace(start, responsible_user_id=None, conn=None):
    """
    Pace de todos os clientes no mês de `start`.

    Retorna {"month", "is_current", "reference_day", "weeks", "clients",
             "summary", "thresholds", "synced_at", "is_stale"}.
    """
    now = today()
    first = month_start(start)
    last = month_end(first)
    is_current = first == month_start(now)
    reference_day = (
        min(current_reference_day(now), last) if is_current else last
    )

    with use_connection(conn) as active_conn:
        thresholds = get_thresholds(active_conn)

        with active_conn.cursor(row_factory=dict_row) as cur:
            clients = _list_clients(cur, responsible_user_id)
            accounts = _list_accounts(cur, [c["id"] for c in clients])
            spend = _daily_spend(cur, accounts, first, last)

    needed_until = max(reference_day, first)
    rows = []
    synced = []

    for client in clients:
        platforms = []

        for platform in PLATFORMS:
            client_accounts = accounts[client["id"]][platform]
            daily, incomplete, notes = platform_inputs(
                platform, client_accounts, spend, needed_until
            )

            synced.extend(
                account["synced_at"] for account in client_accounts
                if account["connected"]
            )

            row = build_platform(
                platform,
                client["budgets"][platform],
                daily,
                first,
                reference_day,
                thresholds,
                incomplete=incomplete if client["budgets"][platform] else None,
                notes=notes,
            )

            if row:
                platforms.append(row)

        if not platforms:
            continue

        rows.append({
            **client,
            "platforms": platforms,
            "total": build_total(platforms) if len(platforms) > 1 else None,
            "severity": severity(platforms),
        })

    rows.sort(key=lambda row: (row["severity"], row["name"].lower()))

    template = build_platform(
        "meta", 1, {}, first, reference_day, thresholds
    )

    stale_before = datetime.now(APP_TZ) - timedelta(
        minutes=STALE_AFTER_MINUTES
    )

    return {
        "month": first,
        "is_current": is_current,
        "reference_day": reference_day,
        "weeks": [
            {
                "start": week["start"],
                "end": week["end"],
                "state": week["state"],
            }
            for week in template["weeks"]
        ],
        "clients": rows,
        "summary": summarize(rows),
        "thresholds": thresholds,
        "synced_at": min(
            (value for value in synced if value), default=None
        ),
        "is_stale": any(
            value is None or value < stale_before for value in synced
        ),
    }


# ============================================================
# NOTIFICAÇÕES
# ============================================================

def notification_key(client_id, platform, week_start):
    """
    Identifica o alerta ao removê-lo (notification_dismissals guarda até
    64 caracteres). A semana entra na chave: removido nesta semana, o
    alerta volta na próxima se o cliente continuar fora do pace.
    """
    return f"{PACE_KEY_PREFIX}{client_id}:{platform}:{week_start.isoformat()}"


def get_pace_notifications(user_id, conn=None, now=None):
    """
    Alertas da última semana fechada para os clientes de que `user_id`
    é o gestor responsável.

    Cada item tem o mesmo formato dos alertas de
    services/notification_service.py (sem "icon" e "kind_label", que
    vêm de lá).
    """
    if not user_id:
        return []

    now = now or today()
    week_start, week_end = last_closed_week(now)
    since = min(week_start, month_start(week_end))

    with use_connection(conn) as active_conn:
        thresholds = get_thresholds(active_conn)

        with active_conn.cursor(row_factory=dict_row) as cur:
            clients = _list_clients(cur, user_id)
            accounts = _list_accounts(cur, [c["id"] for c in clients])
            spend = _daily_spend(cur, accounts, since, week_end)

    items = []

    for client in clients:
        for platform, label in PLATFORMS.items():
            daily, incomplete, _ = platform_inputs(
                platform, accounts[client["id"]][platform], spend, week_end
            )

            # Sem dados confiáveis não há alerta de pace. Conexão com
            # problema já aparece como alerta próprio.
            if incomplete:
                continue

            alert = build_alert(
                client["budgets"][platform], daily, now, thresholds
            )

            if not alert:
                continue

            title, detail = alert_texts(alert, label)

            items.append({
                "kind": alert["kind"],
                "level": alert["level"],
                "title": title,
                "detail": detail,
                "client_id": client["id"],
                "client_name": client["name"],
                "client_avatar_url": client["avatar_url"],
                "account_id": None,
                "ad_account_id": notification_key(
                    client["id"], platform, week_start
                ),
                "platform": platform,
            })

    return items
