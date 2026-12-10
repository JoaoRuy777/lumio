-- Migração de clientes entre OLTs/PONs (ex.: Centro 01 -> Rural 01).
--
-- Plano: OLT de origem e de destino, cada PON de origem ligada a uma PON de destino,
-- os parâmetros de provisionamento (perfis, VLAN, gemport) e uma linha por ONU com a
-- posição nova. Para cada PON de origem nasce uma janela de manutenção (kind
-- 'migracao') ligada à migração: silencia as quedas e manda os avisos aos clientes.
--
-- O acompanhamento é calculado: a ONU "chegou" quando o serial dela aparece online
-- na OLT de destino. O worker leva o histórico da posição antiga para a nova.
--
--   planned -> running -> done
--          \-> cancelled

CREATE TABLE olt_migrations (
    id                  uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id           uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    name                text NOT NULL CHECK (length(name) BETWEEN 3 AND 120),
    source_olt_id       uuid NOT NULL REFERENCES olts(id) ON DELETE CASCADE,
    target_olt_id       uuid NOT NULL REFERENCES olts(id) ON DELETE CASCADE,
    status              text NOT NULL DEFAULT 'planned'
                        CHECK (status IN ('planned', 'running', 'done', 'cancelled')),
    starts_at           timestamptz NOT NULL,
    ends_at             timestamptz NOT NULL,
    -- provisionamento na OLT de destino (Huawei: ont add / service-port)
    line_profile_id     integer CHECK (line_profile_id BETWEEN 0 AND 65535),
    srv_profile_id      integer CHECK (srv_profile_id BETWEEN 0 AND 65535),
    vlan                integer CHECK (vlan BETWEEN 1 AND 4094),
    user_vlan           integer CHECK (user_vlan BETWEEN 1 AND 4094),
    gemport             integer NOT NULL DEFAULT 1 CHECK (gemport BETWEEN 0 AND 1023),
    keep_onu_index      boolean NOT NULL DEFAULT true,
    description         text NOT NULL DEFAULT '{cliente}' CHECK (length(description) <= 64),
    execute_on_olt      boolean NOT NULL DEFAULT false,
    remove_from_source  boolean NOT NULL DEFAULT false,
    notes               text CHECK (length(notes) <= 2000),
    created_by          uuid REFERENCES users(id) ON DELETE SET NULL,
    created_at          timestamptz NOT NULL DEFAULT now(),
    started_at          timestamptz,
    finished_at         timestamptz,
    CHECK (source_olt_id <> target_olt_id),
    CHECK (ends_at > starts_at)
);
CREATE INDEX olt_migrations_tenant_idx ON olt_migrations (tenant_id, created_at DESC);

CREATE TABLE olt_migration_pons (
    migration_id    uuid NOT NULL REFERENCES olt_migrations(id) ON DELETE CASCADE,
    tenant_id       uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    source_pon_id   uuid NOT NULL REFERENCES pon_ports(id) ON DELETE CASCADE,
    target_pon_id   uuid NOT NULL REFERENCES pon_ports(id) ON DELETE CASCADE,
    vlan            integer CHECK (vlan BETWEEN 1 AND 4094),      -- vazio: a da migração
    PRIMARY KEY (migration_id, source_pon_id)
);

CREATE TABLE olt_migration_items (
    id                 uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id          uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    migration_id       uuid NOT NULL REFERENCES olt_migrations(id) ON DELETE CASCADE,
    serial             text NOT NULL,
    customer_id        uuid REFERENCES customers(id) ON DELETE SET NULL,
    customer_name      text,
    source_pon_id      uuid NOT NULL REFERENCES pon_ports(id) ON DELETE CASCADE,
    source_onu_index   integer NOT NULL,
    target_pon_id      uuid NOT NULL REFERENCES pon_ports(id) ON DELETE CASCADE,
    target_onu_index   integer NOT NULL CHECK (target_onu_index BETWEEN 0 AND 127),
    -- execução na OLT (etapa do coletor); sem execução fica 'pending'
    status             text NOT NULL DEFAULT 'pending'
                       CHECK (status IN ('pending', 'sent', 'provisioned', 'failed', 'skipped')),
    last_error         text,
    provisioned_at     timestamptz,
    UNIQUE (migration_id, serial),
    UNIQUE (migration_id, target_pon_id, target_onu_index)
);
CREATE INDEX olt_migration_items_serial_idx ON olt_migration_items (tenant_id, serial);

ALTER TABLE maintenance_windows ADD COLUMN migration_id uuid REFERENCES olt_migrations(id) ON DELETE CASCADE;
CREATE INDEX maintenance_windows_migration_idx ON maintenance_windows (migration_id) WHERE migration_id IS NOT NULL;

DO $$
DECLARE t text;
BEGIN
    FOREACH t IN ARRAY ARRAY['olt_migrations', 'olt_migration_pons', 'olt_migration_items'] LOOP
        EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY', t);
        EXECUTE format('CREATE POLICY tenant_isolation ON %I
            USING (tenant_id = current_setting(''app.tenant_id'', true)::uuid)
            WITH CHECK (tenant_id = current_setting(''app.tenant_id'', true)::uuid)', t);
    END LOOP;
END $$;

GRANT SELECT, INSERT, UPDATE, DELETE ON olt_migrations, olt_migration_pons, olt_migration_items TO lumio_app;
-- notificador: público do aviso; coletor/worker: execução e acompanhamento
GRANT SELECT, UPDATE ON olt_migrations, olt_migration_items TO lumio_system;
GRANT SELECT ON olt_migration_pons TO lumio_system;
-- worker: ao mudar de posição, o histórico da ONU vai junto
GRANT UPDATE (onu_id) ON onu_commands TO lumio_system;
