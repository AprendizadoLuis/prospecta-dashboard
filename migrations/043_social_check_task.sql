-- ============================================================
-- MIGRATION 043 - TAREFA "CONFERIR NO FEED"
--
-- Peça em Aprovado/Programado gera uma tarefa para o responsável da
-- peça conferir, um dia útil depois da postagem, se ela foi para o
-- feed. Concluir a tarefa marca a peça como Publicada.
-- ============================================================

ALTER TABLE social_task_links
    DROP CONSTRAINT IF EXISTS social_task_links_kind_check;

ALTER TABLE social_task_links
    ADD CONSTRAINT social_task_links_kind_check CHECK (
        kind IN (
            'calendar',
            'planning', 'captions', 'approval', 'scheduling', 'checkin',
            'post_design', 'post_edit', 'post_adjust', 'post_check'
        )
    );
