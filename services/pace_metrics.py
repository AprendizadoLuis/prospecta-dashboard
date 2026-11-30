"""
Pace de investimento: quanto cada cliente deveria ter gastado até agora.

Só cálculo, sem banco (o banco fica em services/pace_service.py).

Regras combinadas com a operação:
  - Orçamento mensal fixo por plataforma (Meta e Google), em reais.
  - A meta de cada dia é o orçamento dividido pelos dias do mês daquele
    dia (pace linear por dia corrido).
  - O dia de hoje não entra: as plataformas fecham o gasto no dia
    seguinte, então o cálculo vai até ontem.
  - Semanas de segunda a domingo. Na tabela elas são cortadas nos
    limites do mês; o alerta de segunda avalia a semana inteira.
  - Faixas em reais, definidas nas Configurações: diferença até
    `warning` está no pace, até `critical` está em atenção e acima
    disso está crítica. Vale para mais e para menos.
  - O mês usa as mesmas faixas multiplicadas pelos dias decorridos / 7,
    porque a diferença acumulada cresce ao longo do mês.
  - Cada plataforma é avaliada sozinha. O total do cliente é só leitura.
"""

import calendar
import re
from datetime import date, timedelta

PLATFORMS = {
    "meta": "Meta Ads",
    "google": "Google Ads",
}

DEFAULT_THRESHOLDS = {"warning": 100, "critical": 300}

# Ordem na tabela: o que precisa de ação primeiro.
_RANK = {
    "critical": 0,
    "warning": 1,
    "unbudgeted": 2,
    "incomplete": 3,
    "pending": 4,
    "ok": 5,
}

# Diferença menor que meio centavo é zero.
_EPSILON = 0.005


# ============================================================
# DATAS
# ============================================================

def days_in_month(day):
    return calendar.monthrange(day.year, day.month)[1]


def month_start(day):
    return day.replace(day=1)


def month_end(day):
    return day.replace(day=days_in_month(day))


def previous_month(day):
    return month_start(month_start(day) - timedelta(days=1))


def month_weeks(start):
    """
    Semanas de segunda a domingo do mês de `start`, cortadas no mês.
    [(início, fim), ...] com as datas inclusivas.
    """
    first = month_start(start)
    last = month_end(start)
    weeks = []
    cursor = first

    while cursor <= last:
        sunday = cursor + timedelta(days=6 - cursor.weekday())
        end = min(sunday, last)
        weeks.append((cursor, end))
        cursor = end + timedelta(days=1)

    return weeks


def last_closed_week(today):
    """A semana (segunda a domingo) que terminou antes da semana de hoje."""
    monday = today - timedelta(days=today.weekday() + 7)

    return monday, monday + timedelta(days=6)


def _days(since, until):
    day = since

    while day <= until:
        yield day
        day += timedelta(days=1)


# ============================================================
# CONTAS
# ============================================================

def expected_between(budget, since, until):
    """Soma das metas diárias de since a until (inclusive)."""
    if not budget or since > until:
        return 0.0

    return sum(budget / days_in_month(day) for day in _days(since, until))


def spend_between(daily, since, until):
    """daily: {date: gasto}. Soma do gasto de since a until (inclusive)."""
    if since > until:
        return 0.0

    return sum(
        value for day, value in daily.items() if since <= day <= until
    )


def classify(diff, warning, critical):
    """
    Status de uma diferença (gasto - esperado), em reais.

    Retorna {"level": "ok" | "warning" | "critical",
             "direction": "over" | "under" | None}.
    """
    size = abs(diff)

    if size > critical:
        level = "critical"
    elif size > warning:
        level = "warning"
    else:
        level = "ok"

    direction = None

    if level != "ok":
        direction = "over" if diff > 0 else "under"

    return {"level": level, "direction": direction}


def status_label(status):
    """Texto curto do status, para a tabela e os leitores de tela."""
    level = status["level"]

    if level in ("warning", "critical"):
        side = "acima" if status["direction"] == "over" else "abaixo"
        name = "Crítico" if level == "critical" else "Atenção"

        return f"{name} · {side}"

    return {
        "ok": "No pace",
        "incomplete": "Dados incompletos",
        "unbudgeted": "Sem orçamento",
        "pending": "Aguardando",
    }[level]


def _status(level, direction=None):
    status = {"level": level, "direction": direction}
    status["label"] = status_label(status)

    return status


def _classified(diff, warning, critical):
    status = classify(diff, warning, critical)
    status["label"] = status_label(status)

    return status


# ============================================================
# TABELA
# ============================================================

