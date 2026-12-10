"""Mensagens de WhatsApp aos clientes: textos padrão por tipo de manutenção, montagem
com os dados do cliente e telefone no formato da Meta.

Usado pelo notificador (envio) e pela API (prévia na tela). Só Python puro.

O texto vai dentro do campo {{1}} de um modelo aprovado na Meta, e a Meta não aceita
quebra de linha, tabulação nem mais de 4 espaços seguidos dentro de um campo: por isso
o texto é montado em um parágrafo só.
"""

from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone

BRT = timezone(timedelta(hours=-3))

KINDS = {
    "preventiva": "Manutenção preventiva",
    "corretiva": "Manutenção corretiva",
    "emergencial": "Manutenção emergencial",
    "troca_equipamento": "Troca de equipamento na central",
    "migracao": "Migração de OLT/PON",
}
MOMENTS = {"before": "Aviso antes", "after": "Ao finalizar"}

PLACEHOLDERS = {
    "nome": "primeiro nome do cliente",
    "provedor": "nome do provedor",
    "data": "dia do início (ex.: 12/12)",
    "inicio": "hora do início (ex.: 02:00)",
    "fim": "hora do fim (ex.: 05:00)",
    "bairro": "bairro do cliente",
}

AFTER_COMMON = ("Se a internet não voltar, desligue o equipamento da tomada por 30 segundos e ligue de novo. "
                "Persistindo, fale com a {provedor}.")

DEFAULTS: dict[tuple[str, str], str] = {
    ("preventiva", "before"):
        "Olá, {nome}! A {provedor} fará uma manutenção preventiva na rede da sua região no dia {data}, "
        "das {inicio} às {fim}. Nesse período a internet pode ficar instável ou fora do ar por alguns minutos. "
        "Agradecemos a compreensão.",
    ("preventiva", "after"):
        "Olá, {nome}! A manutenção preventiva na rede da sua região foi concluída e o serviço está normalizado. "
        + AFTER_COMMON,
    ("corretiva", "before"):
        "Olá, {nome}! A {provedor} fará uma manutenção corretiva na rede da sua região no dia {data}, "
        "das {inicio} às {fim}, para resolver uma instabilidade. A internet pode cair durante esse período. "
        "Agradecemos a compreensão.",
    ("corretiva", "after"):
        "Olá, {nome}! A manutenção corretiva na rede da sua região foi concluída e a conexão está normalizada. "
        + AFTER_COMMON,
    ("emergencial", "before"):
        "Olá, {nome}! Identificamos um problema na rede da sua região e a equipe da {provedor} está em "
        "manutenção emergencial agora, com previsão de término às {fim}. Não é preciso abrir chamado: "
        "avisaremos assim que normalizar.",
    ("emergencial", "after"):
        "Olá, {nome}! A manutenção emergencial na sua região foi concluída e a internet está normalizada. "
        "Obrigado pela paciência. " + AFTER_COMMON,
    ("troca_equipamento", "before"):
        "Olá, {nome}! A {provedor} vai trocar equipamentos da central que atende a sua região no dia {data}, "
        "das {inicio} às {fim}. A internet ficará fora do ar por alguns minutos nesse período. "
        "Não é preciso fazer nada.",
    ("troca_equipamento", "after"):
        "Olá, {nome}! A troca de equipamentos da central foi concluída e a sua internet está funcionando. "
        + AFTER_COMMON,
    ("migracao", "before"):
        "Olá, {nome}! Para melhorar a sua conexão, a {provedor} vai transferir o seu acesso para um "
        "equipamento novo na central no dia {data}, entre {inicio} e {fim}. A internet pode ficar fora do ar "
        "por alguns minutos. Não é preciso fazer nada.",
    ("migracao", "after"):
        "Olá, {nome}! A transferência do seu acesso foi concluída e a internet já está funcionando. "
        + AFTER_COMMON,
}

# O que a conta precisa ter aprovado na Meta (categoria Utilidade, idioma português do Brasil)
META_TEMPLATE_BODY = "Aviso da sua operadora de internet: {{1}}"
MAX_LEN = 900

_PH = re.compile(r"\{(\w+)\}")


def first_name(name: str | None) -> str:
    parts = (name or "").split()
    return parts[0].capitalize() if parts else "cliente"


def context(*, customer_name: str | None, provider: str, starts_at: datetime | None, ends_at: datetime | None,
            district: str | None = None) -> dict[str, str]:
    start = starts_at.astimezone(BRT) if starts_at else None
    end = ends_at.astimezone(BRT) if ends_at else None
    return {
        "nome": first_name(customer_name),
        "provedor": provider,
        "data": start.strftime("%d/%m") if start else "",
        "inicio": start.strftime("%H:%M") if start else "",
        "fim": end.strftime("%H:%M") if end else "",
        "bairro": district or "sua região",
    }


def render(body: str, ctx: dict[str, str]) -> str:
    """Troca os campos ({nome}...) e deixa num parágrafo só (regra da Meta)."""
    text = _PH.sub(lambda m: ctx.get(m.group(1), m.group(0)), body)
    return " ".join(text.split())[:MAX_LEN]


def unknown_placeholders(body: str) -> list[str]:
    return sorted({p for p in _PH.findall(body) if p not in PLACEHOLDERS})


def normalize_phone(raw: str | None) -> str | None:
    """Celular brasileiro no formato da Meta (5514999990000). Fixo ou inválido: None.

    Aceita "(14) 99999-0000", "014999990000", "+55 14 9 9999-0000"...; o primeiro
    número do campo vale (cadastros às vezes trazem dois, separados por / ou ;).
    """
    if not raw:
        return None
    first = re.split(r"[/;,]| ou ", raw)[0]
    digits = re.sub(r"\D", "", first)
    if digits.startswith("00"):
        digits = digits[2:]
    if digits.startswith("0"):
        digits = digits[1:]
    if len(digits) in (10, 11):
        digits = "55" + digits
    if not (len(digits) == 13 and digits.startswith("55")):
        return None                         # sem o 9 na frente: fixo (ou número antigo)
    ddd, number = digits[2:4], digits[4:]
    if ddd[0] == "0" or number[0] != "9":
        return None
    return digits
