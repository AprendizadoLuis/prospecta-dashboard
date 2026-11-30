"""
Aba Google Ads do Overview, lida do banco.

Mesmo desenho da aba Meta (services/overview_service.py): a tela nunca
chama o Google. Quem chama é a sincronização, que grava:
  - google_ads_daily_insights: números e conversões por conta e por dia
    (qualquer período vira uma soma no banco);
  - google_ads_insights_sync: até onde cada conta já foi sincronizada.

A sincronização roda pelo cron, pela atualização em segundo plano que a
própria tela dispara quando os dados têm mais de uma hora, e pelo botão
"Atualizar agora".

A exceção é o detalhamento por campanha (botão "Detalhar"): ele é
buscado no Google na hora, só para a conta pedida (get_campaigns).
"""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta

from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from services.auth_service import get_db_connection
from services.google_ads_metrics import (
    build_campaigns,
    build_kpi,
    compute_columns,
    google_kpi_type,
    group_references,
    list_columns,
    merge_days,
    parse_action_rows,
    parse_campaign_rows,
    parse_daily_rows,
)
from services.google_ads_service import (
    GoogleAdsError,
    GoogleAdsRevoked,
    access_token,
    format_customer_id,
    get_refresh_tokens,
    search,
)
from services.overview_service import (
    MAX_WORKERS,
    MIN_SYNC_INTERVAL_MINUTES,
    STALE_AFTER_MINUTES,
    default_sync_range,
    today,
)
from services.settings_service import use_connection
from services.task_service import APP_TZ

DAILY_QUERY = """
    SELECT
        segments.date,
        metrics.cost_micros,
        metrics.impressions,
        metrics.clicks,
        metrics.conversions,
        metrics.conversions_value
    FROM customer
    WHERE segments.date BETWEEN '{since}' AND '{until}'
"""

# "Todas as conversões" inclui as ações secundárias (ex.: cliques no
# WhatsApp), que ficam fora da coluna "Conversões".
ACTIONS_QUERY = """
    SELECT
        segments.date,
        segments.conversion_action_name,
        metrics.all_conversions,
        metrics.all_conversions_value
    FROM customer
    WHERE segments.date BETWEEN '{since}' AND '{until}'
      AND metrics.all_conversions > 0
"""

NO_ACCESS_ERROR = (
    "Sem acesso válido ao Google Ads. Reconecte no cadastro do cliente."
)


# ============================================================
# CONTAS
# ============================================================

def list_google_accounts(conn=None):
    """
    Contas do Google Ads escolhidas para os clientes, com o cliente, o
    gestor responsável e a situação da sincronização.
    """
    with use_connection(conn) as active_conn:
        with active_conn.cursor(row_factory=dict_row) as cur:
            cur.execute("""
                SELECT
                    a.customer_id AS id,
                    a.customer_name,
                    a.login_customer_id,
                    a.currency_code,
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
                    s.last_error
                FROM client_google_ads_accounts a
                JOIN clients c ON c.id = a.client_id
                LEFT JOIN users u ON u.id = c.responsible_user_id
                LEFT JOIN google_ads_insights_sync s
                    ON s.customer_id = a.customer_id
                ORDER BY LOWER(c.name), a.customer_id
            """)
            rows = cur.fetchall()

    return [
        {
            **row,
            "client_id": str(row["client_id"]),
            "client_name": row["client_name"] or "Cliente sem nome",
            "responsible_user_id": (
                str(row["responsible_user_id"])
                if row["responsible_user_id"]
                else None
            ),
            "responsible_user_name": (
                row["responsible_user_name"] or "Sem gestor"
            ),
        }
        for row in rows
    ]


# ============================================================
# GOOGLE ADS -> BANCO
# ============================================================

def _period_query(query, since, until):
    return query.format(since=since.isoformat(), until=until.isoformat())


