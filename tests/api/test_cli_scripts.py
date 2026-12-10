"""Scripts de OLT por fabricante e a migração Fiberhome -> Huawei executada pela Lumio."""

import socket

import httpx
import pytest

from tests.conftest import Lab

from .conftest import SERVICE_TOKEN, needs_db
from .test_migrations import iso, two  # noqa: F401 - fixture

pytestmark = needs_db


@pytest.fixture
async def lab():
    """olt-1 Fiberhome (AN5516, PONs 1/1 e 1/2) e olt-2 Huawei (MA5800)."""
    lab = Lab(vendors=["fiberhome", "huawei"])
    await lab.start()
    yield lab
    lab.close()


def free() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


HUAWEI = {
    "name": "Huawei VLAN 300", "vendor": "huawei", "action": "provision", "models": "MA5800",
    "session_start": "enable\nconfig",
    "commands": "interface gpon {frame}/{slot}\n"
                "ont add {pon} {onu} sn-auth {serial} omci ont-lineprofile-id {perfil_linha} "
                "ont-srvprofile-id {perfil_servico} desc \"{descricao}\"\n"
                "quit\n"
                "# comentário: não vai para a OLT\n"
                "service-port vlan {vlan} gpon {porta_pon} ont {onu} gemport {gemport} multi-service "
                "user-vlan {vlan_cliente} tag-transform translate",
    "recover": "return\nconfig",
    "error_patterns": "Failure\nUnknown command",
    "is_default": True,
}


async def test_cadastro_de_scripts(client, two):
    h = two["h"]
    data = (await client.get("/api/cli-scripts", headers=h)).json()
    assert {b["key"] for b in data["builtins"]} >= {"huawei-provision", "fiberhome-an5516-remove",
                                                     "fiberhome-an6000-provision"}
    assert "tipo_onu" in {f["name"] for f in data["fields"]} and data["items"] == []

    bad = await client.post("/api/cli-scripts", headers=h, json={**HUAWEI, "commands": "ont add {serie}"})
    assert bad.status_code == 422 and "{serie}" in bad.text
    bad = await client.post("/api/cli-scripts", headers=h, json={**HUAWEI, "recover": "quit {senha}"})
    assert bad.status_code == 422 and "recuperação" in bad.text

    first = (await client.post("/api/cli-scripts", headers=h, json=HUAWEI)).json()
    second = (await client.post("/api/cli-scripts", headers=h, json={**HUAWEI, "name": "Huawei VLAN 400"})).json()
    assert second["is_default"]
    items = {s["name"]: s for s in (await client.get("/api/cli-scripts", headers=h)).json()["items"]}
    assert not items["Huawei VLAN 300"]["is_default"]           # um padrão por fabricante e ação
    dup = await client.post("/api/cli-scripts", headers=h, json=HUAWEI)
    assert dup.status_code == 409

    prev = (await client.post("/api/cli-scripts/preview", headers=h, json=HUAWEI)).json()
    assert prev["commands"][1].startswith("ont add 3 7 sn-auth HWTC1A2B3C4D") and len(prev["commands"]) == 4
    fh = (await client.post("/api/cli-scripts/preview", headers=h, json={
        **HUAWEI, "vendor": "fiberhome", "session_start": "EN\n{senha}",
        "commands": "set whitelist phy_addr address {serial} action add slot {slot} pon {pon} onu {onu}"})).json()
    assert fh["session_start"] == ["EN", "••••"] and "FHTT1A2B3C4D" in fh["commands"][0]

    # a OLT escolhe o script; apagar o script devolve a OLT ao automático
    olt = (await client.patch(f"/api/olts/{two['dst']}", headers=h,
                              json={"provision_script_id": first["id"]})).json()["olt"]
    assert olt["provision_script_id"] == first["id"]
    listed = {s["name"]: s for s in (await client.get("/api/cli-scripts", headers=h)).json()["items"]}
    assert listed["Huawei VLAN 300"]["olts"] == ["olt-2"]
    back = (await client.patch(f"/api/olts/{two['dst']}", headers=h, json={"provision_script_id": ""})).json()
    assert back["olt"]["provision_script_id"] is None
    await client.patch(f"/api/olts/{two['dst']}", headers=h, json={"provision_script_id": first["id"]})
    assert (await client.delete(f"/api/cli-scripts/{first['id']}", headers=h)).status_code == 204
    olt = (await client.get(f"/api/olts/{two['dst']}", headers=h)).json()
    assert olt["provision_script_id"] is None and olt["vendor"] == "huawei"
    gone = await client.patch(f"/api/olts/{two['dst']}", headers=h, json={"provision_script_id": first["id"]})
    assert gone.status_code == 422
    logged = (await client.get("/api/audit-log", headers=h, params={"category": "cli_script"})).json()
    assert {e["action"] for e in logged["items"]} == {"cli_script.create", "cli_script.delete"}


