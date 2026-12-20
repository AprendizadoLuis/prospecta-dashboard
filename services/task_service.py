"""
Serviço de Tarefas.

Concentra as regras de tarefa (status, tipos, validação, fuso) e o
acesso ao banco. Toda alteração de status, responsável ou prazo passa
por aqui para que o histórico (task_events) e os timestamps
(started_at, completed_at) sejam gravados sempre da mesma forma.
"""

import re
import time
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from uuid import UUID
from zoneinfo import ZoneInfo

from psycopg.rows import dict_row

from services.auth_service import get_db_connection
from services.product_service import product_tone
from services.task_timer_service import (
    RUNNING_USERS_SQL,
    TRACKED_SECONDS_SQL,
    serialize as timer_fields,
)
from services.task_dates import (
    DELIVERY_LABELS,
    as_date,
    delivery_state,
    delivery_text,
    stage_path,
    upcoming_by_person,
)
from services.subtask_service import (
    SUBTASKS_JSON_SQL,
    serialize_subtasks,
    subtask_counts,
)


APP_TZ = ZoneInfo("America/Sao_Paulo")


# ============================================================
# DOMÍNIO
# ============================================================

# 'pending' é o código interno de "A fazer".
TASK_STATUSES = {
    "pending": "A fazer",
    "in_progress": "Em andamento",
    "waiting_client": "Aguardando cliente",
    "in_review": "Em revisão",
    "awaiting_approval": "Aguardando aprovação",
    "completed": "Concluída",
}

# Status que existem no banco, mas não podem ser escolhidos na tela.
TASK_STATUS_LABELS = {
    **TASK_STATUSES,
    "cancelled": "Cancelada",
    "not_done": "Não realizada",
}

# Ticket #13: ocorrência de recorrente que não foi feita. Fica registrada
# (não some, não conta como concluída nem como aberta) e a recorrência
# segue gerando as próximas. Só existe em tarefa recorrente.
NOT_DONE = "not_done"

# Tarefas com trabalho a fazer: contam na carga e alertam o prazo.
OPEN_STATUSES = (
    "pending",
    "in_progress",
    "waiting_client",
    "in_review",
)

# A parte do responsável acabou, mas a tarefa só é concluída de fato
# quando o aprovador aprova. Não conta na carga nem alerta atraso; na
# lista continua entre as ativas.
AWAITING_APPROVAL = "awaiting_approval"

TASK_TYPES = {
    "campaign": "Campanha",
    "creative": "Criativo",
    "design": "Design",
    "optimization": "Otimização",
    "report": "Relatório",
    "onboarding": "Onboarding",
    "meeting": "Reunião",
    "support": "Suporte",
    "other": "Outro",
}

TASK_PRIORITIES = {
    "low": "Baixa",
    "medium": "Média",
    "high": "Alta",
    "urgent": "Urgente",
}

# Planejamento semanal. Tarefa antiga fica sem valor (None): "Não informado".
TASK_PLANNING = {
    "planned": "Planejada",
    "unplanned": "Surgiu na semana",
}

# Por que a tarefa surgiu fora do planejamento.
UNPLANNED_REASONS = {
    "client_request": "Pedido do cliente",
    "adjustment_request": "Solicitação de ajuste",
    "account_issue": "Problema na conta ou campanha",
    "internal": "Demanda interna",
    "missed_in_planning": "Ficou de fora do planejamento",
    "other": "Outro motivo",
}

MAX_UNPLANNED_NOTE_LENGTH = 500

# Impedimento: o que está segurando a tarefa. Sem motivo = sem impedimento.
BLOCK_REASONS = {
    "client": "Cliente",
    "payment": "Pagamento",
    "software": "Software/ferramenta",
    "knowledge": "Conhecimento",
    "access": "Acesso/senha",
    "other": "Outro",
}

MAX_BLOCK_NOTE_LENGTH = 300

MAX_TITLE_LENGTH = 255

ESTIMATE_SHORTCUTS = ("0.5", "1", "2", "4", "8")

MAX_ESTIMATED_HOURS = Decimal("999")


# ============================================================
# CONVERSÕES
# ============================================================

def parse_due_date(value):
    """
    Converte o valor do <input type="datetime-local"> em um datetime
    com fuso. O horário digitado é sempre o de Brasília.
    """
    if not value:
        return None

    try:
        parsed = datetime.fromisoformat(value)
    except (ValueError, TypeError):
        return None

    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=APP_TZ)

    return parsed.astimezone(APP_TZ)


def parse_estimated_hours(value):
    """Aceita '0,5' e '0.5'. Retorna None quando o valor não é válido."""
    if value is None:
        return None

    text = str(value).strip().replace(",", ".")

    if not text:
        return None

    try:
        hours = Decimal(text)
    except InvalidOperation:
        return None

    if not hours.is_finite():
        return None

    if hours <= 0 or hours > MAX_ESTIMATED_HOURS:
        return None

    return hours.quantize(Decimal("0.01"))


def format_hours(hours):
    """2 -> '2 h' | 0.5 -> '0,5 h' | None -> ''"""
    if hours is None:
        return ""

    text = f"{Decimal(hours).normalize():f}".replace(".", ",")

    return f"{text} h"


def to_local(value):
    if not value:
        return None

    return value.astimezone(APP_TZ)


def plural(count, singular, plural_form):
    return f"{count} {singular if count == 1 else plural_form}"


def describe_due(due_date, now):
    """
    Prazo em texto relativo, sempre no fuso de Brasília.

    Retorna (texto, tom), com tom em: overdue, today, soon, later, none.
    """
    if not due_date:
        return "Sem prazo", "none"

    due_local = due_date.astimezone(APP_TZ)
    now_local = now.astimezone(APP_TZ)
    days = (due_local.date() - now_local.date()).days

    if due_local < now_local:
        if days == 0:
            return "atrasada desde hoje", "overdue"

        return f"atrasada há {plural(-days, 'dia', 'dias')}", "overdue"

    if days == 0:
        return "vence hoje", "today"

    if days == 1:
        return "vence amanhã", "soon"

    return f"vence em {days} dias", "soon" if days <= 3 else "later"


def is_uuid(value):
    try:
        UUID(str(value))
    except (ValueError, TypeError):
        return False

    return True


# ============================================================
# VALIDAÇÃO
# ============================================================

def clean_planning(data):
    """
    Planejamento como vai para o banco: motivo e observação só existem
    para tarefa que surgiu na semana.
    """
    planning = data.get("planning") or None
    unplanned = planning == "unplanned"

    return {
        **data,
        "planning": planning,
        "unplanned_reason": (
            (data.get("unplanned_reason") or None) if unplanned else None
        ),
        "unplanned_note": (
            (data.get("unplanned_note") or None) if unplanned else None
        ),
    }


def validate_planning(data, required=True):
    """
    Retorna a mensagem de erro ou None. `required=False` deixa uma tarefa
    antiga, criada antes desta opção, continuar sem planejamento.
    """
    planning = data.get("planning")

    if not planning:
        if required:
            return (
                "Informe se a tarefa foi planejada para a semana "
                "ou surgiu durante a semana."
            )

        return None

    if planning not in TASK_PLANNING:
        return "Planejamento inválido."

    if planning != "unplanned":
        return None

    reason = data.get("unplanned_reason")

    if reason not in UNPLANNED_REASONS:
        return "Informe por que a tarefa surgiu fora do planejamento."

    note = data.get("unplanned_note") or ""

    if reason == "other" and not note:
        return "Descreva por que a tarefa surgiu fora do planejamento."

    if len(note) > MAX_UNPLANNED_NOTE_LENGTH:
        return (
            "A observação do planejamento aceita até "
            f"{MAX_UNPLANNED_NOTE_LENGTH} caracteres."
        )

    return None


def validate_task_data(data, planning_required=True):
    """Retorna a mensagem de erro ou None quando os dados são válidos."""
    title_error = validate_title(data.get("title"))

    if title_error:
        return title_error

    if not is_uuid(data.get("client_id")):
        return "Selecione um cliente."

    if not is_uuid(data.get("assigned_to")):
        return "Selecione um responsável."

    if not all(is_uuid(user_id) for user_id in assignee_ids(data)):
        return "Responsável inválido."

    if data.get("task_type") not in TASK_TYPES:
        return "Selecione o tipo da tarefa."

    if data.get("priority") not in TASK_PRIORITIES:
        return "Prioridade inválida."

    if data.get("status") not in TASK_STATUSES:
        return "Status de tarefa inválido."

    if not data.get("due_date"):
        return "Informe o prazo da tarefa."

    if not data.get("estimated_hours"):
        return "Informe a estimativa de horas (maior que zero)."

    drive_error = validate_drive_url(data)
    if drive_error:
        return drive_error

    return (
        validate_planning(data, required=planning_required)
        or validate_block(data)
    )


# Tipos de tarefa que pedem a pasta do Drive onde o arquivo vai ficar.
DRIVE_REQUIRED_TYPES = ("creative",)


def clean_drive_url(value):
    text = (value or "").strip()
    return text or None


def validate_drive_url(data):
    """Criativo: link obrigatório de uma pasta do Google Drive."""
    url = data.get("drive_url")

    if url and not re.match(r"^https?://", url, re.IGNORECASE):
        return "O link da pasta do Drive precisa começar com https://."

    if data.get("task_type") in DRIVE_REQUIRED_TYPES:
        if not url:
            return (
                "Tarefa de criativo: cole o link da pasta do Google Drive "
                "onde o criativo vai ficar."
            )
        if "drive.google.com" not in url.lower():
            return "Use o link de uma pasta do Google Drive (drive.google.com)."

    return None


