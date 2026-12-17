-- Gestão: indicadores para a diretoria e qualidade do cadastro do ERP.
--
-- 1. alarms.baseline: ONU que já estava offline quando a Lumio a leu pela primeira vez.
--    Não é queda: o cliente provavelmente está inativo (ou a ONU foi retirada). Fica fora
--    da disponibilidade e da contagem de quedas, e entra no relatório de qualidade da base.
--    O worker marca na primeira leitura; aqui marca o que já existe pelo horário (o que a
--    OLT tinha caído nos primeiros 30 min depois do cadastro dela).
-- 2. erp_issues: conexões do ERP com problema de cadastro, gravadas a cada sincronização
--    (antes só a contagem ficava em erp_sync_stats): sem serial, serial repetido, CTO que
--    não existe na Lumio e duas conexões na mesma porta da CTO.
-- 3. erp_sync_log: os números de cada sincronização, para a evolução da base no tempo.

ALTER TABLE alarms ADD COLUMN baseline boolean NOT NULL DEFAULT false;

UPDATE alarms a SET baseline = true
FROM olts o
WHERE o.id = a.olt_id AND a.kind IN ('onu_offline', 'pon_fiber_cut')
  AND a.created_at < o.created_at + interval '30 minutes';

CREATE TABLE erp_issues (
    id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id   uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    kind        text NOT NULL CHECK (kind IN ('no_serial', 'duplicate_serial', 'cto_unknown', 'port_conflict')),
    code        text,                 -- contrato no ERP
    name        text,
    serial      text,                 -- como veio do ERP (pode estar vazio ou inválido)
    city        text,
    district    text,
    cto         text,                 -- splitter_name
    cto_port    integer,              -- splitter_port
    detail      text,                 -- ex.: "o serial ficou com o contrato 123"
    seen_at     timestamptz NOT NULL  -- sincronização que encontrou o problema
);
CREATE INDEX erp_issues_kind_idx ON erp_issues (tenant_id, kind);
ALTER TABLE erp_issues ENABLE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation ON erp_issues
    USING (tenant_id = current_setting('app.tenant_id', true)::uuid)
    WITH CHECK (tenant_id = current_setting('app.tenant_id', true)::uuid);

CREATE TABLE erp_sync_log (
    tenant_id   uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    synced_at   timestamptz NOT NULL,
    stats       jsonb NOT NULL,
    PRIMARY KEY (tenant_id, synced_at)
);
ALTER TABLE erp_sync_log ENABLE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation ON erp_sync_log
    USING (tenant_id = current_setting('app.tenant_id', true)::uuid)
    WITH CHECK (tenant_id = current_setting('app.tenant_id', true)::uuid);

GRANT SELECT ON erp_issues, erp_sync_log TO lumio_app;
GRANT SELECT, INSERT, DELETE ON erp_issues, erp_sync_log TO lumio_system;

-- quedas do período (gestão e relatórios): alarmes de ONU por início
CREATE INDEX IF NOT EXISTS alarms_onu_offline_created_idx
    ON alarms (tenant_id, created_at) WHERE kind = 'onu_offline';

-- estatística da coluna nova já na migração: sem ela, o planejador escolhe um plano
-- ruim para as consultas da Gestão (medido: 80 s em vez de 1 s) até o autovacuum passar
ANALYZE alarms;
