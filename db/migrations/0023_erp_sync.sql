-- Clientes sincronizados da API de conexões do ERP do provedor.
--
-- O notificador (que já fala com APIs externas) lê, a cada hora, a lista de conexões
-- do ERP (ex.: connections_maps.php da Way, em cima do Voalle) e grava em customers,
-- ligando pelo serial da ONU como a importação por CSV. Só lê: nunca escreve no ERP.
--
-- Acesso: endereço + headers Usuario, Senha e Token. Senha e token ficam cifrados
-- (Fernet, como a community das OLTs) e nunca voltam para o painel.
--
-- Quem veio do ERP fica com source = 'erp'. A sincronização só atualiza os campos que
-- o ERP traz (telefone, plano, CTO e "não enviar WhatsApp" completados por CSV ficam) e
-- só remove clientes do ERP que sumiram da lista (contrato cancelado).

ALTER TABLE tenants
    ADD COLUMN erp_api_url text
        CHECK (erp_api_url IS NULL OR (erp_api_url ~ '^https?://[A-Za-z0-9]([A-Za-z0-9.-]*[A-Za-z0-9])?(:[0-9]{1,5})?(/[^?#\s]*)?$' AND length(erp_api_url) <= 300)),
    ADD COLUMN erp_api_user text CHECK (length(erp_api_user) <= 200),
    ADD COLUMN erp_api_password_enc text,
    ADD COLUMN erp_api_token_enc text,
    ADD COLUMN erp_sync_requested_at timestamptz,   -- "Sincronizar agora" no painel
    ADD COLUMN erp_sync_tried_at timestamptz,       -- última tentativa (com ou sem sucesso)
    ADD COLUMN erp_sync_at timestamptz,             -- última sincronização com sucesso
    ADD COLUMN erp_sync_error text,                 -- última falha (NULL = funcionando)
    ADD COLUMN erp_sync_stats jsonb;                -- números da última sincronização com sucesso

ALTER TABLE customers
    ADD COLUMN source text NOT NULL DEFAULT 'csv' CHECK (source IN ('csv', 'erp')),
    ADD COLUMN erp_seen_at timestamptz;             -- última sincronização em que estava na lista
CREATE INDEX customers_erp_code_idx ON customers (tenant_id, code) WHERE source = 'erp';

-- o notificador grava os clientes do ERP (antes só lia, para citar o cliente nos alertas)
GRANT INSERT, UPDATE, DELETE ON customers TO lumio_system;
