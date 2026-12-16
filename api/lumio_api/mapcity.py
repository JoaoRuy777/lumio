"""Cidades do mapa da rede: agrupa clientes, CTOs e OLTs por cidade.

O cadastro traz a cidade escrita de vários jeitos ("Marília", "Marilia", "GARÇA",
"Pedrinhas Paulista/SP") e às vezes nem traz. A chave da cidade é o nome sem acento,
caixa nem sufixo de estado; só vira cidade a chave com pelo menos MIN_CUSTOMERS
clientes no mapa. Quem fica sem cidade (vazia, "s/n", grafia rara) vai para a cidade
de centro mais próximo. CTO segue a maioria dos seus clientes e, sem clientes, a
cidade mais próxima; OLT idem.
"""

from __future__ import annotations

import math
import re
import unicodedata
from collections import Counter
from dataclasses import dataclass, field
from functools import lru_cache

MIN_CUSTOMERS = 20
FIT_KM = 15.0


def _km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Distância aproximada (equiretangular): basta para cidades a dezenas de km."""
    k = math.cos(math.radians((lat1 + lat2) / 2))
    return 111.32 * math.hypot(lat2 - lat1, (lon2 - lon1) * k)


@lru_cache(maxsize=4096)       # poucas grafias, muitos clientes
def city_key(name: str | None) -> str | None:
    """'Pedrinhas Paulista/SP' -> 'pedrinhas paulista'; 'GARÇA' -> 'garca'."""
    if not name:
        return None
    s = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode().lower()
    s = re.sub(r"\(.*?\)", " ", s)
    s = re.sub(r"\s*[/-]\s*[a-z]{2}\s*$", "", s.strip())
    s = " ".join(re.sub(r"[^a-z ]", " ", s).split())
    return s or None


def _median(xs: list[float]) -> float:
    xs = sorted(xs)
    n = len(xs)
    return xs[n // 2] if n % 2 else (xs[n // 2 - 1] + xs[n // 2]) / 2


def _pct(xs: list[float], p: float) -> float:
    xs = sorted(xs)
    return xs[min(len(xs) - 1, max(0, round(p * (len(xs) - 1))))]


@dataclass
class City:
    key: str
    name: str
    lat: float
    lon: float
    bounds: list[list[float]] = field(default_factory=list)   # [[sul, oeste], [norte, leste]], sem os pontos soltos


@dataclass
class Assignment:
    cities: dict[str, City]          # chave -> cidade, na ordem do número de clientes
    customers: list[str | None]      # chave de cada cliente (None: provedor sem cidades)
    ctos: list[str | None]
    olts: dict[str, str | None]      # id da OLT -> chave


def _nearest_fn(cities: list[City]):
    """Cidade mais próxima, lembrando a resposta por quadrado de ~1 km (CTOs vizinhas caem juntas)."""
    memo: dict[tuple[int, int], str] = {}
    pts = [(c.lat, c.lon, c.key) for c in cities]

    def nearest(lat: float | None, lon: float | None) -> str | None:
        if lat is None or lon is None or not pts:
            return None
        cell = (round(lat * 100), round(lon * 100))
        hit = memo.get(cell)
        if hit is None:
            k = math.cos(math.radians(lat))
            hit = memo[cell] = min(pts, key=lambda c: (c[0] - lat) ** 2 + ((c[1] - lon) * k) ** 2)[2]
        return hit
    return nearest


def assign(customers: list, ctos: list, olts: list) -> Assignment:
    """customers: city, lat, lon, cto_id, olt_id; ctos: id, lat, lon; olts: id, lat, lon (lat pode faltar)."""
    keys = [city_key(c["city"]) for c in customers]
    count = Counter(k for k in keys if k)
    real = [k for k, n in count.most_common() if n >= MIN_CUSTOMERS]
    if not real:
        return Assignment({}, [None] * len(customers), [None] * len(ctos), {o["id"]: None for o in olts})
    spelling: dict[str, Counter] = {k: Counter() for k in real}
    members: dict[str, list] = {k: [] for k in real}
    for c, k in zip(customers, keys):
        if k in members:
            spelling[k][c["city"].strip()] += 1
            members[k].append(c)
    cities = [City(k, spelling[k].most_common(1)[0][0],
                   _median([c["lat"] for c in members[k]]), _median([c["lon"] for c in members[k]])) for k in real]
    by_key = {c.key: c for c in cities}
    _nearest = _nearest_fn(cities)
    keys = [k if k in by_key else _nearest(c["lat"], c["lon"]) for c, k in zip(customers, keys)]

    # contorno de cada cidade para enquadrar o mapa: só quem está a até FIT_KM do centro (endereço
    # geocodificado em São Paulo não estica Quintana) e, desses, de 1% a 99%
    pts: dict[str, list] = {k: [] for k in by_key}
    for c, k in zip(customers, keys):
        city = by_key[k]
        if _km(city.lat, city.lon, c["lat"], c["lon"]) <= FIT_KM:
            pts[k].append(c)
    for k, ps in pts.items():
        city = by_key[k]
        if not ps:
            city.bounds = [[city.lat - 0.01, city.lon - 0.01], [city.lat + 0.01, city.lon + 0.01]]
            continue
        lats, lons = [p["lat"] for p in ps], [p["lon"] for p in ps]
        city.bounds = [[_pct(lats, 0.01), _pct(lons, 0.01)], [_pct(lats, 0.99), _pct(lons, 0.99)]]

    # votos: {cto: {cidade: clientes}}; dicionário comum (um Counter por CTO pesava com 27 mil)
    cto_votes: dict[str, dict[str, int]] = {}
    olt_votes: dict[str, dict[str, int]] = {}
    for c, k in zip(customers, keys):
        t = c["cto_id"]
        if t:
            v = cto_votes.get(t)
            if v is None:
                v = cto_votes[t] = {}
            v[k] = v.get(k, 0) + 1
        o = c["olt_id"]
        if o:
            v = olt_votes.setdefault(o, {})
            v[k] = v.get(k, 0) + 1
    top = lambda v: max(v, key=v.__getitem__)        # no empate, a primeira que apareceu
    cto_keys = [top(cto_votes[t["id"]]) if t["id"] in cto_votes else _nearest(t["lat"], t["lon"]) for t in ctos]
    olt_keys = {o["id"]: top(olt_votes[o["id"]]) if o["id"] in olt_votes else _nearest(o["lat"], o["lon"]) for o in olts}
    return Assignment(by_key, keys, cto_keys, olt_keys)
