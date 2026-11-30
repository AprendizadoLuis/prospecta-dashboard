"""
Overview de clientes lido do banco.

A tela nunca chama a Meta. Quem chama é a sincronização, que grava:
  - meta_daily_insights: gasto, impressões, cliques e conversas por
    conta e por dia (qualquer período vira uma soma no banco);
  - meta_period_reach: alcance por período (não pode ser somado);
  - meta_insights_sync: até onde cada conta já foi sincronizada.

A sincronização roda pelo cron, pela atualização em segundo plano que a
própria tela dispara quando os dados têm mais de uma hora, e pelo botão
"Atualizar agora".

A exceção é o detalhamento por campanha (botão "Detalhar"): ele é
buscado na Meta na hora, só para a conta pedida (get_campaigns).
"""

from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta

import requests
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from services.auth_service import get_db_connection
from services.meta_oauth_service import (
    META_API_VERSION,
    MetaOAuthError,
    get_access_tokens,
)
from services.overview_metrics import (
    DEFAULT_KPI,
    build_balance,
    build_campaigns,
    build_kpi,
    compute_columns,
    group_references,
    list_columns,
    parse_available_balance,
)
from services.settings_service import use_connection
from services.task_service import APP_TZ

MESSAGING_CONVERSATION_ACTION = (
    "onsite_conversion.messaging_conversation_started_7d"
)

LINK_CLICK_ACTIONS = ("link_click", "inline_link_click")

# Dias mantidos em dia a cada sincronização: cobre o período padrão
# (30 dias) e o período anterior usado no comparativo.
SYNC_WINDOW_DAYS = 62

# Depois desse tempo a tela pede uma atualização em segundo plano.
STALE_AFTER_MINUTES = 60

# Sincronizações automáticas mais próximas do que isso são puladas.
MIN_SYNC_INTERVAL_MINUTES = 5

# Cada conta faz três consultas à Meta (números, saldo e alcance); com
# mais contas em paralelo a sincronização cabe em menos tempo.
MAX_WORKERS = 16

META_TIMEOUT_SECONDS = 30


def today():
    """A data de hoje em Brasília (o servidor roda em UTC)."""
    return datetime.now(APP_TZ).date()


def default_sync_range():
    until = today()

    return until - timedelta(days=SYNC_WINDOW_DAYS - 1), until


# ============================================================
# CONTAS
# ============================================================

def list_overview_accounts(responsible_user_id=None, conn=None):
    """
    Contas de anúncio selecionadas dos clientes conectados à Meta,
    com o cliente, o gestor responsável e a situação da sincronização.
    """
    query = """
        SELECT
            a.meta_account_id AS id,
            c.id AS client_id,
            c.name AS client_name,
            c.avatar_url AS client_avatar_url,
            c.responsible_user_id,
            c.kpi_type,
            c.kpi_target,
            u.name AS responsible_user_name,
            s.synced_from,
            s.synced_until,
            s.synced_at,
            s.last_error,
            s.account_status,
            s.is_prepay,
            s.available_balance,
            s.funding_label,
            s.info_fetched_at
        FROM client_meta_ad_accounts a
        JOIN clients c ON c.id = a.client_id
        JOIN client_meta_connections mc ON mc.id = a.connection_id
        LEFT JOIN users u ON u.id = c.responsible_user_id
        LEFT JOIN meta_insights_sync s ON s.ad_account_id = a.meta_account_id
        WHERE a.is_selected = TRUE
          AND mc.status = 'connected'
    """

    params = {}

    if responsible_user_id:
        query += " AND c.responsible_user_id = %(responsible_user_id)s"
        params["responsible_user_id"] = responsible_user_id

    query += " ORDER BY LOWER(c.name), a.meta_account_id"

    with use_connection(conn) as active_conn:
        with active_conn.cursor(row_factory=dict_row) as cur:
            cur.execute(query, params)
            rows = cur.fetchall()

    return [
        {
            "id": row["id"],
            "account_id": row["id"].removeprefix("act_"),
            "client_id": str(row["client_id"]),
            "client_name": row["client_name"] or "Cliente sem nome",
            "client_avatar_url": row["client_avatar_url"],
            "responsible_user_id": (
                str(row["responsible_user_id"])
                if row["responsible_user_id"]
                else None
            ),
            "responsible_user_name": (
                row["responsible_user_name"] or "Sem gestor"
            ),
            "kpi_type": row["kpi_type"] or DEFAULT_KPI,
            "kpi_target": row["kpi_target"],
            "synced_from": row["synced_from"],
            "synced_until": row["synced_until"],
            "synced_at": row["synced_at"],
            "last_error": row["last_error"],
            "account_status": row["account_status"],
            "is_prepay": row["is_prepay"],
            "available_balance": row["available_balance"],
            "funding_label": row["funding_label"],
            "info_fetched_at": row["info_fetched_at"],
        }
        for row in rows
    ]


