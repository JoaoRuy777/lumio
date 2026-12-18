-- Página pública de status, segunda versão: o que o cliente final vê fica preciso.
--
-- A primeira versão mostrava o que o NOC vê, cru, e para quem é de fora isso
-- ficava vago ou errado:
--   * as quedas da linha de base (já estavam fora quando a Lumio leu a OLT pela
--     primeira vez, migração 0028) apareciam como interrupção "agora";
--   * quedas de 1 a 3 minutos (oscilação da leitura) enchiam o histórico;
--   * o bairro vinha como está no ERP: "AEROPORTO" e "Aeroporto", "AIMORE" e
--     "AIMORÉ" separados, "Não informado" na lista, e sem a cidade, o que num
--     provedor com 30 cidades não diz nada ("Centro" de onde?).
--
-- Agora:
--   * só entram rompimento de fibra e equipamento fora do ar que não sejam da
--     linha de base nem de manutenção, e que durem ou já durem 5 minutos;
--   * cada lugar é um par cidade + bairro, juntando grafias que só diferem em
--     maiúsculas, acentos e espaços, com o nome escrito do jeito mais comum;
--     bairro sem nome de verdade ou com menos de 3 clientes fica de fora;
--   * a resposta traz a lista de lugares atendidos (areas) para o cliente
--     procurar o dele, e as interrupções apontam para essa lista por id;
--   * o histórico cobre 30 dias e diz quando a equipe assumiu a ocorrência.
--
-- Continua sem nenhum dado de cliente, contagem de clientes, nome de OLT/PON
-- ou motivo interno de manutenção.

-- Chave para comparar nomes de lugar: minúsculas, sem acento, sem espaço
-- repetido, sem "/SP" nem pontuação no fim. NULL quando não sobra nada.
CREATE FUNCTION lumio_place_key(p text) RETURNS text
LANGUAGE sql IMMUTABLE PARALLEL SAFE AS $$
    SELECT nullif(regexp_replace(regexp_replace(
               lower(translate(trim(p),
                   'ÁÀÂÃÄáàâãäÉÈÊËéèêëÍÌÎÏíìîïÓÒÔÕÖóòôõöÚÙÛÜúùûüÇçÑñ',
                   'AAAAAaaaaaEEEEeeeeIIIIiiiiOOOOOoooooUUUUuuuuCcNn')),
               '\s*(/\s*sp)?[\s.,;-]*$', ''), '\s+', ' ', 'g'), '')
$$;

-- Bairro que não é bairro: o ERP aceita qualquer coisa no campo.
CREATE FUNCTION lumio_place_junk(k text) RETURNS boolean
LANGUAGE sql IMMUTABLE PARALLEL SAFE AS $$
    SELECT k IS NULL OR k !~ '[a-z].*[a-z]'
        OR k IN ('nao informado', 'nao informada', 'sem bairro', 'sem informacao', 'n/a', 'na', 'nd', 's/n', 'sn', 'xx', 'xxx')
$$;

