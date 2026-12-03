-- Comandos na ONU pela Lumio (começa pelo reinício).
--
-- A API (na nuvem) não alcança as OLTs: ela só grava o pedido aqui. O coletor, que
-- está na rede do provedor, pega os pedidos pendentes (avisado pelo Redis, ou na
-- varredura periódica), manda o comando à OLT por SNMP e devolve o resultado.
--
--   pending -> sent (coletor pegou) -> done | failed
--   pending há mais de 2 min -> failed ("o coletor não respondeu")
--
-- A queda causada pelo reinício não deve virar chamado nem aviso: o worker liga o
-- alarme onu_offline ao comando (alarms.command_id) e trata como manutenção.

-- Community com permissão de escrita (SET). Sem ela, o reinício usa a de leitura.
ALTER TABLE olts ADD COLUMN community_write_enc text;

CREATE TABLE onu_commands (
    id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id     uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    onu_id        uuid NOT NULL REFERENCES onus(id) ON DELETE CASCADE,
    olt_id        uuid NOT NULL REFERENCES olts(id) ON DELETE CASCADE,
    action        text NOT NULL CHECK (action IN ('reboot')),
    status        text NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'sent', 'done', 'failed')),
    requested_by  uuid REFERENCES users(id) ON DELETE SET NULL,
    reason        text CHECK (length(reason) <= 200),
    error         text,
    created_at    timestamptz NOT NULL DEFAULT now(),
    sent_at       timestamptz,
    finished_at   timestamptz
);
CREATE INDEX onu_commands_onu_idx ON onu_commands (onu_id, created_at DESC);
CREATE INDEX onu_commands_pending_idx ON onu_commands (created_at) WHERE status = 'pending';

ALTER TABLE onu_commands ENABLE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation ON onu_commands
    USING (tenant_id = current_setting('app.tenant_id', true)::uuid)
    WITH CHECK (tenant_id = current_setting('app.tenant_id', true)::uuid);
GRANT SELECT, INSERT ON onu_commands TO lumio_app;
GRANT SELECT ON onu_commands TO lumio_system;          -- o worker liga a queda ao reinício

ALTER TABLE alarms ADD COLUMN command_id uuid REFERENCES onu_commands(id) ON DELETE SET NULL;

-- ------------------------------------------------------------------ coletor
-- O coletor fala com a API por token de serviço; a API usa estas funções (sem tenant).

-- Pega os pedidos pendentes (marca como enviados) e devolve o que o coletor precisa
-- para executar. Antes, dá como perdido o que ficou pendente tempo demais.
CREATE FUNCTION lumio_claim_onu_commands()
RETURNS TABLE (id uuid, action text, olt_id uuid, olt_name text, host text, snmp_port integer,
               vendor text, community_enc text, community_write_enc text, pon text, onu_index integer, serial text)
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
BEGIN
    UPDATE onu_commands c SET status = 'failed', finished_at = now(),
           error = 'o coletor não respondeu (está ligado?)'
     WHERE c.status = 'pending' AND c.created_at < now() - interval '2 minutes';
    RETURN QUERY
    WITH claimed AS (
        UPDATE onu_commands c SET status = 'sent', sent_at = now()
         WHERE c.id IN (SELECT p.id FROM onu_commands p WHERE p.status = 'pending'
                        ORDER BY p.created_at LIMIT 20 FOR UPDATE SKIP LOCKED)
        RETURNING c.*
    )
    SELECT c.id, c.action, o.id, o.name, o.host, o.snmp_port, o.vendor, o.community_enc, o.community_write_enc,
           p.name, n.onu_index, n.serial
    FROM claimed c JOIN onus n ON n.id = c.onu_id JOIN olts o ON o.id = c.olt_id JOIN pon_ports p ON p.id = n.pon_id;
END $$;

CREATE FUNCTION lumio_finish_onu_command(p_id uuid, p_ok boolean, p_error text)
RETURNS boolean
LANGUAGE sql SECURITY DEFINER SET search_path = public, pg_temp AS $$
    UPDATE onu_commands SET status = CASE WHEN p_ok THEN 'done' ELSE 'failed' END,
           error = CASE WHEN p_ok THEN NULL ELSE left(p_error, 300) END, finished_at = now()
     WHERE id = p_id AND status = 'sent'
    RETURNING true
$$;

REVOKE ALL ON FUNCTION lumio_claim_onu_commands(), lumio_finish_onu_command(uuid, boolean, text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION lumio_claim_onu_commands(), lumio_finish_onu_command(uuid, boolean, text) TO lumio_app;
