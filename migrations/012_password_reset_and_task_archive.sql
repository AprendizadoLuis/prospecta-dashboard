-- ============================================================
-- MIGRATION 012 - REDEFINIÇÃO DE SENHA E ARQUIVAMENTO DE TAREFAS
--
-- Somente mudanças aditivas: o código que está no ar continua
-- funcionando depois desta migration.
-- ============================================================


-- ------------------------------------------------------------
-- REDEFINIÇÃO DE SENHA
--
-- O app não envia e-mail. O fluxo é: a pessoa pede a nova senha na
-- tela de login, um administrador gera um link de uso único e o
-- repassa (WhatsApp, por exemplo).
-- ------------------------------------------------------------

-- Quando a pessoa pediu a nova senha (some ao gerar o link ou redefinir).
ALTER TABLE users
    ADD COLUMN IF NOT EXISTS password_reset_requested_at TIMESTAMP WITH TIME ZONE;

CREATE TABLE IF NOT EXISTS password_reset_tokens (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),

    user_id UUID NOT NULL,

    -- Só o hash do token fica no banco; o link completo aparece uma
    -- única vez para o administrador que o gerou.
    token_hash TEXT NOT NULL UNIQUE,

    expires_at TIMESTAMP WITH TIME ZONE NOT NULL,
    used_at TIMESTAMP WITH TIME ZONE,

    created_by UUID,
    created_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT now(),

    CONSTRAINT fk_password_reset_tokens_user
        FOREIGN KEY (user_id)
        REFERENCES users(id)
        ON DELETE CASCADE,

    CONSTRAINT fk_password_reset_tokens_created_by
        FOREIGN KEY (created_by)
        REFERENCES users(id)
        ON DELETE SET NULL
);

-- Mesmo padrão das outras tabelas: RLS ligado e nenhuma policy.
ALTER TABLE password_reset_tokens ENABLE ROW LEVEL SECURITY;

CREATE INDEX IF NOT EXISTS idx_password_reset_tokens_user
    ON password_reset_tokens (user_id);


-- ------------------------------------------------------------
-- ARQUIVAMENTO DE TAREFAS
--
-- Tarefa concluída há 7 dias sai da lista do dia a dia, mas continua
-- no banco com comentários, histórico e vínculos.
-- ------------------------------------------------------------

ALTER TABLE tasks
    ADD COLUMN IF NOT EXISTS archived_at TIMESTAMP WITH TIME ZONE;

-- A lista padrão e a rotina de arquivamento olham só para as não
-- arquivadas.
CREATE INDEX IF NOT EXISTS idx_tasks_not_archived
    ON tasks (completed_at)
    WHERE archived_at IS NULL;
