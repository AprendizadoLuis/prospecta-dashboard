-- ============================================================
-- MIGRATION 007 - KPI POR CLIENTE E TODAS AS AÇÕES DA META
--
-- Somente mudanças aditivas, com valor padrão: o código que já está
-- no ar continua funcionando.
-- ============================================================


-- ------------------------------------------------------------
-- CLIENTES: qual KPI mede o cliente e, se quiser, a meta dele
-- ------------------------------------------------------------

-- Todo cliente existente continua medido por conversas iniciadas.
ALTER TABLE clients
    ADD COLUMN IF NOT EXISTS kpi_type TEXT NOT NULL DEFAULT 'conversations';

ALTER TABLE clients
    ADD COLUMN IF NOT EXISTS kpi_target NUMERIC(14, 2);

ALTER TABLE clients DROP CONSTRAINT IF EXISTS chk_clients_kpi_type;

ALTER TABLE clients
    ADD CONSTRAINT chk_clients_kpi_type
    CHECK (
        kpi_type IN (
            'conversations',
            'roas',
            'cost_per_purchase',
            'cost_per_lead'
        )
    );

ALTER TABLE clients DROP CONSTRAINT IF EXISTS chk_clients_kpi_target;

ALTER TABLE clients
    ADD CONSTRAINT chk_clients_kpi_target
    CHECK (kpi_target IS NULL OR kpi_target > 0);


-- ------------------------------------------------------------
-- NÚMEROS DIÁRIOS: cliques e todas as ações devolvidas pela Meta
--
-- actions        {"tipo da ação": quantidade}   ex.: compras, leads
-- action_values  {"tipo da ação": valor em R$}  ex.: valor das compras
--
-- Guardar tudo permite criar qualquer coluna no Overview sem ter que
-- buscar o histórico de novo na Meta.
-- ------------------------------------------------------------

ALTER TABLE meta_daily_insights
    ADD COLUMN IF NOT EXISTS clicks BIGINT NOT NULL DEFAULT 0;

ALTER TABLE meta_daily_insights
    ADD COLUMN IF NOT EXISTS actions JSONB NOT NULL DEFAULT '{}'::jsonb;

ALTER TABLE meta_daily_insights
    ADD COLUMN IF NOT EXISTS action_values JSONB NOT NULL DEFAULT '{}'::jsonb;