def build_platform(platform, budget, daily, start, reference_day,
                   thresholds, incomplete=None, notes=()):
    """
    Linha de uma plataforma de um cliente no mês de `start`.

    budget: orçamento mensal (0 ou None = sem orçamento).
    daily: {date: gasto} somando todas as contas da plataforma.
    reference_day: último dia que conta (ontem, ou o fim do mês já
        fechado). Dias depois dele são o futuro.
    incomplete: motivo, quando os dados da plataforma não são
        confiáveis (conta com erro, desconectada, não sincronizada).

    Retorna None quando não há orçamento nem gasto no mês: a plataforma
    não aparece.
    """
    budget = float(budget or 0)
    first = month_start(start)
    last = month_end(start)
    upto = min(reference_day, last)
    elapsed = (upto - first).days + 1 if upto >= first else 0

    spend = spend_between(daily, first, upto)

    if not budget and spend <= 0:
        return None

    warning = thresholds["warning"]
    critical = thresholds["critical"]

    weeks = []

    for week_start, week_end in month_weeks(first):
        if week_start > upto:
            weeks.append({
                "start": week_start,
                "end": week_end,
                "state": "future",
                "expected": expected_between(budget, week_start, week_end),
                "spend": None,
                "diff": None,
                "status": None,
            })
            continue

        until = min(week_end, upto)
        week_expected = expected_between(budget, week_start, until)
        week_spend = spend_between(daily, week_start, until)
        week_diff = week_spend - week_expected

        if incomplete:
            week_status = _status("incomplete")
        elif not budget:
            week_status = _status("unbudgeted")
        else:
            week_status = _classified(week_diff, warning, critical)

        weeks.append({
            "start": week_start,
            "end": week_end,
            "state": "closed" if week_end <= upto else "in_progress",
            "expected": week_expected,
            "spend": week_spend,
            "diff": week_diff,
            "status": week_status,
        })

    expected = expected_between(budget, first, upto)
    diff = spend - expected

    if incomplete:
        status = _status("incomplete")
    elif not budget:
        status = _status("unbudgeted")
    elif elapsed == 0:
        status = _status("pending")
    else:
        scale = elapsed / 7
        status = _classified(diff, warning * scale, critical * scale)

    return {
        "platform": platform,
        "label": PLATFORMS[platform],
        "budget": budget,
        "expected": expected,
        "spend": spend,
        "diff": diff,
        "status": status,
        "weeks": weeks,
        "incomplete": incomplete,
        "notes": list(notes),
        "elapsed_days": elapsed,
    }


def build_total(rows):
    """Linha Total do cliente: soma das plataformas, sem status."""
    rows = [row for row in rows if row]

    if not rows:
        return None

    weeks = []

    for index, week in enumerate(rows[0]["weeks"]):
        spends = [
            row["weeks"][index]["spend"] for row in rows
            if row["weeks"][index]["spend"] is not None
        ]
        expected = sum(row["weeks"][index]["expected"] for row in rows)
        spend = sum(spends) if spends else None

        weeks.append({
            "start": week["start"],
            "end": week["end"],
            "state": week["state"],
            "expected": expected,
            "spend": spend,
            "diff": spend - expected if spend is not None else None,
            "status": None,
        })

    return {
        "budget": sum(row["budget"] for row in rows),
        "expected": sum(row["expected"] for row in rows),
        "spend": sum(row["spend"] for row in rows),
        "diff": sum(row["diff"] for row in rows),
        "weeks": weeks,
    }


def severity(rows):
    """Posição do cliente na tabela: a plataforma em pior situação."""
    ranks = [_RANK[row["status"]["level"]] for row in rows if row]

    return min(ranks) if ranks else _RANK["ok"]


def summarize(clients):
    """Cards do topo: totais e quantas plataformas há em cada status."""
    counts = {level: 0 for level in _RANK}
    budget = expected = spend = 0.0

    for client in clients:
        for row in client["platforms"]:
            counts[row["status"]["level"]] += 1
            budget += row["budget"]
            expected += row["expected"]
            spend += row["spend"]

    return {
        "budget": budget,
        "expected": expected,
        "spend": spend,
        "diff": spend - expected,
        "counts": counts,
        "off_pace": counts["warning"] + counts["critical"],
    }


# ============================================================
# ALERTA DE SEGUNDA-FEIRA
# ============================================================

