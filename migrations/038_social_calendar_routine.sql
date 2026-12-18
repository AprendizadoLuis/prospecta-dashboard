-- ============================================================
-- MIGRATION 038 - ROTINA MENSAL DOS CRONOGRAMAS
--
-- Cada cliente de Social media tem um "dia do cronograma" (1 a 31):
-- todo mês o sistema cria sozinho o cronograma do mês seguinte, com
-- o dia de desenvolvimento nesse dia do mês anterior, e uma tarefa
-- para o social media responsável.
--
-- social_calendar_routine_runs guarda os meses já criados pela
-- rotina: um cronograma excluído de propósito não volta sozinho.
--
-- As tarefas do playbook (planejamento, legendas, aprovação,
-- programação e check-in) deixam de ser criadas; as que já existem
-- continuam em Tarefas.
-- ============================================================

ALTER TABLE social_client_settings
    ADD COLUMN IF NOT EXISTS develop_day SMALLINT;

ALTER TABLE social_client_settings
    DROP CONSTRAINT IF EXISTS social_client_settings_develop_day_check;

ALTER TABLE social_client_settings
    ADD CONSTRAINT social_client_settings_develop_day_check
    CHECK (develop_day IS NULL OR develop_day BETWEEN 1 AND 31);

CREATE TABLE IF NOT EXISTS social_calendar_routine_runs (
    client_id UUID NOT NULL REFERENCES clients(id) ON DELETE CASCADE,
    competence DATE NOT NULL,
    calendar_id UUID REFERENCES social_calendars(id) ON DELETE SET NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (client_id, competence)
);

ALTER TABLE social_calendar_routine_runs ENABLE ROW LEVEL SECURITY;

-- Nova tarefa vinculada: 'calendar' (desenvolver o cronograma).
ALTER TABLE social_task_links
    DROP CONSTRAINT IF EXISTS social_task_links_kind_check;

ALTER TABLE social_task_links
    ADD CONSTRAINT social_task_links_kind_check CHECK (
        kind IN (
            'calendar',
            'planning', 'captions', 'approval', 'scheduling', 'checkin',
            'post_design', 'post_edit'
        )
    );
