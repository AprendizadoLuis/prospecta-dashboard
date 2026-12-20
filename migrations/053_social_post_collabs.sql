-- ============================================================
-- MIGRATION 053 - CRIATIVO EM COLLAB
--
-- Um criativo (do cliente principal) pode ser collab com outros
-- clientes: aparece nas listas e no cronograma deles também, sem
-- duplicar a peça.
-- ============================================================

CREATE TABLE IF NOT EXISTS social_post_collabs (
    post_id   UUID NOT NULL REFERENCES social_posts(id) ON DELETE CASCADE,
    client_id UUID NOT NULL REFERENCES clients(id) ON DELETE CASCADE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (post_id, client_id)
);

CREATE INDEX IF NOT EXISTS idx_social_post_collabs_client
    ON social_post_collabs (client_id);

ALTER TABLE social_post_collabs ENABLE ROW LEVEL SECURITY;
