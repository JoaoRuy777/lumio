"""Migração de clientes entre OLTs: plano, janelas, acompanhamento ao vivo (a ONU
sobe na OLT de destino pelo simulador) e o aviso aos clientes."""

from datetime import datetime, timedelta, timezone

import httpx
import pytest

from lumio_collector.registry import ApiRegistry
from lumio_worker.processor import Processor

from .conftest import SERVICE_TOKEN, needs_db, olt_body, signup
from .test_dashboard import ProcessorSink
from .test_whatsapp import FakeMeta, account, notifier

pytestmark = needs_db


def iso(minutes: float) -> str:
    return (datetime.now(timezone.utc) + timedelta(minutes=minutes)).isoformat()


@pytest.fixture
async def two(app, client, lab, pool):
    """Provedor com as duas OLTs do simulador: olt-1 (origem) e olt-2 (destino), 2 PONs x 8 ONUs."""
    h = await signup(client)
    src = (await client.post("/api/olts", headers=h, json=olt_body(lab, "olt-1"))).json()["olt"]["id"]
    dst = (await client.post("/api/olts", headers=h, json=olt_body(lab, "olt-2"))).json()["olt"]["id"]
    http = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://lumio.test")
    registry = ApiRegistry("http://lumio.test", SERVICE_TOKEN, lab.client, ProcessorSink(Processor(pool)),
                           lab.receiver, http=http)
    await registry.sync_once()

    async def collect():
        for w in registry.workers.values():
            await w.run_once(w.collect_status)
            await w.run_once(w.collect_optical)

    await collect()

    async def pons(olt_id):
        return {p["name"]: p["id"] for p in (await client.get(f"/api/olts/{olt_id}/pons", headers=h)).json()}

    yield {"h": h, "src": src, "dst": dst, "src_pons": await pons(src), "dst_pons": await pons(dst), "collect": collect}
    await registry.close()


async def serials(pool, olt_id, pon_id):
    return [r["serial"] for r in await pool.fetch(
        "SELECT serial FROM onus WHERE olt_id = $1 AND pon_id = $2 ORDER BY onu_index", olt_id, pon_id)]


async def test_plano_valida_e_aloca_posicoes(client, two, pool, lab):
    h = two["h"]
    # o destino já tem as ONUs 0..7 na 0/1/0: mantendo o índice, tudo vai para 8..15
    plan = {"source_olt_id": two["src"], "target_olt_id": two["dst"],
            "pairs": [{"source_pon_id": two["src_pons"]["0/1/0"], "target_pon_id": two["dst_pons"]["0/1/0"]}]}
    out = (await client.post("/api/migrations/preview", headers=h, json=plan)).json()
    assert (out["source_olt"], out["target_olt"], out["errors"]) == ("olt-1", "olt-2", [])
    assert [i["target_onu_index"] for i in out["items"]] == list(range(8, 16))
    assert out["pairs"][0] | {} == out["pairs"][0] and out["pairs"][0]["onus"] == 8 and out["pairs"][0]["target_used"] == 8
    assert any("outro índice" in w for w in out["warnings"]) and any("sem cliente" in w for w in out["warnings"])

    bad = [
        ({"target_olt_id": two["src"]}, "diferente"),
        ({"pairs": [{"source_pon_id": two["dst_pons"]["0/1/0"], "target_pon_id": two["dst_pons"]["0/1/1"]}]}, "origem"),
        ({"pairs": plan["pairs"] * 2}, "uma vez"),
    ]
    for change, msg in bad:
        resp = await client.post("/api/migrations/preview", headers=h, json={**plan, **change})
        assert resp.status_code == 422 and msg in resp.text, resp.text

    # executar na OLT exige o acesso CLI (e o que o script usa: perfis, VLAN; ver o teste de execução)
    body = {**plan, "name": "Centro -> Rural", "starts_at": iso(60), "ends_at": iso(180), "execute_on_olt": True}
    resp = await client.post("/api/migrations", headers=h, json=body)
    assert resp.status_code == 422 and "acesso SSH/Telnet" in resp.text

    # a mesma PON não entra em duas migrações abertas
    created = await client.post("/api/migrations", headers=h, json={**body, "execute_on_olt": False})
    assert created.status_code == 201, created.text
    again = await client.post("/api/migrations", headers=h, json={**body, "execute_on_olt": False})
    assert again.status_code == 409 and "já está na migração" in again.text

    # outro provedor não vê
    other = await signup(client, company="Provedor B", email="admin@b.com.br")
    assert (await client.get("/api/migrations", headers=other)).json() == []
    assert (await client.get(f"/api/migrations/{created.json()['id']}", headers=other)).status_code == 404


