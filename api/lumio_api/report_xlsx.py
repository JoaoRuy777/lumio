"""Os relatórios prontos em Excel: as mesmas tabelas da tela, do CSV e do PDF, uma por aba."""

from __future__ import annotations

from . import management
from .reports import CAUSE_LABEL, KIND_LABEL, SEVERITY_LABEL, Period
from .xlsx import Col, Sheet, workbook

STATUS_LABEL = {"active": "Ativo", "acknowledged": "Reconhecido", "cleared": "Encerrado"}
SOURCE_LABEL = {"trap": "Trap", "poll": "Leitura"}


def _note(title: str, p: Period) -> str:
    return f"{title} · {p.label()} (horário de Brasília)"


def availability_xlsx(rep: dict, p: Period) -> bytes:
    return workbook([
        Sheet("Por OLT", [
            Col("OLT"), Col("ONUs", "int"), Col("Disponibilidade da rede (%)", "pct"),
            Col("Tempo de ONUs fora (min)", "dec1"), Col("Quedas de ONU", "int"), Col("Rompimentos de fibra", "int"),
            Col("Disponibilidade da gerência (%)", "pct"), Col("OLT inacessível (min)", "dec1"),
        ], [[o["olt"], o["onus"], o["availability_pct"], o["onu_downtime_min"], o["onu_outages"], o["fiber_cuts"],
             o["olt_management_pct"], o["olt_unreachable_min"]] for o in rep["olts"]]
           + [["Total (rede)", sum(o["onus"] for o in rep["olts"]), rep["overall_availability_pct"],
               sum(o["onu_downtime_min"] for o in rep["olts"]), sum(o["onu_outages"] for o in rep["olts"]),
               sum(o["fiber_cuts"] for o in rep["olts"]), None, None]],
            note=_note("Disponibilidade por OLT", p)),
        Sheet("ONUs mais tempo fora", [
            Col("OLT"), Col("PON"), Col("ONU", "int"), Col("Serial"), Col("Disponibilidade (%)", "pct"),
            Col("Tempo fora (min)", "dec1"), Col("Quedas", "int"),
        ], [[w["olt"], w["pon"], w["onu"], w["serial"], w["availability_pct"], w["downtime_min"], w["outages"]]
            for w in rep["worst_onus"]], note=_note("ONUs com mais tempo fora do ar", p)),
    ])


def alarms_xlsx(rep: dict, p: Period) -> bytes:
    return workbook([
        Sheet("Alarmes", [
            Col("Início", "datetime"), Col("Fim", "datetime"), Col("Duração (min)", "dec1"), Col("Alarme"),
            Col("Severidade"), Col("Situação"), Col("OLT"), Col("PON"), Col("ONU", "int"), Col("Serial"),
            Col("ONUs afetadas", "int"), Col("Ocorrências", "int"), Col("Origem"), Col("Reconhecido por"),
        ], [[i["started_at"], i["cleared_at"], i["duration_min"], KIND_LABEL.get(i["kind"], i["kind"]),
             SEVERITY_LABEL[i["severity"]], STATUS_LABEL.get(i["status"], i["status"]), i["olt"], i["pon"], i["onu"],
             i["serial"], i["affected_onus"] or None, i["occurrences"], SOURCE_LABEL.get(i["source"], i["source"]),
             i["acknowledged_by"]] for i in rep["items"]], note=_note("Alarmes no período", p)),
        Sheet("Por tipo", [Col("Alarme"), Col("Quantidade", "int")],
              [[KIND_LABEL.get(k, k), n] for k, n in sorted(rep["by_kind"].items(), key=lambda kv: -kv[1])]
              + [["Total", rep["total"]], ["Ainda abertos", rep["open"]],
                 ["Tempo médio até normalizar (min)", rep["mttr_min"]]],
              note=_note("Resumo dos alarmes", p)),
    ])


