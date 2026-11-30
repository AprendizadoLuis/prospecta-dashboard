-- ============================================================
-- 036: módulo de Social Media
--
-- Só cria tabelas novas; nenhuma tabela existente é alterada.
--
--   social_calendars         cronograma mensal (um por cliente por mês)
--   social_posts             peças (posts) do cronograma
--   social_approval_events   histórico de envios, ajustes e aprovações
--   social_client_settings   padrões do "Gerar mês" de cada cliente
--   social_task_links        vínculo entre tarefas do Hub e o módulo
--
-- As tarefas criadas pelo módulo continuam sendo tarefas comuns
-- (tabela tasks); o vínculo fica à parte em social_task_links.
-- ============================================================

CREATE TABLE IF NOT EXISTS social_calendars (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    client_id UUID NOT NULL REFERENCES clients(id) ON DELETE CASCADE,
    -- Competência: sempre o dia 1 do mês (2026-12-01 = dez/26).
    competence DATE NOT NULL,
    status VARCHAR(20) NOT NULL DEFAULT 'draft',
    sent_at TIMESTAMPTZ,
    approved_at TIMESTAMPTZ,
    approved_by UUID REFERENCES users(id) ON DELETE SET NULL,
    editorial_line_url TEXT,
    notes TEXT,
    created_by UUID REFERENCES users(id) ON DELETE SET NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),

    CONSTRAINT social_calendars_status_check CHECK (
        status IN ('draft', 'internal_review', 'sent', 'adjusting', 'approved')
    ),
    CONSTRAINT social_calendars_competence_check CHECK (
        EXTRACT(DAY FROM competence) = 1
    ),
    CONSTRAINT social_calendars_client_month_unique UNIQUE (client_id, competence)
);

CREATE INDEX IF NOT EXISTS idx_social_calendars_competence
    ON social_calendars (competence);


CREATE TABLE IF NOT EXISTS social_posts (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    client_id UUID NOT NULL REFERENCES clients(id) ON DELETE CASCADE,
    calendar_id UUID REFERENCES social_calendars(id) ON DELETE CASCADE,

    -- "CRIATIVO N MMM/AA": N conta as peças do cliente no mês da postagem.
    number INTEGER NOT NULL,
    code VARCHAR(40) NOT NULL,

    format VARCHAR(20) NOT NULL,
    -- Fonte da verdade para mês (competência) e semana.
    post_at TIMESTAMPTZ NOT NULL,
    pillar VARCHAR(20),
    origin VARCHAR(10) NOT NULL DEFAULT 'organic',
    status VARCHAR(20) NOT NULL DEFAULT 'pauta',

    -- Conteúdo estruturado.
    title TEXT,
    support_text TEXT,
    script TEXT,
    caption TEXT,
    hashtags TEXT,
    cta TEXT,
    references_text TEXT,

    -- Links.
    file_url TEXT,
    edit_card_url TEXT,
    published_url TEXT,

    -- Papéis (pessoas do Hub).
    owner_id UUID REFERENCES users(id) ON DELETE SET NULL,
    designer_id UUID REFERENCES users(id) ON DELETE SET NULL,
    editor_id UUID REFERENCES users(id) ON DELETE SET NULL,
    approver_id UUID REFERENCES users(id) ON DELETE SET NULL,

    -- Prazos internos.
    script_due DATE,
    recording_due DATE,
    design_due DATE,
    client_due DATE,

    status_changed_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    published_at TIMESTAMPTZ,
    created_by UUID REFERENCES users(id) ON DELETE SET NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),

    CONSTRAINT social_posts_format_check CHECK (
        format IN ('static', 'carousel', 'video', 'stories')
    ),
    CONSTRAINT social_posts_pillar_check CHECK (
        pillar IS NULL OR pillar IN (
            'authority', 'connection', 'social_proof', 'offer',
            'seasonal', 'backstage'
        )
    ),
    CONSTRAINT social_posts_origin_check CHECK (
        origin IN ('organic', 'paid', 'both')
    ),
    CONSTRAINT social_posts_status_check CHECK (
        status IN (
            'pauta', 'script', 'recording', 'design', 'internal_review',
            'client', 'adjustments', 'approved', 'published'
        )
    ),
    CONSTRAINT social_posts_number_check CHECK (number > 0)
);

