"""Exportación a Excel (.xlsx) y CSV para repartir y seguir las correcciones. Solo usa la librería estándar."""
from __future__ import annotations

import csv
import re
import zipfile
from pathlib import Path
from xml.sax.saxutils import escape

from ..rules import AuditResult
from .explain import RULE_TEXT, explain, schedule_text

PRIORITY = {"ALTA": "1 - Corregir", "MEDIA": "2 - Revisar", "BAJA": "3 - Mejorar", "INFO": "4 - Informativo"}
STATES = ["Pendiente", "En curso", "Corregido", "No aplica"]
_HEAD = ["Prioridad", "Problema", "Qué pasa", "Consecuencias", "Qué hacer", "Job", "Folder", "Jobs bloqueados",
         "Tipo", "Aceptado hasta", "Regla", "ID"]
_FOLLOW = ["Estado", "Responsable", "Comentario"]
_ILLEGAL = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f\ufffe\uffff]")


def _finding_rows(result: AuditResult, severities: set[str]) -> list[list]:
    rows = []
    for f in result.findings:
        if f.rule_id == "CTM006" or f.severity.value not in severities:
            continue
        x = explain(result, f)
        rows.append([PRIORITY[f.severity.value], x["head"], x["what"], x["effect"], x["do"], f.job_name or "", f.folder or "",
                     f.total_impact if f.is_root_cause else "", RULE_TEXT[f.rule_id][0],
                     f.accepted["expires"] if f.accepted else "", f.rule_id, f.id])
    return rows


def _col(n: int) -> str:
    s = ""
    while n:
        n, r = divmod(n - 1, 26)
        s = chr(65 + r) + s
    return s


def _cell(ref: str, v, style: int) -> str:
    if isinstance(v, (int, float)):
        return f'<c r="{ref}" s="{style}"><v>{v}</v></c>'
    if v in ("", None):
        return f'<c r="{ref}" s="{style}"/>'
    # Texto en línea: Excel nunca lo interpreta como fórmula.
    text = escape(_ILLEGAL.sub("", str(v))[:32000])
    return f'<c r="{ref}" s="{style}" t="inlineStr"><is><t xml:space="preserve">{text}</t></is></c>'


def _sheet(head: list[str], rows: list[list], widths: list[int], states_col: int | None) -> str:
    last = f"{_col(len(head))}{len(rows) + 1}"
    out = ['<?xml version="1.0" encoding="UTF-8" standalone="yes"?>',
           '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetViews><sheetView workbookViewId="0">'
           '<pane ySplit="1" topLeftCell="A2" activePane="bottomLeft" state="frozen"/></sheetView></sheetViews><cols>',
           *(f'<col min="{i}" max="{i}" width="{w}" customWidth="1"/>' for i, w in enumerate(widths, 1)), "</cols><sheetData>"]
    for r, row in enumerate([head, *rows], 1):
        out.append(f'<row r="{r}">' + "".join(_cell(f"{_col(c)}{r}", v, 1 if r == 1 else 2) for c, v in enumerate(row, 1)) + "</row>")
    out.append(f'</sheetData><autoFilter ref="A1:{last}"/>')
    if states_col and rows:
        c = _col(states_col)
        out.append(f'<dataValidations count="1"><dataValidation type="list" allowBlank="1" sqref="{c}2:{c}{len(rows) + 1}">'
                   f'<formula1>"{",".join(STATES)}"</formula1></dataValidation></dataValidations>')
    return "".join(out) + "</worksheet>"


_STYLES = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?><styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
           '<fonts count="2"><font><sz val="10"/><name val="Calibri"/></font><font><b/><sz val="10"/><color rgb="FFFFFFFF"/><name val="Calibri"/></font></fonts>'
           '<fills count="3"><fill><patternFill patternType="none"/></fill><fill><patternFill patternType="gray125"/></fill>'
           '<fill><patternFill patternType="solid"><fgColor rgb="FF1F4E8C"/></patternFill></fill></fills><borders count="1"><border/></borders>'
           '<cellStyleXfs count="1"><xf/></cellStyleXfs><cellXfs count="3"><xf/><xf fontId="1" fillId="2" applyFont="1" applyFill="1"/>'
           '<xf applyAlignment="1"><alignment vertical="top" wrapText="1"/></xf></cellXfs></styleSheet>')


