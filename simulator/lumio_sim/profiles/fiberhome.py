"""Perfil Fiberhome (AN5516 / AN6000): traduz o modelo da rede para OIDs SNMP.

Ramo enterprise 5875 (FIBERHOME), tabelas GPON do ramo 800.3 usadas pelos templates
públicos de monitoramento da AN5516. O índice da ONU é o "ifIndex" da Fiberhome:
slot * 2^25 + pon * 2^19 + onu * 2^8. Potência em centésimos de dBm.

CONFERIR contra um snmpwalk de OLT real (1.3.6.1.4.1.5875) antes de produção: a
Fiberhome muda colunas entre AN5516 e AN6000 e entre versões de firmware. As OIDs
de trap (_LAB) são de laboratório, como no perfil Huawei.
"""

from __future__ import annotations

import time

from pysnmp.proto.api import v2c

from ..model import Event, Olt, Onu

SYS_DESCR = (1, 3, 6, 1, 2, 1, 1, 1, 0)
SYS_OBJECT_ID = (1, 3, 6, 1, 2, 1, 1, 2, 0)
SYS_UPTIME = (1, 3, 6, 1, 2, 1, 1, 3, 0)
SYS_NAME = (1, 3, 6, 1, 2, 1, 1, 5, 0)
IF_DESCR = (1, 3, 6, 1, 2, 1, 2, 2, 1, 2)

FIBERHOME = (1, 3, 6, 1, 4, 1, 5875)
OBJECT_ID_AN5516 = FIBERHOME + (800, 1001, 11)
GPON = FIBERHOME + (800, 3)
ONU_SERIAL = GPON + (10, 1, 1, 10)        # authOnuListMac / physAddress (texto, ex.: FHTT1A2B3C4D)
ONU_STATUS = GPON + (10, 1, 1, 11)        # 1 online, 2 fora (a AN5516 real usa 2 e 3)
ONU_VERSION = GPON + (10, 1, 1, 12)       # versão de software da ONU (texto)
ONU_DOWN_CAUSE = GPON + (500, 1, 12)      # motivo da queda: só nas traps do laboratório
ONU_RX_POWER = GPON + (9, 3, 3, 1, 6)     # 0,01 dBm (só ONUs online)
ONU_TX_POWER = GPON + (9, 3, 3, 1, 7)
CARD_CPU = GPON + (9, 8, 1, 1, 5)         # centésimos de % por placa
CARD_MEM = GPON + (9, 8, 1, 1, 6)         # memória, centésimos de % (a AN5516 não informa temperatura aqui)
MAIN_CARD = 1

DOWN_CAUSE_CODE = {"los": 1, "dying_gasp": 2, "dying-gasp": 2, "losi": 3, "lofi": 4, "reset": 5, "rogue": 6}

_LAB = GPON + (500, 0)
TRAP_OIDS = {"onu_offline": _LAB + (1,), "onu_online": _LAB + (2,), "onu_rx_low": _LAB + (3,),
             "olt_cpu_high": _LAB + (4,)}


def onu_index(slot: int, pon: int, onu: int) -> int:
    return slot * 2 ** 25 + pon * 2 ** 19 + onu * 2 ** 8


def uptime(olt: Olt) -> v2c.TimeTicks:
    return v2c.TimeTicks(int((time.monotonic() - olt.started_at) * 100))


def build_table(olt: Olt) -> dict[tuple[int, ...], object]:
    t: dict[tuple[int, ...], object] = {
        SYS_DESCR: v2c.OctetString(f"FiberHome {olt.model} GPON OLT"),
        SYS_OBJECT_ID: v2c.ObjectIdentifier(OBJECT_ID_AN5516),
        SYS_UPTIME: uptime(olt),
        SYS_NAME: v2c.OctetString(olt.name),
        CARD_CPU + (MAIN_CARD,): v2c.Integer32(round(olt.cpu * 100)),
        CARD_MEM + (MAIN_CARD,): v2c.Integer32(4250),
    }
    for k, pon in enumerate(olt.pons.values(), start=1):
        t[IF_DESCR + (k,)] = v2c.OctetString(f"PON {pon.name}")
        for onu in pon.onus.values():
            idx = (onu_index(pon.slot, pon.port, onu.onu_id),)
            t[ONU_SERIAL + idx] = v2c.OctetString(onu.serial)
            t[ONU_STATUS + idx] = v2c.Integer(1 if onu.online else 2)
            t[ONU_VERSION + idx] = v2c.OctetString("RP2604")
            if onu.online:
                t[ONU_RX_POWER + idx] = v2c.Integer32(round(onu.rx * 100))
                t[ONU_TX_POWER + idx] = v2c.Integer32(round(onu.tx * 100))
    return t


def trap_varbinds(olt: Olt, event: Event) -> list[tuple[tuple[int, ...], object]]:
    name = (SYS_NAME, v2c.OctetString(olt.name))
    if event.kind == "olt_cpu_high":
        return [name, (CARD_CPU + (MAIN_CARD,), v2c.Integer32(round(olt.cpu * 100)))]
    pon = olt.pon(event.pon)
    onu = event.detail.get("snapshot") or pon.onus[event.onu]
    idx = (onu_index(pon.slot, pon.port, onu.onu_id),)
    binds = [name, (ONU_STATUS + idx, v2c.Integer(1 if onu.online else 2)), (ONU_SERIAL + idx, v2c.OctetString(onu.serial))]
    if event.kind == "onu_rx_low":
        binds.append((ONU_RX_POWER + idx, v2c.Integer32(round(onu.rx * 100))))
    if event.kind == "onu_offline":
        binds.append((ONU_DOWN_CAUSE + idx, v2c.Integer(DOWN_CAUSE_CODE.get(onu.last_down_cause or "", 0))))
    return binds
