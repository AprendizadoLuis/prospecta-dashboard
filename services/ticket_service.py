"""
Tickets: pedidos da equipe para o Prospecte OS (bugs, melhorias, novas
funcionalidades e dúvidas) e a fila do que vai ser implementado.

Fluxo:
  aberto        pedido novo, esperando a triagem do administrador
  na_fila       aceito; a ordem é definida pelo administrador
  em_andamento  sendo implementado agora
  concluido     entregue
  recusado      não vai ser feito (o motivo fica na linha do tempo)

Qualquer pessoa da equipe abre pedidos, comenta e enxerga a fila. Só o
administrador muda status e ordem. Quem pediu pode editar ou excluir o
próprio pedido enquanto ele ainda está "aberto".
"""

from datetime import datetime

from psycopg.rows import dict_row

from services import storage_service
from services.auth_service import get_db_connection
from services.screen_map import resolve_screen
from services.task_service import APP_TZ, to_local
from services.ticket_attachment_service import (
    BUCKET,
    read_attachment_ids,
    sync_attachments,
    ticket_storage_paths,
)

# ============================================================
# DOMÍNIO
# ============================================================

KINDS = {
    "bug": {"label": "Bug", "icon": "bi-bug"},
    "melhoria": {"label": "Melhoria", "icon": "bi-magic"},
    "nova_funcionalidade": {"label": "Nova funcionalidade", "icon": "bi-stars"},
    "duvida": {"label": "Dúvida", "icon": "bi-question-circle"},
}

URGENCIES = {
    "baixa": "Baixa",
    "media": "Média",
    "alta": "Alta",
}

STATUSES = {
    "aberto": {"label": "Novo", "icon": "bi-inbox"},
    "na_fila": {"label": "Na fila", "icon": "bi-list-ol"},
    "em_andamento": {"label": "Em andamento", "icon": "bi-gear-wide-connected"},
    "concluido": {"label": "Concluído", "icon": "bi-check2-circle"},
    "recusado": {"label": "Recusado", "icon": "bi-x-circle"},
}

# Status que ocupam um lugar na fila.
QUEUE_STATUSES = ("na_fila", "em_andamento")

# Status em que o pedido está encerrado.
CLOSED_STATUSES = ("concluido", "recusado")

# Abas da listagem: chave da URL -> (rótulo, status incluídos).
TABS = {
    "fila": ("Fila", QUEUE_STATUSES),
    "novos": ("Novos", ("aberto",)),
    "encerrados": ("Encerrados", CLOSED_STATUSES),
    "meus": ("Meus pedidos", tuple(STATUSES)),
}

DEFAULT_TAB = "fila"

MAX_TITLE_LENGTH = 150
MAX_TEXT_LENGTH = 5000


# ============================================================
# FORMULÁRIO
# ============================================================

def _clean(value, limit):
    return " ".join((value or "").split())[:limit]


def _clean_multiline(value, limit):
    return (value or "").strip()[:limit]


def read_ticket_form(form):
    """
    Lê e normaliza os campos do formulário de pedido. A tela vem já
    resolvida pela árvore (services/screen_map.py): `screen` é None sem
    tela escolhida; `screen_invalid` marca uma chave que não existe.
    """
    data = {
        "title": _clean(form.get("title"), MAX_TITLE_LENGTH),
        "description": _clean_multiline(form.get("description"), MAX_TEXT_LENGTH),
        "kind": (form.get("kind") or "").strip(),
        "urgency": (form.get("urgency") or "media").strip(),
        "screen_key": (form.get("screen_key") or "").strip(),
        "screen_note": (form.get("screen_note") or "").strip(),
        "screen": None,
        "screen_invalid": False,
        "attachment_ids": (
            read_attachment_ids(form) if hasattr(form, "getlist") else []
        ),
    }

    try:
        data["screen"] = resolve_screen(data["screen_key"], data["screen_note"])
    except ValueError:
        data["screen_invalid"] = True

    return data


def validate_ticket(data):
    """Mensagem de erro para mostrar no formulário, ou None."""
    if not data["title"]:
        return "Dê um título ao pedido."

    if data["kind"] not in KINDS:
        return "Escolha o tipo do pedido."

    if data["urgency"] not in URGENCIES:
        return "Escolha a urgência."

    if not data["description"]:
        return "Descreva o pedido: o que acontece e o que você esperava."

    if data.get("screen_invalid"):
        return "Essa tela não existe mais na lista. Escolha a tela de novo."

    return None


