"""Comandos de provisionamento da Huawei (MA5600T/MA5800) pela linha de comando.

Na conexão: `enable` e `config`. Provisionar uma ONU na PON F/S/P com o ONT ID N:

    interface gpon F/S
    ont add P N sn-auth SERIAL omci ont-lineprofile-id L ont-srvprofile-id S desc "DESC"
    quit
    service-port vlan V gpon F/S/P ont N gemport G multi-service user-vlan U tag-transform translate

Tirar da OLT de origem:

    undo service-port port F/S/P ont N
    interface gpon F/S
    ont delete P N
    quit

A sintaxe segue o manual do MA5800 (V100R019). Confira numa OLT de laboratório antes
do primeiro uso em produção: firmware diferente pode pedir outra ordem de parâmetros.
"""

from __future__ import annotations

import re

# Respostas de erro da CLI Huawei
ERROR_RE = re.compile(r"^\s*(Failure:.*|% .*|Error:.*|.*Unknown command.*|.*Parameter error.*|.*Incomplete command.*)$",
                      re.IGNORECASE | re.MULTILINE)
SERIAL_RE = re.compile(r"^[A-Z0-9]{4}[0-9A-F]{8}$|^[0-9A-F]{16}$")


def _split(pon: str) -> tuple[str, int]:
    frame, slot, port = (int(x) for x in pon.split("/"))
    return f"{frame}/{slot}", port


def description(template: str, customer: str | None, serial: str) -> str:
    """Descrição da ONU: sem aspas e espaços repetidos, no máximo 64 caracteres."""
    text = template.replace("{cliente}", customer or serial).replace("{serial}", serial)
    text = re.sub(r"[\"'\\?]", "", text)
    return re.sub(r"\s+", "_", text.strip())[:64] or serial


def provision(item: dict) -> list[str]:
    serial = item["serial"].upper().replace("-", "")
    if not SERIAL_RE.match(serial):
        raise ValueError(f"serial {item['serial']} fora do formato da Huawei (ex.: HWTC1A2B3C4D)")
    fs, port = _split(item["pon"])
    ont = item["onu_index"]
    desc = description(item.get("description") or "{cliente}", item.get("customer_name"), serial)
    return [
        f"interface gpon {fs}",
        f"ont add {port} {ont} sn-auth {serial} omci ont-lineprofile-id {item['line_profile_id']} "
        f"ont-srvprofile-id {item['srv_profile_id']} desc \"{desc}\"",
        "quit",
        f"service-port vlan {item['vlan']} gpon {item['pon']} ont {ont} gemport {item['gemport']} "
        f"multi-service user-vlan {item['user_vlan'] or item['vlan']} tag-transform translate",
    ]


def remove(item: dict) -> list[str]:
    fs, port = _split(item["pon"])
    ont = item["onu_index"]
    return [
        f"undo service-port port {item['pon']} ont {ont}",
        f"interface gpon {fs}",
        f"ont delete {port} {ont}",
        "quit",
    ]


SESSION_START = ["enable", "config"]          # uma vez por conexão
RECOVER = ["return", "config"]               # depois de um erro: volta ao modo config
# ao tirar da origem, "não existe" não é erro (alguém já tirou)
ALREADY_GONE_RE = re.compile(r"does not exist|not exist|no service virtual port", re.IGNORECASE)


def error_in(output: str, *, removing: bool = False) -> str | None:
    """A primeira linha de erro da resposta, ou None se a OLT aceitou."""
    m = ERROR_RE.search(output)
    if m is None or (removing and ALREADY_GONE_RE.search(m.group(1))):
        return None
    return m.group(1).strip()
