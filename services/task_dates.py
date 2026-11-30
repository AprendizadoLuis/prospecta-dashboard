"""
Datas planejada x realizada das tarefas e etapas, e o "Em breve".

Regras sem banco, usadas pela lista, pelo Kanban, pela tela da tarefa
e pela dashboard de sprint:

  no prazo   a data realizada é no mesmo dia ou antes da planejada,
             no horário de Brasília (a hora não conta)
  atraso     dias corridos entre a planejada e a realizada (ou hoje,
             para o que continua aberto)

Situação da entrega de uma tarefa (delivery_state):
  on_time    finalizada no prazo
  late       finalizada depois da data planejada
  overdue    aberta, e a data planejada já passou
  on_track   aberta, dentro da data planejada
  None       sem data planejada, ou cancelada
"""

from datetime import date, datetime

DELIVERY_LABELS = {
    "on_time": "Entregue no prazo",
    "late": "Entregue com atraso",
    "overdue": "Atrasada (planejado)",
    "on_track": "Dentro do planejado",
}


def as_date(value):
    """date de um date, datetime ou texto 'AAAA-MM-DD...'; None se não der."""
    if value is None or value == "":
        return None

    if isinstance(value, datetime):
        return value.date()

    if isinstance(value, date):
        return value

    try:
        return date.fromisoformat(str(value)[:10])
    except ValueError:
        return None


def late_days(planned, actual):
    """Dias de atraso de `actual` sobre `planned` (0 quando no prazo)."""
    planned, actual = as_date(planned), as_date(actual)

    if not planned or not actual:
        return 0

    return max((actual - planned).days, 0)


def delivery_state(planned, completed_on, status, today):
    """Situação da entrega (ver o topo do módulo)."""
    planned = as_date(planned)

    if not planned or status in ("cancelled", "not_done"):
        return None

    if status == "completed":
        done = as_date(completed_on)

        if not done:
            return None

        return "on_time" if done <= planned else "late"

    return "overdue" if as_date(today) > planned else "on_track"


def delivery_text(state, planned, completed_on, today):
    """Texto curto: 'No prazo', '3 dias de atraso'..."""
    if state == "on_time":
        return "No prazo"

    if state in ("late", "overdue"):
        days = late_days(planned, completed_on if state == "late" else today)
        return f"{days} dia{'s' if days != 1 else ''} de atraso"

    if state == "on_track":
        return "Dentro do planejado"

    return ""


def upcoming_by_person(stages, current_stage_id):
    """
    "Em breve": para cada pessoa com uma etapa futura (ainda não
    concluída, depois da atual) que não está com a etapa atual, a
    primeira dessas etapas e quando ela deve chegar (o prazo atual da
    etapa logo antes dela).

    `stages` na ordem do board, como vêm do banco (ids e datas podem
    ser texto). Retorna {id da pessoa: {"stage", "arrival", "current"}}.
    """
    stages = list(stages or [])
    ids = [str(stage.get("id")) for stage in stages]

    if not current_stage_id or str(current_stage_id) not in ids:
        return {}

    index = ids.index(str(current_stage_id))
    current = stages[index]

    if current.get("kind") == "final":
        return {}

    owner = str(current.get("responsible_id") or "")
    result = {}

    for position in range(index + 1, len(stages)):
        stage = stages[position]
        person = str(stage.get("responsible_id") or "")

        if (
            not person
            or stage.get("kind") == "final"
            or stage.get("completed_at")
            or person == owner
            or person in result
        ):
            continue

        previous = stages[position - 1]

        result[person] = {
            "stage": stage.get("name"),
            "arrival": as_date(previous.get("due_date")),
            "current": current.get("name"),
        }

    return result


def stage_on_time(stage):
    """True/False para etapa concluída com data planejada; None nos demais."""
    planned = as_date(stage.get("planned_date"))
    done = as_date(stage.get("completed_at"))

    if not planned or not done:
        return None

    return done <= planned
