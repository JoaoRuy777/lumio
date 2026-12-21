"""Bairros do mapa da rede: um nome por bairro, em vez das grafias do cadastro.

O cadastro escreve o mesmo bairro de vários jeitos ("Expedicionário Alberto Herrera",
"Expedicionario Alberto Herreira", "EXPEDICIONÁRIO ALBERTO HE", cortado em 25 letras) e
às vezes põe a cidade ou um erro no lugar do bairro. Em cada cidade:

1. a chave do bairro é o nome sem acento, caixa nem abreviação ("Jd." -> "jardim");
2. grafias parecidas (um erro de digitação, nome cortado) viram uma só: a mais comum dá o nome;
   número diferente separa ("Jardim Damasco II" não é "Jardim Damasco III");
3. com a relação de bairros do provedor (por OLT, em district_groups), o bairro do cadastro que
   bate com um da relação fica com ele e com o grupo dele;
4. geolocalização: bairro com pouquíssimos clientes (ou com o nome da cidade) é quase sempre erro de
   cadastro: esses clientes vão para o bairro da maioria dos vizinhos a até NEAR_KM.

Só aparecem bairros com clientes.
"""

from __future__ import annotations

import math
import re
import unicodedata
from collections import Counter
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from functools import lru_cache


FUZZY = 0.88                 # semelhança mínima entre duas grafias do mesmo bairro
FUZZY_MIN = 9                # nome curto não vai por semelhança ("Vila Maria" não é "Vila Marina"): erro de
                             # digitação nele, com poucos clientes, fica para os vizinhos (geolocalização)
CUT_MIN = 22                 # nome cortado no cadastro (o ERP corta em 25 letras): prefixo desse tamanho
TINY = 3                     # bairro com menos clientes que isso: confere pelos vizinhos
NEIGHBORS = 7                # vizinhos consultados
NEAR_KM = 1.5                # mais longe que isso, o vizinho não diz nada sobre o bairro
CELL = 0.002                 # grade de ~200 m para achar os vizinhos sem comparar todos com todos

ABBREV = {
    "jd": "jardim", "jdm": "jardim", "jard": "jardim", "pq": "parque", "pque": "parque", "res": "residencial",
    "resid": "residencial", "conj": "conjunto", "cj": "conjunto", "hab": "habitacional", "nuc": "nucleo",
    "nucl": "nucleo", "vl": "vila", "prof": "professor", "profa": "professora", "sen": "senador",
    "chac": "chacara", "dist": "distrito", "distr": "distrito", "ind": "industrial", "cond": "condominio",
    "dr": "doutor", "ver": "vereador", "exp": "expedicionario", "sta": "santa", "sto": "santo",
    "s": "sao", "n": "nossa", "sra": "senhora", "nucleto": "nucleo", "sitios": "sitio", "chacaras": "chacara",
    "estancias": "estancia", "pres": "presidente", "pref": "prefeito",
}
NUMERAL = {"1": "i", "2": "ii", "3": "iii", "4": "iv", "5": "v", "6": "vi", "7": "vii", "8": "viii"}
ROMAN = set(NUMERAL.values())
# palavras que não distinguem um bairro de outro ("Jardim Vista Alegre" é "Bairro Vista Alegre")
KINDS = {"jardim", "parque", "residencial", "conjunto", "habitacional", "nucleo", "vila", "loteamento", "condominio",
         "sitio", "chacara", "recreio", "estancia"}
# palavra a mais que não muda o bairro ("Núcleo Hab. Presidente Jânio da Silva Quadros")
TITLES = {"presidente", "prefeito", "vereador", "doutor", "professor", "professora", "governador", "senador",
          "deputado", "monsenhor", "padre", "dom", "coronel", "engenheiro"}
GENERIC = KINDS | {"da", "de", "do", "das", "dos", "e"}


