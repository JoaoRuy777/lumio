-- Dono do provedor: um administrador com acesso aos parâmetros da ferramenta.
--
-- Só o dono vê e altera a página de status, o ACS e a integração do ERP (os blocos da
-- tela "Minha conta"). O resto que é do administrador (WhatsApp, canais, scripts,
-- migrações, usuários, auditoria) continua com qualquer administrador.
--
-- Há no máximo um dono por provedor; ele é sempre administrador e não pode ser removido
-- pelo painel. Quem cria o provedor (cadastro) vira o dono; nos provedores que já
-- existem, o administrador mais antigo. Para passar para outra pessoa, no banco:
--   UPDATE users SET is_owner = false WHERE id = '<dono atual>';
--   UPDATE users SET is_owner = true  WHERE id = '<novo dono, administrador>';
-- (na mesma transação, nessa ordem, por causa do índice único).

ALTER TABLE users
    ADD COLUMN is_owner boolean NOT NULL DEFAULT false,
    ADD CONSTRAINT users_owner_is_admin CHECK (NOT is_owner OR role = 'admin');
CREATE UNIQUE INDEX users_one_owner_idx ON users (tenant_id) WHERE is_owner;

UPDATE users u SET is_owner = true
FROM (SELECT DISTINCT ON (tenant_id) id FROM users WHERE role = 'admin'
      ORDER BY tenant_id, created_at, id) first_admin
WHERE u.id = first_admin.id;

CREATE OR REPLACE FUNCTION lumio_signup(p_tenant_name text, p_slug text, p_email text, p_name text, p_password_hash text)
RETURNS TABLE (tenant_id uuid, user_id uuid)
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
DECLARE t uuid; u uuid;
BEGIN
    INSERT INTO tenants (name, slug) VALUES (p_tenant_name, p_slug) RETURNING id INTO t;
    INSERT INTO users (tenant_id, email, name, password_hash, role, is_owner)
        VALUES (t, p_email, p_name, p_password_hash, 'admin', true) RETURNING id INTO u;
    RETURN QUERY SELECT t, u;
END $$;