def _access_tokens(client_ids, conn):
    """
    Um token de curta duração por cliente, mesmo com várias contas:
    ({client_id: token}, {client_id: erro}).
    """
    refresh_tokens = get_refresh_tokens(client_ids, conn)

    def renew(item):
        client_id, refresh_token = item

        try:
            return client_id, access_token(refresh_token), None
        except GoogleAdsError as exc:
            return client_id, None, exc
        except Exception as exc:
            print(f"ERRO AO RENOVAR ACESSO GOOGLE ADS | {client_id}: {exc}")
            return client_id, None, GoogleAdsError(NO_ACCESS_ERROR)

    with ThreadPoolExecutor(max_workers=MAX_WORKERS) as executor:
        renewed = list(executor.map(renew, refresh_tokens.items()))

    tokens = {client_id: token for client_id, token, _ in renewed if token}
    errors = {client_id: error for client_id, _, error in renewed if error}

    return tokens, errors


def _fetch_account(account, token, token_error, since, until):
    """
    Busca no Google tudo o que a conta precisa. Roda em thread e não
    toca no banco: a gravação é feita depois, de uma vez, por _save_results.
    """
    result = {
        "account": account,
        "since": since,
        "until": until,
        "days": None,
        "error": None,
    }

    try:
        if not token:
            raise token_error or GoogleAdsError(NO_ACCESS_ERROR)

        daily = parse_daily_rows(search(
            account["id"],
            token,
            _period_query(DAILY_QUERY, since, until),
            account["login_customer_id"],
        ))

        # As ações de conversão completam os números. Se só elas
        # falharem, os números da conta são gravados do mesmo jeito.
        try:
            actions = parse_action_rows(search(
                account["id"],
                token,
                _period_query(ACTIONS_QUERY, since, until),
                account["login_customer_id"],
            ))
        except Exception as exc:
            print(
                f"ERRO AO LER AÇÕES GOOGLE ADS | {account['client_name']} | "
                f"{account['id']}: {exc}"
            )
            actions = {}

        result["days"] = merge_days(daily, actions)

    except Exception as exc:
        print(
            f"ERRO AO SINCRONIZAR GOOGLE ADS | {account['client_name']} | "
            f"{account['id']}: {exc}"
        )
        result["error"] = str(exc)[:500]

    return result


def _save_results(results, token_errors, conn):
    """
    Grava o resultado de todas as contas em uma única transação.

    Conta com erro só tem o erro registrado: os números que já estavam
    salvos continuam valendo.
    """
    daily_rows = []

    with conn.pipeline(), conn.cursor() as cur:
        # Acesso revogado: a tela do cliente passa a pedir a reconexão.
        for client_id, error in token_errors.items():
            if isinstance(error, GoogleAdsRevoked):
                cur.execute(
                    """
                    UPDATE client_google_ads_connections
                    SET status = 'revoked', last_error = %s
                    WHERE client_id = %s
                    """,
                    (str(error)[:500], client_id),
                )

        for result in results:
            customer_id = result["account"]["id"]

            if result["error"]:
                cur.execute(
                    """
                    INSERT INTO google_ads_insights_sync (
                        customer_id, last_error
                    )
                    VALUES (%s, %s)
                    ON CONFLICT (customer_id)
                    DO UPDATE SET
                        last_error = EXCLUDED.last_error,
                        synced_at = now()
                    """,
                    (customer_id, result["error"]),
                )
                continue

            # Substitui os dias do intervalo e amplia a cobertura.
            cur.execute(
                """
                DELETE FROM google_ads_daily_insights
                WHERE customer_id = %s
                  AND day BETWEEN %s AND %s
                """,
                (customer_id, result["since"], result["until"]),
            )

            daily_rows.extend(
                (customer_id, *day[:6], Jsonb(day[6]), Jsonb(day[7]))
                for day in result["days"]
            )

            cur.execute(
                """
                INSERT INTO google_ads_insights_sync (
                    customer_id, synced_from, synced_until
                )
                VALUES (%s, %s, %s)
                ON CONFLICT (customer_id)
                DO UPDATE SET
                    synced_from = LEAST(
                        google_ads_insights_sync.synced_from,
                        EXCLUDED.synced_from
                    ),
                    synced_until = GREATEST(
                        google_ads_insights_sync.synced_until,
                        EXCLUDED.synced_until
                    ),
                    synced_at = now(),
                    last_error = NULL
                """,
                (customer_id, result["since"], result["until"]),
            )

        if daily_rows:
            cur.executemany(
                """
                INSERT INTO google_ads_daily_insights (
                    customer_id, day, cost, impressions, clicks,
                    conversions, conversions_value,
                    conversion_actions, conversion_values
                )
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                ON CONFLICT (customer_id, day)
                DO UPDATE SET
                    cost = EXCLUDED.cost,
                    impressions = EXCLUDED.impressions,
                    clicks = EXCLUDED.clicks,
                    conversions = EXCLUDED.conversions,
                    conversions_value = EXCLUDED.conversions_value,
                    conversion_actions = EXCLUDED.conversion_actions,
                    conversion_values = EXCLUDED.conversion_values
                """,
                daily_rows,
            )

    conn.commit()


