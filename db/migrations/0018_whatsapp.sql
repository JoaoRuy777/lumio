-- Mensagens de WhatsApp para os clientes afetados (manutenção e migração).
--
-- Envio pela API oficial da Meta (WhatsApp Cloud API). Fora da janela de 24 h de
-- conversa, a Meta só aceita MODELO APROVADO: cada conta aponta para um modelo de
-- categoria "Utilidade" com um campo variável ({{1}}), e o texto que o provedor edita
-- na Lumio (com {nome}, {data}...) vai montado dentro desse campo.
--
-- Fila: customer_messages. A API enfileira; o notificador envia (com retry) e marca
-- o resultado. Um cliente recebe no máximo uma mensagem por evento e momento.

CREATE TABLE whatsapp_accounts (
    id               uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id        uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    name             text NOT NULL CHECK (length(name) BETWEEN 1 AND 80),
    display_phone    text CHECK (length(display_phone) <= 30),       -- só para mostrar ("(14) 3333-4444")
    phone_number_id  text NOT NULL CHECK (phone_number_id ~ '^[0-9]{5,30}$'),   -- id do número na Meta
    token_enc        text NOT NULL,                                  -- token de acesso (cifrado)
    template_name    text NOT NULL DEFAULT 'aviso_rede' CHECK (template_name ~ '^[a-z0-9_]{1,200}$'),
    template_lang    text NOT NULL DEFAULT 'pt_BR' CHECK (template_lang ~ '^[a-z]{2,3}(_[A-Z]{2})?$'),
    test_phone       text CHECK (test_phone ~ '^[0-9]{12,13}$'),     -- modo teste: tudo vai para este número
    is_default       boolean NOT NULL DEFAULT false,
    enabled          boolean NOT NULL DEFAULT true,
    created_at       timestamptz NOT NULL DEFAULT now(),
    updated_at       timestamptz NOT NULL DEFAULT now()
);
CREATE UNIQUE INDEX whatsapp_accounts_default_idx ON whatsapp_accounts (tenant_id) WHERE is_default;

-- Texto de cada tipo de manutenção, antes e depois. Só guarda o que o provedor editou;
-- sem linha, vale o texto padrão da Lumio.
CREATE TABLE message_templates (
    tenant_id   uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    kind        text NOT NULL CHECK (kind IN ('preventiva', 'corretiva', 'emergencial', 'troca_equipamento', 'migracao')),
    moment      text NOT NULL CHECK (moment IN ('before', 'after')),
    body        text NOT NULL CHECK (length(body) BETWEEN 10 AND 900),
    updated_by  uuid REFERENCES users(id) ON DELETE SET NULL,
    updated_at  timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (tenant_id, kind, moment)
);

-- Manutenção: tipo e aviso aos clientes
ALTER TABLE maintenance_windows
    ADD COLUMN kind text NOT NULL DEFAULT 'preventiva'
        CHECK (kind IN ('preventiva', 'corretiva', 'emergencial', 'troca_equipamento', 'migracao')),
    ADD COLUMN notify_customers boolean NOT NULL DEFAULT false,
    ADD COLUMN whatsapp_account_id uuid REFERENCES whatsapp_accounts(id) ON DELETE SET NULL,
    ADD COLUMN notify_before_h integer NOT NULL DEFAULT 24 CHECK (notify_before_h BETWEEN 0 AND 168),
    ADD COLUMN msg_before text CHECK (length(msg_before) BETWEEN 10 AND 900),   -- NULL: modelo do tipo
    ADD COLUMN msg_after text CHECK (length(msg_after) BETWEEN 10 AND 900),
    ADD COLUMN before_queued_at timestamptz,        -- mensagens "antes" já enfileiradas
    ADD COLUMN after_queued_at timestamptz;         -- mensagens "depois" já enfileiradas

-- Cliente que pediu para não receber mensagens (LGPD)
ALTER TABLE customers ADD COLUMN whatsapp_opt_out boolean NOT NULL DEFAULT false;

CREATE TABLE customer_messages (
    id               uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id        uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    account_id       uuid REFERENCES whatsapp_accounts(id) ON DELETE SET NULL,
    customer_id      uuid REFERENCES customers(id) ON DELETE SET NULL,
    customer_name    text,
    phone            text,                          -- E.164 sem "+" (5514999990000); NULL se inválido
    body             text NOT NULL,
    source_type      text NOT NULL CHECK (source_type IN ('maintenance', 'test')),
    source_id        uuid,                          -- a janela de manutenção (NULL no teste)
    moment           text NOT NULL CHECK (moment IN ('before', 'after', 'test')),
    status           text NOT NULL DEFAULT 'pending'
                         CHECK (status IN ('pending', 'sending', 'sent', 'failed', 'skipped', 'cancelled')),
    attempts         integer NOT NULL DEFAULT 0,
    next_attempt_at  timestamptz NOT NULL DEFAULT now(),
    last_error       text,
    wa_message_id    text,                          -- id da mensagem na Meta
    created_at       timestamptz NOT NULL DEFAULT now(),
    sent_at          timestamptz
);
CREATE UNIQUE INDEX customer_messages_once_idx ON customer_messages (source_type, source_id, moment, customer_id)
    WHERE source_id IS NOT NULL AND customer_id IS NOT NULL;
CREATE INDEX customer_messages_due_idx ON customer_messages (next_attempt_at) WHERE status = 'pending';
CREATE INDEX customer_messages_source_idx ON customer_messages (source_id, moment);

ALTER TABLE whatsapp_accounts ENABLE ROW LEVEL SECURITY;
ALTER TABLE message_templates ENABLE ROW LEVEL SECURITY;
ALTER TABLE customer_messages ENABLE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation ON whatsapp_accounts
    USING (tenant_id = current_setting('app.tenant_id', true)::uuid)
    WITH CHECK (tenant_id = current_setting('app.tenant_id', true)::uuid);
CREATE POLICY tenant_isolation ON message_templates
    USING (tenant_id = current_setting('app.tenant_id', true)::uuid)
    WITH CHECK (tenant_id = current_setting('app.tenant_id', true)::uuid);
CREATE POLICY tenant_isolation ON customer_messages
    USING (tenant_id = current_setting('app.tenant_id', true)::uuid)
    WITH CHECK (tenant_id = current_setting('app.tenant_id', true)::uuid);

GRANT SELECT, INSERT, UPDATE, DELETE ON whatsapp_accounts, message_templates TO lumio_app;
GRANT SELECT, INSERT, UPDATE ON customer_messages TO lumio_app;
-- o notificador monta e envia as mensagens (decifra o token com a chave da Lumio)
GRANT SELECT ON whatsapp_accounts, message_templates TO lumio_system;
GRANT SELECT, INSERT, UPDATE ON customer_messages TO lumio_system;
GRANT UPDATE (before_queued_at, after_queued_at) ON maintenance_windows TO lumio_system;
