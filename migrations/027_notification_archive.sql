-- ============================================================
-- MIGRATION 027 - ARQUIVAR AVISOS DE TAREFA
--
-- Os avisos de tarefa (user_notifications) ficavam na aba de
-- Notificações para sempre. Agora a pessoa pode arquivá-los: somem da
-- lista principal e continuam na lista de arquivados.
--
-- Somente uma coluna nova e opcional: o código que está no ar continua
-- funcionando depois desta migration.
-- ============================================================

ALTER TABLE user_notifications
    ADD COLUMN IF NOT EXISTS archived_at TIMESTAMP WITH TIME ZONE;

-- A aba lista os não arquivados de cada pessoa.
CREATE INDEX IF NOT EXISTS idx_user_notifications_user_active
    ON user_notifications (user_id, created_at DESC)
    WHERE archived_at IS NULL;
