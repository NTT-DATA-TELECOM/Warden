"""Interfaz de línea de comandos."""
from __future__ import annotations

import argparse
import logging
import re
import sys
import time
from datetime import date, datetime
from pathlib import Path

import yaml

from .analysis.accepted import AcceptedError, AcceptedReport, apply_accepted, load_accepted, pending_causes
from .analysis.diff import align_keys, compare
from .analysis.history import update_history
from .analysis.whatif import FAIL, REMOVE, TargetError, simulate
from .config import AuditConfig, load_config
from .model import ControlMWorkspace, Finding, Severity
from .parser import XmlInputError, parse_workspace
from .report.diff_report import write_diff_html, write_diff_json
from .report.excel_report import write_csv, write_excel
from .report.explain_diff import explain_diff
from .report.html_report import write_html
from .report.json_report import build_payload, build_summary, write_json
from .rules import RULE_NAMES, RULES, AuditEngine, AuditResult

PROJECT_ROOT = Path(__file__).resolve().parents[2]
log = logging.getLogger("warden")

# Códigos de salida
EXIT_OK = 0
EXIT_FINDINGS = 1      # hay hallazgos de la severidad indicada en --fail-on
EXIT_INPUT = 2         # parámetros, configuración o XML no válidos: no hay auditoría
EXIT_INCOMPLETE = 3    # alguna regla ha fallado: el informe existe pero está incompleto


class InputError(Exception):
    """Entrada no válida: se muestra el mensaje sin traza."""


def _positive_int(value: str) -> int:
    try:
        n = int(value)
    except ValueError:
        n = 0
    if n < 1:
        raise argparse.ArgumentTypeError(f"debe ser un entero mayor que 0, no '{value}'")
    return n


def setup_logging(level: str, log_dir: Path, stamp: str) -> Path:
    log_dir.mkdir(parents=True, exist_ok=True)
    log_file = log_dir / f"controlm_audit_{stamp}.log"
    fmt = logging.Formatter("%(asctime)s %(levelname)-7s %(name)s: %(message)s")
    root = logging.getLogger()
    root.handlers.clear()
    root.setLevel(logging.DEBUG)
    fh = logging.FileHandler(log_file, encoding="utf-8")
    fh.setFormatter(fmt)
    fh.setLevel(logging.DEBUG)
    sh = logging.StreamHandler(sys.stderr)
    sh.setFormatter(fmt)
    sh.setLevel(getattr(logging, level.upper(), logging.INFO))
    root.addHandler(fh)
    root.addHandler(sh)
    return log_file


COMMANDS = {"audit": "Audita una o varias mallas (es lo que se hace si no se indica comando)",
            "diff": "Compara dos exports de la misma malla",
            "impact": "Qué se bloquea si un job falla, se elimina, o si una condición no llega"}


def _add_common(p: argparse.ArgumentParser) -> None:
    p.add_argument("--start-date", type=date.fromisoformat, default=date.today(), help="Fecha inicial (YYYY-MM-DD)")
    p.add_argument("--days", type=_positive_int, default=None, help="Días a simular (por defecto el de la configuración: 365)")
    p.add_argument("--config", type=Path, default=None, help="Ruta a controlm_rules.yaml")
    p.add_argument("--log-dir", type=Path, default=PROJECT_ROOT / "logs")
    p.add_argument("--log-level", default="INFO", choices=["DEBUG", "INFO", "WARNING", "ERROR"])


def _add_outputs(p: argparse.ArgumentParser, fail_help: str) -> None:
    p.add_argument("--output-dir", type=Path, default=PROJECT_ROOT / "report")
    p.add_argument("--accepted", type=Path, default=None, help="Ruta a accepted_findings.yaml")
    p.add_argument("--fail-on", type=str.upper, default=None, choices=[s.value for s in Severity], help=fail_help)
    p.add_argument("--no-html", action="store_true")
    p.add_argument("--no-json", action="store_true")