def read_comment(form):
    return _clean_multiline(form.get("body"), MAX_TEXT_LENGTH)


# ============================================================
# REGRAS
# ============================================================

def can_edit(ticket, user_id, admin):
    """O admin edita sempre; quem pediu, só antes da triagem."""
    if admin:
        return True

    return (
        ticket["status"] == "aberto"
        and ticket["author_id"] is not None
        and ticket["author_id"] == str(user_id)
    )


def status_fields(new_status, now):
    """
    Campos que mudam junto com o status, sem a posição na fila (que
    depende do banco): started_at na primeira vez em andamento,
    closed_at ao encerrar.
    """
    fields = {"status": new_status}

    if new_status == "em_andamento":
        fields["started_at"] = now

    if new_status in CLOSED_STATUSES:
        fields["closed_at"] = now
    else:
        fields["closed_at"] = None

    return fields


def queue_neighbor(ordered_ids, ticket_id, direction):
    """
    Vizinho com quem o pedido troca de lugar ao subir ("up") ou descer
    ("down") na fila. None quando já está na ponta ou fora da fila.
    """
    ticket_id = str(ticket_id)
    ordered_ids = [str(item) for item in ordered_ids]

    if ticket_id not in ordered_ids:
        return None

    index = ordered_ids.index(ticket_id)
    target = index - 1 if direction == "up" else index + 1

    if target < 0 or target >= len(ordered_ids):
        return None

    return ordered_ids[target]


def number_queue(tickets):
    """
    Marca a posição (1, 2, 3...) dos pedidos que esperam na fila, na
    ordem em que vieram. Os em andamento não contam.
    """
    position = 0

    for ticket in tickets:
        if ticket["status"] == "na_fila":
            position += 1
            ticket["queue_rank"] = position
        else:
            ticket["queue_rank"] = None

    return tickets


# ============================================================
# BANCO
# ============================================================

_TICKET_SELECT = """
    SELECT
        t.id,
        t.number,
        t.title,
        t.description,
        t.kind,
        t.urgency,
        t.status,
        t.queue_position,
        t.author_id,
        u.name AS author_name,
        u.avatar_url AS author_avatar_url,
        t.started_at,
        t.closed_at,
        t.created_at,
        t.updated_at,
        t.screen_key,
        t.screen_menu,
        t.screen_path,
        t.screen_note,
        (
            SELECT count(*)
            FROM ticket_comments c
            WHERE c.ticket_id = t.id AND c.status IS NULL
        ) AS comment_count,
        (
            SELECT count(*)
            FROM ticket_attachments a
            WHERE a.ticket_id = t.id
        ) AS attachment_count
    FROM tickets t
    LEFT JOIN users u ON u.id = t.author_id
"""


def _serialize_ticket(row):
    return {
        **row,
        "id": str(row["id"]),
        "author_id": str(row["author_id"]) if row["author_id"] else None,
        "kind_label": KINDS[row["kind"]]["label"],
        "kind_icon": KINDS[row["kind"]]["icon"],
        "urgency_label": URGENCIES[row["urgency"]],
        "status_label": STATUSES[row["status"]]["label"],
        "status_icon": STATUSES[row["status"]]["icon"],
        "started_at": to_local(row["started_at"]),
        "closed_at": to_local(row["closed_at"]),
        "created_at": to_local(row["created_at"]),
        "updated_at": to_local(row["updated_at"]),
    }


def list_tickets(tab, user_id, menu=None):
    """
    Pedidos de uma aba, já na ordem em que devem aparecer. `menu`:
    só os da tela com esse menu principal (screen_map).
    """
    _, statuses = TABS[tab]

    where = ["t.status = ANY(%s)"]
    params = [list(statuses)]

    if tab == "meus":
        where.append("t.author_id = %s")
        params.append(user_id)

    if menu:
        where.append("t.screen_menu = %s")
        params.append(menu)

    if tab == "fila":
        # Em andamento primeiro; depois a fila na ordem definida.
        order = (
            "(t.status <> 'em_andamento'), t.queue_position NULLS LAST, "
            "t.created_at"
        )
    elif tab == "encerrados":
        order = "t.closed_at DESC NULLS LAST, t.created_at DESC"
    elif tab == "novos":
        order = "t.created_at"
    else:
        order = "t.created_at DESC"

    query = (
        _TICKET_SELECT
        + " WHERE " + " AND ".join(where)
        + " ORDER BY " + order
    )

    with get_db_connection() as conn:
        with conn.cursor(row_factory=dict_row) as cur:
            cur.execute(query, params)
            rows = cur.fetchall()

    tickets = [_serialize_ticket(row) for row in rows]

    if tab == "fila":
        number_queue(tickets)

    return tickets


