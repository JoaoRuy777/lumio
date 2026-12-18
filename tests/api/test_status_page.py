"""Página pública de status: só cidade e bairro, nada de dado de cliente, e desligada até o admin ligar."""

from datetime import datetime, timedelta, timezone

import pytest

from .conftest import needs_db, signup

pytestmark = needs_db


# PON A: Centro de Marília (escrito de dois jeitos) e Vila Nova; PON B: Jardim, o Centro
# de Garça, um bairro "Não informado" e um bairro com só 2 clientes (grafia isolada).
CLIENTES = {
    "0/1/0": [("Ana Souza", "Marília", "Centro"), ("Alice Melo", "MARILIA/SP", "CENTRO"), ("Aldo Reis", "Marília", "Centro"),
              ("Bruno Lima", "Marília", "Vila Nova"), ("Bia Costa", "Marília", "Vila Nova"), ("Beto Dias", "Marília", "vila  nova ")],
    "0/1/1": [("Carla Dias", "Marília", "Jardim"), ("Caio Lopes", "Marília", "Jardim"), ("Cris Nunes", "Marília", "Jardim"),
              ("Gil Prado", "Garça", "Centro"), ("Gabi Sá", "Garça", "Centro"), ("Gui Paz", "Garça", "Centro"),
              ("Nina Paes", "Marília", "Não informado"), ("Noel Paes", "Marília", "Não informado"), ("Nara Paes", "Marília", "-"),
              ("Davi Rocha", "Marília", "Jardm"), ("Dora Rocha", "Marília", "Jardm"), ("Eva Lins", "Marília", "")],
}


@pytest.fixture
async def rede(client, pool):
    h = await signup(client, company="Fibra Sul", email="admin@fibrasul.com.br")
    tid = await pool.fetchval("SELECT id FROM tenants")
    olt = await pool.fetchval("INSERT INTO olts (tenant_id, name, host) VALUES ($1, 'HW-CENTRO-01', '10.0.0.1') RETURNING id", tid)
    pons = {}
    for name, clientes in CLIENTES.items():
        pons[name] = await pool.fetchval(
            "INSERT INTO pon_ports (tenant_id, olt_id, name) VALUES ($1, $2, $3) RETURNING id", tid, olt, name)
        for i, (cliente, cidade, bairro) in enumerate(clientes):
            serial = f"HWTC{name[-1]}{i:07d}"
            await pool.execute("INSERT INTO onus (tenant_id, olt_id, pon_id, onu_index, serial, online) "
                               "VALUES ($1, $2, $3, $4, $5, false)", tid, olt, pons[name], i, serial)
            await pool.execute("INSERT INTO customers (tenant_id, onu_serial, name, phone, city, district) "
                               "VALUES ($1, $2, $3, '14 99999-0000', $4, $5)", tid, serial, cliente, cidade, bairro)

    async def alarm(kind, pon=None, start=None, end=None, baseline=False, ack=None):
        start = start or datetime.now(timezone.utc) - timedelta(minutes=20)
        await pool.execute(
            "INSERT INTO alarms (tenant_id, olt_id, pon_id, kind, severity, dedup_key, source, status, "
            "event_ts, first_seen_at, last_seen_at, cleared_at, created_at, baseline, acknowledged_at) "
            "VALUES ($1, $2, $3, $4, 'critical', gen_random_uuid()::text, 'trap', $5, $6, $6, $6, $7, $6, $8, $9)",
            tid, olt, pon and pons[pon], kind, "cleared" if end else "active", start, end, baseline, ack)

    return {"h": h, "tid": tid, "olt": olt, "pons": pons, "alarm": alarm}


async def ligar(client, h, slug="fibrasul", enabled=True):
    return await client.put("/api/status-page", headers=h, json={"enabled": enabled, "slug": slug})


def lugares(body, ids):
    by_id = {a["id"]: f"{a['district']} ({a['city']})" for a in body["areas"]}
    return [by_id[i] for i in ids]


