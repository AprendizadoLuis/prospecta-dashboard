-- ============================================================
-- MIGRATION 048 - ETAPAS "APROVADO" E "PROGRAMADO" SEPARADAS
--
-- A antiga etapa "Aprovado/Programado" vira duas: Aprovado (o cliente
-- aprovou, falta programar) e Programado (agendado na plataforma).
-- O que já estava em "Aprovado/Programado" passa para Programado.
-- ============================================================

ALTER TABLE social_posts DROP CONSTRAINT IF EXISTS social_posts_status_check;

ALTER TABLE social_posts ADD CONSTRAINT social_posts_status_check CHECK (
    status IN (
        'pauta', 'script', 'recording', 'design', 'internal_review',
        'client', 'adjustments', 'approved', 'scheduled', 'published'
    )
);

UPDATE social_posts
SET status = 'scheduled', scheduled = TRUE, updated_at = now()
WHERE status = 'approved';