def validate_title(title):
    if not title:
        return "Informe o título da tarefa."

    if len(title) > MAX_TITLE_LENGTH:
        return f"O título aceita até {MAX_TITLE_LENGTH} caracteres."

    return None


def clean_block(data):
    """Impedimento como vai para o banco: sem motivo, sem observação."""
    reason = data.get("blocked_reason") or None
    note = (data.get("blocked_note") or "").strip() or None

    return {
        **data,
        "blocked_reason": reason,
        "blocked_note": note if reason else None,
    }


def validate_block(data):
    """Retorna a mensagem de erro ou None. Recebe o retorno de clean_block."""
    reason = data.get("blocked_reason")

    if not reason:
        return None

    if reason not in BLOCK_REASONS:
        return "Motivo do impedimento inválido."

    note = data.get("blocked_note") or ""

    if reason == "other" and not note:
        return "Descreva o impedimento."

    if len(note) > MAX_BLOCK_NOTE_LENGTH:
        return (
            f"A observação do impedimento aceita até {MAX_BLOCK_NOTE_LENGTH} "
            "caracteres."
        )

    return None


# ============================================================
# PESSOAS DA TAREFA
# ============================================================

def clean_assignees(ids, preferred=None):
    """
    Pessoas da tarefa como vão para o banco: (principal, [todas]).

    Sem repetição e na ordem escolhida, com a principal primeiro. A
    principal (tasks.assigned_to) é `preferred` se ela continua na
    lista; senão, a primeira escolhida.
    """
    unique = []

    for user_id in ids or []:
        user_id = str(user_id).strip()

        if user_id and user_id not in unique:
            unique.append(user_id)

    if not unique:
        return None, []

    principal = (
        str(preferred) if preferred and str(preferred) in unique else unique[0]
    )

    return principal, [principal] + [i for i in unique if i != principal]


def assignee_ids(task):
    """Ids das pessoas da tarefa (vale para a tarefa lida ou para o form)."""
    if task.get("assignee_ids"):
        return [str(i) for i in task["assignee_ids"]]

    return [str(task["assigned_to"])] if task.get("assigned_to") else []


def _replace_assignees(cur, task_id, ids):
    """Grava a lista completa de pessoas (o gatilho do banco já pôs a principal)."""
    cur.execute("DELETE FROM task_assignees WHERE task_id = %s", (task_id,))

    for user_id in ids:
        cur.execute(
            """
            INSERT INTO task_assignees (task_id, user_id)
            VALUES (%s, %s)
            ON CONFLICT DO NOTHING
            """,
            (task_id, user_id),
        )


# ============================================================
# APROVAÇÃO
# ============================================================

def clean_approval(data, default_approver_id=None):
    """
    Aprovação como vai para o banco. Sem aprovador escolhido, vale o
    aprovador padrão das Configurações.
    """
    if not data.get("requires_approval"):
        return {**data, "requires_approval": False, "approver_id": None}

    return {
        **data,
        "requires_approval": True,
        "approver_id": data.get("approver_id") or default_approver_id,
    }


def validate_approval(data):
    """Retorna a mensagem de erro ou None. Recebe o retorno de clean_approval."""
    if not data.get("requires_approval"):
        return None

    if not is_uuid(data.get("approver_id")):
        return (
            "Escolha quem aprova a tarefa ou defina o aprovador padrão "
            "em Configurações."
        )

    if str(data["approver_id"]) in assignee_ids(data):
        return (
            "O aprovador precisa ser outra pessoa, não um dos responsáveis "
            "pela tarefa."
        )

    return None


def can_approve(task, user_id):
    """
    Somente o aprovador escolhido na tarefa aprova. Nem o admin conclui
    no lugar dele: se o aprovador mudar, troca-se o aprovador da tarefa.
    """
    return bool(task.get("approver_id")) and task["approver_id"] == str(user_id)


def resolve_status(task, requested, user_id):
    """
    Status que a tarefa assume quando alguém pede `requested`.
    Retorna (status, erro).

    Em tarefa que precisa de aprovação, "Concluída" pedido por qualquer
    pessoa que não seja o aprovador vira "Aguardando aprovação". Só o
    aprovador conclui.
    """
    if requested == AWAITING_APPROVAL and not task.get("requires_approval"):
        return None, "Esta tarefa não precisa de aprovação."

    if (
        requested == "completed"
        and task.get("requires_approval")
        and task.get("status") != "completed"
        and not can_approve(task, user_id)
    ):
        return AWAITING_APPROVAL, None

    return requested, None


def _status_notifications(cur, task, old_status, new_status, actor_id,
                          old_approver_id=None):
    """
    Avisos da caixa de notificações quando o status muda. `task` já tem
    os dados novos (responsável e aprovador).
    """
    # Import aqui dentro: inbox_service importa este módulo.
    from services.inbox_service import mark_task_read, notify

    approver_changed = (
        old_approver_id is not None
        and old_approver_id != task.get("approver_id")
    )

    if old_status == AWAITING_APPROVAL and (
        new_status != AWAITING_APPROVAL or approver_changed
    ):
        # Pedido respondido, retirado ou passado a outra pessoa: sai da
        # lista de quem aprovava.
        mark_task_read(cur, task["id"], "approval_requested")

        if new_status == "completed":
            for user_id in assignee_ids(task):
                notify(cur, user_id, actor_id, "task_approved", task["id"])

    if new_status == AWAITING_APPROVAL and task.get("approver_id") and (
        old_status != AWAITING_APPROVAL or approver_changed
    ):
        notify(
            cur, task["approver_id"], actor_id, "approval_requested", task["id"]
        )

    # Sem aprovação, concluir já encerra: quem criou fica sabendo
    # (notify não avisa a pessoa do que ela mesma fez).
    if (
        new_status == "completed"
        and old_status not in ("completed", AWAITING_APPROVAL)
        and not task.get("requires_approval")
    ):
        notify(cur, task.get("created_by"), actor_id, "task_completed", task["id"])

    if new_status == "completed" and old_status != "completed":
        _social_task_completed(cur, task["id"], actor_id)


def _social_task_completed(cur, task_id, actor_id):
    """
    Módulo Social media: concluir a última tarefa de design/edição de uma
    peça leva a peça para a Revisão interna. Roda num savepoint e nunca
    derruba a ação principal (ex.: migration 036 ainda não aplicada).
    """
    cur.execute("SAVEPOINT social_sync")

    try:
        from services.social_planning import on_task_completed

        on_task_completed(cur.connection, task_id, actor_id)
    except Exception as exc:
        cur.execute("ROLLBACK TO SAVEPOINT social_sync")
        print(f"ERRO AO SINCRONIZAR PEÇA DO SOCIAL: {exc}")
    else:
        cur.execute("RELEASE SAVEPOINT social_sync")


# ============================================================
# HISTÓRICO
# ============================================================

def _event_value(field, value):
    if value is None:
        return None

    if field == "due_date":
        return value.astimezone(APP_TZ).isoformat(timespec="minutes")

    return str(value)


def _approver_value(task):
    """Aprovador para o histórico: None quando não precisa de aprovação."""
    if not task.get("requires_approval") or not task.get("approver_id"):
        return None

    return str(task["approver_id"])


def diff_events(old, new):
    """
    Compara a tarefa antes e depois e devolve os eventos de histórico:
    [(event_type, old_value, new_value), ...]

    Entram no histórico título, status, responsável, prazo, aprovador
    e impedimento.
    """
    events = []

    if old.get("title") and new.get("title") and old["title"] != new["title"]:
        events.append(("title", old["title"], new["title"]))

    for field in ("status", "assigned_to", "due_date"):
        if field == "assigned_to":
            # Responsáveis: a lista inteira, separada por vírgula.
            before = ",".join(sorted(assignee_ids(old))) or None
            after = ",".join(sorted(assignee_ids(new))) or None
        else:
            before = _event_value(field, old.get(field))
            after = _event_value(field, new.get(field))

        if before != after:
            events.append((field, before, after))

    before = _approver_value(old)
    after = _approver_value(new)

    if before != after:
        events.append(("approver", before, after))

    before = _block_value(old)
    after = _block_value(new)

    if before != after:
        events.append(("blocked", before, after))

    # Ticket #8: os demais campos da tarefa também entram no histórico.
    # Só compara o que veio em `new` (algumas mudanças passam só parte).
    for field, event_type in _PLAIN_EVENT_FIELDS:
        if field not in new:
            continue

        before = _plain_value(field, old.get(field))
        after = _plain_value(field, new.get(field))

        if before != after:
            events.append((event_type, before, after))

    if "description" in new and (
        (old.get("description") or "").strip()
        != (new.get("description") or "").strip()
    ):
        events.append(("description", None, None))

    return events


# (campo da tarefa, tipo do registro no histórico)
_PLAIN_EVENT_FIELDS = (
    ("priority", "priority"),
    ("client_id", "client"),
    ("product_id", "product"),
    ("estimated_hours", "estimated_hours"),
    ("task_type", "task_type"),
    ("planning", "planning"),
)


def _plain_value(field, value):
    if value in (None, ""):
        return None

    if field == "estimated_hours":
        try:
            return f"{Decimal(str(value)).normalize():f}"
        except (InvalidOperation, ValueError):
            return str(value)

    return str(value)


def _block_value(task):
    """Impedimento para o histórico: "motivo|observação", ou None."""
    if not task.get("blocked_reason"):
        return None

    return f"{task['blocked_reason']}|{task.get('blocked_note') or ''}"


def _insert_events(cur, task_id, actor_id, events):
    for event_type, old_value, new_value in events:
        cur.execute(
            """
            INSERT INTO task_events (
                task_id, actor_id, event_type, old_value, new_value
            )
            VALUES (%s, %s, %s, %s, %s)
            """,
            (task_id, actor_id, event_type, old_value, new_value),
        )


