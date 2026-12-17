-- PPPoE e posição na rede (OLT, slot e porta PON) segundo o ERP, e a consulta pontual de
-- uma conexão no ERP.
--
-- A sincronização (lumio_worker.erp_sync) já recebia, no connections_maps.php da Way, o
-- PPPoE (username) e onde o ERP acha que o cliente está ligado (authentication_access_point_name,
-- slot_olt, port_olt), mas descartava. Agora grava. São campos só do ERP: o CSV não mexe neles.
--
-- Comparando com onde a ONU está de verdade (coletada pela Lumio), o painel mostra os cadastros
-- divergentes (cliente que mudou de PON e o ERP não foi atualizado). Para comparar a OLT, a
-- OLT da Lumio precisa ter o mesmo nome do ponto de acesso do ERP, ou o nome do ERP em erp_name.
--
-- erp_lookup_url: endereço da consulta de uma conexão pelo PPPoE (ex.: conexoes.php da Way),
-- com os mesmos headers da sincronização. A API pede na hora e devolve ao painel só o que não é
-- segredo (MAC, serial, OLT, slot, porta, IP); as senhas que o ERP devolve não são gravadas nem mostradas.

ALTER TABLE customers
    ADD COLUMN pppoe text CHECK (length(pppoe) <= 100),
    ADD COLUMN erp_olt text CHECK (length(erp_olt) <= 200),
    ADD COLUMN erp_slot integer CHECK (erp_slot BETWEEN 0 AND 127),
    ADD COLUMN erp_pon integer CHECK (erp_pon BETWEEN 0 AND 127);
CREATE INDEX customers_pppoe_idx ON customers (tenant_id, lower(pppoe)) WHERE pppoe IS NOT NULL;

ALTER TABLE olts
    ADD COLUMN erp_name text CHECK (length(erp_name) <= 200);

ALTER TABLE tenants
    ADD COLUMN erp_lookup_url text
        CHECK (erp_lookup_url IS NULL OR (erp_lookup_url ~ '^https?://[A-Za-z0-9]([A-Za-z0-9.-]*[A-Za-z0-9])?(:[0-9]{1,5})?(/[^?#\s]*)?$' AND length(erp_lookup_url) <= 300));
