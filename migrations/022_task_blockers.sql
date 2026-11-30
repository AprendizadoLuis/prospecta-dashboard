-- ============================================================
-- MIGRATION 022 - IMPEDIMENTO NAS TAREFAS
--
-- Somente colunas opcionais e uma lista ampliada: o código que está no
-- ar continua funcionando depois desta migration.
--
-- Uma tarefa está impedida quando blocked_reason está preenchido:
--   client, payment, software, knowledge, access ou other.
-- blocked_note explica (obrigatória em "other"); blocked_at e
-- blocked_by dizem quando e quem marcou.
--
-- O histórico ganha o tipo 'blocked' (marcou, trocou ou tirou).
-- ============================================================

ALTER TABLE tasks
    ADD COLUMN IF NOT EXISTS blocked_reason VARCHAR(30);

ALTER TABLE tasks
    ADD COLUMN IF NOT EXISTS blocked_note TEXT;

ALTER TABLE tasks
    ADD COLUMN IF NOT EXISTS blocked_at TIMESTAMP WITH TIME ZONE;

ALTER TABLE tasks
    ADD COLUMN IF NOT EXISTS blocked_by UUID;

ALTER TABLE tasks DROP CONSTRAINT IF EXISTS fk_tasks_blocked_by;

ALTER TABLE tasks
    ADD CONSTRAINT fk_tasks_blocked_by
    FOREIGN KEY (blocked_by)
    REFERENCES users(id)
    ON DELETE SET NULL;

ALTER TABLE tasks DROP CONSTRAINT IF EXISTS chk_tasks_blocked_reason;

ALTER TABLE tasks
    ADD CONSTRAINT chk_tasks_blocked_reason
    CHECK (
        blocked_reason IS NULL
        OR blocked_reason IN (
            'client',
            'payment',
            'software',
            'knowledge',
            'access',
            'other'
        )
    );

CREATE INDEX IF NOT EXISTS idx_tasks_blocked
    ON tasks (blocked_reason)
    WHERE blocked_reason IS NOT NULL;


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
            'blocked'
        )
    );