# Regras dos timestamps que alimentam as métricas:
#   started_at   -> primeira vez que a tarefa entrou em andamento
#   completed_at -> preenchido enquanto a tarefa estiver concluída
#   archived_at  -> some quando a tarefa é reaberta: ela volta para a
#                   lista e só é arquivada de novo 7 dias depois de uma
#                   nova conclusão
#
# O cast ::varchar mantém o parâmetro com o mesmo tipo da coluna status;
# sem ele o Postgres recusa a query (tipos inconsistentes).
_STATUS_TIMESTAMPS_SQL = """
    started_at = CASE
        WHEN %(status)s::varchar = 'in_progress'
            THEN COALESCE(started_at, now())
        ELSE started_at
    END,
    completed_at = CASE
        WHEN %(status)s::varchar = 'completed'
            THEN COALESCE(completed_at, now())
        ELSE NULL
    END,
    not_done_at = CASE
        WHEN %(status)s::varchar = 'not_done'
            THEN COALESCE(not_done_at, now())
        ELSE NULL
    END,
    archived_at = CASE
        WHEN %(status)s::varchar IN ('completed', 'not_done')
            THEN archived_at
        ELSE NULL
    END
"""


# Impedimento: quando e quem marcou mudam só ao marcar ou trocar o
# motivo; sem motivo, tudo volta a vazio.
_BLOCK_SQL = """
    blocked_at = CASE
        WHEN %(blocked_reason)s::varchar IS NULL THEN NULL
        WHEN blocked_reason IS DISTINCT FROM %(blocked_reason)s::varchar
            OR blocked_at IS NULL THEN now()
        ELSE blocked_at
    END,
    blocked_by = CASE
        WHEN %(blocked_reason)s::varchar IS NULL THEN NULL
        WHEN blocked_reason IS DISTINCT FROM %(blocked_reason)s::varchar
            OR blocked_by IS NULL THEN %(actor_id)s::uuid
        ELSE blocked_by
    END,
    blocked_reason = %(blocked_reason)s::varchar,
    blocked_note = %(blocked_note)s
"""


# ============================================================
# LEITURA
# ============================================================

_TASK_SELECT = """
    SELECT
        t.id,
        t.client_id,
        c.name AS client_name,
        c.avatar_url AS client_avatar_url,
        c.responsible_user_id,
        responsible.name AS responsible_name,
        t.created_by,
        creator.name AS created_by_name,
        creator.avatar_url AS created_by_avatar_url,
        t.assigned_to,
        assignee.name AS assigned_to_name,
        assignee.avatar_url AS assigned_to_avatar_url,
        (
            SELECT COALESCE(
                json_agg(
                    json_build_object(
                        'id', au.id,
                        'name', au.name,
                        'avatar_url', au.avatar_url
                    )
                    ORDER BY (au.id = t.assigned_to) DESC, au.name
                ),
                '[]'::json
            )
            FROM task_assignees ta
            JOIN users au ON au.id = ta.user_id
            WHERE ta.task_id = t.id
        ) AS assignees,
        """ + SUBTASKS_JSON_SQL + """ AS subtasks,
        t.title,
        t.description,
        t.status,
        t.priority,
        t.visibility,
        t.task_type,
        t.estimated_hours,
        t.planning,
        t.unplanned_reason,
        t.unplanned_note,
        t.due_date,
        t.started_at,
        t.completed_at,
        t.archived_at,
        t.not_done_at,
        t.recurrence_id,
        t.requires_approval,
        t.approver_id,
        approver.name AS approver_name,
        t.product_id,
        t.drive_url,
        t.client_followup,
        t.renewal_count,
        t.original_due_date,
        t.blocked_reason,
        t.blocked_note,
        t.blocked_at,
        blocker.name AS blocked_by_name,
        task_product.name AS product_name,
        task_product.uses_client_manager AS product_uses_client_manager,
        account.id AS account_responsible_id,
        account.name AS account_responsible_name,
        t.created_at,
        t.updated_at,
        t.board_id,
        t.planned_due_date,
        current_stage.board_stage_id AS stage_board_stage_id,
        current_board_stage.name AS stage_name,
        current_board_stage.kind AS stage_kind,
        (
            SELECT string_agg(ts.responsible_id::text, ' ')
            FROM task_stages ts
            WHERE ts.task_id = t.id AND ts.responsible_id IS NOT NULL
        ) AS stage_people,
        t.current_stage_id,
        model_run.model_name AS model_name,
        -- Etapas na ordem do board, para o "Em breve" e as datas
        -- planejada x realizada (services/task_dates.py). A data
        -- realizada vai como dia de Brasília.
        (
            SELECT COALESCE(
                json_agg(
                    json_build_object(
                        'id', ts.id,
                        'board_stage_id', ts.board_stage_id,
                        'name', bs.name,
                        'kind', bs.kind,
                        'responsible_id', ts.responsible_id,
                        'responsible_name', su.name,
                        'responsible_avatar_url', su.avatar_url,
                        'planned_date', ts.planned_date,
                        'due_date', ts.due_date,
                        'completed_at',
                            (ts.completed_at AT TIME ZONE 'America/Sao_Paulo')::date,
                        'return_count', ts.return_count
                    )
                    ORDER BY bs.position
                ),
                '[]'::json
            )
            FROM task_stages ts
            JOIN board_stages bs ON bs.id = ts.board_stage_id
            LEFT JOIN users su ON su.id = ts.responsible_id
            WHERE ts.task_id = t.id
        ) AS stages_json,
        (
            SELECT COUNT(*)
            FROM task_events te
            WHERE te.task_id = t.id
              AND te.event_type IN ('due_date', 'stage_due')
        ) AS reschedule_count,
        (
            SELECT COUNT(*)
            FROM task_comments tc
            WHERE tc.task_id = t.id
        ) AS comment_count,
        -- Timer (services/task_timer_service.py, ticket #9).
        """ + TRACKED_SECONDS_SQL + """ AS tracked_seconds,
        """ + RUNNING_USERS_SQL + """ AS timer_running_users,
        -- Pedidos de alteração pendentes (ticket #8).
        (
            SELECT COUNT(*)
            FROM task_change_requests cr
            WHERE cr.task_id = t.id AND cr.status = 'pending'
        ) AS pending_change_count
    FROM tasks t
    LEFT JOIN task_stages current_stage ON current_stage.id = t.current_stage_id
    LEFT JOIN task_model_runs model_run ON model_run.id = t.model_run_id
    LEFT JOIN board_stages current_board_stage
        ON current_board_stage.id = current_stage.board_stage_id
    JOIN clients c ON c.id = t.client_id
    LEFT JOIN users responsible ON responsible.id = c.responsible_user_id
    JOIN users creator ON creator.id = t.created_by
    JOIN users assignee ON assignee.id = t.assigned_to
    LEFT JOIN users approver ON approver.id = t.approver_id
    LEFT JOIN products task_product ON task_product.id = t.product_id
    LEFT JOIN users blocker ON blocker.id = t.blocked_by
    LEFT JOIN client_products task_client_product
        ON task_client_product.client_id = t.client_id
       AND task_client_product.product_id = t.product_id
    -- Responsável pela conta nesta tarefa: o do produto no cliente (a
    -- Alex no social); em tráfego ou sem produto, o gestor do cliente.
    LEFT JOIN users account ON account.id = CASE
        WHEN task_product.id IS NULL OR task_product.uses_client_manager
            THEN c.responsible_user_id
        ELSE task_client_product.responsible_user_id
    END
"""


def due_alert(status, due_date, now):
    """
    Alerta de prazo de uma tarefa: ("overdue" | "today" | None, texto).

    Só tarefas abertas alertam; concluída ou cancelada nunca.
    """
    if status not in OPEN_STATUSES or not due_date:
        return None, ""

    text, tone = describe_due(due_date, now)

    if tone not in ("overdue", "today"):
        return None, ""

    return tone, text[0].upper() + text[1:]


def _serialize_assignees(row):
    """Todas as pessoas, a principal primeiro (ou só ela, se faltar a lista)."""
    people = [
        {
            "id": str(person["id"]),
            "name": person["name"],
            "avatar_url": person["avatar_url"],
        }
        for person in (row.get("assignees") or [])
    ] or [{
        "id": str(row["assigned_to"]),
        "name": row["assigned_to_name"],
        "avatar_url": row["assigned_to_avatar_url"],
    }]

    return {
        "assignees": people,
        "assignee_ids": [person["id"] for person in people],
        "assignee_names": " e ".join(person["name"] for person in people),
    }


