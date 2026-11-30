"""
Relatório do cliente: métricas, modelo de blocos e montagem da tela.

Tudo aqui é função pura (sem banco e sem Meta), para poder ser testado:

  - catálogo de métricas (base, que podem ser somadas, e calculadas);
  - leitura das linhas de insights da Meta;
  - modelo do relatório: blocos que o gestor escolhe (cartões, gráfico,
    tabela, anúncios, vídeo e texto), com um modelo padrão por tipo de
    cliente;
  - ajustes manuais de valores antes de exportar;
  - quando o relatório salvo precisa ser buscado de novo na Meta.

Formato do relatório salvo (client_report_snapshots.data):

    {
        "version": DATA_VERSION,
        "since": "aaaa-mm-dd", "until": "aaaa-mm-dd",
        "previous_since": ..., "previous_until": ...,
        "totals": {métricas base}, "previous_totals": {métricas base},
        "daily": [{"date": ..., métricas base}],
        "campaign": [{"id", "label", métricas base}],
        "ad": [{"id", "label", "adset_name", "campaign_name",
                "thumbnail_url", métricas base}],
        "age" | "gender" | "platform": [{"label", métricas base}],
        "account_errors": [texto, ...],
    }
"""

import re
import secrets
from datetime import date, timedelta

from services.overview_metrics import ACTION_ALIASES, format_metric

# Mudou o formato acima? Aumente: os relatórios salvos no formato antigo
# passam a ser considerados velhos e são buscados de novo.
DATA_VERSION = 1

MESSAGING_CONVERSATION_ACTION = (
    "onsite_conversion.messaging_conversation_started_7d"
)


# ============================================================
# CATÁLOGO DE MÉTRICAS
#
# kind:   money | int | pct | ratio | decimal (formatação)
# better: up | down | None (cor da variação contra o período anterior)
# scope:  "all" = existe no total e em cada dia/campanha/anúncio/público;
#         "total" = só no total do período (vídeo e engajamento).
# ============================================================

def _ratio(numerator, denominator, factor=1):
    if not denominator:
        return None

    return numerator / denominator * factor


