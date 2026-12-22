"""Regras de alarme aplicadas pelo worker, gravando num Postgres de verdade."""

from datetime import datetime, timedelta, timezone

import pytest

from .conftest import needs_db, rec

pytestmark = needs_db


def onus(pon="0/1/0", n=8, online=True):
    return [{"pon": pon, "onu": i, "serial": f"HWTC{pon[-1]}{i:07X}", "online": online} for i in range(n)]


async def alarms(pool, **where):
    sql = "SELECT * FROM alarms"
    if where:
        sql += " WHERE " + " AND ".join(f"{k} = ${i}" for i, k in enumerate(where, 1))
    return await pool.fetch(sql + " ORDER BY created_at", *where.values())


async def test_onu_offline_por_trap_abre_deduplica_e_encerra(processor, pool):
    await processor.handle(rec("onu_status", onus=onus()))
    trap = dict(kind="onu_offline", source="trap", pon="0/1/0", onu=3, serial="HWTC00003")
    await processor.handle(rec("event", **trap))
    await processor.handle(rec("event", **trap))           # trap repetida

    [a] = await alarms(pool, kind="onu_offline")
    assert (a["status"], a["severity"], a["source"], a["occurrences"]) == ("active", "minor", "trap", 2)
    assert a["onu_id"] is not None and a["latency_ms"] is not None and a["latency_ms"] >= 0

    await processor.handle(rec("event", kind="onu_online", source="trap", pon="0/1/0", onu=3))
    [a] = await alarms(pool, kind="onu_offline")
    assert a["status"] == "cleared" and a["cleared_at"] is not None


async def test_onu_offline_detectada_so_pelo_polling(processor, pool):
    await processor.handle(rec("onu_status", onus=onus()))
    estado = onus()
    estado[5]["online"] = False
    await processor.handle(rec("onu_status", onus=estado))
    [a] = await alarms(pool, kind="onu_offline")
    assert a["source"] == "poll"
    # leituras seguintes iguais não geram alarme novo nem ocorrência
    await processor.handle(rec("onu_status", onus=estado))
    [a] = await alarms(pool, kind="onu_offline")
    assert a["occurrences"] == 1


async def test_rompimento_de_fibra_agrupa_as_onus(processor, pool):
    await processor.handle(rec("onu_status", onus=onus("0/1/0") + onus("0/1/1")))
    for i in range(8):
        await processor.handle(rec("event", kind="onu_offline", source="trap", pon="0/1/1", onu=i))

    [cut] = await alarms(pool, kind="pon_fiber_cut")
    assert cut["severity"] == "critical" and cut["status"] == "active"
    filhos = await alarms(pool, kind="onu_offline")
    assert len(filhos) == 8
    assert all(f["parent_id"] == cut["id"] for f in filhos)

    # metade volta: o rompimento é encerrado; as ONUs que faltam seguem com alarme
    for i in range(4):
        await processor.handle(rec("event", kind="onu_online", source="trap", pon="0/1/1", onu=i))
    [cut] = await alarms(pool, kind="pon_fiber_cut")
    assert cut["status"] == "cleared"
    ativos = [f for f in await alarms(pool, kind="onu_offline") if f["status"] == "active"]
    assert len(ativos) == 4


async def test_onus_caindo_uma_a_uma_nao_e_rompimento(processor, pool):
    await processor.handle(rec("onu_status", onus=onus(n=4)))
    t = datetime.now(timezone.utc)
    for i in range(4):
        await processor.handle(rec("event", ts=t + timedelta(minutes=i), kind="onu_offline", source="trap",
                                   pon="0/1/0", onu=i))
    assert await alarms(pool, kind="pon_fiber_cut") == []
    assert len(await alarms(pool, kind="onu_offline")) == 4


async def test_sinal_baixo_com_histerese_e_leituras_guardadas(processor, pool):
    def optical(rx):
        return rec("onu_optical", onus=[{"pon": "0/1/0", "onu": 2, "rx_dbm": rx, "tx_dbm": 2.2},
                                        {"pon": "0/1/0", "onu": 3, "rx_dbm": None, "tx_dbm": None}])

    await processor.handle(optical(-27.6))
    [a] = await alarms(pool, kind="onu_rx_low")
    assert a["status"] == "active" and a["details"] == '{"rx_dbm": -27.6}'
    await processor.handle(optical(-26.5))                 # dentro da histerese: continua aberto
    assert (await alarms(pool, kind="onu_rx_low"))[0]["status"] == "active"
    await processor.handle(optical(-26.0))
    assert (await alarms(pool, kind="onu_rx_low"))[0]["status"] == "cleared"

    assert await pool.fetchval("SELECT count(*) FROM optical_readings") == 3   # ONU offline não grava
    assert await pool.fetchval("SELECT rx_dbm FROM onus WHERE onu_index = 2") == pytest.approx(-26.0)