@lru_cache(maxsize=8192)
def district_key(name: str | None) -> str:
    """'Jd. Damasco 2' -> 'jardim damasco ii'; 'Centro (Rosália)' -> 'centro rosalia'."""
    if not name:
        return ""
    s = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode().lower()
    words = re.sub(r"[^a-z0-9]+", " ", s).split()
    words = [NUMERAL.get(w, ABBREV.get(w, w)) for w in words]
    if words and words[0] == "bairro" and len(words) > 1:
        words = words[1:]
    return " ".join(words)


@lru_cache(maxsize=8192)
def _parts(key: str) -> tuple[str, frozenset, frozenset]:
    """O que distingue o bairro (palavras próprias), os números e o tipo (jardim, parque...)."""
    words = key.split()
    return (" ".join(w for w in words if w not in GENERIC and w not in ROMAN),
            frozenset(w for w in words if w in ROMAN), frozenset(w for w in words if w in KINDS))


@lru_cache(maxsize=65536)          # as mesmas grafias voltam a cada montagem do mapa
def same_district(a: str, b: str, any_number: bool = False) -> bool:
    """Duas chaves são o mesmo bairro? Erro de digitação, nome cortado, "Jardim" a mais ou a menos
    ("Jardim Esmeralda" não é "Parque das Esmeraldas"). any_number: b sem número cobre "b I", "b II"
    (a relação do provedor diz "Terras de São Paulo" para todas as fases)."""
    if a == b:
        return True
    (ca, na, ka), (cb, nb, kb) = _parts(a), _parts(b)
    if not ca or not cb or not (ka <= kb or kb <= ka):
        return False
    if na != nb and not (any_number and not nb):
        return False
    if ca == cb:
        return True
    ta, tb = [w for w in ca.split() if w not in TITLES], [w for w in cb.split() if w not in TITLES]
    if ta != ca.split() or tb != cb.split():        # sem o título: "Jânio da Silva Quadros" = "Presidente Jânio..."
        return len(ta) >= 2 and same_district(" ".join(ta), " ".join(tb))
    short, long_ = sorted((a, b), key=len)
    if na == nb and len(short) >= CUT_MIN and long_.startswith(short):      # cortado no cadastro
        return True
    if min(len(ca), len(cb)) < FUZZY_MIN:
        return False
    sm = SequenceMatcher(None, ca, cb)
    return sm.real_quick_ratio() >= FUZZY and sm.quick_ratio() >= FUZZY and sm.ratio() >= FUZZY


def pretty(name: str) -> str:
    """'PARQUE RES. SANTA GERTRUDES' -> 'Parque Residencial Santa Gertrudes' (nome da relação, sem grafia no cadastro)."""
    small = {"da", "de", "do", "das", "dos", "e"}
    out = []
    for i, w in enumerate(re.sub(r"[.]", " ", name).split()):
        lw = w.lower()
        lw = ABBREV.get(lw, lw) if lw not in ("s", "n") else lw
        if lw.upper() in {r.upper() for r in ROMAN}:
            out.append(lw.upper())
        elif i and lw in small:
            out.append(lw)
        else:
            out.append(lw[:1].upper() + lw[1:])
    return " ".join(out)


def _tidy(raw: str) -> str:
    """Grafia do cadastro toda em maiúsculas ou minúsculas: com iniciais maiúsculas."""
    return pretty(raw) if raw == raw.upper() or raw == raw.lower() else raw


@dataclass
class Group:
    """Um bairro da relação do provedor (ex.: OLT CENTRO 2 -> Palmital)."""
    group: str
    name: str


@dataclass
class Districts:
    names: list[str | None]                                   # bairro de cada cliente
    groups: dict[str, list[str]] = field(default_factory=dict)  # "cidade|bairro" -> grupos da relação
    # (cidade, chave da grafia) -> bairro: para quem não está no mapa (sem coordenada), pela grafia
    alias: dict[tuple[str, str], str] = field(default_factory=dict)

    def of(self, city_key: str | None, raw: str | None) -> str | None:
        return self.alias.get((city_key or "", district_key(raw)))


