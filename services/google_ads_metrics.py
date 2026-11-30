"""
Métricas da aba Google Ads do Overview: leitura das linhas da API,
colunas da tabela, KPI de cada cliente e os cards do topo.

Tudo aqui é função pura sobre os totais do período de uma conta:

    totals = {
        "cost": float, "impressions": int, "clicks": int,
        "conversions": float, "conversions_value": float,
        "conversion_actions": {ação: quantidade},
        "conversion_values": {ação: valor},
    }

A régua de status (saudável, atenção, crítico) é a mesma da Meta
(services/overview_metrics.py).
"""

from datetime import date

from services.overview_metrics import STATUS, classify_status, format_metric


def _number(value):
    # A API devolve números inteiros grandes (int64) como texto.
    return float(value or 0)


def _ratio(numerator, denominator, factor=1):
    return numerator / denominator * factor if denominator else 0


def format_value(value, kind):
    """Como format_metric, mais "count": conversão pode ser fracionada."""
    if kind == "count":
        kind = "int" if round(float(value or 0), 2).is_integer() else "decimal"

    return format_metric(value, kind)


# ============================================================
# GOOGLE ADS -> BANCO
# ============================================================

def parse_daily_rows(rows):
    """
    Linhas diárias da consulta FROM customer em
    [(dia, gasto, impressões, cliques, conversões, valor das conversões), ...].
    """
    days = []

    for row in rows:
        metrics = row.get("metrics") or {}

        days.append((
            date.fromisoformat(row["segments"]["date"]),
            round(_number(metrics.get("costMicros")) / 1_000_000, 2),
            int(_number(metrics.get("impressions"))),
            int(_number(metrics.get("clicks"))),
            _number(metrics.get("conversions")),
            _number(metrics.get("conversionsValue")),
        ))

    return days


def parse_action_rows(rows):
    """
    Conversões por ação e por dia:
    {dia: ({ação: quantidade}, {ação: valor}), ...}.

    Ação sem valor não entra no segundo dicionário.
    """
    days = {}

    for row in rows:
        segments = row.get("segments") or {}
        name = segments.get("conversionActionName")

        if not name:
            continue

        metrics = row.get("metrics") or {}
        counts, values = days.setdefault(
            date.fromisoformat(segments["date"]), ({}, {})
        )

        counts[name] = counts.get(name, 0.0) + _number(
            metrics.get("allConversions")
        )

        value = _number(metrics.get("allConversionsValue"))

        if value:
            values[name] = values.get(name, 0.0) + value

    return days


def merge_days(daily, actions):
    """
    Junta os números e as ações do mesmo dia:
    [(dia, gasto, impressões, cliques, conversões, valor,
      {ações}, {valores}), ...].

    Dia que só tem conversão (o Google atribui ao dia do clique) entra
    com os números zerados, para a conversão não se perder.
    """
    by_day = {day[0]: day for day in daily}

    return [
        (
            *by_day.get(day, (day, 0.0, 0, 0, 0.0, 0.0)),
            *actions.get(day, ({}, {})),
        )
        for day in sorted(set(by_day) | set(actions))
    ]


# ============================================================
# COLUNAS DA TABELA
# ============================================================

# chave -> (rótulo, formato, cálculo). A ordem é a da tabela.
METRICS = {
    "cost": ("Valor gasto", "money", lambda t: t["cost"]),
    "conversions": ("Conversões", "count", lambda t: t["conversions"]),
    "cost_per_conversion": (
        "Custo por conversão", "money",
        lambda t: _ratio(t["cost"], t["conversions"]),
    ),
    "conversions_value": (
        "Valor das conversões", "money", lambda t: t["conversions_value"],
    ),
    "roas": (
        "ROAS", "ratio",
        lambda t: _ratio(t["conversions_value"], t["cost"]),
    ),
    "impressions": ("Impressões", "int", lambda t: t["impressions"]),
    "clicks": ("Cliques", "int", lambda t: t["clicks"]),
    "ctr": (
        "CTR", "pct", lambda t: _ratio(t["clicks"], t["impressions"], 100),
    ),
    "cpc": ("CPC médio", "money", lambda t: _ratio(t["cost"], t["clicks"])),
    "cpm": (
        "CPM", "money", lambda t: _ratio(t["cost"], t["impressions"], 1000),
    ),
    "conversion_rate": (
        "Taxa de conversão", "pct",
        lambda t: _ratio(t["conversions"], t["clicks"], 100),
    ),
}

# Colunas que aparecem quando ninguém escolheu outras (KPI incluso).
DEFAULT_COLUMNS = (
    "kpi", "cost", "conversions", "cost_per_conversion", "clicks", "ctr",
    "cpc",
)

METRICS_GROUP = "Métricas"
ACTIONS_GROUP = "Ações de conversão"