async def test_comeca_desligada_e_responde_404_igual_a_inexistente(client, rede):
    cfg = (await client.get("/api/status-page", headers=rede["h"])).json()
    assert cfg["enabled"] is False and cfg["slug"].startswith("fibra-sul-")
    desligada = await client.get(f"/api/public/status/{cfg['slug']}")
    inexistente = await client.get("/api/public/status/nao-existe")
    assert desligada.status_code == inexistente.status_code == 404
    assert desligada.json() == inexistente.json()


async def test_rede_normal(client, rede):
    assert (await ligar(client, rede["h"])).json() == {"enabled": True, "slug": "fibrasul"}
    r = await client.get("/api/public/status/fibrasul")        # sem login
    assert r.status_code == 200
    assert r.headers["cache-control"] == "public, max-age=30, s-maxage=30"
    body = r.json()
    assert body["name"] == "Fibra Sul"
    assert body["monitored_since"] is not None
    assert body["incidents"] == body["maintenance"] == body["history"] == []


async def test_lugares_juntam_grafias_tem_cidade_e_ignoram_lixo(client, rede):
    await ligar(client, rede["h"])
    body = (await client.get("/api/public/status/fibrasul")).json()
    # "CENTRO"/"MARILIA/SP" e "vila  nova " entram no mesmo lugar, escrito do jeito mais comum;
    # o Centro de Garça é outro lugar; "Não informado", "-", vazio e "Jardm" (2 clientes) ficam de fora
    assert [(a["city"], a["district"]) for a in body["areas"]] == [
        ("Garça", "Centro"), ("Marília", "Centro"), ("Marília", "Jardim"), ("Marília", "Vila Nova")]
    assert [a["id"] for a in body["areas"]] == [0, 1, 2, 3]


async def test_rompimento_mostra_so_os_lugares(client, rede, pool):
    await ligar(client, rede["h"])
    agora = datetime.now(timezone.utc)
    await rede["alarm"]("pon_fiber_cut", pon="0/1/0", ack=agora - timedelta(minutes=10))
    await rede["alarm"]("onu_offline", pon="0/1/1")              # ONU sozinha: assunto interno, não aparece
    ontem = agora - timedelta(days=1)
    await rede["alarm"]("olt_unreachable", start=ontem, end=ontem + timedelta(minutes=12))
    r = await client.get("/api/public/status/FibraSul")
    body = r.json()
    [inc] = body["incidents"]
    assert inc["kind"] == "pon_fiber_cut" and inc["ack_at"] is not None
    assert lugares(body, inc["places"]) == ["Centro (Marília)", "Vila Nova (Marília)"]
    [hist] = body["history"]
    assert hist["kind"] == "olt_unreachable" and hist["until"] is not None
    assert lugares(body, hist["places"]) == ["Centro (Garça)", "Centro (Marília)", "Jardim (Marília)", "Vila Nova (Marília)"]
    # nada de dado de cliente nem da rede interna
    for segredo in ("Ana", "Bruno", "Carla", "Davi", "Jardm", "99999", "HW-CENTRO", "10.0.0.1", "0/1/0", "HWTC", "informado"):
        assert segredo not in r.text


async def test_oscilacao_linha_de_base_e_queda_recem_aberta_nao_aparecem(client, rede):
    await ligar(client, rede["h"])
    agora = datetime.now(timezone.utc)
    await rede["alarm"]("pon_fiber_cut", pon="0/1/0", start=agora - timedelta(minutes=2))       # pode ser oscilação
    await rede["alarm"]("pon_fiber_cut", pon="0/1/1", start=agora - timedelta(days=1), baseline=True)
    await rede["alarm"]("olt_unreachable", start=agora - timedelta(hours=3), end=agora - timedelta(hours=3) + timedelta(minutes=2))
    await rede["alarm"]("olt_unreachable", start=agora - timedelta(days=31), end=agora - timedelta(days=31) + timedelta(hours=1))
    body = (await client.get("/api/public/status/fibrasul")).json()
    assert body["incidents"] == body["history"] == []


