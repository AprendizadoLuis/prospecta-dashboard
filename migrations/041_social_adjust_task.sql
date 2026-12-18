-- ============================================================
-- MIGRATION 041 - TAREFA DE AJUSTE DA REVISÃO INTERNA
--
-- Peça reprovada na Revisão interna gera uma tarefa de ajuste (prazo
-- de 24h) para o designer ou o editor. Concluir a tarefa devolve a
-- peça para a Revisão interna.
-- ============================================================

ALTER TABLE social_task_links
    DROP CONSTRAINT IF EXISTS social_task_links_kind_check;

ALTER TABLE social_task_links
    ADD CONSTRAINT social_task_links_kind_check CHECK (
        kind IN (
            'calendar',
            'planning', 'captions', 'approval', 'scheduling', 'checkin',
            'post_design', 'post_edit', 'post_adjust'
        )
    );
