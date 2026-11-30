-- ============================================================
-- MIGRATION 031 - MODELOS DE TAREFA (EX.: ONBOARDING DE CLIENTE)
--
-- Um modelo é uma lista de tarefas. Cada tarefa do modelo tem board,
-- etapas (responsável padrão como nos templates de fluxo e duração em
-- dias úteis), prazo relativo em dias úteis a partir do início (D+2),
-- checklist (uma linha por item) e estimativa de horas.
--
-- Iniciar um modelo para um cliente e uma data cria as tarefas de uma
-- vez (services/task_model_service.py). Cada início fica registrado em
-- task_model_runs, e as tarefas criadas apontam para ele.
--
-- Depende da 030 (boards e etapas).
-- ============================================================

CREATE TABLE IF NOT EXISTS task_models (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    name VARCHAR(80) NOT NULL,
    description TEXT,
    is_archived BOOLEAN NOT NULL DEFAULT FALSE,
    created_by UUID,
    created_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT now(),
    updated_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT now(),

    CONSTRAINT fk_task_models_created_by
        FOREIGN KEY (created_by) REFERENCES users(id) ON DELETE SET NULL,
    CONSTRAINT chk_task_models_name CHECK (length(btrim(name)) > 0)
);

ALTER TABLE task_models ENABLE ROW LEVEL SECURITY;


CREATE TABLE IF NOT EXISTS task_model_items (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    model_id UUID NOT NULL,
    position INTEGER NOT NULL,
    title VARCHAR(255) NOT NULL,
    description TEXT,
    board_id UUID NOT NULL,
    task_type VARCHAR(30) NOT NULL DEFAULT 'onboarding',
    priority VARCHAR(20) NOT NULL DEFAULT 'medium',
    estimated_hours NUMERIC(6, 2) NOT NULL DEFAULT 1,

    -- Prazo da tarefa: D+n dias úteis a partir do início do modelo.
    offset_days INTEGER NOT NULL DEFAULT 0,

    -- Checklist: um item por linha (vira as subtarefas).
    checklist TEXT,

    CONSTRAINT fk_task_model_items_model
        FOREIGN KEY (model_id) REFERENCES task_models(id) ON DELETE CASCADE,
    CONSTRAINT fk_task_model_items_board
        FOREIGN KEY (board_id) REFERENCES boards(id) ON DELETE RESTRICT,
    CONSTRAINT uq_task_model_items_position UNIQUE (model_id, position),
    CONSTRAINT chk_task_model_items_offset CHECK (offset_days BETWEEN 0 AND 365),
    CONSTRAINT chk_task_model_items_hours
        CHECK (estimated_hours > 0 AND estimated_hours <= 999),
    CONSTRAINT chk_task_model_items_title CHECK (length(btrim(title)) > 0)
);

ALTER TABLE task_model_items ENABLE ROW LEVEL SECURITY;


-- Etapas de cada tarefa do modelo (as do board que ela usa). Sem
-- linha = etapa fora. O responsável padrão segue as mesmas opções dos
-- templates; vazio = escolhido ao iniciar o modelo.
CREATE TABLE IF NOT EXISTS task_model_item_stages (
    item_id UUID NOT NULL,
    board_stage_id UUID NOT NULL,
    default_kind VARCHAR(20),
    default_user_id UUID,
    default_product_id UUID,
    days INTEGER NOT NULL DEFAULT 0,

    PRIMARY KEY (item_id, board_stage_id),

    CONSTRAINT fk_task_model_item_stages_item
        FOREIGN KEY (item_id) REFERENCES task_model_items(id) ON DELETE CASCADE,
    CONSTRAINT fk_task_model_item_stages_stage
        FOREIGN KEY (board_stage_id) REFERENCES board_stages(id) ON DELETE RESTRICT,
    CONSTRAINT fk_task_model_item_stages_user
        FOREIGN KEY (default_user_id) REFERENCES users(id) ON DELETE SET NULL,
    CONSTRAINT fk_task_model_item_stages_product
        FOREIGN KEY (default_product_id) REFERENCES products(id) ON DELETE SET NULL,
    CONSTRAINT chk_task_model_item_stages_default
        CHECK (default_kind IS NULL OR default_kind IN
               ('user', 'client_manager', 'client_product', 'creator')),
    CONSTRAINT chk_task_model_item_stages_days CHECK (days BETWEEN 0 AND 365)
);

