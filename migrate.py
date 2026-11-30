"""
Aplica as migrations pendentes da pasta migrations/.

Uso:
    python migrate.py            aplica o que estiver pendente
    python migrate.py --status   apenas lista o que já foi aplicado

Cada arquivo .sql roda dentro de uma transação e é registrado na
tabela schema_migrations, então nunca é executado duas vezes.
"""

import os
import sys
from pathlib import Path

import psycopg
from dotenv import load_dotenv


load_dotenv()

MIGRATIONS_DIR = Path(__file__).parent / "migrations"


def _ensure_control_table(conn):
    with conn.cursor() as cur:
        cur.execute("""
            CREATE TABLE IF NOT EXISTS schema_migrations (
                filename TEXT PRIMARY KEY,
                applied_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT now()
            )
        """)

        cur.execute(
            "ALTER TABLE schema_migrations ENABLE ROW LEVEL SECURITY"
        )

    conn.commit()


def _applied(conn):
    with conn.cursor() as cur:
        cur.execute("SELECT filename FROM schema_migrations")

        return {row[0] for row in cur.fetchall()}


def main():
    database_url = os.getenv("DATABASE_URL")

    if not database_url:
        raise RuntimeError("DATABASE_URL não configurada.")

    only_status = "--status" in sys.argv

    files = sorted(MIGRATIONS_DIR.glob("*.sql"))

    with psycopg.connect(database_url) as conn:
        _ensure_control_table(conn)

        applied = _applied(conn)

        for path in files:
            if path.name in applied:
                print(f"  ok        {path.name}")
                continue

            if only_status:
                print(f"  PENDENTE  {path.name}")
                continue

            print(f"  aplicando {path.name} ...")

            try:
                with conn.cursor() as cur:
                    cur.execute(path.read_text(encoding="utf-8"))

                    cur.execute(
                        "INSERT INTO schema_migrations (filename) VALUES (%s)",
                        (path.name,),
                    )

                conn.commit()

            except Exception:
                conn.rollback()
                print(f"  ERRO em {path.name}. Nada foi alterado por ela.")
                raise

            print(f"  aplicada  {path.name}")

    print("Migrations em dia." if not only_status else "Fim do status.")


if __name__ == "__main__":
    main()