def _serialize_task(row):
    due_date = to_local(row["due_date"])
    alert, alert_text = due_alert(
        row["status"], due_date, datetime.now(APP_TZ)
    )
    subtasks = serialize_subtasks(row.get("subtasks"))
    subtask_done, subtask_total = subtask_counts(subtasks)

    return {
        "due_alert": alert,
        "due_alert_text": alert_text,
        "id": str(row["id"]),
        "client_id": str(row["client_id"]),
        "client_name": row["client_name"],
        "client_avatar_url": row["client_avatar_url"],
        "responsible_user_id": (
            str(row["responsible_user_id"])
            if row["responsible_user_id"]
            else None
        ),
        "responsible_name": row["responsible_name"],
        "created_by": str(row["created_by"]) if row["created_by"] else None,
        "created_by_name": row["created_by_name"],
        "created_by_avatar_url": row.get("created_by_avatar_url"),
        "assigned_to": str(row["assigned_to"]),
        "assigned_to_name": row["assigned_to_name"],
        "assigned_to_avatar_url": row["assigned_to_avatar_url"],
        **_serialize_assignees(row),
        "title": row["title"],
        "description": row["description"],
        "status": row["status"],
        "status_label": TASK_STATUS_LABELS.get(row["status"], row["status"]),
        "priority": row["priority"],
        "priority_label": TASK_PRIORITIES.get(row["priority"], row["priority"]),
        "visibility": row["visibility"],
        "task_type": row["task_type"],
        "task_type_label": TASK_TYPES.get(row["task_type"], row["task_type"]),
        "estimated_hours": row["estimated_hours"],
        "estimated_hours_label": format_hours(row["estimated_hours"]),
        "planning": row["planning"],
        "planning_label": TASK_PLANNING.get(row["planning"], "Não informado"),
        "unplanned_reason": row["unplanned_reason"],
        "unplanned_reason_label": UNPLANNED_REASONS.get(
            row["unplanned_reason"], ""
        ),
        "unplanned_note": row["unplanned_note"],
        "due_date": due_date,
        "due_date_input": (
            due_date.strftime("%Y-%m-%dT%H:%M") if due_date else ""
        ),
        "due_date_br": (
            due_date.strftime("%d/%m/%Y %H:%M") if due_date else "Sem prazo"
        ),
        "started_at": to_local(row["started_at"]),
        "completed_at": to_local(row["completed_at"]),
        "archived_at": to_local(row["archived_at"]),
        "not_done_at": to_local(row.get("not_done_at")),
        "recurrence_id": (
            str(row["recurrence_id"]) if row["recurrence_id"] else None
        ),
        "requires_approval": row["requires_approval"],
        "approver_id": (
            str(row["approver_id"]) if row["approver_id"] else None
        ),
        "approver_name": row["approver_name"],
        "product_id": str(row["product_id"]) if row["product_id"] else None,
        "drive_url": row.get("drive_url"),
        "client_followup": bool(row.get("client_followup")),
        "renewal_count": row.get("renewal_count") or 0,
        "original_due_date": to_local(row.get("original_due_date")),
        "blocked_reason": row["blocked_reason"],
        "blocked_reason_label": BLOCK_REASONS.get(row["blocked_reason"], ""),
        "blocked_note": row["blocked_note"],
        "blocked_at": to_local(row["blocked_at"]),
        "blocked_by_name": row["blocked_by_name"],
        "product_name": row["product_name"],
        "product_uses_client_manager": bool(row["product_uses_client_manager"]),
        "product_tone": (
            product_tone(row["product_name"], row["product_id"])
            if row["product_name"]
            else None
        ),
        "account_responsible_id": (
            str(row["account_responsible_id"])
            if row["account_responsible_id"]
            else None
        ),
        "account_responsible_name": row["account_responsible_name"],
        "is_open": (
            row["status"] in OPEN_STATUSES
            or row["status"] == AWAITING_APPROVAL
        ),
        "created_at": to_local(row["created_at"]),
        "updated_at": to_local(row["updated_at"]),
        "comment_count": row["comment_count"],
        "subtasks": subtasks,
        "subtask_done": subtask_done,
        "subtask_total": subtask_total,
        # Fluxo (services/flow_service.py). Vazios em linhas sem board
        # (testes e dados de antes da migration 030).
        "board_id": str(row["board_id"]) if row.get("board_id") else None,
        "planned_due_date": row.get("planned_due_date"),
        "stage_board_stage_id": (
            str(row["stage_board_stage_id"])
            if row.get("stage_board_stage_id") else None
        ),
        "stage_name": row.get("stage_name"),
        "stage_kind": row.get("stage_kind"),
        "stage_people": " " + (row.get("stage_people") or "") + " ",
        # Criada por um modelo de tarefa (services/task_model_service.py).
        "model_name": row.get("model_name"),
        **_serialize_dates(row, due_date),
        **timer_fields(row),
        "pending_changes": int(row.get("pending_change_count") or 0),
    }


def _serialize_dates(row, due_date):
    """
    Datas planejada x realizada e o "Em breve" (services/task_dates.py).
    Linhas sem etapas (testes, dados antigos) ficam com o planejado vazio.
    """
    today = datetime.now(APP_TZ).date()
    planned = row.get("planned_due_date")
    completed = to_local(row.get("completed_at"))
    completed_on = completed.date() if completed else None
    state = delivery_state(planned, completed_on, row["status"], today)
    stages = row.get("stages_json") or []
    upcoming = upcoming_by_person(stages, row.get("current_stage_id"))
    path = stage_path(stages, row.get("current_stage_id"))
    current = next(
        (
            stage for stage in stages
            if str(stage.get("id")) == str(row.get("current_stage_id"))
        ),
        {},
    )
    stage_planned = as_date(current.get("planned_date"))
    stage_due = as_date(current.get("due_date"))

    return {
        "delivery_state": state,
        "delivery_label": DELIVERY_LABELS.get(state, ""),
        "delivery_text": delivery_text(state, planned, completed_on, today),
        "delivered_on": completed_on if row["status"] == "completed" else None,
        # A etapa atual foi remarcada: o prazo dela não é mais o planejado.
        "stage_planned_date": stage_planned,
        "planned_differs": bool(
            row["status"] != "completed"
            and stage_planned and stage_due and stage_due != stage_planned
        ),
        "reschedule_count": row.get("reschedule_count") or 0,
        "upcoming": upcoming,
        "upcoming_people": " " + " ".join(upcoming) + " ",
        # Botão "Avançar etapa" e o arrastar no Kanban: a próxima etapa
        # DESTA tarefa (pode pular colunas do board).
        "next_stage": path["next"],
        "back_stage": path["back"],
    }


def get_task(task_id):
    with get_db_connection() as conn:
        with conn.cursor(row_factory=dict_row) as cur:
            cur.execute(
                _TASK_SELECT + " WHERE t.id = %s",
                (task_id,),
            )
            row = cur.fetchone()

    return _serialize_task(row) if row else None


def list_tasks(viewer_id, see_all=False, responsible_user_id=None,
               archived=False):
    """
    Lista as tarefas visíveis para o usuário.

    responsible_user_id filtra pelo gestor responsável do CLIENTE
    (clients.responsible_user_id). O assigned_to da tarefa continua
    representando quem executa a tarefa.

    archived=False traz a lista do dia a dia; archived=True, só as
    tarefas arquivadas (concluídas há mais de 7 dias).
    """
    query, params = _list_tasks_query(
        viewer_id, see_all, responsible_user_id, archived
    )

    with get_db_connection() as conn:
        with conn.cursor(row_factory=dict_row) as cur:
            cur.execute(query, params)
            rows = cur.fetchall()

    return [_serialize_task(row) for row in rows]


def _list_tasks_query(viewer_id, see_all, responsible_user_id, archived,
                      client_id=None):
    query = _TASK_SELECT + """
        WHERE (
            %(see_all)s
            OR t.visibility = 'public'
            OR t.created_by = %(viewer_id)s
            OR t.assigned_to = %(viewer_id)s
            -- Quem aprova enxerga a tarefa, mesmo privada.
            OR t.approver_id = %(viewer_id)s
            OR EXISTS (
                SELECT 1 FROM task_assignees ta
                WHERE ta.task_id = t.id AND ta.user_id = %(viewer_id)s
            )
            -- Quem tem uma etapa da tarefa (o "Em breve").
            OR EXISTS (
                SELECT 1 FROM task_stages vs
                WHERE vs.task_id = t.id AND vs.responsible_id = %(viewer_id)s
            )
        )
    """

    query += (
        " AND t.archived_at IS NOT NULL"
        if archived
        else " AND t.archived_at IS NULL"
    )

    params = {
        "see_all": bool(see_all),
        "viewer_id": viewer_id,
    }

    if responsible_user_id:
        query += " AND c.responsible_user_id = %(responsible_user_id)s"
        params["responsible_user_id"] = responsible_user_id

    # Aba "Tarefas" da página do cliente (ticket #6).
    if client_id:
        query += " AND t.client_id = %(client_id)s"
        params["client_id"] = client_id

    query += """
        ORDER BY
            COALESCE(responsible.name, 'Sem gestor'),
            c.name,
            CASE t.status
                WHEN 'in_progress' THEN 1
                WHEN 'pending' THEN 2
                WHEN 'in_review' THEN 3
                WHEN 'waiting_client' THEN 4
                WHEN 'awaiting_approval' THEN 5
                WHEN 'completed' THEN 6
                ELSE 7
            END,
            CASE t.priority
                WHEN 'urgent' THEN 1
                WHEN 'high' THEN 2
                WHEN 'medium' THEN 3
                ELSE 4
            END,
            t.due_date NULLS LAST,
            t.created_at DESC
    """

    return query, params


def load_task_list(viewer_id, see_all=False, responsible_user_id=None,
                   archived=False, client_id=None):
    """
    Tudo o que a página de Tarefas precisa, em uma única conexão:

      1. arquiva o que já passou dos 7 dias e cria as ocorrências das
         tarefas recorrentes (rede de segurança: se a rotina diária
         falhar, a lista continua certa ao ser aberta). Roda no máximo a
         cada SAFETY_NET_SECONDS por servidor, não a cada abertura;
      2. lista as tarefas ativas ou as arquivadas;
      3. conta as arquivadas que o usuário pode ver.

    client_id limita tudo a um cliente (aba "Tarefas" do cliente).
    Retorna (tarefas, quantidade_de_arquivadas).
    """
    query, params = _list_tasks_query(
        viewer_id, see_all, responsible_user_id, archived, client_id
    )

    with get_db_connection() as conn:
        with conn.cursor(row_factory=dict_row) as cur:
            _run_safety_net(cur)
            conn.commit()

            cur.execute(query, params)
            rows = cur.fetchall()

            cur.execute(
                """
                SELECT COUNT(*) AS total
                FROM tasks t
                WHERE t.archived_at IS NOT NULL
                  AND (%(client_id)s::uuid IS NULL OR t.client_id = %(client_id)s::uuid)
                  AND (
                    %(see_all)s
                    OR t.visibility = 'public'
                    OR t.created_by = %(viewer_id)s
                    OR t.assigned_to = %(viewer_id)s
                    OR t.approver_id = %(viewer_id)s
                    OR EXISTS (
                        SELECT 1 FROM task_assignees ta
                        WHERE ta.task_id = t.id
                          AND ta.user_id = %(viewer_id)s
                    )
                  )
                """,
                {
                    "see_all": bool(see_all),
                    "viewer_id": viewer_id,
                    "client_id": client_id,
                },
            )
            archived_count = cur.fetchone()["total"]

    return [_serialize_task(row) for row in rows], archived_count


