-- ============================================================
-- MIGRATION 021 - TAREFAS COM MAIS DE UMA PESSOA
--
-- Somente tabelas novas: o código que está no ar continua
-- funcionando depois desta migration.
--
-- task_assignees guarda TODAS as pessoas da tarefa, inclusive a
-- principal. tasks.assigned_to continua existindo e é a pessoa
-- principal (a primeira escolhida), para o que ainda espera uma só.
--
-- Nas métricas, cada pessoa conta a estimativa inteira: uma tarefa de
-- 1h com duas pessoas soma 1h para cada uma.
-- ============================================================

CREATE TABLE IF NOT EXISTS task_assignees (
    task_id UUID NOT NULL,
    user_id UUID NOT NULL,

    created_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT now(),

    PRIMARY KEY (task_id, user_id),

    CONSTRAINT fk_task_assignees_task
        FOREIGN KEY (task_id)
        REFERENCES tasks(id)
        ON DELETE CASCADE,

    CONSTRAINT fk_task_assignees_user
        FOREIGN KEY (user_id)
        REFERENCES users(id)
        ON DELETE RESTRICT
);

-- Mesmo padrão das outras tabelas: RLS ligado e nenhuma policy.
ALTER TABLE task_assignees ENABLE ROW LEVEL SECURITY;

CREATE INDEX IF NOT EXISTS idx_task_assignees_user
    ON task_assignees (user_id);


CREATE TABLE IF NOT EXISTS task_recurrence_assignees (
    recurrence_id UUID NOT NULL,
    user_id UUID NOT NULL,

    PRIMARY KEY (recurrence_id, user_id),

    CONSTRAINT fk_task_recurrence_assignees_recurrence
        FOREIGN KEY (recurrence_id)
        REFERENCES task_recurrences(id)
        ON DELETE CASCADE,

    CONSTRAINT fk_task_recurrence_assignees_user
        FOREIGN KEY (user_id)
        REFERENCES users(id)
        ON DELETE RESTRICT
);

ALTER TABLE task_recurrence_assignees ENABLE ROW LEVEL SECURITY;


-- ------------------------------------------------------------
-- O QUE JÁ EXISTE: o responsável atual vira a primeira pessoa
-- ------------------------------------------------------------

INSERT INTO task_assignees (task_id, user_id)
SELECT id, assigned_to FROM tasks
ON CONFLICT DO NOTHING;

INSERT INTO task_recurrence_assignees (recurrence_id, user_id)
SELECT id, assigned_to FROM task_recurrences
ON CONFLICT DO NOTHING;


-- ------------------------------------------------------------
-- A PESSOA PRINCIPAL ESTÁ SEMPRE NA LISTA
--
-- Vale para qualquer código que grave tasks.assigned_to (inclusive o
-- que ainda estiver no ar durante o deploy). Trocar a principal tira a
-- antiga da lista; o código novo grava a lista completa logo depois.
-- ------------------------------------------------------------

CREATE OR REPLACE FUNCTION sync_principal_assignee()
RETURNS trigger
LANGUAGE plpgsql
AS $$
BEGIN
    IF TG_TABLE_NAME = 'tasks' THEN
        IF TG_OP = 'UPDATE' AND OLD.assigned_to IS DISTINCT FROM NEW.assigned_to THEN
            DELETE FROM task_assignees
            WHERE task_id = NEW.id AND user_id = OLD.assigned_to;
        END IF;

        INSERT INTO task_assignees (task_id, user_id)
        VALUES (NEW.id, NEW.assigned_to)
        ON CONFLICT DO NOTHING;
    ELSE
        IF TG_OP = 'UPDATE' AND OLD.assigned_to IS DISTINCT FROM NEW.assigned_to THEN
            DELETE FROM task_recurrence_assignees
            WHERE recurrence_id = NEW.id AND user_id = OLD.assigned_to;
        END IF;

        INSERT INTO task_recurrence_assignees (recurrence_id, user_id)
        VALUES (NEW.id, NEW.assigned_to)
        ON CONFLICT DO NOTHING;
    END IF;

    RETURN NEW;
END;
$$;

DROP TRIGGER IF EXISTS trg_tasks_principal_assignee ON tasks;

CREATE TRIGGER trg_tasks_principal_assignee
    AFTER INSERT OR UPDATE OF assigned_to ON tasks
    FOR EACH ROW
    EXECUTE FUNCTION sync_principal_assignee();

DROP TRIGGER IF EXISTS trg_recurrences_principal_assignee ON task_recurrences;

CREATE TRIGGER trg_recurrences_principal_assignee
    AFTER INSERT OR UPDATE OF assigned_to ON task_recurrences
    FOR EACH ROW
    EXECUTE FUNCTION sync_principal_assignee();
