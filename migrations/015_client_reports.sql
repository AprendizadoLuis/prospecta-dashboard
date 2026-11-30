-- ============================================================
-- MIGRATION 015 - RELATÓRIO DO CLIENTE SALVO NO BANCO E MODELO
--
-- Somente tabelas novas: nenhuma tabela existente é alterada, e o
-- código que está no ar continua funcionando depois desta migration.
-- ============================================================


-- ------------------------------------------------------------
-- RELATÓRIO SALVO (cache)
--
-- A tela do relatório lê daqui. A Meta só é chamada para criar ou
-- atualizar a linha (em segundo plano ou pelo botão "Atualizar agora").
--
-- data      números do período e do período anterior (JSON montado por
--           services/report_metrics.py)
-- overrides ajustes manuais feitos antes de exportar:
--           {"metrics": {métrica: valor}, "texts": {bloco: texto}}.
--           Atualizar os números da Meta não apaga os ajustes.
-- ------------------------------------------------------------

CREATE TABLE IF NOT EXISTS client_report_snapshots (
    client_id UUID NOT NULL,
    since DATE NOT NULL,
    until DATE NOT NULL,

    data JSONB NOT NULL,
    overrides JSONB NOT NULL DEFAULT '{}'::jsonb,

    generated_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT now(),
    overrides_updated_at TIMESTAMP WITH TIME ZONE,
    overrides_updated_by UUID,

    PRIMARY KEY (client_id, since, until),

    CONSTRAINT fk_client_report_snapshots_client
        FOREIGN KEY (client_id)
        REFERENCES clients(id)
        ON DELETE CASCADE,

    CONSTRAINT fk_client_report_snapshots_user
        FOREIGN KEY (overrides_updated_by)
        REFERENCES users(id)
        ON DELETE SET NULL
);

-- Mesmo padrão das outras tabelas: RLS ligado e nenhuma policy.
ALTER TABLE client_report_snapshots ENABLE ROW LEVEL SECURITY;


-- ------------------------------------------------------------
-- MODELO DO RELATÓRIO POR CLIENTE
--
-- Quais blocos aparecem e com quais métricas. Cliente sem linha aqui
-- usa o modelo padrão do KPI dele (conversas, vendas ou leads).
-- ------------------------------------------------------------

CREATE TABLE IF NOT EXISTS client_report_layouts (
    client_id UUID PRIMARY KEY,

    blocks JSONB NOT NULL,

    updated_by UUID,
    updated_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT now(),

    CONSTRAINT fk_client_report_layouts_client
        FOREIGN KEY (client_id)
        REFERENCES clients(id)
        ON DELETE CASCADE,

    CONSTRAINT fk_client_report_layouts_user
        FOREIGN KEY (updated_by)
        REFERENCES users(id)
        ON DELETE SET NULL
);

ALTER TABLE client_report_layouts ENABLE ROW LEVEL SECURITY;