def group_tasks_by_client(tasks):
    """
    Agrupa as tarefas por cliente para a página de Tarefas.

    Ordem dos grupos: primeiro quem tem tarefa atrasada, depois quem tem
    mais tarefas abertas, e por fim o nome. Dentro do grupo, as abertas
    vêm antes (pelo prazo) e as concluídas ficam no fim.
    """
    groups = {}

    for task in tasks:
        client_id = task["client_id"]

        if client_id not in groups:
            groups[client_id] = {
                "client_id": client_id,
                "client_name": task["client_name"],
                "client_avatar_url": task["client_avatar_url"],
                "responsible_user_id": task["responsible_user_id"],
                "responsible_name": task["responsible_name"],
                "tasks": [],
                "open_count": 0,
                "completed_count": 0,
                "overdue_count": 0,
            }

        group = groups[client_id]
        group["tasks"].append(task)

        if task["is_open"]:
            group["open_count"] += 1
        elif task["status"] == "completed":
            group["completed_count"] += 1

        if task["due_alert"] == "overdue":
            group["overdue_count"] += 1

    far_future = datetime.max.replace(tzinfo=APP_TZ)

    for group in groups.values():
        group["tasks"].sort(key=lambda task: (
            not task["is_open"],
            task["due_date"] or far_future,
            task["title"].lower(),
        ))

    return sorted(groups.values(), key=lambda group: (
        -group["overdue_count"],
        -group["open_count"],
        group["client_name"].lower(),
    ))


DUE_GROUPS = (
    ("overdue", "Atrasadas", "bi-exclamation-circle"),
    ("today", "Hoje", "bi-pin-angle"),
    ("tomorrow", "Amanhã", "bi-sunrise"),
    ("week", "Próximos 7 dias", "bi-calendar-week"),
    ("later", "Mais adiante", "bi-calendar3"),
    ("no_due", "Sem prazo", "bi-dash-circle"),
    ("closed", "Concluídas e encerradas", "bi-check2-circle"),
)
PRIORITY_RANK = {"urgent": 0, "high": 1, "medium": 2, "low": 3}


def _due_group_key(task, today):
    if not task["is_open"]:
        return "closed"
    due = task["due_date"]
    if not due:
        return "no_due"
    day = due.astimezone(APP_TZ).date()
    if day < today or task.get("due_alert") == "overdue":
        return "overdue"
    days = (day - today).days
    if days == 0:
        return "today"
    if days == 1:
        return "tomorrow"
    if days <= 7:
        return "week"
    return "later"


def group_tasks_by_due(tasks, today=None):
    """
    Lista de tarefas pelo prazo (visão padrão): Atrasadas, Hoje, Amanhã,
    Próximos 7 dias, Mais adiante, Sem prazo e, no fim, as encerradas.
    Dentro de cada grupo: prazo mais cedo primeiro, depois a prioridade.
    Cada grupo usa "client_id" como chave (o JS da lista agrupa por ele).
    """
    today = today or datetime.now(APP_TZ).date()
    far_future = datetime.max.replace(tzinfo=APP_TZ)
    buckets = {key: [] for key, _, _ in DUE_GROUPS}

    for task in tasks:
        buckets[_due_group_key(task, today)].append(task)

    groups = []
    for key, label, icon in DUE_GROUPS:
        items = buckets[key]
        if not items:
            continue
        items.sort(key=lambda task: (
            task["due_date"] or far_future,
            PRIORITY_RANK.get(task.get("priority"), 9),
            task["title"].lower(),
        ))
        if key == "closed":
            items.reverse()
        groups.append({
            "client_id": f"prazo-{key}",
            "client_name": label,
            "due_key": key,
            "icon": icon,
            "tasks": items,
        })
    return groups


def group_tasks_by_status(tasks):
    """
    Colunas do Kanban: uma por status que pode ser escolhido na tela,
    na ordem do fluxo. Tarefa cancelada não tem coluna.

    Nas colunas abertas, o prazo mais próximo vem primeiro; em
    Concluída, a conclusão mais recente.
    """
    columns = {
        status: {"status": status, "label": label, "tasks": []}
        for status, label in TASK_STATUSES.items()
    }

    for task in tasks:
        if task["status"] in columns:
            columns[task["status"]]["tasks"].append(task)

    far_future = datetime.max.replace(tzinfo=APP_TZ)
    far_past = datetime.min.replace(tzinfo=APP_TZ)

    for column in columns.values():
        if column["status"] == "completed":
            column["tasks"].sort(
                key=lambda task: task["completed_at"] or far_past,
                reverse=True,
            )
        else:
            column["tasks"].sort(key=lambda task: (
                task["due_date"] or far_future,
                task["title"].lower(),
            ))

    return list(columns.values())


# ============================================================
# ESCRITA
# ============================================================

def create_task(data, actor_id, after_insert=None):
    """
    Grava a tarefa. `after_insert(cur, task_id)` roda na mesma
    transação (as etapas do fluxo entram por aí).
    """
    with get_db_connection() as conn:
        with conn.cursor() as cur:
            task_id = insert_task(cur, data, actor_id)

            if after_insert:
                after_insert(cur, task_id)

        conn.commit()

    return str(task_id)


def insert_task(cur, data, actor_id):
    """INSERT da tarefa no cursor recebido (quem chama faz o commit)."""
    # Cursor de tuplas na mesma transação (quem chama pode usar dict_row).
    cur = cur.connection.cursor()
    data = clean_planning(data)

    params = {
        "client_id": data["client_id"],
        "created_by": actor_id,
        "assigned_to": data["assigned_to"],
        "title": data["title"],
        "description": data.get("description"),
        "status": data["status"],
        "priority": data["priority"],
        "task_type": data["task_type"],
        "estimated_hours": data["estimated_hours"],
        "due_date": data["due_date"],
        "planning": data.get("planning"),
        "unplanned_reason": data.get("unplanned_reason"),
        "unplanned_note": data.get("unplanned_note"),
        "requires_approval": bool(data.get("requires_approval")),
        "approver_id": data.get("approver_id"),
        "product_id": data.get("product_id"),
        "board_id": data.get("board_id"),
        "planned_due_date": data.get("planned_due_date"),
        "drive_url": data.get("drive_url"),
        "client_followup": bool(data.get("client_followup")),
    }

    cur.execute(
        """
        INSERT INTO tasks (
            board_id,
            planned_due_date,
            client_id,
            created_by,
            assigned_to,
            title,
            description,
            status,
            priority,
            task_type,
            estimated_hours,
            due_date,
            planning,
            unplanned_reason,
            unplanned_note,
            requires_approval,
            approver_id,
            product_id,
            drive_url,
            client_followup,
            started_at,
            completed_at
        )
        VALUES (
            %(board_id)s,
            %(planned_due_date)s,
            %(client_id)s,
            %(created_by)s,
            %(assigned_to)s,
            %(title)s,
            %(description)s,
            %(status)s,
            %(priority)s,
            %(task_type)s,
            %(estimated_hours)s,
            %(due_date)s,
            %(planning)s,
            %(unplanned_reason)s,
            %(unplanned_note)s,
            %(requires_approval)s,
            %(approver_id)s,
            %(product_id)s,
            %(drive_url)s,
            %(client_followup)s,
            CASE WHEN %(status)s::varchar = 'in_progress' THEN now() END,
            CASE WHEN %(status)s::varchar = 'completed' THEN now() END
        )
        RETURNING id
        """,
        params,
    )
    task_id = cur.fetchone()[0]

    _replace_assignees(cur, task_id, assignee_ids(data))

    _insert_events(
        cur,
        task_id,
        actor_id,
        [("created", None, data["status"])],
    )

    return str(task_id)