def sync_accounts(jobs):
    """
    Sincroniza as contas: o Google é consultado em paralelo e o banco é
    usado em uma única conexão (uma leitura de tokens, uma gravação).

    jobs: [(conta, since, until), ...]

    Retorna {"synced": n, "errors": n}.
    """
    # A mesma conta de anúncio pode estar ligada a mais de um cliente.
    jobs = list({job[0]["id"]: job for job in jobs}.values())

    if not jobs:
        return {"synced": 0, "errors": 0}

    with get_db_connection() as conn:
        tokens, token_errors = _access_tokens(
            {job[0]["client_id"] for job in jobs}, conn
        )

        with ThreadPoolExecutor(max_workers=MAX_WORKERS) as executor:
            results = list(executor.map(
                lambda job: _fetch_account(
                    job[0],
                    tokens.get(job[0]["client_id"]),
                    token_errors.get(job[0]["client_id"]),
                    *job[1:],
                ),
                jobs,
            ))

        _save_results(results, token_errors, conn)

    errors = sum(1 for result in results if result["error"])

    return {"synced": len(results) - errors, "errors": errors}


def refresh_google_overview(since=None, force=False):
    """
    Atualiza os números das contas do Google Ads.

    Sempre sincroniza a janela padrão (últimos 62 dias). Quando since (o
    início do período da tela) é mais antigo do que ela, a sincronização
    começa nele.

    force=False pula as contas sincronizadas há poucos minutos, para
    duas pessoas abrindo a tela ao mesmo tempo não repetirem o trabalho.
    """
    window_since, window_until = default_sync_range()
    job_since = min(since, window_since) if since else window_since

    recent = datetime.now(APP_TZ) - timedelta(
        minutes=MIN_SYNC_INTERVAL_MINUTES
    )

    jobs = []
    skipped = 0

    for account in list_google_accounts():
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
            skipped += 1
            continue

        jobs.append((account, job_since, window_until))

    result = sync_accounts(jobs)
    result["skipped"] = skipped

    return result


# ============================================================
# BANCO -> TELA
# ============================================================

