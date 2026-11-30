-- ============================================================
-- MIGRATION 014 - PLANEJAMENTO SEMANAL DAS TAREFAS
--
-- Somente colunas novas e opcionais: nenhuma tarefa existente é
-- alterada ou apagada, e o código que está no ar continua
-- funcionando depois desta migration.
--
-- planning:
--   'planned'   -> tarefa planejada para a semana
--   'unplanned' -> tarefa que surgiu ao longo da semana
--   NULL        -> não informado (tarefas criadas antes desta opção)
--
-- unplanned_reason / unplanned_note: por que a tarefa surgiu fora do
-- planejamento. Só são preenchidos quando planning = 'unplanned'.
-- ============================================================

ALTER TABLE tasks
    ADD COLUMN IF NOT EXISTS planning VARCHAR(20);

ALTER TABLE tasks
    ADD COLUMN IF NOT EXISTS unplanned_reason VARCHAR(30);

ALTER TABLE tasks
    ADD COLUMN IF NOT EXISTS unplanned_note TEXT;

ALTER TABLE tasks DROP CONSTRAINT IF EXISTS chk_tasks_planning;

ALTER TABLE tasks
    ADD CONSTRAINT chk_tasks_planning
    CHECK (planning IS NULL OR planning IN ('planned', 'unplanned'));

ALTER TABLE tasks DROP CONSTRAINT IF EXISTS chk_tasks_unplanned_reason;

ALTER TABLE tasks
    ADD CONSTRAINT chk_tasks_unplanned_reason
    CHECK (
        unplanned_reason IS NULL
        OR unplanned_reason IN (
            'client_request',
            'account_issue',
            'internal',
            'missed_in_planning',
            'other'
        )
    );

CREATE INDEX IF NOT EXISTS idx_tasks_planning
    ON tasks (planning, created_at);
