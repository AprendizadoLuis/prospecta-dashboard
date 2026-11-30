"""
Anexos dos tickets: prints de tela (imagens) e PDFs.

Cada arquivo sobe sozinho assim que a pessoa o adiciona ao formulário
(a Vercel recusa requisições acima de 4,5 MB, então não dá para mandar
vários prints junto com o formulário). Até o pedido ser salvo o anexo
fica "pendente" (ticket_id vazio) e só quem enviou pode usá-lo; ao
salvar, os pendentes escolhidos passam para o ticket. Pendentes
esquecidos (formulário abandonado) são apagados depois de um dia.

Os arquivos ficam no bucket privado ticket-attachments do Supabase
Storage; a tela os abre por /tickets/anexos/<id>, que confere o login
e redireciona para um link temporário.
"""

import uuid

from psycopg.rows import dict_row

from services import storage_service
from services.auth_service import get_db_connection
from services.task_service import to_local

BUCKET = "ticket-attachments"

# Abaixo do limite de 4,5 MB por requisição da Vercel.
MAX_FILE_BYTES = 4 * 1024 * 1024
MAX_ATTACHMENTS = 10
MAX_NAME_LENGTH = 120

# Tipo -> extensão. O tipo é conferido pelo conteúdo do arquivo, não
# pelo que o navegador diz.
ALLOWED_TYPES = {
    "image/png": ".png",
    "image/jpeg": ".jpg",
    "image/gif": ".gif",
    "image/webp": ".webp",
    "application/pdf": ".pdf",
}

# Para o atributo accept do <input type="file">.
ACCEPT = ",".join([*ALLOWED_TYPES, ".png", ".jpg", ".jpeg", ".gif", ".webp", ".pdf"])


def sniff_type(head):
    """Tipo real do arquivo pelos primeiros bytes, ou None."""
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"

    if head.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"

    if head[:6] in (b"GIF87a", b"GIF89a"):
        return "image/gif"

    if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return "image/webp"

    if head.startswith(b"%PDF-"):
        return "application/pdf"

    return None


def clean_file_name(name, content_type):
    """Nome para exibir: sem pastas, curto e com a extensão certa."""
    name = (name or "").replace("\\", "/").rsplit("/", 1)[-1]
    name = " ".join(name.split())[:MAX_NAME_LENGTH].strip(" .")

    extension = ALLOWED_TYPES[content_type]
    accepted = (".jpg", ".jpeg") if extension == ".jpg" else (extension,)

    if not name:
        return f"print{extension}"

    if not name.lower().endswith(accepted):
        name += extension

    return name


def validate_upload(data, file_name):
    """(tipo, nome, None) ou (None, None, mensagem de erro)."""
    if not data:
        return None, None, "O arquivo está vazio."

    if len(data) > MAX_FILE_BYTES:
        return None, None, (
            f"“{file_name or 'Arquivo'}” passa de "
            f"{MAX_FILE_BYTES // (1024 * 1024)} MB."
        )

    content_type = sniff_type(data[:16])

    if content_type is None:
        return None, None, "Envie imagens (PNG, JPG, GIF ou WebP) ou PDF."

    return content_type, clean_file_name(file_name, content_type), None


def _serialize(row):
    return {
        "id": str(row["id"]),
        "ticket_id": str(row["ticket_id"]) if row["ticket_id"] else None,
        "file_name": row["file_name"],
        "content_type": row["content_type"],
        "size_bytes": row["size_bytes"],
        "is_image": row["content_type"].startswith("image/"),
        "uploaded_by": str(row["uploaded_by"]) if row["uploaded_by"] else None,
        "storage_path": row["storage_path"],
        "created_at": to_local(row["created_at"]),
    }


_SELECT = """
    SELECT id, ticket_id, file_name, content_type, size_bytes,
           uploaded_by, storage_path, created_at
    FROM ticket_attachments
"""


def _purge_stale_pending(cur):
    """Apaga pendentes de mais de um dia. Devolve os caminhos no storage."""
    cur.execute(
        """
        DELETE FROM ticket_attachments
        WHERE ticket_id IS NULL
          AND created_at < now() - interval '1 day'
        RETURNING storage_path
        """
    )
    return [row[0] for row in cur.fetchall()]