def attendance_xlsx(rep: dict, p: Period) -> bytes:
    s = rep["summary"]
    return workbook([
        Sheet("Chamados", [
            Col("Aberto em", "datetime"), Col("Alarme"), Col("Severidade"), Col("OLT"), Col("PON"), Col("ONU", "int"),
            Col("Assumido em", "datetime"), Col("Encerrado em", "datetime"), Col("Com"), Col("Encerrado por"),
            Col("TME (min)", "dec1"), Col("TMA (min)", "dec1"), Col("Causa"), Col("O que foi feito"),
            Col("Normalizou na rede em", "datetime"),
        ], [[i["opened_at"], KIND_LABEL.get(i["kind"], i["kind"]), SEVERITY_LABEL[i["severity"]], i["olt"], i["pon"],
             i["onu"], i["first_assigned_at"], i["closed_at"], i["owner"], i["closed_by"], i["tme_min"], i["tma_min"],
             CAUSE_LABEL.get(i["cause"], i["cause"]) if i["cause"] else None, i["notes"], i["network_cleared_at"]]
            for i in rep["items"]], note=_note("Chamados abertos no período", p)),
        Sheet("Por operador", [
            Col("Operador"), Col("Assumidos", "int"), Col("Encerrados", "int"), Col("Em andamento", "int"),
            Col("TME (min)", "dec1"), Col("TMA (min)", "dec1"), Col("Tempo em atendimento (min)", "dec1"),
            Col("Anotações", "int"),
        ], [[o["name"], o["taken"], o["closed"], o["open"], o["tme_min"], o["tma_min"], o["time_in_attendance_min"],
             o["notes"]] for o in rep["operators"]]
           + [["Equipe", s["assumed"], s["closed"], s["in_progress"], s["tme_min"], s["tma_min"], None, None]],
            note=_note("Atendimento por operador", p)),
        Sheet("Causas", [Col("Causa"), Col("Chamados", "int"), Col("% dos encerrados", "dec1"), Col("TMA (min)", "dec1")],
              [[c["label"], c["count"], c["pct"], c["tma_min"]] for c in rep["causes"]],
              note=_note("Causas dos chamados encerrados", p)),
    ])


