"""Leitura das CPEs no ACS TR-069 de cada provedor (rota /api/integration/cpes do ACS).

O ACS fica na rede do provedor, como as OLTs: quem o alcança é o coletor. A cada
`interval` segundos, para cada provedor com a API do ACS configurada na Lumio, pede ao
ACS só o que mudou desde a última leitura (Inform, leitura da árvore, cadastro) e manda
cada CPE ao worker (registro "cpe"). A cada `full_every` segundos lê tudo de novo, para
pegar CPEs que pararam de falar e para contar o total.

O resultado (deu certo ou o erro) volta para a API e aparece em Minha conta -> ACS.
"""

from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass, field

import httpx

from .poller import now
from .sink import Sink

log = logging.getLogger("lumio_collector.acs")

PAGE = 200
OVERLAP_S = 120          # relê um pouco antes da última leitura (relógios e escritas em andamento)


@dataclass
class AcsState:
    access: tuple[str, str, str]        # url, usuário, senha: mudou = recomeça do zero
    since: float | None = None          # "now" do ACS na última leitura com sucesso
    full_at: float = 0.0                # monotonic da última leitura completa
    failures: int = field(default=0)


class AcsSync:
    def __init__(self, api_url: str, token: str, sink: Sink, interval: float = 60.0, full_every: float = 3600.0,
                 http: httpx.AsyncClient | None = None, acs_http: httpx.AsyncClient | None = None):
        base = api_url.rstrip("/") + "/api/internal/collector/acs"
        self.list_url = base
        self.status_url = base + "/{tenant}/status"
        self.headers = {"X-Service-Token": token}
        self.sink = sink
        self.interval = interval
        self.full_every = full_every
        self.http = http or httpx.AsyncClient(timeout=15)
        self.acs_http = acs_http or httpx.AsyncClient(timeout=30)
        self.state: dict[str, AcsState] = {}

    async def sync_tenant(self, cfg: dict) -> int:
        """Lê o ACS de um provedor e publica as CPEs. Retorna quantas publicou."""
        tenant = cfg["tenant_id"]
        access = (cfg["url"].rstrip("/"), cfg["username"], cfg["password"])
        st = self.state.get(tenant)
        if st is None or st.access != access:
            st = self.state[tenant] = AcsState(access)
        full = st.since is None or time.monotonic() - st.full_at >= self.full_every
        params: dict = {"limit": PAGE}
        if not full:
            params["since"] = st.since - OVERLAP_S
        url, auth = access[0] + "/api/integration/cpes", (access[1], access[2])
        offset, published, acs_now, total = 0, 0, None, 0
        while True:
            resp = await self.acs_http.get(url, params={**params, "offset": offset}, auth=auth)
            resp.raise_for_status()
            data = resp.json()
            acs_now = acs_now or data["now"]
            total = data["total"]
            for item in data["items"]:
                await self.sink.publish({"type": "cpe", "tenant_id": tenant, "ts": now(), "source": "acs", "cpe": item})
            published += len(data["items"])
            offset += len(data["items"])
            if not data["items"] or offset >= total:
                break
        st.since = acs_now
        if full:
            st.full_at = time.monotonic()
        await self._report(tenant, True, None, total if full else None)
        log.info("ACS do provedor %s: %d CPE(s) %s", tenant, published, "(leitura completa)" if full else "alteradas")
        return published

    async def _report(self, tenant: str, ok: bool, error: str | None, count: int | None) -> None:
        try:
            r = await self.http.post(self.status_url.format(tenant=tenant), headers=self.headers,
                                     json={"ok": ok, "error": error, "count": count})
            r.raise_for_status()
        except httpx.HTTPError as e:
            log.warning("não consegui informar o resultado da leitura do ACS: %s", e)

    async def run_once(self) -> None:
        resp = await self.http.get(self.list_url, headers=self.headers)
        resp.raise_for_status()
        configs = resp.json()
        for tenant in set(self.state) - {c["tenant_id"] for c in configs}:
            del self.state[tenant]               # integração desligada
        for cfg in configs:
            try:
                await self.sync_tenant(cfg)
            except Exception as e:  # noqa: BLE001 - um ACS fora não para os outros
                msg = explain(e, cfg["url"])
                log.warning("ACS do provedor %s: %s", cfg["tenant_id"], msg)
                await self._report(cfg["tenant_id"], False, msg, None)

    async def run(self) -> None:
        while True:
            try:
                await self.run_once()
            except (httpx.HTTPError, ValueError, KeyError) as e:
                log.warning("não consegui ler a configuração do ACS na API: %s", e)
            await asyncio.sleep(self.interval)

    async def close(self) -> None:
        await self.http.aclose()
        await self.acs_http.aclose()


def explain(e: Exception, url: str) -> str:
    """Erro em português para o admin ver em Minha conta."""
    if isinstance(e, httpx.HTTPStatusError):
        code = e.response.status_code
        if code in (401, 403):
            return "o ACS recusou o usuário ou a senha da API"
        if code == 404:
            return f"{url} não tem a API de integração (atualize o ACS ou confira o endereço)"
        return f"o ACS respondeu com erro HTTP {code}"
    if isinstance(e, httpx.TimeoutException):
        return f"o ACS em {url} não respondeu a tempo"
    if isinstance(e, httpx.HTTPError):
        return f"não consegui conectar no ACS em {url}"
    if isinstance(e, (ValueError, KeyError)):
        return "resposta inesperada do ACS (é o ACS TR-069 da Lumio?)"
    return f"erro no coletor: {type(e).__name__}"