METRICS = {
    # ---------- base: somadas entre dias, contas e linhas ----------
    "spend": {
        "label": "Investimento", "kind": "money", "better": None,
        "icon": "bi-wallet2", "scope": "all",
    },
    "impressions": {
        "label": "Impressões", "kind": "int", "better": "up",
        "icon": "bi-eye", "scope": "all",
    },
    "reach": {
        "label": "Alcance", "kind": "int", "better": "up",
        "icon": "bi-people", "scope": "all",
    },
    "clicks": {
        "label": "Cliques (todos)", "kind": "int", "better": "up",
        "icon": "bi-hand-index", "scope": "all",
    },
    "link_clicks": {
        "label": "Cliques no link", "kind": "int", "better": "up",
        "icon": "bi-cursor", "scope": "all",
    },
    "conversations": {
        "label": "Conversas iniciadas", "kind": "int", "better": "up",
        "icon": "bi-chat-dots", "scope": "all",
    },
    "purchases": {
        "label": "Vendas", "kind": "int", "better": "up",
        "icon": "bi-bag-check", "scope": "all",
    },
    "purchase_value": {
        "label": "Faturamento", "kind": "money", "better": "up",
        "icon": "bi-currency-dollar", "scope": "all",
    },
    "leads": {
        "label": "Leads", "kind": "int", "better": "up",
        "icon": "bi-person-plus", "scope": "all",
    },
    "landing_page_views": {
        "label": "Visualizações da página", "kind": "int", "better": "up",
        "icon": "bi-window", "scope": "all",
    },
    "add_to_cart": {
        "label": "Adições ao carrinho", "kind": "int", "better": "up",
        "icon": "bi-cart-plus", "scope": "all",
    },
    "initiate_checkout": {
        "label": "Checkouts iniciados", "kind": "int", "better": "up",
        "icon": "bi-credit-card", "scope": "all",
    },
    "comments": {
        "label": "Comentários", "kind": "int", "better": "up",
        "icon": "bi-chat-left-text", "scope": "total",
    },
    "shares": {
        "label": "Compartilhamentos", "kind": "int", "better": "up",
        "icon": "bi-share", "scope": "total",
    },
    "saves": {
        "label": "Salvamentos", "kind": "int", "better": "up",
        "icon": "bi-bookmark", "scope": "total",
    },
    "video_3s": {
        "label": "Visualizações de vídeo (3s)", "kind": "int", "better": "up",
        "icon": "bi-play-circle", "scope": "total",
    },
    "video_25": {
        "label": "Vídeo assistido até 25%", "kind": "int", "better": "up",
        "icon": "bi-play-circle", "scope": "total",
    },
    "video_50": {
        "label": "Vídeo assistido até 50%", "kind": "int", "better": "up",
        "icon": "bi-play-circle", "scope": "total",
    },
    "video_75": {
        "label": "Vídeo assistido até 75%", "kind": "int", "better": "up",
        "icon": "bi-play-circle", "scope": "total",
    },
    "video_95": {
        "label": "Vídeo assistido até 95%", "kind": "int", "better": "up",
        "icon": "bi-play-circle", "scope": "total",
    },

    # ---------- calculadas a partir das base ----------
    "cpm": {
        "label": "CPM", "kind": "money", "better": "down",
        "icon": "bi-graph-down", "scope": "all",
        "compute": lambda t: _ratio(t["spend"], t["impressions"], 1000),
    },
    "ctr": {
        "label": "CTR", "kind": "pct", "better": "up",
        "icon": "bi-percent", "scope": "all",
        "compute": lambda t: _ratio(t["link_clicks"], t["impressions"], 100),
    },
    "cpc": {
        "label": "CPC (custo por clique)", "kind": "money", "better": "down",
        "icon": "bi-cursor-fill", "scope": "all",
        "compute": lambda t: _ratio(t["spend"], t["link_clicks"]),
    },
    "frequency": {
        "label": "Frequência", "kind": "decimal", "better": None,
        "icon": "bi-arrow-repeat", "scope": "all",
        "compute": lambda t: _ratio(t["impressions"], t["reach"]),
    },
    "cost_per_conversation": {
        "label": "Custo por conversa", "kind": "money", "better": "down",
        "icon": "bi-cash-coin", "scope": "all",
        "compute": lambda t: _ratio(t["spend"], t["conversations"]),
    },
    "cost_per_purchase": {
        "label": "Custo por venda", "kind": "money", "better": "down",
        "icon": "bi-cash-coin", "scope": "all",
        "compute": lambda t: _ratio(t["spend"], t["purchases"]),
    },
    "cost_per_lead": {
        "label": "Custo por lead", "kind": "money", "better": "down",
        "icon": "bi-cash-coin", "scope": "all",
        "compute": lambda t: _ratio(t["spend"], t["leads"]),
    },
    "roas": {
        "label": "ROAS", "kind": "ratio", "better": "up",
        "icon": "bi-graph-up-arrow", "scope": "all",
        "compute": lambda t: _ratio(t["purchase_value"], t["spend"]),
    },
    "average_ticket": {
        "label": "Ticket médio", "kind": "money", "better": "up",
        "icon": "bi-receipt", "scope": "all",
        "compute": lambda t: _ratio(t["purchase_value"], t["purchases"]),
    },
}

BASE_METRICS = tuple(key for key, m in METRICS.items() if "compute" not in m)

# Grupos do seletor de métricas no editor do modelo.
METRIC_GROUPS = (
    ("Investimento e entrega", (
        "spend", "impressions", "reach", "frequency", "cpm",
    )),
    ("Cliques", ("clicks", "link_clicks", "ctr", "cpc")),
    ("Conversas", ("conversations", "cost_per_conversation")),
    ("Vendas", (
        "purchases", "cost_per_purchase", "purchase_value", "roas",
        "average_ticket", "add_to_cart", "initiate_checkout",
        "landing_page_views",
    )),
    ("Leads", ("leads", "cost_per_lead")),
    ("Engajamento e vídeo", (
        "comments", "shares", "saves",
        "video_3s", "video_25", "video_50", "video_75", "video_95",
    )),
)


# Por onde os números podem ser abertos.
DIMENSIONS = {
    "day": "Por dia",
    "campaign": "Por campanha",
    "ad": "Por anúncio",
    "age": "Por faixa etária",
    "gender": "Por gênero",
    "platform": "Por plataforma",
}

