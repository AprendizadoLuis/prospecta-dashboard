"""
Subtarefas: a checklist dentro da tarefa.

As subtarefas de cada tarefa já vêm no SELECT das tarefas
(task_service._TASK_SELECT usa SUBTASKS_JSON_SQL). Aqui ficam as regras
e a gravação. Marcar uma subtarefa não mexe no status da tarefa.
"""

from psycopg.rows import dict_row

from services.auth_service import get_db_connection


MAX_SUBTASK_TITLE_LENGTH = 255

MAX_SUBTASKS = 100


# Subconsulta do SELECT das tarefas (t é a tarefa). A data de conclusão
# já sai no horário de Brasília, pronta para a dica do item.
SUBTASKS_JSON_SQL = """
    (
        SELECT COALESCE(
            json_agg(
                json_build_object(
                    'id', s.id,
                    'title', s.title,
                    'done', s.is_done,
                    'client_id', s.client_id,
                    'client_name', sc.name,
                    'client_avatar_url', sc.avatar_url,
                    'done_by_name', sd.name,
                    'done_label', to_char(
                        s.done_at AT TIME ZONE 'America/Sao_Paulo',
                        'DD/MM/YYYY "às" HH24:MI'
                    )
                )
                ORDER BY s.position, s.created_at
            ),
            '[]'::json
        )
        FROM task_subtasks s
        LEFT JOIN clients sc ON sc.id = s.client_id
        LEFT JOIN users sd ON sd.id = s.done_by
        WHERE s.task_id = t.id
    )
"""


def serialize_subtasks(items):
    """Subtarefas como a tela usa (ids em texto, concluída em bool)."""
    return [
        {
            "id": str(item["id"]),
            "title": item["title"],
            "done": bool(item["done"]),
            "client_id": str(item["client_id"]) if item.get("client_id") else None,
            "client_name": item.get("client_name"),
            "client_avatar_url": item.get("client_avatar_url"),
            "done_by_name": item.get("done_by_name"),
            "done_label": item.get("done_label"),
        }
        for item in items or []
    ]


def subtask_counts(subtasks):
    """(concluídas, total)"""
    return sum(1 for item in subtasks if item["done"]), len(subtasks)


def clean_subtask_title(value):
    """Título sem espaços sobrando, ou None se vazio ou longo demais."""
    text = " ".join((value or "").split())

    if not text or len(text) > MAX_SUBTASK_TITLE_LENGTH:
        return None

    return text


def split_subtask_titles(value):
    """
    Uma subtarefa por linha (colar uma lista cria várias de uma vez).
    Linhas vazias ficam de fora. Retorna (títulos, erro).
    """
    lines = [line for line in (value or "").splitlines() if line.strip()]
    titles = [clean_subtask_title(line) for line in lines]

    if not titles:
        return [], "Escreva a subtarefa."

    if None in titles:
        return [], (
            f"Cada subtarefa aceita até {MAX_SUBTASK_TITLE_LENGTH} caracteres."
        )

    return titles, None


# ============================================================
# GRAVAÇÃO
# ============================================================

def list_subtasks(task_id):
    with get_db_connection() as conn:
        with conn.cursor(row_factory=dict_row) as cur:
            cur.execute(
                "SELECT " + SUBTASKS_JSON_SQL + " AS subtasks "
                "FROM tasks t WHERE t.id = %s",
                (task_id,),
            )
            row = cur.fetchone()

    return serialize_subtasks(row["subtasks"] if row else [])


def add_subtasks(task_id, items, actor_id):
    """
    Acrescenta no fim da lista. items: [(título, client_id ou None)].
    """
    with get_db_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT COALESCE(MAX(position), -1)
                FROM task_subtasks
                WHERE task_id = %s
                """,
                (task_id,),
            )
            position = cur.fetchone()[0]

            for title, client_id in items:
                position += 1
                cur.execute(
                    """
                    INSERT INTO task_subtasks (
                        task_id, title, client_id, position, created_by
                    )
                    VALUES (%s, %s, %s, %s, %s)
                    """,
                    (task_id, title, client_id, position, actor_id),
                )

        conn.commit()


def set_subtask_done(task_id, subtask_id, done, actor_id):
    """Marca ou desmarca. Quem marcou e quando só mudam ao marcar."""
    with get_db_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                UPDATE task_subtasks
                SET
                    done_at = CASE
                        WHEN NOT %(done)s THEN NULL
                        WHEN is_done THEN done_at
                        ELSE now()
                    END,
                    done_by = CASE
                        WHEN NOT %(done)s THEN NULL
                        WHEN is_done THEN done_by
                        ELSE %(actor_id)s::uuid
                    END,
                    is_done = %(done)s
                WHERE id = %(subtask_id)s AND task_id = %(task_id)s
                """,
                {
                    "done": bool(done),
                    "actor_id": actor_id,
                    "subtask_id": subtask_id,
                    "task_id": task_id,
                },
            )
            changed = cur.rowcount > 0

        conn.commit()

    return changed


def rename_subtask(task_id, subtask_id, title):
    with get_db_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                UPDATE task_subtasks
                SET title = %s
                WHERE id = %s AND task_id = %s
                """,
                (title, subtask_id, task_id),
            )
            changed = cur.rowcount > 0

        conn.commit()

    return changed


def delete_subtask(task_id, subtask_id):
    with get_db_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "DELETE FROM task_subtasks WHERE id = %s AND task_id = %s",
                (subtask_id, task_id),
            )
            changed = cur.rowcount > 0

        conn.commit()

    return changed
