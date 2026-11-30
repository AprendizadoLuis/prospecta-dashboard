from werkzeug.security import (
    check_password_hash,
    generate_password_hash
)

import os
import time

import psycopg
from psycopg_pool import ConnectionPool


# ============================================================
# CONEXÕES COM O BANCO
#
# Abrir uma conexão custa várias idas e voltas até o banco (rede, TLS,
# login) e uma página fazia várias. O pool guarda as conexões abertas e
# as reaproveita: entre as funções da mesma página e entre as páginas
# seguintes, enquanto o servidor estiver ativo.
#
# Para quem usa, nada muda: `with get_db_connection() as conn:` continua
# sendo uma transação própria (confirma no fim, desfaz se der erro). A
# diferença é que, ao sair, a conexão volta para o pool em vez de fechar.
#
# Limites conservadores para não esgotar as conexões do Supabase:
# poucas por servidor e fechadas depois de um minuto paradas.
# DB_POOL=0 desliga o pool (volta a abrir uma conexão por uso).
# ============================================================

_pool = None

# Quando cada conexão voltou ao pool (pelo id do objeto).
_returned_at = {}

# Conexão usada há pouco está viva: só confere a que ficou parada.
CHECK_AFTER_IDLE_SECONDS = 30


def _check_if_idle(conn):
    returned = _returned_at.get(id(conn))

    if returned is None or time.monotonic() - returned > CHECK_AFTER_IDLE_SECONDS:
        ConnectionPool.check_connection(conn)


def _get_pool(database_url):
    global _pool

    if _pool is None:
        kwargs = {}

        # O pooler em modo transação (porta 6543) não aceita prepared
        # statements, que o psycopg cria sozinho em consultas repetidas.
        if ":6543" in database_url:
            kwargs["prepare_threshold"] = None

        _pool = ConnectionPool(
            database_url,
            min_size=0,
            max_size=int(os.getenv("DB_POOL_MAX_SIZE", "3")),
            max_idle=60,
            max_lifetime=30 * 60,
            timeout=20,
            # Conexão parada pode ter sido derrubada (servidor dormindo,
            # pooler reiniciado): confere antes de entregar.
            check=_check_if_idle,
            kwargs=kwargs,
            name="prospecte",
            open=True,
        )

    return _pool


class _PooledConnection:
    """
    Conexão emprestada do pool, com o mesmo jeito de usar de uma conexão
    do psycopg: `with` confirma ou desfaz a transação e, no fim, devolve
    a conexão ao pool. close() também devolve.
    """

    def __init__(self, pool):
        self._pool = pool
        self._conn = pool.getconn()

    def __getattr__(self, name):
        return getattr(self._conn, name)

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, traceback):
        try:
            if self._conn is not None and not self._conn.closed:
                if exc_type is None:
                    self._conn.commit()
                else:
                    self._conn.rollback()
        finally:
            self.close()

    def close(self):
        if self._conn is not None:
            conn, self._conn = self._conn, None
            _returned_at[id(conn)] = time.monotonic()
            self._pool.putconn(conn)


def get_db_connection():

    database_url = os.getenv("DATABASE_URL")

    if not database_url:
        raise RuntimeError(
            "DATABASE_URL não configurada."
        )

    if os.getenv("DB_POOL", "1") == "0":
        return psycopg.connect(database_url)

    return _PooledConnection(_get_pool(database_url))


def authenticate_user(email, password):

    email = email.strip().lower()

    with get_db_connection() as conn:

        with conn.cursor() as cur:

            cur.execute(
                """
                SELECT
                    id,
                    name,
                    email,
                    role,
                    password_hash,
                    is_active,
                    avatar_url
                FROM users
                WHERE LOWER(email) = %s
                LIMIT 1
                """,
                (email,)
            )

            user = cur.fetchone()

    if not user:
        return None

    (
        user_id,
        name,
        email,
        role,
        password_hash,
        is_active,
        avatar_url
    ) = user

    if not is_active:
        return None

    if not check_password_hash(
        password_hash,
        password
    ):
        return None

    return {
        "id": str(user_id),
        "name": name,
        "email": email,
        "role": role,
        "avatar_url": avatar_url
    }


def get_active_user_by_email(email):
    """
    Usuário ativo pelo e-mail, no mesmo formato de authenticate_user().
    Usado pelo login com Google, em que a senha não é conferida aqui.
    """
    email = (email or "").strip().lower()

    if not email:
        return None

    with get_db_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT id, name, email, role, avatar_url
                FROM users
                WHERE LOWER(email) = %s
                  AND is_active = TRUE
                LIMIT 1
                """,
                (email,)
            )
            row = cur.fetchone()

    if not row:
        return None

    return {
        "id": str(row[0]),
        "name": row[1],
        "email": row[2],
        "role": row[3],
        "avatar_url": row[4]
    }


def create_user(name, email, password):

    email = email.strip().lower()

    password_hash = generate_password_hash(
        password
    )

    with get_db_connection() as conn:

        with conn.cursor() as cur:

            # Verifica se já existe
            cur.execute(
                """
                SELECT id
                FROM users
                WHERE LOWER(email) = %s
                LIMIT 1
                """,
                (email,)
            )

            existing_user = cur.fetchone()

            if existing_user:
                return None

            # Primeiro usuário criado será admin.
            # Depois podemos transformar isso
            # em uma regra de convite/permissão.
            cur.execute(
                """
                SELECT COUNT(*)
                FROM users
                """
            )

            total_users = cur.fetchone()[0]

            role = (
                "admin"
                if total_users == 0
                else "user"
            )

            cur.execute(
                """
                INSERT INTO users (
                    name,
                    email,
                    password_hash,
                    role,
                    is_active
                )
                VALUES (
                    %s,
                    %s,
                    %s,
                    %s,
                    TRUE
                )
                RETURNING id, name, email, role
                """,
                (
                    name,
                    email,
                    password_hash,
                    role
                )
            )

            user = cur.fetchone()

        conn.commit()

    return {
        "id": str(user[0]),
        "name": user[1],
        "email": user[2],
        "role": user[3]
    }


def update_user_avatar(user_id, avatar_url):
    with get_db_connection() as conn:
        with conn.cursor() as cur:
            cur.execute("""
                UPDATE users
                SET avatar_url = %s,
                    updated_at = NOW()
                WHERE id = %s
            """, (avatar_url, user_id))

        conn.commit()

    return True
