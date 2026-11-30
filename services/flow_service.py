"""
Fluxos de Kanban: templates, boards e as etapas de cada tarefa.

  template   define etapas (colunas), ordem, tipo e responsável padrão
  board      nasce de um template e guarda a própria cópia das etapas
             (editar o template depois não mexe no board)
  etapa      cada tarefa tem as suas (task_stages): responsável, data
             planejada (fixa), prazo atual e data realizada

Tipos de etapa:
  work       trabalho; o responsável conclui e a tarefa avança
  approval   o responsável aprova (avança) ou devolve para a etapa de
             trabalho anterior, com o motivo
  final      o fim (Finalizada, Aprovada): sem responsável nem data

A tarefa guarda, derivados da etapa atual (sync_task), os campos que o
resto do sistema já lê: status, assigned_to e task_assignees, due_date,
requires_approval e approver_id.
"""

from datetime import date, datetime, time, timedelta

from psycopg.rows import dict_row

from services.auth_service import get_db_connection
from services.task_service import (
    APP_TZ,
    _STATUS_TIMESTAMPS_SQL,
    _insert_events,
    to_local,
)

STAGE_KINDS = {
    "work": "Trabalho",
    "approval": "Aprovação",
    "final": "Fim",
}

DEFAULT_KINDS = {
    "user": "Pessoa fixa",
    "client_manager": "Gestor do cliente",
    "client_product": "Responsável pelo produto do cliente",
    "creator": "Quem criou a tarefa",
}

MAX_TEMPLATE_NAME_LENGTH = 80
MAX_STAGE_NAME_LENGTH = 60
MAX_STAGES = 15
MAX_STAGE_DAYS = 365
MAX_RETURN_REASON_LENGTH = 1000

# Hora do prazo da etapa na tarefa (due_date é data e hora).
STAGE_DUE_TIME = time(18, 0)


# ============================================================
# DIAS ÚTEIS (segunda a sexta; feriados não contam)
# ============================================================

def is_business_day(day):
    return day.weekday() < 5


def business_day_on_or_after(day):
    while not is_business_day(day):
        day += timedelta(days=1)
    return day


def business_day_on_or_before(day):
    while not is_business_day(day):
        day -= timedelta(days=1)
    return day


def add_business_days(day, count):
    day = business_day_on_or_after(day)

    for _ in range(count):
        day = business_day_on_or_after(day + timedelta(days=1))

    return day


def subtract_business_days(day, count):
    day = business_day_on_or_before(day)

    for _ in range(count):
        day = business_day_on_or_before(day - timedelta(days=1))

    return day


def forward_dates(days, start):
    """
    Datas das etapas a partir do início: cada etapa termina `days`
    dias úteis depois da anterior (0 = no mesmo dia).
    """
    dates = []
    current = business_day_on_or_after(start)

    for count in days:
        current = add_business_days(current, count)
        dates.append(current)

    return dates


def backward_dates(days, end):
    """
    Datas das etapas terminando em `end` (a última etapa): cada etapa
    anterior termina `days` (da etapa seguinte) dias úteis antes.
    """
    if not days:
        return []

    dates = [business_day_on_or_before(end)]

    for count in reversed(days[1:]):
        dates.insert(0, subtract_business_days(dates[0], count))

    return dates


def stage_due_datetime(day):
    """Prazo da etapa como data e hora, para tasks.due_date."""
    return datetime.combine(day, STAGE_DUE_TIME, tzinfo=APP_TZ)


# ============================================================
# REGRAS (sem banco)
# ============================================================

def resolve_default(stage, client, client_products, creator_id):
    """
    Responsável padrão da etapa para um cliente:
      user            a pessoa fixa
      client_manager  o gestor do cliente
      client_product  o responsável pelo produto no cliente
      creator         quem está criando a tarefa
    None quando não há padrão (escolhido na criação).
    """
    kind = stage.get("default_kind")

    if kind == "user":
        return stage.get("default_user_id")

    if kind == "client_manager":
        return (client or {}).get("responsible_user_id")

    if kind == "client_product":
        return (client_products or {}).get(stage.get("default_product_id"))

    if kind == "creator":
        return creator_id

    return None


def derive_status(stage_kind, is_first, current_status=None):
    """
    Status da tarefa a partir da etapa atual. Cancelada e não realizada
    (ticket #13) não mudam: as etapas ficam como estavam.
    """
    if current_status in ("cancelled", "not_done"):
        return current_status

    if stage_kind == "final":
        return "completed"

    if stage_kind == "approval":
        return "awaiting_approval"

    return "pending" if is_first else "in_progress"


