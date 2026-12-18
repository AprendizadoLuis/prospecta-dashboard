-- ============================================================
-- MIGRATION 044 - PASTA DO DRIVE DA TAREFA
--
-- Tarefa de criativo pede o link da pasta do Google Drive onde o
-- criativo vai ficar (qualquer pessoa da equipe encontra o arquivo).
-- ============================================================

ALTER TABLE tasks ADD COLUMN IF NOT EXISTS drive_url TEXT;
