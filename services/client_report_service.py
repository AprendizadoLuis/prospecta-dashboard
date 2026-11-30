"""
Relatório do cliente: busca na Meta, relatório salvo no banco e modelo.

Mesma ideia do Overview: a tela lê o relatório salvo
(client_report_snapshots). A Meta só é chamada por
generate_snapshot(), disparada em segundo plano pela própria tela
quando o relatório ainda não existe ou está velho, ou pelo botão
"Atualizar agora".

A busca faz todas as consultas de todas as contas em paralelo. O
período anterior (comparativo) só precisa dos totais, e as miniaturas
dos anúncios vêm numa única consulta.
"""

from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta

import requests
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from services.auth_service import get_db_connection
from services.meta_oauth_service import (
    META_API_VERSION,
    get_client_connection,
    get_selected_ad_account_ids,
)
from services.overview_service import _insights_request
from services.report_metrics import (
    DATA_VERSION,
    add_metrics,
    clean_layout,
    default_layout,
    dimension_label,
    empty_metrics,
    merge_rows,
    parse_row,
)
from services.task_service import APP_TZ

MAX_WORKERS = 12

META_TIMEOUT_SECONDS = 30

# Atualizações automáticas mais próximas do que isso são puladas (duas
# pessoas abrindo o mesmo relatório não repetem o trabalho).
MIN_REFRESH_MINUTES = 5

MAX_CAMPAIGNS = 50
MAX_ADS = 30

BASE_FIELDS = (
    "spend,impressions,reach,clicks,inline_link_clicks,actions,action_values"
)

TOTAL_FIELDS = (
    BASE_FIELDS
    + ",video_p25_watched_actions,video_p50_watched_actions,"
    "video_p75_watched_actions,video_p95_watched_actions"
)


class ReportUnavailable(RuntimeError):
    """
    Não dá para buscar o relatório na Meta. `status` diz por quê:
    not_connected | no_account | error.
    """

    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


def previous_period(since, until):
    """Período imediatamente anterior, com a mesma duração."""
    days = (until - since).days + 1
    previous_until = since - timedelta(days=1)

    return previous_until - timedelta(days=days - 1), previous_until


def _time_range(since, until):
    return f'{{"since":"{since.isoformat()}","until":"{until.isoformat()}"}}'


# ============================================================
# META
# ============================================================

def _account_jobs(account_id, since, until, previous_since, previous_until):
    """Consultas de uma conta: (conta, nome, parâmetros)."""
    current = _time_range(since, until)

    return [
        (account_id, "totals", {"fields": TOTAL_FIELDS, "time_range": current}),
        (account_id, "previous", {
            "fields": BASE_FIELDS,
            "time_range": _time_range(previous_since, previous_until),
        }),
        (account_id, "daily", {
            "fields": BASE_FIELDS, "time_range": current, "time_increment": 1,
        }),
        (account_id, "campaign", {
            "fields": "campaign_id,campaign_name," + BASE_FIELDS,
            "time_range": current, "level": "campaign",
        }),
        (account_id, "ad", {
            "fields": "ad_id,ad_name,adset_name,campaign_name," + BASE_FIELDS,
            "time_range": current, "level": "ad",
        }),
        (account_id, "age", {
            "fields": BASE_FIELDS, "time_range": current, "breakdowns": "age",
        }),
        (account_id, "gender", {
            "fields": BASE_FIELDS, "time_range": current,
            "breakdowns": "gender",
        }),
        (account_id, "platform", {
            "fields": BASE_FIELDS, "time_range": current,
            "breakdowns": "publisher_platform",
        }),
    ]


def _run_job(job, access_token):
    account_id, name, params = job

    try:
        return account_id, name, _insights_request(
            account_id, access_token, params
        ), None
    except Exception as exc:
        return account_id, name, None, str(exc)


def _rows(name, raw_rows):
    """Linhas da Meta de uma consulta -> linhas do relatório salvo."""
    rows = []

    for raw in raw_rows:
        row = parse_row(raw)

        if name == "daily":
            row["date"] = raw.get("date_start")
        elif name == "campaign":
            row["id"] = raw.get("campaign_id")
            row["label"] = raw.get("campaign_name") or "Campanha sem nome"
        elif name == "ad":
            row["id"] = raw.get("ad_id")
            row["label"] = raw.get("ad_name") or "Anúncio sem nome"
            row["adset_name"] = raw.get("adset_name") or ""
            row["campaign_name"] = raw.get("campaign_name") or ""
            row["thumbnail_url"] = None
        elif name in ("age", "gender"):
            row["label"] = dimension_label(name, raw.get(name))
        elif name == "platform":
            row["label"] = dimension_label(
                "platform", raw.get("publisher_platform")
            )

        rows.append(row)

    return rows