GENDER_LABELS = {
    "female": "Feminino",
    "male": "Masculino",
    "unknown": "Não informado",
}

PLATFORM_LABELS = {
    "instagram": "Instagram",
    "facebook": "Facebook",
    "messenger": "Messenger",
    "audience_network": "Audience Network",
    "threads": "Threads",
    "whatsapp": "WhatsApp",
}


def metric_allowed(key, dimension):
    """A métrica existe nesse recorte? (vídeo e engajamento: só no total)"""
    metric = METRICS.get(key)

    if not metric:
        return False

    return dimension == "total" or metric["scope"] == "all"


def compute(key, totals):
    """Valor de uma métrica (base ou calculada). None = não dá para calcular."""
    metric = METRICS[key]
    values = {name: totals.get(name) or 0 for name in BASE_METRICS}

    if "compute" in metric:
        return metric["compute"](values)

    return values[key]


def display(key, value):
    return format_metric(value, METRICS[key]["kind"])


# ============================================================
# LINHAS DA META -> MÉTRICAS BASE
# ============================================================

def _number(value):
    try:
        return float(value or 0)
    except (TypeError, ValueError):
        return 0.0


def _sum_actions(items):
    """[{"action_type", "value"}, ...] -> {tipo: total}"""
    totals = {}

    for item in items or []:
        action_type = item.get("action_type")

        if action_type:
            totals[action_type] = totals.get(action_type, 0.0) + _number(
                item.get("value")
            )

    return totals


def _pick(mapping, alias):
    """Ação sem contar em dobro os tipos que se sobrepõem."""
    for action_type in ACTION_ALIASES.get(alias, (alias,)):
        if mapping.get(action_type):
            return mapping[action_type]

    return 0.0


def _video(value):
    """Os campos de vídeo vêm como lista de ações."""
    if isinstance(value, list):
        return sum(_number(item.get("value")) for item in value)

    return _number(value)


def empty_metrics():
    return {key: 0.0 for key in BASE_METRICS}


def parse_row(row):
    """Uma linha de insights da Meta -> {métrica base: valor}."""
    actions = _sum_actions(row.get("actions"))
    values = _sum_actions(row.get("action_values"))

    return {
        "spend": _number(row.get("spend")),
        "impressions": _number(row.get("impressions")),
        "reach": _number(row.get("reach")),
        "clicks": _number(row.get("clicks")),
        "link_clicks": _number(row.get("inline_link_clicks")),
        "conversations": actions.get(MESSAGING_CONVERSATION_ACTION, 0.0),
        "purchases": _pick(actions, "purchase"),
        "purchase_value": _pick(values, "purchase"),
        "leads": _pick(actions, "lead"),
        "landing_page_views": _pick(actions, "landing_page_view"),
        "add_to_cart": _pick(actions, "add_to_cart"),
        "initiate_checkout": _pick(actions, "initiate_checkout"),
        "comments": (
            actions.get("comment", 0.0) or actions.get("post_comment", 0.0)
        ),
        "shares": actions.get("post", 0.0) or actions.get("share", 0.0),
        "saves": (
            actions.get("onsite_conversion.post_save", 0.0)
            or actions.get("post_save", 0.0)
        ),
        # A Meta não aceita mais o campo de 3 segundos; vale a ação
        # video_view.
        "video_3s": actions.get("video_view", 0.0),
        "video_25": _video(row.get("video_p25_watched_actions")),
        "video_50": _video(row.get("video_p50_watched_actions")),
        "video_75": _video(row.get("video_p75_watched_actions")),
        "video_95": _video(row.get("video_p95_watched_actions")),
    }


def add_metrics(target, source):
    """Soma as métricas base de `source` em `target` (alcance incluso:
    entre contas diferentes é a melhor aproximação disponível)."""
    for key in BASE_METRICS:
        target[key] = (target.get(key) or 0) + (source.get(key) or 0)

    return target


def merge_rows(groups, key_field):
    """
    Junta as linhas de várias contas pela chave (dia, campanha, faixa
    etária...). Campos de texto ficam os da primeira linha.
    """
    merged = {}

    for rows in groups:
        for row in rows:
            key = row.get(key_field)

            if key not in merged:
                merged[key] = {
                    **{k: v for k, v in row.items() if k not in BASE_METRICS},
                    **empty_metrics(),
                }

            add_metrics(merged[key], row)

    return list(merged.values())