# ============================================================
# META -> BANCO
# ============================================================

def _sum_actions(items):
    """[{"action_type", "value"}, ...] -> {tipo: total}"""
    totals = {}

    for item in items or []:
        action_type = item.get("action_type")

        if not action_type:
            continue

        totals[action_type] = (
            totals.get(action_type, 0.0) + float(item.get("value", 0) or 0)
        )

    return totals


def parse_daily_rows(rows):
    """
    Converte as linhas diárias de insights da Meta em
    [(dia, gasto, impressões, cliques no link, conversas, cliques,
      ações, valores das ações), ...].

    "ações" e "valores das ações" guardam tudo o que a Meta devolveu
    ({tipo: total}), para o Overview poder criar qualquer coluna.
    """
    days = []

    for row in rows:
        actions = _sum_actions(row.get("actions"))

        days.append((
            date.fromisoformat(row["date_start"]),
            float(row.get("spend", 0) or 0),
            int(float(row.get("impressions", 0) or 0)),
            sum(actions.get(key, 0.0) for key in LINK_CLICK_ACTIONS),
            actions.get(MESSAGING_CONVERSATION_ACTION, 0.0),
            int(float(row.get("clicks", 0) or 0)),
            actions,
            _sum_actions(row.get("action_values")),
        ))

    return days


def _insights_request(account_id, access_token, params):
    """Busca insights da conta, seguindo a paginação."""
    url = (
        f"https://graph.facebook.com/{META_API_VERSION}/"
        f"{account_id}/insights"
    )

    params = {"access_token": access_token, "limit": 500, **params}
    rows = []

    while url:
        response = requests.get(
            url, params=params, timeout=META_TIMEOUT_SECONDS
        )
        data = response.json()

        if response.status_code != 200:
            message = (data.get("error") or {}).get("message") or "erro"
            raise MetaOAuthError(f"Meta recusou a consulta: {message}")

        rows.extend(data.get("data", []))

        url = (data.get("paging") or {}).get("next")
        params = None

    return rows


def _time_range(since, until):
    return f'{{"since":"{since.isoformat()}","until":"{until.isoformat()}"}}'


def fetch_daily_insights(account_id, access_token, since, until):
    rows = _insights_request(account_id, access_token, {
        "fields": "spend,impressions,clicks,actions,action_values",
        "time_range": _time_range(since, until),
        "time_increment": 1,
    })

    return parse_daily_rows(rows)


def fetch_period_reach(account_id, access_token, since, until):
    rows = _insights_request(account_id, access_token, {
        "fields": "reach",
        "time_range": _time_range(since, until),
    })

    if not rows:
        return 0

    return int(float(rows[0].get("reach", 0) or 0))


