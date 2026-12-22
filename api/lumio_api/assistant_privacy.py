"""Assistente: tira dado pessoal do texto livre (pergunta, anotação) antes de ele sair.

O que vem das ferramentas já sai com marcador. Aqui é o texto que alguém digitou:
"como está o João da Silva?" tem de virar "como está o [NOME_1]?" já na primeira
pergunta. Os nomes e endereços são reconhecidos pelo cadastro do próprio provedor
(clientes e usuários); telefone, CPF/CNPJ e e-mail, pelo formato.

Na dúvida, mascara: as ferramentas recebem o valor real de volta, então a busca
funciona igual. Nome que não está no cadastro (ou com erro de digitação) pode passar.
"""

from __future__ import annotations

import re
import unicodedata

import asyncpg

_FROM = "áàâãäéèêëíìîïóòôõöúùûüçñ"
_TO = "aaaaaeeeeiiiiooooouuuucn"


def fold_sql(expr: str) -> str:
    """Minúsculas e sem acento, no banco."""
    return f"translate(lower({expr}), '{_FROM}', '{_TO}')"


def fold(text: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKD", text.lower()) if not unicodedata.combining(c))


EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
DOCUMENT = re.compile(r"(?<![\w.])(?:\d{3}\.\d{3}\.\d{3}-?\d{2}|\d{2}\.\d{3}\.\d{3}/\d{4}-?\d{2}|\d{14})(?!\w)")
PHONE = re.compile(r"(?<![\w.])(?:\+?55\s?)?(?:\(\d{2}\)\s?|\d{2}[\s-]?)?9?\d{4}[\s-]?\d{4}(?![\w])")
TOKEN = re.compile(r"\[[A-Z]+_\d+\]")
WORD = re.compile(r"[^\W\d_]+")
STREET = re.compile(r"\b(?:rua|r\.|avenida|av\.?|travessa|alameda|rodovia|estrada)\s+(?=\w)", re.IGNORECASE)
STREET_WORD = re.compile(r"\s*(\w+)")
HOUSE_NUMBER = re.compile(r"\s*,?\s*(?:n[ºo°.]*\s*)?\d{1,5}\b", re.IGNORECASE)

LINK = {"de", "da", "do", "das", "dos", "e"}
PLACE_CUE = {"bairro", "bairros", "cidade", "olt", "olts", "regiao", "distrito"}
PERSON_CUE = {"cliente", "assinante", "sr", "sra", "senhor", "senhora", "dona"}
# Palavras do dia a dia do NOC que também aparecem em nome de empresa: nunca são nome sozinhas.
COMMON = LINK | PLACE_CUE | PERSON_CUE | set("""
    a o as os um uma uns umas ao aos na no nas nos em com sem por pra para pelo pela que qual quais quem quando
    quanto quantos quantas como onde porque se ja nao sim mais menos muito muita muitos muitas todo todos toda todas
    este esta estes estas esse essa esses essas isso isto aquele aquela ele ela eles elas eu voce voces meu minha seu
    sua nosso nossa foi sao ser esta estao estava tem tinha ter ha vai vou pode posso preciso quero me mim nos
    agora hoje ontem amanha dia dias hora horas minuto minutos semana mes ano ultimo ultima ultimos ultimas
    mostra mostre lista liste listar resuma resumo resumir diga fale explica explique escreva manda mande mensagem
    avisar aviso avisos verifica verifique procura procure busca busque ver veja olha ajuda
    clientes assinantes rede redes sinal sinais alarme alarmes chamado chamados cto ctos pon pons onu onus porta portas
    fibra rompimento queda caiu caiu caiu offline online critico criticos critica grave graves menor normal baixo baixa
    alto alta ruim bom boa pior piorando servico servicos internet tecnico tecnicos equipe atendimento manutencao
    manutencoes problema problemas proximo passo afetados afetado endereco telefone nome serial codigo plano casa
    centro rua avenida situacao status relatorio energia luz potencia aberto abertos fechado encerrado responsavel
    oi ola tudo bem obrigado obrigada bom tarde noite favor comeco comecar primeiro primeira segundo antes depois
""".split())


def _words(text: str) -> list[str]:
    return WORD.findall(fold(text))


def _in_order(part: list[str], name: list[str]) -> bool:
    it = iter(name)
    return all(w in it for w in part)


def _formats(vault, text: str) -> str:
    for kind, rx in (("EMAIL", EMAIL), ("DOCUMENTO", DOCUMENT), ("TELEFONE", PHONE)):
        text = rx.sub(lambda m, k=kind: vault.token(k, m.group(0)), text)
    return text


def _streets(vault, text: str, addresses: list[str]) -> str:
    out, pos = [], 0
    for m in STREET.finditer(text):
        if m.start() < pos:
            continue
        ends, words, at = [], [], m.end()
        while len(words) < 8 and (w := STREET_WORD.match(text, at)):
            words.append(w.group(1))
            ends.append(w.end())
            at = w.end()
        size = next((n for n in range(len(words), 0, -1)
                     if fold(words[n - 1]) not in LINK
                     and any(f" {' '.join(map(fold, words[:n]))} " in a for a in addresses)), 0)
        if not size:                                  # rua fora do cadastro: vai pelas maiúsculas
            for n, w in enumerate(words, 1):
                if w[0].isupper() or w[0].isdigit():
                    size = n
                elif fold(w) not in LINK:
                    break
        if not size:
            continue
        end = ends[size - 1]
        if number := HOUSE_NUMBER.match(text, end):
            end = number.end()
        out += [text[pos:m.start()], vault.token("ENDERECO", text[m.start():end])]
        pos = end
    return "".join(out) + text[pos:]


def _names(vault, text: str, names: list[list[str]], places: set[str]) -> str:
    # marcadores já postos não são palavras (e separam o que está dos dois lados)
    plain = TOKEN.sub(lambda m: "|" * len(m.group(0)), text)
    found = list(WORD.finditer(plain))
    key = [fold(m.group(0)) for m in found]
    first = {n[0] for n in names if n}
    known = {w for n in names for w in n}
    out, pos, i = [], 0, 0
    while i < len(found):
        if key[i] in COMMON or len(key[i]) < 2:
            i += 1
            continue
        limit = i + 1                                 # até onde o trecho pode ir: só espaço entre as palavras
        while (limit < len(found) and limit - i < 8 and (key[limit] in LINK or key[limit] not in COMMON)
               and re.fullmatch(r"[ .'’-]+", plain[found[limit - 1].end():found[limit].start()])):
            limit += 1
        before = next((k for k in reversed(key[:i]) if k not in LINK), "")
        if before in PLACE_CUE:
            size = next((n for n in range(limit - i, 0, -1) if " ".join(key[i:i + n]) in places), 0)
            if size:
                i += size
                continue
        size = 0
        for n in range(limit - i, 0, -1):
            part = [k for k in key[i:i + n] if k not in LINK]
            if key[i + n - 1] in LINK:
                continue
            if len(part) >= 2 and any(_in_order(part, name) for name in names):
                size = n
                break
        if not size and (key[i] in first or (before in PERSON_CUE and key[i] in known)):
            size = 1
        if size:                                      # sobrenome fora do cadastro (ou errado) vai junto
            n = size
            while i + n < limit:
                n += 1
                if found[i + n - 1].group(0)[0].isupper():
                    size = n
                elif key[i + n - 1] not in LINK:
                    break
            start, end = found[i].start(), found[i + size - 1].end()
            out += [text[pos:start], vault.token("NOME", text[start:end])]
            pos = end
            i += size
        else:
            i += 1
    return "".join(out) + text[pos:]


async def protect(db: asyncpg.Connection, vault, texts: list[str | None]) -> list[str | None]:
    """Devolve os textos com os dados pessoais trocados por marcadores do `vault`."""
    done = [_formats(vault, vault.mask(t)) if t else t for t in texts]
    words = sorted({w for t in done if t for w in _words(TOKEN.sub(" ", t)) if len(w) >= 2 and w not in COMMON})
    if not words:
        return done
    rx = rf"\y({'|'.join(words)})\y"                  # só letras: não há o que escapar
    rows = await db.fetch(
        f"SELECT DISTINCT {fold_sql('name')} AS v, 'name' AS kind FROM customers WHERE {fold_sql('name')} ~ $1 "
        f"UNION ALL SELECT {fold_sql('name')}, 'name' FROM users WHERE {fold_sql('name')} ~ $1 "
        f"UNION ALL SELECT DISTINCT {fold_sql('district')}, 'place' FROM customers WHERE {fold_sql('district')} ~ $1 "
        f"UNION ALL SELECT DISTINCT {fold_sql('city')}, 'place' FROM customers WHERE {fold_sql('city')} ~ $1 "
        f"UNION ALL SELECT {fold_sql('name')}, 'place' FROM olts WHERE {fold_sql('name')} ~ $1", rx)
    addresses: list[str] = []
    if any(t and STREET.search(t) for t in done):
        addresses = [f" {' '.join(re.findall(r'[^\W_]+', r['v']))} " for r in await db.fetch(
            f"SELECT DISTINCT {fold_sql('address')} AS v FROM customers WHERE {fold_sql('address')} ~ $1", rx)]
    names = [_words(r["v"]) for r in rows if r["kind"] == "name"]
    places = {" ".join(_words(r["v"])) for r in rows if r["kind"] == "place"}
    return [_names(vault, _streets(vault, t, addresses), names, places) if t else t for t in done]
