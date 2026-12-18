-- ============================================================
-- MIGRATION 042 - DIA DE OTIMIZAÇÃO DO CLIENTE
--
-- Dia da semana em que o tráfego do cliente é otimizado (0 = segunda
-- ... 6 = domingo). Tarefa nova de tráfego já vem com o prazo no
-- próximo dia de otimização do cliente.
--
-- Começa preenchido pelo dia das recorrências de otimização ativas
-- (o dia mais comum de cada cliente).
-- ============================================================

ALTER TABLE clients
    ADD COLUMN IF NOT EXISTS optimization_weekday SMALLINT;

ALTER TABLE clients
    DROP CONSTRAINT IF EXISTS clients_optimization_weekday_check;

ALTER TABLE clients
    ADD CONSTRAINT clients_optimization_weekday_check
    CHECK (optimization_weekday IS NULL OR optimization_weekday BETWEEN 0 AND 6);

UPDATE clients c
SET optimization_weekday = d.weekday
FROM (
    SELECT DISTINCT ON (client_id)
        client_id,
        (extract(isodow FROM next_occurrence)::int - 1) AS weekday
    FROM task_recurrences
    WHERE is_active
      AND task_type = 'optimization'
      AND client_id IS NOT NULL
      AND next_occurrence IS NOT NULL
    GROUP BY client_id, extract(isodow FROM next_occurrence)
    ORDER BY client_id, count(*) DESC
) d
WHERE c.id = d.client_id
  AND c.optimization_weekday IS NULL;
