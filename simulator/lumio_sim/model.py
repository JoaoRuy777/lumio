"""Modelo em memória da rede simulada: OLTs, portas PON e ONUs.

O modelo não sabe nada de SNMP. Ele só guarda o estado da rede, faz o sinal
variar a cada tick e aplica os cenários de falha. Os perfis de fabricante
(profiles/) traduzem esse estado para as OIDs de cada equipamento.
"""

from __future__ import annotations

import random
import time
from dataclasses import dataclass, field, replace

# Faixa típica de recepção de uma ONU saudável em GPON (ITU-T G.984)
RX_BASE_MIN = -24.0
RX_BASE_MAX = -18.0
RX_NOISE = 0.3          # variação máxima por tick, em dB
RX_PULL = 0.2           # quanto o sinal "volta" para a base a cada tick
TX_NOMINAL = 2.2


@dataclass
class Event:
    """Algo que aconteceu na rede e que vira trap para o coletor."""

    kind: str           # onu_offline, onu_online, onu_degraded, olt_cpu_high...
    olt: str
    pon: str | None = None
    onu: int | None = None
    detail: dict = field(default_factory=dict)


@dataclass
class Onu:
    onu_id: int
    serial: str
    base_rx: float
    rx: float
    tx: float = TX_NOMINAL
    online: bool = True
    down_cause: str | None = None       # "los", "losi", "dying_gasp", "reset"... (enquanto offline)
    last_down_cause: str | None = None  # a última causa de queda (a OLT guarda mesmo depois de voltar)
    degrade_rate: float = 0.0           # dB por minuto, > 0 quando degradando
    degrade_target: float = 0.0
    # "piscando" (cenário flap): cai e volta sozinha flap_left vezes
    flap_left: int = 0
    flap_active: bool = False
    flap_timer: float = 0.0             # minutos até a próxima mudança
    flap_cause: str = "losi"
    flap_down_min: float = 0.5
    flap_up_min: float = 1.0

    def tick(self, rng: random.Random, minutes: float) -> None:
        if not self.online:
            return
        if self.degrade_rate:
            self.base_rx = max(self.degrade_target, self.base_rx - self.degrade_rate * minutes)
        noise = rng.uniform(-RX_NOISE, RX_NOISE)
        self.rx = round(self.rx + (self.base_rx - self.rx) * RX_PULL + noise, 2)
        self.tx = round(TX_NOMINAL + rng.uniform(-0.1, 0.1), 2)


@dataclass
class PonPort:
    frame: int
    slot: int
    port: int
    onus: dict[int, Onu] = field(default_factory=dict)
    style: str = "huawei"           # fiberhome: PON "slot/pon" (a contagem começa em 1)

    @property
    def name(self) -> str:
        if self.style == "fiberhome":
            return f"{self.slot}/{self.port}"
        return f"{self.frame}/{self.slot}/{self.port}"


@dataclass
class Olt:
    name: str
    vendor: str
    model: str
    host: str
    port: int
    community: str
    pons: dict[str, PonPort] = field(default_factory=dict)
    reachable: bool = True
    # linha de comando (Huawei): ONTs autorizadas que ainda não subiram, service-ports e perfis
    cli_port: int | None = None            # Telnet
    ssh_port: int | None = None
    cli_user: str = "lumio"
    cli_password: str = "lumio123"
    authorized: dict[tuple[str, int], dict] = field(default_factory=dict)
    service_ports: set[tuple[str, int]] = field(default_factory=set)
    # perfis que existem na OLT (None: aceita qualquer número, como na demonstração)
    line_profiles: set[int] | None = field(default_factory=lambda: {1, 10, 20})
    srv_profiles: set[int] | None = field(default_factory=lambda: {1, 10, 20})
    cpu: float = 20.0
    cpu_target: float = 20.0
    temperature: float = 42.0
    started_at: float = field(default_factory=time.monotonic)

    def pon(self, name: str) -> PonPort:
        try:
            return self.pons[name]
        except KeyError:
            raise LookupError(f"porta PON {name} não existe na {self.name}") from None

    def onu(self, pon: str, onu_id: int) -> Onu:
        try:
            return self.pon(pon).onus[onu_id]
        except KeyError:
            raise LookupError(f"ONU {onu_id} não existe na porta {pon} da {self.name}") from None

    def tick(self, rng: random.Random, minutes: float) -> None:
        self.cpu = round(min(100.0, max(1.0, self.cpu + (self.cpu_target - self.cpu) * 0.5 + rng.uniform(-2, 2))), 1)
        self.temperature = round(42.0 + (self.cpu - 20.0) * 0.15 + rng.uniform(-0.5, 0.5), 1)
        for pon in self.pons.values():
            for onu in pon.onus.values():
                onu.tick(rng, minutes)


