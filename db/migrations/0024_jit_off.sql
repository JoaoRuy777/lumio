-- JIT do Postgres desligado neste banco.
--
-- As consultas do painel (mapa, CTOs, clientes) são curtas e muitas; o JIT compila cada
-- uma antes de rodar e, com a base da Way (77 mil clientes, 27 mil CTOs), gastava 0,7 s
-- só compilando a ocupação das CTOs (1,0 s com JIT, 0,35 s sem). Vale para conexões novas.
DO $$
BEGIN
    EXECUTE format('ALTER DATABASE %I SET jit = off', current_database());
EXCEPTION WHEN insufficient_privilege THEN
    RAISE NOTICE 'sem permissão para ALTER DATABASE: JIT continua como está';
END
$$;
