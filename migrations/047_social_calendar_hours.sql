-- ============================================================
-- MIGRATION 047 - CRONOGRAMA POR DIA ÚTIL E HORAS POR CLIENTE
--
-- develop_day passa a ser o Nº dia útil do mês anterior à competência
-- (prazo da tarefa "Cronograma de <mês>"); calendar_task_hours é a
-- estimativa da tarefa de cada cliente (vazio = 4 horas).
-- ============================================================

ALTER TABLE social_client_settings
    ADD COLUMN IF NOT EXISTS calendar_task_hours NUMERIC(4, 2);

ALTER TABLE social_client_settings
    DROP CONSTRAINT IF EXISTS social_client_settings_calendar_task_hours_check;

ALTER TABLE social_client_settings
    ADD CONSTRAINT social_client_settings_calendar_task_hours_check
    CHECK (calendar_task_hours IS NULL OR calendar_task_hours BETWEEN 0.25 AND 40);
