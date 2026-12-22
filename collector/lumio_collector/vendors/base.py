"""Formato único que todos os drivers de fabricante devolvem.

Daqui para frente (worker, banco, tela), ninguém sabe se a OLT é Huawei ou
ZTE: só enxerga estes objetos.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol

from ..snmp import Oid, SnmpClient, Target


@dataclass
class OnuStatus:
    pon: str            # "0/1/3"
    onu: int
    serial: str
    online: bool
    cause: str | None = None    # offline: por que caiu (los, losi, dying_gasp, reset, ...)


@dataclass
class OnuOptical:
    pon: str
    onu: int
    rx_dbm: float | None     # None quando a ONU está offline (sem leitura)
    tx_dbm: float | None


@dataclass
class OnuSignal:
    """Leitura de uma ONU só, na hora (botão "Consultar sinal" do painel)."""

    serial: str              # serial que a OLT tem nessa posição (confere se ainda é a mesma ONU)
    online: bool
    rx_dbm: float | None     # None quando a ONU está offline
    tx_dbm: float | None
    cause: str | None = None


@dataclass
class OltHealth:
    cpu: float | None
    temperature: float | None
    uptime_s: float | None


@dataclass
class OltInfo:
    vendor: str
    model: str
    sys_name: str
    pon_ports: list[str] = field(default_factory=list)
    onus: int = 0


@dataclass
class TrapEvent:
    kind: str                # onu_offline, onu_online, onu_rx_low, olt_cpu_high
    sys_name: str | None = None
    pon: str | None = None
    onu: int | None = None
    serial: str | None = None
    rx_dbm: float | None = None
    cpu: float | None = None
    cause: str | None = None     # onu_offline: por que caiu


def present(value: object) -> bool:
    """GET de OID que não existe (ONU fora da OLT) volta como NoSuchInstance/NoSuchObject, não como erro."""
    return type(value).__name__ not in ("NoSuchInstance", "NoSuchObject", "EndOfMibView", "Null")


class Driver(Protocol):
    name: str

    def matches(self, sys_object_id: Oid) -> bool: ...
    async def info(self, client: SnmpClient, t: Target) -> OltInfo: ...
    async def onu_status(self, client: SnmpClient, t: Target) -> list[OnuStatus]: ...
    async def onu_optical(self, client: SnmpClient, t: Target) -> list[OnuOptical]: ...
    async def onu_signal(self, client: SnmpClient, t: Target, pon: str, onu: int) -> OnuSignal | None: ...
    async def health(self, client: SnmpClient, t: Target) -> OltHealth: ...
    async def reboot_onu(self, client: SnmpClient, t: Target, pon: str, onu: int) -> None: ...
    def parse_trap(self, trap_oid: Oid, binds: dict[Oid, object]) -> TrapEvent | None: ...
