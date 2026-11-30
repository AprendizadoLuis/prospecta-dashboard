"""
Métricas do Overview: catálogo de colunas, KPI de cada cliente e a
regra de status (saudável, atenção, crítico).

Tudo aqui é função pura sobre os totais do período de uma conta:

    totals = {
        "spend": float, "impressions": int, "clicks": int,
        "link_clicks": float, "conversations": float,
        "reach": int | None,
        "actions": {tipo: quantidade}, "action_values": {tipo: valor},
    }
"""

import re

# ============================================================
# AÇÕES DA META
# ============================================================

# A Meta devolve a mesma conversão em vários tipos de ação que se
# sobrepõem (ex.: "omni_purchase" já inclui as compras do pixel). Para
# não contar em dobro, usa-se o primeiro tipo da lista que tiver valor.
ACTION_ALIASES = {
    "purchase": (
        "omni_purchase",
        "purchase",
        "offsite_conversion.fb_pixel_purchase",
        "onsite_web_purchase",
    ),
    "lead": (
        "lead",
        "onsite_conversion.lead_grouped",
        "offsite_conversion.fb_pixel_lead",
    ),
    "add_to_cart": (
        "omni_add_to_cart",
        "add_to_cart",
        "offsite_conversion.fb_pixel_add_to_cart",
    ),
    "initiate_checkout": (
        "omni_initiated_checkout",
        "initiate_checkout",
        "offsite_conversion.fb_pixel_initiate_checkout",
    ),
    "complete_registration": (
        "omni_complete_registration",
        "complete_registration",
        "offsite_conversion.fb_pixel_complete_registration",
    ),
    "landing_page_view": (
        "omni_landing_page_view",
        "landing_page_view",
    ),
    "view_content": (
        "omni_view_content",
        "view_content",
        "offsite_conversion.fb_pixel_view_content",
    ),
}


def pick_action(mapping, alias):
    """Quantidade (ou valor) de uma ação, sem contar tipos sobrepostos."""
    for action_type in ACTION_ALIASES.get(alias, (alias,)):
        value = mapping.get(action_type)

        if value:
            return float(value)

    return 0.0


def _ratio(numerator, denominator, factor=1):
    return numerator / denominator * factor if denominator else 0


# ============================================================
# FORMATAÇÃO (pt-BR)
# ============================================================

def _number(value, decimals):
    text = f"{value:,.{decimals}f}"

    return text.replace(",", "X").replace(".", ",").replace("X", ".")


def format_metric(value, kind):
    """money -> R$ 1.234,56 | int -> 1.234 | pct -> 1,31% | ratio -> 3,25x"""
    if value is None:
        return "–"

    if kind == "money":
        return f"R$ {_number(value, 2)}"

    if kind == "pct":
        return f"{_number(value, 2)}%"

    if kind == "ratio":
        return f"{_number(value, 2)}x"

    if kind == "decimal":
        return _number(value, 2)

    return _number(value, 0)


# ============================================================
# CATÁLOGO DE COLUNAS EXTRAS
#
# As colunas fixas da tabela (gasto, conversas, custo por conversa,
# impressões, alcance, cliques no link, CTR e CPM) não entram aqui.
# ============================================================

def _action(alias):
    return lambda t: pick_action(t["actions"], alias)


def _action_value(alias):
    return lambda t: pick_action(t["action_values"], alias)


def _cost_per(alias):
    return lambda t: _ratio(t["spend"], pick_action(t["actions"], alias))


