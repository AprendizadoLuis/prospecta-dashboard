"""
Modelos de tarefa (ex.: Onboarding de cliente).

Um modelo é uma lista de tarefas. Cada tarefa do modelo tem:
  board        e as etapas dele que a tarefa usa (a primeira sempre),
               cada uma com responsável padrão (as opções dos templates
               de fluxo) e duração em dias úteis
  prazo        D+n: n dias úteis a partir do início do modelo; a última
               etapa termina nesse dia e as anteriores vêm antes, com as
               durações (como nas recorrências)
  checklist    um item por linha; vira as subtarefas
  estimativa   horas (o "timer" do modelo)

Iniciar um modelo para um cliente e uma data cria todas as tarefas numa
transação, com os responsáveis padrão resolvidos para aquele cliente.
Quem inicia pode trocar os responsáveis (e precisa escolher os que não
têm padrão) e deixar tarefas de fora.
"""

from decimal import Decimal, InvalidOperation

from psycopg.rows import dict_row

from services import flow_service as fs
from services.auth_service import get_db_connection
from services.subtask_service import MAX_SUBTASK_TITLE_LENGTH, MAX_SUBTASKS
from services.task_service import (
    MAX_ESTIMATED_HOURS,
    MAX_TITLE_LENGTH,
    TASK_PRIORITIES,
    TASK_TYPES,
    insert_task,
)

MAX_MODEL_NAME_LENGTH = 80
MAX_MODEL_ITEMS = 30
MAX_OFFSET_DAYS = 365
MAX_DESCRIPTION_LENGTH = 5000


# ============================================================
# VALIDAÇÃO (sem banco)
# ============================================================

def clean_name(value):
    return " ".join((value or "").split())


def checklist_lines(text):
    """Itens do checklist: uma linha por item, sem linhas vazias."""
    return [
        " ".join(line.split())
        for line in (text or "").splitlines()
        if line.strip()
    ]


def _int(value, default=None):
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        return default


def parse_hours(value):
    try:
        hours = Decimal(str(value).replace(",", ".").strip())
    except (InvalidOperation, AttributeError):
        return None

    return hours if 0 < hours <= MAX_ESTIMATED_HOURS else None


def clean_item(raw):
    """Item do formulário (JSON do editor) no formato gravado."""
    raw = raw if isinstance(raw, dict) else {}
    stages = []

    for stage in raw.get("stages") or []:
        if not isinstance(stage, dict):
            continue

        kind = stage.get("default_kind") or None
        stages.append({
            "board_stage_id": str(stage.get("board_stage_id") or ""),
            "default_kind": kind,
            "default_user_id": (stage.get("default_user_id") or None) if kind == "user" else None,
            "default_product_id": (
                (stage.get("default_product_id") or None)
                if kind == "client_product" else None
            ),
            "days": _int(stage.get("days"), -1),
        })

    return {
        "title": " ".join(str(raw.get("title") or "").split()),
        "description": str(raw.get("description") or "").strip() or None,
        "board_id": str(raw.get("board_id") or ""),
        "task_type": str(raw.get("task_type") or ""),
        "priority": str(raw.get("priority") or "medium"),
        "estimated_hours": parse_hours(raw.get("estimated_hours")),
        "offset_days": _int(raw.get("offset_days"), -1),
        "checklist": "\n".join(checklist_lines(raw.get("checklist"))) or None,
        "stages": stages,
    }


