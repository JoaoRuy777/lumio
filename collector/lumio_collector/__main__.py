"""Coletor da Lumio.

    python -m lumio_collector run --config config/coletor-exemplo.yaml   # OLTs do YAML
    LUMIO_API_URL=http://localhost:8000 LUMIO_SERVICE_TOKEN=... python -m lumio_collector run-api
    python -m lumio_collector probe 127.0.0.1:16101 --community public
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import os

import yaml

from .acs import AcsSync
from .commands import CommandRunner
from .poller import OltConfig, OltWorker, probe
from .registry import ApiRegistry, parse_shard
from .sink import RedisStreamSink, StdoutSink
from .snmp import SnmpClient, SnmpError, Target
from .traps import start_trap_receiver


async def run(config_path: str) -> None:
    with open(config_path, encoding="utf-8") as f:
        cfg = yaml.safe_load(f)
    redis_url = os.environ.get("REDIS_URL") or cfg.get("redis_url")
    sink = RedisStreamSink(redis_url) if redis_url else StdoutSink()
    defaults = cfg.get("defaults", {})
    client = SnmpClient()
    workers = [OltWorker(OltConfig(**{**defaults, **o}), client, sink) for o in cfg["olts"]]
    host, _, port = cfg.get("trap_listen", "0.0.0.0:1162").rpartition(":")
    await start_trap_receiver(workers, host, int(port))
    for w in workers:
        w.start()
    logging.getLogger("lumio_collector").info("coletando %d OLT(s)", len(workers))
    await asyncio.Event().wait()


async def run_api(api_url: str, token: str, trap_listen: str, interval: float, shard: str | None = None) -> None:
    """OLTs vindas do cadastro na API, atualizadas a cada `interval` segundos.

    Com shard "i/n", coleta só a sua fatia das OLTs. Traps, comandos (reiniciar ONU,
    migração) e o ACS ficam só com o coletor 1: os outros só fazem a coleta periódica."""
    part = parse_shard(shard)
    redis_url = os.environ.get("REDIS_URL")
    sink = RedisStreamSink(redis_url) if redis_url else StdoutSink()
    client = SnmpClient()
    main_one = part[0] == 1
    receiver = None
    if main_one:
        host, _, port = trap_listen.rpartition(":")
        receiver = await start_trap_receiver([], host, int(port))
    registry = ApiRegistry(api_url, token, client, sink, receiver, interval=interval, shard=part)
    tasks = [registry.run()]
    if main_one:
        tasks.append(CommandRunner(api_url, token, client, redis_url).run())   # reiniciar ONU pedido no painel
        tasks.append(AcsSync(api_url, token, sink).run())                      # CPEs do ACS TR-069 de cada provedor
    logging.getLogger("lumio_collector").info("lendo OLTs de %s a cada %.0f s (coletor %d de %d)",
                                              api_url, interval, *part)
    await asyncio.gather(*tasks)


async def run_probe(address: str, community: str) -> int:
    host, _, port = address.rpartition(":") if ":" in address else (address, "", "161")
    client = SnmpClient()
    try:
        result = await probe(client, Target(host, int(port), community))
    except SnmpError as e:
        result = {"ok": False, "error": f"sem resposta SNMP: {e}"}
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result["ok"] else 1


def main() -> None:
    ap = argparse.ArgumentParser(description="Coletor SNMP da Lumio")
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run", help="coleta contínua das OLTs do arquivo de configuração")
    r.add_argument("--config", default="config/coletor-exemplo.yaml")
    a = sub.add_parser("run-api", help="coleta contínua das OLTs cadastradas na API")
    a.add_argument("--api-url", default=os.environ.get("LUMIO_API_URL", "http://localhost:8000"))
    a.add_argument("--trap-listen", default="0.0.0.0:1162")
    a.add_argument("--interval", type=float, default=30.0, help="segundos entre leituras do cadastro")
    a.add_argument("--shard", default=os.environ.get("LUMIO_COLLECTOR_SHARD"),
                   help="fatia das OLTs deste coletor, i/n (ex.: 2/4); vazio = todas")
    p = sub.add_parser("probe", help="testa a conexão com uma OLT (o mesmo do botão Testar conexão)")
    p.add_argument("address", help="host[:porta]")
    p.add_argument("--community", default="public")
    args = ap.parse_args()

    # Logs vão para stderr; stdout fica só com os registros JSON
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    if args.cmd == "run":
        asyncio.run(run(args.config))
    elif args.cmd == "run-api":
        token = os.environ.get("LUMIO_SERVICE_TOKEN")
        if not token:
            raise SystemExit("defina LUMIO_SERVICE_TOKEN")
        asyncio.run(run_api(args.api_url, token, args.trap_listen, args.interval, args.shard))
    else:
        raise SystemExit(asyncio.run(run_probe(args.address, args.community)))


if __name__ == "__main__":
    main()
