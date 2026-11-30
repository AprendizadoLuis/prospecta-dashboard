"""
Caixa de notificações: avisos de uma vez só, guardados até a pessoa ler.

  approval_requested   Fulano pediu sua aprovação     (para o aprovador)
  task_approved        Fulano aprovou sua tarefa      (para o responsável)
  task_rejected        Fulano devolveu sua tarefa     (para o responsável)
  task_completed       Fulano concluiu a tarefa       (para quem criou, no fim)
  stage_assigned       Fulano passou uma etapa para você
  stage_returned       Fulano devolveu uma etapa para você ajustar
  change_requested     Fulano pediu uma alteração (para o supervisor)
  change_approved      Fulano aprovou a alteração que você pediu
  change_rejected      Fulano recusou a alteração que você pediu

Os alertas dos clientes (sem saldo, KPI crítico) ficam em
notification_service.py: são calculados na hora e somem quando o
problema acaba. Os desta caixa ficam até serem lidos.

Um pedido de aprovação respondido (ou retirado) é marcado como lido
sozinho, para não ficar pendurado na caixa do aprovador.
"""

from psycopg.rows import dict_row

from services.auth_service import get_db_connection
from services.task_service import to_local

KINDS = {
    "approval_requested": {
        "label": "Pedido de aprovação",
        "verb": "pediu sua aprovação",
        "icon": "bi-patch-question",
        "tone": "info",
    },
    "task_approved": {
        "label": "Aprovada",
        "verb": "aprovou sua tarefa",
        "icon": "bi-patch-check",
        "tone": "success",
    },
    "task_rejected": {
        "label": "Devolvida",
        "verb": "devolveu sua tarefa para ajustes",
        "icon": "bi-arrow-counterclockwise",
        "tone": "warning",
    },
    "task_completed": {
        "label": "Concluída",
        "verb": "concluiu a tarefa",
        "icon": "bi-check2-circle",
        "tone": "success",
    },
    "stage_assigned": {
        "label": "Sua vez",
        "verb": "passou uma etapa da tarefa para você",
        "icon": "bi-arrow-right-circle",
        "tone": "info",
    },
    "stage_returned": {
        "label": "Devolvida",
        "verb": "devolveu uma etapa para você ajustar",
        "icon": "bi-arrow-counterclockwise",
        "tone": "warning",
    },
    # Ticket #8: pedidos de alteração (services/change_request_service.py).
    "change_requested": {
        "label": "Alteração pendente",
        "verb": "pediu uma alteração que precisa da sua aprovação",
        "icon": "bi-pencil-square",
        "tone": "info",
    },
    "change_approved": {
        "label": "Alteração aprovada",
        "verb": "aprovou a alteração que você pediu",
        "icon": "bi-check2-square",
        "tone": "success",
    },
    "change_rejected": {
        "label": "Alteração recusada",
        "verb": "recusou a alteração que você pediu",
        "icon": "bi-x-square",
        "tone": "warning",
    },
}

# Quantos avisos a aba mostra (os não lidos sempre aparecem).
RECENT_LIMIT = 30

# Quantos arquivados a lista de arquivados mostra.
ARCHIVED_LIMIT = 50


def notify(cur, user_id, actor_id, kind, task_id, detail=None):
    """
    Grava o aviso dentro da transação de quem chamou. Ninguém recebe
    aviso do que ele mesmo fez.
    """
    if not user_id or str(user_id) == str(actor_id):
        return

    # Um aviso que falha (ex.: migration ainda não aplicada) não pode
    # derrubar a ação principal: o savepoint desfaz só o aviso.
    cur.execute("SAVEPOINT notify")

    try:
        cur.execute(
            """
            INSERT INTO user_notifications (user_id, actor_id, kind, task_id, detail)
            VALUES (%s, %s, %s, %s, %s)
            """,
            (user_id, actor_id, kind, task_id, detail),
        )
    except Exception as exc:
        cur.execute("ROLLBACK TO SAVEPOINT notify")
        print(f"ERRO AO GRAVAR AVISO ({kind}): {exc}")
    else:
        cur.execute("RELEASE SAVEPOINT notify")


def mark_task_read(cur, task_id, kind):
    """Marca como lidos os avisos `kind` da tarefa, de qualquer pessoa."""
    cur.execute(
        """
        UPDATE user_notifications
        SET read_at = now()
        WHERE task_id = %s
          AND kind = %s
          AND read_at IS NULL
        """,
        (task_id, kind),
    )


def describe(kind, actor_name):
    info = KINDS.get(kind)
    verb = info["verb"] if info else "atualizou uma tarefa"

    return f"{actor_name or 'Alguém'} {verb}"


