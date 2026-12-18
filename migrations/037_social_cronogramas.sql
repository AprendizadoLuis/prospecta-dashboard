-- ============================================================
-- 037: Social media, etapas do cronograma, histórico completo,
--      aprovação automática e marcos de progresso
--
--   social_calendars        novas etapas (Falta desenvolver ... Aprovado),
--                           responsável, data de desenvolvimento,
--                           início da espera do cliente e aprovação
--                           automática
--   social_posts            legenda pronta, programado, início da espera
--                           do cliente e aprovação automática
--   social_client_settings  prazo de aprovação automática do cliente
--   social_approval_events  vira o histórico completo (etapa de/para,
--                           edições, remarcações, responsáveis)
--
-- Nenhum dado é apagado. As etapas antigas do cronograma são
-- convertidas: draft -> to_develop, sent -> client.
-- ============================================================

-- ---------- cronograma ----------

ALTER TABLE social_calendars
    DROP CONSTRAINT IF EXISTS social_calendars_status_check;

UPDATE social_calendars SET status = 'to_develop' WHERE status = 'draft';
UPDATE social_calendars SET status = 'client' WHERE status = 'sent';

ALTER TABLE social_calendars ALTER COLUMN status SET DEFAULT 'to_develop';

ALTER TABLE social_calendars
    ADD CONSTRAINT social_calendars_status_check CHECK (
        status IN (
            'to_develop', 'developing', 'internal_review', 'client',
            'adjusting', 'approved'
        )
    );

ALTER TABLE social_calendars
    ADD COLUMN IF NOT EXISTS owner_id UUID REFERENCES users(id) ON DELETE SET NULL,
    -- Dia em que o cronograma será desenvolvido (visão Calendário).
    ADD COLUMN IF NOT EXISTS develop_on DATE,
    ADD COLUMN IF NOT EXISTS status_changed_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    -- Desde quando está com o cliente (conta o prazo da aprovação automática).
    ADD COLUMN IF NOT EXISTS client_since TIMESTAMPTZ,
    ADD COLUMN IF NOT EXISTS auto_approved BOOLEAN NOT NULL DEFAULT FALSE;

UPDATE social_calendars
SET status_changed_at = COALESCE(approved_at, sent_at, updated_at, created_at);

-- O prazo dos que já estão com o cliente começa a contar agora, para
-- nada ser aprovado automaticamente no momento em que a regra entra.
UPDATE social_calendars SET client_since = now() WHERE status = 'client';

CREATE INDEX IF NOT EXISTS idx_social_calendars_develop_on
    ON social_calendars (develop_on);
CREATE INDEX IF NOT EXISTS idx_social_calendars_status
    ON social_calendars (status);


-- ---------- peças ----------

ALTER TABLE social_posts
    ADD COLUMN IF NOT EXISTS caption_ready BOOLEAN NOT NULL DEFAULT FALSE,
    ADD COLUMN IF NOT EXISTS scheduled BOOLEAN NOT NULL DEFAULT FALSE,
    ADD COLUMN IF NOT EXISTS client_since TIMESTAMPTZ,
    ADD COLUMN IF NOT EXISTS auto_approved BOOLEAN NOT NULL DEFAULT FALSE;

UPDATE social_posts SET client_since = now() WHERE status = 'client';


-- ---------- prazo de aprovação automática por cliente ----------

-- Vazio: vale o padrão do módulo (app_settings, 2 dias úteis).
ALTER TABLE social_client_settings
    ADD COLUMN IF NOT EXISTS approval_days SMALLINT;

ALTER TABLE social_client_settings
    DROP CONSTRAINT IF EXISTS social_client_settings_approval_days_check;

ALTER TABLE social_client_settings
    ADD CONSTRAINT social_client_settings_approval_days_check CHECK (
        approval_days IS NULL OR approval_days BETWEEN 1 AND 30
    );


-- ---------- histórico ----------

ALTER TABLE social_approval_events
    ADD COLUMN IF NOT EXISTS from_value TEXT,
    ADD COLUMN IF NOT EXISTS to_value TEXT;

ALTER TABLE social_approval_events
    DROP CONSTRAINT IF EXISTS social_approval_events_kind_check;

ALTER TABLE social_approval_events
    ADD CONSTRAINT social_approval_events_kind_check CHECK (
        kind IN (
            'sent_to_client', 'client_requested_changes', 'changes_sent',
            'client_approved', 'internal_approved', 'internal_rejected',
            'auto_approved', 'status_changed', 'created', 'edited',
            'rescheduled', 'owner_changed'
        )
    );