ACTION_PREFIX = "action:"


def list_columns(action_names):
    """
    Colunas de métrica da tabela: o catálogo e uma coluna para cada ação
    de conversão que o Google devolveu para as contas da tela.
    """
    columns = [
        {
            "key": key,
            "label": label,
            "group": METRICS_GROUP,
            "default": key in DEFAULT_COLUMNS,
        }
        for key, (label, _, _) in METRICS.items()
    ]

    for name in sorted(set(action_names), key=str.lower):
        columns.append({
            "key": f"{ACTION_PREFIX}{name}",
            # O nome é o que a conta deu à ação no Google Ads.
            "label": name,
            "group": ACTIONS_GROUP,
            "default": False,
        })

    return columns


def compute_columns(totals, columns):
    """{chave: {"value": número para ordenar, "text": texto formatado}}"""
    result = {}

    for column in columns:
        key = column["key"]

        if key in METRICS:
            _, kind, compute = METRICS[key]
            value = compute(totals)
        else:
            kind = "count"
            value = totals["conversion_actions"].get(
                key.removeprefix(ACTION_PREFIX), 0.0
            )

        result[key] = {"value": value, "text": format_value(value, kind)}

    return result


# ============================================================
# KPI DO CLIENTE
# ============================================================

# No Google Ads o cliente é julgado pelo custo por conversão, ou pelo
# ROAS quando esse é o KPI do cadastro.
KPIS = {
    "cost_per_conversion": {
        "label": "Custo por conversão",
        "format": "money",
        "higher_is_better": False,
    },
    "roas": {
        "label": "ROAS",
        "format": "ratio",
        "higher_is_better": True,
    },
}

# KPIs do cadastro cuja meta vale também no Google Ads. A meta de
# "conversas iniciadas" é de conversa no WhatsApp pela Meta, que não
# existe no Google: esses clientes são comparados com a média.
TARGET_KPIS = {"roas", "cost_per_purchase", "cost_per_lead"}


def google_kpi_type(client_kpi_type):
    return "roas" if client_kpi_type == "roas" else "cost_per_conversion"


def kpi_value(kpi_type, totals):
    """ROAS = valor das conversões / gasto. Custo = gasto / conversões."""
    if kpi_type == "roas":
        return _ratio(totals["conversions_value"], totals["cost"])

    return _ratio(totals["cost"], totals["conversions"])


def group_references(accounts):
    """
    Referência de cada tipo de KPI: a média das contas daquele tipo,
    ponderada pelo gasto. Usada quando o cliente não tem meta.

    accounts: [{"kpi_type": tipo do Google, "totals"}, ...]
    """
    sums = {}

    for account in accounts:
        entry = sums.setdefault(
            account["kpi_type"],
            {"cost": 0.0, "conversions": 0.0, "conversions_value": 0.0},
        )

        for key in entry:
            entry[key] += account["totals"][key]

    return {
        kpi_type: kpi_value(kpi_type, entry)
        for kpi_type, entry in sums.items()
    }


def build_kpi(client_kpi_type, target, totals, references):
    """KPI de uma conta, pronto para a tela, com o status."""
    kpi_type = google_kpi_type(client_kpi_type)
    definition = KPIS[kpi_type]

    value = kpi_value(kpi_type, totals)

    target = (
        float(target) if target and client_kpi_type in TARGET_KPIS else None
    )
    reference = target or references.get(kpi_type)

    status = classify_status(
        value,
        totals["conversions"],
        reference,
        definition["higher_is_better"],
    )

    return {
        "type": kpi_type,
        "label": definition["label"],
        "value": value,
        "text": format_metric(value, definition["format"]),
        "reference": reference,
        "reference_text": format_metric(reference, definition["format"]),
        # De onde veio a referência: meta do cliente ou média do grupo.
        "has_target": target is not None,
        "status": STATUS[status],
    }


# ============================================================
# CARDS DO TOPO
#
# static/js/overview_google.js refaz a mesma conta quando a seleção de
# contas muda.
# ============================================================

# chave -> (rótulo, formato, maior é melhor)
SUMMARY_CARDS = {
    "cost": ("Valor gasto", "money", True),
    "conversions": ("Conversões", "count", True),
    "cost_per_conversion": ("Custo por conversão", "money", False),
    "ctr": ("CTR médio", "pct", True),
    "cpc": ("CPC médio", "money", False),
}


def summarize(totals_list):
    cost = sum(totals["cost"] for totals in totals_list)
    impressions = sum(totals["impressions"] for totals in totals_list)
    clicks = sum(totals["clicks"] for totals in totals_list)
    conversions = sum(totals["conversions"] for totals in totals_list)

    return {
        "cost": cost,
        "conversions": conversions,
        "cost_per_conversion": _ratio(cost, conversions),
        "ctr": _ratio(clicks, impressions, 100),
        "cpc": _ratio(cost, clicks),
    }