CREATE OR REPLACE FUNCTION lumio_public_status(p_slug text) RETURNS jsonb
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public, pg_temp AS $$
    WITH t AS (
        SELECT id, name FROM tenants WHERE slug = lower(p_slug) AND status_page_enabled
    ),
    -- cliente com ONU: em que ponto da rede ele está e como o ERP escreve o lugar
    -- (a grafia é normalizada uma vez por combinação distinta, não por cliente)
    spelled AS MATERIALIZED (
        SELECT n.olt_id, n.pon_id, coalesce(c.city, '') AS city, c.district
        FROM t
        JOIN customers c ON c.tenant_id = t.id
        JOIN onus n ON n.tenant_id = c.tenant_id AND n.serial = c.onu_serial
        WHERE c.district IS NOT NULL
    ),
    spelling AS MATERIALIZED (
        SELECT city, district,
               regexp_replace(trim(city), '\s+', ' ', 'g') AS cs,
               regexp_replace(trim(district), '\s+', ' ', 'g') AS ds,
               coalesce(lumio_place_key(city), '') AS ck,
               lumio_place_key(district) AS dk
        FROM (SELECT DISTINCT city, district FROM spelled) d
    ),
    cust AS (
        SELECT s.olt_id, s.pon_id, p.cs, p.ds, p.ck, p.dk
        FROM spelled s
        JOIN spelling p ON p.district = s.district AND p.city = s.city
        WHERE NOT lumio_place_junk(p.dk)
    ),
    -- nome de cada lugar: a grafia mais usada, preferindo a que não é toda em maiúsculas
    dname AS (
        SELECT DISTINCT ON (ck, dk) ck, dk, CASE WHEN ds = upper(ds) THEN initcap(ds) ELSE ds END AS name
        FROM (SELECT ck, dk, ds, count(*) AS n FROM cust GROUP BY 1, 2, 3) s
        ORDER BY ck, dk, (ds <> upper(ds)) DESC, n DESC, ds
    ),
    cname AS (
        SELECT DISTINCT ON (ck) ck, CASE WHEN cs = upper(cs) THEN initcap(cs) ELSE cs END AS name
        FROM (SELECT ck, cs, count(*) AS n FROM cust WHERE ck <> '' GROUP BY 1, 2) s
        ORDER BY ck, (cs <> upper(cs)) DESC, n DESC, cs
    ),
    area AS (
        SELECT a.ck, a.dk, cn.name AS city, dn.name AS district,
               (row_number() OVER (ORDER BY cn.name NULLS LAST, dn.name) - 1)::int AS id
        FROM (SELECT ck, dk FROM cust GROUP BY ck, dk HAVING count(*) >= 3) a
        JOIN dname dn ON dn.ck = a.ck AND dn.dk = a.dk
        LEFT JOIN cname cn ON cn.ck = a.ck
    ),
    reach AS (
        SELECT DISTINCT c.olt_id, c.pon_id, a.id
        FROM cust c JOIN area a ON a.ck = c.ck AND a.dk = c.dk
    ),
    ev AS (
        SELECT a.kind, a.created_at, a.cleared_at, a.status <> 'cleared' AS open,
               coalesce(a.first_assigned_at, a.acknowledged_at) AS ack_at,
               (SELECT coalesce(jsonb_agg(DISTINCT r.id ORDER BY r.id), '[]'::jsonb)
                FROM reach r WHERE r.olt_id = a.olt_id AND (a.pon_id IS NULL OR r.pon_id = a.pon_id)) AS places
        FROM t JOIN alarms a ON a.tenant_id = t.id
        WHERE a.parent_id IS NULL AND a.maintenance_id IS NULL AND NOT a.baseline
          AND a.kind IN ('pon_fiber_cut', 'olt_unreachable')
          AND (   (a.status <> 'cleared' AND a.created_at <= now() - interval '5 minutes')
               OR (a.status = 'cleared' AND a.cleared_at > now() - interval '30 days'
                   AND a.cleared_at - a.created_at >= interval '5 minutes'))
    )
    SELECT jsonb_build_object(
        'name', t.name,
        'updated_at', now(),
        'monitored_since', (SELECT min(o.created_at) FROM olts o WHERE o.tenant_id = t.id),
        'areas', (SELECT coalesce(jsonb_agg(jsonb_build_object('id', id, 'city', city, 'district', district)
                                  ORDER BY id), '[]'::jsonb) FROM area),
        'incidents', (SELECT coalesce(jsonb_agg(jsonb_build_object(
                          'kind', kind, 'since', created_at, 'ack_at', ack_at, 'places', places)
                          ORDER BY created_at), '[]'::jsonb)
                      FROM ev WHERE open),
        'history', (SELECT coalesce(jsonb_agg(jsonb_build_object(
                        'kind', kind, 'since', created_at, 'until', cleared_at, 'places', places)
                        ORDER BY created_at DESC), '[]'::jsonb)
                    FROM ev WHERE NOT open),
        'maintenance', (
            SELECT coalesce(jsonb_agg(jsonb_build_object(
                       'starts_at', m.starts_at, 'ends_at', m.ends_at, 'in_progress', m.starts_at <= now(),
                       'places', (SELECT coalesce(jsonb_agg(DISTINCT r.id ORDER BY r.id), '[]'::jsonb)
                                  FROM reach r WHERE r.olt_id = m.olt_id AND (m.pon_id IS NULL OR r.pon_id = m.pon_id)))
                   ORDER BY m.starts_at), '[]'::jsonb)
            FROM maintenance_windows m
            WHERE m.tenant_id = t.id AND m.cancelled_at IS NULL AND m.ends_at > now()
              AND m.starts_at < now() + interval '7 days')
    )
    FROM t
$$;

-- a versão anterior juntava os bairros por OLT/PON; agora isso é o "reach" acima
DROP FUNCTION lumio_status_districts(uuid, uuid, uuid);

REVOKE ALL ON FUNCTION lumio_public_status(text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION lumio_public_status(text) TO lumio_app;
