"""
Produtos dos clientes.

O catálogo (products) é editado em Configurações. Cada cliente marca
os produtos que contratou e quem é o responsável por cada um
(client_products).

Produto com uses_client_manager (gestão de tráfego pago) não tem
responsável próprio: vale o gestor do cliente, que já existe no
cadastro. Assim os dois nunca ficam diferentes.

default_role: o produto que já vem marcado quando alguém desse tipo
de usuário (users.role) cria uma tarefa. Ex.: social_media -> Social
media. Cada tipo tem no máximo um produto padrão.
"""

from psycopg.rows import dict_row

from services.auth_service import get_db_connection

MAX_PRODUCT_NAME_LENGTH = 80

# Cor da etiqueta do produto na lista e no Kanban (static/css/tasks.css,
# .task-product-tone-*). Tráfego e social têm cor fixa; os outros pegam
# uma das demais, sempre a mesma para o mesmo produto.
_FIXED_TONES = (("tráfego", "traffic"), ("trafego", "traffic"), ("social", "social"))
_OTHER_TONES = ("green", "amber", "violet", "teal", "slate")


def product_tone(name, product_id=None):
    lowered = (name or "").lower()

    for word, tone in _FIXED_TONES:
        if word in lowered:
            return tone

    key = str(product_id or lowered)
    return _OTHER_TONES[sum(key.encode("utf-8")) % len(_OTHER_TONES)]


def _serialize_product(row):
    return {
        "id": str(row["id"]),
        "name": row["name"],
        "uses_client_manager": row["uses_client_manager"],
        "is_active": row["is_active"],
        "default_role": row.get("default_role"),
        "client_count": row.get("client_count", 0),
    }


def list_products(include_inactive=False):
    """Catálogo na ordem da tela. Com include_inactive, conta os clientes."""
    with get_db_connection() as conn:
        with conn.cursor(row_factory=dict_row) as cur:
            cur.execute(
                """
                SELECT
                    p.id,
                    p.name,
                    p.uses_client_manager,
                    p.is_active,
                    p.default_role,
                    (
                        SELECT COUNT(*)
                        FROM client_products cp
                        WHERE cp.product_id = p.id
                    ) AS client_count
                FROM products p
                WHERE %(all)s OR p.is_active
                ORDER BY p.is_active DESC, p.sort_order, lower(p.name)
                """,
                {"all": bool(include_inactive)},
            )
            rows = cur.fetchall()

    return [_serialize_product(row) for row in rows]


def clean_product_name(value):
    """Nome sem espaços sobrando, ou None se for inválido."""
    name = " ".join((value or "").split())

    if not name or len(name) > MAX_PRODUCT_NAME_LENGTH:
        return None

    return name


def create_product(name, uses_client_manager=False):
    """Retorna None, ou a mensagem de erro se o nome já existe."""
    with get_db_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT 1 FROM products WHERE lower(name) = lower(%s)",
                (name,),
            )

            if cur.fetchone():
                return "Já existe um produto com esse nome."

            cur.execute(
                """
                INSERT INTO products (name, uses_client_manager, sort_order)
                VALUES (
                    %s,
                    %s,
                    (SELECT COALESCE(MAX(sort_order), 0) + 1 FROM products)
                )
                """,
                (name, bool(uses_client_manager)),
            )

        conn.commit()

    return None


def update_product(product_id, name, uses_client_manager, is_active,
                   default_role=None):
    """
    Retorna None, ou a mensagem de erro. Um tipo de usuário tem um só
    produto padrão: escolher aqui tira o tipo do produto que o tinha.
    """
    with get_db_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT 1 FROM products
                WHERE lower(name) = lower(%s) AND id <> %s
                """,
                (name, product_id),
            )

            if cur.fetchone():
                return "Já existe um produto com esse nome."

            if default_role:
                cur.execute(
                    """
                    UPDATE products SET default_role = NULL
                    WHERE default_role = %s AND id <> %s
                    """,
                    (default_role, product_id),
                )

            cur.execute(
                """
                UPDATE products
                SET
                    name = %s,
                    uses_client_manager = %s,
                    is_active = %s,
                    default_role = %s
                WHERE id = %s
                """,
                (
                    name,
                    bool(uses_client_manager),
                    bool(is_active),
                    default_role or None,
                    product_id,
                ),
            )

            if cur.rowcount == 0:
                return "Produto não encontrado."

        conn.commit()

    return None


# ============================================================
# PRODUTOS DE CADA CLIENTE
# ============================================================

def list_client_products(client_id=None):
    """
    {client_id: [produto, ...]} com o responsável já resolvido: em
    produto de gestão de tráfego, o gestor do cliente.
    """
    query = """
        SELECT
            cp.client_id,
            p.id AS product_id,
            p.name,
            p.uses_client_manager,
            p.is_active,
            CASE
                WHEN p.uses_client_manager THEN c.responsible_user_id
                ELSE cp.responsible_user_id
            END AS responsible_user_id,
            u.name AS responsible_name
        FROM client_products cp
        JOIN products p ON p.id = cp.product_id
        JOIN clients c ON c.id = cp.client_id
        LEFT JOIN users u ON u.id = CASE
            WHEN p.uses_client_manager THEN c.responsible_user_id
            ELSE cp.responsible_user_id
        END
    """
    params = ()

    if client_id:
        query += " WHERE cp.client_id = %s"
        params = (client_id,)

    query += " ORDER BY p.sort_order, lower(p.name)"

    with get_db_connection() as conn:
        with conn.cursor(row_factory=dict_row) as cur:
            cur.execute(query, params)
            rows = cur.fetchall()

    result = {}

    for row in rows:
        result.setdefault(str(row["client_id"]), []).append({
            "id": str(row["product_id"]),
            "name": row["name"],
            "uses_client_manager": row["uses_client_manager"],
            "is_active": row["is_active"],
            "responsible_user_id": (
                str(row["responsible_user_id"])
                if row["responsible_user_id"]
                else None
            ),
            "responsible_name": row["responsible_name"],
        })

    return result


def parse_client_products(form, products, valid_user_ids):
    """
    Lê do formulário os produtos marcados:
      product_<id>              caixa marcada
      product_responsible_<id>  responsável (vazio = sem responsável)

    Retorna ({product_id: responsible_user_id ou None}, erro). Só olha
    os produtos do catálogo ativo.
    """
    selected = {}

    for product in products:
        if form.get(f"product_{product['id']}") != "1":
            continue

        responsible = None

        if not product["uses_client_manager"]:
            responsible = (
                form.get(f"product_responsible_{product['id']}") or ""
            ).strip() or None

            if responsible and responsible not in valid_user_ids:
                return None, f"Responsável inválido em {product['name']}."

        selected[product["id"]] = responsible

    return selected, None


def replace_client_products(cur, client_id, selected, active_product_ids):
    """
    Grava os produtos do cliente dentro da transação de quem chamou.
    Só mexe nos produtos ativos: um produto desativado que o cliente já
    tinha continua com ele.
    """
    cur.execute(
        """
        DELETE FROM client_products
        WHERE client_id = %s
          AND product_id = ANY(%s::uuid[])
        """,
        (client_id, list(active_product_ids)),
    )

    for product_id, responsible in selected.items():
        cur.execute(
            """
            INSERT INTO client_products (client_id, product_id, responsible_user_id)
            VALUES (%s, %s, %s)
            """,
            (client_id, product_id, responsible),
        )
