-- ============================================================
-- MIGRATION 046 - TAREFA "ACOMPANHAR GRAVAÇÃO"
--
-- Peça de vídeo com prazo de gravação gera uma tarefa para o
-- responsável da peça acompanhar se a gravação foi feita.
-- ============================================================

ALTER TABLE social_task_links
    DROP CONSTRAINT IF EXISTS social_task_links_kind_check;

ALTER TABLE social_task_links
    ADD CONSTRAINT social_task_links_kind_check CHECK (
        kind IN (
            'calendar',
            'planning', 'captions', 'approval', 'scheduling', 'checkin',
            'post_design', 'post_edit', 'post_adjust', 'post_check',
            'post_recording'
        )
    );
