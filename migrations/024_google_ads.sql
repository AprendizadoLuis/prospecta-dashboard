-- ============================================================
-- MIGRATION 024 - GOOGLE ADS NO OVERVIEW
--
-- Cada cliente conecta a conta Google que enxerga as contas de
-- anúncio dele e escolhe quais contas fazem parte do cliente. Uma
-- sincronização (cron + atualização em segundo plano) traz os
-- números; a aba Google Ads do Overview lê somente o banco, como a
-- da Meta.
--
-- Somente tabelas novas: a versão no ar não usa nenhuma delas.
-- ============================================================


-- ------------------------------------------------------------
-- CONEXÃO DE CADA CLIENTE COM O GOOGLE ADS
-- ------------------------------------------------------------

CREATE TABLE IF NOT EXISTS client_google_ads_connections (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),

    client_id UUID NOT NULL,

    google_email TEXT,

    -- Token de longa duração, criptografado (nunca em texto puro).
    refresh_token_encrypted TEXT NOT NULL,

    status TEXT NOT NULL DEFAULT 'connected',
    last_error TEXT,

    connected_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT now(),

    CONSTRAINT uq_client_google_ads_connections_client
        UNIQUE (client_id),

    CONSTRAINT fk_client_google_ads_connections_client
        FOREIGN KEY (client_id)
        REFERENCES clients(id)
        ON DELETE CASCADE,

    CONSTRAINT chk_client_google_ads_connections_status
        CHECK (status IN ('connected', 'revoked'))
);

-- Mesmo padrão das outras tabelas: RLS ligado e nenhuma policy.
ALTER TABLE client_google_ads_connections ENABLE ROW LEVEL SECURITY;


-- ------------------------------------------------------------
-- CONTAS DE ANÚNCIO ESCOLHIDAS PARA CADA CLIENTE
--
-- customer_id e login_customer_id guardam só os dígitos
-- (1234567890). login_customer_id é a conta administradora (MCC) por
-- onde o acesso passa; o Google exige esse ID em toda consulta a uma
-- conta que está dentro de uma MCC. Conta acessada direto guarda o
-- próprio ID.
-- ------------------------------------------------------------

CREATE TABLE IF NOT EXISTS client_google_ads_accounts (
    client_id UUID NOT NULL,
    connection_id UUID NOT NULL,

    customer_id TEXT NOT NULL,
    customer_name TEXT,
    login_customer_id TEXT NOT NULL,
    currency_code TEXT,

    created_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT now(),

    PRIMARY KEY (client_id, customer_id),

    CONSTRAINT fk_client_google_ads_accounts_client
        FOREIGN KEY (client_id)
        REFERENCES clients(id)
        ON DELETE CASCADE,

    -- Desconectar o Google Ads remove as contas escolhidas junto.
    CONSTRAINT fk_client_google_ads_accounts_connection
        FOREIGN KEY (connection_id)
        REFERENCES client_google_ads_connections(id)
        ON DELETE CASCADE
);

ALTER TABLE client_google_ads_accounts ENABLE ROW LEVEL SECURITY;


-- ------------------------------------------------------------
-- NÚMEROS DIÁRIOS DE CADA CONTA
--
-- Uma linha por conta por dia; dia sem veiculação não tem linha.
--
-- conversion_actions  {"nome da ação de conversão": quantidade}
-- conversion_values   {"nome da ação de conversão": valor}
--
-- As ações usam "todas as conversões" do Google, para incluir também
-- as ações secundárias (ex.: cliques no WhatsApp). Guardar tudo
-- permite criar qualquer coluna sem buscar o histórico de novo.
-- ------------------------------------------------------------

CREATE TABLE IF NOT EXISTS google_ads_daily_insights (
    customer_id TEXT NOT NULL,
    day DATE NOT NULL,

    cost NUMERIC(14, 2) NOT NULL DEFAULT 0,
    impressions BIGINT NOT NULL DEFAULT 0,
    clicks BIGINT NOT NULL DEFAULT 0,
    conversions NUMERIC(14, 2) NOT NULL DEFAULT 0,
    conversions_value NUMERIC(14, 2) NOT NULL DEFAULT 0,

    conversion_actions JSONB NOT NULL DEFAULT '{}'::jsonb,
    conversion_values JSONB NOT NULL DEFAULT '{}'::jsonb,

    PRIMARY KEY (customer_id, day)
);

ALTER TABLE google_ads_daily_insights ENABLE ROW LEVEL SECURITY;

CREATE INDEX IF NOT EXISTS idx_google_ads_daily_insights_day
    ON google_ads_daily_insights (day);


-- Até onde cada conta já foi sincronizada (mesma regra de
-- meta_insights_sync: o intervalo é sempre contínuo).
CREATE TABLE IF NOT EXISTS google_ads_insights_sync (
    customer_id TEXT PRIMARY KEY,

    synced_from DATE,
    synced_until DATE,

    -- Última tentativa, com sucesso ou não.
    synced_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT now(),
    last_error TEXT
);

ALTER TABLE google_ads_insights_sync ENABLE ROW LEVEL SECURITY;