def count_by_tab(user_id, menu=None):
    """Quantos pedidos há em cada aba (com o mesmo filtro de menu)."""
    with get_db_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT
                    count(*) FILTER (WHERE status IN ('na_fila', 'em_andamento')),
                    count(*) FILTER (WHERE status = 'aberto'),
                    count(*) FILTER (WHERE status IN ('concluido', 'recusado')),
                    count(*) FILTER (WHERE author_id = %s)
                FROM tickets
                WHERE %s::text IS NULL OR screen_menu = %s
                """,
                (user_id, menu, menu),
            )
            fila, novos, encerrados, meus = cur.fetchone()

    return {
        "fila": fila,
        "novos": novos,
        "encerrados": encerrados,
        "meus": meus,
    }


def get_ticket(ticket_id):
    with get_db_connection() as conn:
        with conn.cursor(row_factory=dict_row) as cur:
            cur.execute(_TICKET_SELECT + " WHERE t.id = %s", (ticket_id,))
            row = cur.fetchone()

            if not row:
                return None

            ticket = _serialize_ticket(row)

            # Posição atual na fila (só para quem está esperando).
            ticket["queue_rank"] = None

            if ticket["status"] == "na_fila":
                cur.execute(
                    """
                    SELECT count(*) + 1 AS rank
                    FROM tickets
                    WHERE status = 'na_fila'
                      AND (queue_position, created_at) < (%s, %s)
                    """,
                    (row["queue_position"], row["created_at"]),
                )
                ticket["queue_rank"] = cur.fetchone()["rank"]

    return ticket


def list_comments(ticket_id):
    with get_db_connection() as conn:
        with conn.cursor(row_factory=dict_row) as cur:
            cur.execute(
                """
                SELECT
                    c.id,
                    c.body,
                    c.status,
                    c.created_at,
                    c.author_id,
                    u.name AS author_name,
                    u.avatar_url AS author_avatar_url
                FROM ticket_comments c
                LEFT JOIN users u ON u.id = c.author_id
                WHERE c.ticket_id = %s
                ORDER BY c.created_at
                """,
                (ticket_id,),
            )
            rows = cur.fetchall()

    return [
        {
            **row,
            "id": str(row["id"]),
            "author_id": str(row["author_id"]) if row["author_id"] else None,
            "status_label": (
                STATUSES[row["status"]]["label"] if row["status"] else None
            ),
            "created_at": to_local(row["created_at"]),
        }
        for row in rows
    ]


def screen_columns(data):
    """(screen_key, screen_menu, screen_path, screen_note) para gravar."""
    screen = data.get("screen")

    if not screen:
        return None, None, None, None

    return screen["key"], screen["menu"], screen["path"], screen["note"]


def create_ticket(data, author_id):
    with get_db_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO tickets (
                    title, description, kind, urgency, author_id,
                    screen_key, screen_menu, screen_path, screen_note
                )
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                RETURNING id
                """,
                (
                    data["title"],
                    data["description"],
                    data["kind"],
                    data["urgency"],
                    author_id,
                    *screen_columns(data),
                ),
            )
            ticket_id = str(cur.fetchone()[0])

            sync_attachments(
                cur, ticket_id, data.get("attachment_ids", []), author_id
            )

        conn.commit()

    return ticket_id


