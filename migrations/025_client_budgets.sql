-- ============================================================
-- MIGRATION 025 - ORÇAMENTO MENSAL DOS CLIENTES (PACE)
--
-- Somente colunas novas e opcionais: o código que já está no ar
-- continua funcionando depois desta migration.
--
-- Um valor fixo por plataforma, em reais. Vazio (ou zero) quer dizer
-- que o cliente não investe naquela plataforma. A tela de Pace de
-- investimento compara o gasto diário com esse orçamento.
-- ============================================================

ALTER TABLE clients
    ADD COLUMN IF NOT EXISTS meta_monthly_budget NUMERIC(14, 2);

ALTER TABLE clients
    ADD COLUMN IF NOT EXISTS google_monthly_budget NUMERIC(14, 2);

ALTER TABLE clients DROP CONSTRAINT IF EXISTS chk_clients_monthly_budgets;

ALTER TABLE clients
    ADD CONSTRAINT chk_clients_monthly_budgets
    CHECK (
        (meta_monthly_budget IS NULL OR meta_monthly_budget >= 0)
        AND (google_monthly_budget IS NULL OR google_monthly_budget >= 0)
    );
