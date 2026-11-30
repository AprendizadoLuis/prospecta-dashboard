"""
Notificações: o que precisa de atenção nos clientes de cada gestor.

As notificações são calculadas na hora, a partir dos mesmos números do
Overview. Quando o problema some (o cliente recarrega o saldo, o KPI
melhora), a notificação some junto.

O usuário pode remover uma notificação da própria lista. Só isso fica
guardado (notification_dismissals), e vale enquanto o problema durar:
se ele for resolvido e voltar a acontecer, a notificação reaparece.

  Sem saldo            conta pré-paga zerada
  Problema na conta    a Meta parou ou vai parar os anúncios
  Estado crítico       KPI do cliente em "Crítico" nos últimos 30 dias
  Saldo acabando       saldo dura menos de 3 dias no ritmo atual
  Acima / abaixo do pace   a última semana fechada (segunda a domingo)
                       fugiu do orçamento mensal (services/pace_service.py)
  Gasto sem orçamento  gastou na semana numa plataforma sem orçamento

Os alertas de pace olham sempre a última semana fechada: aparecem na
segunda-feira e são trocados pelos da semana seguinte na outra segunda.

Cada pessoa vê somente os clientes de que é a gestora responsável.
"""

from datetime import timedelta

from services.auth_service import get_db_connection
from services.overview_metrics import (
    ACCOUNT_STATUS_PROBLEMS,
    KPI_TYPES,
    format_metric,
)
from services.overview_service import get_overview, today
from services.pace_service import PACE_KEY_PREFIX, get_pace_notifications

# O mesmo período padrão do Overview: é ele que define "crítico".
PERIOD_DAYS = 30

KINDS = {
    "no_balance": {
        "label": "Sem saldo",
        "level": "critical",
        "icon": "bi-wallet2",
    },
    "account_problem": {
        "label": "Problema na conta",
        "level": "critical",
        "icon": "bi-exclamation-octagon",
    },
    "critical": {
        "label": "Estado crítico",
        "level": "critical",
        "icon": "bi-graph-down-arrow",
    },
    "low_balance": {
        "label": "Saldo acabando",
        "level": "warning",
        "icon": "bi-hourglass-split",
    },
    # Pace: o nível (atenção ou crítico) vem de cada alerta.
    "pace_over": {
        "label": "Acima do pace",
        "level": "warning",
        "icon": "bi-graph-up-arrow",
    },
    "pace_under": {
        "label": "Abaixo do pace",
        "level": "warning",
        "icon": "bi-graph-down",
    },
    "pace_unbudgeted": {
        "label": "Gasto sem orçamento",
        "level": "warning",
        "icon": "bi-cash-coin",
    },
}

# Ordem na tela: o que para os anúncios vem primeiro.
_ORDER = list(KINDS)

_ACCOUNT_PROBLEMS = set(ACCOUNT_STATUS_PROBLEMS.values())


def _balance_notification(balance):
    """(tipo, título, detalhe) do saldo da conta, ou None se está tudo bem."""
    if balance["level"] == "critical":
        if balance["hint"] in _ACCOUNT_PROBLEMS:
            return (
                "account_problem",
                balance["hint"],
                "Os anúncios desta conta estão parados ou prestes a parar. "
                "Resolva a pendência no Gerenciador de Anúncios.",
            )

        return (
            "no_balance",
            "Conta sem saldo",
            "O saldo pré-pago acabou e os anúncios param de rodar. "
            "Peça a recarga ao cliente.",
        )

    if balance["level"] == "warning":
        return (
            "low_balance",
            f"Saldo de {balance['text']}",
            f"{balance['hint']}. Avise o cliente antes de os anúncios pararem.",
        )

    return None


def _critical_notification(account):
    """(tipo, título, detalhe) quando o KPI do cliente está crítico."""
    kpi = account["kpi"]

    if kpi["status"]["class"] != "critical":
        return None

    definition = KPI_TYPES[kpi["type"]]
    spend = format_metric(account["spend"], "money")

    if kpi["results"] <= 0:
        if account["spend"] <= 0:
            return (
                "critical",
                "Sem veiculação",
                f"Nenhum gasto e nenhum resultado nos últimos {PERIOD_DAYS} "
                "dias. Confira se as campanhas estão ativas.",
            )

        return (
            "critical",
            "Nenhum resultado no período",
            f"Investiu {spend} nos últimos {PERIOD_DAYS} dias e o KPI "
            f"({definition['label']}) ficou zerado.",
        )

    source = "meta do cliente" if kpi["has_target"] else "média da carteira"
    side = "abaixo" if kpi["higher_is_better"] else "acima"

    return (
        "critical",
        f"{kpi['label']} em {kpi['text']}",
        f"Bem {side} da referência de {kpi['reference_text']} "
        f"({source}) nos últimos {PERIOD_DAYS} dias.",
    )