# chave -> (rótulo, grupo, formato, cálculo)
METRICS = {
    # ---------------- Vendas ----------------
    "purchases": ("Compras", "Vendas", "int", _action("purchase")),
    "purchase_value": (
        "Valor das compras", "Vendas", "money", _action_value("purchase"),
    ),
    "roas": (
        "ROAS", "Vendas", "ratio",
        lambda t: _ratio(
            pick_action(t["action_values"], "purchase"), t["spend"]
        ),
    ),
    "cost_per_purchase": (
        "Custo por compra", "Vendas", "money", _cost_per("purchase"),
    ),
    "average_ticket": (
        "Ticket médio", "Vendas", "money",
        lambda t: _ratio(
            pick_action(t["action_values"], "purchase"),
            pick_action(t["actions"], "purchase"),
        ),
    ),
    "initiate_checkout": (
        "Finalizações iniciadas", "Vendas", "int",
        _action("initiate_checkout"),
    ),
    "cost_per_checkout": (
        "Custo por finalização iniciada", "Vendas", "money",
        _cost_per("initiate_checkout"),
    ),
    "add_to_cart": (
        "Adições ao carrinho", "Vendas", "int", _action("add_to_cart"),
    ),
    "cost_per_add_to_cart": (
        "Custo por adição ao carrinho", "Vendas", "money",
        _cost_per("add_to_cart"),
    ),
    "view_content": (
        "Visualizações de conteúdo", "Vendas", "int", _action("view_content"),
    ),

    # ---------------- Leads ----------------
    "leads": ("Leads", "Leads", "int", _action("lead")),
    "cost_per_lead": (
        "Custo por lead", "Leads", "money", _cost_per("lead"),
    ),
    "complete_registration": (
        "Cadastros concluídos", "Leads", "int",
        _action("complete_registration"),
    ),
    "cost_per_registration": (
        "Custo por cadastro", "Leads", "money",
        _cost_per("complete_registration"),
    ),

    # ---------------- Tráfego ----------------
    "clicks": ("Cliques (todos)", "Tráfego", "int", lambda t: t["clicks"]),
    "cpc": (
        "CPC (todos)", "Tráfego", "money",
        lambda t: _ratio(t["spend"], t["clicks"]),
    ),
    "ctr_all": (
        "CTR (todos)", "Tráfego", "pct",
        lambda t: _ratio(t["clicks"], t["impressions"], 100),
    ),
    "cpc_link": (
        "CPC (clique no link)", "Tráfego", "money",
        lambda t: _ratio(t["spend"], t["link_clicks"]),
    ),
    "landing_page_views": (
        "Visualizações da página de destino", "Tráfego", "int",
        _action("landing_page_view"),
    ),
    "cost_per_landing_page_view": (
        "Custo por visualização da página", "Tráfego", "money",
        _cost_per("landing_page_view"),
    ),
    "frequency": (
        "Frequência", "Tráfego", "decimal",
        # Depende do alcance, que é buscado por período.
        lambda t: (
            _ratio(t["impressions"], t["reach"])
            if t["reach"] is not None
            else None
        ),
    ),

    # ---------------- Engajamento ----------------
    "post_engagement": (
        "Engajamentos com a publicação", "Engajamento", "int",
        _action("post_engagement"),
    ),
    "page_engagement": (
        "Engajamentos com a página", "Engajamento", "int",
        _action("page_engagement"),
    ),
    "video_views": (
        "Reproduções de vídeo (3s)", "Engajamento", "int",
        _action("video_view"),
    ),
}

OTHER_ACTIONS_GROUP = "Outras ações da Meta"

# Tipos já cobertos pelo catálogo ou pelas colunas fixas: não precisam
# aparecer de novo em "Outras ações da Meta".
_KNOWN_ACTION_TYPES = {
    action_type
    for aliases in ACTION_ALIASES.values()
    for action_type in aliases
} | {
    "post_engagement",
    "page_engagement",
    "video_view",
    "link_click",
    "onsite_conversion.messaging_conversation_started_7d",
}


def action_column_key(action_type):
    return f"action:{action_type}"


def list_columns(action_types):
    """
    Colunas extras disponíveis: o catálogo mais uma coluna para cada
    outro tipo de ação que a Meta devolveu para as contas da tela.
    """
    columns = [
        {"key": key, "label": label, "group": group}
        for key, (label, group, _, _) in METRICS.items()
    ]

    for action_type in sorted(set(action_types) - _KNOWN_ACTION_TYPES):
        columns.append({
            "key": action_column_key(action_type),
            # O nome técnico da Meta é o que permite identificar a ação.
            "label": action_type,
            "group": OTHER_ACTIONS_GROUP,
        })

    return columns


def compute_columns(totals, columns):
    """{chave: {"value": número para ordenar, "text": texto formatado}}"""
    result = {}

    for column in columns:
        key = column["key"]

        if key in METRICS:
            _, _, kind, compute = METRICS[key]
            value = compute(totals)
        else:
            kind = "int"
            value = float(
                totals["actions"].get(key.removeprefix("action:"), 0)
            )

        result[key] = {
            "value": value if value is not None else 0,
            "text": format_metric(value, kind),
        }

    return result


# ============================================================
# KPI DO CLIENTE
# ============================================================

DEFAULT_KPI = "conversations"

