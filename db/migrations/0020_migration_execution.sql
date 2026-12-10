-- Execução da migração na OLT pela Lumio (coletor, por SSH ou Telnet).
--
-- Cada ONU do plano vira um pedido para o coletor:
--   provisionar no destino:  pending -> sent -> provisioned | failed
--   tirar da origem (opcional, depois que a ONU chegou no destino):
--                            removal NULL -> sent -> done | failed
-- Pedido 'sent' há mais de 10 min sem resposta volta como falha ("o coletor não respondeu").

ALTER TABLE olts
    ADD COLUMN cli_protocol     text NOT NULL DEFAULT 'ssh' CHECK (cli_protocol IN ('ssh', 'telnet')),
    ADD COLUMN cli_port         integer CHECK (cli_port BETWEEN 1 AND 65535),
    ADD COLUMN cli_user         text CHECK (length(cli_user) <= 64),
    ADD COLUMN cli_password_enc text;

ALTER TABLE olt_migration_items
    ADD COLUMN sent_at         timestamptz,
    ADD COLUMN output          text,                -- o que a OLT respondeu (para conferir)
    ADD COLUMN removal         text CHECK (removal IN ('sent', 'done', 'failed')),
    ADD COLUMN removal_error   text,
    ADD COLUMN removal_sent_at timestamptz,
    ADD COLUMN removed_at      timestamptz;

-- Pega os pedidos de todos os provedores (o coletor é um serviço só). Também põe em
-- andamento as migrações cuja janela começou.
CREATE FUNCTION lumio_claim_migration_items()
RETURNS TABLE (id uuid, action text, migration_id uuid, migration_name text, serial text, customer_name text,
               olt_id uuid, olt_name text, host text, vendor text, cli_protocol text, cli_port integer,
               cli_user text, cli_password_enc text, pon text, onu_index integer,
               line_profile_id integer, srv_profile_id integer, vlan integer, user_vlan integer, gemport integer,
               description text)
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
BEGIN
    UPDATE olt_migrations m SET status = 'running', started_at = now()
     WHERE m.status = 'planned' AND m.starts_at <= now();
    UPDATE olt_migration_items i SET status = 'failed', last_error = 'o coletor não respondeu (está ligado?)'
     WHERE i.status = 'sent' AND i.sent_at < now() - interval '10 minutes';
    UPDATE olt_migration_items i SET removal = 'failed', removal_error = 'o coletor não respondeu (está ligado?)'
     WHERE i.removal = 'sent' AND i.removal_sent_at < now() - interval '10 minutes';

    RETURN QUERY
    WITH prov AS (
        UPDATE olt_migration_items i SET status = 'sent', sent_at = now(), last_error = NULL
         WHERE i.id IN (
            SELECT p.id FROM olt_migration_items p JOIN olt_migrations m ON m.id = p.migration_id
             WHERE p.status = 'pending' AND m.status = 'running' AND m.execute_on_olt
             ORDER BY m.started_at, p.target_pon_id, p.target_onu_index
             LIMIT 64 FOR UPDATE OF p SKIP LOCKED)
        RETURNING i.*
    ), rem AS (
        -- tira da origem só depois que a ONU está no ar no destino
        UPDATE olt_migration_items i SET removal = 'sent', removal_sent_at = now(), removal_error = NULL
         WHERE i.id IN (
            SELECT p.id FROM olt_migration_items p JOIN olt_migrations m ON m.id = p.migration_id
             WHERE p.status = 'provisioned' AND p.removal IS NULL AND m.remove_from_source
               AND m.status IN ('running', 'done')
               AND EXISTS (SELECT 1 FROM onus n WHERE n.tenant_id = p.tenant_id AND n.serial = p.serial
                             AND n.olt_id = m.target_olt_id AND n.online)
             LIMIT 64 FOR UPDATE OF p SKIP LOCKED)
        RETURNING i.*
    )
    SELECT x.id, 'provision'::text, m.id, m.name, x.serial, x.customer_name,
           o.id, o.name, o.host, o.vendor, o.cli_protocol, o.cli_port, o.cli_user, o.cli_password_enc,
           tp.name, x.target_onu_index, m.line_profile_id, m.srv_profile_id, coalesce(mp.vlan, m.vlan),
           coalesce(m.user_vlan, mp.vlan, m.vlan), m.gemport, m.description
      FROM prov x JOIN olt_migrations m ON m.id = x.migration_id JOIN olts o ON o.id = m.target_olt_id
      JOIN pon_ports tp ON tp.id = x.target_pon_id
      LEFT JOIN olt_migration_pons mp ON mp.migration_id = x.migration_id AND mp.source_pon_id = x.source_pon_id
    UNION ALL
    SELECT x.id, 'remove'::text, m.id, m.name, x.serial, x.customer_name,
           o.id, o.name, o.host, o.vendor, o.cli_protocol, o.cli_port, o.cli_user, o.cli_password_enc,
           sp.name, x.source_onu_index, NULL, NULL, NULL, NULL, NULL, NULL
      FROM rem x JOIN olt_migrations m ON m.id = x.migration_id JOIN olts o ON o.id = m.source_olt_id
      JOIN pon_ports sp ON sp.id = x.source_pon_id;
END $$;

CREATE FUNCTION lumio_finish_migration_item(p_id uuid, p_action text, p_ok boolean, p_error text, p_output text)
RETURNS boolean
LANGUAGE sql SECURITY DEFINER SET search_path = public, pg_temp AS $$
    UPDATE olt_migration_items SET
        status = CASE WHEN p_action = 'provision' THEN (CASE WHEN p_ok THEN 'provisioned' ELSE 'failed' END) ELSE status END,
        last_error = CASE WHEN p_action = 'provision' THEN (CASE WHEN p_ok THEN NULL ELSE left(p_error, 500) END) ELSE last_error END,
        provisioned_at = CASE WHEN p_action = 'provision' AND p_ok THEN now() ELSE provisioned_at END,
        removal = CASE WHEN p_action = 'remove' THEN (CASE WHEN p_ok THEN 'done' ELSE 'failed' END) ELSE removal END,
        removal_error = CASE WHEN p_action = 'remove' THEN (CASE WHEN p_ok THEN NULL ELSE left(p_error, 500) END) ELSE removal_error END,
        removed_at = CASE WHEN p_action = 'remove' AND p_ok THEN now() ELSE removed_at END,
        output = left(coalesce(output || E'\n', '') || p_output, 8000)
     WHERE id = p_id AND ((p_action = 'provision' AND status = 'sent') OR (p_action = 'remove' AND removal = 'sent'))
    RETURNING true
$$;

REVOKE ALL ON FUNCTION lumio_claim_migration_items(), lumio_finish_migration_item(uuid, text, boolean, text, text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION lumio_claim_migration_items(), lumio_finish_migration_item(uuid, text, boolean, text, text) TO lumio_app;
