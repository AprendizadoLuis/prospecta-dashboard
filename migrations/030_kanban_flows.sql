-- ============================================================
-- MIGRATION 030 - FLUXOS DE KANBAN (TEMPLATES, BOARDS E ETAPAS)
--
-- Templates definem etapas (colunas), ordem e responsável padrão de
-- cada uma. Cada board nasce de um template e guarda a própria cópia
-- das etapas (editar o template depois não mexe nos boards). Cada
-- tarefa pertence a um board e tem as suas etapas, cada uma com
-- responsável, data planejada (fixa), prazo atual e data realizada.
--
-- Compatibilidade: os campos antigos da tarefa continuam preenchidos,
-- derivados da etapa atual (services/flow_service.py, sync_task):
--   status       a primeira etapa -> pending; etapa de aprovação ->
--                awaiting_approval; última (fim) -> completed;
--                demais -> in_progress (cancelled não muda)
--   assigned_to  e task_assignees: o responsável da etapa atual
--   due_date     o prazo atual da etapa atual
--   requires_approval / approver_id: a próxima etapa de aprovação
-- Assim Painel, Agenda, avisos e o código anterior seguem lendo os
-- mesmos campos, e dá para voltar a versão anterior do código.
--
-- Rode ANTES de subir o código novo, e faça backup do banco antes:
-- esta migration reescreve as tarefas existentes.
-- ============================================================


-- ------------------------------------------------------------
-- TEMPLATES
-- ------------------------------------------------------------

CREATE TABLE IF NOT EXISTS flow_templates (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    name VARCHAR(80) NOT NULL,
    is_archived BOOLEAN NOT NULL DEFAULT FALSE,
    created_by UUID,
    created_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT now(),
    updated_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT now(),

    CONSTRAINT fk_flow_templates_created_by
        FOREIGN KEY (created_by) REFERENCES users(id) ON DELETE SET NULL,

    CONSTRAINT chk_flow_templates_name CHECK (length(btrim(name)) > 0)
);

ALTER TABLE flow_templates ENABLE ROW LEVEL SECURITY;


-- Colunas comuns às etapas de template e de board:
--   kind          work (trabalho), approval (aprova ou devolve) ou
--                 final (o fim: sem responsável nem data)
--   default_kind  responsável padrão: user (pessoa fixa),
--                 client_manager (gestor do cliente), client_product
--                 (responsável por um produto do cliente) ou creator
--                 (quem criou a tarefa); vazio = escolhido na criação
--   default_days  duração padrão em dias úteis
--   optional      vem desmarcada ao criar uma tarefa

CREATE TABLE IF NOT EXISTS flow_template_stages (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    template_id UUID NOT NULL,
    position INTEGER NOT NULL,
    name VARCHAR(60) NOT NULL,
    kind VARCHAR(10) NOT NULL DEFAULT 'work',
    default_kind VARCHAR(20),
    default_user_id UUID,
    default_product_id UUID,
    default_days INTEGER NOT NULL DEFAULT 1,
    optional BOOLEAN NOT NULL DEFAULT FALSE,

    CONSTRAINT fk_flow_template_stages_template
        FOREIGN KEY (template_id) REFERENCES flow_templates(id) ON DELETE CASCADE,
    CONSTRAINT fk_flow_template_stages_user
        FOREIGN KEY (default_user_id) REFERENCES users(id) ON DELETE SET NULL,
    CONSTRAINT fk_flow_template_stages_product
        FOREIGN KEY (default_product_id) REFERENCES products(id) ON DELETE SET NULL,
    CONSTRAINT uq_flow_template_stages_position UNIQUE (template_id, position),
    CONSTRAINT chk_flow_template_stages_kind
        CHECK (kind IN ('work', 'approval', 'final')),
    CONSTRAINT chk_flow_template_stages_default
        CHECK (default_kind IS NULL OR default_kind IN
               ('user', 'client_manager', 'client_product', 'creator')),
    CONSTRAINT chk_flow_template_stages_days
        CHECK (default_days BETWEEN 0 AND 365),
    CONSTRAINT chk_flow_template_stages_name CHECK (length(btrim(name)) > 0)
);

ALTER TABLE flow_template_stages ENABLE ROW LEVEL SECURITY;


-- ------------------------------------------------------------
-- BOARDS
-- ------------------------------------------------------------