def _as_date(value):
    if isinstance(value, date) and not isinstance(value, datetime):
        return value

    try:
        return date.fromisoformat(str(value or "")[:10])
    except ValueError:
        return None


def validate_plan(plan):
    """
    Plano de etapas de uma tarefa nova (a ordem é a do board):
    [{"kind", "name", "include", "responsible_id", "planned_date"}, ...]

    Regras: a primeira e a última etapa ficam; toda etapa incluída
    (menos a final) tem responsável e data; as datas seguem a ordem do
    fluxo; aprovação precisa de uma etapa de trabalho antes dela.
    Retorna a mensagem de erro ou None.
    """
    if not plan or plan[-1]["kind"] != "final":
        return "O board precisa terminar numa etapa final."

    if not plan[0]["include"]:
        return f"A primeira etapa ({plan[0]['name']}) não pode ser tirada."

    included = [stage for stage in plan[:-1] if stage["include"]]

    if not included:
        return "Escolha pelo menos uma etapa."

    previous_date = None
    seen_work = False

    for stage in included:
        if not stage.get("responsible_id"):
            return f"Escolha o responsável pela etapa {stage['name']}."

        day = _as_date(stage.get("planned_date"))

        if not day:
            return f"Escolha a data de entrega da etapa {stage['name']}."

        if previous_date and day < previous_date:
            return (
                f"A data da etapa {stage['name']} é antes da etapa anterior. "
                "As datas precisam seguir a ordem do fluxo."
            )

        if stage["kind"] == "approval" and not seen_work:
            return (
                f"A etapa {stage['name']} é de aprovação e precisa de uma "
                "etapa de trabalho antes dela."
            )

        seen_work = seen_work or stage["kind"] == "work"
        previous_date = day

    return None


def validate_template(name, stages):
    """
    Template novo ou editado. `stages` na ordem:
    [{"name", "kind", "default_kind", "default_user_id",
      "default_product_id", "default_days", "optional"}, ...]
    """
    name = " ".join((name or "").split())

    if not name:
        return "Dê um nome ao template."

    if len(name) > MAX_TEMPLATE_NAME_LENGTH:
        return f"O nome pode ter até {MAX_TEMPLATE_NAME_LENGTH} caracteres."

    if len(stages) < 2:
        return "O template precisa de pelo menos uma etapa e o fim."

    if len(stages) > MAX_STAGES:
        return f"O template pode ter até {MAX_STAGES} etapas."

    if stages[-1]["kind"] != "final":
        return "A última etapa precisa ser o fim (ex.: Finalizada)."

    if any(stage["kind"] == "final" for stage in stages[:-1]):
        return "Só a última etapa pode ser o fim."

    if stages[0]["kind"] != "work":
        return "A primeira etapa precisa ser de trabalho."

    names = set()

    for stage in stages:
        stage_name = " ".join((stage.get("name") or "").split())

        if not stage_name:
            return "Toda etapa precisa de um nome."

        if len(stage_name) > MAX_STAGE_NAME_LENGTH:
            return (
                f"O nome da etapa pode ter até {MAX_STAGE_NAME_LENGTH} "
                "caracteres."
            )

        if stage_name.lower() in names:
            return f"Há duas etapas chamadas {stage_name}."

        names.add(stage_name.lower())

        if stage["kind"] not in STAGE_KINDS:
            return "Tipo de etapa inválido."

        if stage["kind"] == "final":
            continue

        default_kind = stage.get("default_kind")

        if default_kind and default_kind not in DEFAULT_KINDS:
            return "Responsável padrão inválido."

        if default_kind == "user" and not stage.get("default_user_id"):
            return f"Escolha a pessoa da etapa {stage_name}."

        if default_kind == "client_product" and not stage.get("default_product_id"):
            return f"Escolha o produto da etapa {stage_name}."

        days = stage.get("default_days")

        if not isinstance(days, int) or not 0 <= days <= MAX_STAGE_DAYS:
            return f"Duração inválida na etapa {stage_name}."

    return None


def can_manage_stages(task, user_id, team_manager):
    """
    Quem troca responsável e prazo das etapas, e inclui ou tira etapas:
    admin, coordenador, quem criou e o responsável da etapa atual.
    """
    return bool(
        team_manager
        or task.get("created_by") == str(user_id)
        or task.get("assigned_to") == str(user_id)
    )


def can_advance(task, user_id, team_manager):
    """Conclui a etapa: o responsável dela, admin ou coordenador."""
    return bool(team_manager or task.get("assigned_to") == str(user_id))


# ============================================================
# TEMPLATES
# ============================================================

