-- ============================================================
-- MIGRATION 026 - TICKETS (PEDIDOS PARA O SISTEMA)
--
-- Pedidos da equipe para o Prospecte OS: bugs, melhorias, novas
-- funcionalidades e dúvidas. O administrador aceita o pedido na fila,
-- define a ordem e acompanha até a entrega.
--
-- Somente tabelas novas: o código que está no ar continua funcionando.
-- ============================================================

CREATE TABLE IF NOT EXISTS tickets (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),

    -- Número curto para falar do pedido ("ticket #12").
    number SERIAL UNIQUE,

    title TEXT NOT NULL,
    description TEXT NOT NULL,

    -- bug, melhoria, nova_funcionalidade ou duvida.
    kind TEXT NOT NULL,

    -- Urgência na visão de quem pediu.
    urgency TEXT NOT NULL DEFAULT 'media',

    -- aberto -> na_fila -> em_andamento -> concluido (ou recusado).
    status TEXT NOT NULL DEFAULT 'aberto',

    -- Ordem na fila. Preenchido só enquanto o pedido está na fila ou
    -- em andamento; quanto menor, mais cedo.
    queue_position INTEGER,

    author_id UUID,

    started_at TIMESTAMP WITH TIME ZONE,
    closed_at TIMESTAMP WITH TIME ZONE,

    created_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT now(),
    updated_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT now(),

    -- O pedido continua no histórico se o autor sair da equipe.
    CONSTRAINT fk_tickets_author
        FOREIGN KEY (author_id)
        REFERENCES users(id)
        ON DELETE SET NULL,

    CONSTRAINT chk_tickets_kind
        CHECK (kind IN ('bug', 'melhoria', 'nova_funcionalidade', 'duvida')),

    CONSTRAINT chk_tickets_urgency
        CHECK (urgency IN ('baixa', 'media', 'alta')),

    CONSTRAINT chk_tickets_status
        CHECK (
            status IN (
                'aberto', 'na_fila', 'em_andamento', 'concluido', 'recusado'
            )
        ),

    CONSTRAINT chk_tickets_title
        CHECK (length(btrim(title)) > 0),

    CONSTRAINT chk_tickets_description
        CHECK (length(btrim(description)) > 0)
);

-- Mesmo padrão das outras tabelas: RLS ligado e nenhuma policy.
ALTER TABLE tickets ENABLE ROW LEVEL SECURITY;

CREATE INDEX IF NOT EXISTS idx_tickets_status_position
    ON tickets (status, queue_position);

CREATE INDEX IF NOT EXISTS idx_tickets_author
    ON tickets (author_id);


-- ------------------------------------------------------------
-- Linha do tempo do pedido: comentários e mudanças de status.
-- ------------------------------------------------------------

CREATE TABLE IF NOT EXISTS ticket_comments (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),

    ticket_id UUID NOT NULL,
    author_id UUID,

    -- Texto livre. Pode ficar vazio numa mudança de status sem recado.
    body TEXT,

    -- Preenchido quando o registro é uma mudança de status.
    status TEXT,

    created_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT now(),

    CONSTRAINT fk_ticket_comments_ticket
        FOREIGN KEY (ticket_id)
        REFERENCES tickets(id)
        ON DELETE CASCADE,

    CONSTRAINT fk_ticket_comments_author
        FOREIGN KEY (author_id)
        REFERENCES users(id)
        ON DELETE SET NULL,

    CONSTRAINT chk_ticket_comments_status
        CHECK (
            status IS NULL
            OR status IN (
                'aberto', 'na_fila', 'em_andamento', 'concluido', 'recusado'
            )
        ),

    -- Comentário comum precisa de texto.
    CONSTRAINT chk_ticket_comments_body
        CHECK (status IS NOT NULL OR length(btrim(COALESCE(body, ''))) > 0)
);

ALTER TABLE ticket_comments ENABLE ROW LEVEL SECURITY;

CREATE INDEX IF NOT EXISTS idx_ticket_comments_ticket
    ON ticket_comments (ticket_id, created_at);
