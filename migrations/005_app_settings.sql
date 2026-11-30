-- ============================================================
-- MIGRATION 005 - CONFIGURAÇÕES DO APP
--
-- Guarda os parâmetros ajustáveis do painel de gestão (limites de
-- carga e regras das flags). Quando uma chave não existe na tabela,
-- o app usa o valor padrão definido em services/settings_service.py.
-- ============================================================

CREATE TABLE IF NOT EXISTS app_settings (
    key TEXT PRIMARY KEY,
    value JSONB NOT NULL,

    updated_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT now(),
    updated_by UUID,

    CONSTRAINT fk_app_settings_updated_by
        FOREIGN KEY (updated_by)
        REFERENCES users(id)
        ON DELETE SET NULL
);

-- Mesmo padrão das outras tabelas: RLS ligado e nenhuma policy.
ALTER TABLE app_settings ENABLE ROW LEVEL SECURITY;