CREATE TABLE IF NOT EXISTS boards (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    name VARCHAR(80) NOT NULL,
    template_id UUID,

    -- Tarefa com este produto vem com este board escolhido.
    product_id UUID,

    -- Board escolhido quando nenhum produto aponta para outro.
    is_default BOOLEAN NOT NULL DEFAULT FALSE,

    is_archived BOOLEAN NOT NULL DEFAULT FALSE,
    position INTEGER NOT NULL DEFAULT 0,
    created_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT now(),

    CONSTRAINT fk_boards_template
        FOREIGN KEY (template_id) REFERENCES flow_templates(id) ON DELETE SET NULL,
    CONSTRAINT fk_boards_product
        FOREIGN KEY (product_id) REFERENCES products(id) ON DELETE SET NULL,
    CONSTRAINT chk_boards_name CHECK (length(btrim(name)) > 0)
);

ALTER TABLE boards ENABLE ROW LEVEL SECURITY;

CREATE UNIQUE INDEX IF NOT EXISTS uq_boards_default
    ON boards (is_default) WHERE is_default AND NOT is_archived;


CREATE TABLE IF NOT EXISTS board_stages (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    board_id UUID NOT NULL,
    position INTEGER NOT NULL,
    name VARCHAR(60) NOT NULL,
    kind VARCHAR(10) NOT NULL DEFAULT 'work',
    default_kind VARCHAR(20),
    default_user_id UUID,
    default_product_id UUID,
    default_days INTEGER NOT NULL DEFAULT 1,
    optional BOOLEAN NOT NULL DEFAULT FALSE,

    CONSTRAINT fk_board_stages_board
        FOREIGN KEY (board_id) REFERENCES boards(id) ON DELETE CASCADE,
    CONSTRAINT fk_board_stages_user
        FOREIGN KEY (default_user_id) REFERENCES users(id) ON DELETE SET NULL,
    CONSTRAINT fk_board_stages_product
        FOREIGN KEY (default_product_id) REFERENCES products(id) ON DELETE SET NULL,
    CONSTRAINT uq_board_stages_position UNIQUE (board_id, position),
    CONSTRAINT chk_board_stages_kind
        CHECK (kind IN ('work', 'approval', 'final')),
    CONSTRAINT chk_board_stages_default
        CHECK (default_kind IS NULL OR default_kind IN
               ('user', 'client_manager', 'client_product', 'creator')),
    CONSTRAINT chk_board_stages_days CHECK (default_days BETWEEN 0 AND 365)
);

ALTER TABLE board_stages ENABLE ROW LEVEL SECURITY;


-- ------------------------------------------------------------
-- ETAPAS DE CADA TAREFA
-- ------------------------------------------------------------

CREATE TABLE IF NOT EXISTS task_stages (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    task_id UUID NOT NULL,
    board_stage_id UUID NOT NULL,

    -- Responsável e datas: vazios só na etapa final.
    responsible_id UUID,

    -- Gravada ao criar a etapa; nunca muda (medição de atraso).
    planned_date DATE,

    -- Prazo atual: pode ser remarcado.
    due_date DATE,

    -- Data realizada: quando a etapa foi concluída (vazia se ainda não
    -- foi, ou se foi devolvida e precisa ser concluída de novo).
    completed_at TIMESTAMP WITH TIME ZONE,
    completed_by UUID,

    -- Quantas vezes a etapa foi devolvida pela aprovação seguinte.
    return_count INTEGER NOT NULL DEFAULT 0,

    created_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT now(),

    CONSTRAINT fk_task_stages_task
        FOREIGN KEY (task_id) REFERENCES tasks(id) ON DELETE CASCADE,
    CONSTRAINT fk_task_stages_board_stage
        FOREIGN KEY (board_stage_id) REFERENCES board_stages(id) ON DELETE RESTRICT,
    CONSTRAINT fk_task_stages_responsible
        FOREIGN KEY (responsible_id) REFERENCES users(id) ON DELETE RESTRICT,
    CONSTRAINT fk_task_stages_completed_by
        FOREIGN KEY (completed_by) REFERENCES users(id) ON DELETE SET NULL,
    CONSTRAINT uq_task_stages UNIQUE (task_id, board_stage_id)
);

ALTER TABLE task_stages ENABLE ROW LEVEL SECURITY;

CREATE INDEX IF NOT EXISTS idx_task_stages_responsible
    ON task_stages (responsible_id) WHERE completed_at IS NULL;

ALTER TABLE tasks ADD COLUMN IF NOT EXISTS board_id UUID;
ALTER TABLE tasks ADD COLUMN IF NOT EXISTS current_stage_id UUID;

-- Data planejada de entrega da tarefa: a da última etapa com
-- responsável, gravada na criação e nunca alterada.
ALTER TABLE tasks ADD COLUMN IF NOT EXISTS planned_due_date DATE;

