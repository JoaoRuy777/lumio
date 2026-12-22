"""Fila principal da central: o que não pede ação sai dela, mas continua aberto."""

from .conftest import needs_db
from .test_customers import serials
from .test_dashboard import get, net  # noqa: F401

pytestmark = needs_db


async def test_fila_principal(client, net, pool):
    onus = await serials(client, net)
    picks = [onus[("0/1/0", i)] for i in range(5)]
    tid = await pool.fetchval("SELECT tenant_id FROM onus WHERE id = $1::uuid", picks[0]["id"])

    async def alarm(onu, kind="onu_offline", baseline=False):
        return str(await pool.fetchval(
            "INSERT INTO alarms (tenant_id, olt_id, pon_id, onu_id, kind, severity, dedup_key, source, event_ts, "
            "first_seen_at, last_seen_at, baseline) SELECT tenant_id, olt_id, pon_id, id, $2, 'minor', $2 || id, 'poll', "
            "now(), now(), now(), $3 FROM onus WHERE id = $1::uuid RETURNING id", onu["id"], kind, baseline))

    async def queue(name):
        page = await get(client, net, "/alarms", queue=name)
        assert page["total"] == len(page["items"])
        return {a["id"] for a in page["items"]}

    real, old, no_customer, moved, weak = [await alarm(o, *a) for o, a in zip(picks, (
        (), ("onu_offline", True), (), (), ("onu_rx_low",)))]

    # sem clientes cadastrados, "sem cliente" não esconde nada
    assert await queue("main") == {real, no_customer, moved, weak} and await queue("background") == {old}

    for o in (picks[0], picks[1], picks[3], picks[4]):
        await pool.execute("INSERT INTO customers (tenant_id, name, onu_serial) VALUES ($1, 'Cliente', $2)", tid, o["serial"])
    # o mesmo serial online em outra posição
    await pool.execute("INSERT INTO onus (tenant_id, olt_id, pon_id, onu_index, serial, online) "
                       "SELECT tenant_id, olt_id, pon_id, 99, serial, true FROM onus WHERE id = $1::uuid", picks[3]["id"])
    assert await queue("main") == {real, weak}
    assert await queue("background") == {old, no_customer, moved}
    assert await queue("all") == {real, old, no_customer, moved, weak}       # nada some

    overview = await get(client, net, "/overview")
    assert overview["alarms"]["total"] == 2 and {a["id"] for a in overview["recent_alarms"]} == {real, weak}
    assert (await get(client, net, "/overview/history"))["hours"][-1]["open"] == 2
    assert (await get(client, net, f"/olts/{net['olt_id']}"))["active_alarms"] == 2

    # quem assume leva o alarme para a fila
    assert (await client.post(f"/api/alarms/{old}/assign", headers=net["headers"], json={})).status_code == 200
    assert await queue("main") == {real, weak, old}