def validate_model(name, items, boards):
    """Retorna a mensagem de erro ou None. `items` já passou por clean_item."""
    name = clean_name(name)

    if not name:
        return "Dê um nome ao modelo."

    if len(name) > MAX_MODEL_NAME_LENGTH:
        return f"O nome pode ter até {MAX_MODEL_NAME_LENGTH} caracteres."

    if not items:
        return "O modelo precisa de pelo menos uma tarefa."

    if len(items) > MAX_MODEL_ITEMS:
        return f"O modelo pode ter até {MAX_MODEL_ITEMS} tarefas."

    by_id = {board["id"]: board for board in boards}

    for number, item in enumerate(items, start=1):
        label = f"Na tarefa {number}"

        if not item["title"]:
            return f"{label}, escreva o título."

        if len(item["title"]) > MAX_TITLE_LENGTH:
            return f"{label}, o título pode ter até {MAX_TITLE_LENGTH} caracteres."

        if item["description"] and len(item["description"]) > MAX_DESCRIPTION_LENGTH:
            return f"{label}, a descrição pode ter até {MAX_DESCRIPTION_LENGTH} caracteres."

        board = by_id.get(item["board_id"])

        if not board or board["is_archived"]:
            return f"{label}, escolha o board."

        if item["task_type"] not in TASK_TYPES:
            return f"{label}, escolha o tipo."

        if item["priority"] not in TASK_PRIORITIES:
            return f"{label}, escolha a prioridade."

        if item["estimated_hours"] is None:
            return f"{label}, informe a estimativa de horas (até {MAX_ESTIMATED_HOURS})."

        if not 0 <= item["offset_days"] <= MAX_OFFSET_DAYS:
            return f"{label}, o prazo (D+) vai de 0 a {MAX_OFFSET_DAYS} dias úteis."

        lines = checklist_lines(item["checklist"])

        if len(lines) > MAX_SUBTASKS:
            return f"{label}, o checklist pode ter até {MAX_SUBTASKS} itens."

        if any(len(line) > MAX_SUBTASK_TITLE_LENGTH for line in lines):
            return (
                f"{label}, cada item do checklist pode ter até "
                f"{MAX_SUBTASK_TITLE_LENGTH} caracteres."
            )

        error = _validate_item_stages(item, board)

        if error:
            return f"{label}, {error}"

    return None


def _validate_item_stages(item, board):
    working = [stage for stage in board["stages"] if stage["kind"] != "final"]
    valid = {stage["id"]: stage for stage in working}
    chosen = {stage["board_stage_id"]: stage for stage in item["stages"]}

    if any(stage_id not in valid for stage_id in chosen):
        return "há uma etapa que não é deste board."

    if not working or working[0]["id"] not in chosen:
        first = working[0]["name"] if working else "primeira"
        return f"a etapa {first} (a primeira do board) não pode sair."

    seen_work = False

    for stage in working:
        config = chosen.get(stage["id"])

        if not config:
            continue

        if stage["kind"] == "approval" and not seen_work:
            return f"a etapa {stage['name']} é de aprovação e precisa de uma etapa de trabalho antes."

        seen_work = seen_work or stage["kind"] == "work"
        kind = config["default_kind"]

        if kind and kind not in fs.DEFAULT_KINDS:
            return f"responsável padrão inválido na etapa {stage['name']}."

        if kind == "user" and not config["default_user_id"]:
            return f"escolha a pessoa da etapa {stage['name']}."

        if kind == "client_product" and not config["default_product_id"]:
            return f"escolha o produto da etapa {stage['name']}."

        if not 0 <= config["days"] <= fs.MAX_STAGE_DAYS:
            return f"duração inválida na etapa {stage['name']}."

    return None


# ============================================================
# INICIAR (sem banco)
# ============================================================

def plan_run(model, boards, client, client_products, creator_id, start,
             active_user_ids=None):
    """
    As tarefas que o modelo vai criar para um cliente, a partir de
    `start`: prazo D+n, datas das etapas para trás a partir dele e os
    responsáveis padrão resolvidos (só pessoas ativas).
    """
    by_id = {board["id"]: board for board in boards}
    planned = []

    for item in model["items"]:
        board = by_id.get(item["board_id"])

        if not board:
            continue

        configs = {stage["board_stage_id"]: stage for stage in item["stages"]}
        included = [
            stage for stage in board["stages"]
            if stage["kind"] != "final" and stage["id"] in configs
        ]
        due = fs.add_business_days(start, item["offset_days"])
        dates = dict(zip(
            (stage["id"] for stage in included),
            fs.backward_dates([configs[s["id"]]["days"] for s in included], due),
        ))

        stages = []

        for stage in board["stages"]:
            config = configs.get(stage["id"])
            final = stage["kind"] == "final"
            responsible = None

            if config:
                responsible = fs.resolve_default(
                    config, client, client_products, creator_id
                )

                if active_user_ids is not None and responsible not in active_user_ids:
                    responsible = None

            day = dates.get(stage["id"])

            stages.append({
                "board_stage_id": stage["id"],
                "name": stage["name"],
                "kind": stage["kind"],
                "include": final or config is not None,
                "responsible_id": responsible,
                "planned_date": day.isoformat() if day else None,
            })

        planned.append({
            **item,
            "board": board,
            "due": due,
            "stages": stages,
            "checklist_items": checklist_lines(item["checklist"]),
        })

    return planned


