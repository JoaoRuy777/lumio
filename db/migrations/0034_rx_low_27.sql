-- O alarme de sinal baixo passa a abrir em -27 dBm (antes -25). Encerra os que estão abertos com
-- sinal melhor que isso: vão para o histórico, sem mandar aviso de "normalizado" um por um.
-- Aplicar com o worker parado: o antigo reabriria tudo na leitura seguinte.
UPDATE alarms a SET status = 'cleared', cleared_at = now()
  FROM onus n
 WHERE n.id = a.onu_id AND a.kind = 'onu_rx_low' AND a.status <> 'cleared' AND n.rx_dbm >= -27;