_STAGE_COLUMNS = """
    id, position, name, kind, default_kind, default_user_id,
    default_product_id, default_days, optional
"""


def _serialize_stage(row):
    return {
        "id": str(row["id"]),
        "position": row["position"],
        "name": row["name"],
        "kind": row["kind"],
        "kind_label": STAGE_KINDS[row["kind"]],
        "default_kind": row["default_kind"],
        "default_user_id": (
            str(row["default_user_id"]) if row["default_user_id"] else None
        ),
        "default_product_id": (
            str(row["default_product_id"]) if row["default_product_id"] else None
        ),
        "default_days": row["default_days"],
        "optional": row["optional"],
    }


def list_templates(include_archived=True):
    with get_db_connection() as conn:
        with conn.cursor(row_factory=dict_row) as cur:
            cur.execute(
                """
                SELECT t.id, t.name, t.is_archived, t.updated_at,
                       (SELECT count(*) FROM boards b
                         WHERE b.template_id = t.id) AS board_count,
                       (SELECT string_agg(s.name, ' > ' ORDER BY s.position)
                          FROM flow_template_stages s
                         WHERE s.template_id = t.id) AS stage_names
                FROM flow_templates t
                WHERE %s OR NOT t.is_archived
                ORDER BY t.is_archived, t.name
                """,
                (include_archived,),
            )
            rows = cur.fetchall()

    return [{**row, "id": str(row["id"])} for row in rows]


def get_template(template_id):
    with get_db_connection() as conn:
        with conn.cursor(row_factory=dict_row) as cur:
            cur.execute(
                "SELECT id, name, is_archived FROM flow_templates WHERE id = %s",
                (template_id,),
            )
            row = cur.fetchone()

            if not row:
                return None

            cur.execute(
                f"SELECT {_STAGE_COLUMNS} FROM flow_template_stages "
                "WHERE template_id = %s ORDER BY position",
                (template_id,),
            )
            stages = [_serialize_stage(stage) for stage in cur.fetchall()]

    return {**row, "id": str(row["id"]), "stages": stages}


def _insert_stage_rows(cur, table, owner_column, owner_id, stages):
    for position, stage in enumerate(stages, start=1):
        final = stage["kind"] == "final"
        cur.execute(
            f"""
            INSERT INTO {table} (
                {owner_column}, position, name, kind, default_kind,
                default_user_id, default_product_id, default_days, optional
            )
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (
                owner_id,
                position,
                " ".join(stage["name"].split()),
                stage["kind"],
                None if final else stage.get("default_kind") or None,
                None if final else stage.get("default_user_id") or None,
                None if final else stage.get("default_product_id") or None,
                0 if final else stage.get("default_days") or 0,
                False if final else bool(stage.get("optional")),
            ),
        )


def save_template(template_id, name, stages, actor_id):
    """Cria (template_id=None) ou regrava o template. Retorna o id."""
    name = " ".join(name.split())

    with get_db_connection() as conn:
        with conn.cursor() as cur:
            if template_id is None:
                cur.execute(
                    "INSERT INTO flow_templates (name, created_by) "
                    "VALUES (%s, %s) RETURNING id",
                    (name, actor_id),
                )
                template_id = cur.fetchone()[0]
            else:
                cur.execute(
                    "UPDATE flow_templates SET name = %s, updated_at = now() "
                    "WHERE id = %s",
                    (name, template_id),
                )
                cur.execute(
                    "DELETE FROM flow_template_stages WHERE template_id = %s",
                    (template_id,),
                )

            _insert_stage_rows(
                cur, "flow_template_stages", "template_id", template_id, stages
            )

        conn.commit()

    return str(template_id)


def duplicate_template(template, actor_id):
    name = f"Cópia de {template['name']}"[:MAX_TEMPLATE_NAME_LENGTH]
    return save_template(None, name, template["stages"], actor_id)


def set_template_archived(template_id, archived):
    with get_db_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE flow_templates SET is_archived = %s, updated_at = now() "
                "WHERE id = %s",
                (archived, template_id),
            )
        conn.commit()


def delete_template(template_id):
    """Exclui só template que nenhum board usa. Retorna se excluiu."""
    with get_db_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                DELETE FROM flow_templates t
                WHERE t.id = %s
                  AND NOT EXISTS (SELECT 1 FROM boards b WHERE b.template_id = t.id)
                RETURNING id
                """,
                (template_id,),
            )
            deleted = cur.fetchone() is not None
        conn.commit()

    return deleted


# ============================================================
# BOARDS
# ============================================================

