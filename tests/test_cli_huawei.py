"""CLI Huawei: comandos montados pelo coletor, a sessão SSH/Telnet e a CLI do simulador."""

import socket

import pytest

from lumio_collector.cli import CliError, CliSession
from lumio_collector.vendors import huawei_cli
from lumio_sim.cli import HuaweiCli, start_ssh, start_telnet
from lumio_sim.model import Network


def free_tcp_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def network(**extra) -> Network:
    return Network.from_config({"seed": 3, **extra, "olts": [
        {"name": n, "host": "127.0.0.1", "port": 1, "slots": [1], "ports_per_slot": 2, "onus_per_port": 4,
         "cli_port": free_tcp_port(), "ssh_port": free_tcp_port()} for n in ("olt-a", "olt-b")]})


ITEM = {"serial": "HWTC0A1B2C3D", "customer_name": "Maria D'Souza", "pon": "0/1/1", "onu_index": 7,
        "line_profile_id": 10, "srv_profile_id": 10, "vlan": 300, "user_vlan": None, "gemport": 1,
        "description": "{cliente}"}


def test_comandos_de_provisionamento():
    assert huawei_cli.provision(ITEM) == [
        "interface gpon 0/1",
        'ont add 1 7 sn-auth HWTC0A1B2C3D omci ont-lineprofile-id 10 ont-srvprofile-id 10 desc "Maria_DSouza"',
        "quit",
        "service-port vlan 300 gpon 0/1/1 ont 7 gemport 1 multi-service user-vlan 300 tag-transform translate",
    ]
    assert huawei_cli.remove(ITEM) == ["undo service-port port 0/1/1 ont 7", "interface gpon 0/1", "ont delete 1 7", "quit"]
    with pytest.raises(ValueError, match="formato"):
        huawei_cli.provision({**ITEM, "serial": "XYZ"})
    assert huawei_cli.error_in("  Failure: SN already exists") == "Failure: SN already exists"
    assert huawei_cli.error_in("  Number of ONTs that can be added: 1, success: 1") is None
    assert huawei_cli.error_in("  Failure: The ONT does not exist", removing=True) is None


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
            for c in huawei_cli.SESSION_START:
                assert await cli.run(c) == ""
            outputs = [await cli.run(c) for c in huawei_cli.provision({**ITEM, "serial": serial, "onu_index": 6})]
            assert "success: 1" in outputs[1]
            assert all(huawei_cli.error_in(o) is None for o in outputs), outputs
            assert ("0/1/1", 6) in olt.service_ports
            assert olt.pons["0/1/1"].onus[6].serial == serial                  # demonstração: a fibra mudou
            await cli.run("interface gpon 0/1")
            again = await cli.run(huawei_cli.provision({**ITEM, "serial": serial, "onu_index": 6})[1])
            assert "already existed" in huawei_cli.error_in(again)
            for c in huawei_cli.RECOVER:
                await cli.run(c)
    finally:
        server.close()
    with pytest.raises(CliError, match="sem conexão"):
        async with CliSession("127.0.0.1", free_tcp_port(), "telnet", "lumio", "x", timeout=2):
            pass
