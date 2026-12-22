"""Driver Fiberhome contra o simulador respondendo como AN5516."""

import pytest

from lumio_collector.poller import probe
from lumio_collector.snmp import Target
from lumio_collector.vendors.fiberhome import _power, _serial, down_cause, onu_index, split_index
from tests.conftest import Lab


def test_indice_da_onu_ida_e_volta():
    for slot in (1, 2, 11, 16):
        for pon in range(1, 17):
            for onu in (1, 64, 128):
                assert split_index(onu_index(f"{slot}/{pon}", onu)) == (f"{slot}/{pon}", onu)


def test_valores_crus():
    assert _power(-2137) == -21.37
    assert _power(-8000) is None
    assert _serial(b"FHTT1A2B3C4D") == "FHTT1A2B3C4D"
    assert _serial(b"FHTT" + bytes.fromhex("1A2B3C4D")) == "FHTT1A2B3C4D"
    assert down_cause(2) == "dying_gasp" and down_cause(0) is None and down_cause(99) == "codigo_99"
    assert down_cause(b"V5R024C10S104") is None          # texto (versão da ONU) não derruba a coleta


@pytest.fixture
async def mixed():
    lab = Lab(vendors=["fiberhome", "huawei"])
    await lab.start()
    yield lab
    lab.close()


async def test_identifica_e_le_a_fiberhome(mixed):
    olt = mixed.network.olt("olt-1")
    info = await probe(mixed.client, Target("127.0.0.1", olt.port))
    assert info["vendor"] == "fiberhome" and info["model"] == "AN5516-06"
    assert info["pon_ports"] == ["1/1", "1/2"] and info["onus"] == 16

    w = mixed.workers[0]
    await w.run_once(w.collect_status)
    await w.run_once(w.collect_optical)
    status = mixed.sink.of("onu_status", olt="olt-1")[0]["onus"]
    optical = mixed.sink.of("onu_optical", olt="olt-1")[0]["onus"]
    real = {(p.name, u.onu_id): u for p in olt.pons.values() for u in p.onus.values()}
    assert {(s["pon"], s["onu"]) for s in status} == set(real)
    assert all(s["serial"].startswith("FHTT") for s in status)
    for r in optical:
        assert r["rx_dbm"] == pytest.approx(real[(r["pon"], r["onu"])].rx, abs=0.01)
    # CPU em centésimos de % (como a AN5516 real); temperatura não existe nessa MIB
    health = mixed.sink.of("olt_health", olt="olt-1")[0]
    assert health["cpu"] == pytest.approx(olt.cpu, abs=0.01) and health["temperature"] is None
    # a outra OLT do mesmo laboratório continua Huawei
    other = await probe(mixed.client, Target("127.0.0.1", mixed.network.olt("olt-2").port))
    assert other["vendor"] == "huawei"


async def test_rompimento_chega_por_trap(mixed):
    await mixed.scenario("fiber_cut", olt="olt-1", pon="1/2")
    assert await mixed.wait_for(lambda: len(mixed.sink.of("event", kind="onu_offline", olt="olt-1")) == 8)
    events = mixed.sink.of("event", kind="onu_offline", olt="olt-1")
    assert {e["pon"] for e in events} == {"1/2"}
    assert {e["onu"] for e in events} == set(range(1, 9))
    assert all(e["serial"].startswith("FHTT") and e["source"] == "trap" for e in events)


async def test_sinal_de_uma_onu_so(mixed):
    w = next(w for w in mixed.workers if w.cfg.name == "olt-1")
    await w.run_once(w.collect_optical)
    known = mixed.sink.of("onu_optical", olt="olt-1")[0]["onus"][0]
    s = await w.driver.onu_signal(w.client, w.cfg.target, known["pon"], known["onu"])
    assert s.online and s.serial and abs(s.rx_dbm - known["rx_dbm"]) < 1
    assert await w.driver.onu_signal(w.client, w.cfg.target, known["pon"], 127) is None
