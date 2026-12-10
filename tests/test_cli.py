"""CLI da OLT: scripts preenchidos (Huawei e Fiberhome), a sessão SSH/Telnet e a CLI do simulador."""

import socket

import pytest

from lumio_api import cli_scripts as cs
from lumio_collector.cli import CliError, CliSession
from lumio_collector.migrations import error_in
from lumio_sim.cli import FiberhomeCli, HuaweiCli, start_ssh, start_telnet
from lumio_sim.model import Network


def free_tcp_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def network(vendor_a: str = "huawei", vendor_b: str = "huawei", **extra) -> Network:
    return Network.from_config({"seed": 3, **extra, "olts": [
        {"name": n, "host": "127.0.0.1", "port": 1, "slots": [1], "ports_per_slot": 2, "onus_per_port": 4,
         "cli_port": free_tcp_port(), "ssh_port": free_tcp_port(), "vendor": v}
        for n, v in (("olt-a", vendor_a), ("olt-b", vendor_b))]})


def render(key: str, item: dict, password: str = "lumio123") -> dict:
    return cs.render(cs.BUILTIN_BY_KEY[key], item, password)


ITEM = {"serial": "HWTC0A1B2C3D", "customer_name": "Maria D'Souza", "pon": "0/1/1", "onu_index": 7,
        "line_profile_id": 10, "srv_profile_id": 10, "vlan": 300, "user_vlan": None, "gemport": 1,
        "description": "{cliente}"}


def test_scripts_da_lumio_preenchidos():
    huawei = render("huawei-provision", ITEM)
    assert huawei["session_start"] == ["enable", "config"]
    assert huawei["commands"] == [
        "interface gpon 0/1",
        'ont add 1 7 sn-auth HWTC0A1B2C3D omci ont-lineprofile-id 10 ont-srvprofile-id 10 desc "Maria_DSouza"',
        "quit",
        "service-port vlan 300 gpon 0/1/1 ont 7 gemport 1 multi-service user-vlan 300 tag-transform translate",
    ]
    assert render("huawei-remove", {**ITEM, "action": "remove"})["commands"] == [
        "undo service-port port 0/1/1 ont 7", "interface gpon 0/1", "ont delete 1 7", "quit"]
    with pytest.raises(ValueError, match="formato"):
        render("huawei-provision", {**ITEM, "serial": "XYZ"})
    with pytest.raises(cs.MissingField, match="perfil de linha"):
        render("huawei-provision", {**ITEM, "line_profile_id": None})

    fh = render("fiberhome-an5516-provision", {**ITEM, "serial": "FHTT0A1B2C3D", "pon": "1/2", "onu_type": "HG6145D"})
    assert fh["session_start"] == ["EN", "lumio123"]
    assert fh["commands"] == [                    # comentários (#) não vão para a OLT
        "cd gpononu",
        "set whitelist phy_addr address FHTT0A1B2C3D password null action add slot 1 pon 2 onu 7 type HG6145D",
        "cd ..",
    ]
    with pytest.raises(cs.MissingField, match="tipo da ONU"):
        render("fiberhome-an5516-provision", {**ITEM, "pon": "1/2"})
    assert cs.builtin_for("fiberhome", "AN6000-17", "remove").key == "fiberhome-an6000-remove"
    assert cs.builtin_for("fiberhome", None, "provision").key == "fiberhome-an5516-provision"
    assert cs.builtin_for(None, None, "provision").key == "huawei-provision"

    errors = cs.lines(cs.HUAWEI_ERRORS)
    assert error_in("  Failure: SN already exists", errors, []) == "Failure: SN already exists"
    assert error_in("  Number of ONTs that can be added: 1, success: 1", errors, []) is None
    assert error_in("  Failure: The ONT does not exist", errors, cs.lines(cs.HUAWEI_GONE)) is None


def test_cli_do_simulador():
    net = network()
    olt = net.olt("olt-b")
    cli = HuaweiCli(net, olt)
    assert cli.prompt == "olt-b>" and "Unknown command" in cli.handle("config")
    cli.handle("enable"), cli.handle("config"), cli.handle("interface gpon 0/1")
    assert cli.prompt == "olt-b(config-if-gpon-0/1)#"
    serial = net.olt("olt-a").pons["0/1/0"].onus[0].serial
    add = f"ont add 1 9 sn-auth {serial} omci ont-lineprofile-id 10 ont-srvprofile-id 10 desc \"x\""
    assert "success: 1" in cli.handle(add)
    assert "already existed" in cli.handle(add.replace(serial, "HWTC00000000"))
    assert "SN already exists" in cli.handle(add.replace(" 9 ", " 10 "))
    assert "line profile" in cli.handle(add.replace(" 9 ", " 11 ").replace("lineprofile-id 10", "lineprofile-id 99"))
    cli.handle("quit")
    assert cli.handle("service-port vlan 300 gpon 0/1/1 ont 9 gemport 1 multi-service user-vlan 300 tag-transform translate") \
        .startswith("{ <cr>")
    assert cli.handle("") == "" and ("0/1/1", 9) in olt.service_ports
    # ont delete com service-port: a OLT recusa; tirando o service-port, apaga
    cli.handle("interface gpon 0/1")
    assert "service virtual ports" in cli.handle("ont delete 1 9")
    cli.handle("quit")
    assert cli.handle("undo service-port port 0/1/1 ont 9") == ""
    cli.handle("interface gpon 0/1")
    assert "success: 1" in cli.handle("ont delete 1 9") and ("0/1/1", 9) not in olt.authorized
    # a ONU autorizada sobe no índice dela quando a fibra muda
    cli.handle(add.replace(" 9 ", " 5 "))
    net.move_onus("olt-a", "0/1/0", "olt-b", "0/1/1", onus=[0])
    assert olt.pons["0/1/1"].onus[5].serial == serial and not olt.authorized


