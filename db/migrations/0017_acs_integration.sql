-- Integração com a API do ACS TR-069 do provedor, pelo coletor.
--
-- O ACS fica na rede do provedor, como as OLTs: a API (na nuvem) não o alcança. O
-- coletor lê a cada minuto, na API do ACS, o que mudou em cada CPE (PPPoE em uso x
-- cadastrado, WAN, aparelhos conectados, telefone e alertas do ACS) e manda ao worker,
-- que guarda em onu_cpe e abre/fecha o chamado "PPPoE trocado" na ONU certa.
--
-- Credencial: um usuário do painel do ACS só para a integração (perfil de leitura basta).
-- A senha fica cifrada como a community das OLTs; só o coletor a recebe decifrada.

ALTER TABLE tenants
    ADD COLUMN acs_api_url text
        CHECK (acs_api_url IS NULL OR (acs_api_url ~ '^https?://[A-Za-z0-9]([A-Za-z0-9.-]*[A-Za-z0-9])?(:[0-9]{1,5})?(/[^?#\s]*)?$' AND length(acs_api_url) <= 200)),
    ADD COLUMN acs_api_user text CHECK (length(acs_api_user) <= 200),
    ADD COLUMN acs_api_password_enc text,
    ADD COLUMN acs_sync_at timestamptz,            -- última leitura com sucesso
    ADD COLUMN acs_sync_error text,                -- última falha (NULL = funcionando)
    ADD COLUMN acs_sync_count integer;             -- CPEs no ACS na última leitura completa

-- Mesmo serial em dois formatos (etiqueta HWTC1A2B3C4D e Inform 485754431A2B3C4D) -> uma chave
CREATE FUNCTION lumio_serial_key(serial text) RETURNS text
LANGUAGE sql IMMUTABLE PARALLEL SAFE AS $$
    SELECT CASE WHEN s ~ '^[A-Z]{4}[0-9A-F]{8}$' THEN upper(encode(convert_to(left(s, 4), 'UTF8'), 'hex')) || substr(s, 5)
                ELSE s END
    FROM (SELECT upper(regexp_replace(coalesce(serial, ''), '[^0-9A-Za-z]', '', 'g')) AS s) x
$$;
CREATE INDEX onus_serial_key_idx ON onus (tenant_id, lumio_serial_key(serial));

CREATE TABLE onu_cpe (
    tenant_id       uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    serial_key      text NOT NULL,
    serial          text NOT NULL,
    acs_id          text NOT NULL,                 -- id da CPE no ACS (link "Abrir no ACS")
    model           text,
    sw_version      text,
    online          boolean NOT NULL,              -- falando com o ACS (Inform recente)
    last_inform     timestamptz,
    uptime_s        integer,                       -- tempo ligado, no momento de updated_at
    pppoe           text,                          -- login PPPoE em uso na WAN de internet
    pppoe_expected  text,                          -- login cadastrado no ACS para este serial
    client          text,                          -- nome do cliente no cadastro do ACS
    wan_status      text,                          -- Connected, Disconnected, Connecting...
    wan_ip          text,
    ssid            text,
    hosts           jsonb NOT NULL DEFAULT '[]',   -- [{mac, ip, name, active, interface}]
    voip            jsonb NOT NULL DEFAULT '[]',   -- [{line, enabled, status, registered, username, number, server}]
    acs_alerts      jsonb NOT NULL DEFAULT '[]',   -- alertas abertos no ACS [{rule, title, opened}]
    tree_read_at    timestamptz,                   -- última leitura da árvore TR-069 no ACS
    updated_at      timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (tenant_id, serial_key)
);
CREATE INDEX onu_cpe_pppoe_idx ON onu_cpe (tenant_id, lower(pppoe));
CREATE INDEX onu_cpe_hosts_idx ON onu_cpe USING gin (hosts jsonb_path_ops);

ALTER TABLE onu_cpe ENABLE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation ON onu_cpe
    USING (tenant_id = current_setting('app.tenant_id', true)::uuid)
    WITH CHECK (tenant_id = current_setting('app.tenant_id', true)::uuid);
GRANT SELECT ON onu_cpe TO lumio_app;
GRANT SELECT, INSERT, UPDATE, DELETE ON onu_cpe TO lumio_system;

-- ------------------------------------------------------------------ coletor
-- Provedores com a integração configurada (senha ainda cifrada; a API decifra).
CREATE FUNCTION lumio_collector_acs()
RETURNS TABLE (tenant_id uuid, url text, username text, password_enc text)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public, pg_temp AS $$
    SELECT id, coalesce(acs_api_url, acs_url), acs_api_user, acs_api_password_enc
    FROM tenants
    WHERE coalesce(acs_api_url, acs_url) IS NOT NULL AND acs_api_user IS NOT NULL AND acs_api_password_enc IS NOT NULL
$$;

-- Resultado de cada leitura (aparece em Minha conta -> ACS). p_count só na leitura completa.
CREATE FUNCTION lumio_acs_sync_result(p_tenant uuid, p_ok boolean, p_error text, p_count integer)
RETURNS void
LANGUAGE sql SECURITY DEFINER SET search_path = public, pg_temp AS $$
    UPDATE tenants SET acs_sync_at = CASE WHEN p_ok THEN now() ELSE acs_sync_at END,
                       acs_sync_error = CASE WHEN p_ok THEN NULL ELSE left(p_error, 300) END,
                       acs_sync_count = coalesce(p_count, acs_sync_count)
     WHERE id = p_tenant
$$;

REVOKE ALL ON FUNCTION lumio_collector_acs(), lumio_acs_sync_result(uuid, boolean, text, integer) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION lumio_collector_acs(), lumio_acs_sync_result(uuid, boolean, text, integer) TO lumio_app;
