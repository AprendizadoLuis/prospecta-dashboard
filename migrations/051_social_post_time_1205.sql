-- Horário padrão de postagem: 12h05 (o horário em que a equipe costuma postar).
ALTER TABLE social_client_settings ALTER COLUMN post_time SET DEFAULT '12:05';

UPDATE social_client_settings SET post_time = '12:05', updated_at = now()
WHERE post_time = '18:00';

-- Peças ainda na Pauta de cronogramas gerados com o horário antigo.
UPDATE social_posts p
SET post_at = (date_trunc('day', p.post_at AT TIME ZONE 'America/Sao_Paulo')
               + time '12:05') AT TIME ZONE 'America/Sao_Paulo',
    updated_at = now()
WHERE p.status = 'pauta'
  AND p.post_at > now()
  AND (p.post_at AT TIME ZONE 'America/Sao_Paulo')::time = '18:00';
