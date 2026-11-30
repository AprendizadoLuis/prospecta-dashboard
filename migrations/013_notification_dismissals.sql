-- ============================================================
-- MIGRATION 013 - NOTIFICAÇÕES REMOVIDAS
--
-- Somente uma tabela nova: o código que está no ar continua
-- funcionando depois desta migration.
--
-- As notificações são calculadas na hora (não ficam guardadas). O que
-- se guarda aqui é só o "não quero mais ver esta": por usuário, conta
-- de anúncio e tipo de notificação. Quando o problema é resolvido o
-- registro é apagado, para a notificação voltar se ele acontecer de novo.
-- ============================================================

CREATE TABLE IF NOT EXISTS notification_dismissals (
    user_id UUID NOT NULL,

    -- Conta de anúncio da Meta (act_...), como em meta_insights_sync.
    ad_account_id TEXT NOT NULL,

    -- no_balance, account_problem, critical ou low_balance.
    kind VARCHAR(40) NOT NULL,

    dismissed_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT now(),

    PRIMARY KEY (user_id, ad_account_id, kind),

    CONSTRAINT fk_notification_dismissals_user
        FOREIGN KEY (user_id)
        REFERENCES users(id)
        ON DELETE CASCADE
);

-- Mesmo padrão das outras tabelas: RLS ligado e nenhuma policy.
ALTER TABLE notification_dismissals ENABLE ROW LEVEL SECURITY;