async def test_migracao_acompanha_as_onus_e_avisa_os_clientes(client, two, pool, lab, settings):
    h = two["h"]
    src_pon, dst_pon = two["src_pons"]["0/1/1"], two["dst_pons"]["0/1/1"]
    moving = await serials(pool, two["src"], src_pon)
    csv = "serial;nome;telefone\n" + "".join(f"{s};Cliente {i};(14) 9999{i}-000{i}\n" for i, s in enumerate(moving[:3]))
    assert (await client.post("/api/customers/import", headers=h, json={"csv": csv})).json()["errors"] == []
    await account(client, h)

    # libera a 0/1/1 do destino (as ONUs dela vão para a 0/1/0), para manter o índice
    await lab.scenario("move_onus", olt="olt-2", pon="0/1/1", target_olt="olt-2", target_pon="0/1/0",
                       target_onus=list(range(8, 16)))
    await two["collect"]()
    assert await serials(pool, two["dst"], dst_pon) == []           # as posições antigas saíram

    resp = await client.post("/api/migrations", headers=h, json={
        "name": "Centro 01 -> Rural 01", "source_olt_id": two["src"], "target_olt_id": two["dst"],
        "pairs": [{"source_pon_id": src_pon, "target_pon_id": dst_pon, "vlan": 300}],
        "starts_at": iso(120), "ends_at": iso(240), "line_profile_id": 10, "srv_profile_id": 10, "gemport": 1,
        "notify_customers": True, "notify_before_h": 1, "msg_after": "Pronto, {nome}! Você já está na rede nova."})
    assert resp.status_code == 201, resp.text
    m = resp.json()
    assert (m["status"], m["total"], m["arrived"], len(m["windows"])) == ("planned", 8, 0, 1)
    assert [i["target_onu_index"] for i in m["items"]] == list(range(8))
    assert {i["state"] for i in m["items"]} == {"waiting"}
    [w] = (await client.get("/api/maintenance", headers=h)).json()
    assert (w["kind"], w["migration_id"], w["pon"]) == ("migracao", m["id"], "0/1/1")

    started = (await client.post(f"/api/migrations/{m['id']}/start", headers=h)).json()
    assert started["status"] == "running" and started["windows"][0]["starts_at"] <= datetime.now(timezone.utc).isoformat()
    meta = FakeMeta()
    n = notifier(settings, pool, meta)
    assert await n.whatsapp.queue_due() == 3                        # aviso antes aos 3 clientes
    await n.whatsapp.send_due()
    assert len(meta.sent) == 3

    # a fibra muda: 5 ONUs sobem no destino
    await lab.scenario("move_onus", olt="olt-1", pon="0/1/1", target_olt="olt-2", target_pon="0/1/1",
                       onus=[0, 1, 2, 3, 4])
    await two["collect"]()
    d = (await client.get(f"/api/migrations/{m['id']}", headers=h)).json()
    assert (d["arrived"], d["total"]) == (5, 8)
    assert [i["state"] for i in d["items"]] == ["online"] * 5 + ["waiting"] * 3
    assert d["items"][0]["found_at"] == "0/1/1 · ONU 0" and not d["items"][0]["wrong_position"]
    # a posição antiga deixou de existir: o cliente aparece uma vez só, na OLT nova
    customers = (await client.get("/api/customers", headers=h, params={"q": "Cliente 0"})).json()["items"]
    assert [(c["name"], c["olt_name"]) for c in customers] == [("Cliente 0", "olt-2")]
    # as quedas da troca ficaram na manutenção (sem e-mail)
    assert await pool.fetchval("SELECT count(*) FROM alarms WHERE olt_id = $1 AND maintenance_id IS NULL", two["src"]) == 0
    # a troca interna de PON da olt-2 (sem janela) encerrou os alarmes da posição antiga sozinha
    assert await pool.fetchval("SELECT count(*) FROM alarms WHERE olt_id = $1 AND status <> 'cleared'", two["dst"]) == 0

    # conclui: a janela termina e sai o "ao finalizar"
    done = (await client.post(f"/api/migrations/{m['id']}/finish", headers=h)).json()
    assert done["status"] == "done" and done["finished_at"]
    assert await n.whatsapp.queue_due() == 3
    await n.whatsapp.send_due()
    assert meta.sent[-1]["template"]["components"][0]["parameters"][0]["text"].startswith("Pronto, Cliente!")
    assert (await client.post(f"/api/migrations/{m['id']}/cancel", headers=h)).status_code == 409
    [listed] = (await client.get("/api/migrations", headers=h)).json()
    assert (listed["status"], listed["arrived"]) == ("done", 5)