ALTER TABLE task_model_item_stages ENABLE ROW LEVEL SECURITY;


CREATE TABLE IF NOT EXISTS task_model_runs (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    model_id UUID,
    model_name VARCHAR(80) NOT NULL,
    client_id UUID NOT NULL,
    start_date DATE NOT NULL,
    created_by UUID,
    created_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT now(),

    CONSTRAINT fk_task_model_runs_model
        FOREIGN KEY (model_id) REFERENCES task_models(id) ON DELETE SET NULL,
    CONSTRAINT fk_task_model_runs_client
        FOREIGN KEY (client_id) REFERENCES clients(id) ON DELETE CASCADE,
    CONSTRAINT fk_task_model_runs_created_by
        FOREIGN KEY (created_by) REFERENCES users(id) ON DELETE SET NULL
);

ALTER TABLE task_model_runs ENABLE ROW LEVEL SECURITY;

ALTER TABLE tasks ADD COLUMN IF NOT EXISTS model_run_id UUID;

ALTER TABLE tasks DROP CONSTRAINT IF EXISTS fk_tasks_model_run;
ALTER TABLE tasks ADD CONSTRAINT fk_tasks_model_run
    FOREIGN KEY (model_run_id) REFERENCES task_model_runs(id) ON DELETE SET NULL;


-- ------------------------------------------------------------
-- Modelo de exemplo: "Onboarding de cliente", no board padrão, com
-- só a primeira etapa (gestor do cliente) e o fim. Pode ser editado
-- ou excluído em Configurações > Modelos de tarefa.
-- ------------------------------------------------------------

DO $$
DECLARE
    v_board UUID;
    v_first UUID;
    v_model UUID;
    v_item UUID;
    v_row RECORD;
BEGIN
    IF EXISTS (SELECT 1 FROM task_models) THEN
        RETURN;
    END IF;

    SELECT id INTO v_board FROM boards
    WHERE is_default AND NOT is_archived
    LIMIT 1;

    IF v_board IS NULL THEN
        RETURN;
    END IF;

    SELECT id INTO v_first FROM board_stages
    WHERE board_id = v_board AND kind <> 'final'
    ORDER BY position
    LIMIT 1;

    INSERT INTO task_models (name, description)
    VALUES (
        'Onboarding de cliente',
        'Primeiros passos de um cliente novo: kickoff, acessos, rastreamento e a primeira campanha.'
    )
    RETURNING id INTO v_model;

    FOR v_row IN
        SELECT * FROM (VALUES
            (0, 'Reunião de kickoff', 'meeting', 1.0, 1,
             E'Agendar a reunião\nEnviar a pauta\nRegistrar a ata e os próximos passos'),
            (1, 'Coletar acessos', 'onboarding', 1.0, 2,
             E'Business Manager\nConta de anúncios\nGoogle Ads\nGoogle Analytics 4\nSite / gerenciador de tags'),
            (2, 'Configurar pixel e conversões', 'onboarding', 2.0, 4,
             E'Pixel / API de conversões\nEventos de conversão\nTeste das conversões'),
            (3, 'Planejar a primeira campanha', 'campaign', 3.0, 5,
             E'Objetivo e público\nOrçamento\nCriativos necessários')
        ) AS item(position, title, task_type, hours, offset_days, checklist)
    LOOP
        INSERT INTO task_model_items (
            model_id, position, title, board_id, task_type,
            estimated_hours, offset_days, checklist
        )
        VALUES (
            v_model, v_row.position, v_row.title, v_board, v_row.task_type,
            v_row.hours, v_row.offset_days, v_row.checklist
        )
        RETURNING id INTO v_item;

        INSERT INTO task_model_item_stages (item_id, board_stage_id, default_kind, days)
        VALUES (v_item, v_first, 'client_manager', 0);
    END LOOP;
END $$;
