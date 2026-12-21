-- Relação de bairros do provedor, por cidade: cada bairro com o grupo dele (em geral a OLT
-- que atende, ex.: "CENTRO 2" -> Palmital). O mapa usa a relação para dar um nome só a cada
-- bairro (o cadastro escreve o mesmo bairro de vários jeitos) e agrupar a lista de bairros.
-- Cidade sem relação: os bairros saem do cadastro, conferidos pela localização dos clientes.

CREATE TABLE district_groups (
    tenant_id   uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    city_key    text NOT NULL CHECK (length(city_key) BETWEEN 1 AND 100),   -- mapcity.city_key
    city        text NOT NULL CHECK (length(city) BETWEEN 1 AND 100),       -- como foi digitada
    position    integer NOT NULL CHECK (position >= 0),
    group_name  text NOT NULL CHECK (length(group_name) BETWEEN 1 AND 80),
    district    text NOT NULL CHECK (length(district) BETWEEN 1 AND 120),
    PRIMARY KEY (tenant_id, city_key, position)
);

ALTER TABLE district_groups ENABLE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation ON district_groups
    USING (tenant_id = current_setting('app.tenant_id', true)::uuid)
    WITH CHECK (tenant_id = current_setting('app.tenant_id', true)::uuid);
GRANT SELECT, INSERT, UPDATE, DELETE ON district_groups TO lumio_app;