def apply_run_form(planned, form):
    """
    O que quem inicia escolheu: run_<item>_include e
    run_<item>_<etapa>_responsible. Retorna (itens incluídos, erro).
    """
    chosen = []

    for item in planned:
        if form.get(f"run_{item['id']}_include") != "1":
            continue

        for stage in item["stages"]:
            if not stage["include"] or stage["kind"] == "final":
                continue

            field = f"run_{item['id']}_{stage['board_stage_id']}_responsible"

            if field in form:
                stage["responsible_id"] = (form.get(field) or "").strip() or None

        error = fs.validate_plan(item["stages"])

        if error:
            return None, f"{item['title']}: {error}"

        chosen.append(item)

    if not chosen:
        return None, "Escolha pelo menos uma tarefa do modelo."

    return chosen, None


# ============================================================
# BANCO
# ============================================================

def _serialize_model(row, items):
    return {
        "id": str(row["id"]),
        "name": row["name"],
        "description": row["description"],
        "is_archived": row["is_archived"],
        "items": items,
    }


def list_models(include_archived=True):
    with get_db_connection() as conn:
        with conn.cursor(row_factory=dict_row) as cur:
            cur.execute(
                """
                SELECT m.id, m.name, m.description, m.is_archived,
                       COUNT(i.id) AS item_count,
                       (SELECT COUNT(*) FROM task_model_runs r
                        WHERE r.model_id = m.id) AS run_count
                FROM task_models m
                LEFT JOIN task_model_items i ON i.model_id = m.id
                WHERE %(all)s OR NOT m.is_archived
                GROUP BY m.id
                ORDER BY m.is_archived, m.name
                """,
                {"all": include_archived},
            )
            rows = cur.fetchall()

    return [
        {
            "id": str(row["id"]),
            "name": row["name"],
            "description": row["description"],
            "is_archived": row["is_archived"],
            "item_count": row["item_count"],
            "run_count": row["run_count"],
        }
        for row in rows
    ]


def get_model(model_id):
    if not model_id:
        return None

    with get_db_connection() as conn:
        with conn.cursor(row_factory=dict_row) as cur:
            cur.execute(
                "SELECT id, name, description, is_archived FROM task_models WHERE id = %s",
                (model_id,),
            )
            row = cur.fetchone()

            if not row:
                return None

            cur.execute(
                """
                SELECT id, position, title, description, board_id, task_type,
                       priority, estimated_hours, offset_days, checklist
                FROM task_model_items
                WHERE model_id = %s
                ORDER BY position
                """,
                (model_id,),
            )
            item_rows = cur.fetchall()

            cur.execute(
                """
                SELECT s.item_id, s.board_stage_id, s.default_kind,
                       s.default_user_id, s.default_product_id, s.days
                FROM task_model_item_stages s
                JOIN task_model_items i ON i.id = s.item_id
                JOIN board_stages bs ON bs.id = s.board_stage_id
                WHERE i.model_id = %s
                ORDER BY bs.position
                """,
                (model_id,),
            )
            stage_rows = cur.fetchall()

    stages = {}

    for stage in stage_rows:
        stages.setdefault(str(stage["item_id"]), []).append({
            "board_stage_id": str(stage["board_stage_id"]),
            "default_kind": stage["default_kind"],
            "default_user_id": (
                str(stage["default_user_id"]) if stage["default_user_id"] else None
            ),
            "default_product_id": (
                str(stage["default_product_id"]) if stage["default_product_id"] else None
            ),
            "days": stage["days"],
        })

    items = [
        {
            "id": str(item["id"]),
            "title": item["title"],
            "description": item["description"],
            "board_id": str(item["board_id"]),
            "task_type": item["task_type"],
            "priority": item["priority"],
            "estimated_hours": item["estimated_hours"],
            "offset_days": item["offset_days"],
            "checklist": item["checklist"],
            "stages": stages.get(str(item["id"]), []),
        }
        for item in item_rows
    ]

    return _serialize_model(row, items)