def _neighbors_fn(points: list[tuple[float, float, str]]):
    """Bairro da maioria dos NEIGHBORS vizinhos a até NEAR_KM (None se não há vizinho perto).
    Grade de ~200 m, procurando em anéis cada vez maiores: no centro há milhares de clientes por km²."""
    grid: dict[tuple[int, int], list[tuple[float, float, str]]] = {}
    for p in points:
        grid.setdefault((math.floor(p[0] / CELL), math.floor(p[1] / CELL)), []).append(p)
    ring_km = CELL * 111.32 * 0.9                # menor lado de uma célula (a longitude encolhe com o cos)

    def vote(lat: float, lon: float) -> str | None:
        ci, cj = math.floor(lat / CELL), math.floor(lon / CELL)
        k = math.cos(math.radians(lat))
        near: list[tuple[float, str]] = []
        r = 0
        while True:
            for i in range(ci - r, ci + r + 1):
                for j in range(cj - r, cj + r + 1):
                    if max(abs(i - ci), abs(j - cj)) != r:
                        continue                 # só o anel novo
                    for p in grid.get((i, j), ()):
                        d = 111.32 * math.hypot(p[0] - lat, (p[1] - lon) * k)
                        if d <= NEAR_KM:
                            near.append((d, p[2]))
            # quem está fora dos anéis já vistos fica a mais de r * ring_km
            if r * ring_km > NEAR_KM or (len(near) >= NEIGHBORS and sorted(near)[NEIGHBORS - 1][0] <= r * ring_km):
                break
            r += 1
        if not near:
            return None
        near.sort(key=lambda x: x[0])
        return Counter(name for _, name in near[:NEIGHBORS]).most_common(1)[0][0]
    return vote


def _city(members: list[tuple[int, str, float, float]], city_key: str, relation: list[Group],
          names: list[str | None], groups: dict[str, list[str]], alias: dict[tuple[str, str], str]) -> None:
    """members: (posição do cliente, bairro como no cadastro, lat, lon) de uma cidade."""
    by_key: dict[str, list[int]] = {}
    spelling: dict[str, Counter] = {}
    for idx, raw, _, _ in members:
        k = district_key(raw)
        by_key.setdefault(k, []).append(idx)
        spelling.setdefault(k, Counter())[" ".join((raw or "").split())] += 1

    # 1) relação do provedor: a grafia do cadastro que bate com o bairro da relação fica com ele
    canon: dict[str, str] = {}                  # chave do cadastro -> chave canônica
    rel_groups: dict[str, list[str]] = {}       # chave canônica (da relação) -> grupos
    rel_keys: list[str] = []
    rel_names: dict[str, str] = {}             # chave canônica -> nome como na relação
    direct: set[str] = set()                    # grafias que são o bairro da relação (não só do distrito dele)
    for g in relation:
        rk = district_key(g.name)
        if not rk:
            continue
        hit = next((k for k in rel_keys if same_district(k, rk)), None)    # repetido na relação (outra OLT)
        rk = hit or rk
        if not hit:
            rel_keys.append(rk)
            rel_names[rk] = g.name
        if g.group not in rel_groups.setdefault(rk, []):
            rel_groups[rk].append(g.group)
    order = sorted(by_key, key=lambda k: -len(by_key[k]))
    for k in order:
        if not k or k == city_key:              # "Marília" no bairro não é o "Jardim Marília" da relação
            continue
        hit = next((rk for rk in rel_keys if same_district(k, rk, any_number=True)), None)
        if hit and _parts(k)[1] == _parts(hit)[1]:
            direct.add(k)
        if hit is None and rel_keys:
            # distrito entre parênteses: "Centro (Rosália)" é do "Rosália" da relação, e
            # "Residencial Montana (Padre Nóbrega)" é o "Res. Montana" (sem o distrito, só nome longo)
            raw = spelling[k].most_common(1)[0][0]
            inside = district_key(" ".join(re.findall(r"\((.*?)\)", raw)))
            base = district_key(re.sub(r"\(.*?\)", " ", raw))
            hit = next((rk for rk in rel_keys if inside and rk == inside), None) or next(
                (rk for rk in rel_keys if base != k and len(_parts(base)[0]) >= 7
                 and same_district(base, rk, any_number=True)), None)
        if hit:
            canon[k] = hit

    # 2) as outras grafias: cada uma junta-se à mais comum parecida com ela
    heads: list[str] = list(dict.fromkeys(canon.values()))
    for k in order:
        if not k or k in canon:
            continue
        hit = None if k == city_key else next((h for h in heads if same_district(k, h)), None)
        canon[k] = hit or k
        if not hit:
            heads.append(k)

    members_of: dict[str, list[int]] = {}
    votes: dict[str, Counter] = {}
    for k, idxs in by_key.items():
        h = canon.get(k, "")
        members_of.setdefault(h, []).extend(idxs)
        votes.setdefault(h, Counter()).update(spelling[k])
    display = {h: _tidy(votes[h].most_common(1)[0][0]) for h in members_of if h}
    for h, name in rel_names.items():           # da relação: a grafia mais comum que é ele mesmo
        exact = Counter({s: n for s, n in votes.get(h, {}).items() if district_key(s) in direct})
        if h in display:
            display[h] = _tidy(exact.most_common(1)[0][0]) if exact else pretty(name)

    # 3) geolocalização: bairro minúsculo, vazio ou com o nome da cidade vai para o dos vizinhos
    pos = {idx: (lat, lon) for idx, _, lat, lon in members}
    weak = {h for h, idxs in members_of.items()
            if not h or h == city_key or (len(idxs) < TINY and h not in rel_groups)}
    strong = [(pos[i][0], pos[i][1], h) for h, idxs in members_of.items() if h not in weak for i in idxs]
    vote = _neighbors_fn(strong) if strong else None
    for h, idxs in members_of.items():
        for i in idxs:
            final = h if h not in weak else (vote(*pos[i]) if vote else None) or h or None
            names[i] = display.get(final) if final else None
    for h, gs in rel_groups.items():
        if h in display:
            groups[display[h]] = gs
    for k, h in canon.items():
        if h and h not in weak:
            alias[(city_key, k)] = display[h]