def parse_args(argv: list[str] | None) -> argparse.Namespace:
    argv = list(sys.argv[1:] if argv is None else argv)
    command = argv.pop(0) if argv and argv[0] in COMMANDS else "audit"
    if command == "diff":
        p = argparse.ArgumentParser(prog="warden diff", description=COMMANDS["diff"] + " (solo lectura).")
        p.add_argument("old", help="XML anterior")
        p.add_argument("new", help="XML nuevo")
        _add_common(p)
        _add_outputs(p, "Devuelve código de salida 1 si aparecen hallazgos nuevos de esta severidad o superior")
    elif command == "impact":
        p = argparse.ArgumentParser(prog="warden impact", description=COMMANDS["impact"] + " (solo lectura).")
        p.add_argument("target", help="JOBNAME, FOLDER/JOBNAME o nombre de una condición")
        p.add_argument("xml", nargs="+", help="Uno o varios XML exportados desde Control-M")
        p.add_argument("--remove", action="store_true", help="Simula que el job se elimina en lugar de fallar (sin acciones ON NOTOK)")
        p.add_argument("--date", type=date.fromisoformat, default=None, help="Calcula el impacto solo para esa fecha lógica")
        p.add_argument("--all", action="store_true", help="Lista todos los jobs afectados")
        _add_common(p)
        p.set_defaults(log_level="WARNING")
    else:
        p = argparse.ArgumentParser(
            prog="warden", description="Auditoría de mallas Control-M exportadas en XML (solo lectura).",
            formatter_class=argparse.RawDescriptionHelpFormatter,
            epilog="Otros comandos (añade -h para ver sus opciones):\n"
                   + "\n".join(f"  warden {c:<7} {d}" for c, d in COMMANDS.items() if c != "audit"))
        p.add_argument("xml", nargs="+", help="Uno o varios XML exportados desde Control-M")
        p.add_argument("--rules", default=None, help="Lista de reglas a ejecutar separadas por coma (p.ej. CTM001,CTM004)")
        _add_common(p)
        p.add_argument("--excel", action="store_true", help="Genera también un Excel para repartir y seguir las correcciones")
        p.add_argument("--csv", action="store_true", help="Genera también un CSV con todos los hallazgos")
        p.add_argument("--no-history", action="store_true", help="No guarda esta auditoría en el histórico")
        _add_outputs(p, "Devuelve código de salida 1 si hay hallazgos sin aceptar de esta severidad o superior")
    args = p.parse_args(argv)
    args.command = command
    return args


def _load_config(path: Path | None) -> AuditConfig:
    if path is not None and not path.is_file():
        raise InputError(f"No existe el fichero de configuración: {path}")
    try:
        config = load_config(path)
    except (yaml.YAMLError, re.error, ValueError, TypeError, AttributeError, OSError) as exc:
        raise InputError(f"Configuración no válida ({path or 'config/controlm_rules.yaml'}): {exc}") from exc
    for name, ids in (("disabled_rules", config.disabled_rules), ("severity_overrides", config.severity_overrides),
                      ("exclusion_scope", config.exclusion_scope)):
        unknown = sorted(set(ids) - set(RULE_NAMES))
        if unknown:
            raise InputError(f"Configuración: {name} contiene reglas que no existen: {', '.join(unknown)}")
    bad = sorted(v for v in config.severity_overrides.values() if v not in Severity.__members__)
    if bad:
        raise InputError(f"Configuración: severity_overrides contiene severidades no válidas: {', '.join(bad)}")
    if config.severity_overrides.get("CTM022") == "ALTA":
        raise InputError("Configuración: CTM022 (normas del equipo) no puede ser ALTA, que se reserva para jobs que no pueden ejecutarse")
    return config


