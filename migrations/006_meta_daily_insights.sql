-- ============================================================
-- MIGRATION 006 - NÚMEROS DIÁRIOS DA META PARA O OVERVIEW
--
-- O Overview passa a ler somente o banco. Uma sincronização
-- (cron + atualização em segundo plano) traz os números da Meta.
--
-- A tabela antiga meta_overview_cache continua existindo para a
-- versão que ainda está no ar; ela deixa de ser usada pelo app novo.
-- ============================================================


-- Uma linha por conta de anúncio por dia. Só métricas que podem ser
-- somadas entre dias. Dia sem veiculação não tem linha.
CREATE TABLE IF NOT EXISTS meta_daily_insights (
    ad_account_id TEXT NOT NULL,
    day DATE NOT NULL,

    spend NUMERIC(14, 2) NOT NULL DEFAULT 0,
    impressions BIGINT NOT NULL DEFAULT 0,
    link_clicks NUMERIC(14, 2) NOT NULL DEFAULT 0,
    conversations NUMERIC(14, 2) NOT NULL DEFAULT 0,

    PRIMARY KEY (ad_account_id, day)
);

ALTER TABLE meta_daily_insights ENABLE ROW LEVEL SECURITY;

CREATE INDEX IF NOT EXISTS idx_meta_daily_insights_day
    ON meta_daily_insights (day);


-- Até onde cada conta já foi sincronizada. O intervalo
-- [synced_from, synced_until] é sempre contínuo; fica vazio (NULL)
-- quando a conta só teve tentativas com erro.
CREATE TABLE IF NOT EXISTS meta_insights_sync (
    ad_account_id TEXT PRIMARY KEY,

    synced_from DATE,
    synced_until DATE,

    -- Última tentativa, com sucesso ou não.
    synced_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT now(),
    last_error TEXT
);

ALTER TABLE meta_insights_sync ENABLE ROW LEVEL SECURITY;


-- Alcance por período: pessoas únicas não podem ser somadas entre
-- dias, então o alcance é guardado para cada período consultado.
CREATE TABLE IF NOT EXISTS meta_period_reach (
    ad_account_id TEXT NOT NULL,
    since DATE NOT NULL,
    until DATE NOT NULL,

    reach BIGINT NOT NULL DEFAULT 0,
    fetched_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT now(),

    PRIMARY KEY (ad_account_id, since, until)
);

ALTER TABLE meta_period_reach ENABLE ROW LEVEL SECURITY;
