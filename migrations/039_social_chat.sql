-- ============================================================
-- MIGRATION 039 - CHAT INTERNO DO SOCIAL MEDIA
--
-- Mensagens da equipe dentro de cada criativo (peça) e de cada
-- cronograma: pedidos de alteração, lembretes, combinados. Cada
-- mensagem pertence a uma peça OU a um cronograma.
-- ============================================================

CREATE TABLE IF NOT EXISTS social_messages (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    post_id UUID REFERENCES social_posts(id) ON DELETE CASCADE,
    calendar_id UUID REFERENCES social_calendars(id) ON DELETE CASCADE,
    author_id UUID REFERENCES users(id) ON DELETE SET NULL,
    body TEXT NOT NULL,
    created_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT now(),

    CONSTRAINT social_messages_target_check
        CHECK ((post_id IS NULL) <> (calendar_id IS NULL)),
    CONSTRAINT social_messages_body_check
        CHECK (length(btrim(body)) > 0)
);

ALTER TABLE social_messages ENABLE ROW LEVEL SECURITY;

CREATE INDEX IF NOT EXISTS idx_social_messages_post
    ON social_messages (post_id, created_at);

CREATE INDEX IF NOT EXISTS idx_social_messages_calendar
    ON social_messages (calendar_id, created_at);