def management_xlsx(rep: dict, p: Period) -> bytes:
    net, prev, cap, data = rep["network"], rep["prevention"], rep["capacity"], rep["data"]
    city_cols = [
        Col("Cidade"), Col("Clientes", "int"), Col("Com ONU", "int"), Col("Online agora", "int"),
        Col("Offline agora", "int"), Col("Inativos", "int"), Col("Monitorados", "int"),
        Col("Disponibilidade (%)", "pct"), Col("Afetados", "int"), Col("Afetados (%)", "dec1"),
        Col("Quedas", "int"), Col("Sem serviço (min)", "dec1"), Col("Quedas repetidas", "int"),
        Col(f"Sinal abaixo de {prev['rx_low_dbm']:.0f} dBm", "int"),
        Col(f"Sinal entre {prev['rx_low_dbm']:.0f} e {prev['rx_warn_dbm']:.0f} dBm", "int"),
    ]

    def city_row(c: dict) -> list:
        return [c["city"], c["customers"], c["with_onu"], c["online"], c["offline"], c["inactive"], c["monitored"],
                c["availability_pct"], c["affected"], c["affected_pct"], c["outages"], c["down_min"], c["recurrent"],
                c["rx_low"], c["rx_warn"]]

    ct, pn = cap["ctos"], cap["pons"]
    return workbook([
        Sheet("Rede por cidade", city_cols,
              [city_row(c) for c in net["by_city"]] + ([city_row(net["total"])] if net["total"] else []),
              note=_note("Saúde da rede por cidade", p)),
        Sheet("Por dia", [Col("Dia"), Col("Clientes afetados", "int"), Col("Quedas", "int"),
                          Col("Rompimentos", "int")],
              [[d["day"][8:10] + "/" + d["day"][5:7] + "/" + d["day"][:4], d["affected"], d["outages"], d["fiber_cuts"]]
               for d in net["daily"]], note=_note("Clientes afetados por dia", p)),
        Sheet("CTOs mais afetadas", [Col("CTO"), Col("Cidade"), Col("Clientes", "int"), Col("Afetados", "int"),
                                     Col("Quedas", "int"), Col("Sem serviço (min)", "dec1")],
              [[w["name"], w["city"], w["customers"], w["affected"], w["outages"], w["down_min"]]
               for w in net["worst_ctos"]], note=_note("CTOs com mais clientes afetados", p)),
        Sheet("Capacidade das CTOs", [Col("Cidade"), Col("CTOs", "int"), Col("Portas", "int"), Col("Ocupadas", "int"),
                                      Col("Livres", "int"), Col("Ocupação (%)", "dec1"), Col("CTOs lotadas", "int")],
              [[c["city"], c["ctos"], c["ports"], c["used"], c["free"], c["occupancy_pct"], c["full"]]
               for c in ct["by_city"]]
              + [["Total", ct["total"], ct["ports"], ct["used"], ct["free"], ct["occupancy_pct"],
                  ct["buckets"]["full"] + ct["buckets"]["over"]]],
              note=f"Ocupação das CTOs (agora) · {p.label()}"),
        Sheet("PONs mais cheias", [Col("OLT"), Col("PON"), Col("ONUs", "int")],
              [[r["olt"], r["pon"], r["onus"]] for r in pn["fullest"]],
              note=f"PONs com {pn['near_limit']} ONUs ou mais (limite {pn['limit']})"),
        Sheet("Prevenção", [Col("Indicador"), Col("Quantidade", "int")], [
            [f"Clientes com sinal abaixo de {prev['rx_low_dbm']:.0f} dBm (sinal baixo)", prev["rx_low"]],
            [f"Clientes entre {prev['rx_low_dbm']:.0f} e {prev['rx_warn_dbm']:.0f} dBm (atenção)", prev["rx_warn"]],
            [f"Sinal piorando: vai passar do limite em até {prev['trend_days']} dias", prev["trend"]],
            [f"Clientes com {prev['recurrent_min']} quedas ou mais no período", prev["recurrent"]],
            ["ONUs instáveis (abertas agora)", prev["onus_flapping_open"]],
            ["PONs instáveis (abertas agora)", prev["pons_unstable_open"]],
        ], note=_note("Qualidade do sinal e prevenção", p)),
        Sheet("PONs instáveis", [Col("OLT"), Col("PON"), Col("Alertas", "int"), Col("Aberta agora", "bool")],
              [[r["olt"], r["pon"], r["alerts"], r["open"]] for r in prev["unstable_pons"]],
              note=_note("PONs instáveis no período", p)),
        Sheet("Cadastro", [Col("Pendência"), Col("Clientes", "int"), Col("Corrigir em"), Col("O que é")],
              [[k["label"], k["count"], {"erp": "ERP", "olt": "OLT", "lumio": "Lumio"}.get(k["fix_in"], k["fix_in"]),
                k["description"]] for k in data["kinds"]]
              + [["Cadastro completo", data["complete"], None,
                  f"{data['complete_pct']} % de {data['customers']} clientes" if data["complete_pct"] is not None else None]],
              note="Qualidade do cadastro (agora)"),
    ])


def issues_xlsx(rows: list[dict]) -> bytes:
    return workbook([Sheet("Pendências", [
        Col("Problema"), Col("Contrato"), Col("Cliente"), Col("Serial"), Col("Cidade"), Col("Bairro"), Col("CTO"),
        Col("Porta", "int"), Col("Detalhe"),
    ], [[management.ISSUE_KINDS[r["kind"]][0], r["code"], r["name"], r["serial"], r["city"], r["district"], r["cto"],
         r["cto_port"], r["detail"]] for r in rows])])
