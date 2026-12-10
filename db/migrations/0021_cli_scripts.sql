-- Scripts de provisionamento por fabricante: o provedor escreve (ou copia de um modelo
-- da Lumio) os comandos que a Lumio manda à OLT, com campos como {serial} e {vlan}.
--
-- Qual script a OLT usa: o escolhido no cadastro da OLT; senão o padrão do provedor
-- para o fabricante; senão o modelo da Lumio para o fabricante/modelo.

CREATE TABLE cli_scripts (
    id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id       uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    name            text NOT NULL CHECK (length(name) BETWEEN 1 AND 80),
    vendor          text NOT NULL CHECK (vendor IN ('huawei', 'fiberhome')),
    action          text NOT NULL CHECK (action IN ('provision', 'remove')),
    models          text CHECK (length(models) <= 120),          -- só anotação: "MA5800, MA5608T"
    session_start   text NOT NULL DEFAULT '' CHECK (length(session_start) <= 2000),
    commands        text NOT NULL CHECK (length(commands) BETWEEN 1 AND 8000),
    recover         text NOT NULL DEFAULT '' CHECK (length(recover) <= 2000),
    error_patterns  text NOT NULL DEFAULT '' CHECK (length(error_patterns) <= 2000),
    ignore_patterns text NOT NULL DEFAULT '' CHECK (length(ignore_patterns) <= 2000),
    is_default      boolean NOT NULL DEFAULT false,
    created_at      timestamptz NOT NULL DEFAULT now(),
    updated_at      timestamptz NOT NULL DEFAULT now(),
    UNIQUE (tenant_id, name)
);
CREATE UNIQUE INDEX cli_scripts_default_idx ON cli_scripts (tenant_id, vendor, action) WHERE is_default;

ALTER TABLE cli_scripts ENABLE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation ON cli_scripts
    USING (tenant_id = current_setting('app.tenant_id', true)::uuid)
    WITH CHECK (tenant_id = current_setting('app.tenant_id', true)::uuid);
GRANT SELECT, INSERT, UPDATE, DELETE ON cli_scripts TO lumio_app;

ALTER TABLE olts
    ADD COLUMN provision_script_id uuid REFERENCES cli_scripts(id) ON DELETE SET NULL,
    ADD COLUMN remove_script_id    uuid REFERENCES cli_scripts(id) ON DELETE SET NULL;

-- Fiberhome pede o tipo da ONU no cadastro (ex.: HG6145D, 5506-04-F1)
ALTER TABLE olt_migrations ADD COLUMN onu_type text CHECK (length(onu_type) <= 40);

-- O pedido ao coletor passa a levar o script (o texto; a API preenche os campos)
DROP FUNCTION lumio_claim_migration_items();
CREATE FUNCTION lumio_claim_migration_items()
RETURNS TABLE (id uuid, action text, migration_id uuid, migration_name text, serial text, customer_name text,
               olt_id uuid, olt_name text, host text, vendor text, model text, cli_protocol text, cli_port integer,
               cli_user text, cli_password_enc text, pon text, onu_index integer,
               line_profile_id integer, srv_profile_id integer, vlan integer, user_vlan integer, gemport integer,
               description text, onu_type text,
               script_name text, session_start text, commands text, recover text,
               error_patterns text, ignore_patterns text)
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
           o.id, o.name, o.host, o.vendor, o.model, o.cli_protocol, o.cli_port, o.cli_user, o.cli_password_enc,
           tp.name, x.target_onu_index, m.line_profile_id, m.srv_profile_id, coalesce(mp.vlan, m.vlan),
           coalesce(m.user_vlan, mp.vlan, m.vlan), m.gemport, m.description, m.onu_type,
           s.name, s.session_start, s.commands, s.recover, s.error_patterns, s.ignore_patterns
      FROM prov x JOIN olt_migrations m ON m.id = x.migration_id JOIN olts o ON o.id = m.target_olt_id
      JOIN pon_ports tp ON tp.id = x.target_pon_id
      LEFT JOIN olt_migration_pons mp ON mp.migration_id = x.migration_id AND mp.source_pon_id = x.source_pon_id
      LEFT JOIN LATERAL (
          SELECT c.* FROM cli_scripts c
           WHERE c.tenant_id = o.tenant_id AND c.action = 'provision' AND c.vendor = o.vendor
             AND (c.id = o.provision_script_id OR (o.provision_script_id IS NULL AND c.is_default))
           LIMIT 1) s ON true
    UNION ALL
    SELECT x.id, 'remove'::text, m.id, m.name, x.serial, x.customer_name,
           o.id, o.name, o.host, o.vendor, o.model, o.cli_protocol, o.cli_port, o.cli_user, o.cli_password_enc,
           sp.name, x.source_onu_index, NULL, NULL, NULL, NULL, NULL, m.description, m.onu_type,
           s.name, s.session_start, s.commands, s.recover, s.error_patterns, s.ignore_patterns
      FROM rem x JOIN olt_migrations m ON m.id = x.migration_id JOIN olts o ON o.id = m.source_olt_id
      JOIN pon_ports sp ON sp.id = x.source_pon_id
      LEFT JOIN LATERAL (
          SELECT c.* FROM cli_scripts c
           WHERE c.tenant_id = o.tenant_id AND c.action = 'remove' AND c.vendor = o.vendor
             AND (c.id = o.remove_script_id OR (o.remove_script_id IS NULL AND c.is_default))
           LIMIT 1) s ON true;
END $$;

REVOKE ALL ON FUNCTION lumio_claim_migration_items() FROM PUBLIC;
GRANT EXECUTE ON FUNCTION lumio_claim_migration_items() TO lumio_app;
