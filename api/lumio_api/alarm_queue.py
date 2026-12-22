"""Fila principal da central: o que pede ação. O resto continua aberto e visível, em "Fora da fila".

Fica fora da fila (nada é apagado nem encerrado):
- falha que já existia quando a Lumio leu a ONU pela primeira vez (baseline);
- ONU sem cliente no cadastro (só se o provedor tem clientes cadastrados);
- ONU offline cujo serial está online em outra posição (mudou de PON ou de OLT).

Alarme que alguém assumiu nunca sai da fila. É calculado na consulta: cadastrou o cliente, o
alarme volta para a fila sozinho.
"""

from typing import Literal

Queue = Literal["main", "background", "all"]

# `a` = alarms. Sempre true/false (nunca NULL), para o NOT funcionar.
BACKGROUND = """(a.assigned_to IS NULL AND (
    a.baseline
    OR (a.onu_id IS NOT NULL AND a.kind IN ('onu_offline', 'onu_rx_low', 'onu_flapping')
        AND EXISTS (SELECT 1 FROM customers)
        AND NOT EXISTS (SELECT 1 FROM onus qn JOIN customers qc ON qc.tenant_id = qn.tenant_id AND qc.onu_serial = qn.serial
                         WHERE qn.id = a.onu_id))
    OR (a.kind = 'onu_offline'
        AND EXISTS (SELECT 1 FROM onus qn JOIN onus qx ON qx.tenant_id = qn.tenant_id AND qx.serial = qn.serial
                                                      AND qx.id <> qn.id AND qx.online
                     WHERE qn.id = a.onu_id))))"""

# alarme de topo, aberto e na fila principal
OPEN_MAIN = f"a.status <> 'cleared' AND a.parent_id IS NULL AND NOT {BACKGROUND}"