def save_model(model_id, name, description, items, actor_id):
    """Cria ou substitui o modelo inteiro (itens e etapas)."""
    name = clean_name(name)
    description = (description or "").strip() or None

    with get_db_connection() as conn:
        with conn.cursor() as cur:
            if model_id:
                cur.execute(
                    """
                    UPDATE task_models
                    SET name = %s, description = %s, updated_at = now()
                    WHERE id = %s
                    """,
                    (name, description, model_id),
                )
                cur.execute(
                    "DELETE FROM task_model_items WHERE model_id = %s",
                    (model_id,),
                )
            else:
                cur.execute(
                    """
                    INSERT INTO task_models (name, description, created_by)
                    VALUES (%s, %s, %s)
                    RETURNING id
                    """,
                    (name, description, actor_id),
                )
                model_id = cur.fetchone()[0]

            for position, item in enumerate(items):
                cur.execute(
                    """
                    INSERT INTO task_model_items (
                        model_id, position, title, description, board_id,
                        task_type, priority, estimated_hours, offset_days,
                        checklist
                    )
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                    RETURNING id
                    """,
                    (
                        model_id, position, item["title"], item["description"],
                        item["board_id"], item["task_type"], item["priority"],
                        item["estimated_hours"], item["offset_days"],
                        item["checklist"],
                    ),
                )
                item_id = cur.fetchone()[0]

                for stage in item["stages"]:
                    cur.execute(
                        """
                        INSERT INTO task_model_item_stages (
                            item_id, board_stage_id, default_kind,
                            default_user_id, default_product_id, days
                        )
                        VALUES (%s, %s, %s, %s, %s, %s)
                        """,
                        (
                            item_id, stage["board_stage_id"],
                            stage["default_kind"], stage["default_user_id"],
                            stage["default_product_id"], stage["days"],
                        ),
                    )

        conn.commit()

    return str(model_id)


def duplicate_model(model, actor_id):
    return save_model(
        None, f"Cópia de {model['name']}"[:MAX_MODEL_NAME_LENGTH],
        model["description"], model["items"], actor_id,
    )


def set_model_archived(model_id, archived):
    with get_db_connection() as conn:
        conn.execute(
            "UPDATE task_models SET is_archived = %s, updated_at = now() WHERE id = %s",
            (archived, model_id),
        )
        conn.commit()


def delete_model(model_id):
    """As tarefas já criadas continuam; o registro do início fica sem modelo."""
    with get_db_connection() as conn:
        conn.execute("DELETE FROM task_models WHERE id = %s", (model_id,))
        conn.commit()


def start_model(model, chosen, client_id, start, actor_id, planning="planned",
                unplanned_reason=None):
    """
    Cria as tarefas escolhidas (plan_run + apply_run_form), numa
    transação. Retorna os ids criados.
    """
    created = []

    with get_db_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO task_model_runs (
                    model_id, model_name, client_id, start_date, created_by
                )
                VALUES (%s, %s, %s, %s, %s)
                RETURNING id
                """,
                (model["id"], model["name"], client_id, start, actor_id),
            )
            run_id = cur.fetchone()[0]

            for item in chosen:
                plan = item["stages"]
                first = next(
                    stage for stage in plan
                    if stage["include"] and stage["kind"] != "final"
                )
                first_day = fs._as_date(first["planned_date"])

                task_id = insert_task(cur, {
                    "client_id": client_id,
                    "assigned_to": first["responsible_id"],
                    "assignee_ids": [first["responsible_id"]],
                    "title": item["title"],
                    "description": item["description"],
                    "status": "pending",
                    "priority": item["priority"],
                    "task_type": item["task_type"],
                    "estimated_hours": item["estimated_hours"],
                    "due_date": fs.stage_due_datetime(first_day),
                    "planning": planning,
                    "unplanned_reason": (
                        unplanned_reason if planning == "unplanned" else None
                    ),
                    "requires_approval": False,
                    "approver_id": None,
                    "product_id": item["board"].get("product_id"),
                    "board_id": item["board_id"],
                    "planned_due_date": fs.planned_due(plan),
                }, actor_id)

                cur.execute(
                    "UPDATE tasks SET model_run_id = %s WHERE id = %s",
                    (run_id, task_id),
                )

                for position, title in enumerate(item["checklist_items"]):
                    cur.execute(
                        """
                        INSERT INTO task_subtasks (task_id, title, position, created_by)
                        VALUES (%s, %s, %s, %s)
                        """,
                        (task_id, title, position, actor_id),
                    )

                fs.insert_plan(cur, task_id, plan)
                _, stage = fs.sync_task(cur, task_id)
                fs._arrival_notice(
                    cur, {"id": task_id, "created_by": actor_id}, stage, actor_id
                )
                created.append(task_id)

        conn.commit()

    return created
