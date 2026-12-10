"""Sessão de linha de comando com a OLT (SSH ou Telnet).

Lê até o prompt (`MA5800>`, `MA5800#`, `MA5800(config)#`...), responde às perguntas
interativas da Huawei (`{ <cr>|... }:` pede Enter; `---- More ----` pede espaço) e
devolve o texto de cada comando.
"""

from __future__ import annotations

import asyncio
import re

PROMPT_RE = re.compile(r"[\w.\-]+(\([\w\-/]+\))?[>#]\s*$")
CONFIRM_RE = re.compile(r"\{\s*<cr>[^}]*\}:\s*$|\(y/n\)\[?n?\]?:?\s*$", re.IGNORECASE)
MORE_RE = re.compile(r"-+\s*More\s*\(?.*?-+\s*$|---- More ----\s*$")
USER_RE = re.compile(r"(user\s*name|login|username)\s*:\s*$", re.IGNORECASE)
PASS_RE = re.compile(r"password\s*:\s*$", re.IGNORECASE)
DENIED_RE = re.compile(r"(authentication fail|username or password invalid|login incorrect|access denied)",
                       re.IGNORECASE)
ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")

# Telnet: comandos de negociação (IAC) que o servidor manda
IAC, DONT, DO, WONT, WILL, SB, SE = 255, 254, 253, 252, 251, 250, 240


class CliError(Exception):
    pass


class CliSession:
    def __init__(self, host: str, port: int | None, protocol: str, user: str, password: str, timeout: float = 20.0):
        self.host, self.protocol = host, protocol
        self.port = port or (22 if protocol == "ssh" else 23)
        self.user, self.password, self.timeout = user, password, timeout
        self._reader = self._writer = self._conn = None
        self._buf = ""

    # ------------------------------------------------------------ conexão

    async def __aenter__(self) -> "CliSession":
        try:
            await asyncio.wait_for(self._open(), self.timeout)
        except asyncio.TimeoutError:
            await self.close()
            raise CliError(f"a OLT não respondeu no {self.protocol.upper()} {self.host}:{self.port}") from None
        except OSError as e:
            await self.close()
            raise CliError(f"sem conexão {self.protocol.upper()} com {self.host}:{self.port} ({e.strerror or e})") from None
        return self

    async def __aexit__(self, *exc) -> None:
        await self.close()

    async def _open(self) -> None:
        if self.protocol == "ssh":
            import asyncssh
            try:
                self._conn = await asyncssh.connect(self.host, port=self.port, username=self.user, password=self.password,
                                                    known_hosts=None, client_keys=None,
                                                    connect_timeout=self.timeout)
            except asyncssh.PermissionDenied:
                raise CliError("a OLT recusou o usuário/senha da CLI (SSH)") from None
            except asyncssh.Error as e:
                raise CliError(f"erro no SSH: {e}") from None
            self._writer, self._reader, _ = await self._conn.open_session(term_type="vt100", term_size=(200, 50))
        else:
            self._reader, self._writer = await asyncio.open_connection(self.host, self.port)
            await self._telnet_login()
        await self._until_prompt()

    async def _telnet_login(self) -> None:
        text = await self._read_until(lambda t: USER_RE.search(t) or PROMPT_RE.search(t))
        if PROMPT_RE.search(text) and not USER_RE.search(text):
            self._buf = text
            return
        self._send(self.user)
        await self._read_until(lambda t: PASS_RE.search(t))
        self._send(self.password)
        text = await self._read_until(lambda t: PROMPT_RE.search(t) or DENIED_RE.search(t) or USER_RE.search(t))
        if DENIED_RE.search(text) or USER_RE.search(text):
            raise CliError("a OLT recusou o usuário/senha da CLI (Telnet)")
        self._buf = text

    async def close(self) -> None:
        try:
            if self._writer is not None:
                self._writer.close()
            if self._conn is not None:
                self._conn.close()
                await self._conn.wait_closed()
        except Exception:  # noqa: BLE001 - fechar nunca derruba o coletor
            pass

    # ------------------------------------------------------------ leitura e escrita

    def _send(self, line: str) -> None:
        data = line + ("\n" if self.protocol == "ssh" else "\r\n")
        self._writer.write(data if self.protocol == "ssh" else data.encode())

    async def _chunk(self) -> str:
        data = await self._reader.read(4096)
        if not data:
            raise CliError("a OLT fechou a conexão")
        if isinstance(data, bytes):
            data = self._telnet_filter(data)
        return ANSI_RE.sub("", data).replace("\r", "")

    def _telnet_filter(self, data: bytes) -> str:
        """Tira a negociação Telnet (recusa tudo: só texto puro)."""
        out, i = bytearray(), 0
        while i < len(data):
            b = data[i]
            if b == IAC and i + 1 < len(data):
                cmd = data[i + 1]
                if cmd in (DO, DONT, WILL, WONT) and i + 2 < len(data):
                    reply = WONT if cmd in (DO, DONT) else DONT
                    self._writer.write(bytes([IAC, reply, data[i + 2]]))
                    i += 3
                    continue
                if cmd == SB:
                    end = data.find(bytes([IAC, SE]), i)
                    i = len(data) if end < 0 else end + 2
                    continue
                i += 2
                continue
            out.append(b)
            i += 1
        return out.decode(errors="replace")

    async def _read_until(self, done) -> str:
        text = self._buf
        self._buf = ""
        while not done(text):
            text += await asyncio.wait_for(self._chunk(), self.timeout)
        return text

    async def _until_prompt(self) -> str:
        text = self._buf
        self._buf = ""
        handled = 0                       # até onde as perguntas (More, <cr>) já foram respondidas
        while True:
            tail = text[max(handled, len(text) - 200):]
            if MORE_RE.search(tail):
                text = text[:handled] + MORE_RE.sub("", text[handled:])
                handled = len(text)
                self._writer.write(" " if self.protocol == "ssh" else b" ")
            elif CONFIRM_RE.search(tail):
                self._send("")
                handled = len(text)
            elif PROMPT_RE.search(tail) or (handled == 0 and PASS_RE.search(tail)):
                return text          # "Password:" do enable (Fiberhome: EN) também encerra o comando
            try:
                text += await asyncio.wait_for(self._chunk(), self.timeout)
            except asyncio.TimeoutError:
                raise CliError(f"a OLT não respondeu ao comando (aguardando o prompt): {tail.strip()[-80:]}") from None

    async def run(self, command: str) -> str:
        """Manda um comando e devolve a resposta (sem o eco e sem o prompt)."""
        self._send(command)
        text = await self._until_prompt()
        lines = text.split("\n")
        if lines and command.strip() and command.strip() in lines[0]:
            lines = lines[1:]                                   # eco do comando
        if lines and PROMPT_RE.search(lines[-1]):
            lines = lines[:-1]                                  # o prompt
        return "\n".join(lines).strip("\n")
