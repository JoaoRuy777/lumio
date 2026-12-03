-- CTOs (caixas de terminação óptica) e o caminho de rede completo do cliente:
--     OLT -> PON -> CTO (porta) -> ONU -> cliente
--
-- A CTO fica pendurada numa PON de uma OLT. A PON é guardada pelo NOME (ex.: 0/1/1),
-- como no cadastro do provedor: a CTO pode ser importada antes de a OLT ser
-- descoberta, e o vínculo se refaz sozinho com a PON descoberta de mesmo nome.
-- O cliente aponta para a CTO e a porta onde o drop dele está ligado.

CREATE TABLE ctos (
    id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id   uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    name        text NOT NULL CHECK (length(name) BETWEEN 1 AND 60),
    olt_id      uuid REFERENCES olts(id) ON DELETE SET NULL,
    pon         text CHECK (length(pon) <= 30),
    splitter    text CHECK (length(splitter) <= 20),          -- ex.: 1:8, 1:16
    ports       integer NOT NULL DEFAULT 8 CHECK (ports BETWEEN 1 AND 128),
    lat         double precision NOT NULL CHECK (lat BETWEEN -90 AND 90),
    lon         double precision NOT NULL CHECK (lon BETWEEN -180 AND 180),
    address     text CHECK (length(address) <= 200),
    notes       text CHECK (length(notes) <= 500),
    created_at  timestamptz NOT NULL DEFAULT now(),
    updated_at  timestamptz NOT NULL DEFAULT now(),
    UNIQUE (tenant_id, name)
);
CREATE INDEX ctos_olt_pon_idx ON ctos (olt_id, pon);

ALTER TABLE ctos ENABLE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation ON ctos
    USING (tenant_id = current_setting('app.tenant_id', true)::uuid)
    WITH CHECK (tenant_id = current_setting('app.tenant_id', true)::uuid);
GRANT SELECT, INSERT, UPDATE, DELETE ON ctos TO lumio_app;
GRANT SELECT ON ctos TO lumio_system;

ALTER TABLE customers ADD COLUMN cto_id uuid REFERENCES ctos(id) ON DELETE SET NULL;
ALTER TABLE customers ADD COLUMN cto_port integer CHECK (cto_port BETWEEN 1 AND 128);
-- uma porta, um cliente
CREATE UNIQUE INDEX customers_cto_port_idx ON customers (cto_id, cto_port) WHERE cto_id IS NOT NULL AND cto_port IS NOT NULL;
CREATE INDEX customers_cto_idx ON customers (cto_id) WHERE cto_id IS NOT NULL;
