-- ============================================================
-- MIGRATION 017 - APROVAÇÃO DE TAREFAS E CAIXA DE NOTIFICAÇÕES
--
-- Somente colunas opcionais, um status novo e uma tabela nova: o
-- código que está no ar continua funcionando depois desta migration.
--
-- Aprovação:
--   requires_approval -> ao concluir, a tarefa vai para
--                        'awaiting_approval' e só é concluída de
--                        fato quando o aprovador aprovar
--   approver_id       -> quem aprova; vazio usa o aprovador padrão
--                        das Configurações
--
-- user_notifications: avisos de uma vez só ("Fulano aprovou sua
-- tarefa"). Diferente dos alertas dos clientes, que são calculados
-- na hora, estes ficam guardados até a pessoa ler.
-- ============================================================


-- ------------------------------------------------------------
-- TAREFAS
-- ------------------------------------------------------------

ALTER TABLE tasks
    ADD COLUMN IF NOT EXISTS requires_approval BOOLEAN NOT NULL DEFAULT FALSE;

ALTER TABLE tasks
    ADD COLUMN IF NOT EXISTS approver_id UUID;

ALTER TABLE tasks DROP CONSTRAINT IF EXISTS fk_tasks_approver;

ALTER TABLE tasks
    ADD CONSTRAINT fk_tasks_approver
    FOREIGN KEY (approver_id)
    REFERENCES users(id)
    ON DELETE SET NULL;

ALTER TABLE tasks DROP CONSTRAINT IF EXISTS chk_tasks_status;

ALTER TABLE tasks
    ADD CONSTRAINT chk_tasks_status
    CHECK (
        status IN (
            'pending',
            'in_progress',
            'waiting_client',
            'in_review',
            'awaiting_approval',
            'completed',
            'cancelled'
        )
    );

CREATE INDEX IF NOT EXISTS idx_tasks_awaiting_approval
    ON tasks (approver_id)
    WHERE status = 'awaiting_approval';


-- ------------------------------------------------------------
-- RECORRÊNCIAS: as ocorrências herdam a aprovação
-- ------------------------------------------------------------

ALTER TABLE task_recurrences
    ADD COLUMN IF NOT EXISTS requires_approval BOOLEAN NOT NULL DEFAULT FALSE;

ALTER TABLE task_recurrences
    ADD COLUMN IF NOT EXISTS approver_id UUID;

ALTER TABLE task_recurrences DROP CONSTRAINT IF EXISTS fk_task_recurrences_approver;

ALTER TABLE task_recurrences
    ADD CONSTRAINT fk_task_recurrences_approver
    FOREIGN KEY (approver_id)
    REFERENCES users(id)
    ON DELETE SET NULL;


-- ------------------------------------------------------------
-- CAIXA DE NOTIFICAÇÕES
-- ------------------------------------------------------------

CREATE TABLE IF NOT EXISTS user_notifications (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),

    -- Quem recebe.
    user_id UUID NOT NULL,

    -- Quem causou (aprovou, devolveu, pediu aprovação).
    actor_id UUID,

    -- approval_requested, task_approved ou task_rejected.
    kind VARCHAR(40) NOT NULL,

    task_id UUID,

    -- Motivo da devolução, quando houver.
    detail TEXT,

    created_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT now(),
    read_at TIMESTAMP WITH TIME ZONE,

    CONSTRAINT fk_user_notifications_user
        FOREIGN KEY (user_id)
        REFERENCES users(id)
        ON DELETE CASCADE,

    CONSTRAINT fk_user_notifications_actor
        FOREIGN KEY (actor_id)
        REFERENCES users(id)
        ON DELETE SET NULL,

    CONSTRAINT fk_user_notifications_task
        FOREIGN KEY (task_id)
        REFERENCES tasks(id)
        ON DELETE CASCADE,

    CONSTRAINT chk_user_notifications_kind
        CHECK (
            kind IN (
                'approval_requested',
                'task_approved',
                'task_rejected'
            )
        )
);

-- Mesmo padrão das outras tabelas: RLS ligado e nenhuma policy.
ALTER TABLE user_notifications ENABLE ROW LEVEL SECURITY;

CREATE INDEX IF NOT EXISTS idx_user_notifications_user
    ON user_notifications (user_id, created_at DESC);

CREATE INDEX IF NOT EXISTS idx_user_notifications_unread
    ON user_notifications (user_id)
    WHERE read_at IS NULL;