def _fetch_thumbnails(ads, access_token):
    """Miniaturas dos anúncios numa consulta só. Falha não impede nada."""
    ids = [ad["id"] for ad in ads if ad.get("id")]

    if not ids:
        return

    try:
        response = requests.get(
            f"https://graph.facebook.com/{META_API_VERSION}/",
            params={
                "ids": ",".join(ids),
                "fields": "creative{thumbnail_url,image_url}",
                "access_token": access_token,
            },
            timeout=META_TIMEOUT_SECONDS,
        )
        data = response.json() if response.status_code == 200 else {}
    except Exception as exc:
        print(f"AVISO: miniaturas dos anúncios indisponíveis: {exc}")
        return

    for ad in ads:
        creative = (data.get(ad.get("id")) or {}).get("creative") or {}
        ad["thumbnail_url"] = (
            creative.get("thumbnail_url") or creative.get("image_url")
        )


def fetch_report(account_ids, access_token, since, until):
    """
    Busca o relatório na Meta e devolve o JSON que vai para o banco.

    Uma conta sem os totais é deixada de fora (e anotada); um recorte
    que falhar (ex.: plataformas) fica vazio só para aquela conta.
    """
    previous_since, previous_until = previous_period(since, until)

    jobs = [
        job
        for account_id in account_ids
        for job in _account_jobs(
            account_id, since, until, previous_since, previous_until
        )
    ]

    with ThreadPoolExecutor(max_workers=min(MAX_WORKERS, len(jobs))) as pool:
        results = list(pool.map(lambda job: _run_job(job, access_token), jobs))

    by_account = {}
    errors = []

    for account_id, name, raw_rows, error in results:
        if error:
            print(f"ERRO RELATÓRIO {account_id} ({name}): {error}")
            errors.append((account_id, name, error))
            continue

        by_account.setdefault(account_id, {})[name] = _rows(name, raw_rows)

    # Sem os totais a conta não entra (os outros recortes ficariam
    # incoerentes com o resumo).
    ok_accounts = [
        account_id for account_id in account_ids
        if "totals" in by_account.get(account_id, {})
    ]

    if not ok_accounts:
        first_error = errors[0][2] if errors else "sem dados"
        raise ReportUnavailable(
            "error",
            f"Não foi possível obter os dados da Meta ({first_error}).",
        )

    def collect(name):
        return [by_account[account_id].get(name, []) for account_id in ok_accounts]

    def total(name):
        totals = empty_metrics()

        for rows in collect(name):
            for row in rows:
                add_metrics(totals, row)

        return totals

    campaigns = merge_rows(collect("campaign"), "id")
    campaigns.sort(key=lambda row: row["spend"], reverse=True)

    ads = [row for rows in collect("ad") for row in rows]
    ads.sort(key=lambda row: row["spend"], reverse=True)
    ads = ads[:MAX_ADS]

    _fetch_thumbnails(ads, access_token)

    return {
        "version": DATA_VERSION,
        "since": since.isoformat(),
        "until": until.isoformat(),
        "previous_since": previous_since.isoformat(),
        "previous_until": previous_until.isoformat(),
        "accounts": ok_accounts,
        "account_errors": sorted({
            account_id for account_id, name, _ in errors if name == "totals"
        }),
        "totals": total("totals"),
        "previous_totals": total("previous"),
        "daily": merge_rows(collect("daily"), "date"),
        "campaign": campaigns[:MAX_CAMPAIGNS],
        "ad": ads,
        "age": merge_rows(collect("age"), "label"),
        "gender": merge_rows(collect("gender"), "label"),
        "platform": merge_rows(collect("platform"), "label"),
    }


def meta_status(client_id):
    """
    (status, token, contas) para buscar o relatório:
    status = ok | not_connected | no_account.
    """
    connection = get_client_connection(client_id, include_token=True)

    if not connection or not connection.get("access_token"):
        return "not_connected", None, []

    account_ids = sorted(get_selected_ad_account_ids(client_id))

    if not account_ids:
        return "no_account", None, []

    return "ok", connection["access_token"], account_ids


