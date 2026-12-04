from lumio_sim.model import Network

from tests.conftest import small_config


def net():
    return Network.from_config(small_config([16101]))


def test_mesma_seed_gera_mesma_rede():
    a, b = net(), net()
    serials = lambda n: [u.serial for p in n.olt("olt-1").pons.values() for u in p.onus.values()]
    assert serials(a) == serials(b)
    assert len(serials(a)) == 16


def test_sinal_inicial_dentro_da_faixa_normal():
    for p in net().olt("olt-1").pons.values():
        for u in p.onus.values():
            assert -25 < u.rx < -8


def test_rompimento_de_fibra_derruba_a_porta_inteira():
    n = net()
    events = n.run("fiber_cut", olt="olt-1", pon="0/1/0")
    assert len(events) == 8
    assert all(not u.online for u in n.olt("olt-1").pon("0/1/0").onus.values())
    assert all(u.online for u in n.olt("olt-1").pon("0/1/1").onus.values())


def test_degradacao_cruza_as_faixas_e_gera_evento():
    n = net()
    n.run("degrade", olt="olt-1", pon="0/1/1", onu=3, rate_db_per_min=1.0, target_dbm=-30)
    events = []
    for _ in range(20):
        events += n.tick(minutes=1)
    onu = n.olt("olt-1").onu("0/1/1", 3)
    assert onu.rx < -28
    assert [e.kind for e in events] == ["onu_rx_low"]


def test_reset_volta_tudo_ao_normal():
    n = net()
    n.run("fiber_cut", olt="olt-1", pon="0/1/0")
    n.run("olt_down", olt="olt-1")
    n.run("reset")
    o = n.olt("olt-1")
    assert o.reachable
    assert all(u.online for p in o.pons.values() for u in p.onus.values())


def test_flap_onus_caem_e_voltam_sozinhas_com_a_causa():
    net = Network.from_config(small_config([16100, 16101]))
    olt = next(iter(net.olts))
    first = net.run("flap", olt=olt, pon="0/1/0", onus=[1, 2], cause="losi", cycles=2,
                    down_min=0.5, up_min=1.0, stagger_min=0.25)
    assert [(e.kind, e.onu, e.detail.get("cause")) for e in first] == [("onu_offline", 1, "losi")]
    kinds = []
    for _ in range(30):                                   # 30 x 0,25 min = 7,5 min
        kinds += [(e.kind, e.onu) for e in net.tick(0.25)]
    assert kinds.count(("onu_offline", 1)) == 1 and kinds.count(("onu_offline", 2)) == 2   # 1 já caiu antes
    assert kinds.count(("onu_online", 1)) == 2 and kinds.count(("onu_online", 2)) == 2
    onus = net.olt(olt).pon("0/1/0").onus
    assert onus[1].online and onus[2].online and not onus[1].flap_active
    assert onus[1].last_down_cause == "losi"

    # normalizar interrompe quem ainda está piscando
    net.run("flap", olt=olt, pon="0/1/0", onus=[3], cycles=5)
    net.run("reset")
    assert all(not e.kind == "onu_offline" for _ in range(20) for e in net.tick(0.5))