def fetch_account_info(account_id, access_token):
    """
    Situação e forma de pagamento da conta:
    (account_status, is_prepay, saldo disponível | None, rótulo).
    """
    response = requests.get(
        f"https://graph.facebook.com/{META_API_VERSION}/{account_id}",
        params={
            "access_token": access_token,
            "fields": (
                "account_status,is_prepay_account,funding_source_details"
            ),
        },
        timeout=META_TIMEOUT_SECONDS,
    )
    data = response.json()

    if response.status_code != 200:
        message = (data.get("error") or {}).get("message") or "erro"
        raise MetaOAuthError(f"Meta recusou a consulta: {message}")

    display = (data.get("funding_source_details") or {}).get(
        "display_string"
    )
    is_prepay = bool(data.get("is_prepay_account"))

    return (
        data.get("account_status"),
        is_prepay,
        # Só contas pré-pagas têm saldo; no cartão o texto é a bandeira.
        parse_available_balance(display) if is_prepay else None,
        display,
    )


def _fetch_account(account, token, since, until, reach_periods):
    """
    Busca na Meta tudo o que a conta precisa. Roda em thread e não toca
    no banco: a gravação é feita depois, de uma vez, por _save_results.
    """
    result = {
        "account": account,
        "since": since,
        "until": until,
        "days": None,
        "reach": [],
        "info": None,
        "error": None,
    }

    try:
        if not token:
            raise MetaOAuthError("Cliente sem token válido da Meta.")

        if since and until:
            result["days"] = fetch_daily_insights(
                account["id"], token, since, until
            )

            # O saldo acompanha a sincronização dos números. Se só ele
            # falhar, os números da conta são gravados do mesmo jeito.
            try:
                result["info"] = fetch_account_info(account["id"], token)
            except Exception as exc:
                print(
                    f"ERRO AO LER SALDO | {account['client_name']} | "
                    f"{account['id']}: {exc}"
                )

        for reach_since, reach_until in reach_periods:
            result["reach"].append((
                reach_since,
                reach_until,
                fetch_period_reach(
                    account["id"], token, reach_since, reach_until
                ),
            ))

    except Exception as exc:
        print(
            f"ERRO AO SINCRONIZAR META | {account['client_name']} | "
            f"{account['id']}: {exc}"
        )
        result["error"] = str(exc)[:500]

    return result


def _save_results(results, conn):
    """
    Grava o resultado de todas as contas em uma única transação.

    Conta com erro só tem o erro registrado: os números que já estavam
    salvos continuam valendo.
    """
    daily_rows = []

    with conn.pipeline(), conn.cursor() as cur:
        for result in results:
            account_id = result["account"]["id"]

            if result["error"]:
                cur.execute(
                    """
                    INSERT INTO meta_insights_sync (
                        ad_account_id, last_error
                    )
                    VALUES (%s, %s)
                    ON CONFLICT (ad_account_id)
                    DO UPDATE SET
                        last_error = EXCLUDED.last_error,
                        synced_at = now()
                    """,
                    (account_id, result["error"]),
                )
                continue

            if result["days"] is not None:
                # Substitui os dias do intervalo e amplia a cobertura.
                cur.execute(
                    """
                    DELETE FROM meta_daily_insights
                    WHERE ad_account_id = %s
                      AND day BETWEEN %s AND %s
                    """,
                    (account_id, result["since"], result["until"]),
                )

                daily_rows.extend(
                    (account_id, *day[:6], Jsonb(day[6]), Jsonb(day[7]))
                    for day in result["days"]
                )

                cur.execute(
                    """
                    INSERT INTO meta_insights_sync (
                        ad_account_id, synced_from, synced_until
                    )
                    VALUES (%s, %s, %s)
                    ON CONFLICT (ad_account_id)
                    DO UPDATE SET
                        synced_from = LEAST(
                            meta_insights_sync.synced_from,
                            EXCLUDED.synced_from
                        ),
                        synced_until = GREATEST(
                            meta_insights_sync.synced_until,
                            EXCLUDED.synced_until
                        ),
                        synced_at = now(),
                        last_error = NULL
                    """,
                    (account_id, result["since"], result["until"]),
                )

            if result["info"]:
                cur.execute(
                    """
                    UPDATE meta_insights_sync
                    SET
                        account_status = %s,
                        is_prepay = %s,
                        available_balance = %s,
                        funding_label = %s,
                        info_fetched_at = now()
                    WHERE ad_account_id = %s
                    """,
                    (*result["info"], account_id),
                )

            for reach_since, reach_until, reach in result["reach"]:
                cur.execute(
                    """
                    INSERT INTO meta_period_reach (
                        ad_account_id, since, until, reach
                    )
                    VALUES (%s, %s, %s, %s)
                    ON CONFLICT (ad_account_id, since, until)
                    DO UPDATE SET
                        reach = EXCLUDED.reach,
                        fetched_at = now()
                    """,
                    (account_id, reach_since, reach_until, reach),
                )

        if daily_rows:
            cur.executemany(
                """
                INSERT INTO meta_daily_insights (
                    ad_account_id, day, spend, impressions,
                    link_clicks, conversations, clicks,
                    actions, action_values
                )
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                ON CONFLICT (ad_account_id, day)
                DO UPDATE SET
                    spend = EXCLUDED.spend,
                    impressions = EXCLUDED.impressions,
                    link_clicks = EXCLUDED.link_clicks,
                    conversations = EXCLUDED.conversations,
                    clicks = EXCLUDED.clicks,
                    actions = EXCLUDED.actions,
                    action_values = EXCLUDED.action_values
                """,
                daily_rows,
            )

    conn.commit()


