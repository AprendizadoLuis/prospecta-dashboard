-- ============================================================
-- MIGRATION 004 - FUSO DOS PRAZOS
--
-- Até aqui o prazo digitado no formulário (horário de Brasília)
-- era gravado como se fosse UTC. Esta migration reinterpreta o
-- horário gravado como America/Sao_Paulo, preservando o que o
-- usuário digitou.
--
-- ATENÇÃO: não é idempotente. Rode somente pelo migrate.py,
-- que garante a execução única.
-- ============================================================

UPDATE tasks
SET due_date = (due_date AT TIME ZONE 'UTC') AT TIME ZONE 'America/Sao_Paulo'
WHERE due_date IS NOT NULL;