def list_boards(include_archived=False, conn=None):
    """Boards com as etapas, na ordem de exibição."""
    def run(conn):
        with conn.cursor(row_factory=dict_row) as cur:
            cur.execute(
                """
                SELECT b.id, b.name, b.template_id, b.product_id, b.is_default,
                       b.is_archived, b.position, t.name AS template_name,
                       p.name AS product_name,
                       (SELECT count(*) FROM tasks x WHERE x.board_id = b.id)
                           AS task_count
                FROM boards b
                LEFT JOIN flow_templates t ON t.id = b.template_id
                LEFT JOIN products p ON p.id = b.product_id
                WHERE %s OR NOT b.is_archived
                ORDER BY b.is_archived, b.position, b.name
                """,
                (include_archived,),
            )
            boards = cur.fetchall()

            cur.execute(
                f"SELECT board_id, {_STAGE_COLUMNS} FROM board_stages "
                "ORDER BY board_id, position"
            )
            stages = {}

            for row in cur.fetchall():
                stages.setdefault(str(row["board_id"]), []).append(
                    _serialize_stage(row)
                )

        return [
            {
                **board,
                "id": str(board["id"]),
                "template_id": (
                    str(board["template_id"]) if board["template_id"] else None
                ),
                "product_id": (
                    str(board["product_id"]) if board["product_id"] else None
                ),
                "stages": stages.get(str(board["id"]), []),
            }
            for board in boards
        ]

    if conn is not None:
        return run(conn)

    with get_db_connection() as conn:
        return run(conn)


def get_board(board_id, boards=None):
    for board in boards if boards is not None else list_boards(True):
        if board["id"] == str(board_id):
            return board

    return None


def board_for_product(boards, product_id):
    """Board escolhido por padrão: o do produto, senão o padrão."""
    active = [board for board in boards if not board["is_archived"]]

    for board in active:
        if product_id and board["product_id"] == str(product_id):
            return board

    for board in active:
        if board["is_default"]:
            return board

    return active[0] if active else None


def create_board(name, template, product_id, is_default):
    with get_db_connection() as conn:
        with conn.cursor() as cur:
            if is_default:
                cur.execute("UPDATE boards SET is_default = FALSE")

            cur.execute(
                """
                INSERT INTO boards (name, template_id, product_id, is_default, position)
                VALUES (%s, %s, %s, %s,
                        (SELECT COALESCE(max(position), 0) + 1 FROM boards))
                RETURNING id
                """,
                (
                    " ".join(name.split()), template["id"],
                    product_id or None, is_default,
                ),
            )
            board_id = cur.fetchone()[0]

            _insert_stage_rows(
                cur, "board_stages", "board_id", board_id, template["stages"]
            )

        conn.commit()

    return str(board_id)


def update_board(board_id, name, product_id, is_default, is_archived):
    with get_db_connection() as conn:
        with conn.cursor() as cur:
            if is_default:
                cur.execute(
                    "UPDATE boards SET is_default = FALSE WHERE id <> %s",
                    (board_id,),
                )

            cur.execute(
                """
                UPDATE boards
                SET name = %s, product_id = %s, is_default = %s, is_archived = %s
                WHERE id = %s
                """,
                (
                    " ".join(name.split()), product_id or None,
                    is_default and not is_archived, is_archived, board_id,
                ),
            )
        conn.commit()


# ============================================================
# PLANO DE ETAPAS DE UMA TAREFA NOVA
# ============================================================

def client_context(cur, client_id):
    """Gestor do cliente e responsáveis por produto, para os padrões."""
    cur.execute(
        "SELECT responsible_user_id FROM clients WHERE id = %s", (client_id,)
    )
    row = cur.fetchone()
    client = {
        "responsible_user_id": (
            str(row[0]) if row and row[0] else None
        )
    }

    cur.execute(
        "SELECT product_id, responsible_user_id FROM client_products "
        "WHERE client_id = %s",
        (client_id,),
    )
    products = {
        str(product_id): str(user_id) if user_id else None
        for product_id, user_id in cur.fetchall()
    }

    return client, products