def dimension_label(dimension, raw):
    if dimension == "gender":
        return GENDER_LABELS.get(raw, raw or "Não informado")

    if dimension == "platform":
        return PLATFORM_LABELS.get(raw, (raw or "Outra").replace("_", " ").title())

    if dimension == "age":
        return "Não informado" if raw in (None, "", "Unknown") else raw

    return raw


def fill_days(daily, since, until, today):
    """Um registro por dia (zero onde não houve veiculação), até hoje."""
    by_date = {row["date"]: row for row in daily}
    filled = []
    current = since

    while current <= min(until, today):
        key = current.isoformat()
        filled.append(by_date.get(key) or {"date": key, **empty_metrics()})
        current += timedelta(days=1)

    return filled


# ============================================================
# QUANDO BUSCAR DE NOVO NA META
# ============================================================

# Período que inclui os últimos dias: os números ainda mudam ao longo
# do dia.
RECENT_DAYS = 2
RECENT_STALE_MINUTES = 60

# A Meta ainda pode atribuir conversões a dias até 28 dias atrás.
ATTRIBUTION_DAYS = 28
ATTRIBUTION_STALE_HOURS = 24


def is_stale(snapshot_data, generated_at, until, now):
    """
    O relatório salvo precisa ser buscado de novo?

    Período recente: depois de 1 hora. Período dentro da janela de
    atribuição: depois de 1 dia. Período mais antigo: os números não
    mudam mais, só pelo botão "Atualizar agora".
    """
    if (snapshot_data or {}).get("version") != DATA_VERSION:
        return True

    age = now - generated_at
    today = now.date()

    if until >= today - timedelta(days=RECENT_DAYS):
        return age > timedelta(minutes=RECENT_STALE_MINUTES)

    if until >= today - timedelta(days=ATTRIBUTION_DAYS):
        return age > timedelta(hours=ATTRIBUTION_STALE_HOURS)

    return False


# ============================================================
# MODELO DO RELATÓRIO (BLOCOS)
# ============================================================

BLOCK_TYPES = {
    "cards": {"label": "Cartões de métricas", "icon": "bi-grid-3x2-gap"},
    "chart": {"label": "Gráfico", "icon": "bi-bar-chart-line"},
    "table": {"label": "Tabela", "icon": "bi-table"},
    "ads": {"label": "Anúncios com criativo", "icon": "bi-images"},
    "video": {"label": "Retenção de vídeo", "icon": "bi-play-btn"},
    "text": {"label": "Texto livre", "icon": "bi-text-paragraph"},
}

CHART_TYPES = {
    "line": "Linha",
    "bar": "Barras",
    "bar_h": "Barras horizontais",
    "doughnut": "Rosca (participação)",
}

CARD_SIZES = {"large": "Destaque", "compact": "Compacto"}

TABLE_LIMITS = (5, 10, 20, 50)
CHART_LIMITS = (5, 10, 20)
ADS_LIMITS = (3, 6, 9, 12, 24)

MAX_BLOCKS = 30
MAX_CARD_METRICS = 8
MAX_TABLE_METRICS = 8
MAX_CHART_METRICS = 2
MAX_ADS_METRICS = 3
MAX_TITLE_LENGTH = 80
MAX_TEXT_LENGTH = 4000

_BLOCK_ID = re.compile(r"^[a-z0-9]{1,16}$")


def new_block_id():
    return secrets.token_hex(4)


class LayoutError(ValueError):
    """Modelo de relatório inválido; a mensagem vai para a tela."""


def _metric_list(raw, dimension, maximum, block_label):
    metrics = []

    for key in raw or []:
        if not metric_allowed(key, dimension):
            raise LayoutError(f"{block_label}: métrica inválida.")

        if key not in metrics:
            metrics.append(key)

    if not metrics:
        raise LayoutError(f"{block_label}: escolha pelo menos uma métrica.")

    if len(metrics) > maximum:
        raise LayoutError(
            f"{block_label}: escolha no máximo {maximum} métricas."
        )

    return metrics


def _choice(value, options, default):
    return value if value in options else default