def update_ticket(ticket_id, data, user_id):
    """Salva o pedido e deixa nele exatamente os anexos do formulário."""
    with get_db_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                UPDATE tickets
                SET title = %s,
                    description = %s,
                    kind = %s,
                    urgency = %s,
                    screen_key = %s,
                    screen_menu = %s,
                    screen_path = %s,
                    screen_note = %s,
                    updated_at = now()
                WHERE id = %s
                """,
                (
                    data["title"],
                    data["description"],
                    data["kind"],
                    data["urgency"],
                    *screen_columns(data),
                    ticket_id,
                ),
            )

            removed = sync_attachments(
                cur, ticket_id, data.get("attachment_ids", []), user_id
            )

        conn.commit()

    storage_service.delete_objects(BUCKET, removed)


def delete_ticket(ticket_id):
    with get_db_connection() as conn:
        with conn.cursor() as cur:
            paths = ticket_storage_paths(cur, ticket_id)
            cur.execute("DELETE FROM tickets WHERE id = %s", (ticket_id,))

        conn.commit()

    storage_service.delete_objects(BUCKET, paths)


def add_comment(ticket_id, author_id, body):
    with get_db_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO ticket_comments (ticket_id, author_id, body)
                VALUES (%s, %s, %s)
                """,
                (ticket_id, author_id, body),
            )
            cur.execute(
                "UPDATE tickets SET updated_at = now() WHERE id = %s",
                (ticket_id,),
            )

        conn.commit()


def change_status(ticket, new_status, actor_id, note=None):
    """
    Muda o status, acerta a posição na fila e registra a mudança (com o
    recado opcional) na linha do tempo do pedido.
    """
    now = datetime.now(APP_TZ)
    fields = status_fields(new_status, now)

    with get_db_connection() as conn:
        with conn.cursor() as cur:
            # Trava a fila para duas mudanças ao mesmo tempo não pegarem
            # a mesma posição.
            cur.execute("LOCK TABLE tickets IN SHARE ROW EXCLUSIVE MODE")

            if new_status in QUEUE_STATUSES:
                if ticket["queue_position"] is None:
                    # Entra no fim da fila.
                    cur.execute(
                        """
                        SELECT COALESCE(max(queue_position), 0) + 1
                        FROM tickets
                        WHERE status IN ('na_fila', 'em_andamento')
                        """
                    )
                    fields["queue_position"] = cur.fetchone()[0]
            else:
                fields["queue_position"] = None

            # started_at guarda só a primeira vez em andamento.
            assignments = []
            values = []

            for column, value in fields.items():
                if column == "started_at":
                    assignments.append("started_at = COALESCE(started_at, %s)")
                else:
                    assignments.append(f"{column} = %s")
                values.append(value)

            cur.execute(
                f"""
                UPDATE tickets
                SET {", ".join(assignments)}, updated_at = now()
                WHERE id = %s
                """,
                (*values, ticket["id"]),
            )

            cur.execute(
                """
                INSERT INTO ticket_comments (ticket_id, author_id, body, status)
                VALUES (%s, %s, %s, %s)
                """,
                (ticket["id"], actor_id, note or None, new_status),
            )

        conn.commit()


def move_in_queue(ticket_id, direction):
    """
    Sobe ou desce um pedido na fila, trocando de lugar com o vizinho.
    Devolve False quando ele já está na ponta.
    """
    with get_db_connection() as conn:
        with conn.cursor() as cur:
            cur.execute("LOCK TABLE tickets IN SHARE ROW EXCLUSIVE MODE")

            cur.execute(
                """
                SELECT id, queue_position
                FROM tickets
                WHERE status = 'na_fila'
                ORDER BY queue_position NULLS LAST, created_at
                """
            )
            rows = cur.fetchall()

            ids = [str(row[0]) for row in rows]
            neighbor = queue_neighbor(ids, ticket_id, direction)

            if neighbor is None:
                conn.rollback()
                return False

            # Renumera a fila inteira com a troca feita: assim posições
            # repetidas ou buracos antigos se resolvem sozinhos.
            a, b = ids.index(str(ticket_id)), ids.index(neighbor)
            ids[a], ids[b] = ids[b], ids[a]

            # Os em andamento ficam com as primeiras posições.
            cur.execute(
                """
                SELECT COALESCE(max(queue_position), 0)
                FROM tickets
                WHERE status = 'em_andamento'
                """
            )
            start = cur.fetchone()[0]

            for offset, item in enumerate(ids, start=1):
                cur.execute(
                    "UPDATE tickets SET queue_position = %s WHERE id = %s",
                    (start + offset, item),
                )

        conn.commit()

    return True
