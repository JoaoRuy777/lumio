"""Scripts de linha de comando da OLT: modelos prontos da Lumio e o preenchimento dos campos.

Um script tem cinco partes, uma linha por comando:
  - session_start: uma vez por conexão (enable, config...); aceita {senha}
  - commands: para cada ONU, com campos como {serial}, {pon}, {vlan}
  - recover: depois de um erro, para voltar ao modo de configuração
  - error_patterns: texto que, numa linha da resposta, indica erro (maiúsculas não importam)
  - ignore_patterns: ao desprovisionar, erros que não são erro ("não existe": já saiu)

Linhas começando com # são comentários (não vão para a OLT).
"""

from __future__ import annotations

import re
from dataclasses import dataclass

FIELD_RE = re.compile(r"\{([a-z_]+)\}")

# campo -> (explicação, exemplo)
FIELDS: dict[str, tuple[str, str]] = {
    "serial": ("serial da ONU", "HWTC1A2B3C4D"),
    "porta_pon": ("PON como a OLT mostra", "0/1/3"),
    "frame": ("frame (Huawei; 0 na Fiberhome)", "0"),
    "slot": ("slot/placa", "1"),
    "pon": ("número da porta PON", "3"),
    "onu": ("ID da ONU na PON", "7"),
    "perfil_linha": ("perfil de linha (Huawei ont-lineprofile-id)", "10"),
    "perfil_servico": ("perfil de serviço (Huawei ont-srvprofile-id)", "10"),
    "vlan": ("VLAN de serviço", "300"),
    "vlan_cliente": ("VLAN do cliente (user-vlan)", "300"),
    "gemport": ("GEM port", "1"),
    "tipo_onu": ("tipo/modelo da ONU (Fiberhome)", "HG6145D"),
    "descricao": ("descrição: nome do cliente, sem espaços", "Maria_Souza"),
}
SESSION_FIELDS = {"senha": ("a senha da CLI (só no início da conexão; ex.: enable da Fiberhome)", "••••")}
# campo -> nome usado na tela da migração (quando falta)
FIELD_LABEL = {"perfil_linha": "perfil de linha", "perfil_servico": "perfil de serviço", "vlan": "VLAN",
               "vlan_cliente": "VLAN do cliente", "gemport": "GEM port", "tipo_onu": "tipo da ONU"}

SERIAL_RE = re.compile(r"^[A-Z0-9]{4}[0-9A-F]{8}$|^[0-9A-F]{16}$")


@dataclass(frozen=True)
class Script:
    key: str
    name: str
    vendor: str
    action: str
    models: str
    session_start: str
    commands: str
    recover: str
    error_patterns: str
    ignore_patterns: str = ""


HUAWEI_ERRORS = "Failure\nUnknown command\nParameter error\nIncomplete command\nToo many parameters\nError:"
HUAWEI_GONE = "does not exist\nnot exist\nno service virtual port"
FH_ERRORS = "ERR\nError\nfail\nUnknown command\nInvalid"
FH_GONE = "not exist\nnot found"

BUILTINS: list[Script] = [
    Script(
        "huawei-provision", "Huawei MA5600T/MA5800 — provisionar (OMCI + service-port)", "huawei", "provision",
        "MA5600T, MA5608T, MA5683T, MA5800, EA5800",
        "enable\nconfig",
        "interface gpon {frame}/{slot}\n"
        "ont add {pon} {onu} sn-auth {serial} omci ont-lineprofile-id {perfil_linha} "
        "ont-srvprofile-id {perfil_servico} desc \"{descricao}\"\n"
        "quit\n"
        "service-port vlan {vlan} gpon {porta_pon} ont {onu} gemport {gemport} multi-service "
        "user-vlan {vlan_cliente} tag-transform translate",
        "return\nconfig", HUAWEI_ERRORS),
    Script(
        "huawei-remove", "Huawei MA5600T/MA5800 — desprovisionar", "huawei", "remove",
        "MA5600T, MA5608T, MA5683T, MA5800, EA5800",
        "enable\nconfig",
        "undo service-port port {porta_pon} ont {onu}\n"
        "interface gpon {frame}/{slot}\n"
        "ont delete {pon} {onu}\n"
        "quit",
        "return\nconfig", HUAWEI_ERRORS, HUAWEI_GONE),
    Script(
        "fiberhome-an5516-provision", "Fiberhome AN5516 — provisionar (whitelist)", "fiberhome", "provision",
        "AN5516-01, AN5516-04, AN5516-06",
        "EN\n{senha}",
        "cd gpononu\n"
        "set whitelist phy_addr address {serial} password null action add slot {slot} pon {pon} onu {onu} "
        "type {tipo_onu}\n"
        "cd ..\n"
        "# VLAN da ONU: ajuste ao padrão da sua rede (bridge/router, porta LAN, WAN), por exemplo:\n"
        "# cd onu\n"
        "# set wancfg slot {slot} {pon} {onu} ind 1 mode inter ty r {vlan} 0 nat en qos dis dsp dhcp active en\n"
        "# cd ..",
        "cd ..", FH_ERRORS),
    Script(
        "fiberhome-an5516-remove", "Fiberhome AN5516 — desprovisionar", "fiberhome", "remove",
        "AN5516-01, AN5516-04, AN5516-06",
        "EN\n{senha}",
        "cd gpononu\n"
        "# se o firmware pedir o tipo da ONU, acrescente no fim: type {tipo_onu}\n"
        "set whitelist phy_addr address {serial} password null action delete slot {slot} pon {pon} onu {onu}\n"
        "cd ..",
        "cd ..", FH_ERRORS, FH_GONE),
    Script(
        "fiberhome-an6000-provision", "Fiberhome AN6000 — provisionar", "fiberhome", "provision",
        "AN6000-2, AN6000-7, AN6000-15, AN6000-17",
        "enable\nconfig",
        "interface gpon {slot}/{pon}\n"
        "onu add {onu} type {tipo_onu} sn {serial}\n"
        "onu {onu} description {descricao}\n"
        "exit\n"
        "# VLAN do serviço: ajuste ao padrão da sua rede, por exemplo:\n"
        "# onu {onu} service-port 1 gemport {gemport} vlan {vlan}",
        "end\nconfig", FH_ERRORS),
    Script(
        "fiberhome-an6000-remove", "Fiberhome AN6000 — desprovisionar", "fiberhome", "remove",
        "AN6000-2, AN6000-7, AN6000-15, AN6000-17",
        "enable\nconfig",
        "interface gpon {slot}/{pon}\n"
        "no onu {onu}\n"
        "exit",
        "end\nconfig", FH_ERRORS, FH_GONE),
]
BUILTIN_BY_KEY = {s.key: s for s in BUILTINS}


