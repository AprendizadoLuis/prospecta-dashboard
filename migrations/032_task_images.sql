-- ============================================================
-- MIGRATION 032 - IMAGENS NA DESCRIÇÃO DAS TAREFAS
--
-- A descrição das tarefas passa a ser rich text (editor Quill). As
-- imagens coladas ou arrastadas vão para o bucket privado
-- task-attachments, no mesmo esquema dos anexos de tickets: o app
-- confere o login e abre cada imagem com um link temporário. A
-- descrição guarda só o endereço do app (/tarefas/imagens/<id>).
--
-- As descrições antigas (texto simples) não mudam: o app as mostra
-- como parágrafos, com os links clicáveis (services/rich_text.py).
-- ============================================================

CREATE TABLE IF NOT EXISTS task_images (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    content_type VARCHAR(40) NOT NULL,
    size_bytes INTEGER NOT NULL,
    storage_path TEXT NOT NULL,
    uploaded_by UUID,
    created_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT now(),

    CONSTRAINT fk_task_images_uploaded_by
        FOREIGN KEY (uploaded_by) REFERENCES users(id) ON DELETE SET NULL,
    CONSTRAINT chk_task_images_size
        CHECK (size_bytes > 0 AND size_bytes <= 4194304),
    CONSTRAINT chk_task_images_type
        CHECK (content_type IN ('image/png', 'image/jpeg', 'image/gif', 'image/webp'))
);

ALTER TABLE task_images ENABLE ROW LEVEL SECURITY;


DO $$
BEGIN
    IF to_regclass('storage.buckets') IS NOT NULL THEN
        INSERT INTO storage.buckets
            (id, name, public, file_size_limit, allowed_mime_types)
        VALUES (
            'task-attachments',
            'task-attachments',
            false,
            4194304,
            ARRAY['image/png', 'image/jpeg', 'image/gif', 'image/webp']
        )
        ON CONFLICT (id) DO NOTHING;
    END IF;
END
$$;