# tipo -> definição
#   metric          o indicador julgado
#   results         o volume que, zerado, deixa a conta crítica
#   higher_is_better  ROAS sobe = bom; custo sobe = ruim
KPI_TYPES = {
    "conversations": {
        "label": "Conversas iniciadas",
        "metric_label": "Custo por conversa",
        "target_label": "Custo máximo por conversa (R$)",
        "format": "money",
        "higher_is_better": False,
        "results": lambda t: t["conversations"],
        "volume": lambda t: t["spend"],
    },
    "roas": {
        "label": "ROAS (retorno sobre o investimento)",
        "metric_label": "ROAS",
        "target_label": "ROAS mínimo (ex.: 3 = R$ 3 para cada R$ 1)",
        "format": "ratio",
        "higher_is_better": True,
        "results": lambda t: pick_action(t["actions"], "purchase"),
        "volume": lambda t: pick_action(t["action_values"], "purchase"),
    },
    "cost_per_purchase": {
        "label": "Custo por compra (conversão)",
        "metric_label": "Custo por compra",
        "target_label": "Custo máximo por compra (R$)",
        "format": "money",
        "higher_is_better": False,
        "results": lambda t: pick_action(t["actions"], "purchase"),
        "volume": lambda t: t["spend"],
    },
    "cost_per_lead": {
        "label": "Custo por lead",
        "metric_label": "Custo por lead",
        "target_label": "Custo máximo por lead (R$)",
        "format": "money",
        "higher_is_better": False,
        "results": lambda t: pick_action(t["actions"], "lead"),
        "volume": lambda t: t["spend"],
    },
}

# Limites da regra de status, iguais aos que o Overview já usava.
HEALTHY_UNTIL = 1.15
WARNING_UNTIL = 1.50

STATUS = {
    "healthy": {"label": "Saudável", "class": "healthy"},
    "warning": {"label": "Atenção", "class": "warning"},
    "critical": {"label": "Crítico", "class": "critical"},
}


def kpi_value(kpi_type, spend, results, volume):
    """
    Valor do KPI a partir dos totais.

    ROAS = valor das compras / gasto. Os demais = gasto / resultados.
    """
    if KPI_TYPES[kpi_type]["higher_is_better"]:
        return _ratio(volume, spend)

    return _ratio(spend, results)


def group_references(accounts):
    """
    Referência de cada tipo de KPI: a média das contas daquele tipo,
    ponderada pelo gasto. Usada quando o cliente não tem meta própria.

    accounts: [{"kpi_type", "totals"}, ...]
    """
    sums = {}

    for account in accounts:
        kpi_type = account["kpi_type"]
        definition = KPI_TYPES[kpi_type]
        totals = account["totals"]

        entry = sums.setdefault(
            kpi_type, {"spend": 0.0, "results": 0.0, "volume": 0.0}
        )
        entry["spend"] += totals["spend"]
        entry["results"] += definition["results"](totals)
        entry["volume"] += definition["volume"](totals)

    return {
        kpi_type: kpi_value(
            kpi_type, entry["spend"], entry["results"], entry["volume"]
        )
        for kpi_type, entry in sums.items()
    }


def classify_kpi(kpi_type, value, results, reference):
    """Status da conta pelo KPI dela (regra em classify_status)."""
    return classify_status(
        value, results, reference, KPI_TYPES[kpi_type]["higher_is_better"]
    )


def classify_status(value, results, reference, higher_is_better):
    """
    Status de um indicador. A mesma régua vale para Meta e Google Ads.

    - Sem nenhum resultado no período: crítico.
    - Sem referência (meta ou média do grupo): saudável.
    - Custo: até 15% acima da referência é saudável; até 50%, atenção.
    - ROAS: a mesma régua, invertida (abaixo da referência é pior).
    """
    if results <= 0:
        return "critical"

    if not reference or reference <= 0:
        return "healthy"

    if higher_is_better:
        ratio = reference / value if value > 0 else float("inf")
    else:
        ratio = value / reference

    if ratio <= HEALTHY_UNTIL:
        return "healthy"

    if ratio <= WARNING_UNTIL:
        return "warning"

    return "critical"