async def test_trap_de_sinal_baixo_abre_alarme(processor, pool):
    await processor.handle(rec("event", kind="onu_rx_low", source="trap", pon="0/1/0", onu=2, rx_dbm=-27.4))
    [a] = await alarms(pool, kind="onu_rx_low")
    assert a["source"] == "trap"


async def test_olt_inacessivel_e_volta(processor, pool):
    await processor.handle(rec("event", kind="olt_unreachable", source="poll", error="timeout"))
    [a] = await alarms(pool, kind="olt_unreachable")
    assert a["severity"] == "critical"
    assert await pool.fetchval("SELECT reachable FROM olts") is False
    await processor.handle(rec("event", kind="olt_reachable", source="poll"))
    assert (await alarms(pool, kind="olt_unreachable"))[0]["status"] == "cleared"
    assert await pool.fetchval("SELECT reachable FROM olts") is True


async def test_cpu_alta_por_trap_e_por_polling(processor, pool):
    def health(cpu):
        return rec("olt_health", cpu=cpu, temperature=42.0, uptime_s=100.0)

    await processor.handle(rec("event", kind="olt_cpu_high", source="trap", cpu=93.0))
    await processor.handle(health(91))
    [a] = await alarms(pool, kind="olt_cpu_high")
    assert (a["severity"], a["occurrences"]) == ("major", 2)
    await processor.handle(health(82))                     # histerese
    assert (await alarms(pool, kind="olt_cpu_high"))[0]["status"] == "active"
    await processor.handle(health(30))
    assert (await alarms(pool, kind="olt_cpu_high"))[0]["status"] == "cleared"
    assert await pool.fetchval("SELECT count(*) FROM olt_health_readings") == 3


async def test_alarme_reaberto_depois_de_encerrado_e_um_novo(processor, pool):
    off = dict(kind="onu_offline", source="trap", pon="0/1/0", onu=1)
    on = dict(kind="onu_online", source="trap", pon="0/1/0", onu=1)
    for ev in (off, on, off):
        await processor.handle(rec("event", **ev))
    rows = await alarms(pool, kind="onu_offline")
    assert [r["status"] for r in rows] == ["cleared", "active"]


async def test_rls_isola_os_tenants(processor, pool):
    """Prévia da sprint 3: o papel da API só enxerga o próprio tenant."""
    await processor.handle(rec("event", kind="olt_unreachable", source="poll"))
    outro = await pool.fetchval("INSERT INTO tenants (name, slug) VALUES ('outro', 'outro') RETURNING id")
    async with pool.acquire() as conn, conn.transaction():
        await conn.execute("SET LOCAL ROLE lumio_app")
        await conn.execute("SELECT set_config('app.tenant_id', $1, true)", str(outro))
        assert await conn.fetchval("SELECT count(*) FROM alarms") == 0
        assert await conn.fetchval("SELECT count(*) FROM olts") == 0
        await conn.execute("SELECT set_config('app.tenant_id', $1, true)", str(processor.tenant_id))
        assert await conn.fetchval("SELECT count(*) FROM alarms") == 1


async def test_rompimento_detectado_so_pelo_polling(processor, pool):
    """Sprint 6 (UPDATE em lote): as 8 ONUs caem no mesmo registro de estado."""
    await processor.handle(rec("onu_status", onus=onus("0/1/0") + onus("0/1/1")))
    estado = onus("0/1/0") + onus("0/1/1", online=False)
    await processor.handle(rec("onu_status", onus=estado))
    [cut] = await alarms(pool, kind="pon_fiber_cut")
    assert cut["source"] == "poll"
    filhos = await alarms(pool, kind="onu_offline")
    assert len(filhos) == 8 and all(f["parent_id"] == cut["id"] for f in filhos)
    # mesmo registro de novo: nada muda (sem transição)
    await processor.handle(rec("onu_status", onus=estado))
    assert len(await alarms(pool)) == 9
    assert await pool.fetchval("SELECT count(DISTINCT serial) FROM onus") == 16


async def test_varios_sinais_normalizam_na_mesma_leitura(processor, pool):
    def optical(rx):
        return rec("onu_optical", onus=[{"pon": "0/1/0", "onu": i, "rx_dbm": rx, "tx_dbm": 2.2} for i in range(5)])

    await processor.handle(optical(-28.0))
    assert len(await alarms(pool, kind="onu_rx_low", status="active")) == 5
    await processor.handle(optical(-22.0))
    assert len(await alarms(pool, kind="onu_rx_low", status="cleared")) == 5
    assert await pool.fetchval("SELECT count(*) FROM optical_readings") == 10
    assert await pool.fetchval("SELECT count(*) FROM onus WHERE rx_dbm = -22.0") == 5


