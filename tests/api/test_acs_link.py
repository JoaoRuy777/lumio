"""Integração com o ACS TR-069: endereço por provedor, só admin altera, todos veem em /auth/me."""

import pytest

from .conftest import needs_db, signup

pytestmark = needs_db


async def definir(client, h, url):
    return await client.put("/api/acs-link", headers=h, json={"url": url})


async def test_comeca_sem_acs_e_admin_define(client):
    h = await signup(client)
    assert (await client.get("/api/auth/me", headers=h)).json()["acs_url"] is None
    assert (await client.get("/api/acs-link", headers=h)).json() == {"url": None}

    r = await definir(client, h, "  acs.provedora.com.br/ ")
    assert r.status_code == 200, r.text
    assert r.json() == {"url": "https://acs.provedora.com.br"}            # https por padrão, sem barra no fim
    assert (await client.get("/api/auth/me", headers=h)).json()["acs_url"] == "https://acs.provedora.com.br"

    assert (await definir(client, h, "http://10.0.0.5:8080")).json() == {"url": "http://10.0.0.5:8080"}
    assert (await definir(client, h, "")).json() == {"url": None}          # vazio desliga o botão
    assert (await client.get("/api/auth/me", headers=h)).json()["acs_url"] is None


@pytest.mark.parametrize("url", ["javascript:alert(1)", "ftp://acs.x.com", "https://user:senha@acs.x.com",
                                 "https://acs.x.com/?a=1", "https://", "https://acs x.com"])
async def test_endereco_invalido(client, url):
    h = await signup(client)
    assert (await definir(client, h, url)).status_code == 422


async def test_so_admin_altera_e_operador_ve_o_endereco(client):
    h = await signup(client, company="Fibra Sul", email="admin@fibrasul.com.br")
    await definir(client, h, "https://acs.fibrasul.com.br")
    r = await client.post("/api/users", headers=h, json={
        "name": "Op", "email": "op@fibrasul.com.br", "password": "senha-forte-123", "role": "operator"})
    assert r.status_code == 201, r.text
    login = await client.post("/api/auth/login", json={"email": "op@fibrasul.com.br", "password": "senha-forte-123"})
    hop = {"Authorization": f"Bearer {login.json()['access_token']}"}
    assert (await client.get("/api/auth/me", headers=hop)).json()["acs_url"] == "https://acs.fibrasul.com.br"
    assert (await definir(client, hop, "https://outro.com")).status_code == 403
    assert (await client.get("/api/acs-link", headers=hop)).status_code == 403


async def test_cada_provedor_tem_o_seu_e_fica_na_auditoria(client):
    a = await signup(client, company="Provedor A", email="admin@a.com.br")
    b = await signup(client, company="Provedor B", email="admin@b.com.br")
    await definir(client, a, "https://acs.a.com.br")
    assert (await client.get("/api/auth/me", headers=b)).json()["acs_url"] is None
    audit = (await client.get("/api/audit-log", headers=a, params={"category": "acs"})).json()
    [e] = audit["items"]
    assert e["action_label"] == "Alterou o endereço do ACS TR-069"
    assert e["details"] == {"url": "https://acs.a.com.br", "before": None}