def _select_rules(value: str | None, config: AuditConfig) -> list[str] | None:
    if value is None:
        return None
    rules = list(dict.fromkeys(r.strip().upper() for r in value.split(",") if r.strip()))
    unknown = [r for r in rules if r not in RULE_NAMES]
    if unknown or not rules:
        raise InputError(f"--rules: reglas que no existen: {', '.join(unknown) or '(lista vacía)'}. "
                         f"Disponibles: {', '.join(sorted(RULE_NAMES))}")
    disabled = [r for r in rules if not config.rule_enabled(r)]
    if disabled:
        raise InputError(f"--rules: reglas desactivadas en la configuración (disabled_rules): {', '.join(disabled)}")
    if not any(r in RULES for r in rules):
        raise InputError("--rules: CTM006 se deduce de las demás reglas; indícala junto a otra (p.ej. CTM001,CTM006)")
    return rules


def _read(paths: list[str]) -> ControlMWorkspace:
    missing = [x for x in paths if not Path(x).exists()]
    if missing:
        raise InputError(f"No existe: {', '.join(missing)}")
    ws = parse_workspace(paths)
    if not ws.jobs:
        raise InputError(f"No se ha encontrado ningún job en: {', '.join(paths)}. ¿Es un export XML de Control-M?")
    return ws


def _exit_code(results: list[AuditResult], findings: list[Finding], fail_on: str | None) -> int:
    if any(r.rule_errors for r in results):
        return EXIT_INCOMPLETE
    if fail_on and any(f.severity.rank <= Severity(fail_on).rank and not f.accepted for f in findings):
        return EXIT_FINDINGS
    return EXIT_OK


def _error_lines(result: AuditResult) -> list[str]:
    if not result.rule_errors:
        return []
    return ["", "  *** AUDITORÍA INCOMPLETA: han fallado reglas y faltan sus hallazgos ***",
            *(f"      {rid} {RULE_NAMES[rid]}: {err}" for rid, err in result.rule_errors.items())]


def _print(lines: list[str]) -> None:
    # Una consola en otra codificación no debe romper la ejecución por un acento o una flecha.
    enc = sys.stdout.encoding or "utf-8"
    sys.stdout.write("\n".join(lines).encode(enc, "replace").decode(enc) + "\n")


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    now = datetime.now()
    stamp = now.strftime("%Y%m%d_%H%M%S")
    log_file = setup_logging(args.log_level, args.log_dir, stamp)
    try:
        return {"audit": _audit, "diff": _diff, "impact": _impact}[args.command](args, now, stamp, log_file)
    except (InputError, XmlInputError, AcceptedError, TargetError) as exc:
        log.error("%s", exc)
        return EXIT_INPUT