def default_plan(board, client, client_products, creator_id, start,
                 active_user_ids=None):
    """
    Etapas sugeridas para uma tarefa nova: incluídas (menos as
    opcionais), com o responsável padrão (só se estiver ativo) e as
    datas em dias úteis a partir do início.
    """
    plan = []
    working = [stage for stage in board["stages"] if stage["kind"] != "final"]
    included = [stage for stage in working if not stage["optional"]]
    dates = dict(zip(
        (stage["id"] for stage in included),
        forward_dates([stage["default_days"] for stage in included], start),
    ))

    for stage in board["stages"]:
        responsible = None

        if stage["kind"] != "final":
            responsible = resolve_default(
                stage, client, client_products, creator_id
            )

            if active_user_ids is not None and responsible not in active_user_ids:
                responsible = None

        planned = dates.get(stage["id"])

        plan.append({
            "board_stage_id": stage["id"],
            "name": stage["name"],
            "kind": stage["kind"],
            "default_days": stage["default_days"],
            "include": stage["kind"] == "final" or not stage["optional"],
            "optional": stage["optional"],
            "responsible_id": responsible,
            "planned_date": planned.isoformat() if planned else None,
        })

    return plan


def read_plan(form, board):
    """
    Plano vindo do formulário: para cada etapa do board, os campos
    stage_<id>_include, stage_<id>_responsible e stage_<id>_date.
    """
    plan = []

    for stage in board["stages"]:
        prefix = f"stage_{stage['id']}_"
        final = stage["kind"] == "final"

        plan.append({
            "board_stage_id": stage["id"],
            "name": stage["name"],
            "kind": stage["kind"],
            "include": final or form.get(prefix + "include") == "1",
            "responsible_id": (
                None if final else (form.get(prefix + "responsible") or "").strip()
            ),
            "planned_date": (
                None if final else (form.get(prefix + "date") or "").strip()
            ),
        })

    return plan


def planned_due(plan):
    """Data planejada da tarefa: a da última etapa com responsável."""
    days = [
        _as_date(stage["planned_date"])
        for stage in plan
        if stage["include"] and stage["kind"] != "final"
    ]
    return days[-1] if days else None


def insert_plan(cur, task_id, plan):
    """Grava as etapas incluídas da tarefa (datas planejadas fixas)."""
    cur = _plain(cur)

    for stage in plan:
        if not stage["include"]:
            continue

        day = _as_date(stage.get("planned_date"))

        cur.execute(
            """
            INSERT INTO task_stages (
                task_id, board_stage_id, responsible_id, planned_date, due_date
            )
            VALUES (%s, %s, %s, %s, %s)
            """,
            (
                task_id,
                stage["board_stage_id"],
                stage.get("responsible_id") or None,
                day,
                day,
            ),
        )


# ============================================================
# ETAPAS DE UMA TAREFA
# ============================================================

def _plain(cur):
    """
    Cursor de tuplas na mesma conexão (e transação) de `cur`: quem
    chama pode estar usando dict_row.
    """
    return cur.connection.cursor()


def load_stages(cur, task_id):
    """Etapas da tarefa, na ordem do board."""
    cur = _plain(cur)
    cur.execute(
        """
        SELECT ts.id, ts.board_stage_id, bs.position, bs.name, bs.kind,
               ts.responsible_id, u.name AS responsible_name,
               u.avatar_url AS responsible_avatar_url,
               ts.planned_date, ts.due_date, ts.completed_at,
               ts.completed_by, ts.return_count,
               (t.current_stage_id = ts.id) AS is_current
        FROM task_stages ts
        JOIN board_stages bs ON bs.id = ts.board_stage_id
        JOIN tasks t ON t.id = ts.task_id
        LEFT JOIN users u ON u.id = ts.responsible_id
        WHERE ts.task_id = %s
        ORDER BY bs.position
        """,
        (task_id,),
    )
    rows = cur.fetchall()

    return [
        {
            "id": str(row[0]),
            "board_stage_id": str(row[1]),
            "position": row[2],
            "name": row[3],
            "kind": row[4],
            "responsible_id": str(row[5]) if row[5] else None,
            "responsible_name": row[6],
            "responsible_avatar_url": row[7],
            "planned_date": row[8],
            "due_date": row[9],
            "completed_at": to_local(row[10]),
            "completed_by": str(row[11]) if row[11] else None,
            "return_count": row[12],
            "is_current": bool(row[13]),
        }
        for row in rows
    ]


def get_task_stages(task_id):
    with get_db_connection() as conn:
        with conn.cursor() as cur:
            return load_stages(cur, task_id)


def current_of(stages):
    """Etapa atual: a primeira ainda não concluída (ou a final)."""
    for stage in stages:
        if stage["kind"] != "final" and stage["completed_at"] is None:
            return stage

    return stages[-1] if stages else None