async def test_cancelar_agendada_cancela_janela_e_avisos(client, two, pool):
    h = two["h"]
    resp = await client.post("/api/migrations", headers=h, json={
        "name": "Teste", "source_olt_id": two["src"], "target_olt_id": two["dst"], "keep_onu_index": False,
        "pairs": [{"source_pon_id": two["src_pons"]["0/1/0"], "target_pon_id": two["dst_pons"]["0/1/1"]}],
        "starts_at": iso(600), "ends_at": iso(700)})
    m = resp.json()
    assert [i["target_onu_index"] for i in m["items"]] == list(range(8, 16))     # próximo livre
    cancelled = (await client.post(f"/api/migrations/{m['id']}/cancel", headers=h)).json()
    assert cancelled["status"] == "cancelled" and cancelled["windows"][0]["cancelled_at"]
    assert {i["status"] for i in cancelled["items"]} == {"skipped"}
    # a PON fica livre para outra migração
    again = await client.post("/api/migrations/preview", headers=h, json={
        "source_olt_id": two["src"], "target_olt_id": two["dst"],
        "pairs": [{"source_pon_id": two["src_pons"]["0/1/0"], "target_pon_id": two["dst_pons"]["0/1/1"]}]})
    assert again.json()["errors"] == []


async def test_lumio_executa_na_olt_por_telnet_e_ssh(app, client, two, pool, lab):
    import socket

    from lumio_collector.migrations import MigrationExecutor
    from lumio_sim.cli import start_ssh, start_telnet

    from .conftest import SERVICE_TOKEN

    def free():
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            return s.getsockname()[1]

    h = two["h"]
    src, dst = lab.network.olt("olt-1"), lab.network.olt("olt-2")
    src.cli_port, dst.ssh_port = free(), free()
    lab.network.auto_move = True                         # provisionou = a fibra já mudou
    servers = [await start_telnet(lab.network, src, lab.traps, "127.0.0.1"),
               await start_ssh(lab.network, dst, lab.traps, "127.0.0.1")]
    http = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://lumio.test")
    executor = MigrationExecutor("http://lumio.test", SERVICE_TOKEN, http, timeout=3)
    try:
        body = {"name": "Centro -> Rural pela Lumio", "source_olt_id": two["src"], "target_olt_id": two["dst"],
                "keep_onu_index": False,
                "pairs": [{"source_pon_id": two["src_pons"]["0/1/0"], "target_pon_id": two["dst_pons"]["0/1/1"]}],
                "starts_at": iso(-1), "ends_at": iso(120), "line_profile_id": 10, "srv_profile_id": 10, "vlan": 300,
                "execute_on_olt": True, "remove_from_source": True}
        resp = await client.post("/api/migrations", headers=h, json=body)
        assert resp.status_code == 422 and "acesso SSH/Telnet" in resp.text       # OLTs sem CLI cadastrada

        # senha errada no destino: tudo falha com o motivo, e dá para tentar de novo
        await client.patch(f"/api/olts/{two['src']}", headers=h, json={
            "cli_protocol": "telnet", "cli_port": src.cli_port, "cli_user": "lumio", "cli_password": "lumio123"})
        saved = (await client.patch(f"/api/olts/{two['dst']}", headers=h, json={
            "cli_protocol": "ssh", "cli_port": dst.ssh_port, "cli_user": "lumio", "cli_password": "errada"})).json()
        assert saved["olt"]["has_cli"] and "errada" not in str(saved)
        resp = await client.post("/api/migrations", headers=h, json={**body, "line_profile_id": None, "vlan": None})
        assert resp.status_code == 422 and "perfil de linha" in resp.text and "VLAN" in resp.text, resp.text
        m = (await client.post("/api/migrations", headers=h, json=body)).json()
        assert await executor.run_once() == 8           # a janela já começou: entra em andamento sozinha
        d = (await client.get(f"/api/migrations/{m['id']}", headers=h)).json()
        assert d["status"] == "running" and {i["status"] for i in d["items"]} == {"failed"}
        assert "usuário/senha" in d["items"][0]["last_error"] and d["failed"] == 8

        await client.patch(f"/api/olts/{two['dst']}", headers=h, json={"cli_password": "lumio123"})
        retried = (await client.post(f"/api/migrations/{m['id']}/retry", headers=h)).json()
        assert {i["status"] for i in retried["items"]} == {"pending"}
        assert await executor.run_once() == 8
        await two["collect"]()
        d = (await client.get(f"/api/migrations/{m['id']}", headers=h)).json()
        assert {i["status"] for i in d["items"]} == {"provisioned"}
        assert (d["arrived"], d["total"]) == (8, 8)
        assert [i["target_onu_index"] for i in d["items"]] == list(range(8, 16))
        assert "ont add 1 8 sn-auth" in d["items"][0]["output"] and "success: 1" in d["items"][0]["output"]
        assert ("0/1/1", 8) in dst.service_ports

        # chegou no destino: tira da origem (o simulador já não tem a ONU lá: "não existe" conta como feito)
        assert await executor.run_once() == 8
        d = (await client.get(f"/api/migrations/{m['id']}", headers=h)).json()
        assert {i["removal"] for i in d["items"]} == {"done"}
        assert "ont delete 0 0" in d["items"][0]["output"]
        assert await executor.run_once() == 0
        logged = (await client.get("/api/audit-log", headers=h, params={"category": "migration"})).json()
        assert {e["action"] for e in logged["items"]} >= {"migration.create", "migration.retry"}
    finally:
        for s in servers:
            s.close()
        await http.aclose()
