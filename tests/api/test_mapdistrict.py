"""Bairros do mapa: um nome por bairro (grafias do cadastro), relação do provedor e geolocalização."""

import pytest

from lumio_api import mapdistrict as md


def test_chave_do_bairro():
    assert md.district_key("Jd. Damasco 2") == "jardim damasco ii"
    assert md.district_key("Centro (Rosália)") == "centro rosalia"
    assert md.district_key("BAIRRO VISTA ALEGRE") == "vista alegre"
    assert md.district_key("PROFA. LILIANE DE SOUSA GONZAGA") == "professora liliane de sousa gonzaga"
    assert md.district_key(None) == md.district_key("") == ""


@pytest.mark.parametrize("a, b, same", [
    ("Expedicionário Alberto Herrera", "Expedicionario Alberto Herreira", True),    # erro de digitação
    ("Expedicionário Alberto Herrera", "EXPEDICIONÁRIO ALBERTO HE", True),          # cortado em 25 letras
    ("Jardim Dirceu", "Dirceu", True),                                              # "Jardim" a menos
    ("Núcleo Habitacional Presidente Jânio da Silva Quadros", "NUCLEO HAB. JANIO DA SILVA QUADROS", True),
    ("Jardim Damasco II", "Jardim Damasco III", False),                             # número separa
    ("Firenze 2", "Firenze II", True),
    ("Jardim Esmeralda", "Parque das Esmeraldas", False),                           # tipos diferentes
    ("Sítios de Recreio Santa Gertrudes", "Parque Residencial Santa Gertrudes", False),
    ("Distrito Industrial", "Distrito Industrial Santo Barion", False),
    ("Vila Maria", "Vila Marina", False),
])
def test_mesmo_bairro(a, b, same):
    assert md.same_district(md.district_key(a), md.district_key(b)) is same


def test_le_a_relacao_colada():
    text = "CENTRO 2     PALMITAL\n    JARDIM CRISTO REI \n\nROSALIA\tROSALIA\nMACUL: JARDIM IPANEMA\n"
    assert md.parse_relation(text) == [md.Group("CENTRO 2", "PALMITAL"), md.Group("CENTRO 2", "JARDIM CRISTO REI"),
                                       md.Group("ROSALIA", "ROSALIA"), md.Group("MACUL", "JARDIM IPANEMA")]
    with pytest.raises(ValueError):
        md.parse_relation("   PALMITAL")


def _c(district, lat, lon):
    return {"district": district, "lat": lat, "lon": lon}


def test_nomes_relacao_e_geolocalizacao():
    palmital, cristo, longe = (-22.20, -49.94), (-22.23, -49.96), (-22.40, -50.20)
    customers = ([_c("Palmital", *palmital)] * 3 + [_c("PALMITAL", *palmital), _c("Jd. Palmital", *palmital)]
                 + [_c("Jardim Cristo Rei", *cristo)] * 3 + [_c("jardim cristo rey", *cristo)]
                 + [_c("Marília", *cristo), _c("Rua sem bairro", *palmital), _c("", *cristo)]   # erros: pelos vizinhos
                 + [_c("Sitio Isolado", *longe)]                                                # ninguém perto: fica
                 + [_c("Vila Maria", -22.21, -49.95)] * 4)                                      # fora da relação
    relation = {"marilia": [md.Group("CENTRO 2", "PALMITAL"), md.Group("CENTRO 2", "JARDIM CRISTO REI"),
                            md.Group("MACUL", "JARDIM CRISTO REI"), md.Group("MACUL", "JARDIM IPANEMA")]}
    out = md.assign(customers, ["marilia"] * len(customers), relation)
    assert out.names == (["Palmital"] * 5 + ["Jardim Cristo Rei"] * 4 + ["Jardim Cristo Rei", "Palmital",
                         "Jardim Cristo Rei", "Sitio Isolado"] + ["Vila Maria"] * 4)
    # só bairros com clientes; o repetido em duas OLTs fica nas duas
    assert out.groups == {"marilia|Palmital": ["CENTRO 2"], "marilia|Jardim Cristo Rei": ["CENTRO 2", "MACUL"]}
    assert out.of("marilia", "jd palmital") == "Palmital" and out.of("marilia", "Marília") is None
    # outra cidade: sem relação, as grafias se juntam do mesmo jeito
    other = md.assign([_c("Centro", -22.2, -49.6)] * 3 + [_c("CENTRO", -22.2, -49.6)], ["garca"] * 4, relation)
    assert other.names == ["Centro"] * 4 and other.groups == {}
