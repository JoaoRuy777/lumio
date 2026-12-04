"""ONU instável e PON instável: quedas que voltam sozinhas, com a causa informada pela OLT."""

import json
from datetime import datetime, timedelta, timezone

from lumio_worker import rules

from .conftest import needs_db, rec
from .test_processor import alarms, onus

pytestmark = needs_db

T0 = datetime(2026, 12, 4, 12, 0, tzinfo=timezone.utc)


async def flap(processor, onu, at, cause="losi", pon="0/1/0", back_after=timedelta(seconds=40)):
    """A ONU cai (trap com a causa) e volta depois de alguns segundos."""
    await processor.handle(rec("event", ts=at, kind="onu_offline", source="trap", pon=pon, onu=onu, cause=cause))
    await processor.handle(rec("event", ts=at + back_after, kind="onu_online", source="trap", pon=pon, onu=onu))


async def test_onu_que_cai_e_volta_tres_vezes_vira_onu_instavel(processor, pool):
    await processor.handle(rec("onu_status", ts=T0, onus=onus()))
    await flap(processor, 2, T0 + timedelta(minutes=10), cause="dying_gasp")
    await flap(processor, 2, T0 + timedelta(hours=3), cause="dying_gasp")
    assert await alarms(pool, kind="onu_flapping") == []
    await flap(processor, 2, T0 + timedelta(hours=8), cause="dying_gasp")

    [a] = await alarms(pool, kind="onu_flapping")
    assert (a["severity"], a["status"]) == ("warning", "active")
    details = a["details"] if isinstance(a["details"], dict) else json.loads(a["details"])
    assert details["drops_24h"] == 3 and details["causes"] == {"dying_gasp": 3}
    assert "falta de energia" in details["diagnosis"]
    # a causa fica em cada queda
    assert await pool.fetchval(
        "SELECT array_agg(DISTINCT details->>'cause') FROM alarms WHERE kind = 'onu_offline'") == ["dying_gasp"]

    # uma queda que já tinha mais de 24 h não conta: ninguém fica "instável" para sempre
    await pool.execute("DELETE FROM alarms WHERE kind = 'onu_flapping'")
    await flap(processor, 2, T0 + timedelta(hours=34))       # sobram 2 quedas na janela (8 h e 34 h)
    assert await alarms(pool, kind="onu_flapping") == []


async def test_varias_onus_piscando_na_mesma_pon_vira_pon_instavel_e_encerra_na_calma(processor, pool):
    await processor.handle(rec("onu_status", ts=T0, onus=onus()))
    t = T0 + timedelta(minutes=1)
    for onu in (1, 4, 6):
        await flap(processor, onu, t)
        t += timedelta(minutes=5)
    assert await alarms(pool, kind="pon_unstable") == []        # 3 ONUs, mas só 3 quedas
    await flap(processor, 4, t)

    [a] = await alarms(pool, kind="pon_unstable")
    assert (a["severity"], a["onu_id"]) == ("major", None) and a["pon_id"] is not None
    details = a["details"] if isinstance(a["details"], dict) else json.loads(a["details"])
    assert (details["onus"], details["drops_1h"]) == (3, 4)
    assert "rogue" in details["diagnosis"]

    # 30 min sem queda: ainda aberto; passou de 1 h de calma: a leitura seguinte encerra
    await processor.handle(rec("onu_status", ts=t + timedelta(minutes=30), onus=onus()))
    assert (await alarms(pool, kind="pon_unstable"))[0]["status"] == "active"
    await processor.handle(rec("onu_status", ts=t + timedelta(minutes=70), onus=onus()))
    assert (await alarms(pool, kind="pon_unstable"))[0]["status"] == "cleared"


async def test_rompimento_reinicio_e_manutencao_nao_sao_instabilidade(processor, pool):
    await processor.handle(rec("onu_status", ts=T0, onus=onus("0/1/0") + onus("0/1/1")))
    # rompimento da 0/1/1 duas vezes: as ONUs caem e voltam, mas é rompimento, não instabilidade
    for k in range(2):
        at = T0 + timedelta(minutes=10 + 20 * k)
        for i in range(8):
            await processor.handle(rec("event", ts=at, kind="onu_offline", source="trap", pon="0/1/1", onu=i, cause="los"))
        for i in range(8):
            await processor.handle(rec("event", ts=at + timedelta(minutes=5), kind="onu_online", source="trap",
                                       pon="0/1/1", onu=i))
    assert len(await alarms(pool, kind="pon_fiber_cut")) == 2
    assert await alarms(pool, kind="pon_unstable") == [] and await alarms(pool, kind="onu_flapping") == []

    # quedas na manutenção também não contam
    pon = await pool.fetchrow("SELECT id, tenant_id, olt_id FROM pon_ports WHERE name = '0/1/0'")
    await pool.execute(
        "INSERT INTO maintenance_windows (tenant_id, olt_id, pon_id, reason, starts_at, ends_at) "
        "VALUES ($1, $2, $3, 'troca de splitter', $4, $5)",
        pon["tenant_id"], pon["olt_id"], pon["id"], T0, T0 + timedelta(hours=4))
    for k in range(4):
        await flap(processor, 3, T0 + timedelta(minutes=60 + 10 * k))
    assert await alarms(pool, kind="onu_flapping") == []


def test_diagnostico_pela_causa():
    assert "energia" in rules.diagnose(["dying_gasp", "dying_gasp", None])
    assert "rogue" in rules.diagnose(["losi", "lofi", "losi"], onus=3)
    assert "drop" in rules.diagnose(["losi", "losi"], onus=1)
    assert "fibra" in rules.diagnose(["los", "los", "losi"])
    assert "variadas" in rules.diagnose(["los", "dying_gasp", "reset", "losi"])
    assert "não informou" in rules.diagnose([None, None])
    assert rules.is_pon_unstable(3, 4) and not rules.is_pon_unstable(2, 10) and not rules.is_pon_unstable(3, 3)
