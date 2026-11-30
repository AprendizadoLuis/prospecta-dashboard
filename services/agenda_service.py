"""
Agenda: quanto tempo cada gestor dedica a cada cliente e a cada tipo
de tarefa, a partir dos eventos do Google Agenda.

Cada evento é classificado pelo TÍTULO:

  - Tipo de tarefa: o código entre colchetes, ex.: "[REC] ...".
    Também vale o código solto no começo do título ("REC - ...").
  - Cliente: um gatilho (texto) do cliente que apareça no título. O
    nome do cliente já vale como gatilho; outros podem ser cadastrados
    (ex.: "Sabrina" para a "Dra Sabrina Ribeiro").

A comparação ignora maiúsculas e acentos.
"""

import re
import unicodedata

from psycopg.rows import dict_row

from services.auth_service import get_db_connection
from services.settings_service import use_connection
from services.task_service import to_local

UNCLASSIFIED = "Sem classificação"
NO_CLIENT = "Sem cliente"
NO_CATEGORY = "Sem tipo"

MAX_CODE_LENGTH = 10
MAX_TRIGGER_LENGTH = 80

EVENT_LIST_LIMIT = 300


# ============================================================
# CLASSIFICAÇÃO (funções puras)
# ============================================================

def normalize(text):
    """Minúsculas, sem acentos e com espaços simples."""
    text = unicodedata.normalize("NFKD", text or "")
    text = "".join(char for char in text if not unicodedata.combining(char))

    return " ".join(text.lower().split())


def clean_code(value):
    """Código do tipo de tarefa: letras e números, em maiúsculas."""
    code = re.sub(r"[^A-Za-z0-9]", "", value or "").upper()

    if not code or len(code) > MAX_CODE_LENGTH:
        return None

    return code


def clean_trigger(value):
    """Gatilho do cliente como será guardado (ou None se for inválido)."""
    trigger = " ".join((value or "").split())

    # Gatilho curto demais casaria com quase qualquer título.
    if len(normalize(trigger)) < 3 or len(trigger) > MAX_TRIGGER_LENGTH:
        return None

    return trigger


def _word_pattern(text):
    """Casa o texto como palavra inteira ("ana" não casa com "mariana")."""
    return re.compile(r"(?<!\w)" + re.escape(text) + r"(?!\w)")


def build_classifier(categories, client_triggers):
    """
    Monta a função que classifica um título.

    categories:      [{"id", "code"}, ...]
    client_triggers: [{"client_id", "trigger"}, ...] (o nome do cliente
                     também deve vir aqui, como mais um gatilho)

    Retorna classify(título) -> (client_id | None, category_id | None).
    """
    category_patterns = []

    for category in categories:
        code = re.escape(normalize(category["code"]))

        category_patterns.append((
            category["id"],
            # "[rec]" em qualquer lugar, ou "rec" abrindo o título.
            re.compile(rf"\[\s*{code}\s*\]|^{code}(?!\w)"),
        ))

    # Gatilhos mais longos primeiro: "arte que vende cursos" ganha de
    # "arte que vende" quando os dois casam.
    triggers = sorted(
        (
            (normalize(item["trigger"]), item["client_id"])
            for item in client_triggers
            if normalize(item["trigger"])
        ),
        key=lambda item: len(item[0]),
        reverse=True,
    )

    trigger_patterns = [
        (_word_pattern(text), client_id) for text, client_id in triggers
    ]

    def classify(title):
        text = normalize(title)

        category_id = next(
            (
                category_id
                for category_id, pattern in category_patterns
                if pattern.search(text)
            ),
            None,
        )

        client_id = next(
            (
                client_id
                for pattern, client_id in trigger_patterns
                if pattern.search(text)
            ),
            None,
        )

        return client_id, category_id

    return classify


# ============================================================
# TIPOS DE TAREFA E GATILHOS
# ============================================================

def list_categories(conn=None, only_active=False):
    query = "SELECT id, name, code, is_active FROM agenda_categories"

    if only_active:
        query += " WHERE is_active = TRUE"

    query += " ORDER BY is_active DESC, code"

    with use_connection(conn) as active_conn:
        with active_conn.cursor(row_factory=dict_row) as cur:
            cur.execute(query)
            rows = cur.fetchall()

    return [
        {
            "id": str(row["id"]),
            "name": row["name"],
            "code": row["code"],
            "is_active": row["is_active"],
        }
        for row in rows
    ]


def save_category(code, name):
    """Cria o tipo de tarefa. Retorna False se o código já existir."""
    with get_db_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO agenda_categories (code, name)
                VALUES (%s, %s)
                ON CONFLICT (code) DO NOTHING
                RETURNING id
                """,
                (code, name),
            )
            created = cur.fetchone() is not None

        conn.commit()

    return created


def set_category_active(category_id, is_active):
    with get_db_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                UPDATE agenda_categories
                SET is_active = %s, updated_at = now()
                WHERE id = %s
                """,
                (is_active, category_id),
            )

        conn.commit()


