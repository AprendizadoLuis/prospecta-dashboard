-- Ticket #9: timer das tarefas e data planejada imutável.
--
-- 1. task_time_entries: cada vez que alguém aperta "Iniciar" numa
--    tarefa nasce uma linha; "Pausar" grava o fim. O tempo realizado da
--    tarefa é a soma das linhas (a que está rodando conta até agora).
--    Um timer rodando por pessoa: o índice único parcial garante isso
--    no banco (iniciar outro pausa o anterior, no código).
--
-- 2. Data planejada imutável: tasks.planned_due_date e
--    task_stages.planned_date podem ser preenchidas uma vez (de vazio
--    para uma data) e depois não mudam mais. Remarcar continua mudando
--    só o prazo (due_date). Um gatilho recusa a alteração.
--
-- 3. Concluir, cancelar ou marcar como "não realizada" pausa os timers
--    que estavam rodando na tarefa (outro gatilho).
--
-- Nada muda nas tarefas que já existem.

CREATE TABLE IF NOT EXISTS task_time_entries (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    task_id UUID NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
    user_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    started_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    ended_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT chk_task_time_entries_order
        CHECK (ended_at IS NULL OR ended_at >= started_at)
);

CREATE INDEX IF NOT EXISTS idx_task_time_entries_task
    ON task_time_entries (task_id);

CREATE UNIQUE INDEX IF NOT EXISTS uq_task_time_entries_running
    ON task_time_entries (user_id)
    WHERE ended_at IS NULL;


CREATE OR REPLACE FUNCTION lock_task_planned_due_date()
RETURNS trigger AS $$
BEGIN
    IF OLD.planned_due_date IS NOT NULL
       AND NEW.planned_due_date IS DISTINCT FROM OLD.planned_due_date THEN
        RAISE EXCEPTION 'A data planejada da tarefa não pode ser alterada.'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS trg_lock_task_planned_due_date ON tasks;
CREATE TRIGGER trg_lock_task_planned_due_date
    BEFORE UPDATE OF planned_due_date ON tasks
    FOR EACH ROW EXECUTE FUNCTION lock_task_planned_due_date();


CREATE OR REPLACE FUNCTION lock_task_stage_planned_date()
RETURNS trigger AS $$
BEGIN
    IF OLD.planned_date IS NOT NULL
       AND NEW.planned_date IS DISTINCT FROM OLD.planned_date THEN
        RAISE EXCEPTION 'A data planejada da etapa não pode ser alterada.'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS trg_lock_task_stage_planned_date ON task_stages;
CREATE TRIGGER trg_lock_task_stage_planned_date
    BEFORE UPDATE OF planned_date ON task_stages
    FOR EACH ROW EXECUTE FUNCTION lock_task_stage_planned_date();


-- 3. Tarefa concluída, cancelada ou "não realizada" para os timers que
--    estavam rodando nela (vale para todos os caminhos: lista, Kanban,
--    etapas, aprovação).
CREATE OR REPLACE FUNCTION stop_task_timers()
RETURNS trigger AS $$
BEGIN
    IF NEW.status IN ('completed', 'cancelled', 'not_done')
       AND NEW.status IS DISTINCT FROM OLD.status THEN
        UPDATE task_time_entries
        SET ended_at = GREATEST(now(), started_at)
        WHERE task_id = NEW.id AND ended_at IS NULL;
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS trg_stop_task_timers ON tasks;
CREATE TRIGGER trg_stop_task_timers
    AFTER UPDATE OF status ON tasks
    FOR EACH ROW EXECUTE FUNCTION stop_task_timers();