def sync_task(cur, task_id):
    """
    Recalcula a etapa atual e os campos derivados dela na tarefa.
    Devolve (etapas, etapa atual).
    """
    stages = load_stages(cur, task_id)
    current = current_of(stages)
    cur = _plain(cur)

    cur.execute("SELECT status FROM tasks WHERE id = %s", (task_id,))
    old_status = cur.fetchone()[0]

    working = [stage for stage in stages if stage["kind"] != "final"]
    is_first = bool(working) and current["id"] == working[0]["id"]
    status = derive_status(current["kind"], is_first, old_status)

    next_approval = next(
        (
            stage for stage in stages
            if stage["kind"] == "approval" and stage["completed_at"] is None
        ),
        None,
    )

    # Na final, o responsável e o prazo continuam os da última etapa.
    if current["kind"] != "final":
        owner = current
    else:
        owner = working[-1] if working else None

    cur.execute(
        f"""
        UPDATE tasks
        SET current_stage_id = %(stage_id)s,
            assigned_to = COALESCE(%(assigned_to)s, assigned_to),
            due_date = COALESCE(%(due_date)s, due_date),
            requires_approval = %(requires_approval)s,
            approver_id = %(approver_id)s,
            status = %(status)s,
            {_STATUS_TIMESTAMPS_SQL},
            updated_at = now()
        WHERE id = %(task_id)s
        """,
        {
            "task_id": task_id,
            "stage_id": current["id"],
            "assigned_to": owner["responsible_id"] if owner else None,
            "due_date": (
                stage_due_datetime(owner["due_date"])
                if owner and owner["due_date"] else None
            ),
            "requires_approval": next_approval is not None,
            "approver_id": next_approval["responsible_id"] if next_approval else None,
            "status": status,
        },
    )

    # Uma pessoa por vez: só o responsável atual fica na tarefa.
    cur.execute(
        """
        DELETE FROM task_assignees ta
        USING tasks t
        WHERE ta.task_id = t.id AND t.id = %s AND ta.user_id <> t.assigned_to
        """,
        (task_id,),
    )

    return load_stages(cur, task_id), {**current, "is_current": True}


def _arrival_notice(cur, task, stage, actor_id):
    """Aviso para quem recebe a etapa (ou para quem criou, no fim)."""
    from services.inbox_service import notify

    if stage["kind"] == "final":
        notify(cur, task["created_by"], actor_id, "task_completed", task["id"])
    elif stage["kind"] == "approval":
        notify(
            cur, stage["responsible_id"], actor_id, "approval_requested", task["id"]
        )
    else:
        notify(cur, stage["responsible_id"], actor_id, "stage_assigned", task["id"])


def _close_approval_request(cur, task_id):
    from services.inbox_service import mark_task_read

    mark_task_read(cur, task_id, "approval_requested")


class StageError(ValueError):
    """Ação de etapa que não pode ser feita (a mensagem vai para a tela)."""


def advance(task, actor_id):
    """
    Conclui a etapa atual e passa para a próxima (avisando o próximo
    responsável). Na última, a tarefa fica concluída e quem criou é
    avisado. Devolve a nova etapa atual.
    """
    with get_db_connection() as conn:
        with conn.cursor() as cur:
            stages = load_stages(cur, task["id"])
            current = current_of(stages)

            if current is None or current["kind"] == "final":
                raise StageError("Esta tarefa já está finalizada.")

            cur.execute(
                """
                UPDATE task_stages
                SET completed_at = now(), completed_by = %s
                WHERE id = %s
                """,
                (actor_id, current["id"]),
            )

            _, new = sync_task(cur, task["id"])

            _insert_events(
                cur, task["id"], actor_id,
                [("stage", current["name"], new["name"])],
            )

            if current["kind"] == "approval":
                _close_approval_request(cur, task["id"])

            _arrival_notice(cur, task, new, actor_id)

        conn.commit()

    return new