def list_clients_with_triggers(conn=None):
    """Clientes (menos os arquivados) com os gatilhos de cada um."""
    with use_connection(conn) as active_conn:
        with active_conn.cursor(row_factory=dict_row) as cur:
            cur.execute("""
                SELECT
                    c.id,
                    c.name,
                    COALESCE(
                        json_agg(
                            json_build_object('id', t.id, 'trigger', t.trigger)
                            ORDER BY t.trigger
                        ) FILTER (WHERE t.id IS NOT NULL),
                        '[]'::json
                    ) AS triggers
                FROM clients c
                LEFT JOIN client_calendar_triggers t
                    ON t.client_id = c.id
                   AND t.is_active = TRUE
                WHERE c.status <> 'archived'
                GROUP BY c.id, c.name
                ORDER BY LOWER(c.name)
            """)
            rows = cur.fetchall()

    return [
        {
            "id": str(row["id"]),
            "name": row["name"],
            "triggers": [
                {"id": str(item["id"]), "trigger": item["trigger"]}
                for item in row["triggers"]
            ],
        }
        for row in rows
    ]


def add_client_trigger(client_id, trigger):
    """Retorna False se o cliente já tiver esse gatilho."""
    with get_db_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO client_calendar_triggers (client_id, trigger)
                VALUES (%s, %s)
                ON CONFLICT (client_id, trigger) DO NOTHING
                RETURNING id
                """,
                (client_id, trigger),
            )
            created = cur.fetchone() is not None

        conn.commit()

    return created


def delete_client_trigger(trigger_id):
    with get_db_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "DELETE FROM client_calendar_triggers WHERE id = %s",
                (trigger_id,),
            )

        conn.commit()


def load_classifier(conn=None):
    """Classificador com os tipos e gatilhos atuais do banco."""
    with use_connection(conn) as active_conn:
        categories = list_categories(active_conn, only_active=True)
        clients = list_clients_with_triggers(active_conn)

    triggers = []

    for client in clients:
        # O nome do cliente sempre vale como gatilho.
        triggers.append({"client_id": client["id"], "trigger": client["name"]})

        for item in client["triggers"]:
            triggers.append({
                "client_id": client["id"],
                "trigger": item["trigger"],
            })

    return build_classifier(categories, triggers)


def reclassify_events():
    """
    Reaplica os tipos e gatilhos atuais a todos os eventos já copiados.
    Chamado sempre que um tipo ou gatilho muda. Retorna quantos mudaram.
    """
    with get_db_connection() as conn:
        classify = load_classifier(conn)

        with conn.cursor() as cur:
            cur.execute(
                "SELECT id, title, client_id, category_id FROM calendar_events"
            )
            events = cur.fetchall()

            changes = []

            for event_id, title, client_id, category_id in events:
                new_client, new_category = classify(title)

                current = (
                    str(client_id) if client_id else None,
                    str(category_id) if category_id else None,
                )

                if current != (new_client, new_category):
                    changes.append((new_client, new_category, event_id))

            if changes:
                cur.executemany(
                    """
                    UPDATE calendar_events
                    SET client_id = %s, category_id = %s, updated_at = now()
                    WHERE id = %s
                    """,
                    changes,
                )

        conn.commit()

    return len(changes)


# ============================================================
# PAINEL
# ============================================================

def _hours(value):
    return round(float(value or 0), 2)


def _share(part, total):
    return part / total * 100 if total else 0


def get_agenda_panel(period, user_ids=None, client_ids=None, conn=None):
    """
    Tempo de agenda no período [period.start, period.end).

    user_ids / client_ids restringem aos gestores e clientes informados
    (None = todos).

    Retorna os totais, as horas por cliente (abertas por tipo de
    tarefa), por tipo, por gestor e a lista de eventos.
    """
    clauses = ["e.starts_at >= %(start)s", "e.starts_at < %(end)s"]
    params = {"start": period["start"], "end": period["end"]}

    if user_ids is not None:
        clauses.append("e.user_id = ANY(%(user_ids)s::uuid[])")
        params["user_ids"] = list(user_ids)

    if client_ids:
        clauses.append("e.client_id = ANY(%(client_ids)s::uuid[])")
        params["client_ids"] = list(client_ids)

    where = " AND ".join(clauses)

    with use_connection(conn) as active_conn:
        with active_conn.cursor(row_factory=dict_row) as cur:
            # Uma linha por gestor x cliente x tipo: as visões da tela
            # são somas diferentes dessas mesmas linhas.
            cur.execute(
                f"""
                SELECT
                    e.user_id,
                    u.name AS user_name,
                    e.client_id,
                    c.name AS client_name,
                    e.category_id,
                    cat.code AS category_code,
                    cat.name AS category_name,
                    COUNT(*) AS events,
                    SUM(
                        EXTRACT(EPOCH FROM (e.ends_at - e.starts_at)) / 3600
                    ) AS hours
                FROM calendar_events e
                JOIN users u ON u.id = e.user_id
                LEFT JOIN clients c ON c.id = e.client_id
                LEFT JOIN agenda_categories cat ON cat.id = e.category_id
                WHERE {where}
                GROUP BY
                    e.user_id, u.name, e.client_id, c.name,
                    e.category_id, cat.code, cat.name
                """,
                params,
            )
            cells = cur.fetchall()

            cur.execute(
                f"""
                SELECT
                    e.id,
                    e.title,
                    e.starts_at,
                    e.ends_at,
                    u.name AS user_name,
                    c.name AS client_name,
                    cat.code AS category_code,
                    EXTRACT(EPOCH FROM (e.ends_at - e.starts_at)) / 3600
                        AS hours
                FROM calendar_events e
                JOIN users u ON u.id = e.user_id
                LEFT JOIN clients c ON c.id = e.client_id
                LEFT JOIN agenda_categories cat ON cat.id = e.category_id
                WHERE {where}
                ORDER BY e.starts_at DESC
                LIMIT {EVENT_LIST_LIMIT}
                """,
                params,
            )
            event_rows = cur.fetchall()

    total_hours = sum(float(cell["hours"]) for cell in cells)
    total_events = sum(cell["events"] for cell in cells)

    clients = {}
    categories = {}
    gestores = {}

    for cell in cells:
        hours = float(cell["hours"])

        client_key = str(cell["client_id"]) if cell["client_id"] else None
        category_key = cell["category_code"]
        gestor_key = str(cell["user_id"])

        client = clients.setdefault(client_key, {
            "id": client_key,
            "name": cell["client_name"] or NO_CLIENT,
            "hours": 0.0,
            "events": 0,
            "by_category": {},
        })
        client["hours"] += hours
        client["events"] += cell["events"]
        client["by_category"][category_key] = (
            client["by_category"].get(category_key, 0.0) + hours
        )

        category = categories.setdefault(category_key, {
            "code": category_key,
            "name": cell["category_name"] or NO_CATEGORY,
            "hours": 0.0,
            "events": 0,
        })
        category["hours"] += hours
        category["events"] += cell["events"]

        gestor = gestores.setdefault(gestor_key, {
            "id": gestor_key,
            "name": cell["user_name"],
            "hours": 0.0,
            "events": 0,
            "client_hours": 0.0,
            "clients": set(),
        })
        gestor["hours"] += hours
        gestor["events"] += cell["events"]

        if client_key:
            gestor["client_hours"] += hours
            gestor["clients"].add(client_key)

    def finish(items):
        result = sorted(items, key=lambda item: item["hours"], reverse=True)

        for item in result:
            item["share"] = _share(item["hours"], total_hours)
            item["hours"] = _hours(item["hours"])

        return result

    # Clientes de verdade primeiro, por horas; "Sem cliente" por último.
    client_list = finish(clients.values())
    client_list.sort(key=lambda item: item["id"] is None)

    category_list = finish(categories.values())
    category_list.sort(key=lambda item: item["code"] is None)

    gestor_list = finish(gestores.values())

    for gestor in gestor_list:
        gestor["clients"] = len(gestor["clients"])
        gestor["client_share"] = _share(
            gestor["client_hours"], gestor["hours"]
        )
        gestor["client_hours"] = _hours(gestor["client_hours"])

    no_client = float(clients.get(None, {}).get("hours", 0))
    no_category = float(categories.get(None, {}).get("hours", 0))

    return {
        "total_hours": _hours(total_hours),
        "total_events": total_events,
        "clients_count": sum(1 for item in client_list if item["id"]),
        "client_hours": _hours(total_hours - no_client),
        "no_client_hours": _hours(no_client),
        "no_client_share": _share(no_client, total_hours),
        "no_category_hours": _hours(no_category),
        "no_category_share": _share(no_category, total_hours),
        "clients": client_list,
        "categories": category_list,
        "gestores": gestor_list,
        "events": [
            {
                "id": str(row["id"]),
                "title": row["title"],
                "starts_at": to_local(row["starts_at"]),
                "ends_at": to_local(row["ends_at"]),
                "user_name": row["user_name"],
                "client_name": row["client_name"],
                "category_code": row["category_code"],
                "hours": _hours(row["hours"]),
            }
            for row in event_rows
        ],
        "events_truncated": total_events > len(event_rows),
    }


def client_category_chart(panel, max_clients=12):
    """
    Dados do gráfico "horas por cliente, abertas por tipo de tarefa".

    Mesmo formato do gráfico de barras empilhadas de task_charts.js:
    {"gestores": [rótulos], "series": [{label, color_slot, data}]}.
    """
    clients = [client for client in panel["clients"] if client["hours"] > 0]
    clients = clients[:max_clients]

    series = []

    # A cor acompanha o tipo (posição fixa na lista), não o ranking.
    ordered = sorted(
        panel["categories"],
        key=lambda item: (item["code"] is None, item["code"] or ""),
    )

    for slot, category in enumerate(ordered):
        data = [
            round(client["by_category"].get(category["code"], 0.0), 2)
            for client in clients
        ]

        if any(data):
            series.append({
                "label": category["code"] or NO_CATEGORY,
                # Passando de 8 tipos, os demais ficam em cinza.
                "color_slot": slot if category["code"] else None,
                "data": data,
            })

    return {
        "gestores": [client["name"] for client in clients],
        "series": series,
    }
