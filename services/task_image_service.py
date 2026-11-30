"""
Imagens coladas ou arrastadas na descrição das tarefas.

Ficam no bucket privado task-attachments (Supabase Storage, o mesmo dos
anexos de tickets). A descrição guarda o endereço do app
(/tarefas/imagens/<id>); ao abrir, o app confere o login e redireciona
para um link temporário do storage.
"""

import uuid

from services import storage_service
from services.auth_service import get_db_connection
from services.ticket_attachment_service import MAX_FILE_BYTES, sniff_type

BUCKET = "task-attachments"

IMAGE_TYPES = {
    "image/png": ".png",
    "image/jpeg": ".jpg",
    "image/gif": ".gif",
    "image/webp": ".webp",
}


def validate_image(data):
    """(tipo, None) ou (None, mensagem de erro)."""
    if not data:
        return None, "A imagem está vazia."

    if len(data) > MAX_FILE_BYTES:
        return None, f"A imagem passa de {MAX_FILE_BYTES // (1024 * 1024)} MB."

    content_type = sniff_type(data[:16])

    if content_type not in IMAGE_TYPES:
        return None, "Envie imagens PNG, JPG, GIF ou WebP."

    return content_type, None


def save_image(data, content_type, user_id):
    """Envia ao storage e registra. Retorna o id."""
    image_id = str(uuid.uuid4())
    path = f"tasks/{image_id}{IMAGE_TYPES[content_type]}"

    storage_service.upload_object(BUCKET, path, data, content_type)

    try:
        with get_db_connection() as conn:
            conn.execute(
                """
                INSERT INTO task_images
                    (id, content_type, size_bytes, storage_path, uploaded_by)
                VALUES (%s, %s, %s, %s, %s)
                """,
                (image_id, content_type, len(data), path, user_id),
            )
            conn.commit()
    except Exception:
        storage_service.delete_objects(BUCKET, [path])
        raise

    return image_id


def get_image_path(image_id):
    with get_db_connection() as conn:
        row = conn.execute(
            "SELECT storage_path FROM task_images WHERE id = %s", (image_id,)
        ).fetchone()

    return row[0] if row else None


def image_url(path):
    """Link temporário (10 minutos)."""
    return storage_service.signed_url(BUCKET, path)