def _audit(args: argparse.Namespace, now: datetime, stamp: str, log_file: Path) -> int:
    t0 = time.perf_counter()
    config = _load_config(args.config)
    rules = _select_rules(args.rules, config)
    accepted = load_accepted(args.accepted)
    ws = _read(args.xml)
    result = AuditEngine(config).run(ws, args.start_date, args.days or config.default_days, rules)
    acc = apply_accepted(result, accepted, now.date())
    if rules or result.rule_errors:
        acc.not_found.clear()   # con reglas sin ejecutar no puede saberse si el hallazgo ha desaparecido

    # El histórico solo tiene sentido con todas las reglas: si faltan, parecería que se han resuelto problemas.
    history = None
    if not rules and not result.rule_errors:
        history = update_history(result, args.output_dir, now, save=not args.no_history)
    outputs = []
    if not (args.no_json and args.no_html) or args.excel or args.csv:
        payload = build_payload(result, now, acc, history)
        if not args.no_json:
            outputs.append(write_json(payload, args.output_dir / f"controlm_audit_{stamp}.json"))
        if not args.no_html:
            outputs.append(write_html(result, payload, args.output_dir / f"controlm_audit_{stamp}.html", now))
        if args.excel:
            outputs.append(write_excel(result, payload, args.output_dir / f"controlm_audit_{stamp}.xlsx"))
        if args.csv:
            outputs.append(write_csv(result, args.output_dir / f"controlm_audit_{stamp}.csv"))

    s = build_summary(result)
    elapsed = time.perf_counter() - t0
    log.info("Auditoría completada en %.1fs", elapsed)
    sev = s["severity_pending"]
    lines = [
        "",
        "CONTROL-M MESH AUDIT",
        f"  Jobs analizados:       {s['jobs']}",
        f"  Folders:               {s['folders']}",
        f"  Dependencias:          {s['dependencies']}",
        f"  Dependencias externas: {s['external_dependencies']}",
        f"  ALTA: {sev['ALTA']}  (causas raíz: {len(pending_causes(result))})   MEDIA: {sev['MEDIA']}   BAJA: {sev['BAJA']}   INFO: {sev['INFO']}",
    ]
    lines += _accepted_lines(s["accepted"], acc)
    if result.norms:
        n = sum(f.rule_id == "CTM022" and not f.accepted for f in result.findings)
        lines.append(f"  Incumplimientos de normas del equipo (incluidos arriba): {n}")
    last = history["points"][-1] if history else {"new": None}
    if last["new"] is not None:
        lines.append(f"  Desde el export anterior ({history['points'][-2]['export_date'][:10]}): "
                     f"{len(last['new'])} hallazgos nuevos, {len(last['resolved'])} resueltos")
    lines += [f"  Tiempo: {elapsed:.1f}s", *_error_lines(result)]
    if ws.parse_warnings:
        lines.append(f"  Avisos de lectura del XML: {len(ws.parse_warnings)} (detalle en el informe y en el log)")
    _print(lines + [f"  -> {o}" for o in [*outputs, log_file]])
    return _exit_code([result], result.findings, args.fail_on)


def _accepted_lines(n: int, acc: AcceptedReport) -> list[str]:
    lines = [f"  Aceptados (no se cuentan arriba): {n}"] if n else []
    lines += [f"  Aceptación caducada, vuelve a contar: {a.id} ({a.owner}, {a.expires})" for a in acc.expired]
    if acc.not_found:
        lines.append(f"  Aceptados que ya no aparecen (corregidos o de otra malla): {', '.join(a.id for a in acc.not_found)}")
    return lines


def _diff(args: argparse.Namespace, now: datetime, stamp: str, log_file: Path) -> int:
    config = _load_config(args.config)
    accepted = load_accepted(args.accepted)
    old_ws, new_ws = _read([args.old]), _read([args.new])
    align_keys(old_ws, new_ws)
    engine, days = AuditEngine(config), args.days or config.default_days
    old, new = (engine.run(ws, args.start_date, days) for ws in (old_ws, new_ws))
    for r in (old, new):
        apply_accepted(r, accepted, now.date())
    d = compare(old, new)
    heads, _ = explain_diff(d)
    outputs = []
    if not args.no_json:
        outputs.append(write_diff_json(d, args.output_dir / f"warden_diff_{stamp}.json", now))
    if not args.no_html:
        outputs.append(write_diff_html(d, args.output_dir / f"warden_diff_{stamp}.html", now))
    touched = [m for m in d.modified if not m.only_effect]
    lines = ["", "WARDEN DIFF", f"  Antes:  {args.old}", f"  Ahora:  {args.new}",
             *(f"  AVISO: {w}" for w in d.warnings),
             f"  Jobs: +{len(d.added)} -{len(d.removed)}, {len(touched)} modificados, "
             f"{len(d.modified) - len(touched)} con otra planificación por cambios ajenos",
             f"  Dependencias: +{len(d.deps_added)} -{len(d.deps_removed)}", *(f"  {c}" for c in d.folder_changes),
             *(["  Qué ha cambiado:"] + [f"    {h['text']}" for h in heads[:12]] if heads else []),
             *([f"    ... y {len(heads) - 12} cambios más en el informe"] if len(heads) > 12 else []),
             f"  Hallazgos: {len(d.new_findings)} nuevos, {len(d.resolved_findings)} resueltos, "
             f"{len(d.severity_changes)} cambian de severidad, {d.unchanged_findings} siguen igual"]
    lines += _finding_lines("Nuevos", d.new_findings) + _finding_lines("Resueltos", d.resolved_findings)
    lines += [f"    {f.rule_id} {o.severity.value} -> {f.severity.value}: {f.title}" for o, f in d.severity_changes]
    _print(lines + _error_lines(old) + _error_lines(new) + [f"  -> {o}" for o in [*outputs, log_file]])
    worse = [f for o, f in d.severity_changes if f.severity.rank < o.severity.rank]
    return _exit_code([old, new], d.new_findings + worse, args.fail_on)


