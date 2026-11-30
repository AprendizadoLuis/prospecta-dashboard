-- ============================================================
-- MIGRATION 023 - SUBTAREFAS E RENOMEAR PELA LISTA
--
-- Somente uma tabela nova e uma lista ampliada: o código que está no
-- ar continua funcionando depois desta migration.
--
-- task_subtasks é a checklist da tarefa. Cada item pode ser ligado a
-- um cliente (ex.: "Alavancar vídeo" com um item por cliente).
-- done_at e done_by dizem quando e quem marcou o item.
--
-- O histórico ganha o tipo 'title' (renomeou a tarefa).
-- ============================================================

CREATE TABLE IF NOT EXISTS task_subtasks (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    task_id UUID NOT NULL,
    title VARCHAR(255) NOT NULL,
    client_id UUID,
    position INTEGER NOT NULL DEFAULT 0,

    is_done BOOLEAN NOT NULL DEFAULT FALSE,
    done_at TIMESTAMP WITH TIME ZONE,
    done_by UUID,

    created_by UUID,
    created_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT now(),

    CONSTRAINT fk_task_subtasks_task
        FOREIGN KEY (task_id)
        REFERENCES tasks(id)
        ON DELETE CASCADE,

    CONSTRAINT fk_task_subtasks_client
        FOREIGN KEY (client_id)
        REFERENCES clients(id)
        ON DELETE SET NULL,

    CONSTRAINT fk_task_subtasks_done_by
        FOREIGN KEY (done_by)
        REFERENCES users(id)
        ON DELETE SET NULL,

    CONSTRAINT fk_task_subtasks_created_by
        FOREIGN KEY (created_by)
        REFERENCES users(id)
        ON DELETE SET NULL
);

-- Mesmo padrão das outras tabelas: RLS ligado e nenhuma policy.
ALTER TABLE task_subtasks ENABLE ROW LEVEL SECURITY;

CREATE INDEX IF NOT EXISTS idx_task_subtasks_task
    ON task_subtasks (task_id, position);


-- ------------------------------------------------------------
-- HISTÓRICO
-- ------------------------------------------------------------

ALTER TABLE task_events DROP CONSTRAINT IF EXISTS chk_task_events_type;

ALTER TABLE task_events
    ADD CONSTRAINT chk_task_events_type
    CHECK (
        event_type IN (
            'created',
            'status',
            'assigned_to',
            'due_date',
            'approver',
            'blocked',
            'title'
        )
    );
