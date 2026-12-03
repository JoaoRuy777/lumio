"""Gera a base FICTÍCIA de clientes da demonstração (Marília-SP).

    docker compose run --rm --no-deps tests python scripts/gen_clientes_marilia.py

Um cliente por ONU da rede-demo.yaml (mesmos seriais do simulador, que usa
semente fixa), com nome, telefone, endereço e coordenadas sorteados perto da
região de cada OLT. Nomes e endereços são inventados; os bairros são de
Marília apenas para o mapa fazer sentido. Saída: docs/demo/clientes-marilia.csv
(no formato que a tela Clientes importa).

Também gera as CTOs (docs/demo/ctos-marilia.csv, tela CTOs): os clientes de cada
PON são agrupados por proximidade em caixas 1:8 (umas cheias, outras com portas
livres), mais uma caixa 1:16 vazia por OLT (área de expansão, para a viabilidade).
Importe as CTOs ANTES dos clientes. O sorteio das CTOs usa outra semente, então os
clientes saem iguais aos de antes (só ganham as colunas cto e porta).
"""

from __future__ import annotations

import csv
import random
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "simulator"))
from lumio_sim.model import Network  # noqa: E402

OUT = ROOT / "docs" / "demo" / "clientes-marilia.csv"
OUT_CTOS = ROOT / "docs" / "demo" / "ctos-marilia.csv"
ABBR = {"olt-centro": "CEN", "olt-zona-norte": "ZN", "olt-zona-sul": "ZS", "olt-industrial": "IND", "olt-rural": "RUR"}

# centro aproximado de cada região e bairros (para o mapa fazer sentido)
REGIONS = {
    "olt-centro": ((-22.2140, -49.9460), ["Centro", "Fragata", "Senador Salgado Filho", "Barbosa"]),
    "olt-zona-norte": ((-22.1925, -49.9480), ["Palmital", "Jardim Maria Izabel", "Jardim Cavallari", "Nova Marília"]),
    "olt-zona-sul": ((-22.2385, -49.9430), ["Cascata", "Jardim Tangará", "Jardim Universitário", "Santa Antonieta"]),
    "olt-industrial": ((-22.2060, -49.9150), ["Distrito Industrial", "Parque das Nações", "Jardim Lavínia"]),
    "olt-rural": ((-22.2440, -49.9870), ["Padre Nóbrega", "Lácio", "Dirceu"]),
}
FIRST = ["Ana", "Bruno", "Carla", "Diego", "Eduarda", "Felipe", "Gabriela", "Henrique", "Isabela", "João", "Karina",
         "Lucas", "Mariana", "Nicolas", "Otávio", "Paula", "Rafael", "Sabrina", "Thiago", "Vanessa", "William",
         "Beatriz", "Caio", "Débora", "Fernanda", "Gustavo", "Larissa", "Matheus", "Natália", "Pedro", "Renata",
         "Samuel", "Tatiane", "Vinícius", "Yasmin", "Leonardo", "Camila", "André", "Juliana", "Marcelo"]
LAST = ["Silva", "Santos", "Oliveira", "Souza", "Rodrigues", "Ferreira", "Alves", "Pereira", "Lima", "Gomes",
        "Costa", "Ribeiro", "Martins", "Carvalho", "Almeida", "Lopes", "Soares", "Fernandes", "Vieira", "Barbosa",
        "Rocha", "Dias", "Nascimento", "Andrade", "Moreira", "Nunes", "Marques", "Machado", "Mendes", "Freitas"]
STREETS = ["Rua das Palmeiras", "Rua dos Ipês", "Rua Sete de Setembro", "Rua XV de Novembro", "Rua das Acácias",
           "Rua Santa Helena", "Rua São Paulo", "Rua Paraná", "Rua Bahia", "Rua Goiás", "Avenida das Indústrias",
           "Rua dos Girassóis", "Rua Tiradentes", "Rua Bom Jesus", "Rua das Orquídeas", "Rua Primavera",
           "Avenida Brasil", "Rua Minas Gerais", "Rua Amazonas", "Rua dos Jacarandás", "Rua Esperança"]
PLANS = ["300 Mega", "500 Mega", "500 Mega", "700 Mega", "1 Giga"]