def _ensure_coverage(accounts, needed_since):
    """
    Sincroniza na hora somente o que nunca foi buscado: conta nova ou
    período mais antigo do que o já salvo. É o único caso em que a tela
    espera pelo Google.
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
                account, min(needed_since, window_since), window_until,
            ))

        elif account["synced_from"] > needed_since:
            jobs.append((
                account,
                needed_since,
                account["synced_from"] - timedelta(days=1),
            ))

    if jobs:
        sync_accounts(jobs)

    return bool(jobs)


def _totals(row, prefix=""):
    return {
        "cost": float(row.get(f"{prefix}cost", 0)),
        "impressions": int(row.get(f"{prefix}impressions", 0)),
        "clicks": int(row.get(f"{prefix}clicks", 0)),
        "conversions": float(row.get(f"{prefix}conversions", 0)),
        "conversions_value": float(row.get(f"{prefix}conversions_value", 0)),
    }


def get_google_overview(since, until, previous_since, previous_until,
                        conn=None):
    """
    Monta a aba Google Ads a partir do banco.

    since/until e previous_since/previous_until são objetos date.

    Retorna {"accounts": [...], "columns": [...], "gestores": [...],
             "yesterday": date, "synced_at": datetime | None,
             "is_stale": bool, "errors": n}.

    Cada conta traz "totals" e "previous" (somas dos dois períodos),
    "metrics" (valor de cada coluna) e "kpi" (com o status).
    """
    yesterday = today() - timedelta(days=1)

    with use_connection(conn) as conn:
        accounts = list_google_accounts(conn)

        if _ensure_coverage(accounts, previous_since):
            accounts = list_google_accounts(conn)

        account_ids = [account["id"] for account in accounts]

        with conn.cursor(row_factory=dict_row) as cur:
            # Gestores do filtro da tela.
            cur.execute("""
                SELECT id, name
                FROM users
                WHERE is_active = TRUE
                ORDER BY name
            """)
            gestores = [
                {"id": str(row["id"]), "name": row["name"]}
                for row in cur.fetchall()
            ]

            params = {
                "ids": account_ids,
                "since": since,
                "until": until,
                "p_since": previous_since,
                "p_until": previous_until,
                "yesterday": yesterday,
            }

            sums = ",\n".join(
                f"COALESCE(SUM({column}) FILTER (WHERE day BETWEEN "
                f"%({start})s AND %({end})s), 0) AS {prefix}{column}"
                for prefix, start, end in (
                    ("", "since", "until"),
                    ("previous_", "p_since", "p_until"),
                )
                for column in (
                    "cost", "impressions", "clicks", "conversions",
                    "conversions_value",
                )
            )

            # Gasto de ontem (rodou ou não), qualquer que seja o período
            # escolhido na tela.
            cur.execute(
                f"""
                SELECT
                    customer_id,
                    {sums},
                    COALESCE(SUM(cost) FILTER (
                        WHERE day = %(yesterday)s
                    ), 0) AS yesterday_cost
                FROM google_ads_daily_insights
                WHERE customer_id = ANY(%(ids)s)
                  AND (
                      day BETWEEN %(p_since)s AND %(until)s
                      OR day = %(yesterday)s
                  )
                GROUP BY customer_id
                """,
                params,
            )
            totals = {row["customer_id"]: row for row in cur.fetchall()}

            # Conversões de cada ação (e seus valores) somadas no período.
            actions = {account_id: {} for account_id in account_ids}
            action_values = {account_id: {} for account_id in account_ids}

            for column, target in (
                ("conversion_actions", actions),
                ("conversion_values", action_values),
            ):
                cur.execute(
                    f"""
                    SELECT
                        d.customer_id,
                        item.key,
                        SUM(item.value::numeric) AS total
                    FROM google_ads_daily_insights d
                    CROSS JOIN LATERAL jsonb_each_text(d.{column}) AS item
                    WHERE d.customer_id = ANY(%(ids)s)
                      AND d.day BETWEEN %(since)s AND %(until)s
                    GROUP BY d.customer_id, item.key
                    """,
                    params,
                )

                for row in cur.fetchall():
                    target[row["customer_id"]][row["key"]] = float(
                        row["total"]
                    )

    current = {}

    for account in accounts:
        current[account["id"]] = {
            **_totals(totals.get(account["id"], {})),
            "conversion_actions": actions.get(account["id"], {}),
            "conversion_values": action_values.get(account["id"], {}),
        }

    columns = list_columns(
        name for account_actions in actions.values() for name in account_actions
    )

    # Média de cada tipo de KPI: referência de quem não tem meta própria.
    references = group_references([
        {
            "kpi_type": google_kpi_type(account["kpi_type"]),
            "totals": current[account["id"]],
        }
        for account in accounts
    ])

    results = []

    for account in accounts:
        row = totals.get(account["id"], {})

        results.append({
            "id": account["id"],
            # O Overview identifica a conta pelo nome do cliente.
            "name": account["client_name"],
            "customer_id_text": format_customer_id(account["id"]),
            "account_name": account["customer_name"],
            "currency": account["currency_code"],
            "client_id": account["client_id"],
            "client_avatar_url": account.get("client_avatar_url"),
            "responsible_user_id": account["responsible_user_id"],
            "responsible_user_name": account["responsible_user_name"],
            "totals": current[account["id"]],
            "previous": _totals(row, "previous_"),
            "metrics": compute_columns(current[account["id"]], columns),
            "kpi": build_kpi(
                account["kpi_type"],
                account["kpi_target"],
                current[account["id"]],
                references,
            ),
            "yesterday_cost": float(row.get("yesterday_cost", 0)),
            "error": account["last_error"],
        })

    synced_times = [a["synced_at"] for a in accounts if a["synced_at"]]
    oldest_sync = min(synced_times) if synced_times else None

    stale_before = datetime.now(APP_TZ) - timedelta(
        minutes=STALE_AFTER_MINUTES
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
        ),
        "errors": sum(1 for a in accounts if a["last_error"]),
    }


# ============================================================
# CAMPANHAS (botão "Detalhar")
#
# Buscadas no Google na hora, só quando alguém pede: sincronizar as
# campanhas de todas as contas a cada hora gastaria a cota diária da
# API com um dado que se olha de vez em quando.
# ============================================================

CAMPAIGNS_QUERY = """
    SELECT
        campaign.id,
        campaign.name,
        campaign.status,
        campaign.advertising_channel_type,
        metrics.cost_micros,
        metrics.impressions,
        metrics.clicks,
        metrics.conversions,
        metrics.conversions_value
    FROM campaign
    WHERE segments.date BETWEEN '{since}' AND '{until}'
