"""Linha de comando Huawei (MA5800) do simulador, por Telnet e SSH.

Só o que a Lumio usa para migrar clientes: enable, config, interface gpon, ont add,
ont delete, service-port e undo service-port, com as respostas e os erros de uma OLT
de verdade (inclusive a pergunta `{ <cr>|... }:` do service-port, que pede Enter).
"""

from __future__ import annotations

import asyncio
import logging
import re

from .model import Event, Network, Olt

log = logging.getLogger("lumio_sim.cli")

UNKNOWN = "                    ^\n  % Unknown command, the error locates at '^'"
ONT_ADD = re.compile(r"^ont add (\d+) (\d+) sn-auth (\S+) omci ont-lineprofile-id (\d+) ont-srvprofile-id (\d+)"
                     r"(?: desc (.+))?$")
SERVICE_PORT = re.compile(r"^service-port vlan (\d+) gpon (\d+/\d+/\d+) ont (\d+) gemport (\d+) multi-service "
                          r"user-vlan (\d+) tag-transform translate$")
UNDO_SERVICE_PORT = re.compile(r"^undo service-port port (\d+/\d+/\d+) ont (\d+)$")


class HuaweiCli:
    """Uma sessão: modo atual, prompt e o comando que espera confirmação."""

    def __init__(self, network: Network, olt: Olt):
        self.network, self.olt = network, olt
        self.mode = "user"
        self.board = ""                     # F/S da interface gpon
        self.pending: str | None = None     # service-port esperando o Enter
        self.closed = False
        self.events: list[Event] = []       # traps a mandar (ONU que mudou de OLT)

    @property
    def prompt(self) -> str:
        name = re.sub(r"[^\w\-]", "-", self.olt.name)
        return {"user": f"{name}>", "enable": f"{name}#", "config": f"{name}(config)#",
                "gpon": f"{name}(config-if-gpon-{self.board})#"}[self.mode]

    def handle(self, line: str) -> str:
        """Executa uma linha e devolve a resposta (sem o prompt)."""
        line = " ".join(line.strip().split())
        if self.pending is not None:
            cmd, self.pending = self.pending, None
            return self._service_port(cmd) if line == "" else "  Failure: Command cancelled"
        if not line:
            return ""
        changed = self.network.version
        out = self._dispatch(line)
        if self.network.version != changed:
            log.info("%s CLI: %s", self.olt.name, line)
        return out

    def _dispatch(self, line: str) -> str:
        if line in ("quit", "exit"):
            if self.mode in ("enable", "user"):
                self.closed = True
            self.mode = {"gpon": "config", "config": "enable"}.get(self.mode, self.mode)
            return ""
        if line == "return":
            if self.mode in ("config", "gpon"):
                self.mode = "enable"
            return ""
        if self.mode == "user":
            if line == "enable":
                self.mode = "enable"
                return ""
            return UNKNOWN
        if self.mode == "enable":
            if line in ("config", "configure terminal"):
                self.mode = "config"
                return ""
            return UNKNOWN
        if self.mode == "config":
            if m := re.match(r"^interface gpon (\d+)/(\d+)$", line):
                board = f"{m.group(1)}/{m.group(2)}"
                if not any(p.startswith(board + "/") for p in self.olt.pons):
                    return "  Failure: The board does not exist"
                self.mode, self.board = "gpon", board
                return ""
            if SERVICE_PORT.match(line):
                self.pending = line
                return "{ <cr>|bundle<K>|inbound<K>|rx-cttr<K> }:"
            if m := UNDO_SERVICE_PORT.match(line):
                key = (m.group(1), int(m.group(2)))
                if key not in self.olt.service_ports:
                    return "  Failure: The service virtual port does not exist"
                self.olt.service_ports.discard(key)
                self.network.version += 1
                return ""
            return UNKNOWN
        # modo interface gpon
        if m := ONT_ADD.match(line):
            return self._ont_add(int(m.group(1)), int(m.group(2)), m.group(3).upper(), int(m.group(4)),
                                 int(m.group(5)), (m.group(6) or "").strip('"'))
        if m := re.match(r"^ont delete (\d+) (\d+)$", line):
            return self._ont_delete(int(m.group(1)), int(m.group(2)))
        return UNKNOWN

    def _pon(self, port: int):
        return self.olt.pons.get(f"{self.board}/{port}")

    def _ont_add(self, port: int, ont: int, serial: str, line: int, srv: int, desc: str) -> str:
        pon = self._pon(port)
        if pon is None:
            return "  Failure: The port does not exist"
        if not 0 <= ont <= 127:
            return "  Failure: The ONT ID is out of range"
        if line not in self.olt.line_profiles:
            return "  Failure: The line profile does not exist"
        if srv not in self.olt.srv_profiles:
            return "  Failure: The service profile does not exist"
        if ont in pon.onus or (pon.name, ont) in self.olt.authorized:
            return "  Failure: The ONT ID has already existed"
        here = [u for p in self.olt.pons.values() for u in p.onus.values() if u.serial == serial]
        if here or any(c["serial"] == serial for c in self.olt.authorized.values()):
            return "  Failure: SN already exists"
        self.olt.authorized[(pon.name, ont)] = {"serial": serial, "line": line, "srv": srv, "desc": desc}
        self.network.version += 1
        if self.network.auto_move and (where := self.network.find_serial(serial)):
            olt, src_pon, src_ont = where
            self.events += self.network.move_onus(olt, src_pon, self.olt.name, pon.name, onus=[src_ont],
                                                  target_onus=[ont])
            self.network.version += 1
        return f"  Number of ONTs that can be added: 1, success: 1\n  PortID :{port}, ONTID :{ont}"

    def _ont_delete(self, port: int, ont: int) -> str:
        pon = self._pon(port)
        if pon is None:
            return "  Failure: The port does not exist"
        if ont not in pon.onus and (pon.name, ont) not in self.olt.authorized:
            return "  Failure: The ONT does not exist"
        if (pon.name, ont) in self.olt.service_ports:
            return "  Failure: This configured object has some service virtual ports"
        pon.onus.pop(ont, None)
        self.olt.authorized.pop((pon.name, ont), None)
        self.network.version += 1
        return "  Number of ONTs that can be deleted: 1, success: 1"

    def _service_port(self, line: str) -> str:
        m = SERVICE_PORT.match(line)
        pon_name, ont = m.group(2), int(m.group(3))
        pon = self.olt.pons.get(pon_name)
        if pon is None:
            return "  Failure: The port does not exist"
        if ont not in pon.onus and (pon_name, ont) not in self.olt.authorized:
            return "  Failure: The ONT does not exist"
        if (pon_name, ont) in self.olt.service_ports:
            return "  Failure: The service virtual port has existed already"
        self.olt.service_ports.add((pon_name, ont))
        self.network.version += 1
        return ""


