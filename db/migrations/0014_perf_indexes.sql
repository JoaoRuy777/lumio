-- Desempenho das telas.
--
-- "Sinal piorando" (trend.TREND_SQL) roda na visão geral, no mapa, em clientes e no
-- assistente, a cada 30-60 s por tela aberta. Ele pega as leituras das últimas 24 h de
-- todas as ONUs, mas o único índice era (onu_id, ts): sem índice por tempo, o Postgres
-- varria os 31 dias guardados inteiros. Com (tenant_id, ts) o filtro do RLS e o das
-- 24 h caem no índice, e o INCLUDE responde sem ir à tabela.
CREATE INDEX IF NOT EXISTS optical_readings_tenant_ts_idx
    ON optical_readings (tenant_id, ts) INCLUDE (onu_id, rx_dbm);

-- Histórico de 24 h da visão geral: ONUs offline hora a hora (alarmes onu_offline).
CREATE INDEX IF NOT EXISTS alarms_tenant_onu_offline_idx
    ON alarms (tenant_id, created_at) INCLUDE (cleared_at, onu_id) WHERE kind = 'onu_offline';

ANALYZE optical_readings;
ANALYZE alarms;
