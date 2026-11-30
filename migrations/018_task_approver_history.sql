-- ============================================================
-- MIGRATION 018 - APROVADOR NO HISTÓRICO DA TAREFA
--
-- Somente amplia a lista de tipos de evento: o código que está no ar
-- continua funcionando depois desta migration.
--
-- 'approver' registra quando alguém liga, desliga ou troca o aprovador
-- de uma tarefa (old_value / new_value = id do aprovador, ou vazio).
-- ============================================================

ALTER TABLE task_events DROP CONSTRAINT IF EXISTS chk_task_events_type;

ALTER TABLE task_events
    ADD CONSTRAINT chk_task_events_type
    CHECK (
        event_type IN (
            'created',
            'status',
            'assigned_to',
            'due_date',
            'approver'
        )
    );
