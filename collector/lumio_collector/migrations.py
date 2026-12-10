"""Executa as migrações na OLT: provisiona cada ONU na OLT de destino (e, se pedido,
tira da origem depois que ela chegou), pela linha de comando (SSH ou Telnet).

Os pedidos vêm da API (lumio_claim_migration_items) junto com os comandos de
reinício; uma conexão por OLT a cada rodada.
"""

from __future__ import annotations

import logging
from itertools import groupby

import httpx

from .cli import CliError, CliSession
from .vendors import huawei_cli

log = logging.getLogger("lumio_collector.migrations")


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
        first = items[0]
        if (first.get("vendor") or "huawei") != "huawei":
            for i in items:
                await self._result(i, False, f"execução pela CLI ainda só para Huawei (OLT {first['olt_name']})", "")
            return
        if not first.get("cli_user") or not first.get("cli_password"):
            for i in items:
                await self._result(i, False, f"cadastre o acesso SSH/Telnet da OLT {first['olt_name']} (OLTs > editar)", "")
            return
        try:
            async with CliSession(first["host"], first.get("cli_port"), first["cli_protocol"], first["cli_user"],
                                  first["cli_password"], timeout=self.timeout) as cli:
                for c in huawei_cli.SESSION_START:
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
                        for c in huawei_cli.RECOVER:
                            await cli.run(c)
        except CliError as e:
            for i in items:
                await self._result(i, False, str(e), "")

    async def _item(self, cli: CliSession, item: dict) -> tuple[bool, str | None, str]:
        removing = item["action"] == "remove"
        try:
            commands = huawei_cli.remove(item) if removing else huawei_cli.provision(item)
        except ValueError as e:
            return False, str(e), ""
        transcript = []
        for command in commands:
            out = await cli.run(command)
            transcript.append(f"> {command}\n{out}".rstrip())
            if error := huawei_cli.error_in(out, removing=removing):
                return False, f"{command.split()[0]} {command.split()[1]}: {error}", "\n".join(transcript)
        log.info("%s %s na %s %s ONU %s: ok", "retirada" if removing else "provisionada", item["serial"],
                 item["olt_name"], item["pon"], item["onu_index"])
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