SCENARIOS = ("onu_down", "onu_up", "degrade", "fiber_cut", "olt_down", "overload", "flap", "reset", "move_onus")


class Network:
    """A rede inteira. Toda mudança de estado passa por aqui."""

    def __init__(self, olts: list[Olt], seed: int, thresholds: dict | None = None):
        self.olts = {o.name: o for o in olts}
        self.rng = random.Random(seed)
        # Limiares usados só para gerar traps de sinal degradado; as faixas
        # de alarme de verdade ficam na Lumio, não no equipamento.
        self.thresholds = {"rx_low": -25.0, **(thresholds or {})}
        self._degraded: set[tuple[str, str, int]] = set()
        # Sobe a cada mudança; o agente SNMP usa para saber quando refazer a tabela de OIDs.
        self.version = 0
        self.auto_move = False

    @classmethod
    def from_config(cls, cfg: dict) -> "Network":
        seed = int(cfg.get("seed", 42))
        rng = random.Random(seed)
        olts = []
        base_port = int(cfg.get("base_port", 16101))
        for i, o in enumerate(cfg["olts"]):
            olt = Olt(
                name=o["name"],
                vendor=o.get("vendor", "huawei"),
                model=o.get("model", "AN5516-06" if o.get("vendor") == "fiberhome" else "MA5800-X7"),
                host=o.get("host", "0.0.0.0"),
                port=int(o.get("port", base_port + i)),
                community=o.get("community", "public"),
                cli_port=o.get("cli_port"),
                ssh_port=o.get("ssh_port"),
                cli_user=o.get("cli_user", "lumio"),
                cli_password=o.get("cli_password", "lumio123"),
            )
            for key in ("line_profiles", "srv_profiles"):
                value = o.get(key, cfg.get("profiles"))
                if value == "any":
                    setattr(olt, key, None)
                elif value is not None:
                    setattr(olt, key, {int(v) for v in value})
            frame = int(o.get("frame", 0))
            fh = olt.vendor == "fiberhome"           # Fiberhome: PON e ONU contam a partir de 1
            for slot in o.get("slots", [1]):
                for p in range(int(o.get("ports_per_slot", 4))):
                    pon = PonPort(frame, int(slot), p + fh, style=olt.vendor)
                    for onu_id in range(fh, int(o.get("onus_per_port", 16)) + fh):
                        base = round(rng.uniform(RX_BASE_MIN, RX_BASE_MAX), 2)
                        serial = ("FHTT" if fh else "HWTC") + "".join(rng.choice("0123456789ABCDEF") for _ in range(8))
                        pon.onus[onu_id] = Onu(onu_id, serial, base, base)
                        olt.service_ports.add((pon.name, onu_id))
                    olt.pons[pon.name] = pon
            olts.append(olt)
        net = cls(olts, seed + 1, cfg.get("thresholds"))
        # demonstração: ao provisionar pela CLI uma ONU que está em outra OLT, a fibra "já mudou"
        net.auto_move = bool(cfg.get("auto_move_on_provision", False))
        return net

    def olt(self, name: str) -> Olt:
        try:
            return self.olts[name]
        except KeyError:
            raise LookupError(f"OLT {name} não existe") from None

    # ------------------------------------------------------------------ tempo

    def tick(self, minutes: float) -> list[Event]:
        """Avança o relógio da simulação e devolve os eventos gerados."""
        self.version += 1
        events: list[Event] = []
        for olt in self.olts.values():
            if not olt.reachable:
                continue
            olt.tick(self.rng, minutes)
            for pon in olt.pons.values():
                for onu in pon.onus.values():
                    if onu.flap_active:
                        events += self._flap_step(olt.name, pon.name, onu, minutes)
                    key = (olt.name, pon.name, onu.onu_id)
                    low = onu.online and onu.rx < self.thresholds["rx_low"]
                    if low and key not in self._degraded:
                        self._degraded.add(key)
                        events.append(Event("onu_rx_low", olt.name, pon.name, onu.onu_id, {"rx_dbm": onu.rx}))
                    elif not low and key in self._degraded:
                        self._degraded.discard(key)
        return events

    # -------------------------------------------------------------- cenários

    def run(self, scenario: str, **params) -> list[Event]:
        """Executa um cenário pelo nome (é o que a API HTTP chama)."""
        handler = getattr(self, scenario, None) if scenario in SCENARIOS else None
        if handler is None:
            raise LookupError(f"cenário desconhecido: {scenario}")
        events = handler(**params)
        self.version += 1
        return events

    def onu_down(self, olt: str, pon: str, onu: int, cause: str = "los") -> list[Event]:
        o = self.olt(olt).onu(pon, onu)
        if not o.online:
            return []
        o.online, o.down_cause, o.last_down_cause = False, cause, cause
        return [Event("onu_offline", olt, pon, onu, {"cause": cause})]

    def onu_up(self, olt: str, pon: str, onu: int) -> list[Event]:
        o = self.olt(olt).onu(pon, onu)
        if o.online:
            return []
        o.online, o.down_cause = True, None
        o.rx = o.base_rx
        return [Event("onu_online", olt, pon, onu)]

    def degrade(self, olt: str, pon: str, onu: int, rate_db_per_min: float = 0.5, target_dbm: float = -30.0) -> list[Event]:
        o = self.olt(olt).onu(pon, onu)
        o.degrade_rate, o.degrade_target = rate_db_per_min, target_dbm
        return []

    def fiber_cut(self, olt: str, pon: str) -> list[Event]:
        events = []
        for onu in self.olt(olt).pon(pon).onus:
            events += self.onu_down(olt, pon, onu, cause="los")
        return events

    def flap(self, olt: str, pon: str, onus: list[int] | int, cause: str = "losi", cycles: int = 3,
             down_min: float = 0.5, up_min: float = 1.0, stagger_min: float = 0.25) -> list[Event]:
        """ONUs "piscando": cada uma cai (com a causa) e volta sozinha, cycles vezes, uma
        depois da outra (stagger_min). É o padrão de PON instável (ONU interferindo, conector ruim)."""
        p = self.olt(olt).pon(pon)
        ids = [onus] if isinstance(onus, int) else onus
        for k, i in enumerate(ids):
            o = self.olt(olt).onu(pon, i)       # ONU inexistente: LookupError
            o.flap_active, o.flap_left, o.flap_cause = True, cycles, cause
            o.flap_down_min, o.flap_up_min, o.flap_timer = down_min, up_min, k * stagger_min
        events: list[Event] = []
        for i in ids:                       # quem não tem espera cai já
            events += self._flap_step(olt, pon, p.onus[i], 0.0)
        return events

    def _flap_step(self, olt: str, pon: str, onu: Onu, minutes: float) -> list[Event]:
        onu.flap_timer -= minutes
        if onu.flap_timer > 0:
            return []
        if onu.online:
            onu.flap_left -= 1
            onu.flap_timer = onu.flap_down_min
            return self.onu_down(olt, pon, onu.onu_id, cause=onu.flap_cause)
        onu.flap_active = onu.flap_left > 0
        onu.flap_timer = onu.flap_up_min
        return self.onu_up(olt, pon, onu.onu_id)

    def move_onus(self, olt: str, pon: str, target_olt: str, target_pon: str, onus: list[int] | int | None = None,
                  target_onus: list[int] | None = None) -> list[Event]:
        """Migração física: a fibra das ONUs sai da PON de origem (caem com LOS e somem da
        tabela da OLT) e passa para a PON de destino, onde sobem com o mesmo serial.
        target_onus: o índice de cada uma no destino (sem ele, o mesmo da origem ou o
        próximo livre)."""
        src, dst = self.olt(olt).pon(pon), self.olt(target_olt).pon(target_pon)
        ids = sorted(src.onus) if onus is None else ([onus] if isinstance(onus, int) else list(onus))
        if target_onus is not None and len(target_onus) != len(ids):
            raise LookupError("target_onus precisa ter um índice para cada ONU")
        events: list[Event] = []
        for k, i in enumerate(ids):
            o = self.olt(olt).onu(pon, i)
            down = self.onu_down(olt, pon, i, cause="los")
            for e in down:
                e.detail["snapshot"] = replace(o)
            events += down
            new_id = target_onus[k] if target_onus is not None else self._free_id(self.olt(target_olt), dst, o.serial, i)
            if new_id in dst.onus:
                raise LookupError(f"ONU {new_id} já existe na porta {target_pon} da {target_olt}")
            del src.onus[i]
            self.olt(olt).service_ports.discard((pon, i))
            self.olt(target_olt).authorized.pop((target_pon, new_id), None)
            o.onu_id, o.online, o.down_cause = new_id, True, None
            o.rx = o.base_rx
            dst.onus[new_id] = o
        return events

    @staticmethod
    def _free_id(olt: Olt, dst: PonPort, serial: str, preferred: int) -> int:
        """Índice no destino: o autorizado para o serial (ont add), o mesmo se livre, ou o próximo livre."""
        for (pon, ont), cfg in olt.authorized.items():
            if pon == dst.name and cfg["serial"] == serial:
                return ont
        taken = set(dst.onus) | {ont for (pon, ont) in olt.authorized if pon == dst.name}
        valid = range(1, 129) if olt.vendor == "fiberhome" else range(128)
        if preferred not in taken and preferred in valid:
            return preferred
        return next(n for n in valid if n not in taken)

    def find_serial(self, serial: str) -> tuple[str, str, int] | None:
        """(OLT, PON, ONU) onde a ONU com o serial está agora."""
        for o in self.olts.values():
            for p in o.pons.values():
                for u in p.onus.values():
                    if u.serial == serial:
                        return o.name, p.name, u.onu_id
        return None

    def olt_down(self, olt: str) -> list[Event]:
        # OLT fora do ar não manda trap: a Lumio tem que perceber pela falta de resposta.
        self.olt(olt).reachable = False
        return []

    def overload(self, olt: str, cpu: float = 95.0) -> list[Event]:
        o = self.olt(olt)
        o.cpu_target = o.cpu = cpu
        return [Event("olt_cpu_high", olt, detail={"cpu": cpu})]

    def reset(self, olt: str | None = None) -> list[Event]:
        events: list[Event] = []
        targets = [self.olt(olt)] if olt else list(self.olts.values())
        for o in targets:
            o.reachable = True
            o.cpu_target = 20.0
            for pon in o.pons.values():
                for onu in pon.onus.values():
                    onu.flap_active, onu.flap_left = False, 0
                    if onu.degrade_rate:
                        onu.degrade_rate = 0.0
                        onu.base_rx = round(self.rng.uniform(RX_BASE_MIN, RX_BASE_MAX), 2)
                        onu.rx = onu.base_rx
                    events += self.onu_up(o.name, pon.name, onu.onu_id)
        return events