def _finding_lines(title: str, findings: list[Finding], limit: int = 15) -> list[str]:
    if not findings:
        return []
    rows = sorted(findings, key=lambda f: (f.severity.rank, -f.total_impact))
    out = [f"  {title}:"] + [f"    {f.severity.value:<5} {f.rule_id} {f.title}" for f in rows[:limit]]
    return out + ([f"    ... y {len(rows) - limit} más en el informe"] if len(rows) > limit else [])


def _impact(args: argparse.Namespace, now: datetime, stamp: str, log_file: Path) -> int:
    config = _load_config(args.config)
    ws = _read(args.xml)
    # Con --date basta simular esa fecha: el simulador ya añade margen para PREV/NEXT.
    start, days = (args.date, 1) if args.date else (args.start_date, args.days or config.default_days)
    result = AuditEngine(config).run(ws, start, days, ["CTM004"])
    w = simulate(result, args.target, REMOVE if args.remove else FAIL, args.date)
    if w.is_condition and args.remove:
        raise InputError("--remove solo se aplica a jobs, no a condiciones")
    label = w.target if w.is_condition else f"{ws.jobs[w.target].job_name} [{ws.jobs[w.target].folder}]"
    what = "no llega la condición" if w.is_condition else ("se elimina" if args.remove else "falla")
    lines = ["", f"¿Y SI {what} {label}?" + (f"  Fecha lógica: {args.date}" if args.date else ""),
             f"  Jobs bloqueados: {w.total} de {len(ws.jobs)} ({len(w.direct)} directos, {len(w.indirect)} indirectos)"]
    if w.later:
        lines.append(f"  Otros {len(w.later)} dependen de él, pero no quedan bloqueados con seguridad en esa fecha")
    lines += [f"  Nota: {n}" for n in w.notes]
    by_folder: dict[str, int] = {}
    for k in w.direct + w.indirect:
        by_folder[ws.jobs[k].folder] = by_folder.get(ws.jobs[k].folder, 0) + 1
    if by_folder:
        lines += ["  Por folder:"] + [f"    {n:>5}  {f}" for f, n in sorted(by_folder.items(), key=lambda x: (-x[1], x[0]))]
    for title, keys in (("Directos", w.direct), ("Indirectos", w.indirect)):
        shown = keys if args.all else keys[:15]
        if keys:
            lines += [f"  {title}:"] + [f"    {ws.jobs[k].job_name} [{ws.jobs[k].folder}]" for k in shown]
        if len(shown) < len(keys):
            lines.append(f"    ... y {len(keys) - len(shown)} más (usa --all)")
    if w.lost_external:
        shown = w.lost_external if args.all else w.lost_external[:10]
        lines += [f"  Condiciones que dejarían de enviarse a otros sistemas: {len(w.lost_external)}"] + [f"    {c}" for c in shown]
        if len(shown) < len(w.lost_external):
            lines.append(f"    ... y {len(w.lost_external) - len(shown)} más (usa --all)")
    _print(lines)
    return EXIT_OK