async def test_leitura_de_olt_excluida_e_descartada(processor, pool):
    """OLT excluída com leituras ainda na fila: descarta, sem erro (nem dead letter)."""
    await processor.handle(rec("olt_health", cpu=20, temperature=40.0, uptime_s=1.0))
    olt_id = await pool.fetchval("SELECT id FROM olts")

    def by_id():
        return {**rec("olt_health", cpu=21, temperature=40.0, uptime_s=2.0), "olt_id": str(olt_id)}

    await processor.handle(by_id())                       # põe o tenant da OLT no cache
    await pool.execute("DELETE FROM olts WHERE id = $1", olt_id)
    await processor.handle(by_id())                       # cache velho: FK falha e é descartado
    await processor.handle(by_id())                       # cache limpo: ignorado direto
    assert await pool.fetchval("SELECT count(*) FROM olt_health_readings") == 0


async def test_retencao_apaga_so_leituras_antigas(processor, pool):
    from lumio_worker.__main__ import prune_readings

    await processor.handle(rec("onu_status", onus=onus(n=1)))
    await processor.handle(rec("onu_optical", onus=[{"pon": "0/1/0", "onu": 0, "rx_dbm": -20.0, "tx_dbm": 2.0}]))
    await processor.handle(rec("olt_health", cpu=10, temperature=40, uptime_s=100))
    # envelhece metade das leituras
    for table in ("optical_readings", "olt_health_readings"):
        await pool.execute(f"INSERT INTO {table} SELECT * FROM {table}")
        await pool.execute(f"UPDATE {table} SET ts = now() - interval '40 days' WHERE ctid IN (SELECT ctid FROM {table} LIMIT 1)")

    assert await prune_readings(pool, 31) == {"optical_readings": 1, "olt_health_readings": 1}
    assert await pool.fetchval("SELECT count(*) FROM optical_readings") == 1
    assert await pool.fetchval("SELECT min(ts) > now() - interval '1 day' FROM optical_readings")
    assert await prune_readings(pool, 31) == {"optical_readings": 0, "olt_health_readings": 0}


async def test_onu_ja_offline_na_primeira_leitura_e_baseline(processor, pool):
    """ONU que a Lumio já encontra offline não é queda: o alarme sai marcado como baseline.
    Se volta e cai de novo, aí é queda de verdade."""
    estado = onus() + onus("0/1/1", online=False)            # PON 0/1/1 inteira já fora no cadastro
    estado[2]["online"] = False
    await processor.handle(rec("onu_status", onus=estado))
    offline = await alarms(pool, kind="onu_offline")
    assert len(offline) == 9 and all(a["baseline"] for a in offline)
    [cut] = await alarms(pool, kind="pon_fiber_cut")
    assert cut["baseline"]

    estado[2]["online"] = True
    await processor.handle(rec("onu_status", onus=estado))
    estado[2]["online"] = False
    await processor.handle(rec("onu_status", onus=estado))
    onu2 = await pool.fetchval("SELECT n.id FROM onus n JOIN pon_ports p ON p.id = n.pon_id "
                               "WHERE p.name = '0/1/0' AND n.onu_index = 2")
    historico = await alarms(pool, kind="onu_offline", onu_id=onu2)
    assert [(a["status"], a["baseline"]) for a in historico] == [("cleared", True), ("active", False)]


async def test_leitura_que_comecou_antes_da_trap_nao_desfaz_o_rompimento(processor, pool):
    """Corrida real: a coleta de status começa, a fibra rompe (traps), e a coleta termina
    entregando a foto de antes. As ONUs não podem "voltar" nem o rompimento sumir."""
    t0 = datetime.now(timezone.utc)
    await processor.handle(rec("onu_status", ts=t0, onus=onus("0/1/0") + onus("0/1/1")))
    inicio_da_leitura = t0 + timedelta(seconds=1)
    for i in range(8):                                     # rompimento durante a leitura
        await processor.handle(rec("event", ts=t0 + timedelta(seconds=2), kind="onu_offline", source="trap",
                                   pon="0/1/1", onu=i))
    [cut] = await alarms(pool, kind="pon_fiber_cut")
    # chega a leitura que começou antes das traps: ainda mostra todo mundo online
    await processor.handle(rec("onu_status", ts=t0 + timedelta(seconds=3),
                               started_at=inicio_da_leitura.isoformat(timespec="milliseconds"),
                               onus=onus("0/1/0") + onus("0/1/1")))
    [cut] = await alarms(pool, kind="pon_fiber_cut")
    assert cut["status"] == "active"
    assert all(a["status"] == "active" for a in await alarms(pool, kind="onu_offline"))
    assert await pool.fetchval("SELECT count(*) FROM onus WHERE online IS FALSE") == 8

    # leitura que começou depois das traps vale: as ONUs voltaram de verdade
    await processor.handle(rec("onu_status", ts=t0 + timedelta(seconds=6),
                               started_at=(t0 + timedelta(seconds=5)).isoformat(timespec="milliseconds"),
                               onus=onus("0/1/0") + onus("0/1/1")))
    [cut] = await alarms(pool, kind="pon_fiber_cut")
    assert cut["status"] == "cleared"
    assert await pool.fetchval("SELECT count(*) FROM onus WHERE online IS FALSE") == 0