def builtin_for(vendor: str | None, model: str | None, action: str) -> Script | None:
    """O modelo da Lumio para a OLT (Fiberhome: AN6000 pelo nome do modelo; senão AN5516)."""
    vendor = vendor or "huawei"
    if vendor == "fiberhome":
        family = "an6000" if (model or "").upper().startswith("AN6") else "an5516"
        return BUILTIN_BY_KEY.get(f"fiberhome-{family}-{action}")
    return BUILTIN_BY_KEY.get(f"{vendor}-{action}")


def lines(text: str | None) -> list[str]:
    return [ln.rstrip() for ln in (text or "").splitlines() if ln.strip() and not ln.lstrip().startswith("#")]


def unknown_fields(text: str, *, session: bool = False) -> list[str]:
    allowed = SESSION_FIELDS if session else FIELDS
    used = FIELD_RE.findall("\n".join(lines(text)))
    return sorted({f for f in used if f not in allowed})


def used_fields(text: str) -> set[str]:
    return set(FIELD_RE.findall("\n".join(lines(text))))


def description(template: str | None, customer: str | None, serial: str) -> str:
    """Descrição da ONU: sem aspas e espaços repetidos, no máximo 64 caracteres."""
    text = (template or "{cliente}").replace("{cliente}", customer or serial).replace("{serial}", serial)
    text = re.sub(r"[\"'\\?]", "", text)
    return re.sub(r"\s+", "_", text.strip())[:64] or serial


def split_pon(pon: str) -> tuple[str, str, str]:
    """"0/1/3" (Huawei) ou "1/3" (Fiberhome) -> (frame, slot, porta)."""
    parts = pon.split("/")
    if len(parts) == 3:
        return parts[0], parts[1], parts[2]
    if len(parts) == 2:
        return "0", parts[0], parts[1]
    raise ValueError(f"PON {pon} fora do formato frame/slot/porta ou slot/porta")


class MissingField(ValueError):
    pass


def values(item: dict) -> dict[str, str | None]:
    """Os campos de uma ONU da migração (None quando a migração não informou)."""
    serial = (item.get("serial") or "").upper().replace("-", "")
    frame, slot, port = split_pon(item["pon"])
    s = lambda v: None if v is None or v == "" else str(v)       # noqa: E731
    return {
        "serial": serial, "porta_pon": item["pon"], "frame": frame, "slot": slot, "pon": port,
        "onu": str(item["onu_index"]),
        "perfil_linha": s(item.get("line_profile_id")), "perfil_servico": s(item.get("srv_profile_id")),
        "vlan": s(item.get("vlan")), "vlan_cliente": s(item.get("user_vlan") or item.get("vlan")),
        "gemport": s(item.get("gemport")), "tipo_onu": s(item.get("onu_type")),
        "descricao": description(item.get("description"), item.get("customer_name"), serial),
    }


def fill(text: str, vals: dict[str, str | None]) -> list[str]:
    out = []
    for line in lines(text):
        def sub(m: re.Match) -> str:
            v = vals.get(m.group(1))
            if v is None:
                label = FIELD_LABEL.get(m.group(1), m.group(1))
                raise MissingField(f"o script usa {{{m.group(1)}}}, mas a migração não informou o {label}")
            return v
        out.append(FIELD_RE.sub(sub, line))
    return out


def render(script: Script | dict, item: dict, password: str | None) -> dict:
    """Comandos prontos para o coletor (MissingField/ValueError quando falta algo)."""
    get = (lambda k: script[k]) if isinstance(script, dict) else (lambda k: getattr(script, k))  # noqa: E731
    vals = values(item)
    if item.get("action", "provision") == "provision" and not SERIAL_RE.match(vals["serial"]):
        raise ValueError(f"serial {item.get('serial')} fora do formato (ex.: HWTC1A2B3C4D, FHTT1A2B3C4D)")
    return {
        "script_name": get("name"),
        "session_start": fill(get("session_start"), {"senha": password}),
        "commands": fill(get("commands"), vals),
        "recover": fill(get("recover"), {}),
        "error_patterns": lines(get("error_patterns")),
        "ignore_patterns": lines(get("ignore_patterns")),
    }


def requirements(script: Script | dict) -> list[str]:
    """Campos da migração que o script exige (para validar ao criar a migração)."""
    text = script["commands"] if isinstance(script, dict) else script.commands
    return sorted(f for f in used_fields(text) if f in FIELD_LABEL)