async def test_fiberhome_e_descoberta_e_planejada(client, two):
    h = two["h"]
    src = (await client.get(f"/api/olts/{two['src']}", headers=h)).json()
    assert (src["vendor"], src["model"]) == ("fiberhome", "AN5516-06")
    assert set(two["src_pons"]) == {"1/1", "1/2"}
    # Huawei -> Fiberhome: na Fiberhome o ID da ONU começa em 1
    plan = (await client.post("/api/migrations/preview", headers=h, json={
        "source_olt_id": two["dst"], "target_olt_id": two["src"], "keep_onu_index": True,
        "pairs": [{"source_pon_id": two["dst_pons"]["0/1/0"], "target_pon_id": two["src_pons"]["1/1"]}]})).json()
    assert plan["items"] and min(i["target_onu_index"] for i in plan["items"]) >= 1


async def test_migracao_fiberhome_para_huawei_pela_lumio(app, client, two, lab):
    from lumio_collector.migrations import MigrationExecutor
    from lumio_sim.cli import start_ssh, start_telnet

    h = two["h"]
    src, dst = lab.network.olt("olt-1"), lab.network.olt("olt-2")
    src.cli_port, dst.ssh_port = free(), free()
    lab.network.auto_move = True
    servers = [await start_telnet(lab.network, src, lab.traps, "127.0.0.1"),
               await start_ssh(lab.network, dst, lab.traps, "127.0.0.1")]
    http = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://lumio.test")
    executor = MigrationExecutor("http://lumio.test", SERVICE_TOKEN, http, timeout=3)
    try:
        await client.patch(f"/api/olts/{two['src']}", headers=h, json={
            "cli_protocol": "telnet", "cli_port": src.cli_port, "cli_user": "lumio", "cli_password": "lumio123"})
        await client.patch(f"/api/olts/{two['dst']}", headers=h, json={
            "cli_protocol": "ssh", "cli_port": dst.ssh_port, "cli_user": "lumio", "cli_password": "lumio123"})
        wrong = {**HUAWEI, "commands": HUAWEI["commands"].replace("{frame}/{slot}", "{slot}/{frame}")}
        custom = (await client.post("/api/cli-scripts", headers=h, json=wrong)).json()

        # Huawei -> Fiberhome exige o tipo da ONU (o script da AN5516 usa {tipo_onu})
        back = {"name": "volta", "source_olt_id": two["dst"], "target_olt_id": two["src"],
                "pairs": [{"source_pon_id": two["dst_pons"]["0/1/0"], "target_pon_id": two["src_pons"]["1/1"]}],
                "starts_at": iso(60), "ends_at": iso(120), "execute_on_olt": True}
        resp = await client.post("/api/migrations", headers=h, json=back)
        assert resp.status_code == 422 and "tipo da ONU" in resp.text, resp.text

        body = {"name": "Fiberhome -> Huawei", "source_olt_id": two["src"], "target_olt_id": two["dst"],
                "keep_onu_index": False,
                "pairs": [{"source_pon_id": two["src_pons"]["1/2"], "target_pon_id": two["dst_pons"]["0/1/1"]}],
                "starts_at": iso(-1), "ends_at": iso(120), "line_profile_id": 10, "srv_profile_id": 10, "vlan": 300,
                "execute_on_olt": True, "remove_from_source": True}
        m = (await client.post("/api/migrations", headers=h, json=body)).json()

        # o script do provedor (padrão da Huawei) é o que vai: com a placa trocada, a OLT recusa
        assert await executor.run_once() == 8
        d = (await client.get(f"/api/migrations/{m['id']}", headers=h)).json()
        assert {i["status"] for i in d["items"]} == {"failed"}
        assert "board does not exist" in d["items"][0]["last_error"]

        # corrige o script, manda de novo: provisiona na Huawei e tira da Fiberhome
        await client.put(f"/api/cli-scripts/{custom['id']}", headers=h, json=HUAWEI)
        await client.post(f"/api/migrations/{m['id']}/retry", headers=h)
        assert await executor.run_once() == 8
        await two["collect"]()
        d = (await client.get(f"/api/migrations/{m['id']}", headers=h)).json()
        assert {i["status"] for i in d["items"]} == {"provisioned"}, [i["last_error"] for i in d["items"]]
        assert (d["arrived"], d["total"]) == (8, 8)
        assert all(i["target_pon"] == "0/1/1" for i in d["items"])

        assert await executor.run_once() == 8                  # tira da origem (Fiberhome, Telnet + EN)
        d = (await client.get(f"/api/migrations/{m['id']}", headers=h)).json()
        assert {i["removal"] for i in d["items"]} == {"done"}, [i["removal_error"] for i in d["items"]]
        assert "set whitelist phy_addr address FHTT" in d["items"][0]["output"]
        assert "lumio123" not in d["items"][0]["output"]          # a senha do EN não vai para o registro
    finally:
        for s in servers:
            s.close()
        await http.aclose()
