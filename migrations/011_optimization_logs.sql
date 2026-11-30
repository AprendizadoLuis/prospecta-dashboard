-- ============================================================
-- MIGRATION 011 - LOG DE OTIMIZAÇÕES
--
-- O que foi mudado em cada conta de anúncio, quando, por quem e por
-- quê. Aparece na aba Log do cliente e como marcador no gráfico do
-- relatório. Tabela nova: nada do que existe é alterado.
-- ============================================================

CREATE TABLE IF NOT EXISTS optimization_logs (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),

    client_id UUID NOT NULL,

    -- Conta de anúncio da Meta (ex.: act_123). Vazio quando a mudança
    -- não é de uma conta específica ou o cliente ainda não conectou.
    ad_account_id TEXT,

    occurred_at TIMESTAMP WITH TIME ZONE NOT NULL,

    level TEXT NOT NULL DEFAULT 'account',
    entity_id TEXT,
    entity_name TEXT,

    category TEXT NOT NULL,

    change_summary TEXT NOT NULL,
    before_value TEXT,
    after_value TEXT,

    -- O porquê da mudança.
    hypothesis TEXT,

    author_id UUID,

    source TEXT NOT NULL DEFAULT 'manual',
    status TEXT NOT NULL DEFAULT 'confirmed',

    client_visible BOOLEAN NOT NULL DEFAULT FALSE,

    -- Tarefa que deu origem ao registro.
    task_id UUID,

    -- Impacto em 7 dias: preenchido por uma rotina futura (fase 3).
    impact_kpi TEXT,
    impact_before NUMERIC(14, 4),
    impact_after NUMERIC(14, 4),
    impact_status TEXT,

    -- Agrupa mudanças importadas juntas (fase 2).
    group_key TEXT,

    created_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT now(),
    updated_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT now(),

    CONSTRAINT fk_optimization_logs_client
        FOREIGN KEY (client_id)
        REFERENCES clients(id)
        ON DELETE CASCADE,

    -- O registro continua no histórico se o autor ou a tarefa sumirem.
    CONSTRAINT fk_optimization_logs_author
        FOREIGN KEY (author_id)
        REFERENCES users(id)
        ON DELETE SET NULL,

    CONSTRAINT fk_optimization_logs_task
        FOREIGN KEY (task_id)
        REFERENCES tasks(id)
        ON DELETE SET NULL,

    CONSTRAINT chk_optimization_logs_level
        CHECK (level IN ('account', 'campaign', 'adset', 'ad')),

    CONSTRAINT chk_optimization_logs_category
        CHECK (
            category IN (
                'orcamento',
                'publico',
                'criativo',
                'lance_objetivo',
                'estrutura',
                'pausa_ativacao',
                'pagina_oferta',
                'rastreamento'
            )
        ),

    CONSTRAINT chk_optimization_logs_source
        CHECK (source IN ('manual', 'meta', 'google')),

    CONSTRAINT chk_optimization_logs_status
        CHECK (status IN ('draft', 'confirmed')),

    CONSTRAINT chk_optimization_logs_impact_status
        CHECK (
            impact_status IS NULL
            OR impact_status IN (
                'positivo', 'negativo', 'neutro', 'inconclusivo'
            )
        ),

    CONSTRAINT chk_optimization_logs_summary
        CHECK (length(btrim(change_summary)) > 0),

    -- Registro confirmado de orçamento, público ou criativo precisa do
    -- porquê. Rascunhos (importados) podem ficar sem até a confirmação.
    CONSTRAINT chk_optimization_logs_hypothesis
        CHECK (
            status = 'draft'
            OR category NOT IN ('orcamento', 'publico', 'criativo')
            OR length(btrim(COALESCE(hypothesis, ''))) > 0
        )
);

-- Mesmo padrão das outras tabelas: RLS ligado e nenhuma policy.
ALTER TABLE optimization_logs ENABLE ROW LEVEL SECURITY;

CREATE INDEX IF NOT EXISTS idx_optimization_logs_client_occurred
    ON optimization_logs (client_id, occurred_at);

CREATE INDEX IF NOT EXISTS idx_optimization_logs_task
    ON optimization_logs (task_id);