def return_stage(task, actor_id, reason):
    """
    Devolve a etapa de aprovação atual para a etapa de trabalho
    anterior, com o motivo (vira comentário e vai no aviso). As datas
    planejadas não mudam; a devolução é contada.
    """
    reason = (reason or "").strip()

    if not reason:
        raise StageError("Escreva o que precisa ser ajustado.")

    if len(reason) > MAX_RETURN_REASON_LENGTH:
        raise StageError(
            f"O motivo pode ter até {MAX_RETURN_REASON_LENGTH} caracteres."
        )

    with get_db_connection() as conn:
        with conn.cursor() as cur:
            stages = load_stages(cur, task["id"])
            current = current_of(stages)

            if current is None or current["kind"] != "approval":
                raise StageError("Só uma etapa de aprovação devolve a tarefa.")

            back = next(
                (
                    stage for stage in reversed(stages)
                    if stage["position"] < current["position"]
                    and stage["kind"] == "work"
                ),
                None,
            )

            if back is None:
                raise StageError("Não há etapa de trabalho antes desta.")

            # Tudo entre a etapa de trabalho e a aprovação volta a abrir.
            cur.execute(
                """
                UPDATE task_stages ts
                SET completed_at = NULL, completed_by = NULL,
                    return_count = return_count
                        + CASE WHEN ts.id = %(back)s THEN 1 ELSE 0 END
                FROM board_stages bs
                WHERE bs.id = ts.board_stage_id
                  AND ts.task_id = %(task_id)s
                  AND bs.position >= %(from)s
                """,
                {"back": back["id"], "task_id": task["id"], "from": back["position"]},
            )

            _, new = sync_task(cur, task["id"])

            _insert_events(
                cur, task["id"], actor_id,
                [("stage_returned", current["name"], new["name"])],
            )

            cur.execute(
                "INSERT INTO task_comments (task_id, author_id, body) "
                "VALUES (%s, %s, %s)",
                (task["id"], actor_id, f"Devolvida para {new['name']}: {reason}"),
            )

            _close_approval_request(cur, task["id"])

            from services.inbox_service import notify

            notify(
                cur, new["responsible_id"], actor_id, "stage_returned",
                task["id"], reason,
            )

        conn.commit()

    return new


def reopen(task, actor_id):
    """Tira do fim: a última etapa com responsável volta a abrir."""
    with get_db_connection() as conn:
        with conn.cursor() as cur:
            stages = load_stages(cur, task["id"])
            current = current_of(stages)

            if current is None or current["kind"] != "final":
                raise StageError("Esta tarefa não está finalizada.")

            last = [stage for stage in stages if stage["kind"] != "final"][-1]

            cur.execute(
                "UPDATE task_stages SET completed_at = NULL, completed_by = NULL "
                "WHERE id = %s",
                (last["id"],),
            )

            _, new = sync_task(cur, task["id"])

            _insert_events(
                cur, task["id"], actor_id,
                [("stage_returned", current["name"], new["name"])],
            )

            _arrival_notice(cur, task, new, actor_id)

        conn.commit()

    return new


def update_stages(task, changes, additions, removals, actor_id):
    """
    Edição das etapas de uma tarefa que já existe:
      changes    {task_stage_id: {"responsible_id", "due_date"}} das
                 etapas ainda não concluídas (planejada não muda)
      additions  [{"board_stage_id", "responsible_id", "due_date"}]
                 etapas do board que a tarefa ainda não alcançou
      removals   [task_stage_id] etapas que a tarefa ainda não alcançou
    Avisa o novo responsável quando a etapa atual muda de mãos.
    """
    with get_db_connection() as conn:
        with conn.cursor() as cur:
            stages = load_stages(cur, task["id"])
            by_id = {stage["id"]: stage for stage in stages}
            current = current_of(stages)
            events = []

            for stage_id in removals:
                stage = by_id.get(stage_id)

                if (
                    not stage
                    or stage["kind"] == "final"
                    or stage["position"] <= current["position"]
                ):
                    raise StageError(
                        "Só dá para tirar etapas que a tarefa ainda não alcançou."
                    )

                cur.execute("DELETE FROM task_stages WHERE id = %s", (stage_id,))
                events.append(("stage_removed", stage["name"], None))

            cur.execute(
                "SELECT bs.id, bs.position, bs.name, bs.kind FROM board_stages bs "
                "JOIN tasks t ON t.board_id = bs.board_id WHERE t.id = %s",
                (task["id"],),
            )
            board_stages = {
                str(row[0]): {"position": row[1], "name": row[2], "kind": row[3]}
                for row in cur.fetchall()
            }
            taken = {stage["board_stage_id"] for stage in stages}

            for item in additions:
                board_stage = board_stages.get(item["board_stage_id"])

                if (
                    not board_stage
                    or board_stage["kind"] == "final"
                    or item["board_stage_id"] in taken
                    or board_stage["position"] <= current["position"]
                ):
                    raise StageError(
                        "Só dá para incluir etapas depois da etapa atual."
                    )

                day = _as_date(item.get("due_date"))

                if not item.get("responsible_id") or not day:
                    raise StageError(
                        f"Escolha o responsável e a data da etapa "
                        f"{board_stage['name']}."
                    )

                cur.execute(
                    """
                    INSERT INTO task_stages
                        (task_id, board_stage_id, responsible_id,
                         planned_date, due_date)
                    VALUES (%s, %s, %s, %s, %s)
                    """,
                    (
                        task["id"], item["board_stage_id"],
                        item["responsible_id"], day, day,
                    ),
                )
                events.append(("stage_added", None, board_stage["name"]))

            notify_current = False

            for stage_id, change in changes.items():
                stage = by_id.get(stage_id)

                if not stage or stage["kind"] == "final" or stage["completed_at"]:
                    continue

                responsible = change.get("responsible_id") or stage["responsible_id"]
                day = _as_date(change.get("due_date")) or stage["due_date"]

                if responsible != stage["responsible_id"]:
                    events.append((
                        "stage_responsible",
                        stage["responsible_id"],
                        f"{stage['name']}|{responsible}",
                    ))
                    notify_current = notify_current or stage["id"] == current["id"]

                if day != stage["due_date"]:
                    events.append((
                        "stage_due",
                        stage["due_date"].isoformat() if stage["due_date"] else None,
                        f"{stage['name']}|{day.isoformat()}",
                    ))

                cur.execute(
                    "UPDATE task_stages SET responsible_id = %s, due_date = %s "
                    "WHERE id = %s",
                    (responsible, day, stage_id),
                )

            _, new = sync_task(cur, task["id"])
            _insert_events(cur, task["id"], actor_id, events)

            if notify_current and new["kind"] != "final":
                _arrival_notice(cur, task, new, actor_id)

        conn.commit()

    return new