def _int_choice(value, options, default):
    try:
        value = int(value)
    except (TypeError, ValueError):
        return default

    return value if value in options else default


def clean_block(raw, position):
    """Valida um bloco vindo do editor e devolve só os campos conhecidos."""
    if not isinstance(raw, dict):
        raise LayoutError("Bloco inválido.")

    block_type = raw.get("type")

    if block_type not in BLOCK_TYPES:
        raise LayoutError("Tipo de bloco inválido.")

    label = f"Bloco {position} ({BLOCK_TYPES[block_type]['label']})"

    block_id = str(raw.get("id") or "")

    block = {
        "id": block_id if _BLOCK_ID.match(block_id) else new_block_id(),
        "type": block_type,
        "title": str(raw.get("title") or "").strip()[:MAX_TITLE_LENGTH],
    }

    if block_type == "cards":
        block["metrics"] = _metric_list(
            raw.get("metrics"), "total", MAX_CARD_METRICS, label
        )
        block["size"] = _choice(raw.get("size"), CARD_SIZES, "large")

    elif block_type == "chart":
        dimension = raw.get("dimension")

        if dimension not in DIMENSIONS:
            raise LayoutError(f"{label}: escolha como abrir os números.")

        chart = _choice(raw.get("chart"), CHART_TYPES, "bar")
        metrics = _metric_list(
            raw.get("metrics"), dimension, MAX_CHART_METRICS, label
        )

        if chart == "doughnut":
            if dimension == "day":
                raise LayoutError(
                    f"{label}: o gráfico de rosca não funciona por dia."
                )

            metrics = metrics[:1]

        block.update({
            "chart": chart,
            "dimension": dimension,
            "metrics": metrics,
            "limit": _int_choice(raw.get("limit"), CHART_LIMITS, 10),
            "show_log": (
                bool(raw.get("show_log"))
                and dimension == "day"
                and chart in ("line", "bar")
            ),
        })

    elif block_type == "table":
        dimension = raw.get("dimension")

        if dimension not in DIMENSIONS:
            raise LayoutError(f"{label}: escolha como abrir os números.")

        block.update({
            "dimension": dimension,
            "metrics": _metric_list(
                raw.get("metrics"), dimension, MAX_TABLE_METRICS, label
            ),
            "limit": _int_choice(raw.get("limit"), TABLE_LIMITS, 10),
        })

    elif block_type == "ads":
        block.update({
            "metrics": _metric_list(
                raw.get("metrics"), "ad", MAX_ADS_METRICS, label
            ),
            "limit": _int_choice(raw.get("limit"), ADS_LIMITS, 6),
        })

    elif block_type == "text":
        block["body"] = str(raw.get("body") or "").strip()[:MAX_TEXT_LENGTH]

    return block


def clean_layout(raw_blocks):
    """Lista de blocos validada. Levanta LayoutError com a mensagem."""
    if not isinstance(raw_blocks, list) or not raw_blocks:
        raise LayoutError("O relatório precisa de pelo menos um bloco.")

    if len(raw_blocks) > MAX_BLOCKS:
        raise LayoutError(f"Use no máximo {MAX_BLOCKS} blocos.")

    blocks = [
        clean_block(raw, position)
        for position, raw in enumerate(raw_blocks, start=1)
    ]

    # Ids repetidos (bloco duplicado no editor) ganham um novo.
    seen = set()

    for block in blocks:
        while block["id"] in seen:
            block["id"] = new_block_id()

        seen.add(block["id"])

    return blocks


# ------------------------------------------------------------
# Modelos padrão por tipo de cliente
# ------------------------------------------------------------

PRESETS = {
    "conversations": "Conversas (WhatsApp / Direct)",
    "sales": "Vendas (e-commerce)",
    "leads": "Leads (cadastros)",
}

# KPI do cadastro do cliente -> modelo padrão.
KPI_PRESET = {
    "conversations": "conversations",
    "roas": "sales",
    "cost_per_purchase": "sales",
    "cost_per_lead": "leads",
}

