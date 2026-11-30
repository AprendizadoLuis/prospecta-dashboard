-- ============================================================
-- MIGRATION 020 - PRODUTO DAS TAREFAS E NOVOS TIPOS DE USUÁRIO
--
-- Somente colunas opcionais e listas ampliadas: o código que está no
-- ar continua funcionando depois desta migration.
--
-- users.role ganha 'social_media' e 'designer' (mesmas permissões do
-- gestor de tráfego, que é o 'user').
--
-- tasks.product_id / task_recurrences.product_id: de qual produto do
-- cliente é a tarefa (tráfego, social...). É o que diz quem é o
-- responsável pela conta naquela tarefa.
--
-- products.default_role: o produto que já vem marcado quando alguém
-- desse tipo de usuário cria uma tarefa.
-- ============================================================


-- ------------------------------------------------------------
-- TIPOS DE USUÁRIO
-- ------------------------------------------------------------

ALTER TABLE users DROP CONSTRAINT IF EXISTS users_role_check;

ALTER TABLE users
    ADD CONSTRAINT users_role_check
    CHECK (
        role IN (
            'admin',
            'coordenador',
            'manager',
            'user',
            'social_media',
            'designer'
        )
    );


-- ------------------------------------------------------------
-- TIPO DE TAREFA "DESIGN"
-- ------------------------------------------------------------

ALTER TABLE tasks DROP CONSTRAINT IF EXISTS chk_tasks_type;

ALTER TABLE tasks
    ADD CONSTRAINT chk_tasks_type
    CHECK (
        task_type IN (
            'campaign',
            'creative',
            'design',
            'optimization',
            'report',
            'onboarding',
            'meeting',
            'support',
            'other'
        )
    );


-- ------------------------------------------------------------
-- PRODUTO PADRÃO DE CADA TIPO DE USUÁRIO
-- ------------------------------------------------------------

ALTER TABLE products
    ADD COLUMN IF NOT EXISTS default_role VARCHAR(30);

UPDATE products
SET default_role = 'user'
WHERE uses_client_manager
  AND default_role IS NULL
  AND lower(name) = lower('Gestão de tráfego pago');

UPDATE products
SET default_role = 'social_media'
WHERE default_role IS NULL
  AND lower(name) = lower('Social media');


-- ------------------------------------------------------------
-- PRODUTO DA TAREFA E DA RECORRÊNCIA
-- ------------------------------------------------------------

ALTER TABLE tasks
    ADD COLUMN IF NOT EXISTS product_id UUID;

ALTER TABLE tasks DROP CONSTRAINT IF EXISTS fk_tasks_product;

ALTER TABLE tasks
    ADD CONSTRAINT fk_tasks_product
    FOREIGN KEY (product_id)
    REFERENCES products(id)
    ON DELETE SET NULL;

CREATE INDEX IF NOT EXISTS idx_tasks_product
    ON tasks (product_id);

ALTER TABLE task_recurrences
    ADD COLUMN IF NOT EXISTS product_id UUID;

ALTER TABLE task_recurrences DROP CONSTRAINT IF EXISTS fk_task_recurrences_product;

ALTER TABLE task_recurrences
    ADD CONSTRAINT fk_task_recurrences_product
    FOREIGN KEY (product_id)
    REFERENCES products(id)
    ON DELETE SET NULL;

-- Até aqui todas as tarefas eram de tráfego.
UPDATE tasks
SET product_id = p.id
FROM products p
WHERE tasks.product_id IS NULL
  AND lower(p.name) = lower('Gestão de tráfego pago');

UPDATE task_recurrences
SET product_id = p.id
FROM products p
WHERE task_recurrences.product_id IS NULL
  AND lower(p.name) = lower('Gestão de tráfego pago');