def save_upload(data, content_type, file_name, user_id):
    """Envia o arquivo ao storage e registra o anexo pendente."""
    attachment_id = str(uuid.uuid4())
    path = f"tickets/{attachment_id}{ALLOWED_TYPES[content_type]}"

    storage_service.upload_object(BUCKET, path, data, content_type)

    try:
        with get_db_connection() as conn:
            with conn.cursor(row_factory=dict_row) as cur:
                cur.execute(
                    """
                    INSERT INTO ticket_attachments
                        (id, file_name, content_type, size_bytes,
                         uploaded_by, storage_path)
                    VALUES (%s, %s, %s, %s, %s, %s)
                    RETURNING id, ticket_id, file_name, content_type,
                              size_bytes, uploaded_by, storage_path, created_at
                    """,
                    (
                        attachment_id, file_name, content_type, len(data),
                        user_id, path,
                    ),
                )
                row = cur.fetchone()

            with conn.cursor() as cur:
                stale = _purge_stale_pending(cur)

            conn.commit()
    except Exception:
        storage_service.delete_objects(BUCKET, [path])
        raise

    storage_service.delete_objects(BUCKET, stale)

    return _serialize(row)


def get_attachment(attachment_id):
    with get_db_connection() as conn:
        with conn.cursor(row_factory=dict_row) as cur:
            cur.execute(_SELECT + " WHERE id = %s", (attachment_id,))
            row = cur.fetchone()

    return _serialize(row) if row else None


def list_attachments(ticket_id):
    with get_db_connection() as conn:
        with conn.cursor(row_factory=dict_row) as cur:
            cur.execute(
                _SELECT + " WHERE ticket_id = %s ORDER BY created_at, id",
                (ticket_id,),
            )
            rows = cur.fetchall()

    return [_serialize(row) for row in rows]


def list_pending(attachment_ids, user_id):
    """Pendentes desta pessoa entre os ids (para reexibir o formulário)."""
    ids = [item for item in attachment_ids if _is_uuid(item)]

    if not ids:
        return []

    with get_db_connection() as conn:
        with conn.cursor(row_factory=dict_row) as cur:
            cur.execute(
                _SELECT
                + " WHERE id = ANY(%s::uuid[]) AND ticket_id IS NULL"
                " AND uploaded_by = %s ORDER BY created_at, id",
                (ids, user_id),
            )
            rows = cur.fetchall()

    return [_serialize(row) for row in rows]


def _is_uuid(value):
    try:
        uuid.UUID(str(value))
    except ValueError:
        return False

    return True


def read_attachment_ids(form):
    """Ids na ordem do formulário, sem repetidos nem lixo."""
    seen = []

    for item in form.getlist("attachment_ids"):
        item = (item or "").strip()

        if _is_uuid(item) and item not in seen:
            seen.append(item)

    return seen[:MAX_ATTACHMENTS]


def sync_attachments(cur, ticket_id, attachment_ids, user_id):
    """
    Deixa o ticket exatamente com `attachment_ids`: liga os pendentes
    desta pessoa e solta os que saíram. Roda na transação de quem salva
    o ticket. Devolve os caminhos que devem sair do storage.
    """
    ids = attachment_ids[:MAX_ATTACHMENTS]

    cur.execute(
        """
        DELETE FROM ticket_attachments
        WHERE ticket_id = %s AND NOT (id = ANY(%s::uuid[]))
        RETURNING storage_path
        """,
        (ticket_id, ids),
    )
    removed = [row[0] for row in cur.fetchall()]

    if ids:
        cur.execute(
            """
            UPDATE ticket_attachments
            SET ticket_id = %s
            WHERE id = ANY(%s::uuid[])
              AND ticket_id IS NULL
              AND uploaded_by = %s
            """,
            (ticket_id, ids, user_id),
        )

    return removed


def ticket_storage_paths(cur, ticket_id):
    cur.execute(
        "SELECT storage_path FROM ticket_attachments WHERE ticket_id = %s",
        (ticket_id,),
    )
    return [row[0] for row in cur.fetchall()]


def delete_pending(attachment_id, user_id):
    """Tira do formulário um anexo que ainda não foi salvo no ticket."""
    with get_db_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                DELETE FROM ticket_attachments
                WHERE id = %s AND ticket_id IS NULL AND uploaded_by = %s
                RETURNING storage_path
                """,
                (attachment_id, user_id),
            )
            row = cur.fetchone()

        conn.commit()

    if row:
        storage_service.delete_objects(BUCKET, [row[0]])

    return bool(row)


def attachment_url(attachment):
    """Link temporário (10 minutos) para abrir o arquivo."""
    return storage_service.signed_url(BUCKET, attachment["storage_path"])


def human_size(size):
    if size < 1024 * 1024:
        return f"{max(1, round(size / 1024))} KB"

    return f"{size / (1024 * 1024):.1f} MB".replace(".", ",")
