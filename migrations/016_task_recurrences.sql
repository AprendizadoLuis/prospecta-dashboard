-- ============================================================
-- MIGRATION 016 - TAREFAS RECORRENTES
--
-- Somente uma tabela nova e colunas opcionais: o código que está no
-- ar continua funcionando depois desta migration.
--
-- task_recurrences guarda o molde ("toda semana, otimização do
-- cliente X"). Cada ocorrência vira uma tarefa comum em tasks, com
-- recurrence_id e occurrence_date preenchidos. O índice único em
-- (recurrence_id, occurrence_date) impede que a mesma ocorrência seja
-- criada duas vezes, mesmo que a geração rode em paralelo.
-- ============================================================

CREATE TABLE IF NOT EXISTS task_recurrences (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),

    client_id UUID NOT NULL,
    created_by UUID NOT NULL,
    assigned_to UUID NOT NULL,

    title VARCHAR(255) NOT NULL,
    description TEXT,
    task_type VARCHAR(30) NOT NULL,
    priority VARCHAR(20) NOT NULL DEFAULT 'medium',
    estimated_hours NUMERIC(6, 2) NOT NULL,

    -- weekly, biweekly ou monthly.
    frequency VARCHAR(20) NOT NULL,

    -- Primeira ocorrência. Define o dia da semana (semanal e
    -- quinzenal) ou o dia do mês (mensal).
    start_date DATE NOT NULL,

    -- Horário do prazo de cada ocorrência, no fuso de Brasília.
    due_time TIME NOT NULL,

    -- Próxima ocorrência que ainda não virou tarefa.
    next_occurrence DATE NOT NULL,

    is_active BOOLEAN NOT NULL DEFAULT TRUE,

    created_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT now(),
    updated_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT now(),

    CONSTRAINT fk_task_recurrences_client
        FOREIGN KEY (client_id)
        REFERENCES clients(id)
        ON DELETE CASCADE,

    CONSTRAINT fk_task_recurrences_created_by
        FOREIGN KEY (created_by)
        REFERENCES users(id)
        ON DELETE RESTRICT,

    CONSTRAINT fk_task_recurrences_assigned_to
        FOREIGN KEY (assigned_to)
        REFERENCES users(id)
        ON DELETE RESTRICT,

    CONSTRAINT chk_task_recurrences_frequency
        CHECK (frequency IN ('weekly', 'biweekly', 'monthly')),

    CONSTRAINT chk_task_recurrences_estimated_hours
        CHECK (estimated_hours > 0)
);

-- Mesmo padrão das outras tabelas: RLS ligado e nenhuma policy.
ALTER TABLE task_recurrences ENABLE ROW LEVEL SECURITY;

CREATE INDEX IF NOT EXISTS idx_task_recurrences_due
    ON task_recurrences (next_occurrence)
    WHERE is_active;


-- ------------------------------------------------------------
-- TAREFAS: de qual recorrência veio e para qual dia
-- ------------------------------------------------------------

ALTER TABLE tasks
    ADD COLUMN IF NOT EXISTS recurrence_id UUID;

ALTER TABLE tasks
    ADD COLUMN IF NOT EXISTS occurrence_date DATE;

ALTER TABLE tasks DROP CONSTRAINT IF EXISTS fk_tasks_recurrence;

-- Apagar a recorrência não apaga as tarefas que ela já criou.
ALTER TABLE tasks
    ADD CONSTRAINT fk_tasks_recurrence
    FOREIGN KEY (recurrence_id)
    REFERENCES task_recurrences(id)
    ON DELETE SET NULL;

CREATE UNIQUE INDEX IF NOT EXISTS uq_tasks_recurrence_occurrence
    ON tasks (recurrence_id, occurrence_date)
    WHERE recurrence_id IS NOT NULL;
