-- Orientações para a edição do vídeo (onde estão os vídeos, detalhes para o editor).
ALTER TABLE social_posts ADD COLUMN IF NOT EXISTS edit_notes TEXT;

-- Formato "Orgânico" (foto da pessoa) nas peças e na quantidade padrão por mês.
ALTER TABLE social_posts DROP CONSTRAINT IF EXISTS social_posts_format_check;
ALTER TABLE social_posts ADD CONSTRAINT social_posts_format_check
    CHECK (format IN ('static', 'carousel', 'video', 'stories', 'organic'));

ALTER TABLE social_client_settings
    ADD COLUMN IF NOT EXISTS organic_count INTEGER NOT NULL DEFAULT 0;
ALTER TABLE social_client_settings DROP CONSTRAINT IF EXISTS social_client_settings_organic_count_check;
ALTER TABLE social_client_settings ADD CONSTRAINT social_client_settings_organic_count_check
    CHECK (organic_count BETWEEN 0 AND 60);