CREATE INDEX IF NOT EXISTS idx_social_posts_post_at ON social_posts (post_at);
CREATE INDEX IF NOT EXISTS idx_social_posts_client ON social_posts (client_id, post_at);
CREATE INDEX IF NOT EXISTS idx_social_posts_calendar ON social_posts (calendar_id);
CREATE INDEX IF NOT EXISTS idx_social_posts_status ON social_posts (status);


CREATE TABLE IF NOT EXISTS social_approval_events (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    post_id UUID REFERENCES social_posts(id) ON DELETE CASCADE,
    calendar_id UUID REFERENCES social_calendars(id) ON DELETE CASCADE,
    kind VARCHAR(30) NOT NULL,
    round INTEGER NOT NULL DEFAULT 1,
    comment TEXT,
    created_by UUID REFERENCES users(id) ON DELETE SET NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),

    CONSTRAINT social_approval_events_kind_check CHECK (
        kind IN (
            'sent_to_client', 'client_requested_changes', 'changes_sent',
            'client_approved', 'internal_approved', 'internal_rejected'
        )
    ),
    -- Cada evento é de uma peça ou de um cronograma, nunca dos dois.
    CONSTRAINT social_approval_events_target_check CHECK (
        (post_id IS NULL) <> (calendar_id IS NULL)
    )
);

CREATE INDEX IF NOT EXISTS idx_social_events_post
    ON social_approval_events (post_id, created_at);
CREATE INDEX IF NOT EXISTS idx_social_events_calendar
    ON social_approval_events (calendar_id, created_at);


CREATE TABLE IF NOT EXISTS social_client_settings (
    client_id UUID PRIMARY KEY REFERENCES clients(id) ON DELETE CASCADE,
    video_count INTEGER NOT NULL DEFAULT 4,
    static_count INTEGER NOT NULL DEFAULT 4,
    carousel_count INTEGER NOT NULL DEFAULT 0,
    stories_count INTEGER NOT NULL DEFAULT 0,
    -- Dias da semana de postagem (ISO: 1 = segunda ... 7 = domingo).
    weekdays SMALLINT[] NOT NULL DEFAULT '{2,4}',
    post_time TIME NOT NULL DEFAULT '18:00',
    owner_id UUID REFERENCES users(id) ON DELETE SET NULL,
    designer_id UUID REFERENCES users(id) ON DELETE SET NULL,
    editor_id UUID REFERENCES users(id) ON DELETE SET NULL,
    hashtags TEXT,
    drive_folder_url TEXT,
    updated_by UUID REFERENCES users(id) ON DELETE SET NULL,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),

    CONSTRAINT social_client_settings_counts_check CHECK (
        video_count BETWEEN 0 AND 60
        AND static_count BETWEEN 0 AND 60
        AND carousel_count BETWEEN 0 AND 60
        AND stories_count BETWEEN 0 AND 60
    )
);


CREATE TABLE IF NOT EXISTS social_task_links (
    task_id UUID PRIMARY KEY REFERENCES tasks(id) ON DELETE CASCADE,
    calendar_id UUID REFERENCES social_calendars(id) ON DELETE CASCADE,
    post_id UUID REFERENCES social_posts(id) ON DELETE CASCADE,
    kind VARCHAR(20) NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),

    CONSTRAINT social_task_links_kind_check CHECK (
        kind IN (
            'planning', 'captions', 'approval', 'scheduling', 'checkin',
            'post_design', 'post_edit'
        )
    ),
    CONSTRAINT social_task_links_target_check CHECK (
        calendar_id IS NOT NULL OR post_id IS NOT NULL
    )
);

CREATE INDEX IF NOT EXISTS idx_social_task_links_calendar
    ON social_task_links (calendar_id);
CREATE INDEX IF NOT EXISTS idx_social_task_links_post
    ON social_task_links (post_id);