@pytest.mark.parametrize("protocol", ["telnet", "ssh"])
async def test_sessao_do_coletor_no_simulador(protocol):
    net = network(auto_move_on_provision=True)
    olt = net.olt("olt-b")
    server = await (start_telnet if protocol == "telnet" else start_ssh)(net, olt, host="127.0.0.1")
    port = olt.cli_port if protocol == "telnet" else olt.ssh_port
    serial = net.olt("olt-a").pons["0/1/1"].onus[2].serial
    try:
        with pytest.raises(CliError, match="recusou"):
            async with CliSession("127.0.0.1", port, protocol, "lumio", "errada", timeout=3) as cli:
                pass
        async with CliSession("127.0.0.1", port, protocol, "lumio", "lumio123", timeout=3) as cli:
            script = render("huawei-provision", {**ITEM, "serial": serial, "onu_index": 6})
            for c in script["session_start"]:
                assert await cli.run(c) == ""
            outputs = [await cli.run(c) for c in script["commands"]]
            assert "success: 1" in outputs[1]
            assert all(error_in(o, script["error_patterns"], []) is None for o in outputs), outputs
            assert ("0/1/1", 6) in olt.service_ports
            assert olt.pons["0/1/1"].onus[6].serial == serial                  # demonstração: a fibra mudou
            await cli.run("interface gpon 0/1")
            again = await cli.run(script["commands"][1])
            assert "already existed" in error_in(again, script["error_patterns"], [])
            for c in script["recover"]:
                await cli.run(c)
    finally:
        server.close()
    with pytest.raises(CliError, match="sem conexão"):
        async with CliSession("127.0.0.1", free_tcp_port(), "telnet", "lumio", "x", timeout=2):
            pass


def test_cli_fiberhome_do_simulador():
    net = network("fiberhome", "fiberhome")
    olt = net.olt("olt-b")
    cli = FiberhomeCli(net, olt)
    assert cli.prompt == "User>" and cli.handle("EN") == "Password:"
    assert "error" in cli.handle("errada") and cli.prompt == "User>"
    cli.handle("EN"), cli.handle("lumio123"), cli.handle("cd gpononu")
    assert cli.prompt == "Admin\\gpononu#"
    serial = net.olt("olt-a").pons["1/1"].onus[1].serial
    add = f"set whitelist phy_addr address {serial} password null action add slot 1 pon 2 onu 9 type HG6145D"
    assert cli.handle(add) == "  set whitelist ok!" and olt.authorized[("1/2", 9)]["serial"] == serial
    assert "already used" in cli.handle(add)
    assert "onu type" in cli.handle(add.replace(" onu 9 type HG6145D", " onu 10"))
    assert "not exist" in cli.handle(add.replace("action add", "action delete").replace(" 9 ", " 11 "))
    assert cli.handle(add.replace("action add", "action delete")) == "  set whitelist ok!" and ("1/2", 9) not in olt.authorized


@pytest.mark.parametrize("protocol", ["telnet", "ssh"])
async def test_sessao_fiberhome_com_en_e_senha(protocol):
    net = network("fiberhome", "huawei", auto_move_on_provision=True)
    src = net.olt("olt-a")
    server = await (start_telnet if protocol == "telnet" else start_ssh)(net, src, host="127.0.0.1")
    port = src.cli_port if protocol == "telnet" else src.ssh_port
    onu = src.pons["1/2"].onus[3]
    try:
        async with CliSession("127.0.0.1", port, protocol, "lumio", "lumio123", timeout=3) as cli:
            script = render("fiberhome-an5516-remove", {**ITEM, "action": "remove", "serial": onu.serial,
                                                        "pon": "1/2", "onu_index": 3})
            for c in script["session_start"]:          # EN pede a senha de novo
                await cli.run(c)
            outputs = [await cli.run(c) for c in script["commands"]]
            assert outputs[1].strip() == "set whitelist ok!", outputs
            assert 3 not in src.pons["1/2"].onus
            gone = await cli.run("cd gpononu") or await cli.run(script["commands"][1])
            assert error_in(gone, script["error_patterns"], script["ignore_patterns"]) is None
            assert error_in(gone, script["error_patterns"], []) == "ERR: the onu is not exist"
    finally:
        server.close()


def test_demonstracao_aceita_qualquer_perfil():
    net = network(profiles="any")
    cli = HuaweiCli(net, net.olt("olt-b"))
    cli.handle("enable"), cli.handle("config"), cli.handle("interface gpon 0/1")
    add = "ont add 1 9 sn-auth HWTC00000099 omci ont-lineprofile-id 2 ont-srvprofile-id 2 desc \"x\""
    assert "success: 1" in cli.handle(add)
    strict = network()
    cli = HuaweiCli(strict, strict.olt("olt-b"))
    cli.handle("enable"), cli.handle("config"), cli.handle("interface gpon 0/1")
    assert "line profile does not exist" in cli.handle(add)