def update_task(task, data, actor_id):
    """
    Atualiza a tarefa. `task` é o estado atual (retorno de get_task) e
    serve de base para o histórico.
    """
    data = clean_planning(data)

    params = {
        "task_id": task["id"],
        "client_id": data["client_id"],
        "assigned_to": data["assigned_to"],
        "title": data["title"],
        "description": data.get("description"),
        "status": data["status"],
        "priority": data["priority"],
        "task_type": data["task_type"],
        "estimated_hours": data["estimated_hours"],
        "due_date": data["due_date"],
        "planning": data.get("planning"),
        "unplanned_reason": data.get("unplanned_reason"),
        "unplanned_note": data.get("unplanned_note"),
        "requires_approval": bool(data.get("requires_approval")),
        "approver_id": data.get("approver_id"),
        "product_id": data.get("product_id"),
        "blocked_reason": data.get("blocked_reason"),
        "blocked_note": data.get("blocked_note"),
        "drive_url": data.get("drive_url"),
        # Ausente (outras telas) mantém o que está gravado.
        "client_followup": data.get("client_followup"),
        "actor_id": actor_id,
    }

    if task.get("board_id"):
        _update_flow_task(task, data, params, actor_id)
        return

    with get_db_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                f"""
                UPDATE tasks
                SET
                    client_id = %(client_id)s,
                    assigned_to = %(assigned_to)s,
                    title = %(title)s,
                    description = %(description)s,
                    status = %(status)s,
                    priority = %(priority)s,
                    task_type = %(task_type)s,
                    estimated_hours = %(estimated_hours)s,
                    due_date = %(due_date)s,
                    planning = %(planning)s,
                    unplanned_reason = %(unplanned_reason)s,
                    unplanned_note = %(unplanned_note)s,
                    requires_approval = %(requires_approval)s,
                    approver_id = %(approver_id)s,
                    product_id = %(product_id)s,
                    drive_url = %(drive_url)s,
                    client_followup = COALESCE(%(client_followup)s, client_followup),
                    {_BLOCK_SQL},
                    {_STATUS_TIMESTAMPS_SQL},
                    updated_at = now()
                WHERE id = %(task_id)s
                """,
                params,
            )

            _replace_assignees(cur, task["id"], assignee_ids(data))

            _insert_events(
                cur,
                task["id"],
                actor_id,
                diff_events(task, data),
            )

            _status_notifications(
                cur,
                {**data, "id": task["id"], "created_by": task["created_by"]},
                task["status"],
                data["status"],
                actor_id,
                old_approver_id=task.get("approver_id"),
            )

        conn.commit()


def _update_flow_task(task, data, params, actor_id):
    """
    Tarefa de um board: status, responsável, prazo e aprovação vêm da
    etapa atual (services/flow_service.py) e não são gravados aqui.
    """
    flow_fields = {
        "status", "assigned_to", "assignee_ids", "due_date",
        "requires_approval", "approver_id",
    }
    kept = {key: value for key, value in data.items() if key not in flow_fields}

    with get_db_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                f"""
                UPDATE tasks
                SET
                    client_id = %(client_id)s,
                    title = %(title)s,
                    description = %(description)s,
                    priority = %(priority)s,
                    task_type = %(task_type)s,
                    estimated_hours = %(estimated_hours)s,
                    planning = %(planning)s,
                    unplanned_reason = %(unplanned_reason)s,
                    unplanned_note = %(unplanned_note)s,
                    product_id = %(product_id)s,
                    drive_url = %(drive_url)s,
                    client_followup = COALESCE(%(client_followup)s, client_followup),
                    {_BLOCK_SQL},
                    updated_at = now()
                WHERE id = %(task_id)s
                """,
                params,
            )

            _insert_events(
                cur,
                task["id"],
                actor_id,
                diff_events(task, {**task, **kept}),
            )

        conn.commit()


def _set_status(cur, task, status, actor_id):
    cur.execute(
        f"""
        UPDATE tasks
        SET
            status = %(status)s,
            {_STATUS_TIMESTAMPS_SQL},
            updated_at = now()
        WHERE id = %(task_id)s
        """,
        {"status": status, "task_id": task["id"]},
    )

    _insert_events(
        cur,
        task["id"],
        actor_id,
        [("status", task["status"], status)],
    )

    _status_notifications(cur, task, task["status"], status, actor_id)


def change_task_status(task, status, actor_id):
    """
    Muda apenas o status. Não faz nada se o status já for o atual.
    `status` já deve ter passado por resolve_status.
    """
    if status == task["status"]:
        return False

    with get_db_connection() as conn:
        with conn.cursor() as cur:
            _set_status(cur, task, status, actor_id)

        conn.commit()

    return True


def change_not_done(task, not_done, actor_id):
    """
    Marca (not_done=True) ou desfaz a "Não realizada" de uma ocorrência
    recorrente. Desfazer devolve a tarefa para "A fazer"; numa tarefa de
    board, o status volta a sair da etapa atual. Registra no histórico.
    Retorna (mudou, erro).
    """
    if not task.get("recurrence_id"):
        return False, (
            "Só ocorrências de tarefas recorrentes podem ficar como não realizadas."
        )

    if not_done == (task["status"] == NOT_DONE):
        return False, None

    if not_done and task["status"] == "cancelled":
        return False, "Tarefa cancelada não pode ficar como não realizada."

    new_status = NOT_DONE if not_done else "pending"

    with get_db_connection() as conn:
        with conn.cursor() as cur:
            _set_status(cur, task, new_status, actor_id)

            if not not_done and task.get("board_id"):
                # Import aqui dentro: flow_service importa este módulo.
                from services import flow_service

                flow_service.sync_task(cur, task["id"])

        conn.commit()

    return True, None


def change_task_block(task, reason, note, actor_id):
    """
    Marca, troca ou tira (reason=None) o impedimento, direto na lista.
    Registra no histórico. Não faz nada se ficar igual.
    """
    new = {**task, "blocked_reason": reason, "blocked_note": note}

    if _block_value(task) == _block_value(new):
        return False

    with get_db_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                f"""
                UPDATE tasks
                SET {_BLOCK_SQL}, updated_at = now()
                WHERE id = %(task_id)s
                """,
                {
                    "task_id": task["id"],
                    "blocked_reason": reason,
                    "blocked_note": note,
                    "actor_id": actor_id,
                },
            )

            _insert_events(cur, task["id"], actor_id, diff_events(task, new))

        conn.commit()

    return True


def change_task_title(task, title, actor_id):
    """Renomeia (direto na lista). Registra no histórico. Não faz nada se for igual."""
    if title == task["title"]:
        return False

    with get_db_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                UPDATE tasks
                SET title = %s, updated_at = now()
                WHERE id = %s
                """,
                (title, task["id"]),
            )

            _insert_events(
                cur, task["id"], actor_id, [("title", task["title"], title)]
            )

        conn.commit()

    return True


def change_task_priority(task, priority, actor_id):
    """Muda só a prioridade (direto na lista). Não faz nada se for a mesma."""
    if priority == task["priority"]:
        return False

    with get_db_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                UPDATE tasks
                SET priority = %s, updated_at = now()
                WHERE id = %s
                """,
                (priority, task["id"]),
            )
            _insert_events(cur, task["id"], actor_id, [
                ("priority", task["priority"], priority),
            ])

        conn.commit()

    return True


def change_task_estimate(task, hours, actor_id):
    """Muda só o tempo estimado (direto na lista). Registra no histórico."""
    if _event_value("estimated_hours", task["estimated_hours"]) == _event_value(
        "estimated_hours", hours
    ):
        return False

    with get_db_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                UPDATE tasks
                SET estimated_hours = %s, updated_at = now()
                WHERE id = %s
                """,
                (hours, task["id"]),
            )
            _insert_events(
                cur,
                task["id"],
                actor_id,
                diff_events(task, {**task, "estimated_hours": hours}),
            )

        conn.commit()

    return True


def change_task_assignees(task, ids, actor_id, principal=None):
    """
    Troca só as pessoas da tarefa (direto na lista). A principal continua
    a mesma se ela ficou na lista (ou passa a ser `principal`, quando
    vem de um pedido de alteração aprovado). Registra no histórico.
    """
    principal, ids = clean_assignees(ids, principal or task["assigned_to"])

    with get_db_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                UPDATE tasks
                SET assigned_to = %s, updated_at = now()
                WHERE id = %s
                """,
                (principal, task["id"]),
            )

            _replace_assignees(cur, task["id"], ids)

            _insert_events(
                cur,
                task["id"],
                actor_id,
                diff_events(
                    task,
                    {**task, "assigned_to": principal, "assignee_ids": ids},
                ),
            )

        conn.commit()

    return principal, ids


def change_task_due(task, due_date, actor_id):
    """
    Muda só o prazo (edição direto na lista). Registra no histórico.
    Não faz nada se o prazo for o mesmo.
    """
    if _event_value("due_date", task["due_date"]) == _event_value(
        "due_date", due_date
    ):
        return False

    with get_db_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                UPDATE tasks
                SET due_date = %s, updated_at = now()
                WHERE id = %s
                """,
                (due_date, task["id"]),
            )

            _insert_events(
                cur,
                task["id"],
                actor_id,
                diff_events(task, {**task, "due_date": due_date}),
            )

        conn.commit()

    return True


MAX_RENEW_REASON_LENGTH = 500


def renew_task(task, due_date, reason, actor_id):
    """
    Renovar: novo vencimento com motivo, a tarefa continua aberta. Guarda
    o vencimento original na primeira vez e conta as renovações. Tarefa
    com etapas muda o prazo da etapa atual (flow_service).
    """
    from services import flow_service as fs

    old_due = task["due_date"]

    with get_db_connection() as conn:
        with conn.cursor() as cur:
            if not task.get("board_id"):
                cur.execute(
                    "UPDATE tasks SET due_date = %s WHERE id = %s",
                    (due_date, task["id"]),
                )
            cur.execute(
                """
                UPDATE tasks
                SET original_due_date = COALESCE(original_due_date, %s),
                    renewal_count = renewal_count + 1,
                    updated_at = now()
                WHERE id = %s
                """,
                (old_due, task["id"]),
            )
            _insert_events(
                cur,
                task["id"],
                actor_id,
                [(
                    "renewed",
                    _event_value("due_date", old_due),
                    f"{_event_value('due_date', due_date)}|{reason}",
                )],
            )
        conn.commit()

    if task.get("board_id"):
        fs.change_current_due(task, due_date.astimezone(APP_TZ).date(), actor_id)


def change_task_approver(task, requires_approval, approver_id, actor_id):
    """
    Liga, desliga ou troca a aprovação (pedido de alteração aprovado,
    ticket #8). Registra no histórico.
    """
    new = {
        **task,
        "requires_approval": bool(requires_approval),
        "approver_id": approver_id if requires_approval else None,
    }

    with get_db_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                UPDATE tasks
                SET requires_approval = %s, approver_id = %s,
                    updated_at = now()
                WHERE id = %s
                """,
                (new["requires_approval"], new["approver_id"], task["id"]),
            )
            _insert_events(cur, task["id"], actor_id, diff_events(task, new))

        conn.commit()


