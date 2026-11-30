-- Ticket #13: ocorrência de tarefa recorrente "Não realizada".
--
-- 1. O status 'not_done' passa a ser aceito em tasks.status.
-- 2. tasks.not_done_at guarda quando a ocorrência foi marcada como não
--    realizada (como completed_at para as concluídas). Serve para as
--    métricas do período e para arquivar 7 dias depois, como as
--    concluídas.
--
-- Nada muda nas tarefas que já existem.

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
            'cancelled',
            'not_done'
        )
    );

ALTER TABLE tasks ADD COLUMN IF NOT EXISTS not_done_at TIMESTAMPTZ;

CREATE INDEX IF NOT EXISTS idx_tasks_not_done_at
    ON tasks (not_done_at)
    WHERE status = 'not_done';
