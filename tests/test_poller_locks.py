"""A leitura óptica lenta (Huawei pergunta a cada ONU) não pode segurar a de estado."""

import asyncio

from lumio_collector.poller import OltConfig, OltWorker


async def test_optica_lenta_nao_segura_o_estado():
    w = OltWorker(OltConfig(name="olt", host="127.0.0.1"), client=None, sink=None)
    async def ok(reachable, error=None):
        return None
    w._set_reachable = ok
    started = asyncio.Event()
    release = asyncio.Event()
    done: list[str] = []

    async def collect_optical():
        started.set()
        await release.wait()
        done.append("optical")

    async def collect_status():
        done.append("status")

    slow = asyncio.create_task(w.run_once(collect_optical))
    await started.wait()
    await asyncio.wait_for(w.run_once(collect_status), timeout=1)   # não espera a óptica
    assert done == ["status"]
    release.set()
    await slow
    assert done == ["status", "optical"]
