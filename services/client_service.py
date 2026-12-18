import os

from dotenv import load_dotenv

from services.auth_service import get_db_connection
from services.product_service import replace_client_products


load_dotenv()


CLIENT_STATUSES = {"draft", "active", "paused", "archived"}


CLIENT_COLUMNS = """
    c.id,
    c.name,
    c.legal_name,
    c.document,
    c.contact_name,
    c.contact_email,
    c.contact_phone,
    c.website,
    c.segment,
    c.notes,
    c.status,
    c.is_active,
    c.meta_connection_status,
    c.meta_last_synced_at,
    c.responsible_user_id,
    u.name AS responsible_name,
    c.avatar_url,
    c.kpi_type,
    c.kpi_target,
    c.meta_monthly_budget,
    c.google_monthly_budget,
    c.optimization_weekday
"""


def _serialize_client(row):
    if not row:
        return None

    return {
        "id": str(row[0]),
        "name": row[1],
        "legal_name": row[2],
        "document": row[3],
        "contact_name": row[4],
        "contact_email": row[5],
        "contact_phone": row[6],
        "website": row[7],
        "segment": row[8],
        "notes": row[9],
        "status": row[10],
        "is_active": row[11],
        "meta_connection_status": row[12],
        "meta_last_synced_at": row[13],
        "responsible_user_id": str(row[14]) if row[14] else None,
        "responsible_name": row[15],
        "avatar_url": row[16],
        "kpi_type": row[17],
        "kpi_target": row[18],
        "meta_monthly_budget": row[19],
        "google_monthly_budget": row[20],
        "optimization_weekday": row[21],
    }


def list_clients():
    with get_db_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                f"""
                SELECT {CLIENT_COLUMNS}
                FROM clients c
                LEFT JOIN users u
                    ON u.id = c.responsible_user_id
                ORDER BY
                    CASE c.status
                        WHEN 'active' THEN 1
                        WHEN 'draft' THEN 2
                        WHEN 'paused' THEN 3
                        ELSE 4
                    END,
                    c.name
                """
            )
            rows = cur.fetchall()

    return [_serialize_client(row) for row in rows]


def get_client(client_id):
    with get_db_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                f"""
                SELECT {CLIENT_COLUMNS}
                FROM clients c
                LEFT JOIN users u
                    ON u.id = c.responsible_user_id
                WHERE c.id = %s
                """,
                (client_id,),
            )

            return _serialize_client(cur.fetchone())


def save_client(data, client_id=None, products=None):
    """
    Salva apenas os dados pequenos do cliente.

    A foto NÃO é recebida aqui. O navegador envia a imagem diretamente
    ao Supabase Storage e envia somente a URL pública neste formulário.
    Isso evita o limite de payload da Vercel.

    products: (selecionados, ids dos produtos ativos), de
    product_service.parse_client_products. Gravados na mesma transação.
    """

    values = (
        data["name"],
        data["legal_name"],
        data["document"],
        data["contact_name"],
        data["contact_email"],
        data["contact_phone"],
        data["website"],
        data["segment"],
        data["notes"],
        data["status"],
        data.get("responsible_user_id") or None,
        data.get("avatar_url") or None,
        data.get("kpi_type") or "conversations",
        data.get("kpi_target") or None,
        data.get("meta_monthly_budget"),
        data.get("google_monthly_budget"),
        data.get("optimization_weekday"),
    )

    with get_db_connection() as conn:
        with conn.cursor() as cur:

            if client_id:
                cur.execute(
                    """
                    UPDATE clients
                    SET
                        name = %s,
                        legal_name = %s,
                        document = %s,
                        contact_name = %s,
                        contact_email = %s,
                        contact_phone = %s,
                        website = %s,
                        segment = %s,
                        notes = %s,
                        status = %s,
                        responsible_user_id = %s,
                        avatar_url = %s,
                        kpi_type = %s,
                        kpi_target = %s,
                        meta_monthly_budget = %s,
                        google_monthly_budget = %s,
                        optimization_weekday = %s
                    WHERE id = %s
                    RETURNING id
                    """,
                    values + (client_id,),
                )

            else:
                cur.execute(
                    """
                    INSERT INTO clients (
                        name,
                        legal_name,
                        document,
                        contact_name,
                        contact_email,
                        contact_phone,
                        website,
                        segment,
                        notes,
                        status,
                        responsible_user_id,
                        avatar_url,
                        kpi_type,
                        kpi_target,
                        meta_monthly_budget,
                        google_monthly_budget,
                        optimization_weekday
                    )
                    VALUES (
                        %s, %s, %s, %s, %s, %s, %s, %s,
                        %s, %s, %s, %s, %s, %s, %s, %s, %s
                    )
                    RETURNING id
                    """,
                    values,
                )

            row = cur.fetchone()

            if row and products is not None:
                selected, active_ids = products
                replace_client_products(cur, row[0], selected, active_ids)

        conn.commit()

    return str(row[0]) if row else None


def count_tasks_by_client():
    """{client_id: quantidade de tarefas}, arquivadas incluídas."""
    with get_db_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT client_id, count(*) FROM tasks GROUP BY client_id"
            )
            rows = cur.fetchall()

    return {str(client_id): total for client_id, total in rows}


def delete_client(client_id):
    """
    Remove o cliente e tudo o que é dele, tarefas inclusive.

    A chave tasks -> clients é RESTRICT no banco, para nenhuma tarefa
    sumir sem querer; por isso as tarefas são apagadas aqui, de forma
    explícita, na mesma transação. Comentários, subtarefas, pessoas e
    avisos das tarefas vão junto (ON DELETE CASCADE).
    """
    with get_db_connection() as conn:
        with conn.cursor() as cur:
            cur.execute("DELETE FROM tasks WHERE client_id = %s", (client_id,))

            cur.execute(
                """
                DELETE FROM clients
                WHERE id = %s
                RETURNING id
                """,
                (client_id,),
            )

            row = cur.fetchone()

        conn.commit()

    return bool(row)
