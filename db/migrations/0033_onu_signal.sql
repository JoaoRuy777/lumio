-- Sinal ao vivo: o painel pede, o coletor lê só aquela ONU na OLT (GET) e devolve a leitura.
-- Usa a mesma fila do reinício (0016), com a ação 'signal' e o resultado em `result`.

ALTER TABLE onu_commands DROP CONSTRAINT onu_commands_action_check;
ALTER TABLE onu_commands ADD CONSTRAINT onu_commands_action_check CHECK (action IN ('reboot', 'signal'));
ALTER TABLE onu_commands ADD COLUMN result jsonb;

-- A versão de 3 argumentos continua (a API antiga a usa até ser trocada). Leitura boa também
-- atualiza a potência atual da ONU; o estado (online) e os alarmes seguem com o worker.
CREATE FUNCTION lumio_finish_onu_command(p_id uuid, p_ok boolean, p_error text, p_result jsonb)
RETURNS boolean
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
DECLARE
    cmd onu_commands;
BEGIN
    UPDATE onu_commands SET status = CASE WHEN p_ok THEN 'done' ELSE 'failed' END,
           error = CASE WHEN p_ok THEN NULL ELSE left(p_error, 300) END,
           result = CASE WHEN p_ok THEN p_result END, finished_at = now()
     WHERE id = p_id AND status = 'sent'
    RETURNING * INTO cmd;
    IF NOT FOUND THEN
        RETURN NULL;
    END IF;
    IF p_ok AND cmd.action = 'signal' AND p_result ->> 'rx_dbm' IS NOT NULL THEN
        UPDATE onus SET rx_dbm = (p_result ->> 'rx_dbm')::real, tx_dbm = (p_result ->> 'tx_dbm')::real
         WHERE id = cmd.onu_id AND tenant_id = cmd.tenant_id;
    END IF;
    RETURN true;
END $$;

REVOKE ALL ON FUNCTION lumio_finish_onu_command(uuid, boolean, text, jsonb) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION lumio_finish_onu_command(uuid, boolean, text, jsonb) TO lumio_app;