MAX_REJECTION_LENGTH = 1000


def reject_task(task, actor_id, reason):
    """
    Devolve a tarefa que aguardava aprovação: volta para Em andamento,
    o motivo vira comentário e o responsável recebe o aviso.
    """
    from services.inbox_service import notify

    with get_db_connection() as conn:
        with conn.cursor() as cur:
            _set_status(cur, task, "in_progress", actor_id)

            cur.execute(
                """
                INSERT INTO task_comments (task_id, author_id, body)
                VALUES (%s, %s, %s)
                """,
                (task["id"], actor_id, f"Devolveu para ajustes: {reason}"),
            )

            for user_id in assignee_ids(task):
                notify(
                    cur,
                    user_id,
                    actor_id,
                    "task_rejected",
                    task["id"],
                    detail=reason,
                )

        conn.commit()


def list_awaiting_approval(user_id):
    """Tarefas aguardando aprovação: (as que o usuário aprova, as que ele enviou)."""
    with get_db_connection() as conn:
        with conn.cursor(row_factory=dict_row) as cur:
            cur.execute(
                _TASK_SELECT
                + """
                WHERE t.status = 'awaiting_approval'
                  AND (
                      t.approver_id = %(user_id)s
                      OR EXISTS (
                          SELECT 1 FROM task_assignees ta
                          WHERE ta.task_id = t.id AND ta.user_id = %(user_id)s
                      )
                      OR EXISTS (
                          SELECT 1 FROM task_stages ts
                          WHERE ts.task_id = t.id
                            AND ts.responsible_id = %(user_id)s
                            AND ts.completed_at IS NOT NULL
                      )
                  )
                ORDER BY t.updated_at
                """,
                {"user_id": user_id},
            )
            rows = [_serialize_task(row) for row in cur.fetchall()]

            # Tarefa de board: "enviou" = concluiu uma etapa de trabalho
            # dela (na aprovação, o responsável da tarefa é quem aprova).
            cur.execute(
                """
                SELECT DISTINCT ts.task_id::text AS id
                FROM task_stages ts
                JOIN board_stages bs ON bs.id = ts.board_stage_id
                WHERE ts.responsible_id = %(user_id)s
                  AND ts.completed_at IS NOT NULL
                  AND bs.kind = 'work'
                """,
                {"user_id": user_id},
            )
            worked_on = {row["id"] for row in cur.fetchall()}

    user_id = str(user_id)

    to_approve = [task for task in rows if task["approver_id"] == user_id]
    sent = [
        task for task in rows
        if task["approver_id"] != user_id
        and (
            task["id"] in worked_on
            if task.get("board_id")
            else user_id in task["assignee_ids"]
        )
    ]

    return to_approve, sent


def delete_task(task_id):
    with get_db_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "DELETE FROM tasks WHERE id = %s",
                (task_id,),
            )

        conn.commit()


# ============================================================
# COMENTÁRIOS E HISTÓRICO
# ============================================================

MAX_COMMENT_LENGTH = 2000


def clean_comment(body):
    """Texto do comentário sem espaços nas pontas, ou None se for inválido."""
    text = (body or "").strip()

    if not text or len(text) > MAX_COMMENT_LENGTH:
        return None

    return text