BANNER = "\n  Huawei Integrated Access Software (MA5800) - simulador Lumio\n"


async def _session(network: Network, olt: Olt, traps, read_line, write) -> None:
    cli = HuaweiCli(network, olt)
    write(BANNER + "\n" + cli.prompt + " ")
    while not cli.closed:
        line = await read_line()
        if line is None:
            return
        out = cli.handle(line)
        if cli.events:
            events, cli.events = cli.events, []
            if traps is not None:
                await traps.send(events)
        if cli.closed:
            return
        if cli.pending is not None:
            write(out + " ")
        else:
            write((out + "\n" if out else "") + cli.prompt + " ")


# ------------------------------------------------------------------ Telnet

async def _telnet_line(reader: asyncio.StreamReader) -> str | None:
    buf = bytearray()
    while True:
        b = await reader.read(1)
        if not b:
            return None
        if b[0] == 255:                                  # IAC: ignora a negociação
            cmd = await reader.read(1)
            if cmd and cmd[0] in (251, 252, 253, 254):
                await reader.read(1)
            continue
        if b == b"\n":
            return buf.decode(errors="replace").rstrip("\r")
        if b != b"\x00":
            buf += b


async def start_telnet(network: Network, olt: Olt, traps=None, host: str = "0.0.0.0") -> asyncio.base_events.Server:
    async def client(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        write = lambda text: writer.write(text.replace("\n", "\r\n").encode())       # noqa: E731
        try:
            write("\n>>User name:")
            user = await _telnet_line(reader)
            write(">>User password:")
            password = await _telnet_line(reader)
            if user != olt.cli_user or password != olt.cli_password:
                write("\n  Username or password invalid.\n")
                await writer.drain()
                return
            await _session(network, olt, traps, lambda: _telnet_line(reader), write)
        except (ConnectionError, asyncio.IncompleteReadError):
            pass
        finally:
            writer.close()

    server = await asyncio.start_server(client, host, olt.cli_port)
    log.info("%s: CLI Telnet na porta %s", olt.name, olt.cli_port)
    return server


# ------------------------------------------------------------------ SSH

_HOST_KEY = None


async def start_ssh(network: Network, olt: Olt, traps=None, host: str = "0.0.0.0"):
    import asyncssh

    global _HOST_KEY
    if _HOST_KEY is None:
        _HOST_KEY = asyncssh.generate_private_key("ssh-ed25519")

    class Server(asyncssh.SSHServer):
        def begin_auth(self, username: str) -> bool:
            return True

        def password_auth_supported(self) -> bool:
            return True

        def validate_password(self, username: str, password: str) -> bool:
            return username == olt.cli_user and password == olt.cli_password

    async def process(proc: asyncssh.SSHServerProcess) -> None:
        async def read_line() -> str | None:
            try:
                line = await proc.stdin.readline()
            except (asyncssh.BreakReceived, asyncssh.TerminalSizeChanged):
                return ""
            return None if line == "" else line.rstrip("\r\n")

        try:
            await _session(network, olt, traps, read_line, proc.stdout.write)
        except (asyncssh.Error, ConnectionError):
            pass
        proc.exit(0)

    server = await asyncssh.create_server(Server, host, olt.ssh_port, server_host_keys=[_HOST_KEY],
                                          process_factory=process, line_editor=True)
    log.info("%s: CLI SSH na porta %s", olt.name, olt.ssh_port)
    return server


async def start_cli(network: Network, traps=None, host: str = "0.0.0.0") -> list:
    servers = []
    for olt in network.olts.values():
        if olt.cli_port:
            servers.append(await start_telnet(network, olt, traps, host))
        if olt.ssh_port:
            servers.append(await start_ssh(network, olt, traps, host))
    return servers
