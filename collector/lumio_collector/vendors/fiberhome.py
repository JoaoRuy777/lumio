"""Driver Fiberhome (AN5516 / AN6000) via MIB proprietária (enterprise 5875).

PON "slot/pon" (ex.: "1/1") e ONU a partir de 1, como na CLI da Fiberhome. O índice
da ONU nas tabelas é slot * 2^25 + pon * 2^19 + onu * 2^8.

As OIDs seguem os templates públicos de monitoramento da AN5516 e foram conferidas só
com o simulador. CONFIRMAR com um snmpwalk de OLT real (1.3.6.1.4.1.5875) antes de
produção, principalmente na AN6000 e nas traps (_LAB, ramo de laboratório).
"""

from __future__ import annotations

from ..snmp import Oid, SnmpClient, Target
from .base import OltHealth, OltInfo, OnuOptical, OnuStatus, TrapEvent

SYS_DESCR = (1, 3, 6, 1, 2, 1, 1, 1, 0)
SYS_UPTIME = (1, 3, 6, 1, 2, 1, 1, 3, 0)
SYS_NAME = (1, 3, 6, 1, 2, 1, 1, 5, 0)
IF_DESCR = (1, 3, 6, 1, 2, 1, 2, 2, 1, 2)

FIBERHOME = (1, 3, 6, 1, 4, 1, 5875)
GPON = FIBERHOME + (800, 3)
ONU_SERIAL = GPON + (10, 1, 1, 10)
ONU_STATUS = GPON + (10, 1, 1, 11)        # 1 online, 0 offline
ONU_DOWN_CAUSE = GPON + (10, 1, 1, 12)
ONU_RX_POWER = GPON + (9, 3, 3, 1, 6)     # 0,01 dBm
ONU_TX_POWER = GPON + (9, 3, 3, 1, 7)
CARD_CPU = GPON + (9, 8, 1, 1, 5)
CARD_TEMP = GPON + (9, 8, 1, 1, 6)

DOWN_CAUSES = {1: "los", 2: "dying_gasp", 3: "losi", 4: "lofi", 5: "reset", 6: "rogue"}

_LAB = GPON + (500, 0)
TRAPS = {_LAB + (1,): "onu_offline", _LAB + (2,): "onu_online", _LAB + (3,): "onu_rx_low", _LAB + (4,): "olt_cpu_high"}


def split_index(index: int) -> tuple[str, int]:
    """slot * 2^25 + pon * 2^19 + onu * 2^8 -> ("slot/pon", onu)."""
    slot, rest = divmod(index, 2 ** 25)
    pon, rest = divmod(rest, 2 ** 19)
    return f"{slot}/{pon}", rest // 2 ** 8


def onu_index(pon: str, onu: int) -> int:
    slot, port = (int(x) for x in pon.split("/"))
    return slot * 2 ** 25 + port * 2 ** 19 + onu * 2 ** 8


def down_cause(value) -> str | None:
    code = int(value)
    return None if code <= 0 else DOWN_CAUSES.get(code, f"codigo_{code}")


def _serial(value) -> str:
    raw = bytes(value)
    try:
        text = raw.decode("ascii")
    except UnicodeDecodeError:
        text = ""
    if text.isprintable() and len(text) >= 8:
        return text.strip().upper()
    return raw[:4].decode(errors="replace") + raw[4:].hex().upper() if len(raw) == 8 else raw.hex().upper()


def _power(value) -> float | None:
    v = int(value)
    return None if v in (0, -8000, 2147483647) or v < -6000 else round(v / 100, 2)


class FiberhomeDriver:
    name = "fiberhome"

    def matches(self, sys_object_id: Oid) -> bool:
        return tuple(sys_object_id[: len(FIBERHOME)]) == FIBERHOME

    async def info(self, client: SnmpClient, t: Target) -> OltInfo:
        sysv = await client.get(t, SYS_DESCR, SYS_NAME)
        descr = str(sysv[SYS_DESCR])
        ifs = await client.walk(t, IF_DESCR)
        pons = sorted(str(v).removeprefix("PON ") for v in ifs.values() if str(v).startswith("PON "))
        status = await client.walk(t, ONU_STATUS)
        model = next((w for w in descr.split() if w.upper().startswith("AN")), descr)
        return OltInfo(vendor=self.name, model=model, sys_name=str(sysv[SYS_NAME]), pon_ports=pons, onus=len(status))

    async def onu_status(self, client: SnmpClient, t: Target) -> list[OnuStatus]:
        status = await client.walk(t, ONU_STATUS)
        serials = await client.walk(t, ONU_SERIAL)
        causes = await client.walk(t, ONU_DOWN_CAUSE) if any(int(v) != 1 for v in status.values()) else {}
        out = []
        for oid, value in status.items():
            (idx,) = oid[len(ONU_STATUS):]
            pon, onu = split_index(idx)
            sn = serials.get(ONU_SERIAL + (idx,))
            online = int(value) == 1
            cause = causes.get(ONU_DOWN_CAUSE + (idx,))
            out.append(OnuStatus(pon, onu, _serial(sn) if sn is not None else "", online,
                                 None if online or cause is None else down_cause(cause)))
        return out

    async def onu_optical(self, client: SnmpClient, t: Target) -> list[OnuOptical]:
        rx = await client.walk(t, ONU_RX_POWER)
        tx = await client.walk(t, ONU_TX_POWER)
        out = []
        for oid, value in rx.items():
            (idx,) = oid[len(ONU_RX_POWER):]
            pon, onu = split_index(idx)
            t_val = tx.get(ONU_TX_POWER + (idx,))
            out.append(OnuOptical(pon, onu, _power(value), _power(t_val) if t_val is not None else None))
        return out

    async def health(self, client: SnmpClient, t: Target) -> OltHealth:
        cpu = await client.walk(t, CARD_CPU)
        temp = await client.walk(t, CARD_TEMP)
        up = await client.get(t, SYS_UPTIME)
        return OltHealth(cpu=max((float(v) for v in cpu.values()), default=None),
                         temperature=max((float(v) for v in temp.values()), default=None),
                         uptime_s=int(up[SYS_UPTIME]) / 100)

    def parse_trap(self, trap_oid: Oid, binds: dict[Oid, object]) -> TrapEvent | None:
        kind = TRAPS.get(tuple(trap_oid))
        if kind is None:
            return None
        ev = TrapEvent(kind=kind, sys_name=str(binds[SYS_NAME]) if SYS_NAME in binds else None)
        for oid, value in binds.items():
            if oid[: len(ONU_STATUS)] == ONU_STATUS:
                ev.pon, ev.onu = split_index(oid[len(ONU_STATUS)])
            elif oid[: len(ONU_SERIAL)] == ONU_SERIAL:
                ev.serial = _serial(value)
            elif oid[: len(ONU_RX_POWER)] == ONU_RX_POWER:
                ev.rx_dbm = _power(value)
            elif oid[: len(CARD_CPU)] == CARD_CPU:
                ev.cpu = float(value)
            elif oid[: len(ONU_DOWN_CAUSE)] == ONU_DOWN_CAUSE:
                ev.cause = down_cause(value)
        return ev
