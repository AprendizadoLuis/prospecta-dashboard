-- ============================================================
-- MIGRATION 029 - AVISO DE TAREFA CONCLUÍDA PARA QUEM CRIOU
--
-- Tarefa sem aprovação vai direto para "Concluída" e quem a criou
-- recebe o aviso "Fulano concluiu a tarefa" (task_completed) na caixa
-- de notificações.
--
-- O criador já é gravado em tasks.created_by (NOT NULL, desde a
-- criação da tabela) e a aprovação opcional já existe (migration 017):
-- nenhuma coluna nova é necessária. Nenhum dado é alterado: tarefas
-- que já pedem aprovação continuam pedindo.
-- ============================================================

ALTER TABLE user_notifications
    DROP CONSTRAINT IF EXISTS chk_user_notifications_kind;

ALTER TABLE user_notifications
    ADD CONSTRAINT chk_user_notifications_kind
        CHECK (
            kind IN (
                'approval_requested',
                'task_approved',
                'task_rejected',
                'task_completed'
            )
        );