# ============================================================
# RELATÓRIO SALVO
# ============================================================

def get_snapshot(client_id, since, until):
    """{data, overrides, generated_at} ou None."""
    with get_db_connection() as conn:
        with conn.cursor(row_factory=dict_row) as cur:
            cur.execute(
                """
                SELECT data, overrides, generated_at
                FROM client_report_snapshots
                WHERE client_id = %s AND since = %s AND until = %s
                """,
                (client_id, since, until),
            )
            row = cur.fetchone()

    if not row:
        return None

    return {
        "data": row["data"],
        "overrides": row["overrides"] or {},
        "generated_at": row["generated_at"].astimezone(APP_TZ),
    }


def save_snapshot(client_id, since, until, data):
    """Grava os números. Os ajustes manuais já feitos são mantidos."""
    with get_db_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO client_report_snapshots (
                    client_id, since, until, data, generated_at
                )
                VALUES (%s, %s, %s, %s, now())
                ON CONFLICT (client_id, since, until) DO UPDATE
                SET data = EXCLUDED.data,
                    generated_at = EXCLUDED.generated_at
                """,
                (client_id, since, until, Jsonb(data)),
            )

        conn.commit()


def generate_snapshot(client_id, since, until, force=False):
    """
    Busca o relatório na Meta e salva. Devolve True quando buscou e
    False quando pulou (gerado há poucos minutos e force=False).
    Levanta ReportUnavailable quando não dá para buscar.
    """
    if not force:
        current = get_snapshot(client_id, since, until)

        if (
            current
            and current["data"].get("version") == DATA_VERSION
            and datetime.now(APP_TZ) - current["generated_at"]
            < timedelta(minutes=MIN_REFRESH_MINUTES)
        ):
            return False

    status, token, account_ids = meta_status(client_id)

    if status == "not_connected":
        raise ReportUnavailable(
            status, "Este cliente não possui conexão Meta Ads configurada."
        )

    if status == "no_account":
        raise ReportUnavailable(
            status, "Este cliente não possui contas de anúncio selecionadas."
        )

    data = fetch_report(account_ids, token, since, until)
    save_snapshot(client_id, since, until, data)

    return True


def save_overrides(client_id, since, until, overrides, user_id):
    """Grava os ajustes manuais. False quando o relatório não existe."""
    with get_db_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                UPDATE client_report_snapshots
                SET overrides = %s,
                    overrides_updated_at = now(),
                    overrides_updated_by = %s
                WHERE client_id = %s AND since = %s AND until = %s
                """,
                (Jsonb(overrides), user_id, client_id, since, until),
            )
            updated = cur.rowcount

        conn.commit()

    return updated > 0


# ============================================================
# MODELO
# ============================================================

def get_layout(client):
    """(blocos, personalizado?) — sem modelo salvo, o padrão do KPI."""
    with get_db_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT blocks FROM client_report_layouts WHERE client_id = %s",
                (client["id"],),
            )
            row = cur.fetchone()

    if row:
        try:
            return clean_layout(row[0]), True
        except ValueError as exc:
            # Modelo salvo que não vale mais (ex.: métrica removida).
            print(f"MODELO DE RELATÓRIO INVÁLIDO {client['id']}: {exc}")

    return default_layout(client.get("kpi_type")), False


def save_layout(client_id, blocks, user_id):
    with get_db_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO client_report_layouts (
                    client_id, blocks, updated_by, updated_at
                )
                VALUES (%s, %s, %s, now())
                ON CONFLICT (client_id) DO UPDATE
                SET blocks = EXCLUDED.blocks,
                    updated_by = EXCLUDED.updated_by,
                    updated_at = EXCLUDED.updated_at
                """,
                (client_id, Jsonb(blocks), user_id),
            )

        conn.commit()


def delete_layout(client_id):
    """Volta o cliente para o modelo padrão do KPI dele."""
    with get_db_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "DELETE FROM client_report_layouts WHERE client_id = %s",
                (client_id,),
            )

        conn.commit()


def today():
    return datetime.now(APP_TZ).date()


def parse_period(since_text, until_text):
    """(since, until) como date, ou None se o período for inválido."""
    try:
        since = date.fromisoformat(since_text or "")
        until = date.fromisoformat(until_text or "")
    except ValueError:
        return None

    if since > until:
        return None

    return since, until


def default_period():
    """Últimos 30 dias, como no Overview."""
    end = today()

    return end - timedelta(days=29), end