def build_notifications(accounts, user_id):
    """
    Notificações das contas de que `user_id` é o gestor responsável.

    accounts: as contas devolvidas por get_overview.
    Retorna a lista já ordenada: críticas primeiro, depois por cliente.
    """
    notifications = []

    for account in accounts:
        if not user_id or account["responsible_user_id"] != str(user_id):
            continue

        found = (
            _balance_notification(account["balance"]),
            _critical_notification(account),
        )

        for item in found:
            if not item:
                continue

            kind, title, detail = item

            notifications.append({
                "kind": kind,
                "kind_label": KINDS[kind]["label"],
                "level": KINDS[kind]["level"],
                "icon": KINDS[kind]["icon"],
                "title": title,
                "detail": detail,
                "client_id": account["client_id"],
                "client_name": account["name"],
                "client_avatar_url": account.get("client_avatar_url"),
                "account_id": account["account_id"],
                # Conta + tipo identificam a notificação ao removê-la.
                "ad_account_id": account["id"],
            })

    return sort_notifications(notifications)


def sort_notifications(notifications):
    """Críticas primeiro; depois pela ordem dos tipos e pelo cliente."""
    return sorted(notifications, key=lambda item: (
        item["level"] != "critical",
        _ORDER.index(item["kind"]),
        item["client_name"].lower(),
    ))


def pace_notifications(user_id, conn):
    """
    Alertas de pace no formato da lista. Um erro aqui não esconde os
    outros alertas: a consulta roda num savepoint e é descartada.

    Retorna None quando o cálculo falhou, para as remoções de pace não
    serem tratadas como resolvidas.
    """
    try:
        with conn.transaction():
            items = get_pace_notifications(user_id, conn)
    except Exception as exc:
        print(f"ERRO AO CALCULAR O PACE DAS NOTIFICAÇÕES: {exc}")
        return None

    return [
        {
            **item,
            "kind_label": KINDS[item["kind"]]["label"],
            "icon": KINDS[item["kind"]]["icon"],
        }
        for item in items
    ]


def count_by_level(notifications):
    counts = {"critical": 0, "warning": 0}

    for item in notifications:
        counts[item["level"]] += 1

    return counts


def split_dismissed(notifications, dismissed):
    """
    Separa o que o usuário removeu.

    dismissed: conjunto de (ad_account_id, kind) guardado no banco.

    Retorna (visíveis, removidas, resolvidas). "Resolvidas" são as
    remoções cujo problema não existe mais: são apagadas para a
    notificação voltar se o problema acontecer de novo.
    """
    visible = []
    hidden = []

    for item in notifications:
        key = (item["ad_account_id"], item["kind"])
        (hidden if key in dismissed else visible).append(item)

    active = {(item["ad_account_id"], item["kind"]) for item in notifications}

    return visible, hidden, set(dismissed) - active


def get_notifications(user_id):
    """
    Notificações do usuário, calculadas agora, sem as que ele removeu.

    O status crítico usa a carteira inteira como referência (como o
    Overview sem filtro de gestor); o filtro por gestor vem depois.

    Retorna {"items", "counts", "dismissed_count", "since", "until",
             "synced_at", "is_stale"}. Tudo em uma única conexão.
    """
    until = today()
    since = until - timedelta(days=PERIOD_DAYS - 1)
    previous_until = since - timedelta(days=1)
    previous_since = previous_until - timedelta(days=PERIOD_DAYS - 1)

    with get_db_connection() as conn:
        overview = get_overview(
            since, until, previous_since, previous_until, conn=conn
        )

        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT ad_account_id, kind
                FROM notification_dismissals
                WHERE user_id = %s
                """,
                (user_id,),
            )
            dismissed = {(row[0], row[1]) for row in cur.fetchall()}

            pace = pace_notifications(user_id, conn)

            items, hidden, resolved = split_dismissed(
                sort_notifications(
                    build_notifications(overview["accounts"], user_id)
                    + (pace or [])
                ),
                dismissed,
            )

            if pace is None:
                resolved = {
                    key for key in resolved
                    if not key[0].startswith(PACE_KEY_PREFIX)
                }

            for ad_account_id, kind in resolved:
                cur.execute(
                    """
                    DELETE FROM notification_dismissals
                    WHERE user_id = %s
                      AND ad_account_id = %s
                      AND kind = %s
                    """,
                    (user_id, ad_account_id, kind),
                )

        conn.commit()

    return {
        "items": items,
        "counts": count_by_level(items),
        "dismissed_count": len(hidden),
        "since": since,
        "until": until,
        "synced_at": overview["synced_at"],
        "is_stale": overview["is_stale"],
    }


def dismiss_notifications(user_id, keys):
    """
    Remove notificações da lista do usuário.

    keys: [(ad_account_id, kind), ...]. Remover de novo não dá erro.
    """
    keys = [
        (ad_account_id, kind)
        for ad_account_id, kind in keys
        if kind in KINDS and ad_account_id and len(ad_account_id) <= 64
    ]

    if not keys:
        return 0

    with get_db_connection() as conn:
        with conn.cursor() as cur:
            cur.executemany(
                """
                INSERT INTO notification_dismissals (
                    user_id, ad_account_id, kind
                )
                VALUES (%s, %s, %s)
                ON CONFLICT DO NOTHING
                """,
                [(user_id, *key) for key in keys],
            )

        conn.commit()

    return len(keys)


def restore_notifications(user_id):
    """Volta a mostrar tudo o que o usuário removeu."""
    with get_db_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "DELETE FROM notification_dismissals WHERE user_id = %s",
                (user_id,),
            )

        conn.commit()
