"""Comandos pedidos no painel (reiniciar ONU), executados aqui porque o coletor é
quem está na rede do provedor e alcança as OLTs.

A API avisa pelo Redis (lista lumio:commands:wake) que há comando novo; o coletor
espera nela (BLPOP) e, a cada aviso ou a cada `interval` segundos (varredura, caso
um aviso se perca ou não haja Redis), pega os pendentes na API, manda à OLT por
SNMP e devolve o resultado.
"""

from __future__ import annotations

import asyncio
import logging

import httpx

from .poller import SYS_OBJECT_ID
from .snmp import SnmpClient, SnmpError, Target
from .vendors import DRIVERS, detect

log = logging.getLogger("lumio_collector.commands")

WAKE_KEY = "lumio:commands:wake"


class CommandRunner:
    def __init__(self, api_url: str, token: str, client: SnmpClient, redis_url: str | None = None,
                 interval: float = 15.0, http: httpx.AsyncClient | None = None, timeout: float = 3.0):
        base = api_url.rstrip("/") + "/api/internal/collector/commands"
        self.claim_url = base + "/claim"
        self.result_url = base + "/{id}/result"
        self.headers = {"X-Service-Token": token}
        self.client = client
        self.interval = interval
        self.timeout = timeout
        self.http = http or httpx.AsyncClient(timeout=15)
        from .migrations import MigrationExecutor
        self.migrations = MigrationExecutor(api_url, token, self.http)     # migração de OLT/PON pela CLI
        self.redis = None
        if redis_url:
            import redis.asyncio as redis
            self.redis = redis.from_url(redis_url, socket_timeout=interval + 10, socket_connect_timeout=10,
                                        socket_keepalive=True, health_check_interval=30)

    async def execute(self, cmd: dict) -> tuple[bool, str | None]:
        target = Target(cmd["host"], cmd["snmp_port"], cmd["community"], self.timeout, 1)
        try:
            driver = DRIVERS.get(cmd.get("vendor") or "")
            if driver is None:
                sys_oid = (await self.client.get(target, SYS_OBJECT_ID))[SYS_OBJECT_ID]
                driver = detect(tuple(sys_oid))
            if driver is None or not hasattr(driver, "reboot_onu"):
                return False, "fabricante da OLT sem suporte a reinício"
            await driver.reboot_onu(self.client, target, cmd["pon"], cmd["onu_index"])
            return True, None
        except SnmpError as e:
            msg = str(e)
            if "noAccess" in msg or "notWritable" in msg or "authorization" in msg.lower():
                msg = f"a OLT recusou o comando ({msg}); confira a community de escrita no cadastro da OLT"
            elif "timeout" in msg.lower() or "No SNMP response" in msg:
                msg = "a OLT não respondeu (sem resposta SNMP)"
            return False, msg
        except Exception as e:  # noqa: BLE001 - qualquer falha vira resultado, o coletor segue
            log.exception("comando %s falhou", cmd.get("id"))
            return False, f"erro no coletor: {type(e).__name__}"

    async def run_once(self) -> int:
        """Pega os pendentes, executa e devolve o resultado. Retorna quantos executou."""
        resp = await self.http.post(self.claim_url, headers=self.headers)
        resp.raise_for_status()
        commands = resp.json()
        for cmd in commands:
            ok, error = await self.execute(cmd)
            log.info("%s da ONU %s (%s %s #%s): %s", cmd["action"], cmd.get("serial"), cmd["olt_name"], cmd["pon"],
                     cmd["onu_index"], "ok" if ok else error)
            try:
                r = await self.http.post(self.result_url.format(id=cmd["id"]), headers=self.headers,
                                         json={"ok": ok, "error": error})
                r.raise_for_status()
            except httpx.HTTPError as e:
                log.warning("não consegui informar o resultado do comando %s: %s", cmd["id"], e)
        return len(commands)

    async def wait(self) -> None:
        if self.redis is None:
            await asyncio.sleep(self.interval)
            return
        try:
            await self.redis.blpop([WAKE_KEY], timeout=self.interval)
            await self.redis.delete(WAKE_KEY)        # vários avisos juntos: uma busca só
        except Exception as e:  # noqa: BLE001 - Redis fora: cai na varredura
            log.warning("Redis indisponível para os comandos (%s); varrendo a cada %.0f s", e, self.interval)
            await asyncio.sleep(self.interval)

    async def run(self) -> None:
        while True:
            try:
                await self.run_once()
            except (httpx.HTTPError, ValueError, KeyError) as e:
                log.warning("não consegui buscar comandos na API: %s", e)
            try:
                await self.migrations.run_once()
            except (httpx.HTTPError, ValueError, KeyError) as e:
                log.warning("não consegui buscar as migrações na API: %s", e)
            await self.wait()

    async def close(self) -> None:
        await self.http.aclose()
        if self.redis is not None:
            await self.redis.aclose()
