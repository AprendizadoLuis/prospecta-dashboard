-- ============================================================
-- MIGRATION 040 - LINKS DE CAPA E DE VÍDEO NA PEÇA
--
-- Além da pasta do Drive (file_url) e do post publicado, a peça
-- guarda o link da capa e o link do vídeo: dá para ver o criativo no
-- feed do cronograma antes de publicar. Depois de publicado, o link
-- do Instagram passa a valer.
-- ============================================================

ALTER TABLE social_posts
    ADD COLUMN IF NOT EXISTS cover_link TEXT,
    ADD COLUMN IF NOT EXISTS video_url TEXT;
