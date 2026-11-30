-- ============================================================
-- MIGRATION 008 - COMENTÁRIOS DAS TAREFAS
--
-- Anotações livres do dia a dia da tarefa ("avisei o cliente, estou
-- no aguardo"). Junto com task_events formam o histórico da tarefa.
-- ============================================================

CREATE TABLE IF NOT EXISTS task_comments (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),

    task_id UUID NOT NULL,
    author_id UUID,

    body TEXT NOT NULL,

    created_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT now(),

    CONSTRAINT fk_task_comments_task
        FOREIGN KEY (task_id)
        REFERENCES tasks(id)
        ON DELETE CASCADE,

    -- O comentário continua no histórico mesmo se o autor for removido.
    CONSTRAINT fk_task_comments_author
        FOREIGN KEY (author_id)
        REFERENCES users(id)
        ON DELETE SET NULL,

    CONSTRAINT chk_task_comments_body
        CHECK (length(btrim(body)) > 0)
);

-- Mesmo padrão das outras tabelas: RLS ligado e nenhuma policy.
ALTER TABLE task_comments ENABLE ROW LEVEL SECURITY;

CREATE INDEX IF NOT EXISTS idx_task_comments_task
    ON task_comments (task_id, created_at);

CREATE INDEX IF NOT EXISTS idx_task_comments_author
    ON task_comments (author_id, created_at);