"""

CAMPAIGN_ACTIONS_QUERY = """
    SELECT
        campaign.id,
        segments.conversion_action_name,
        metrics.all_conversions,
        metrics.all_conversions_value
    FROM campaign
    WHERE segments.date BETWEEN '{since}' AND '{until}'
      AND metrics.all_conversions > 0
"""


def get_campaigns(customer_id, client_id, since, until, columns):
    """
    Campanhas de uma conta do Overview no período, prontas para as
    linhas do detalhamento (services/google_ads_metrics.build_campaigns).

    Retorna None se a conta não está no Overview. Levanta
    GoogleAdsError com o motivo quando o Google não responde.
    """
    with get_db_connection() as conn:
        account = next(
            (
                item for item in list_google_accounts(conn)
                if item["id"] == customer_id and item["client_id"] == client_id
            ),
            None,
        )

        if not account:
            return None

        refresh_token = get_refresh_tokens({client_id}, conn).get(client_id)

    if not refresh_token:
        raise GoogleAdsError(NO_ACCESS_ERROR)

    token = access_token(refresh_token)

    def run(query):
        return search(
            customer_id,
            token,
            _period_query(query, since, until),
            account["login_customer_id"],
        )

    # As duas consultas em paralelo: a tela está esperando.
    with ThreadPoolExecutor(max_workers=2) as executor:
        campaigns = executor.submit(run, CAMPAIGNS_QUERY)
        actions = executor.submit(run, CAMPAIGN_ACTIONS_QUERY)

        rows = campaigns.result()

        # Como na sincronização: sem as ações, os números aparecem
        # do mesmo jeito.
        try:
            action_rows = actions.result()
        except Exception as exc:
            print(
                f"ERRO AO LER AÇÕES DAS CAMPANHAS GOOGLE ADS | "
                f"{account['client_name']} | {customer_id}: {exc}"
            )
            action_rows = []

    return build_campaigns(
        account["kpi_type"],
        account["kpi_target"],
        parse_campaign_rows(rows, action_rows),
        columns,
    )