def assign(customers: list, city_keys: list[str | None], relation: dict[str, list[Group]]) -> Districts:
    """customers: district, lat, lon; city_keys: a cidade de cada um (mapcity); relation: cidade -> bairros."""
    names: list[str | None] = [None] * len(customers)
    by_city: dict[str | None, list[tuple[int, str, float, float]]] = {}
    for i, (c, k) in enumerate(zip(customers, city_keys)):
        by_city.setdefault(k, []).append((i, c["district"] or "", c["lat"], c["lon"]))
    out = Districts(names, {})
    for k, members in by_city.items():
        groups: dict[str, list[str]] = {}
        _city(members, k or "", relation.get(k or "", []), names, groups, out.alias)
        for name, gs in groups.items():
            out.groups[f"{k or ''}|{name}"] = gs
    return out


GROUP_LINE = re.compile(r"^(\S.*?)(?:\t+|\s{2,}|\s*[:;]\s*)(\S.*)$")


def parse_relation(text: str) -> list[Group]:
    """A relação colada da planilha: a linha do grupo traz o primeiro bairro ao lado (separado por
    tabulação, dois espaços, ":" ou ";"); as linhas recuadas são os outros bairros do grupo.

        CENTRO 2     PALMITAL
            JARDIM CRISTO REI
        ROSALIA    ROSALIA
    """
    out: list[Group] = []
    group: str | None = None
    for line in text.splitlines():
        if not line.strip():
            continue
        if not line[0].isspace():
            m = GROUP_LINE.match(line.rstrip())
            group, first = (m.group(1).strip(), m.group(2).strip()) if m else (line.strip(), None)
            if first:
                out.append(Group(group, first))
        elif group is not None:
            out.append(Group(group, line.strip()))
        else:
            raise ValueError(f"bairro antes do primeiro grupo: {line.strip()!r}")
    return out