def main() -> None:
    rng = random.Random(2026)
    cfg = yaml.safe_load((ROOT / "simulator" / "config" / "rede-demo.yaml").read_text(encoding="utf-8"))
    network = Network.from_config(cfg)
    OUT.parent.mkdir(parents=True, exist_ok=True)
    rows, code = [], 10_000
    by_pon: dict[tuple[str, str], list[list]] = {}
    for olt in network.olts.values():
        (lat0, lon0), districts = REGIONS[olt.name]
        for pon in olt.pons.values():
            # cada PON atende uma "rua" da região: clientes da mesma PON ficam perto
            plat, plon = lat0 + rng.gauss(0, 0.005), lon0 + rng.gauss(0, 0.005)
            district, street = rng.choice(districts), rng.choice(STREETS)
            for onu in pon.onus.values():
                code += rng.randint(1, 9)
                name = f"{rng.choice(FIRST)} {rng.choice(LAST)} {rng.choice(LAST)}"
                rows.append([
                    onu.serial, f"C{code}", name, f"(14) 9{rng.randint(6000, 9999)}-{rng.randint(1000, 9999)}",
                    f"{street}, {rng.randint(10, 2400)}", district, "Marília", rng.choice(PLANS),
                    f"{plat + rng.gauss(0, 0.0012):.6f}", f"{plon + rng.gauss(0, 0.0012):.6f}",
                ])
                by_pon.setdefault((olt.name, pon.name), []).append(rows[-1])
    ctos = make_ctos(by_pon)
    with OUT.open("w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f, delimiter=";")
        w.writerow(["serial", "codigo", "nome", "telefone", "endereco", "bairro", "cidade", "plano", "latitude", "longitude",
                    "cto", "porta"])
        w.writerows(rows)
    with OUT_CTOS.open("w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f, delimiter=";")
        w.writerow(["nome", "olt", "pon", "splitter", "portas", "latitude", "longitude", "endereco", "observacoes"])
        w.writerows(ctos)
    print(f"{len(rows)} clientes fictícios em {OUT.relative_to(ROOT)}")
    print(f"{len(ctos)} CTOs fictícias em {OUT_CTOS.relative_to(ROOT)}")


def make_ctos(by_pon: dict[tuple[str, str], list[list]]) -> list[list]:
    """Agrupa os clientes de cada PON em CTOs 1:8 e acrescenta a cada linha de cliente
    (lista mutável) as colunas cto e porta. Devolve as linhas do CSV de CTOs."""
    rng = random.Random(8)                     # semente própria: não mexe no sorteio dos clientes
    ctos, seq = [], {}
    for (olt, pon), clients in by_pon.items():
        clients = sorted(clients, key=lambda r: (round(float(r[8]), 3), float(r[9])))   # vizinhos juntos
        i = 0
        while i < len(clients):
            size = min(rng.choice([5, 6, 6, 7, 8]), len(clients) - i)
            group = clients[i:i + size]
            i += size
            seq[olt] = seq.get(olt, 0) + 1
            name = f"CTO-{ABBR[olt]}-{seq[olt]:03d}"
            lat = sum(float(r[8]) for r in group) / len(group) + rng.gauss(0, 0.0002)
            lon = sum(float(r[9]) for r in group) / len(group) + rng.gauss(0, 0.0002)
            street = group[0][4].rsplit(",", 1)[0]
            ctos.append([name, olt, pon, "1:8", 8, f"{lat:.6f}", f"{lon:.6f}", f"{street}, poste {rng.randint(1, 80)}", ""])
            for port, r in enumerate(group, start=1):
                r += [name, port]
    for olt, ((lat0, lon0), _) in REGIONS.items():      # expansão: caixa nova, ainda sem clientes
        seq[olt] = seq.get(olt, 0) + 1
        pon = next(p for (o, p) in by_pon if o == olt)
        ctos.append([f"CTO-{ABBR[olt]}-{seq[olt]:03d}", olt, pon, "1:16", 16,
                     f"{lat0 + rng.uniform(-0.006, 0.006):.6f}", f"{lon0 + rng.uniform(-0.006, 0.006):.6f}",
                     "Loteamento novo (expansão)", "instalada para novos clientes"])
    return ctos


if __name__ == "__main__":
    main()