def build_kpi(kpi_type, target, totals, references, previous_totals=None):
    """
    KPI de uma conta, pronto para a tela, com o status.

    "results" é o volume do KPI no período (conversas, compras ou
    leads, conforme o cliente) e "previous_results" o do período
    anterior. São eles que os cards do topo somam.
    """
    if kpi_type not in KPI_TYPES:
        kpi_type = DEFAULT_KPI

    definition = KPI_TYPES[kpi_type]

    results = definition["results"](totals)
    value = kpi_value(
        kpi_type, totals["spend"], results, definition["volume"](totals)
    )

    target = float(target) if target else None
    reference = target or references.get(kpi_type)

    status = classify_kpi(kpi_type, value, results, reference)

    return {
        "type": kpi_type,
        "label": definition["metric_label"],
        "value": value,
        "text": format_metric(value, definition["format"]),
        "results": results,
        "previous_results": (
            definition["results"](previous_totals)
            if previous_totals
            else 0.0
        ),
        "higher_is_better": definition["higher_is_better"],
        "reference": reference,
        "reference_text": format_metric(reference, definition["format"]),
        # De onde veio a referência: meta do cliente ou média do grupo.
        "has_target": target is not None,
        "status": STATUS[status],
    }


# ============================================================
# SALDO E SITUAÇÃO DA CONTA
# ============================================================

# Situações em que a Meta para (ou está prestes a parar) os anúncios.
ACCOUNT_STATUS_PROBLEMS = {
    2: "Conta desativada pela Meta",
    3: "Pagamento pendente na Meta",
    7: "Conta em análise de risco",
    8: "Aguardando liquidação de pagamento",
    9: "Conta em período de carência",
    100: "Conta em fechamento",
    101: "Conta fechada",
}

# Saldo que dura menos do que isso, no ritmo atual, entra em alerta.
LOW_BALANCE_DAYS = 3

# Conta sem gasto recente não tem ritmo para estimar a duração; abaixo
# deste valor (R$) o saldo é tratado como quase zerado.
MIN_USEFUL_BALANCE = 10

_BALANCE_PATTERN = re.compile(r"(\d[\d.,]*)")


def parse_available_balance(display):
    """
    Saldo das contas pré-pagas, lido do texto que a Meta devolve:
    "Saldo disponível (R$1.234,56 BRL)" -> 1234.56

    Aceita também o formato com ponto decimal ("R$1,234.56"), que a
    Meta usa quando o idioma do token é inglês. None se não achar.
    """
    match = _BALANCE_PATTERN.search(display or "")

    if not match:
        return None

    number = match.group(1).rstrip(".,")

    # O separador decimal é o último ponto ou vírgula seguido de 2 dígitos.
    decimal = re.search(r"[.,](\d{2})$", number)

    if decimal:
        whole = re.sub(r"[.,]", "", number[:decimal.start()])
        number = f"{whole}.{decimal.group(1)}"
    else:
        number = re.sub(r"[.,]", "", number)

    try:
        return float(number)
    except ValueError:
        return None


def build_balance(account_status, is_prepay, balance, funding_label,
                  average_daily_spend):
    """
    O que a coluna "Saldo da conta" mostra.

    level: ok, warning, critical ou none (sem alerta de cor).
    sort:  valor para ordenar a coluna (cartão fica abaixo de qualquer saldo).
    """
    problem = ACCOUNT_STATUS_PROBLEMS.get(account_status)

    if is_prepay is None:
        return {
            "kind": "unknown",
            "text": "–",
            "hint": "Saldo ainda não buscado na Meta",
            "level": "none",
            "sort": -2,
        }

    if not is_prepay:
        return {
            "kind": "card",
            "text": "Cartão",
            "hint": problem or funding_label or "Pagamento por cartão",
            "level": "critical" if problem else "none",
            "sort": -1,
        }

    balance = float(balance or 0)

    days_left = (
        balance / average_daily_spend if average_daily_spend > 0 else None
    )

    if problem:
        level, hint = "critical", problem

    elif balance <= 0:
        level, hint = "critical", "Sem saldo: os anúncios param"

    elif days_left is not None and days_left < LOW_BALANCE_DAYS:
        level = "warning"
        hint = (
            "Dura menos de 1 dia no ritmo atual"
            if days_left < 1
            else f"Dura cerca de {days_left:.0f} dia"
            f"{'s' if round(days_left) != 1 else ''} no ritmo atual"
        )

    elif days_left is not None:
        level = "ok"
        hint = f"Dura cerca de {days_left:.0f} dias no ritmo atual"

    elif balance < MIN_USEFUL_BALANCE:
        # Conta parada com uns poucos reais: na prática está sem verba.
        level, hint = "warning", "Saldo quase zerado"

    else:
        level, hint = "ok", "Sem gasto nos últimos 7 dias"

    return {
        "kind": "prepaid",
        "value": balance,
        "text": format_metric(balance, "money"),
        "hint": hint,
        "level": level,
        "sort": balance,
    }


