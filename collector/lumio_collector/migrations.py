"""Executa as migrações na OLT: provisiona cada ONU na OLT de destino (e, se pedido,
tira da origem depois que ela chegou), pela linha de comando (SSH ou Telnet).

Os pedidos vêm da API com os comandos já preenchidos (script do fabricante, cadastrado
em "Scripts de OLT"); uma conexão por OLT a cada rodada.
"""

from __future__ import annotations

import logging
from itertools import groupby

import httpx

from .cli import CliError, CliSession

log = logging.getLogger("lumio_collector.migrations")


def error_in(output: str, patterns: list[str], ignore: list[str]) -> str | None:
    """A primeira linha da resposta com um texto de erro do script (None: a OLT aceitou).

    `ignore`: ao tirar da origem, erros que não contam ("não existe": alguém já tirou).
    """
    pats = [p.lower() for p in patterns]
    skip = [p.lower() for p in ignore]
    for line in output.splitlines():
        low = line.lower()
        if any(p in low for p in pats) and not any(p in low for p in skip):
            return line.strip()
    return None


class MigrationExecutor:
    def __init__(self, api_url: str, token: str, http: httpx.AsyncClient, timeout: float = 20.0):
        base = api_url.rstrip("/") + "/api/internal/collector/migrations"
        self.claim_url = base + "/claim"
        self.result_url = base + "/items/{id}/result"
        self.headers = {"X-Service-Token": token}
        self.http = http
        self.timeout = timeout

    async def run_once(self) -> int:
        resp = await self.http.post(self.claim_url, headers=self.headers)
        resp.raise_for_status()
        items = resp.json()
        key = lambda i: (i["olt_id"], i["action"])        # noqa: E731
        for _, group in groupby(sorted(items, key=key), key=key):
            await self._olt(list(group))
        return len(items)

    async def _olt(self, items: list[dict]) -> None:
        """Uma conexão por OLT; os comandos já vêm preenchidos pela API (script do fabricante)."""
        first = items[0]
        try:
            async with CliSession(first["host"], first.get("cli_port"), first["cli_protocol"], first["cli_user"],
                                  first["cli_password"], timeout=self.timeout) as cli:
                for c in first["session_start"]:
                    await cli.run(c)
                for n, item in enumerate(items):
                    try:
                        ok, error, output = await self._item(cli, item)
                    except CliError as e:          # a conexão caiu: o resto fica para a próxima rodada
                        await self._result(item, False, str(e), "")
                        for rest in items[n + 1:]:
                            await self._result(rest, False, f"conexão com a OLT caiu: {e}", "")
                        return
                    await self._result(item, ok, error, output)
                    if not ok:
                        for c in item["recover"]:
                            await cli.run(c)
        except CliError as e:
            for i in items:
                await self._result(i, False, str(e), "")

    async def _item(self, cli: CliSession, item: dict) -> tuple[bool, str | None, str]:
        removing = item["action"] == "remove"
        transcript = []
        for command in item["commands"]:
            out = await cli.run(command)
            transcript.append(f"> {command}\n{out}".rstrip())
            if error := error_in(out, item["error_patterns"], item["ignore_patterns"] if removing else []):
                return False, f"{' '.join(command.split()[:2])}: {error}", "\n".join(transcript)
        log.info("%s %s na %s %s ONU %s (script %s): ok", "retirada" if removing else "provisionada", item["serial"],
                 item["olt_name"], item["pon"], item["onu_index"], item["script_name"])
        return True, None, "\n".join(transcript)

    async def _result(self, item: dict, ok: bool, error: str | None, output: str) -> None:
        if not ok:
            log.warning("migração %s, %s %s: %s", item["migration_name"], item["action"], item["serial"], error)
        try:
            r = await self.http.post(self.result_url.format(id=item["id"]), headers=self.headers,
                                     json={"action": item["action"], "ok": ok, "error": error, "output": output[-4000:]})
            r.raise_for_status()
        except httpx.HTTPError as e:
            log.warning("não consegui informar o resultado da ONU %s: %s", item["serial"], e)
