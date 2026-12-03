-- Integração com o ACS TR-069 do provedor (botão "Abrir no ACS" na página da ONU).
--
-- Só o endereço do painel do ACS (ex.: https://acs.provedor.com.br). O botão abre
-- <acs_url>/abrir?serial=<serial> numa aba nova; o login é o do próprio ACS, então
-- a Lumio não guarda senha nem token do ACS. Vazio (NULL) = botão escondido.

ALTER TABLE tenants ADD COLUMN acs_url text
    CHECK (acs_url IS NULL OR (acs_url ~ '^https?://[A-Za-z0-9]([A-Za-z0-9.-]*[A-Za-z0-9])?(:[0-9]{1,5})?(/[^?#\s]*)?$' AND length(acs_url) <= 200));