# ============================================================
# CAMPANHAS (botão "Detalhar" do Overview)
# ============================================================

# Objetivo da campanha, como o Gerenciador de Anúncios mostra. Os
# objetivos antigos (antes de "OUTCOME_") ainda aparecem em campanhas
# criadas há mais tempo.
CAMPAIGN_OBJECTIVES = {
    "OUTCOME_AWARENESS": "Reconhecimento",
    "OUTCOME_TRAFFIC": "Tráfego",
    "OUTCOME_ENGAGEMENT": "Engajamento",
    "OUTCOME_LEADS": "Cadastros",
    "OUTCOME_APP_PROMOTION": "Promoção do app",
    "OUTCOME_SALES": "Vendas",
    "MESSAGES": "Mensagens",
    "CONVERSIONS": "Conversões",
    "LINK_CLICKS": "Tráfego",
    "LEAD_GENERATION": "Cadastros",
    "POST_ENGAGEMENT": "Engajamento",
    "BRAND_AWARENESS": "Reconhecimento",
    "REACH": "Alcance",
    "VIDEO_VIEWS": "Visualizações do vídeo",
    "PRODUCT_CATALOG_SALES": "Vendas do catálogo",
}

# Limites do pedido de colunas do detalhamento (vêm da própria tela).
MAX_REQUESTED_COLUMNS = 400
MAX_COLUMN_KEY_LENGTH = 300


def requested_columns(keys):
    """
    Colunas extras que a tabela está mostrando, na ordem dela, no
    formato de compute_columns. None se o pedido for inválido.
    """
    if not isinstance(keys, list) or len(keys) > MAX_REQUESTED_COLUMNS:
        return None

    if not all(
        isinstance(key, str) and 0 < len(key) <= MAX_COLUMN_KEY_LENGTH
        for key in keys
    ):
        return None

    return [{"key": key} for key in keys]


def build_campaigns(kpi_type, target, campaigns, columns):
    """
    Linhas do detalhamento por campanha de uma conta, com as mesmas
    colunas da linha da conta.

    Sem meta no cadastro, cada campanha é comparada com a média da
    própria conta (todas as campanhas do período), e não com a média
    dos clientes: o que se quer ver é qual campanha puxa a conta.

    campaigns: [{"id", "name", "objective", "totals"}, ...]
    columns: colunas extras visíveis na tabela ([{"key"}, ...]).

    Retorna {"campaigns": [...], "average_ctr", "average_cpm"}; as
    médias são as da conta, para colorir CTR e CPM como na tabela.
    """
    if kpi_type not in KPI_TYPES:
        kpi_type = DEFAULT_KPI

    references = group_references([
        {"kpi_type": kpi_type, "totals": campaign["totals"]}
        for campaign in campaigns
    ])

    spend = sum(campaign["totals"]["spend"] for campaign in campaigns)
    impressions = sum(
        campaign["totals"]["impressions"] for campaign in campaigns
    )
    link_clicks = sum(
        campaign["totals"]["link_clicks"] for campaign in campaigns
    )

    rows = []

    # Quem mais gastou primeiro.
    for campaign in sorted(
        campaigns, key=lambda item: item["totals"]["spend"], reverse=True
    ):
        totals = campaign["totals"]

        rows.append({
            "id": campaign["id"],
            "name": campaign["name"],
            "objective": CAMPAIGN_OBJECTIVES.get(
                campaign["objective"], campaign["objective"]
            ),
            "spend": totals["spend"],
            "conversations": totals["conversations"],
            "cost_per_conversation": _ratio(
                totals["spend"], totals["conversations"]
            ),
            "impressions": totals["impressions"],
            "reach": totals["reach"],
            "link_clicks": totals["link_clicks"],
            "ctr": _ratio(totals["link_clicks"], totals["impressions"], 100),
            "cpm": _ratio(totals["spend"], totals["impressions"], 1000),
            "kpi": build_kpi(kpi_type, target, totals, references),
            "extra": compute_columns(totals, columns),
        })

    return {
        "campaigns": rows,
        "average_ctr": _ratio(link_clicks, impressions, 100),
        "average_cpm": _ratio(spend, impressions, 1000),
    }
