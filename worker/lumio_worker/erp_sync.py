"""Clientes sincronizados da API de conexões do ERP do provedor.

Roda no notificador, numa tarefa à parte (a leitura leva alguns segundos e não pode
atrasar os alertas). A cada CHECK_EVERY_S procura os provedores com a integração
ligada e com sincronização vencida (1 h depois da última, 15 min depois de uma falha,
ou na hora, se alguém clicou "Sincronizar agora") e, para cada um:

1. lê a lista de conexões (GET no endereço configurado, headers Usuario/Senha/Token);
   o formato é o do connections_maps.php da Way: {"conexoes": [{equipment_serial_number,
   nome, contract_id, street, ..., lat, lng, v_status}, ...]};
2. monta um cliente por serial (normalizado como o coletor grava: HWTC1A2B3C4D), sem os
   contratos cancelados; serial repetido fica com o contrato Normal modificado por último;
3. grava tudo numa transação: atualiza só o que o ERP traz (telefone, plano e "não
   enviar WhatsApp" completados por CSV ficam), segue o cliente quando a ONU do contrato
   é trocada e remove os clientes do ERP que sumiram da lista;
4. liga o cliente à CTO cujo nome é o splitter_name da conexão (a CTO precisa estar
   cadastrada na Lumio) e à porta splitter_port. Porta vale o que o ERP diz: quem a ocupava
   na Lumio (por CSV, ou cliente que trocou de porta) fica sem porta. Duas conexões do ERP
   na mesma CTO e porta: o ERP não muda a porta de nenhuma delas. Sem porta no ERP, a porta que o cliente
   tinha fica, a não ser que ele tenha mudado de CTO. Sem splitter_name ou sem a CTO na
   Lumio, a CTO e a porta que o cliente já tinha ficam;
5. grava o PPPoE (username) e onde o ERP diz que o cliente está ligado: OLT (nome do ponto
   de acesso), slot e porta PON. São campos só do ERP, sempre com o valor da última leitura
   (o painel compara com a posição coletada e mostra os cadastros divergentes).

Só lê: nunca escreve no ERP. Senha e token não vão para logs nem para a mensagem de erro.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone

import asyncpg
import httpx
from cryptography.fernet import Fernet

from .notify import DeliveryError, PermanentError, check_webhook_url

log = logging.getLogger("lumio_worker.erp_sync")

CHECK_EVERY_S = 30
SYNC_EVERY = "1 hour"
RETRY_AFTER = "15 minutes"
TIMEOUT_S = 180
MAX_BYTES = 300 * 1024 * 1024        # 80 mil conexões dão ~64 MB
SHRINK_GUARD = 0.5                   # lista com menos da metade dos clientes de antes: não aplica

CANCELLED = {"cancelado", "encerrado"}

DUE_SQL = f"""
SELECT id, name, erp_api_url, erp_api_user, erp_api_password_enc, erp_api_token_enc
FROM tenants
WHERE erp_api_url IS NOT NULL AND erp_api_user IS NOT NULL
  AND erp_api_password_enc IS NOT NULL AND erp_api_token_enc IS NOT NULL
  AND (erp_sync_tried_at IS NULL
       OR erp_sync_requested_at > erp_sync_tried_at
       OR erp_sync_tried_at < now() - CASE WHEN erp_sync_error IS NULL THEN interval '{SYNC_EVERY}'
                                          ELSE interval '{RETRY_AFTER}' END)
