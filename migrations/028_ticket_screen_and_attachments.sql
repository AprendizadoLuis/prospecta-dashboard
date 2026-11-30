-- ============================================================
-- MIGRATION 028 - TICKETS: TELA DO SISTEMA E ANEXOS
--
-- 1. Onde fica a tela do pedido (seleção em cascata do formulário,
--    a partir de services/screen_map.py).
-- 2. Anexos: prints de tela e PDFs, guardados no Supabase Storage.
--
-- Só colunas opcionais e uma tabela nova: os tickets antigos ficam
-- com os campos vazios e continuam funcionando.
-- ============================================================

ALTER TABLE tickets
    -- Chave da tela na árvore, ex.: "tarefas.lista.minhas" ou
    -- "tarefas.outro" (escolheu "Outro / não sei" dentro de Tarefas).
    ADD COLUMN IF NOT EXISTS screen_key TEXT,

    -- Menu principal (primeira parte da chave), para o filtro.
    ADD COLUMN IF NOT EXISTS screen_menu TEXT,

    -- Caminho completo como foi exibido ao salvar, ex.:
    -- "Tarefas > Lista > Minhas tarefas". Guardado pronto para não
    -- mudar o histórico se uma tela for renomeada depois.
    ADD COLUMN IF NOT EXISTS screen_path TEXT,

    -- Texto livre do "Outro / não sei".
    ADD COLUMN IF NOT EXISTS screen_note TEXT;

CREATE INDEX IF NOT EXISTS idx_tickets_screen_menu
    ON tickets (screen_menu);


CREATE TABLE IF NOT EXISTS ticket_attachments (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),

    -- Vazio enquanto o formulário ainda não foi salvo (o arquivo sobe
    -- assim que é escolhido). Pendentes de mais de um dia são apagados.
    ticket_id UUID,

    uploaded_by UUID,

    -- Caminho dentro do bucket ticket-attachments.
    storage_path TEXT NOT NULL UNIQUE,

    -- Nome original, só para exibir.
    file_name TEXT NOT NULL,

    content_type TEXT NOT NULL,
    size_bytes INTEGER NOT NULL,

    created_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT now(),

    CONSTRAINT fk_ticket_attachments_ticket
        FOREIGN KEY (ticket_id)
        REFERENCES tickets(id)
        ON DELETE CASCADE,

    CONSTRAINT fk_ticket_attachments_user
        FOREIGN KEY (uploaded_by)
        REFERENCES users(id)
        ON DELETE SET NULL,

    CONSTRAINT chk_ticket_attachments_type
        CHECK (
            content_type IN (
                'image/png', 'image/jpeg', 'image/gif', 'image/webp',
                'application/pdf'
            )
        ),

    -- 4 MB: abaixo do limite de 4,5 MB por requisição da Vercel.
    CONSTRAINT chk_ticket_attachments_size
        CHECK (size_bytes > 0 AND size_bytes <= 4194304)
);

ALTER TABLE ticket_attachments ENABLE ROW LEVEL SECURITY;

CREATE INDEX IF NOT EXISTS idx_ticket_attachments_ticket
    ON ticket_attachments (ticket_id, created_at);

CREATE INDEX IF NOT EXISTS idx_ticket_attachments_pending
    ON ticket_attachments (created_at)
    WHERE ticket_id IS NULL;


-- ------------------------------------------------------------
-- Bucket privado no Supabase Storage (o mesmo storage das fotos de
-- clientes, que ficam no bucket público client-avatars). Privado
-- porque os prints podem mostrar dados de clientes: o app abre cada
-- arquivo com um link temporário, depois de conferir o login.
-- Os limites repetem os do app, como segunda barreira.
-- ------------------------------------------------------------

DO $$
BEGIN
    IF to_regclass('storage.buckets') IS NOT NULL THEN
        INSERT INTO storage.buckets
            (id, name, public, file_size_limit, allowed_mime_types)
        VALUES (
            'ticket-attachments',
            'ticket-attachments',
            false,
            4194304,
            ARRAY[
                'image/png', 'image/jpeg', 'image/gif', 'image/webp',
                'application/pdf'
            ]
        )
        ON CONFLICT (id) DO NOTHING;
    END IF;
END
$$;
