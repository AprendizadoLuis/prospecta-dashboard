import os
import psycopg
from dotenv import load_dotenv


load_dotenv()


def main():
    database_url = os.getenv("DATABASE_URL")

    if not database_url:
        raise RuntimeError("DATABASE_URL não configurada.")

    print("Conectando ao banco...")

    with psycopg.connect(database_url) as conn:
        with conn.cursor() as cur:

            # Verifica se a coluna já existe
            cur.execute("""
                SELECT EXISTS (
                    SELECT 1
                    FROM information_schema.columns
                    WHERE table_schema = 'public'
                      AND table_name = 'users'
                      AND column_name = 'avatar_url'
                )
            """)

            column_exists = cur.fetchone()[0]

            if column_exists:
                print("A coluna avatar_url já existe.")
            else:
                print("Criando coluna avatar_url...")

                cur.execute("""
                    ALTER TABLE users
                    ADD COLUMN avatar_url TEXT
                """)

                print("Coluna criada.")

        conn.commit()

    print()
    print("========================================")
    print("MIGRATION 003 CONCLUÍDA")
    print("========================================")
    print()
    print("users.avatar_url está pronto.")
    print("Nenhum usuário existente foi alterado.")
    print()


if __name__ == "__main__":
    main()