ORDER BY erp_sync_tried_at NULLS FIRST
"""

_HEX_SERIAL = re.compile(r"^[0-9A-F]{16}$")
_VENDOR = re.compile(r"^[A-Z]{4}$")


def normalize_serial(raw) -> str | None:
    """'hwtc-1a2b3c4d' e '485754431A2B3C4D' -> 'HWTC1A2B3C4D' (como o coletor grava)."""
    s = re.sub(r"[^0-9A-Za-z]", "", str(raw or "")).upper()
    if _HEX_SERIAL.match(s):
        try:
            vendor = bytes.fromhex(s[:8]).decode("ascii")
        except UnicodeDecodeError:
            vendor = ""
        if _VENDOR.match(vendor):
            s = vendor + s[8:]
    return s if len(s) >= 6 else None


def parse_coord(raw, lo: float, hi: float) -> float | None:
    """'-22,2140' -> -22.214; vazio, zero ou fora do intervalo -> None."""
    if raw is None or raw == "":
        return None
    try:
        v = float(str(raw).strip().replace(",", "."))
    except ValueError:
        return None
    return v if lo <= v <= hi and v != 0 else None


def _text(value, limit: int = 200) -> str | None:
    s = " ".join(str(value).split()) if value is not None else ""
    return s[:limit] or None


def parse_port(raw) -> int | None:
    """splitter_port do ERP: 7 ou '7' -> 7; vazio, zero ou fora de 1..128 -> None."""
    try:
        v = int(str(raw).strip())
    except (TypeError, ValueError):
        return None
    return v if 1 <= v <= 128 else None


def parse_index(raw) -> int | None:
    """slot_olt / port_olt do ERP: 0..127 (Huawei conta a porta a partir de 0); vazio ou fora -> None."""
    try:
        v = int(str(raw).strip())
    except (TypeError, ValueError):
        return None
    return v if 0 <= v <= 127 else None


def _address(c: dict) -> str | None:
    street = _text(c.get("street"))
    if not street:
        return None
    number = _text(c.get("street_number"))
    complement = _text(c.get("address_complement"))
    out = f"{street}, {number}" if number else street
    return _text(f"{out} - {complement}" if complement else out)


@dataclass
class Batch:
    customers: dict[str, dict] = field(default_factory=dict)   # serial -> cliente
    fetched: int = 0
    cancelled: int = 0
    no_serial: int = 0
    duplicates: int = 0
    no_coords: int = 0
    with_cto: int = 0                 # com splitter_name (nome da CTO) no ERP
    with_pppoe: int = 0
    issues: list[dict] = field(default_factory=list)   # conexões que ficaram de fora (vão para erp_issues)


def _issue(kind: str, c: dict, detail: str | None = None) -> dict:
    return {
        "kind": kind, "code": _text(c.get("contract_id"), 60), "name": _text(c.get("nome")),
        "serial": _text(c.get("equipment_serial_number"), 60), "city": _text(c.get("city")),
        "district": _text(c.get("neighborhood")), "cto": _text(c.get("splitter_name"), 60),
        "cto_port": parse_port(c.get("splitter_port")), "detail": detail,
    }


def build_customers(conexoes: list[dict]) -> Batch:
    """Conexões do ERP -> um cliente por serial."""
    b = Batch(fetched=len(conexoes))
    rank: dict[str, tuple] = {}
    seen: dict[str, list[dict]] = {}          # serial -> conexões com ele (para listar os repetidos)
    for c in conexoes:
        if not isinstance(c, dict):
            b.no_serial += 1
            continue
        if str(c.get("v_status") or "").strip().lower() in CANCELLED:
            b.cancelled += 1
            continue
        serial = normalize_serial(c.get("equipment_serial_number"))
        name = _text(c.get("nome"))
        if not serial or not name:
            b.no_serial += 1
            raw = _text(c.get("equipment_serial_number"))
            b.issues.append(_issue("no_serial", c, "sem nome do cliente" if serial
                                   else f"serial inválido ({raw})" if raw else "sem serial da ONU"))
            continue
        seen.setdefault(serial, []).append(c)
        key = (str(c.get("v_status") or "").strip().lower() == "normal", str(c.get("modified") or c.get("created") or ""))
        if serial in rank:
            b.duplicates += 1
            if key <= rank[serial]:
                continue
        rank[serial] = key
        lat, lon = parse_coord(c.get("lat"), -90, 90), parse_coord(c.get("lng"), -180, 180)
        if lat is None or lon is None:
            lat = lon = None
        b.customers[serial] = {
            "serial": serial, "name": name,
            "code": _text(c.get("contract_id"), 60),
            "address": _address(c),
            "district": _text(c.get("neighborhood")),
            "city": _text(c.get("city")),
            "lat": lat, "lon": lon,
            "cto": _text(c.get("splitter_name"), 60),
            "cto_port": parse_port(c.get("splitter_port")),
            "pppoe": _text(c.get("username"), 100),
            "erp_olt": _text(c.get("authentication_access_point_name")),
            "erp_slot": parse_index(c.get("slot_olt")),
            "erp_pon": parse_index(c.get("port_olt")),
        }
    for serial, conns in seen.items():
        if len(conns) < 2:
            continue
        kept = b.customers[serial]["code"]
        for c in conns:
            if _text(c.get("contract_id"), 60) != kept or kept is None:
                b.issues.append(_issue("duplicate_serial", c, f"o serial {serial} ficou com o contrato {kept or '?'}"
                                       f" ({len(conns)} contratos com ele)"))
    b.no_coords = sum(1 for x in b.customers.values() if x["lat"] is None)
    b.with_cto = sum(1 for x in b.customers.values() if x["cto"])
    b.with_pppoe = sum(1 for x in b.customers.values() if x["pppoe"])
    return b


COLUMNS = ("serial", "code", "name", "address", "district", "city", "lat", "lon", "cto", "cto_port",
           "pppoe", "erp_olt", "erp_slot", "erp_pon")

# Porta só conta com a CTO cadastrada; mesma CTO e porta em duas conexões: o ERP não muda a porta delas.
STAGE_PORT_SQL = """
WITH resolved AS (
    SELECT s.serial, t.id AS cto_id, s.cto_port FROM erp_stage s
    LEFT JOIN ctos t ON t.tenant_id = $1 AND t.name = s.cto
), dup AS (
    SELECT cto_id, cto_port FROM resolved WHERE cto_id IS NOT NULL AND cto_port IS NOT NULL
    GROUP BY 1, 2 HAVING count(*) > 1
)
UPDATE erp_stage s SET cto_id = r.cto_id, erp_port = r.cto_port,
    cto_port = CASE WHEN r.cto_id IS NULL OR EXISTS (
                        SELECT 1 FROM dup d WHERE d.cto_id = r.cto_id AND d.cto_port = r.cto_port)
                    THEN NULL ELSE r.cto_port END
