-- ============================================================
-- MIGRATION 052 - ETAPAS DO CRONOGRAMA NA PEÇA
--
-- Depois de Roteiro e copy: "Cronograma em aprovação" (plan_client) e
-- "Cronograma aprovado" (plan_approved). As peças acompanham o
-- cronograma; sem resposta em N dias úteis, o cronograma é aprovado.
-- ============================================================

ALTER TABLE social_posts DROP CONSTRAINT IF EXISTS social_posts_status_check;

ALTER TABLE social_posts ADD CONSTRAINT social_posts_status_check CHECK (
    status IN (
        'pauta', 'script', 'plan_client', 'plan_approved', 'recording',
        'design', 'internal_review', 'client', 'adjustments', 'approved',
        'scheduled', 'published'
    )
);

-- Cronograma com o cliente: as peças em Pauta/Roteiro esperam junto.
UPDATE social_posts p
SET status = 'plan_client',
    client_since = COALESCE(cal.client_since, now()),
    status_changed_at = COALESCE(cal.client_since, now()),
    updated_at = now()
FROM social_calendars cal
WHERE cal.id = p.calendar_id
  AND cal.status = 'client'
  AND p.status IN ('pauta', 'script');

-- Cronograma aprovado: as peças em Pauta/Roteiro estão em "Cronograma aprovado".
UPDATE social_posts p
SET status = 'plan_approved',
    status_changed_at = COALESCE(cal.approved_at, now()),
    updated_at = now()
FROM social_calendars cal
WHERE cal.id = p.calendar_id
  AND cal.status = 'approved'
  AND p.status IN ('pauta', 'script');
