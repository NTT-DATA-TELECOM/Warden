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

from .config import AuditConfig, load_config
from .model import Severity
from .parser import XmlInputError, parse_workspace
from .report.html_report import write_html
from .report.json_report import build_summary, write_json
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


def parse_args(argv: list[str] | None) -> argparse.Namespace:
    p = argparse.ArgumentParser(prog="warden",
                                description="Auditoría de mallas Control-M exportadas en XML (solo lectura).")
    p.add_argument("xml", nargs="+", help="Uno o varios XML exportados desde Control-M")
    p.add_argument("--start-date", type=date.fromisoformat, default=date.today(), help="Fecha inicial (YYYY-MM-DD)")
    p.add_argument("--days", type=_positive_int, default=None, help="Días a simular (por defecto el de la configuración: 365)")
    p.add_argument("--config", type=Path, default=None, help="Ruta a controlm_rules.yaml")
    p.add_argument("--output-dir", type=Path, default=PROJECT_ROOT / "report")
    p.add_argument("--log-dir", type=Path, default=PROJECT_ROOT / "logs")
    p.add_argument("--log-level", default="INFO", choices=["DEBUG", "INFO", "WARNING", "ERROR"])
    p.add_argument("--rules", default=None, help="Lista de reglas a ejecutar separadas por coma (p.ej. CTM001,CTM004)")
    p.add_argument("--fail-on", type=str.upper, default=None, choices=[s.value for s in Severity],
                   help="Devuelve código de salida 1 si hay hallazgos de esta severidad o superior")
    p.add_argument("--no-html", action="store_true")
    p.add_argument("--no-json", action="store_true")
    return p.parse_args(argv)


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


def _exit_code(result: AuditResult, fail_on: str | None) -> int:
    if result.rule_errors:
        return EXIT_INCOMPLETE
    if fail_on and any(f.severity.rank <= Severity(fail_on).rank for f in result.findings):
        return EXIT_FINDINGS
    return EXIT_OK


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    try:
        return _run(args)
    except (InputError, XmlInputError) as exc:
        log.error("%s", exc)
        return EXIT_INPUT


def _run(args: argparse.Namespace) -> int:
    now = datetime.now()
    stamp = now.strftime("%Y%m%d_%H%M%S")
    log_file = setup_logging(args.log_level, args.log_dir, stamp)
    t0 = time.perf_counter()

    config = _load_config(args.config)
    rules = _select_rules(args.rules, config)
    days = args.days or config.default_days
    missing = [x for x in args.xml if not Path(x).exists()]
    if missing:
        raise InputError(f"No existe: {', '.join(missing)}")
    ws = parse_workspace(args.xml)
    if not ws.jobs:
        raise InputError(f"No se ha encontrado ningún job en: {', '.join(args.xml)}. ¿Es un export XML de Control-M?")
    result = AuditEngine(config).run(ws, args.start_date, days, rules)

    outputs = []
    if not args.no_json:
        outputs.append(write_json(result, args.output_dir / f"controlm_audit_{stamp}.json", now))
    if not args.no_html:
        outputs.append(write_html(result, args.output_dir / f"controlm_audit_{stamp}.html", now))

    s = build_summary(result)
    elapsed = time.perf_counter() - t0
    log.info("Auditoría completada en %.1fs", elapsed)
    sev = s["severity"]
    lines = [
        "",
        "CONTROL-M MESH AUDIT",
        f"  Jobs analizados:       {s['jobs']}",
        f"  Folders:               {s['folders']}",
        f"  Dependencias:          {s['dependencies']}",
        f"  Dependencias externas: {s['external_dependencies']}",
        f"  ALTA: {sev['ALTA']}  (causas raíz: {s['root_causes_alta']})   MEDIA: {sev['MEDIA']}   BAJA: {sev['BAJA']}   INFO: {sev['INFO']}",
        f"  Tiempo: {elapsed:.1f}s",
    ]
    if result.rule_errors:
        lines += ["", "  *** AUDITORÍA INCOMPLETA: han fallado reglas y faltan sus hallazgos ***"]
        lines += [f"      {rid} {RULE_NAMES[rid]}: {err}" for rid, err in result.rule_errors.items()]
    if ws.parse_warnings:
        lines.append(f"  Avisos de lectura del XML: {len(ws.parse_warnings)} (detalle en el informe y en el log)")
    lines += [f"  -> {o}" for o in outputs] + [f"  -> {log_file}", ""]
    sys.stdout.write("\n".join(lines))
    return _exit_code(result, args.fail_on)