FROM resolved r WHERE r.serial = s.serial
"""

# Libera as portas que o ERP dá a outro cliente antes do upsert (o índice único de CTO e
# porta é checado linha a linha: dois clientes que trocam de porta colidiriam).
FREE_PORTS_SQL = """
UPDATE customers c SET cto_port = NULL, updated_at = now()
FROM erp_stage s
WHERE c.tenant_id = $1 AND s.cto_port IS NOT NULL
  AND c.cto_id = s.cto_id AND c.cto_port = s.cto_port AND c.onu_serial <> s.serial
"""

# Contrato cuja ONU foi trocada: o serial antigo sumiu e o novo ainda não existe. Com um
# só de cada lado no contrato, o cliente segue para o serial novo (mantém telefone, CTO...).
MOVE_SQL = """
WITH gone AS (
    SELECT c.id, c.code FROM customers c
    WHERE c.tenant_id = $1 AND c.source = 'erp' AND c.code IS NOT NULL
      AND NOT EXISTS (SELECT 1 FROM erp_stage s WHERE s.serial = c.onu_serial)
), fresh AS (
    SELECT s.serial, s.code FROM erp_stage s
    WHERE s.code IS NOT NULL
      AND NOT EXISTS (SELECT 1 FROM customers c WHERE c.tenant_id = $1 AND c.onu_serial = s.serial)
), pairs AS (
    SELECT g.id, f.serial FROM gone g JOIN fresh f USING (code)
    WHERE (SELECT count(*) FROM gone g2 WHERE g2.code = g.code) = 1
      AND (SELECT count(*) FROM fresh f2 WHERE f2.code = g.code) = 1
)
UPDATE customers c SET onu_serial = p.serial, updated_at = now()
FROM pairs p WHERE c.id = p.id
"""

UPSERT_SQL = """
WITH up AS (
    INSERT INTO customers (tenant_id, onu_serial, code, name, address, district, city, lat, lon, cto_id,
                           cto_port, source, erp_seen_at, pppoe, erp_olt, erp_slot, erp_pon)
    SELECT $1, s.serial, s.code, s.name, s.address, s.district, s.city, s.lat, s.lon, s.cto_id, s.cto_port,
           'erp', $2, s.pppoe, s.erp_olt, s.erp_slot, s.erp_pon
    FROM erp_stage s
    ON CONFLICT (tenant_id, onu_serial) DO UPDATE SET
        code = coalesce(EXCLUDED.code, customers.code),
        name = EXCLUDED.name,
        address = coalesce(EXCLUDED.address, customers.address),
        district = coalesce(EXCLUDED.district, customers.district),
        city = coalesce(EXCLUDED.city, customers.city),
        lat = CASE WHEN EXCLUDED.lat IS NULL THEN customers.lat ELSE EXCLUDED.lat END,
        lon = CASE WHEN EXCLUDED.lat IS NULL THEN customers.lon ELSE EXCLUDED.lon END,
        cto_id = coalesce(EXCLUDED.cto_id, customers.cto_id),
        cto_port = CASE WHEN EXCLUDED.cto_port IS NOT NULL THEN EXCLUDED.cto_port
                        WHEN EXCLUDED.cto_id IS DISTINCT FROM customers.cto_id AND EXCLUDED.cto_id IS NOT NULL
                        THEN NULL ELSE customers.cto_port END,
        source = 'erp',
        erp_seen_at = EXCLUDED.erp_seen_at,
        pppoe = EXCLUDED.pppoe, erp_olt = EXCLUDED.erp_olt, erp_slot = EXCLUDED.erp_slot, erp_pon = EXCLUDED.erp_pon,
        updated_at = CASE
            WHEN (customers.code, customers.name, customers.address, customers.district, customers.city,
                  customers.lat, customers.lon, customers.cto_id, customers.cto_port, customers.source,
                  customers.pppoe, customers.erp_olt, customers.erp_slot, customers.erp_pon)
                 IS DISTINCT FROM
                 (coalesce(EXCLUDED.code, customers.code), EXCLUDED.name,
                  coalesce(EXCLUDED.address, customers.address), coalesce(EXCLUDED.district, customers.district),
                  coalesce(EXCLUDED.city, customers.city), coalesce(EXCLUDED.lat, customers.lat),
                  CASE WHEN EXCLUDED.lat IS NULL THEN customers.lon ELSE EXCLUDED.lon END,
                  coalesce(EXCLUDED.cto_id, customers.cto_id),
                  CASE WHEN EXCLUDED.cto_port IS NOT NULL THEN EXCLUDED.cto_port
                       WHEN EXCLUDED.cto_id IS DISTINCT FROM customers.cto_id AND EXCLUDED.cto_id IS NOT NULL
                       THEN NULL ELSE customers.cto_port END, 'erp',
                  EXCLUDED.pppoe, EXCLUDED.erp_olt, EXCLUDED.erp_slot, EXCLUDED.erp_pon)
            THEN now() ELSE customers.updated_at END
    RETURNING (xmax = 0) AS created
)
SELECT count(*) FILTER (WHERE created) AS created, count(*) FILTER (WHERE NOT created) AS updated FROM up
"""


ISSUE_COLUMNS = ("tenant_id", "kind", "code", "name", "serial", "city", "district", "cto", "cto_port", "detail",
                 "seen_at")

# Do que já foi gravado: CTO do ERP que não existe na Lumio e porta disputada por duas conexões.
STAGE_ISSUES_SQL = """
INSERT INTO erp_issues (tenant_id, kind, code, name, serial, city, district, cto, cto_port, detail, seen_at)
SELECT $1::uuid, 'cto_unknown', code, name, serial, city, district, cto, erp_port,
       'a CTO ' || cto || ' não está cadastrada na Lumio', $2::timestamptz
