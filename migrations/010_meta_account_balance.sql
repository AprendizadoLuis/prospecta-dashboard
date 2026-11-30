-- ============================================================
-- MIGRATION 010 - SALDO E SITUAÇÃO DA CONTA DE ANÚNCIO
--
-- Guardados junto com a sincronização de cada conta, para o Overview
-- mostrar o saldo das contas pré-pagas (Pix/boleto) e avisar quando a
-- Meta sinaliza problema de pagamento. Somente colunas novas.
-- ============================================================

-- Situação da conta na Meta (1 = ativa, 3 = pagamento pendente, ...).
ALTER TABLE meta_insights_sync
    ADD COLUMN IF NOT EXISTS account_status INTEGER;

-- TRUE = pré-paga (adiciona saldo por Pix/boleto). FALSE = cartão.
ALTER TABLE meta_insights_sync
    ADD COLUMN IF NOT EXISTS is_prepay BOOLEAN;

-- Saldo disponível das contas pré-pagas. NULL para cartão.
ALTER TABLE meta_insights_sync
    ADD COLUMN IF NOT EXISTS available_balance NUMERIC(14, 2);

-- Forma de pagamento como a Meta descreve (ex.: "VISA *1234").
ALTER TABLE meta_insights_sync
    ADD COLUMN IF NOT EXISTS funding_label TEXT;

ALTER TABLE meta_insights_sync
    ADD COLUMN IF NOT EXISTS info_fetched_at TIMESTAMP WITH TIME ZONE;
