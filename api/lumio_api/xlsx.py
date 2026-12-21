"""Planilhas Excel (.xlsx) dos relatórios.

Diferente do CSV, os números vão como números (o Excel soma, filtra e faz gráfico
sem conversão) e as datas como datas, no horário de Brasília. Cada aba tem o
cabeçalho fixo, filtro ligado e largura das colunas pelo conteúdo.
"""

from __future__ import annotations

import io
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Literal

from openpyxl import Workbook
from openpyxl.cell import WriteOnlyCell
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from .reports import BRT

MEDIA = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"

# tipo da coluna -> formato do número no Excel
Kind = Literal["text", "int", "dec1", "dec2", "dec3", "dbm", "pct", "datetime", "bool"]
FORMATS: dict[str, str] = {
    "int": "#,##0",
    "dec1": "#,##0.0",
    "dec2": "#,##0.00",
    "dec3": "#,##0.000",
    "dbm": "0.00",
    "pct": "0.000",
    "datetime": "dd/mm/yyyy hh:mm:ss",
}
HEADER_FONT = Font(bold=True, color="FFFFFF")
HEADER_FILL = PatternFill("solid", fgColor="0F766E")
MAX_ROWS = 1_048_575             # limite de linhas de uma aba do Excel (menos o cabeçalho)


@dataclass
class Col:
    label: str
    kind: Kind = "text"


@dataclass
class Sheet:
    title: str
    cols: list[Col]
    rows: list[list[Any]] = field(default_factory=list)
    note: str | None = None      # linha de observação acima do cabeçalho (período, filtros)


def cell_value(v: Any, kind: str) -> Any:
    """Valor como o Excel deve guardar: data sem fuso (já em Brasília), sim/não, texto limpo."""
    if v is None or v == "":
        return None
    if isinstance(v, str) and kind == "datetime":
        v = datetime.fromisoformat(v)
    if isinstance(v, datetime):
        return (v.astimezone(BRT) if v.tzinfo else v).replace(tzinfo=None)
    if kind == "bool" or isinstance(v, bool):
        return "Sim" if v else "Não"
    if kind == "int" and isinstance(v, float) and v.is_integer():
        return int(v)
    if isinstance(v, str):
        # o Excel interpreta texto começando com = + - @ como fórmula: aqui é sempre texto
        return v.replace("\r", " ").replace("\n", " ")
    return v


def _width(label: str, values: list[Any], kind: str) -> float:
    if kind == "datetime":
        return 19
    longest = max([len(label)] + [len(str(v)) for v in values[:500] if v is not None])
    return min(60, max(8, longest + 2))


def workbook(sheets: list[Sheet]) -> bytes:
    wb = Workbook(write_only=True)
    for sh in sheets:
        ws = wb.create_sheet(_safe_title(sh.title))
        values = [[cell_value(v, c.kind) for v, c in zip(row, sh.cols)] for row in sh.rows[:MAX_ROWS]]
        for i, c in enumerate(sh.cols, start=1):
            ws.column_dimensions[get_column_letter(i)].width = _width(c.label, [r[i - 1] for r in values], c.kind)
        first = 1
        if sh.note:
            note = WriteOnlyCell(ws, sh.note)
            note.font = Font(italic=True, color="475569")
            ws.append([note])
            first = 2
        ws.freeze_panes = f"A{first + 1}"
        if sh.cols:
            ws.auto_filter.ref = f"A{first}:{get_column_letter(len(sh.cols))}{first + max(1, len(values))}"
        header = []
        for c in sh.cols:
            cell = WriteOnlyCell(ws, c.label)
            cell.font, cell.fill = HEADER_FONT, HEADER_FILL
            cell.alignment = Alignment(vertical="center", wrap_text=True)
            header.append(cell)
        ws.append(header)
        for row in values:
            out = []
            for v, c in zip(row, sh.cols):
                if v is None or c.kind not in FORMATS or isinstance(v, str):
                    if isinstance(v, str) and v[:1] in "=+-@":
                        cell = WriteOnlyCell(ws, v)
                        cell.data_type = "s"          # texto, nunca fórmula
                        out.append(cell)
                    else:
                        out.append(v)
                    continue
                cell = WriteOnlyCell(ws, v)
                cell.number_format = FORMATS[c.kind]
                out.append(cell)
            ws.append(out)
    if not sheets:
        wb.create_sheet("Relatório")
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _safe_title(title: str) -> str:
    """Nome de aba: até 31 caracteres, sem []:*?/\\."""
    for ch in "[]:*?/\\":
        title = title.replace(ch, "-")
    return title[:31] or "Planilha"