ALTER TABLE tasks DROP CONSTRAINT IF EXISTS fk_tasks_board;
ALTER TABLE tasks ADD CONSTRAINT fk_tasks_board
    FOREIGN KEY (board_id) REFERENCES boards(id) ON DELETE RESTRICT;

ALTER TABLE tasks DROP CONSTRAINT IF EXISTS fk_tasks_current_stage;
ALTER TABLE tasks ADD CONSTRAINT fk_tasks_current_stage
    FOREIGN KEY (current_stage_id) REFERENCES task_stages(id) ON DELETE SET NULL;

CREATE INDEX IF NOT EXISTS idx_tasks_board ON tasks (board_id);


-- ------------------------------------------------------------
-- RECORRÊNCIAS: board e etapas (duração em dias úteis; as datas de
-- cada ocorrência são calculadas para trás a partir do prazo dela)
-- ------------------------------------------------------------

ALTER TABLE task_recurrences ADD COLUMN IF NOT EXISTS board_id UUID;

ALTER TABLE task_recurrences DROP CONSTRAINT IF EXISTS fk_task_recurrences_board;
ALTER TABLE task_recurrences ADD CONSTRAINT fk_task_recurrences_board
    FOREIGN KEY (board_id) REFERENCES boards(id) ON DELETE RESTRICT;

CREATE TABLE IF NOT EXISTS recurrence_stages (
    recurrence_id UUID NOT NULL,
    board_stage_id UUID NOT NULL,
    responsible_id UUID,
    days INTEGER NOT NULL DEFAULT 0,

    PRIMARY KEY (recurrence_id, board_stage_id),

    CONSTRAINT fk_recurrence_stages_recurrence
        FOREIGN KEY (recurrence_id) REFERENCES task_recurrences(id) ON DELETE CASCADE,
    CONSTRAINT fk_recurrence_stages_board_stage
        FOREIGN KEY (board_stage_id) REFERENCES board_stages(id) ON DELETE RESTRICT,
    CONSTRAINT fk_recurrence_stages_responsible
        FOREIGN KEY (responsible_id) REFERENCES users(id) ON DELETE RESTRICT,
    CONSTRAINT chk_recurrence_stages_days CHECK (days BETWEEN 0 AND 365)
);

ALTER TABLE recurrence_stages ENABLE ROW LEVEL SECURITY;


-- ------------------------------------------------------------
-- HISTÓRICO E AVISOS
-- ------------------------------------------------------------

ALTER TABLE task_events DROP CONSTRAINT IF EXISTS chk_task_events_type;

ALTER TABLE task_events
    ADD CONSTRAINT chk_task_events_type
    CHECK (
        event_type IN (
            'created', 'status', 'assigned_to', 'due_date', 'approver',
            'blocked', 'title',
            -- etapas
            'stage', 'stage_returned', 'stage_responsible', 'stage_due',
            'stage_added', 'stage_removed'
        )
    );

ALTER TABLE user_notifications DROP CONSTRAINT IF EXISTS chk_user_notifications_kind;

ALTER TABLE user_notifications
    ADD CONSTRAINT chk_user_notifications_kind
    CHECK (
        kind IN (
            'approval_requested', 'task_approved', 'task_rejected',
            'task_completed', 'stage_assigned', 'stage_returned'
        )
    );


-- ------------------------------------------------------------
-- TEMPLATES E BOARDS INICIAIS, E AS TAREFAS QUE JÁ EXISTEM
-- Só roda uma vez: se já houver template, não faz nada.
-- ------------------------------------------------------------

DO $$
DECLARE
    social_product UUID;
    traffic_template UUID;
    social_template UUID;
    traffic_board UUID;
    social_board UUID;