def build_summary(current_list, previous_list):
    """Cards do topo: valor atual, anterior e a variação entre eles."""
    current = summarize(current_list)
    previous = summarize(previous_list)

    cards = []

    for key, (label, kind, higher_is_better) in SUMMARY_CARDS.items():
        change = (
            (current[key] - previous[key]) / previous[key] * 100
            if previous[key]
            else None
        )

        cards.append({
            "key": key,
            "label": label,
            "kind": kind,
            "higher_is_better": higher_is_better,
            "text": format_value(current[key], kind),
            "previous_text": format_value(previous[key], kind),
            "change": change,
            "good": (
                None if change is None
                else change >= 0 if higher_is_better
                else change <= 0
            ),
        })

    return cards


# ============================================================
# CAMPANHAS (botão "Detalhar" do Overview)
# ============================================================

# Como o Google Ads mostra o tipo e a situação da campanha.
CHANNEL_TYPES = {
    "SEARCH": "Pesquisa",
    "PERFORMANCE_MAX": "Performance Max",
    "DISPLAY": "Display",
    "VIDEO": "Vídeo",
    "SHOPPING": "Shopping",
    "DEMAND_GEN": "Geração de demanda",
    "MULTI_CHANNEL": "App",
    "LOCAL": "Local",
    "SMART": "Inteligente",
    "HOTEL": "Hotel",
    "TRAVEL": "Viagem",
    "LOCAL_SERVICES": "Serviços locais",
}

CAMPAIGN_STATUSES = {
    "ENABLED": "Ativa",
    "PAUSED": "Pausada",
    "REMOVED": "Removida",
}


def parse_campaign_rows(rows, action_rows):
    """
    Totais de cada campanha no período, a partir das consultas FROM
    campaign (números e conversões por ação):
    [{"id", "name", "status", "channel", "totals"}, ...].

    Campanha sem nenhum número no período fica de fora: o Google
    devolve também as que não veicularam.
    """
    actions = {}

    for row in action_rows:
        name = (row.get("segments") or {}).get("conversionActionName")

        if not name:
            continue

        metrics = row.get("metrics") or {}
        counts, values = actions.setdefault(
            str(row["campaign"]["id"]), ({}, {})
        )

        counts[name] = counts.get(name, 0.0) + _number(
            metrics.get("allConversions")
        )

        value = _number(metrics.get("allConversionsValue"))

        if value:
            values[name] = values.get(name, 0.0) + value

    campaigns = []

    for row in rows:
        campaign = row.get("campaign") or {}
        metrics = row.get("metrics") or {}
        campaign_id = str(campaign.get("id"))
        counts, values = actions.get(campaign_id, ({}, {}))

        totals = {
            "cost": round(_number(metrics.get("costMicros")) / 1_000_000, 2),
            "impressions": int(_number(metrics.get("impressions"))),
            "clicks": int(_number(metrics.get("clicks"))),
            "conversions": _number(metrics.get("conversions")),
            "conversions_value": _number(metrics.get("conversionsValue")),
            "conversion_actions": counts,
            "conversion_values": values,
        }

        if not (
            totals["cost"] or totals["impressions"] or totals["clicks"]
            or totals["conversions"] or counts
        ):
            continue

        campaigns.append({
            "id": campaign_id,
            "name": campaign.get("name") or "Campanha sem nome",
            "status": campaign.get("status"),
            "channel": campaign.get("advertisingChannelType"),
            "totals": totals,
        })

    return campaigns


def build_campaigns(client_kpi_type, target, campaigns, columns):
    """
    Linhas do detalhamento por campanha de uma conta, com as mesmas
    colunas da linha da conta.

    Sem meta no cadastro, cada campanha é comparada com a média da
    própria conta (todas as campanhas do período): o que se quer ver é
    qual campanha puxa a conta.
    """
    kpi_type = google_kpi_type(client_kpi_type)

    references = group_references([
        {"kpi_type": kpi_type, "totals": campaign["totals"]}
        for campaign in campaigns
    ])

    # Quem mais gastou primeiro.
    return [
        {
            "id": campaign["id"],
            "name": campaign["name"],
            "status": CAMPAIGN_STATUSES.get(
                campaign["status"], campaign["status"]
            ),
            "channel": CHANNEL_TYPES.get(
                campaign["channel"], campaign["channel"]
            ),
            "metrics": compute_columns(campaign["totals"], columns),
            "kpi": build_kpi(
                client_kpi_type, target, campaign["totals"], references
            ),
        }
        for campaign in sorted(
            campaigns, key=lambda item: item["totals"]["cost"], reverse=True
        )
    ]
