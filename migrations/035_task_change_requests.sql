-- Ticket #8: hierarquia de edição, pedidos de alteração e histórico.
--
-- 1. users.supervisor_id: o supervisor de cada pessoa (Configurações >
--    Usuários). É quem aprova os pedidos de alteração dela; sem
--    supervisor, qualquer admin ou coordenador aprova.
--
-- 2. task_change_requests: pedido de alteração de quem não edita direto
--    (responsáveis, prazos, etapas, aprovador). Fica pendente até o
--    supervisor aprovar (aí a mudança é aplicada), recusar, ou quem pediu
--    retirar. `changes` guarda a lista de mudanças de/para.
--
-- 3. task_events ganha approved_by (quem aprovou a mudança) e
--    change_request_id (o pedido de origem), e aceita os novos registros:
--    prioridade, cliente, produto, estimativa, tipo, planejamento,
--    descrição, pedido de alteração e pedido recusado.
--
-- 4. Avisos novos: alteração pedida, aprovada e recusada.
--
-- O papel 'manager' (Supervisor) já existe na constraint de users.
-- Nada muda nas tarefas nem nos usuários que já existem.

ALTER TABLE users
    ADD COLUMN IF NOT EXISTS supervisor_id UUID
    REFERENCES users(id) ON DELETE SET NULL;


CREATE TABLE IF NOT EXISTS task_change_requests (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    task_id UUID NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
    requested_by UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    -- Supervisor de quem pediu; vazio = qualquer admin ou coordenador.
    approver_id UUID REFERENCES users(id) ON DELETE SET NULL,
    status VARCHAR(20) NOT NULL DEFAULT 'pending',
    changes JSONB NOT NULL,
    note TEXT,
    decided_by UUID REFERENCES users(id) ON DELETE SET NULL,
    decided_at TIMESTAMPTZ,
    decision_note TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT chk_task_change_requests_status
        CHECK (status IN ('pending', 'approved', 'rejected', 'cancelled'))
);

CREATE INDEX IF NOT EXISTS idx_task_change_requests_task
    ON task_change_requests (task_id);

CREATE INDEX IF NOT EXISTS idx_task_change_requests_pending
    ON task_change_requests (approver_id)
    WHERE status = 'pending';


ALTER TABLE task_events ADD COLUMN IF NOT EXISTS approved_by UUID
    REFERENCES users(id) ON DELETE SET NULL;

ALTER TABLE task_events ADD COLUMN IF NOT EXISTS change_request_id UUID
    REFERENCES task_change_requests(id) ON DELETE SET NULL;

ALTER TABLE task_events DROP CONSTRAINT IF EXISTS chk_task_events_type;

ALTER TABLE task_events
    ADD CONSTRAINT chk_task_events_type
    CHECK (
        event_type IN (
            'created', 'status', 'assigned_to', 'due_date', 'approver',
            'blocked', 'title',
            -- etapas
            'stage', 'stage_returned', 'stage_responsible', 'stage_due',
            'stage_added', 'stage_removed',
            -- ticket #8
            'priority', 'client', 'product', 'estimated_hours', 'task_type',
            'planning', 'description', 'change_requested', 'change_rejected'
        )
    );


ALTER TABLE user_notifications DROP CONSTRAINT IF EXISTS chk_user_notifications_kind;

ALTER TABLE user_notifications
    ADD CONSTRAINT chk_user_notifications_kind
    CHECK (
        kind IN (
            'approval_requested', 'task_approved', 'task_rejected',
            'task_completed', 'stage_assigned', 'stage_returned',
            'change_requested', 'change_approved', 'change_rejected'
        )
    );