def _serialize(row):
    info = KINDS.get(row["kind"], {})

    return {
        "id": str(row["id"]),
        "kind": row["kind"],
        "label": info.get("label", ""),
        "icon": info.get("icon", "bi-bell"),
        "tone": info.get("tone", "info"),
        "text": describe(row["kind"], row["actor_name"]),
        "detail": row["detail"],
        "actor_name": row["actor_name"],
        "actor_avatar_url": row["actor_avatar_url"],
        "task_id": str(row["task_id"]) if row["task_id"] else None,
        "task_title": row["task_title"],
        "client_name": row["client_name"],
        "created_at": to_local(row["created_at"]),
        "is_read": row["read_at"] is not None,
        "is_archived": row.get("archived_at") is not None,
    }


_INBOX_SELECT = """
    SELECT
        n.id,
        n.kind,
        n.detail,
        n.task_id,
        n.created_at,
        n.read_at,
        n.archived_at,
        actor.name AS actor_name,
        actor.avatar_url AS actor_avatar_url,
        t.title AS task_title,
        c.name AS client_name
    FROM user_notifications n
    LEFT JOIN users actor ON actor.id = n.actor_id
    LEFT JOIN tasks t ON t.id = n.task_id
    LEFT JOIN clients c ON c.id = t.client_id
"""


def list_inbox(user_id, limit=RECENT_LIMIT):
    """
    Avisos não arquivados: todos os não lidos e, até `limit` no total,
    os lidos mais recentes.
    """
    with get_db_connection() as conn:
        with conn.cursor(row_factory=dict_row) as cur:
            cur.execute(
                _INBOX_SELECT + """
                WHERE n.user_id = %(user_id)s
                  AND n.archived_at IS NULL
                ORDER BY (n.read_at IS NULL) DESC, n.created_at DESC
                LIMIT GREATEST(
                    %(limit)s,
                    (
                        SELECT COUNT(*)
                        FROM user_notifications
                        WHERE user_id = %(user_id)s
                          AND read_at IS NULL
                          AND archived_at IS NULL
                    )
                )
                """,
                {"user_id": user_id, "limit": limit},
            )
            rows = cur.fetchall()

    return [_serialize(row) for row in rows]


def list_archived(user_id, limit=ARCHIVED_LIMIT):
    """Os avisos arquivados mais recentes."""
    with get_db_connection() as conn:
        with conn.cursor(row_factory=dict_row) as cur:
            cur.execute(
                _INBOX_SELECT + """
                WHERE n.user_id = %s
                  AND n.archived_at IS NOT NULL
                ORDER BY n.archived_at DESC, n.created_at DESC
                LIMIT %s
                """,
                (user_id, limit),
            )
            rows = cur.fetchall()

    return [_serialize(row) for row in rows]


def count_archived(user_id):
    with get_db_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT COUNT(*)
                FROM user_notifications
                WHERE user_id = %s AND archived_at IS NOT NULL
                """,
                (user_id,),
            )

            return cur.fetchone()[0]


def archive_notifications(user_id, notification_id=None, scope=None):
    """
    Arquiva um aviso (notification_id) ou vários: scope="read" arquiva os
    já lidos, scope="all" arquiva todos. Arquivar também marca como lido,
    para o contador do sino não contar o que a pessoa já tirou da frente.
    Devolve quantos foram arquivados.
    """
    if notification_id:
        condition, params = "id = %s", [notification_id]
    elif scope == "read":
        condition, params = "read_at IS NOT NULL", []
    elif scope == "all":
        condition, params = "TRUE", []
    else:
        return 0

    with get_db_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                f"""
                UPDATE user_notifications
                SET archived_at = now(),
                    read_at = COALESCE(read_at, now())
                WHERE user_id = %s
                  AND archived_at IS NULL
                  AND {condition}
                """,
                (user_id, *params),
            )
            archived = cur.rowcount

        conn.commit()

    return archived


def unarchive_notification(user_id, notification_id):
    """Volta o aviso para a lista principal (continua lido)."""
    with get_db_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                UPDATE user_notifications
                SET archived_at = NULL
                WHERE id = %s AND user_id = %s
                """,
                (notification_id, user_id),
            )
            restored = cur.rowcount

        conn.commit()

    return restored


def count_unread(user_id):
    with get_db_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT COUNT(*)
                FROM user_notifications
                WHERE user_id = %s AND read_at IS NULL
                """,
                (user_id,),
            )

            return cur.fetchone()[0]


def open_notification(user_id, notification_id):
    """
    Marca o aviso como lido e devolve o id da tarefa dele (ou None).
    Só funciona para avisos do próprio usuário.
    """
    with get_db_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                UPDATE user_notifications
                SET read_at = COALESCE(read_at, now())
                WHERE id = %s AND user_id = %s
                RETURNING task_id
                """,
                (notification_id, user_id),
            )
            row = cur.fetchone()

        conn.commit()

    if not row:
        return None

    return str(row[0]) if row[0] else None


def mark_all_read(user_id):
    with get_db_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                UPDATE user_notifications
                SET read_at = now()
                WHERE user_id = %s AND read_at IS NULL
                """,
                (user_id,),
            )
            updated = cur.rowcount

        conn.commit()

    return updated
