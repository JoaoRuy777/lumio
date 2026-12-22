"""Regras de alarme: limites, severidades e chaves de deduplicação.

Funções puras, sem banco, para serem fáceis de testar e de citar no TCC.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from datetime import timedelta
from uuid import UUID

# Potência óptica (dBm). Histerese: abre abaixo de -27 e só fecha a partir de -26,
# para um sinal oscilando na fronteira não abrir/fechar alarme a cada leitura.
# Entre -25 e -27 o sinal é fraco: aparece nas telas e relatórios, sem abrir alarme
# (RX_LIMIT_DBM em api/lumio_api/trend.py e web/src/format.ts).
RX_LOW_OPEN_DBM = -27.0
RX_LOW_CLEAR_DBM = -26.0

# CPU da OLT (%), também com histerese
CPU_HIGH_OPEN = 85.0
CPU_HIGH_CLEAR = 80.0

# Rompimento de fibra: todas as ONUs da PON offline, sendo que pelo menos
# FIBER_CUT_MIN_ONUS caíram dentro desta janela
FIBER_CUT_WINDOW_S = 5.0
FIBER_CUT_MIN_ONUS = 2
# O rompimento é encerrado quando ao menos esta fração da PON volta
FIBER_CUT_CLEAR_RATIO = 0.5

# Instabilidade (quedas que voltam sozinhas). Não contam: reinício pedido na Lumio,
# manutenção e as quedas de um rompimento (essas já têm o alarme delas).
# ONU instável: caiu e voltou ONU_FLAP_MIN vezes em ONU_FLAP_WINDOW; encerra depois
# de ONU_FLAP_QUIET sem cair de novo.
ONU_FLAP_WINDOW = timedelta(hours=24)
ONU_FLAP_MIN = 3
ONU_FLAP_QUIET = timedelta(hours=6)
# PON instável: em PON_UNSTABLE_WINDOW, pelo menos PON_UNSTABLE_MIN_ONUS ONUs diferentes
# caíram, somando PON_UNSTABLE_MIN_DROPS quedas; encerra depois de PON_UNSTABLE_QUIET calma.
PON_UNSTABLE_WINDOW = timedelta(hours=1)
PON_UNSTABLE_MIN_ONUS = 3
PON_UNSTABLE_MIN_DROPS = 4
PON_UNSTABLE_QUIET = timedelta(hours=1)

SEVERITY = {
    "pon_fiber_cut": "critical",
    "pon_unstable": "major",
    "onu_flapping": "warning",
    "olt_unreachable": "critical",
    "olt_cpu_high": "major",
    "onu_offline": "minor",
    "onu_rx_low": "warning",
    "pppoe_swapped": "minor",       # PPPoE de um cliente na ONU de outro (visto pelo ACS)
}


@dataclass(frozen=True)
class AlarmRef:
    """Identifica um alarme: o tipo e o objeto afetado (OLT, PON ou ONU)."""

    kind: str
    object_id: UUID

    @property
    def dedup_key(self) -> str:
        return f"{self.kind}:{self.object_id}"

    @property
    def severity(self) -> str:
        return SEVERITY[self.kind]


def rx_low_action(rx_dbm: float | None) -> str | None:
    """'open', 'clear' ou None (dentro da histerese ou sem leitura)."""
    if rx_dbm is None:
        return None
    if rx_dbm < RX_LOW_OPEN_DBM:
        return "open"
    if rx_dbm >= RX_LOW_CLEAR_DBM:
        return "clear"
    return None


def cpu_high_action(cpu: float | None) -> str | None:
    if cpu is None:
        return None
    if cpu >= CPU_HIGH_OPEN:
        return "open"
    if cpu < CPU_HIGH_CLEAR:
        return "clear"
    return None


def is_fiber_cut(total: int, offline: int, recent_offline: int) -> bool:
    """Todas as ONUs conhecidas da PON caíram, e várias delas juntas.

    `recent_offline` conta as que ficaram offline dentro de FIBER_CUT_WINDOW_S.
    ONUs que já estavam offline antes (cliente desligou o equipamento) não
    impedem a detecção, mas a queda tem de ser coletiva.
    """
    return total >= FIBER_CUT_MIN_ONUS and offline == total and recent_offline >= FIBER_CUT_MIN_ONUS


def fiber_cut_recovered(total: int, online: int) -> bool:
    return total > 0 and online / total >= FIBER_CUT_CLEAR_RATIO

# Notificações: "ONU offline" espera um pouco antes de sair, porque pode virar
# parte de um rompimento de fibra (que manda um aviso só, não 16)
NOTIFY_GRACE_S = {"onu_offline": 15.0}

SEVERITY_RANK = {"critical": 0, "major": 1, "minor": 2, "warning": 3}


def channel_accepts(channel_min_severity: str, alarm_severity: str) -> bool:
    """Canal com mínimo "major" recebe critical e major."""
    return SEVERITY_RANK[alarm_severity] <= SEVERITY_RANK[channel_min_severity]


def is_onu_flapping(drops: int) -> bool:
    return drops >= ONU_FLAP_MIN


def is_pon_unstable(onus: int, drops: int) -> bool:
    return onus >= PON_UNSTABLE_MIN_ONUS and drops >= PON_UNSTABLE_MIN_DROPS


SIGNAL_CAUSES = {"losi", "lofi", "loami", "loai", "loki", "rogue"}


def diagnose(causes: list[str | None], onus: int = 1) -> str:
    """Provável problema, pela causa que a OLT informou para as quedas (para o N2 começar)."""
    known = [c for c in causes if c]
    if not known:
        return "A OLT não informou a causa das quedas: verificar a ONU e o trecho de fibra."
    top, n = Counter("signal" if c in SIGNAL_CAUSES else c for c in known).most_common(1)[0]
    if n * 2 < len(known):
        return "Quedas com causas variadas: analisar ONU a ONU."
    if top == "dying_gasp":
        return ("Quedas por falta de energia (dying gasp): a ONU desligou. Verificar energia no cliente"
                + (" ou na região." if onus > 1 else "; não é a fibra."))
    if top == "signal":
        return ("Várias ONUs perdendo sinal de forma intermitente: suspeita de ONU interferindo na PON "
                "(rogue) ou de splitter/conector com problema." if onus > 1 else
                "Perda de sinal intermitente da ONU: verificar drop, conector e a própria ONU.")
    if top == "los":
        return "Perda de sinal (LOS) intermitente: verificar fibra, conectores e splitter do trecho."
    if top == "reset":
        return "A ONU está reiniciando sozinha ou sendo reiniciada no cliente: verificar fonte e a ONU."
    return "Quedas recorrentes: analisar o histórico da ONU."