def change_current_due(task, day, actor_id):
    """Remarca o prazo atual da etapa em que a tarefa está."""
    with get_db_connection() as conn:
        with conn.cursor() as cur:
            current = current_of(load_stages(cur, task["id"]))

            if current is None or current["kind"] == "final":
                raise StageError("Esta tarefa já está finalizada.")

        conn.rollback()

    return update_stages(
        task, {current["id"]: {"due_date": day}}, [], [], actor_id
    )


def change_current_responsible(task, user_id, actor_id):
    with get_db_connection() as conn:
        with conn.cursor() as cur:
            current = current_of(load_stages(cur, task["id"]))

            if current is None or current["kind"] == "final":
                raise StageError("Esta tarefa já está finalizada.")

        conn.rollback()

    return update_stages(
        task, {current["id"]: {"responsible_id": user_id}}, [], [], actor_id
    )


# ============================================================
# KANBAN
# ============================================================

def group_by_board(tasks, boards):
    """
    Colunas do Kanban de cada board: uma por etapa, na ordem do fluxo.
    Etapa opcional sem nenhuma tarefa não aparece (ex.: "Aprovação
    final", usada só pelas tarefas antigas). Cancelada e não realizada não têm
    coluna.

    Nas colunas abertas, o prazo mais próximo vem primeiro; no fim, a
    conclusão mais recente.
    """
    far_future = datetime.max.replace(tzinfo=APP_TZ)
    far_past = datetime.min.replace(tzinfo=APP_TZ)
    result = []

    for board in boards:
        columns = [
            {"stage": stage, "tasks": []}
            for stage in board["stages"]
        ]
        by_stage = {column["stage"]["id"]: column for column in columns}

        for task in tasks:
            column = by_stage.get(task.get("stage_board_stage_id"))

            if (
                column is not None
                and task.get("board_id") == board["id"]
                and task["status"] not in ("cancelled", "not_done")
            ):
                column["tasks"].append(task)

        for column in columns:
            if column["stage"]["kind"] == "final":
                column["tasks"].sort(
                    key=lambda task: task["completed_at"] or far_past,
                    reverse=True,
                )
            else:
                column["tasks"].sort(key=lambda task: (
                    task["due_date"] or far_future,
                    task["title"].lower(),
                ))

        result.append({
            "board": board,
            "columns": [
                column for column in columns
                if column["tasks"] or not column["stage"]["optional"]
            ],
        })

    return result


def recurrence_days(plan):
    """
    Duração de cada etapa incluída para a recorrência, a partir das
    datas do plano: dias úteis desde a etapa anterior (a primeira, 0).
    """
    stages = []
    previous = None

    for stage in plan:
        if not stage["include"]:
            continue

        if stage["kind"] == "final":
            stages.append({
                "board_stage_id": stage["board_stage_id"],
                "responsible_id": None,
                "days": 0,
            })
            continue

        day = _as_date(stage["planned_date"])
        days = business_days_between(previous, day) if previous and day else 0
        previous = day or previous

        stages.append({
            "board_stage_id": stage["board_stage_id"],
            "responsible_id": stage["responsible_id"],
            "days": days,
        })

    return stages


def business_days_between(start, end):
    """Quantos dias úteis de `start` até `end` (0 se for o mesmo ou antes)."""
    count = 0
    day = start

    while day < end:
        day += timedelta(days=1)
        if is_business_day(day):
            count += 1

    return count