def sync_accounts(jobs):
    """
    Sincroniza as contas: a Meta é consultada em paralelo e o banco é
    usado em uma única conexão (uma leitura de tokens, uma gravação).

    jobs: [(conta, since, until, [(alcance_de, alcance_ate), ...]), ...]
    since/until podem ser None quando só o alcance precisa ser buscado.

    Retorna {"synced": n, "errors": n}.
    """
    # A mesma conta de anúncio pode estar ligada a mais de um cliente.
    jobs = list({job[0]["id"]: job for job in jobs}.values())

    if not jobs:
        return {"synced": 0, "errors": 0}

    with get_db_connection() as conn:
        tokens = get_access_tokens(
            {job[0]["client_id"] for job in jobs}, conn
        )

        with ThreadPoolExecutor(max_workers=MAX_WORKERS) as executor:
            results = list(executor.map(
                lambda job: _fetch_account(
                    job[0], tokens.get(job[0]["client_id"]), *job[1:]
                ),
                jobs,
            ))

        _save_results(results, conn)

    errors = sum(1 for result in results if result["error"])

    return {"synced": len(results) - errors, "errors": errors}


def refresh_overview(since=None, until=None, force=False):
    """
    Atualiza os números das contas conectadas.

    Sempre sincroniza a janela padrão (últimos 62 dias) e o alcance do
    período padrão. Quando since/until são informados, garante também
    que aquele período esteja coberto, incluindo o alcance dele.

    force=False pula as contas sincronizadas há poucos minutos, para
    duas pessoas abrindo a tela ao mesmo tempo não repetirem o trabalho.
    """
    window_since, window_until = default_sync_range()
    default_reach = (window_until - timedelta(days=29), window_until)

    reach_periods = [default_reach]

    if since and until and (since, until) != default_reach:
        reach_periods.append((since, until))

    recent = datetime.now(APP_TZ) - timedelta(
        minutes=MIN_SYNC_INTERVAL_MINUTES
    )

    custom_reach = reach_periods[1] if len(reach_periods) > 1 else None
    have_custom_reach = set()

    with get_db_connection() as conn:
        accounts = list_overview_accounts(conn=conn)

        if custom_reach:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT ad_account_id
                    FROM meta_period_reach
                    WHERE since = %s
                      AND until = %s
                      AND fetched_at > %s
                    """,
                    (*custom_reach, recent),
                )
                have_custom_reach = {row[0] for row in cur.fetchall()}

    jobs = []
    skipped = 0

    for account in accounts:
        job_since = window_since

        # Período pedido mais antigo do que a janela padrão.
        if since and since < job_since:
            job_since = since

        covered = (
            account["synced_from"] is not None
            and account["synced_from"] <= job_since
        )

        if (
            not force
            and account["synced_at"]
            and account["synced_at"] > recent
            and (covered or account["last_error"])
        ):
            # Os números estão frescos; falta só o alcance do período
            # que a tela está mostrando.
            if (
                custom_reach
                and covered
                and account["id"] not in have_custom_reach
            ):
                jobs.append((account, None, None, [custom_reach]))
            else:
                skipped += 1

            continue

        jobs.append((account, job_since, window_until, reach_periods))

    result = sync_accounts(jobs)
    result["skipped"] = skipped

    return result


# ============================================================
# BANCO -> TELA
# ============================================================

def _ratio(numerator, denominator, factor=1):
    return numerator / denominator * factor if denominator > 0 else 0


def _metrics(spend, impressions, link_clicks, conversations):
    return {
        "spend": spend,
        "conversations": conversations,
        "impressions": impressions,
        "link_clicks": link_clicks,
        "cost_per_conversation": _ratio(spend, conversations),
        "ctr": _ratio(link_clicks, impressions, 100),
        "cpm": _ratio(spend, impressions, 1000),
    }


def _ensure_coverage(accounts, needed_since, needed_until):
    """
    Sincroniza na hora somente o que nunca foi buscado: conta nova ou
    período mais antigo do que o já salvo. É o único caso em que a tela
    espera pela Meta.
    """
    window_since, window_until = default_sync_range()

    # Conta que acabou de falhar não segura a tela de novo: a próxima
    # tentativa fica para a atualização em segundo plano.
    retry_after = datetime.now(APP_TZ) - timedelta(
        minutes=STALE_AFTER_MINUTES
    )

    jobs = []

    for account in accounts:
        if (
            account["last_error"]
            and account["synced_at"]
            and account["synced_at"] > retry_after
        ):
            continue

        if not account["synced_from"]:
            jobs.append((
                account,
                min(needed_since, window_since),
                window_until,
                [],
            ))

        elif account["synced_from"] > needed_since:
            jobs.append((
                account,
                needed_since,
                account["synced_from"] - timedelta(days=1),
                [],
            ))

    if jobs:
        sync_accounts(jobs)

    return bool(jobs)


def get_overview(since, until, previous_since, previous_until,
                 responsible_user_id=None, conn=None):
    """
    Monta o Overview a partir do banco.

    since/until e previous_since/previous_until são objetos date.

    Retorna {"accounts": [...], "columns": [...], "gestores": [...],
             "synced_at": datetime | None, "is_stale": bool, "errors": n}.

    Cada conta traz "kpi" (indicador do cliente, com o status) e
    "extra" (valores das colunas opcionais listadas em "columns").

    Tudo sai de uma única conexão com o banco (a recebida em `conn`,
    se houver).
    """
    with use_connection(conn) as conn:
        accounts = list_overview_accounts(responsible_user_id, conn)

        if _ensure_coverage(accounts, previous_since, until):
            accounts = list_overview_accounts(responsible_user_id, conn)

        account_ids = [account["id"] for account in accounts]

        with conn.cursor(row_factory=dict_row) as cur:
            # Gestores do filtro da tela.
            cur.execute("""
                SELECT id, name, email
                FROM users
                WHERE is_active = TRUE
                ORDER BY name
            """)
            gestores = [
                {
                    "id": str(row["id"]),
                    "name": row["name"],
                    "email": row["email"],
                }
                for row in cur.fetchall()
            ]

            cur.execute(
                """
                SELECT
                    ad_account_id,
                    COALESCE(SUM(spend) FILTER (
                        WHERE day BETWEEN %(since)s AND %(until)s
                    ), 0) AS spend,
                    COALESCE(SUM(impressions) FILTER (
                        WHERE day BETWEEN %(since)s AND %(until)s
                    ), 0) AS impressions,
                    COALESCE(SUM(link_clicks) FILTER (
                        WHERE day BETWEEN %(since)s AND %(until)s
                    ), 0) AS link_clicks,
                    COALESCE(SUM(conversations) FILTER (
                        WHERE day BETWEEN %(since)s AND %(until)s
                    ), 0) AS conversations,
                    COALESCE(SUM(clicks) FILTER (
                        WHERE day BETWEEN %(since)s AND %(until)s
                    ), 0) AS clicks,
                    -- Dia com gasto e sem nenhuma ação guardada: foi
                    -- sincronizado antes de as ações serem salvas.
                    COALESCE(BOOL_OR(
                        spend > 0 AND actions = '{}'::jsonb
                    ) FILTER (
                        WHERE day BETWEEN %(since)s AND %(until)s
                    ), FALSE) AS missing_actions,
                    COALESCE(SUM(spend) FILTER (
                        WHERE day BETWEEN %(p_since)s AND %(p_until)s
                    ), 0) AS previous_spend,
                    COALESCE(SUM(impressions) FILTER (
                        WHERE day BETWEEN %(p_since)s AND %(p_until)s
                    ), 0) AS previous_impressions,
                    COALESCE(SUM(link_clicks) FILTER (
                        WHERE day BETWEEN %(p_since)s AND %(p_until)s
                    ), 0) AS previous_link_clicks,
                    COALESCE(SUM(conversations) FILTER (
                        WHERE day BETWEEN %(p_since)s AND %(p_until)s
                    ), 0) AS previous_conversations
                FROM meta_daily_insights
                WHERE ad_account_id = ANY(%(ids)s)
                  AND day BETWEEN %(p_since)s AND %(until)s
                GROUP BY ad_account_id
                """,
                {
                    "ids": account_ids,
                    "since": since,
                    "until": until,
                    "p_since": previous_since,
                    "p_until": previous_until,
                },
            )
            totals = {row["ad_account_id"]: row for row in cur.fetchall()}

            cur.execute(
                """
                SELECT ad_account_id, reach
                FROM meta_period_reach
                WHERE ad_account_id = ANY(%(ids)s)
                  AND since = %(since)s
                  AND until = %(until)s
                """,
                {"ids": account_ids, "since": since, "until": until},
            )
            reach = {
                row["ad_account_id"]: row["reach"] for row in cur.fetchall()
            }

            # Gasto de ontem (rodou ou não) e dos últimos 7 dias (ritmo
            # atual, para estimar quanto dura o saldo). Sempre relativo a
            # hoje, qualquer que seja o período escolhido na tela.
            yesterday = today() - timedelta(days=1)

            cur.execute(
                """
                SELECT
                    ad_account_id,
                    COALESCE(SUM(spend) FILTER (
                        WHERE day = %(yesterday)s
                    ), 0) AS yesterday_spend,
                    COALESCE(SUM(spend), 0) / 7 AS average_daily_spend
                FROM meta_daily_insights
                WHERE ad_account_id = ANY(%(ids)s)
                  AND day BETWEEN %(week_ago)s AND %(yesterday)s
                GROUP BY ad_account_id
                """,
                {
                    "ids": account_ids,
                    "yesterday": yesterday,
                    "week_ago": yesterday - timedelta(days=6),
                },
            )
            recent = {row["ad_account_id"]: row for row in cur.fetchall()}

            # Todas as ações (e seus valores) somadas no período.
            actions = {account_id: {} for account_id in account_ids}
            action_values = {account_id: {} for account_id in account_ids}

            for column, target in (
                ("actions", actions),
                ("action_values", action_values),
            ):
                cur.execute(
                    f"""
                    SELECT
                        d.ad_account_id,
                        item.key,
                        SUM(item.value::numeric) AS total
                    FROM meta_daily_insights d
                    CROSS JOIN LATERAL jsonb_each_text(d.{column}) AS item
                    WHERE d.ad_account_id = ANY(%(ids)s)
                      AND d.day BETWEEN %(since)s AND %(until)s
                    GROUP BY d.ad_account_id, item.key
                    """,
                    {"ids": account_ids, "since": since, "until": until},
                )

                for row in cur.fetchall():
                    target[row["ad_account_id"]][row["key"]] = float(
                        row["total"]
                    )

            # Ações do período anterior: comparativo do card de KPI para
            # clientes medidos por compra ou lead.
            previous_actions = {account_id: {} for account_id in account_ids}

            cur.execute(
                """
                SELECT
                    d.ad_account_id,
                    item.key,
                    SUM(item.value::numeric) AS total
                FROM meta_daily_insights d
                CROSS JOIN LATERAL jsonb_each_text(d.actions) AS item
                WHERE d.ad_account_id = ANY(%(ids)s)
                  AND d.day BETWEEN %(since)s AND %(until)s
                GROUP BY d.ad_account_id, item.key
                """,
                {
                    "ids": account_ids,
                    "since": previous_since,
                    "until": previous_until,
                },
            )

            for row in cur.fetchall():
                previous_actions[row["ad_account_id"]][row["key"]] = float(
                    row["total"]
                )

    # Totais de cada conta, na forma que overview_metrics espera.
    account_totals = {}

    for account in accounts:
        row = totals.get(account["id"], {})

        account_totals[account["id"]] = {
            "spend": float(row.get("spend", 0)),
            "impressions": int(row.get("impressions", 0)),
            "clicks": int(row.get("clicks", 0)),
            "link_clicks": float(row.get("link_clicks", 0)),
            "conversations": float(row.get("conversations", 0)),
            "reach": reach.get(account["id"]),
            "actions": actions.get(account["id"], {}),
            "action_values": action_values.get(account["id"], {}),
        }

    columns = list_columns(
        action_type
        for account_actions in actions.values()
        for action_type in account_actions
    )

    # Média de cada tipo de KPI: referência de quem não tem meta própria.
    references = group_references([
        {
            "kpi_type": account["kpi_type"],
            "totals": account_totals[account["id"]],
        }
        for account in accounts
    ])

    results = []

    for account in accounts:
        row = totals.get(account["id"], {})

        current = _metrics(
            float(row.get("spend", 0)),
            int(row.get("impressions", 0)),
            float(row.get("link_clicks", 0)),
            float(row.get("conversations", 0)),
        )
        previous = _metrics(
            float(row.get("previous_spend", 0)),
            int(row.get("previous_impressions", 0)),
            float(row.get("previous_link_clicks", 0)),
            float(row.get("previous_conversations", 0)),
        )

        results.append({
            "id": account["id"],
            # O Overview identifica a conta pelo nome do cliente.
            "name": account["client_name"],
            "account_id": account["account_id"],
            "client_id": account["client_id"],
            "client_avatar_url": account["client_avatar_url"],
            "responsible_user_id": account["responsible_user_id"],
            "responsible_user_name": account["responsible_user_name"],
            **current,
            # None = alcance deste período ainda não foi buscado.
            "reach": reach.get(account["id"]),
            **{f"previous_{key}": value for key, value in previous.items()},
            "kpi": build_kpi(
                account["kpi_type"],
                account["kpi_target"],
                account_totals[account["id"]],
                references,
                {
                    "conversations": float(
                        row.get("previous_conversations", 0)
                    ),
                    "actions": previous_actions.get(account["id"], {}),
                },
            ),
            "extra": compute_columns(account_totals[account["id"]], columns),
            "yesterday_spend": float(
                recent.get(account["id"], {}).get("yesterday_spend", 0)
            ),
            "balance": build_balance(
                account["account_status"],
                account["is_prepay"],
                account["available_balance"],
                account["funding_label"],
                float(
                    recent.get(account["id"], {}).get(
                        "average_daily_spend", 0
                    )
                ),
            ),
            "error": account["last_error"],
        })

    synced_times = [a["synced_at"] for a in accounts if a["synced_at"]]
    oldest_sync = min(synced_times) if synced_times else None

    stale_before = datetime.now(APP_TZ) - timedelta(
        minutes=STALE_AFTER_MINUTES
    )

    missing_reach = any(a["reach"] is None for a in results)
    missing_actions = any(row["missing_actions"] for row in totals.values())

    # Conta sincronizada antes de o saldo existir: pede atualização.
    missing_info = any(
        account["synced_at"] and not account["info_fetched_at"]
        for account in accounts
    )

    return {
        "accounts": results,
        "columns": columns,
        "yesterday": yesterday,
        "gestores": gestores,
        "synced_at": oldest_sync,
        "is_stale": bool(accounts) and (
            oldest_sync is None
            or oldest_sync < stale_before
            or len(synced_times) < len(accounts)
            or missing_reach
            or missing_actions
            or missing_info
        ),
        "errors": sum(1 for a in accounts if a["last_error"]),
    }


# ============================================================
# CAMPANHAS (botão "Detalhar")
#
# Buscadas na Meta na hora, só quando alguém pede: sincronizar as
# campanhas de todas as contas a cada hora multiplicaria as consultas
# para um dado que se olha de vez em quando. E o alcance de cada
# campanha só existe por período, não somando dias.
# ============================================================

CAMPAIGN_FIELDS = (
    "campaign_id,campaign_name,objective,spend,impressions,clicks,reach,"
    "actions,action_values"
)


def parse_campaign_rows(rows):
    """
    Insights por campanha (um período, sem dividir por dia) em
    [{"id", "name", "objective", "totals"}, ...], com os totais no
    formato de services/overview_metrics.py.
    """
    campaigns = []

    for row in rows:
        actions = _sum_actions(row.get("actions"))

        campaigns.append({
            "id": row.get("campaign_id"),
            "name": row.get("campaign_name") or "Campanha sem nome",
            "objective": row.get("objective"),
            "totals": {
                "spend": float(row.get("spend", 0) or 0),
                "impressions": int(float(row.get("impressions", 0) or 0)),
                "clicks": int(float(row.get("clicks", 0) or 0)),
                "link_clicks": sum(
                    actions.get(key, 0.0) for key in LINK_CLICK_ACTIONS
                ),
                "conversations": actions.get(
                    MESSAGING_CONVERSATION_ACTION, 0.0
                ),
                "reach": int(float(row.get("reach", 0) or 0)),
                "actions": actions,
                "action_values": _sum_actions(row.get("action_values")),
            },
        })

    return campaigns


def get_campaigns(account_id, client_id, since, until, columns):
    """
    Campanhas de uma conta do Overview no período, prontas para as
    linhas do detalhamento (services/overview_metrics.build_campaigns).

    Retorna None se a conta não está no Overview. Levanta
    MetaOAuthError com o motivo quando a Meta não responde.
    """
    with get_db_connection() as conn:
        account = next(
            (
                item for item in list_overview_accounts(conn=conn)
                if item["id"] == account_id and item["client_id"] == client_id
            ),
            None,
        )

        if not account:
            return None

        token = get_access_tokens({client_id}, conn).get(client_id)

    if not token:
        raise MetaOAuthError("Cliente sem token válido da Meta.")

    campaigns = parse_campaign_rows(_insights_request(account_id, token, {
        "level": "campaign",
        "fields": CAMPAIGN_FIELDS,
        "time_range": _time_range(since, until),
    }))

    return build_campaigns(
        account["kpi_type"], account["kpi_target"], campaigns, columns
    )