_ANALYSIS_BLOCKS = [
    {
        "id": "texto1", "type": "text", "title": "Leitura estratégica",
        "body": (
            "Registre aqui quais campanhas, anúncios, públicos ou mensagens "
            "tiveram o melhor desempenho e o que deve ser otimizado no "
            "próximo ciclo."
        ),
    },
    {
        "id": "texto2", "type": "text", "title": "Próximos passos",
        "body": (
            "Revisar os criativos com menor eficiência, manter os conjuntos "
            "com melhor custo por resultado e testar novas variações de "
            "comunicação."
        ),
    },
]


def _preset_blocks(result, cost, extra_cards, table_extra):
    """Estrutura comum aos modelos: muda só a métrica de resultado."""
    return [
        {
            "id": "cards1", "type": "cards", "title": "Resultado do período",
            "size": "large",
            "metrics": ["spend", result, cost, *extra_cards[:1]],
        },
        {
            "id": "cards2", "type": "cards", "title": "", "size": "compact",
            "metrics": [
                *extra_cards[1:], "reach", "link_clicks", "ctr", "cpm",
                "frequency",
            ][:6],
        },
        {
            "id": "chart1", "type": "chart",
            "title": "Evolução dos resultados", "chart": "line",
            "dimension": "day", "metrics": ["spend", result],
            "limit": 10, "show_log": True,
        },
        {
            "id": "table1", "type": "table", "title": "Campanhas",
            "dimension": "campaign",
            "metrics": ["spend", "impressions", "link_clicks", result, cost,
                        *table_extra],
            "limit": 10,
        },
        {
            "id": "ads1", "type": "ads", "title": "Anúncios",
            "metrics": ["spend", result, cost], "limit": 6,
        },
        {
            "id": "chart2", "type": "chart", "title": "Perfil do público",
            "chart": "bar", "dimension": "age", "metrics": [result],
            "limit": 10, "show_log": False,
        },
        {
            "id": "chart3", "type": "chart", "title": "Gênero",
            "chart": "doughnut", "dimension": "gender", "metrics": [result],
            "limit": 10, "show_log": False,
        },
        {
            "id": "chart4", "type": "chart", "title": "Plataformas",
            "chart": "bar_h", "dimension": "platform", "metrics": [result],
            "limit": 10, "show_log": False,
        },
        {"id": "video1", "type": "video", "title": "Retenção de vídeos"},
        *[dict(block) for block in _ANALYSIS_BLOCKS],
    ]


def preset_layout(preset):
    if preset == "sales":
        blocks = _preset_blocks(
            "purchases", "cost_per_purchase",
            ["roas", "purchase_value", "average_ticket"],
            ["purchase_value", "roas"],
        )
    elif preset == "leads":
        blocks = _preset_blocks(
            "leads", "cost_per_lead", ["impressions"], [],
        )
    else:
        blocks = _preset_blocks(
            "conversations", "cost_per_conversation", ["impressions"], [],
        )

    return clean_layout(blocks)


def default_layout(kpi_type):
    return preset_layout(KPI_PRESET.get(kpi_type, "conversations"))


# ============================================================
# AJUSTES MANUAIS
#
# overrides = {"metrics": {métrica: valor}, "texts": {id do bloco: texto}}
#
# Ajustar uma métrica base (ex.: vendas) recalcula as que dependem dela
# (custo por venda, ROAS...). Uma métrica calculada também pode ser
# ajustada diretamente; aí vale o valor digitado.
# ============================================================

MAX_OVERRIDE_VALUE = 1e12


def clean_overrides(raw, block_ids):
    """Ajustes vindos da tela, validados. Valores vazios saem."""
    raw = raw if isinstance(raw, dict) else {}
    metrics = {}
    texts = {}

    for key, value in (raw.get("metrics") or {}).items():
        if key not in METRICS or value in (None, ""):
            continue

        try:
            number = float(str(value).replace(",", "."))
        except (TypeError, ValueError):
            raise LayoutError(
                f"{METRICS[key]['label']}: informe um número."
            ) from None

        if number != number or not 0 <= number <= MAX_OVERRIDE_VALUE:
            raise LayoutError(
                f"{METRICS[key]['label']}: informe um número válido."
            )

        metrics[key] = number

    for block_id, body in (raw.get("texts") or {}).items():
        if block_id in block_ids and body is not None:
            texts[block_id] = str(body).strip()[:MAX_TEXT_LENGTH]

    return {"metrics": metrics, "texts": texts}