def add_task_comment(task_id, author_id, body):
    """Grava o comentário. `body` deve ter passado por clean_comment."""
    with get_db_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO task_comments (task_id, author_id, body)
                VALUES (%s, %s, %s)
                """,
                (task_id, author_id, body),
            )

            # Comentar conta como movimentação da tarefa.
            cur.execute(
                "UPDATE tasks SET updated_at = now() WHERE id = %s",
                (task_id,),
            )

        conn.commit()


def get_task_comment(comment_id):
    with get_db_connection() as conn:
        with conn.cursor(row_factory=dict_row) as cur:
            cur.execute(
                "SELECT id, task_id, author_id FROM task_comments WHERE id = %s",
                (comment_id,),
            )
            row = cur.fetchone()

    if not row:
        return None

    return {
        "id": str(row["id"]),
        "task_id": str(row["task_id"]),
        "author_id": str(row["author_id"]) if row["author_id"] else None,
    }


def delete_task_comment(comment_id):
    with get_db_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "DELETE FROM task_comments WHERE id = %s",
                (comment_id,),
            )

        conn.commit()


def _format_event_due(value):
    """'2026-12-01T18:00-03:00' -> '01/12/2026 às 18h'"""
    if not value:
        return "sem prazo"

    try:
        due = datetime.fromisoformat(value).astimezone(APP_TZ)
    except ValueError:
        return value

    return due.strftime("%d/%m/%Y às %Hh%M").replace("h00", "h")


def describe_event(event_type, old_value, new_value, user_names):
    """
    Texto de um registro automático do histórico.

    user_names: {id do usuário: nome}, para a troca de responsável.
    """
    if event_type == "created":
        return "criou a tarefa"

    if event_type == "status" and new_value == AWAITING_APPROVAL:
        return "enviou para aprovação"

    if event_type == "status" and old_value == AWAITING_APPROVAL:
        if new_value == "completed":
            return "aprovou a tarefa"

        return (
            "tirou da aprovação e mudou o status para "
            f"{TASK_STATUS_LABELS.get(new_value, new_value)}"
        )

    if event_type == "status":
        return (
            f"mudou o status de "
            f"{TASK_STATUS_LABELS.get(old_value, old_value)} para "
            f"{TASK_STATUS_LABELS.get(new_value, new_value)}"
        )

    if event_type == "assigned_to":
        def names(value):
            return " e ".join(
                user_names.get(user_id, "outro usuário")
                for user_id in (value or "").split(",")
                if user_id
            ) or "ninguém"

        plural_change = "," in (old_value or "") or "," in (new_value or "")

        return (
            f"trocou {'os responsáveis' if plural_change else 'o responsável'} "
            f"de {names(old_value)} para {names(new_value)}"
        )

    if event_type == "title":
        return f'renomeou a tarefa de "{old_value}" para "{new_value}"'

    if event_type == "renewed":
        new_due, _, reason = (new_value or "").partition("|")
        text = (
            f"renovou o vencimento de {_format_event_due(old_value)} "
            f"para {_format_event_due(new_due)}"
        )
        return text + (f". Motivo: {reason}" if reason else "")

    if event_type == "due_date":
        return (
            f"mudou o prazo de {_format_event_due(old_value)} "
            f"para {_format_event_due(new_value)}"
        )

    if event_type == "blocked":
        if not new_value:
            return "tirou o impedimento"

        reason, _, note = new_value.partition("|")
        text = BLOCK_REASONS.get(reason, reason) + (f" ({note})" if note else "")

        return (
            f"trocou o impedimento para {text}"
            if old_value
            else f"marcou impedimento: {text}"
        )

    if event_type == "approver":
        if not new_value:
            return "tirou a aprovação da tarefa"

        new_name = user_names.get(new_value, "outro usuário")

        if not old_value:
            return f"passou a exigir a aprovação de {new_name}"

        return (
            f"trocou o aprovador de "
            f"{user_names.get(old_value, 'outro usuário')} para {new_name}"
        )

    # Etapas (services/flow_service.py).
    if event_type == "stage":
        return f"concluiu {old_value} e a tarefa passou para {new_value}"

    if event_type == "stage_returned":
        return f"devolveu de {old_value} para {new_value}"

    if event_type == "stage_responsible":
        stage, _, user_id = (new_value or "").partition("|")
        return (
            f"passou a etapa {stage} de "
            f"{user_names.get(old_value, 'ninguém')} para "
            f"{user_names.get(user_id, 'outro usuário')}"
        )

    if event_type == "stage_due":
        stage, _, day = (new_value or "").partition("|")
        return (
            f"remarcou a etapa {stage} de {_format_stage_day(old_value)} "
            f"para {_format_stage_day(day)}"
        )

    if event_type == "stage_added":
        return f"incluiu a etapa {new_value}"

    if event_type == "stage_removed":
        return f"tirou a etapa {old_value}"

    # Ticket #8.
    labels = _EVENT_LABELS.get(event_type)

    if labels:
        noun, mapping = labels

        def label(value):
            if value is None:
                return "nenhum(a)"
            if mapping == "users":
                return user_names.get(value, "outro")
            if event_type == "estimated_hours":
                return f"{value.replace('.', ',')} h"
            return mapping.get(value, value) if mapping else value

        return f"mudou {noun} de {label(old_value)} para {label(new_value)}"

    if event_type == "description":
        return "editou a descrição"

    if event_type == "change_requested":
        return f"pediu uma alteração (aguardando aprovação): {new_value}"

    if event_type == "change_rejected":
        reason = f" Motivo: {old_value}" if old_value else ""
        return f"recusou a alteração pedida: {new_value}.{reason}"

    return "atualizou a tarefa"


# Ticket #8: rótulos dos campos simples no histórico. Cliente e produto
# chegam com o nome no lugar do id (list_task_timeline).
_EVENT_LABELS = {
    "priority": ("a prioridade", TASK_PRIORITIES),
    "task_type": ("o tipo", TASK_TYPES),
    "planning": ("o planejamento", TASK_PLANNING),
    "estimated_hours": ("a estimativa", None),
    "client": ("o cliente", None),
    "product": ("o produto", None),
}


def _format_stage_day(value):
    try:
        return date.fromisoformat(value).strftime("%d/%m/%Y")
    except (TypeError, ValueError):
        return "sem data"


def _event_names(row, mapping):
    """(de, para) do registro, com o nome no lugar do id quando houver."""
    if not mapping:
        return row["old_value"], row["new_value"]

    return tuple(
        mapping.get(value, value) if value else None
        for value in (row["old_value"], row["new_value"])
    )


def list_task_timeline(task_id):
    """
    Histórico da tarefa, do mais recente para o mais antigo: os
    comentários das pessoas e os registros automáticos de mudança de
    status, responsável e prazo.
    """
    with get_db_connection() as conn:
        with conn.cursor(row_factory=dict_row) as cur:
            cur.execute(
                """
                SELECT
                    tc.id,
                    tc.body,
                    tc.created_at,
                    tc.author_id,
                    u.name AS author_name,
                    u.avatar_url AS author_avatar_url
                FROM task_comments tc
                LEFT JOIN users u ON u.id = tc.author_id
                WHERE tc.task_id = %s
                """,
                (task_id,),
            )
            comments = cur.fetchall()

            cur.execute(
                """
                SELECT
                    e.id,
                    e.event_type,
                    e.old_value,
                    e.new_value,
                    e.created_at,
                    e.actor_id,
                    u.name AS author_name,
                    u.avatar_url AS author_avatar_url,
                    approver.name AS approved_by_name
                FROM task_events e
                LEFT JOIN users u ON u.id = e.actor_id
                LEFT JOIN users approver ON approver.id = e.approved_by
                WHERE e.task_id = %s
                """,
                (task_id,),
            )
            events = cur.fetchall()

            # Nomes para descrever as trocas de responsável.
            cur.execute("SELECT id, name FROM users")
            user_names = {str(row["id"]): row["name"] for row in cur.fetchall()}

            # Cliente e produto: o histórico guarda o id; mostra o nome.
            names = {}

            if any(row["event_type"] == "client" for row in events):
                cur.execute("SELECT id, name FROM clients")
                names["client"] = {
                    str(row["id"]): row["name"] for row in cur.fetchall()
                }

            if any(row["event_type"] == "product" for row in events):
                cur.execute("SELECT id, name FROM products")
                names["product"] = {
                    str(row["id"]): row["name"] for row in cur.fetchall()
                }

    timeline = []

    for row in comments:
        timeline.append({
            "kind": "comment",
            "id": str(row["id"]),
            "author_id": str(row["author_id"]) if row["author_id"] else None,
            "author_name": row["author_name"] or "Usuário removido",
            "author_avatar_url": row["author_avatar_url"],
            "text": row["body"],
            "created_at": to_local(row["created_at"]),
        })

    for row in events:
        timeline.append({
            "kind": "event",
            "id": str(row["id"]),
            "author_id": str(row["actor_id"]) if row["actor_id"] else None,
            "author_name": row["author_name"] or "Sistema",
            "author_avatar_url": row["author_avatar_url"],
            "text": describe_event(
                row["event_type"],
                *_event_names(row, names.get(row["event_type"])),
                user_names,
            ),
            "approved_by_name": row.get("approved_by_name"),
            "created_at": to_local(row["created_at"]),
        })

    timeline.sort(key=lambda item: item["created_at"], reverse=True)

    return timeline



# ============================================================
# ARQUIVAMENTO AUTOMÁTICO
# ============================================================

# Dias corridos completos depois da conclusão.
ARCHIVE_AFTER_DAYS = 7


def archive_completed_tasks(now=None):
    """
    Arquiva as tarefas concluídas há pelo menos 7 dias (contados da data
    e hora reais da conclusão). Nada é apagado: a tarefa só sai da lista
    do dia a dia, com comentários, histórico e vínculos preservados.

    Pode rodar quantas vezes for preciso: só toca no que ainda não foi
    arquivado. Tarefa concluída sem data de conclusão confiável (registro
    antigo) nunca é arquivada.

    `now` existe para os testes; em produção vale o relógio do banco.
    Retorna quantas tarefas foram arquivadas nesta execução.
    """
    with get_db_connection() as conn:
        with conn.cursor() as cur:
            archived = _archive_completed(cur, now)

        conn.commit()

    return archived


# A rede de segurança da lista não precisa rodar a cada abertura: o que
# ela faz só muda de um dia para o outro (a rotina diária faz o grosso).
SAFETY_NET_SECONDS = 10 * 60

_safety_net_ran_at = None


def _run_safety_net(cur):
    global _safety_net_ran_at

    now = time.monotonic()

    if _safety_net_ran_at is not None and now - _safety_net_ran_at < SAFETY_NET_SECONDS:
        return

    _archive_completed(cur)
    _generate_recurring(cur)
    _social_calendar_routine()
    _safety_net_ran_at = now


def _social_calendar_routine():
    """Cronogramas mensais do Social media (conexão própria; falha não derruba)."""
    try:
        from services.social_planning import run_calendar_routine

        run_calendar_routine()
    except Exception as exc:  # noqa: BLE001
        print(f"ERRO NA ROTINA DE CRONOGRAMAS: {exc}")


def _generate_recurring(cur):
    # Import aqui dentro: recurrence_service importa este módulo.
    from services.recurrence_service import generate_due_occurrences

    return generate_due_occurrences(cur)


def _archive_completed(cur, now=None):
    cur.execute(
        """
        UPDATE tasks
        SET archived_at = now()
        WHERE archived_at IS NULL
          AND (
              (status = 'completed' AND completed_at IS NOT NULL
               AND completed_at <= COALESCE(%(now)s::timestamptz, now())
                   - make_interval(days => %(days)s::int))
              OR
              (status = 'not_done' AND not_done_at IS NOT NULL
               AND not_done_at <= COALESCE(%(now)s::timestamptz, now())
                   - make_interval(days => %(days)s::int))
          )
        """,
        {"now": now, "days": ARCHIVE_AFTER_DAYS},
    )

    return cur.rowcount


# ============================================================
# DUPLICAR TAREFA
# ============================================================

def duplicate_task(task_id, actor_id):
    """
    Cria uma cópia da tarefa (mesmo cliente, produto, board, pessoas,
    etapas, estimativa, descrição e subtarefas desmarcadas), em "A fazer".
    Datas que já passaram andam para a frente em dias úteis, mantendo a
    distância entre as etapas. Devolve o id da cópia (ou None).
    """
    from services import flow_service as fs

    today = datetime.now(APP_TZ).date()

    with get_db_connection() as conn:
        with conn.cursor(row_factory=dict_row) as cur:
            cur.execute("SELECT * FROM tasks WHERE id = %s", (str(task_id),))
            task = cur.fetchone()
            if not task:
                return None

            cur.execute(
                "SELECT user_id FROM task_assignees WHERE task_id = %s",
                (str(task_id),),
            )
            people = [str(row["user_id"]) for row in cur.fetchall()]

            cur.execute(
                """
                SELECT board_stage_id, responsible_id, planned_date
                FROM task_stages ts
                JOIN board_stages bs ON bs.id = ts.board_stage_id
                WHERE ts.task_id = %s
                ORDER BY bs.position
                """,
                (str(task_id),),
            )
            stages = cur.fetchall()

            # Quantos dias úteis as datas andam (0 se ainda não passaram).
            dated = [s["planned_date"] for s in stages if s["planned_date"]]
            first = min(dated) if dated else (
                task["due_date"].astimezone(APP_TZ).date() if task["due_date"] else None
            )
            shift = fs.business_days_between(first, today) if first and first < today else 0

            def moved(day):
                return fs.add_business_days(day, shift) if day and shift else day

            due = task["due_date"]
            if due is not None and shift:
                local_due = due.astimezone(APP_TZ)
                due = datetime.combine(
                    moved(local_due.date()), local_due.timetz()
                )

            planned = [moved(s["planned_date"]) for s in stages if s["planned_date"]]

            new_id = insert_task(
                cur,
                {
                    "client_id": task["client_id"],
                    "assigned_to": task["assigned_to"],
                    "assignee_ids": people,
                    "title": task["title"],
                    "description": task["description"],
                    "status": "pending",
                    "priority": task["priority"],
                    "task_type": task["task_type"],
                    "estimated_hours": task["estimated_hours"],
                    "due_date": due,
                    "planning": task["planning"],
                    "unplanned_reason": task["unplanned_reason"],
                    "unplanned_note": task["unplanned_note"],
                    "requires_approval": task["requires_approval"],
                    "approver_id": task["approver_id"],
                    "product_id": task["product_id"],
                    "board_id": task["board_id"],
                    "planned_due_date": planned[-1] if planned else task["planned_due_date"],
                    "drive_url": task["drive_url"],
                },
                actor_id,
            )

            if stages:
                fs.insert_plan(
                    cur,
                    new_id,
                    [
                        {
                            "include": True,
                            "board_stage_id": str(s["board_stage_id"]),
                            "responsible_id": str(s["responsible_id"]) if s["responsible_id"] else None,
                            "planned_date": moved(s["planned_date"]),
                        }
                        for s in stages
                    ],
                )
                _, stage = fs.sync_task(cur, new_id)
                if stage:
                    fs._arrival_notice(
                        cur, {"id": new_id, "created_by": actor_id}, stage, actor_id
                    )

            cur.execute(
                """
                INSERT INTO task_subtasks (task_id, title, client_id, position, created_by)
                SELECT %s, title, client_id, position, %s
                FROM task_subtasks WHERE task_id = %s
                """,
                (new_id, actor_id, str(task_id)),
            )

        conn.commit()

    return str(new_id)