FROM erp_stage WHERE cto IS NOT NULL AND cto_id IS NULL
UNION ALL
SELECT $1::uuid, 'port_conflict', code, name, serial, city, district, cto, erp_port,
       'outra conexão do ERP usa a mesma porta ' || erp_port || ' da CTO ' || cto, $2::timestamptz
FROM erp_stage WHERE cto_id IS NOT NULL AND erp_port IS NOT NULL AND cto_port IS NULL
"""


async def save_issues(conn: asyncpg.Connection, tenant_id, batch: Batch, now: datetime) -> None:
    """Troca a lista de problemas do cadastro pela desta sincronização (mesma transação)."""
    await conn.execute("DELETE FROM erp_issues WHERE tenant_id = $1", tenant_id)
    if batch.issues:
        await conn.copy_records_to_table(
            "erp_issues", columns=ISSUE_COLUMNS,
            records=[(tenant_id, *(i[k] for k in ISSUE_COLUMNS[1:-1]), now) for i in batch.issues])
    await conn.execute(STAGE_ISSUES_SQL, tenant_id, now)


async def apply(pool: asyncpg.Pool, tenant_id, batch: Batch, now: datetime | None = None) -> dict:
    """Grava os clientes do ERP numa transação e devolve os números da sincronização."""
    now = now or datetime.now(timezone.utc)
    async with pool.acquire() as conn, conn.transaction():
        before = await conn.fetchval(
            "SELECT count(*) FROM customers WHERE tenant_id = $1 AND source = 'erp'", tenant_id)
        if before >= 100 and len(batch.customers) < before * SHRINK_GUARD:
            raise PermanentError(
                f"a lista veio com {len(batch.customers)} clientes, menos da metade dos {before} da última "
                "sincronização; por segurança nada foi alterado")
        await conn.execute(
            "CREATE TEMP TABLE erp_stage (serial text PRIMARY KEY, code text, name text, address text, "
            "district text, city text, lat double precision, lon double precision, cto text, cto_port integer, "
            "pppoe text, erp_olt text, erp_slot integer, erp_pon integer, cto_id uuid, erp_port integer) "
            "ON COMMIT DROP")
        await conn.copy_records_to_table(
            "erp_stage", columns=COLUMNS,
            records=[tuple(c[k] for k in COLUMNS) for c in batch.customers.values()])
        await conn.execute(STAGE_PORT_SQL, tenant_id)
        moved = int((await conn.execute(MOVE_SQL, tenant_id)).split()[-1])
        ports_freed = int((await conn.execute(FREE_PORTS_SQL, tenant_id)).split()[-1])
        counts = await conn.fetchrow(UPSERT_SQL, tenant_id, now)
        removed = int((await conn.execute(
            "DELETE FROM customers WHERE tenant_id = $1 AND source = 'erp' AND erp_seen_at IS DISTINCT FROM $2",
            tenant_id, now)).split()[-1])
        cto_linked, cto_missing, port_linked = await conn.fetchrow(
            "SELECT count(*) FILTER (WHERE cto_id IS NOT NULL), count(*) FILTER (WHERE cto IS NOT NULL AND cto_id IS NULL), "
            "count(*) FILTER (WHERE cto_port IS NOT NULL) FROM erp_stage")
        unmatched = await conn.fetchval(
            "SELECT count(*) FROM customers c WHERE c.tenant_id = $1 AND c.source = 'erp' "
            "AND NOT EXISTS (SELECT 1 FROM onus n WHERE n.tenant_id = c.tenant_id AND n.serial = c.onu_serial)",
            tenant_id)
        await save_issues(conn, tenant_id, batch, now)
    return {
        "fetched": batch.fetched, "customers": len(batch.customers),
        "created": counts["created"], "updated": counts["updated"], "moved": moved, "removed": removed,
        "cancelled": batch.cancelled, "no_serial": batch.no_serial, "duplicates": batch.duplicates,
        "no_coords": batch.no_coords, "unmatched": unmatched,
        "cto_linked": cto_linked, "cto_missing": cto_missing,
        "port_linked": port_linked, "ports_freed": ports_freed, "with_pppoe": batch.with_pppoe,
    }


class ErpSync:
    def __init__(self, pool: asyncpg.Pool, secret_key: str, *, allow_private: bool = False,
                 http: httpx.AsyncClient | None = None):
        self.pool = pool
        self.fernet = Fernet(secret_key.encode())
        self.allow_private = allow_private
        self.http = http or httpx.AsyncClient(timeout=TIMEOUT_S, follow_redirects=False)

    async def fetch(self, t: asyncpg.Record) -> list[dict]:
        url = t["erp_api_url"]
        await check_webhook_url(url, self.allow_private)
        headers = {
            "Usuario": t["erp_api_user"],
            "Senha": self.fernet.decrypt(t["erp_api_password_enc"].encode()).decode(),
            "Token": self.fernet.decrypt(t["erp_api_token_enc"].encode()).decode(),
            "Accept": "application/json",
        }
        try:
            async with self.http.stream("GET", url, headers=headers) as resp:
                if resp.status_code in (401, 403):
                    raise PermanentError(f"o ERP recusou o acesso (HTTP {resp.status_code}): confira usuário, senha e token")
                if resp.status_code != 200:
                    raise DeliveryError(f"o ERP respondeu HTTP {resp.status_code}")
                body = bytearray()
                async for chunk in resp.aiter_bytes():
                    body += chunk
                    if len(body) > MAX_BYTES:
                        raise PermanentError("resposta do ERP grande demais (mais de 300 MB)")
        except httpx.HTTPError as e:
            raise DeliveryError(f"falha ao falar com o ERP: {type(e).__name__}") from e
        try:
            data = json.loads(body)
        except ValueError as e:
            raise PermanentError("o ERP não respondeu JSON (confira o endereço)") from e
        del body
        conexoes = data.get("conexoes") if isinstance(data, dict) else None
        if not isinstance(conexoes, list):
            raise PermanentError("a resposta do ERP não tem a lista \"conexoes\" (confira o endereço)")
        return conexoes

    async def sync_tenant(self, t: asyncpg.Record) -> dict | None:
        await self.pool.execute("UPDATE tenants SET erp_sync_tried_at = now() WHERE id = $1", t["id"])
        try:
            conexoes = await self.fetch(t)
            batch = build_customers(conexoes)
            del conexoes
            stats = await apply(self.pool, t["id"], batch)
        except (DeliveryError, PermanentError) as e:
            await self._fail(t, str(e))
            return None
        except Exception as e:  # noqa: BLE001  (a mensagem pode ter dado de cliente: guarda só o tipo)
            log.exception("sincronização do ERP falhou (%s)", t["name"])
            await self._fail(t, f"erro inesperado ({type(e).__name__}); veja o log do notificador")
            return None
        await self.pool.execute(
            "UPDATE tenants SET erp_sync_at = now(), erp_sync_error = NULL, erp_sync_stats = $2 WHERE id = $1",
            t["id"], json.dumps(stats))
        # histórico, para a evolução da base na Gestão
        await self.pool.execute(
            "INSERT INTO erp_sync_log (tenant_id, synced_at, stats) VALUES ($1, now(), $2) ON CONFLICT DO NOTHING",
            t["id"], json.dumps(stats))
        log.info("ERP de %s sincronizado: %s", t["name"], stats)
        return stats

    async def _fail(self, t: asyncpg.Record, message: str) -> None:
        log.warning("sincronização do ERP de %s falhou: %s", t["name"], message)
        await self.pool.execute("UPDATE tenants SET erp_sync_error = $2 WHERE id = $1", t["id"], message[:500])

    async def run_once(self) -> int:
        tenants = await self.pool.fetch(DUE_SQL)
        for t in tenants:
            await self.sync_tenant(t)
        return len(tenants)

    async def run(self) -> None:
        while True:
            try:
                await self.run_once()
            except (OSError, asyncpg.PostgresConnectionError, asyncpg.InterfaceError) as e:
                log.warning("banco indisponível (%s); tentando de novo", e)
            except Exception:  # noqa: BLE001  (a tarefa não pode morrer)
                log.exception("erro no laço da sincronização do ERP")
            await asyncio.sleep(CHECK_EVERY_S)