def adjusted_totals(totals, overrides):
    """Totais do período com os ajustes de métricas base aplicados."""
    adjusted = {**empty_metrics(), **(totals or {})}

    for key, value in ((overrides or {}).get("metrics") or {}).items():
        if key in BASE_METRICS:
            adjusted[key] = value

    return adjusted


def total_value(key, totals, overrides):
    """Valor exibido de uma métrica do período, já com os ajustes."""
    manual = ((overrides or {}).get("metrics") or {})

    if key in manual:
        return manual[key]

    return compute(key, adjusted_totals(totals, overrides))


def variation(current, previous):
    """Variação percentual; None quando não há base de comparação."""
    if current is None or not previous:
        return None

    return (current - previous) / previous * 100


def variation_tone(key, change):
    """positive | negative | neutral, segundo o que é melhor na métrica."""
    better = METRICS[key]["better"]

    if change is None or abs(change) < 0.05 or better is None:
        return "neutral"

    improved = change > 0 if better == "up" else change < 0

    return "positive" if improved else "negative"


# ============================================================
# MONTAGEM DOS BLOCOS PARA A TELA
# ============================================================

def _day_label(iso):
    try:
        return date.fromisoformat(iso).strftime("%d/%m")
    except (TypeError, ValueError):
        return iso


def _age_order(label):
    match = re.match(r"(\d+)", label or "")

    return (0, int(match.group(1))) if match else (1, 0)


def dimension_rows(data, dimension, sort_metric, limit, today):
    """
    Linhas de um recorte, já ordenadas e cortadas:
    por dia em ordem de data (com os dias zerados); faixa etária e
    gênero em ordem natural; campanha, anúncio e plataforma pela
    métrica principal, do maior para o menor.
    """
    if dimension == "day":
        return fill_days(
            sorted(data.get("daily") or [], key=lambda row: row["date"]),
            date.fromisoformat(data["since"]),
            date.fromisoformat(data["until"]),
            today,
        )

    rows = list(data.get(dimension) or [])

    if dimension == "age":
        return sorted(rows, key=lambda row: _age_order(row.get("label")))

    if dimension == "gender":
        order = list(GENDER_LABELS.values())

        return sorted(rows, key=lambda row: (
            order.index(row["label"]) if row["label"] in order else len(order)
        ))

    rows.sort(
        key=lambda row: (compute(sort_metric, row) or 0, row.get("spend", 0)),
        reverse=True,
    )

    return rows[:limit] if limit else rows


def _row_label(dimension, row):
    if dimension == "day":
        return _day_label(row["date"])

    return row.get("label") or "Sem nome"


def input_value(key, value):
    """Valor no campo de ajuste: '1234,5' (sem milhar, vírgula decimal)."""
    if value is None:
        return ""

    decimals = 0 if METRICS[key]["kind"] == "int" else 2
    text = f"{value:.{decimals}f}"

    if decimals:
        text = text.rstrip("0").rstrip(".")

    return text.replace(".", ",")


def build_cards(block, data, overrides):
    totals = data.get("totals") or {}
    previous = data.get("previous_totals") or {}
    manual = (overrides or {}).get("metrics") or {}
    cards = []

    for key in block["metrics"]:
        value = total_value(key, totals, overrides)
        previous_value = compute(key, previous) if previous else None
        change = variation(value, previous_value)

        cards.append({
            "key": key,
            "label": METRICS[key]["label"],
            "icon": METRICS[key]["icon"],
            "kind": METRICS[key]["kind"],
            "value": value,
            "display": display(key, value),
            "previous_display": display(key, previous_value),
            "variation": change,
            "variation_display": (
                None if change is None
                else f"{abs(change):.1f}".replace(".", ",") + "%"
            ),
            "tone": variation_tone(key, change),
            "direction": (
                None if change is None or abs(change) < 0.05
                else ("up" if change > 0 else "down")
            ),
            "edited": key in manual,
            "meta_display": display(key, compute(key, totals)),
            "input_value": input_value(key, value),
        })

    return cards