BEGIN
    IF EXISTS (SELECT 1 FROM flow_templates) THEN
        RETURN;
    END IF;

    SELECT id INTO social_product
    FROM products
    WHERE lower(name) = 'social media'
    ORDER BY created_at
    LIMIT 1;

    -- Templates

    INSERT INTO flow_templates (name) VALUES ('Tráfego / Geral')
    RETURNING id INTO traffic_template;

    INSERT INTO flow_template_stages
        (template_id, position, name, kind, default_kind, default_product_id, default_days)
    VALUES
        (traffic_template, 1, 'À fazer', 'work', 'client_manager', NULL, 1),
        (traffic_template, 2, 'Copy', 'work', 'client_manager', NULL, 2),
        (traffic_template, 3, 'Aprovação da Copy', 'approval', 'creator', NULL, 1),
        (traffic_template, 4, 'Design', 'work', NULL, NULL, 2),
        (traffic_template, 5, 'Aprovação do Design', 'approval', 'creator', NULL, 1),
        (traffic_template, 6, 'Veiculação & Otimização', 'work', 'client_manager', NULL, 2),
        (traffic_template, 7, 'Finalizada', 'final', NULL, NULL, 0);

    INSERT INTO flow_templates (name) VALUES ('Social')
    RETURNING id INTO social_template;

    INSERT INTO flow_template_stages
        (template_id, position, name, kind, default_kind, default_product_id, default_days)
    VALUES
        (social_template, 1, 'Linha editorial', 'work',
            CASE WHEN social_product IS NULL THEN NULL ELSE 'client_product' END,
            social_product, 3),
        (social_template, 2, 'Aprovação da linha editorial', 'approval', 'creator', NULL, 1),
        (social_template, 3, 'Design', 'work', NULL, NULL, 3),
        (social_template, 4, 'Aprovação do Design', 'approval',
            CASE WHEN social_product IS NULL THEN NULL ELSE 'client_product' END,
            social_product, 1),
        (social_template, 5, 'Veiculação', 'work',
            CASE WHEN social_product IS NULL THEN NULL ELSE 'client_product' END,
            social_product, 1),
        (social_template, 6, 'Aprovada', 'final', NULL, NULL, 0);

    -- Boards: cópia das etapas do template, mais a etapa opcional
    -- "Aprovação final" (vem desmarcada; usada pelas tarefas antigas
    -- que pediam aprovação).

    INSERT INTO boards (name, template_id, is_default, position)
    VALUES ('Tráfego / Demais tarefas', traffic_template, TRUE, 1)
    RETURNING id INTO traffic_board;

    INSERT INTO boards (name, template_id, product_id, position)
    VALUES ('Social', social_template, social_product, 2)
    RETURNING id INTO social_board;

    INSERT INTO board_stages
        (board_id, position, name, kind, default_kind, default_user_id,
         default_product_id, default_days, optional)
    SELECT b.board_id,
           CASE WHEN s.kind = 'final' THEN s.position + 1 ELSE s.position END,
           s.name, s.kind, s.default_kind, s.default_user_id,
           s.default_product_id, s.default_days, s.optional
    FROM flow_template_stages s
    JOIN (VALUES (traffic_board, traffic_template), (social_board, social_template))
        AS b (board_id, template_id) ON b.template_id = s.template_id;

    -- A final foi empurrada uma casa para frente acima: a "Aprovação
    -- final" ocupa a casa livre, logo antes dela.
    INSERT INTO board_stages (board_id, position, name, kind, default_kind, default_days, optional)
    SELECT bs.board_id, bs.position - 1, 'Aprovação final', 'approval', 'creator', 1, TRUE
    FROM board_stages bs
    WHERE bs.kind = 'final' AND bs.board_id IN (traffic_board, social_board);

    -- --------------------------------------------------------
    -- Tarefas existentes -> etapas
    --   board: Social se o produto for Social media; senão Tráfego
    --   etapas: a primeira, a de execução (Veiculação...), a
    --   "Aprovação final" se a tarefa pedia aprovação, e o fim
    --   datas: o prazo atual vira a data planejada
    -- --------------------------------------------------------

    UPDATE tasks
    SET board_id = CASE
            WHEN social_product IS NOT NULL AND product_id = social_product
                THEN social_board
            ELSE traffic_board
        END,
        planned_due_date = (due_date AT TIME ZONE 'America/Sao_Paulo')::date
    WHERE board_id IS NULL;

    -- Primeira etapa.
    INSERT INTO task_stages
        (task_id, board_stage_id, responsible_id, planned_date, due_date,
         completed_at)
    SELECT t.id, bs.id, t.assigned_to, t.planned_due_date, t.planned_due_date,
           CASE WHEN t.status IN ('pending', 'cancelled') THEN NULL
                ELSE COALESCE(t.started_at, t.created_at) END
    FROM tasks t
    JOIN board_stages bs ON bs.board_id = t.board_id AND bs.position = 1;

    -- Etapa de execução: a última de trabalho do board.
    INSERT INTO task_stages
        (task_id, board_stage_id, responsible_id, planned_date, due_date,
         completed_at)
    SELECT t.id, bs.id, t.assigned_to, t.planned_due_date, t.planned_due_date,
           CASE WHEN t.status IN ('awaiting_approval', 'completed')
                THEN COALESCE(t.completed_at, t.updated_at) END
    FROM tasks t
    JOIN board_stages bs ON bs.board_id = t.board_id
     AND bs.position = (
        SELECT max(x.position) FROM board_stages x
        WHERE x.board_id = t.board_id AND x.kind = 'work'
     )
    WHERE bs.position <> 1;

    -- Aprovação final: só as tarefas que pediam aprovação.
    INSERT INTO task_stages
        (task_id, board_stage_id, responsible_id, planned_date, due_date,
         completed_at)
    SELECT t.id, bs.id, t.approver_id, t.planned_due_date, t.planned_due_date,
           CASE WHEN t.status = 'completed' THEN t.completed_at END
    FROM tasks t
    JOIN board_stages bs ON bs.board_id = t.board_id AND bs.name = 'Aprovação final'
    WHERE t.requires_approval AND t.approver_id IS NOT NULL;

    -- Fim.
    INSERT INTO task_stages (task_id, board_stage_id, completed_at)
    SELECT t.id, bs.id, CASE WHEN t.status = 'completed' THEN t.completed_at END
    FROM tasks t
    JOIN board_stages bs ON bs.board_id = t.board_id AND bs.kind = 'final';

    -- Etapa atual.
    UPDATE tasks t
    SET current_stage_id = (
        SELECT ts.id
        FROM task_stages ts
        JOIN board_stages bs ON bs.id = ts.board_stage_id
        WHERE ts.task_id = t.id
          AND (
              CASE
                  WHEN t.status = 'completed' THEN bs.kind = 'final'
                  WHEN t.status = 'cancelled' THEN bs.position = 1
                  ELSE ts.completed_at IS NULL
              END
          )
        ORDER BY bs.position
        LIMIT 1
    );

    -- "Aguardando cliente" vira o impedimento Cliente; "Em revisão" e
    -- "Aguardando cliente" passam a "Em andamento".
    UPDATE tasks
    SET blocked_reason = COALESCE(blocked_reason, 'client'),
        blocked_at = COALESCE(blocked_at, updated_at)
    WHERE status = 'waiting_client';

    UPDATE tasks SET status = 'in_progress'
    WHERE status IN ('waiting_client', 'in_review');

    -- Aprovação: só fica marcada enquanto houver etapa de aprovação
    -- pela frente (o aprovador é o responsável dela).
    UPDATE tasks t
    SET requires_approval = (na.responsible_id IS NOT NULL),
        approver_id = na.responsible_id
    FROM (
        SELECT t2.id, (
            SELECT ts.responsible_id
            FROM task_stages ts
            JOIN board_stages bs ON bs.id = ts.board_stage_id
            WHERE ts.task_id = t2.id AND bs.kind = 'approval'
              AND ts.completed_at IS NULL
            ORDER BY bs.position
            LIMIT 1
        ) AS responsible_id
        FROM tasks t2
    ) na
    WHERE na.id = t.id;

    -- Responsável da tarefa = o da etapa atual (uma pessoa por etapa).
    -- Quem aguarda aprovação passa a ter o aprovador como responsável:
    -- é a vez dele.
    UPDATE tasks t
    SET assigned_to = ts.responsible_id
    FROM task_stages ts
    WHERE ts.id = t.current_stage_id
      AND ts.responsible_id IS NOT NULL
      AND t.assigned_to IS DISTINCT FROM ts.responsible_id;

    DELETE FROM task_assignees ta
    USING tasks t
    WHERE ta.task_id = t.id AND ta.user_id <> t.assigned_to;

    -- --------------------------------------------------------
    -- Recorrências -> board e etapas (mesma regra, duração 0)
    -- --------------------------------------------------------

    UPDATE task_recurrences
    SET board_id = CASE
            WHEN social_product IS NOT NULL AND product_id = social_product
                THEN social_board
            ELSE traffic_board
        END
    WHERE board_id IS NULL;

    INSERT INTO recurrence_stages (recurrence_id, board_stage_id, responsible_id, days)
    SELECT r.id, bs.id,
           CASE WHEN bs.kind = 'final' THEN NULL
                WHEN bs.name = 'Aprovação final' THEN r.approver_id
                ELSE r.assigned_to END,
           0
    FROM task_recurrences r
    JOIN board_stages bs ON bs.board_id = r.board_id
    WHERE bs.position = 1
       OR bs.kind = 'final'
       OR bs.position = (
            SELECT max(x.position) FROM board_stages x
            WHERE x.board_id = r.board_id AND x.kind = 'work'
       )
       OR (bs.name = 'Aprovação final' AND r.requires_approval
           AND r.approver_id IS NOT NULL)
    ON CONFLICT DO NOTHING;

    -- Uma pessoa por etapa: as pessoas extras das recorrências saem.
    DELETE FROM task_recurrence_assignees ra
    USING task_recurrences r
    WHERE ra.recurrence_id = r.id AND ra.user_id <> r.assigned_to;
END
$$;