def write_xlsx(path: Path, sheets: list[tuple[str, list[str], list[list], list[int], int | None]]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    n = range(1, len(sheets) + 1)
    rel = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
    pkg = "http://schemas.openxmlformats.org/package/2006"
    ct = "application/vnd.openxmlformats-officedocument.spreadsheetml"
    xml = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
    # Los filtros necesitan su nombre definido para que Excel los reconozca al abrir.
    names = "".join(f'<definedName name="_xlnm._FilterDatabase" localSheetId="{i}" hidden="1">\'{escape(s[0])}\'!$A$1:${_col(len(s[1]))}${len(s[2]) + 1}</definedName>'
                    for i, s in enumerate(sheets))
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", f'{xml}<Types xmlns="{pkg}/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
                   f'<Default Extension="xml" ContentType="application/xml"/><Override PartName="/xl/workbook.xml" ContentType="{ct}.sheet.main+xml"/>'
                   f'<Override PartName="/xl/styles.xml" ContentType="{ct}.styles+xml"/>'
                   + "".join(f'<Override PartName="/xl/worksheets/sheet{i}.xml" ContentType="{ct}.worksheet+xml"/>' for i in n) + "</Types>")
        z.writestr("_rels/.rels", f'{xml}<Relationships xmlns="{pkg}/relationships"><Relationship Id="rId1" Type="{rel}/officeDocument" Target="xl/workbook.xml"/></Relationships>')
        z.writestr("xl/workbook.xml", f'{xml}<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" xmlns:r="{rel}"><sheets>'
                   + "".join(f'<sheet name="{escape(s[0])}" sheetId="{i}" r:id="rId{i}"/>' for i, s in zip(n, sheets)) + f"</sheets><definedNames>{names}</definedNames></workbook>")
        z.writestr("xl/_rels/workbook.xml.rels", f'{xml}<Relationships xmlns="{pkg}/relationships">'
                   + "".join(f'<Relationship Id="rId{i}" Type="{rel}/worksheet" Target="worksheets/sheet{i}.xml"/>' for i in n)
                   + f'<Relationship Id="rId{len(sheets) + 1}" Type="{rel}/styles" Target="styles.xml"/></Relationships>')
        z.writestr("xl/styles.xml", _STYLES)
        for i, (_, head, rows, widths, states) in zip(n, sheets):
            z.writestr(f"xl/worksheets/sheet{i}.xml", _sheet(head, rows, widths, states))
    return path


def write_excel(result: AuditResult, payload: dict, path: Path) -> Path:
    jobs = result.workspace.jobs
    nm, fo = (lambda k: jobs[k].job_name), (lambda k: jobs[k].folder)
    todo = [[*r, STATES[0], "", ""] for r in _finding_rows(result, {"ALTA", "MEDIA", "BAJA"})]
    w = [14, 42, 55, 38, 50, 32, 26, 11, 30, 13, 9, 20]
    sheets = [
        ("Problemas", _HEAD + _FOLLOW, todo, w + [13, 18, 40], len(_HEAD) + 1),
        ("Informativos", _HEAD, _finding_rows(result, {"INFO"}), w, None),
        ("Jobs críticos", ["Job", "Folder", "Jobs bloqueados si falla", "Avisa o reacciona si falla", "Cuándo se ejecuta"],
         [[nm(c["job"]), fo(c["job"]), c["blocked_jobs"], ", ".join(c["failure_reactions"]) or "No", schedule_text(jobs[c["job"]].schedule)]
          for c in payload["critical_jobs"]], [36, 28, 14, 34, 50], None),
        ("Dependencias que sobran", ["Job", "Folder", "Espera a", "Ya lo espera a través de", "Condiciones"],
         [[nm(d["consumer"]), fo(d["consumer"]), nm(d["producer"]), nm(d["via"]), "\n".join(d["conditions"])]
          for d in payload["redundant_dependencies"]], [36, 28, 36, 36, 70], None),
        ("Recursos", ["Recurso", "Tipo", "Capacidad", "Job", "Folder", "Uso"],
         [[r["name"], r["kind"], r["capacity"] if r["capacity"] is not None else "", nm(u["job"]), fo(u["job"]), u["use"]]
          for r in payload["resources"] for u in r["jobs"]], [50, 14, 11, 36, 28, 13], None),
    ]
    if payload["cross_mesh"]["links"]:
        sheets.append(("Entre mallas", ["Condición", "La genera", "Malla origen", "La espera", "Malla destino", "Jobs bloqueados si no llega"],
                       [[l["condition"], ", ".join(map(nm, l["producers"])), l["source"], ", ".join(map(nm, l["consumers"])), l["target"], l["impact"]]
                        for l in payload["cross_mesh"]["links"]], [60, 34, 34, 34, 34, 14], None))
    return write_xlsx(path, sheets)


def write_csv(result: AuditResult, path: Path) -> Path:
    """Separador ';' y BOM: Excel en español lo abre directamente."""
    path.parent.mkdir(parents=True, exist_ok=True)
    safe = lambda v: f"'{v}" if isinstance(v, str) and v[:1] in ("=", "+", "-", "@", "\t") else v   # evita fórmulas
    with path.open("w", encoding="utf-8-sig", newline="") as fh:
        w = csv.writer(fh, delimiter=";")
        w.writerow(_HEAD)
        w.writerows([safe(v) for v in r] for r in _finding_rows(result, set(PRIORITY)))
    return path
