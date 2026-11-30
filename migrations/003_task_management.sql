-- ============================================================
-- MIGRATION 003 - BASE DE DADOS PARA GESTÃO DE TAREFAS
--
-- Somente mudanças aditivas: o código que já está em produção
-- continua funcionando depois desta migration.
--
-- O status 'pending' continua sendo o código interno de "A fazer".
-- ============================================================


-- ------------------------------------------------------------
-- USUÁRIOS: capacidade semanal e papel de coordenador
-- ------------------------------------------------------------

ALTER TABLE users
    ADD COLUMN IF NOT EXISTS weekly_capacity_hours NUMERIC(5, 1) NOT NULL DEFAULT 40;

ALTER TABLE users DROP CONSTRAINT IF EXISTS chk_users_weekly_capacity;

ALTER TABLE users
    ADD CONSTRAINT chk_users_weekly_capacity
    CHECK (weekly_capacity_hours >= 0 AND weekly_capacity_hours <= 168);

ALTER TABLE users DROP CONSTRAINT IF EXISTS users_role_check;

ALTER TABLE users
    ADD CONSTRAINT users_role_check
    CHECK (role IN ('admin', 'coordenador', 'manager', 'user'));


-- ------------------------------------------------------------
-- TAREFAS: estimativa, tipo e início
-- ------------------------------------------------------------

ALTER TABLE tasks
    ADD COLUMN IF NOT EXISTS estimated_hours NUMERIC(6, 2);

ALTER TABLE tasks
    ADD COLUMN IF NOT EXISTS task_type VARCHAR(30) NOT NULL DEFAULT 'other';

ALTER TABLE tasks
    ADD COLUMN IF NOT EXISTS started_at TIMESTAMP WITH TIME ZONE;

ALTER TABLE tasks DROP CONSTRAINT IF EXISTS chk_tasks_estimated_hours;

ALTER TABLE tasks
    ADD CONSTRAINT chk_tasks_estimated_hours
    CHECK (estimated_hours IS NULL OR estimated_hours > 0);

ALTER TABLE tasks DROP CONSTRAINT IF EXISTS chk_tasks_type;

ALTER TABLE tasks
    ADD CONSTRAINT chk_tasks_type
    CHECK (
        task_type IN (
            'campaign',
            'creative',
            'optimization',
            'report',
            'onboarding',
            'meeting',
            'support',
            'other'
        )
    );

ALTER TABLE tasks DROP CONSTRAINT IF EXISTS chk_tasks_status;

ALTER TABLE tasks
    ADD CONSTRAINT chk_tasks_status
    CHECK (
        status IN (
            'pending',
            'in_progress',
            'waiting_client',
            'in_review',
            'completed',
            'cancelled'
        )
    );

CREATE INDEX IF NOT EXISTS idx_tasks_task_type
    ON tasks (task_type);

CREATE INDEX IF NOT EXISTS idx_tasks_assignee_status_due
    ON tasks (assigned_to, status, due_date);

CREATE INDEX IF NOT EXISTS idx_tasks_completed_at
    ON tasks (completed_at);


-- ------------------------------------------------------------
-- HISTÓRICO DE MUDANÇAS
-- ------------------------------------------------------------

CREATE TABLE IF NOT EXISTS task_events (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),

    task_id UUID NOT NULL,
    actor_id UUID,

    event_type VARCHAR(30) NOT NULL,

    old_value TEXT,
    new_value TEXT,

    created_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT now(),

    CONSTRAINT fk_task_events_task
        FOREIGN KEY (task_id)
        REFERENCES tasks(id)
        ON DELETE CASCADE,

    CONSTRAINT fk_task_events_actor
        FOREIGN KEY (actor_id)
        REFERENCES users(id)
        ON DELETE SET NULL,

    CONSTRAINT chk_task_events_type
        CHECK (
            event_type IN (
                'created',
                'status',
                'assigned_to',
                'due_date'
            )
        )
);

-- Mesmo padrão das outras tabelas: RLS ligado e nenhuma policy,
-- para a tabela não ficar exposta pela API pública do Supabase.
ALTER TABLE task_events ENABLE ROW LEVEL SECURITY;

CREATE INDEX IF NOT EXISTS idx_task_events_task
    ON task_events (task_id, created_at);

CREATE INDEX IF NOT EXISTS idx_task_events_actor
    ON task_events (actor_id, created_at);

CREATE INDEX IF NOT EXISTS idx_task_events_created_at
    ON task_events (created_at);


-- ------------------------------------------------------------
-- HISTÓRICO DAS TAREFAS QUE JÁ EXISTIAM
-- ------------------------------------------------------------

INSERT INTO task_events (task_id, actor_id, event_type, new_value, created_at)
SELECT t.id, t.created_by, 'created', 'pending', t.created_at
FROM tasks t
WHERE NOT EXISTS (
    SELECT 1
    FROM task_events e
    WHERE e.task_id = t.id
      AND e.event_type = 'created'
);

INSERT INTO task_events (
    task_id, actor_id, event_type, old_value, new_value, created_at
)
SELECT t.id, t.assigned_to, 'status', 'pending', 'completed', t.completed_at
FROM tasks t
WHERE t.status = 'completed'
  AND t.completed_at IS NOT NULL
  AND NOT EXISTS (
      SELECT 1
      FROM task_events e
      WHERE e.task_id = t.id
        AND e.event_type = 'status'
  );