def build_chart(block, data, today):
    rows = dimension_rows(
        data, block["dimension"], block["metrics"][0], block["limit"], today
    )

    return {
        "chart": block["chart"],
        "dimension": block["dimension"],
        "show_log": block.get("show_log", False),
        "labels": [_row_label(block["dimension"], row) for row in rows],
        "dates": (
            [row["date"] for row in rows] if block["dimension"] == "day" else []
        ),
        "datasets": [
            {
                "key": key,
                "label": METRICS[key]["label"],
                "kind": METRICS[key]["kind"],
                "values": [compute(key, row) for row in rows],
            }
            for key in block["metrics"]
        ],
    }


def build_table(block, data, today):
    dimension = block["dimension"]
    rows = dimension_rows(
        data, dimension, block["metrics"][0], block["limit"], today
    )

    if dimension == "day":
        rows = [row for row in rows if row.get("spend") or row.get("impressions")]

    return {
        "dimension_label": {
            "day": "Dia", "campaign": "Campanha", "ad": "Anúncio",
            "age": "Faixa etária", "gender": "Gênero", "platform": "Plataforma",
        }[dimension],
        "columns": [
            {"key": key, "label": METRICS[key]["label"]}
            for key in block["metrics"]
        ],
        "rows": [
            {
                "label": _row_label(dimension, row),
                "sublabel": (
                    row.get("campaign_name") if dimension == "ad" else None
                ),
                "cells": [
                    display(key, compute(key, row)) for key in block["metrics"]
                ],
            }
            for row in rows
        ],
    }


def build_ads(block, data, today):
    rows = dimension_rows(data, "ad", block["metrics"][0], block["limit"], today)

    return [
        {
            "name": row.get("label") or "Anúncio sem nome",
            "adset_name": row.get("adset_name") or "",
            "thumbnail_url": row.get("thumbnail_url"),
            "stats": [
                {
                    "label": METRICS[key]["label"],
                    "display": display(key, compute(key, row)),
                }
                for key in block["metrics"]
            ],
        }
        for row in rows
    ]


def build_video(data):
    totals = data.get("totals") or {}
    stages = [
        ("3 segundos", totals.get("video_3s", 0)),
        ("25%", totals.get("video_25", 0)),
        ("50%", totals.get("video_50", 0)),
        ("75%", totals.get("video_75", 0)),
        ("95%", totals.get("video_95", 0)),
    ]
    top = max((value for _, value in stages), default=0)

    return [
        {
            "label": label,
            "display": format_metric(value, "int"),
            "width": round(value / top * 100, 2) if top else 0,
        }
        for label, value in stages
    ]


def build_blocks(blocks, data, overrides, today):
    """
    Blocos do modelo prontos para o template. `data` é o relatório salvo
    e `overrides` os ajustes manuais do período.
    """
    texts = (overrides or {}).get("texts") or {}
    views = []

    for block in blocks:
        view = {
            **block,
            "title": block.get("title") or (
                BLOCK_TYPES[block["type"]]["label"]
                if block["type"] != "cards" else ""
            ),
        }

        if block["type"] == "cards":
            view["cards"] = build_cards(block, data, overrides)
        elif block["type"] == "chart":
            view["view"] = build_chart(block, data, today)
        elif block["type"] == "table":
            view["view"] = build_table(block, data, today)
        elif block["type"] == "ads":
            view["ads"] = build_ads(block, data, today)
        elif block["type"] == "video":
            view["stages"] = build_video(data)
        elif block["type"] == "text":
            view["body"] = texts.get(block["id"], block.get("body", ""))
            view["edited"] = block["id"] in texts

        views.append(view)

    return views


def editor_catalog():
    """Opções que o editor do modelo precisa (vai para o JS como JSON)."""
    return {
        "metrics": {
            key: {"label": m["label"], "scope": m["scope"]}
            for key, m in METRICS.items()
        },
        "groups": [
            {"label": label, "metrics": list(keys)}
            for label, keys in METRIC_GROUPS
        ],
        "dimensions": DIMENSIONS,
        "block_types": BLOCK_TYPES,
        "chart_types": CHART_TYPES,
        "card_sizes": CARD_SIZES,
        "limits": {
            "table": TABLE_LIMITS, "chart": CHART_LIMITS, "ads": ADS_LIMITS,
        },
        "max": {
            "cards": MAX_CARD_METRICS, "table": MAX_TABLE_METRICS,
            "chart": MAX_CHART_METRICS, "ads": MAX_ADS_METRICS,
        },
    }