def build_alert(budget, daily, today, thresholds):
    """
    Alerta da última semana fechada (segunda a domingo) de uma
    plataforma, ou None se ela ficou no pace.

    A semana é avaliada inteira, mesmo quando atravessa a virada do mês:
    cada dia tem a meta do próprio mês. O "acumulado do mês" é o do mês
    em que a semana termina, até o domingo.

    Retorna {"kind", "level", "week_start", "week_end", "expected",
             "spend", "diff", "month_expected", "month_spend",
             "month_diff"}.
    """
    budget = float(budget or 0)
    week_start, week_end = last_closed_week(today)
    spend = spend_between(daily, week_start, week_end)

    first = month_start(week_end)
    month_spend = spend_between(daily, first, week_end)

    alert = {
        "week_start": week_start,
        "week_end": week_end,
        "spend": spend,
        "month_spend": month_spend,
    }

    if not budget:
        if spend <= 0:
            return None

        return {
            **alert,
            "kind": "pace_unbudgeted",
            "level": "warning",
            "expected": 0.0,
            "diff": spend,
            "month_expected": 0.0,
            "month_diff": month_spend,
        }

    expected = expected_between(budget, week_start, week_end)
    diff = spend - expected
    status = classify(diff, thresholds["warning"], thresholds["critical"])

    if status["level"] == "ok":
        return None

    month_expected = expected_between(budget, first, week_end)

    return {
        **alert,
        "kind": "pace_over" if status["direction"] == "over" else "pace_under",
        "level": status["level"],
        "expected": expected,
        "diff": diff,
        "month_expected": month_expected,
        "month_diff": month_spend - month_expected,
    }


# ============================================================
# TEXTO
# ============================================================

def format_brl(value):
    """1234.5 -> 'R$ 1.234,50'"""
    text = f"{abs(float(value or 0)):,.2f}"
    text = text.replace(",", "_").replace(".", ",").replace("_", ".")

    return f"-R$ {text}" if value and value < -_EPSILON else f"R$ {text}"


def format_diff(value):
    """Diferença com sinal: '+R$ 120,00', '-R$ 80,00' ou 'R$ 0,00'."""
    if value is None:
        return "–"

    if abs(value) < _EPSILON:
        return "R$ 0,00"

    return ("+" if value > 0 else "") + format_brl(value)


def alert_texts(alert, platform_label):
    """(título, detalhe) da notificação de pace."""
    period = (
        f"Semana de {alert['week_start']:%d/%m} a {alert['week_end']:%d/%m}"
    )
    spend = format_brl(alert["spend"])

    if alert["kind"] == "pace_unbudgeted":
        return (
            f"{platform_label}: {spend} gastos sem orçamento",
            f"{period}: o cliente não tem investimento mensal no "
            f"{platform_label} cadastrado. Cadastre o orçamento ou confira "
            "se há campanhas ligadas por engano.",
        )

    side = "acima" if alert["diff"] > 0 else "abaixo"

    month_diff = alert["month_diff"]

    if abs(month_diff) < _EPSILON:
        month = "No mês: dentro do esperado."
    else:
        month_side = "acima" if month_diff > 0 else "abaixo"
        month = (
            f"No mês: {format_brl(abs(month_diff))} {month_side} do "
            f"esperado ({format_brl(alert['month_spend'])} de "
            f"{format_brl(alert['month_expected'])} até "
            f"{alert['week_end']:%d/%m})."
        )

    return (
        f"{platform_label} {format_brl(abs(alert['diff']))} {side} do pace",
        f"{period}: gastou {spend} de {format_brl(alert['expected'])} "
        f"esperados. {month}",
    )


# ============================================================
# FORMULÁRIO DO CLIENTE
# ============================================================

def parse_monthly_budget(value):
    """
    Orçamento mensal digitado no cadastro do cliente. Aceita "1500",
    "1.500", "1.500,00", "1500,50", "1500.50" e "R$ 1.500".

    Vazio ou zero = não investe na plataforma (None). Valor inválido =
    "invalid", para a validação avisar em vez de gravar outro número.
    """
    text = str(value or "").strip().replace("R$", "").replace(" ", "")

    if not text:
        return None

    # "1.500,00": ponto separa milhar e vírgula separa centavos.
    if "," in text:
        text = text.replace(".", "").replace(",", ".")

    # "1.500" ou "12.000.000": só pontos de milhar.
    elif re.fullmatch(r"\d{1,3}(\.\d{3})+", text):
        text = text.replace(".", "")

    try:
        budget = round(float(text), 2)
    except ValueError:
        return "invalid"

    if not 0 <= budget < 100_000_000:
        return "invalid"

    return budget or None


def budget_input_value(value):
    """Valor do campo no formulário: 1500.0 -> '1500,00'."""
    if value in (None, "", "invalid"):
        return ""

    return f"{float(value):.2f}".replace(".", ",")


def current_reference_day(today):
    """Ontem: o último dia com gasto fechado nas plataformas."""
    return today - timedelta(days=1)


def is_valid_month(text):
    """'2026-11' -> date(2026, 11, 1), ou None."""
    match = re.fullmatch(r"(\d{4})-(\d{2})", str(text or ""))

    if not match:
        return None

    year, month = int(match.group(1)), int(match.group(2))

    if not 1 <= month <= 12 or not 2000 <= year <= 2100:
        return None

    return date(year, month, 1)
