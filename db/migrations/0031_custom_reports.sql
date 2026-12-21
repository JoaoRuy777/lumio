-- Relatório personalizado: modelos salvos.
--
-- O usuário monta um relatório na tela (o que listar, quais colunas, quais OLTs e
-- filtros) e salva com um nome para a equipe repetir depois. A definição fica em
-- JSON; a API valida e só aceita colunas e filtros que ela conhece (nada de SQL
-- vindo da tela).

CREATE TABLE custom_reports (
    id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id   uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    name        text NOT NULL CHECK (length(name) BETWEEN 1 AND 80),
    definition  jsonb NOT NULL,
    created_by  uuid REFERENCES users(id) ON DELETE SET NULL,
    created_at  timestamptz NOT NULL DEFAULT now(),
    updated_at  timestamptz NOT NULL DEFAULT now(),
    UNIQUE (tenant_id, name)
);

ALTER TABLE custom_reports ENABLE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation ON custom_reports
    USING (tenant_id = current_setting('app.tenant_id', true)::uuid)
    WITH CHECK (tenant_id = current_setting('app.tenant_id', true)::uuid);
GRANT SELECT, INSERT, UPDATE, DELETE ON custom_reports TO lumio_app;
