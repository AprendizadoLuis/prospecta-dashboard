-- De onde veio o ajuste da peça em "Ajustes": 'internal' (reprovada na
-- Revisão interna) ou 'client' (pedido do cliente).
ALTER TABLE social_posts
    ADD COLUMN IF NOT EXISTS adjust_source TEXT;

ALTER TABLE social_posts DROP CONSTRAINT IF EXISTS chk_social_posts_adjust_source;
ALTER TABLE social_posts ADD CONSTRAINT chk_social_posts_adjust_source
    CHECK (adjust_source IS NULL OR adjust_source IN ('internal', 'client'));

UPDATE social_posts SET adjust_source = 'client'
WHERE status = 'adjustments' AND adjust_source IS NULL;

-- Peças reprovadas na Revisão interna que voltaram para Design e edição
-- com a tarefa de ajuste aberta passam para Ajustes.
UPDATE social_posts p
SET status = 'adjustments', adjust_source = 'internal',
    status_changed_at = now(), updated_at = now()
WHERE p.status = 'design'
  AND EXISTS (
      SELECT 1 FROM social_task_links l JOIN tasks t ON t.id = l.task_id
      WHERE l.post_id = p.id AND l.kind = 'post_adjust'
        AND t.status NOT IN ('completed', 'cancelled', 'not_done')
  );
