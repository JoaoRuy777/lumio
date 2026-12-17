-- Rompimento aberto por PON: a lista e o mapa de CTOs perguntam, para cada CTO, se há
-- um rompimento aberto na PON dela. Sem índice, cada pergunta percorria todos os alarmes
-- abertos: com as OLTs da Way (27 mil CTOs, 12 mil alarmes abertos) a consulta levava 27 s.
CREATE INDEX IF NOT EXISTS alarms_open_fiber_cut_pon_idx
    ON alarms (pon_id, created_at DESC)
    WHERE kind = 'pon_fiber_cut' AND status <> 'cleared';
