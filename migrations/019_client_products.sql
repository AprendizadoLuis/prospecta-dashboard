-- ============================================================
-- MIGRATION 019 - PRODUTOS DOS CLIENTES
--
-- Somente tabelas novas: o código que está no ar continua
-- funcionando depois desta migration.
--
-- products: o catálogo (Gestão de tráfego pago, Social media...),
-- editável em Configurações.
--
-- client_products: quais produtos cada cliente contratou e quem é o
-- responsável por cada um. Produto com uses_client_manager (gestão de
-- tráfego) não guarda responsável: vale o gestor do cliente
-- (clients.responsible_user_id), que já existe.
-- ============================================================

CREATE TABLE IF NOT EXISTS products (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),

    name VARCHAR(80) NOT NULL,

    -- O responsável é o gestor do cliente, não um campo à parte.
    uses_client_manager BOOLEAN NOT NULL DEFAULT FALSE,

    -- Desativado: some do cadastro, mas continua nos clientes que já têm.
    is_active BOOLEAN NOT NULL DEFAULT TRUE,

    sort_order INTEGER NOT NULL DEFAULT 0,

    created_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT now()
);

-- Mesmo padrão das outras tabelas: RLS ligado e nenhuma policy.
ALTER TABLE products ENABLE ROW LEVEL SECURITY;

CREATE UNIQUE INDEX IF NOT EXISTS uq_products_name
    ON products (lower(name));


CREATE TABLE IF NOT EXISTS client_products (
    client_id UUID NOT NULL,
    product_id UUID NOT NULL,

    responsible_user_id UUID,

    created_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT now(),

    PRIMARY KEY (client_id, product_id),

    CONSTRAINT fk_client_products_client
        FOREIGN KEY (client_id)
        REFERENCES clients(id)
        ON DELETE CASCADE,

    CONSTRAINT fk_client_products_product
        FOREIGN KEY (product_id)
        REFERENCES products(id)
        ON DELETE CASCADE,

    CONSTRAINT fk_client_products_responsible
        FOREIGN KEY (responsible_user_id)
        REFERENCES users(id)
        ON DELETE SET NULL
);

ALTER TABLE client_products ENABLE ROW LEVEL SECURITY;

CREATE INDEX IF NOT EXISTS idx_client_products_product
    ON client_products (product_id);

CREATE INDEX IF NOT EXISTS idx_client_products_responsible
    ON client_products (responsible_user_id);


-- ------------------------------------------------------------
-- CATÁLOGO INICIAL
-- ------------------------------------------------------------

INSERT INTO products (name, uses_client_manager, sort_order)
SELECT seed.name, seed.uses_client_manager, seed.sort_order
FROM (
    VALUES
        ('Gestão de tráfego pago', TRUE, 1),
        ('Mentoria de tráfego pago', FALSE, 2),
        ('Implementação de CRM', FALSE, 3),
        ('Social media', FALSE, 4)
) AS seed (name, uses_client_manager, sort_order)
WHERE NOT EXISTS (
    SELECT 1 FROM products p WHERE lower(p.name) = lower(seed.name)
);


-- ------------------------------------------------------------
-- CLIENTES QUE JÁ EXISTEM
--
-- Todo cliente com gestor definido hoje é de gestão de tráfego: ele
-- já entra com esse produto. Os outros produtos são marcados na tela.
-- ------------------------------------------------------------

INSERT INTO client_products (client_id, product_id)
SELECT c.id, p.id
FROM clients c
JOIN products p ON lower(p.name) = lower('Gestão de tráfego pago')
WHERE c.responsible_user_id IS NOT NULL
ON CONFLICT DO NOTHING;