async def test_manutencao_aparece_sem_o_motivo(client, rede, pool):
    await ligar(client, rede["h"])
    now = datetime.now(timezone.utc)
    await pool.execute(
        "INSERT INTO maintenance_windows (tenant_id, olt_id, pon_id, reason, starts_at, ends_at) "
        "VALUES ($1, $2, $3, 'Troca do splitter da Rua 7 (motivo interno)', $4, $5)",
        rede["tid"], rede["olt"], rede["pons"]["0/1/1"], now + timedelta(hours=2), now + timedelta(hours=4))
    r = await client.get("/api/public/status/fibrasul")
    body = r.json()
    [m] = body["maintenance"]
    assert m["in_progress"] is False
    assert lugares(body, m["places"]) == ["Centro (Garça)", "Jardim (Marília)"]
    assert "splitter" not in r.text


async def test_endereco_invalido_repetido_e_so_admin(client, rede):
    assert (await ligar(client, rede["h"], slug="Com Espaço")).status_code == 422
    assert (await ligar(client, rede["h"], slug="-x")).status_code == 422
    outro = await signup(client, company="Outro", email="admin@outro.com.br")
    assert (await ligar(client, outro, slug="fibrasul")).status_code == 200
    assert (await ligar(client, rede["h"], slug="fibrasul")).status_code == 409

    operador = await client.post("/api/users", headers=rede["h"], json={
        "name": "Op", "email": "op@fibrasul.com.br", "password": "senha-forte-123", "role": "operator"})
    assert operador.status_code == 201, operador.text
    login = await client.post("/api/auth/login", json={"email": "op@fibrasul.com.br", "password": "senha-forte-123"})
    hop = {"Authorization": f"Bearer {login.json()['access_token']}"}
    assert (await ligar(client, hop, slug="op-tentou")).status_code == 403


async def test_alteracao_fica_na_auditoria(client, rede):
    await ligar(client, rede["h"])
    audit = (await client.get("/api/audit-log", headers=rede["h"], params={"category": "status_page"})).json()
    [e] = audit["items"]
    assert e["action_label"] == "Alterou a página pública de status" and e["details"]["slug"] == "fibrasul"


async def test_muitas_olts_caindo_juntas_e_o_monitoramento_nao_a_rede(client, rede, pool):
    """3 OLTs sem resposta no mesmo minuto: caminho até as OLTs, fica fora da página. 2 continuam."""
    await ligar(client, rede["h"])
    tid = rede["tid"]
    outras = [await pool.fetchval("INSERT INTO olts (tenant_id, name, host) VALUES ($1, $2, $3) RETURNING id",
                                  tid, f"OLT-{i}", f"10.0.1.{i}") for i in range(2)]
    agora = datetime.now(timezone.utc)

    async def queda(olt, start, end):
        await pool.execute(
            "INSERT INTO alarms (tenant_id, olt_id, kind, severity, dedup_key, source, status, event_ts, "
            "first_seen_at, last_seen_at, cleared_at, created_at) "
            "VALUES ($1, $2, 'olt_unreachable', 'critical', gen_random_uuid()::text, 'poll', 'cleared', $3, $3, $3, $4, $3)",
            tid, olt, start, end)

    # ontem: as 3 OLTs juntas (some); hoje cedo: 2 juntas (aparece)
    ontem = agora - timedelta(days=1)
    for i, olt in enumerate([rede["olt"], *outras]):
        await queda(olt, ontem + timedelta(seconds=30 * i), ontem + timedelta(minutes=8))
    cedo = agora - timedelta(hours=5)
    await queda(rede["olt"], cedo, cedo + timedelta(minutes=10))
    await queda(outras[0], cedo + timedelta(seconds=20), cedo + timedelta(minutes=10))
    body = (await client.get("/api/public/status/fibrasul")).json()
    assert [h["since"][:16] for h in body["history"]] == [cedo.isoformat()[:16]] * 2
