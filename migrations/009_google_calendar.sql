-- ============================================================
-- MIGRATION 009 - AGENDA DO GOOGLE POR GESTOR
--
-- Cada gestor conecta a própria agenda. Os eventos são copiados para
-- calendar_events e classificados por cliente (gatilhos) e por tipo
-- de tarefa (código entre colchetes, ex.: [REC]).
--
-- As tabelas agenda_categories, calendar_events e
-- client_calendar_triggers já existiam; aqui só se completa o que
-- faltava. A versão no ar não usa nenhuma delas.
-- ============================================================


-- ------------------------------------------------------------
-- CONEXÃO DE CADA USUÁRIO COM O GOOGLE
-- ------------------------------------------------------------

CREATE TABLE IF NOT EXISTS user_google_connections (
    user_id UUID PRIMARY KEY,

    google_email TEXT,

    -- Token de longa duração, criptografado (nunca em texto puro).
    refresh_token_encrypted TEXT NOT NULL,

    status TEXT NOT NULL DEFAULT 'connected',
    last_error TEXT,

    connected_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT now(),
    last_synced_at TIMESTAMP WITH TIME ZONE,

    CONSTRAINT fk_user_google_connections_user
        FOREIGN KEY (user_id)
        REFERENCES users(id)
        ON DELETE CASCADE,

    CONSTRAINT chk_user_google_connections_status
        CHECK (status IN ('connected', 'revoked'))
);

-- Mesmo padrão das outras tabelas: RLS ligado e nenhuma policy.
ALTER TABLE user_google_connections ENABLE ROW LEVEL SECURITY;


-- ------------------------------------------------------------
-- EVENTOS
--
-- Uma reunião com dois gestores convidados tem o mesmo ID do Google
-- nas duas agendas, e o tempo conta para os dois. Por isso a chave
-- passa a ser (usuário, evento) em vez de só o evento.
-- ------------------------------------------------------------

ALTER TABLE calendar_events DROP CONSTRAINT IF EXISTS unique_google_event;

ALTER TABLE calendar_events
    DROP CONSTRAINT IF EXISTS unique_user_google_event;

ALTER TABLE calendar_events
    ADD CONSTRAINT unique_user_google_event
    UNIQUE (user_id, google_event_id);

CREATE INDEX IF NOT EXISTS idx_calendar_events_user_start
    ON calendar_events (user_id, starts_at);

CREATE INDEX IF NOT EXISTS idx_calendar_events_starts_at
    ON calendar_events (starts_at);

CREATE INDEX IF NOT EXISTS idx_calendar_events_client
    ON calendar_events (client_id);


-- ------------------------------------------------------------
-- TIPOS DE TAREFA
-- REC, OTM e INT já existiam. Os demais podem ser criados na tela.
-- ------------------------------------------------------------

INSERT INTO agenda_categories (name, code)
VALUES
    ('Reunião interna', 'REI'),
    ('Treinamento', 'TRE')
ON CONFLICT (code) DO NOTHING;
