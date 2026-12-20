-- ============================================================
-- MIGRATION 049 - RENOVAR O VENCIMENTO E COBRANÇA AO CLIENTE
--
-- Renovar: a tarefa ganha um novo vencimento (com motivo) e continua
-- aberta. O vencimento original fica em original_due_date (gravado na
-- primeira renovação) e renewal_count conta as renovações; a lista e
-- os filtros usam o vencimento atual (due_date).
--
-- client_followup ("Cobrança ao cliente"): renovar não precisa da
-- aprovação do supervisor.
--
-- Por que surgiu: novo motivo "Solicitação de ajuste".
-- ============================================================

ALTER TABLE tasks ADD COLUMN IF NOT EXISTS client_followup BOOLEAN NOT NULL DEFAULT FALSE;
ALTER TABLE tasks ADD COLUMN IF NOT EXISTS renewal_count INTEGER NOT NULL DEFAULT 0;
ALTER TABLE tasks ADD COLUMN IF NOT EXISTS original_due_date TIMESTAMPTZ;

ALTER TABLE task_events DROP CONSTRAINT IF EXISTS chk_task_events_type;

ALTER TABLE task_events
    ADD CONSTRAINT chk_task_events_type
    CHECK (
        event_type IN (
            'created', 'status', 'assigned_to', 'due_date', 'approver',
            'blocked', 'title',
            -- etapas
            'stage', 'stage_returned', 'stage_responsible', 'stage_due',
            'stage_added', 'stage_removed',
            -- ticket #8
            'priority', 'client', 'product', 'estimated_hours', 'task_type',
            'planning', 'description', 'change_requested', 'change_rejected',
            -- renovação do vencimento
            'renewed'
        )
    );

ALTER TABLE tasks DROP CONSTRAINT IF EXISTS chk_tasks_unplanned_reason;

ALTER TABLE tasks
    ADD CONSTRAINT chk_tasks_unplanned_reason
    CHECK (
        unplanned_reason IS NULL
        OR unplanned_reason IN (
            'client_request',
            'adjustment_request',
            'account_issue',
            'internal',
            'missed_in_planning',
            'other'
        )
    );

-- A tarefa "Acompanhar gravação" do Social media é cobrança ao cliente.
UPDATE tasks t SET client_followup = TRUE
FROM social_task_links l
WHERE l.task_id = t.id AND l.kind = 'post_recording';
