"""Histórico de auditorías: evolución de los hallazgos entre exports de la misma malla."""
from __future__ import annotations

import hashlib
import json
import logging
import os
from collections import Counter
from datetime import datetime
from pathlib import Path

from .. import __version__
from ..rules import AuditResult

log = logging.getLogger(__name__)
HISTORY_FILE = "warden_history.json"
_TRACKED = {"ALTA", "MEDIA", "BAJA"}


def build_entry(result: AuditResult, now: datetime) -> dict:
    ws = result.workspace
    sha = hashlib.sha256()
    for f in sorted(hashlib.sha256(Path(p).read_bytes()).hexdigest() for p in ws.source_files):
        sha.update(f.encode())
    tracked = [f for f in result.findings if f.severity.value in _TRACKED and f.rule_id != "CTM006"]
    pending = Counter(f.severity.value for f in tracked if not f.accepted)
    dates = [ws.exported_at[p] for p in ws.source_files if p in ws.exported_at]
    return {
        "export_date": (max(dates) if dates else now).isoformat(timespec="seconds"),
        "audited_at": now.isoformat(timespec="seconds"), "version": __version__,
        "files": [Path(p).name for p in ws.source_files], "content": sha.hexdigest(),
        "datacenters": sorted({f.datacenter for f in ws.folders.values() if f.datacenter}),
        "folders": sorted(ws.folders), "jobs": ws.real_jobs,
        "pending": {s: pending.get(s, 0) for s in ("ALTA", "MEDIA", "BAJA")},
        "team_rules": hashlib.sha256(repr(result.config.team_rules).encode()).hexdigest()[:12] if result.config.team_rules else "",
        "findings": {f.id: f.severity.value for f in tracked},
    }


def _same_mesh(a: dict, b: dict) -> bool:
    x, y = set(a["folders"]), set(b["folders"])
    return a["datacenters"] == b["datacenters"] and len(x & y) >= len(x | y) / 2


def load_history(path: Path) -> list[dict]:
    if not path.is_file():
        return []
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, list) or not all(isinstance(e, dict) and {"export_date", "content", "folders", "datacenters",
                                                                      "findings", "pending", "version"} <= set(e) for e in data):
        raise ValueError("formato no reconocido")
    return data


def trend(entries: list[dict], current: dict) -> dict:
    """Evolución hasta el export actual, con lo que aparece y desaparece en cada paso."""
    same = sorted((e for e in entries if e["content"] != current["content"] and _same_mesh(e, current)
                   and e["export_date"] <= current["export_date"]), key=lambda e: e["export_date"]) + [current]
    points = []
    for i, e in enumerate(same):
        prev, now = same[i - 1]["findings"] if i else None, e["findings"]
        if i and same[i - 1].get("team_rules", "") != e.get("team_rules", ""):
            # Han cambiado las normas del equipo, no la malla: sus avisos no son nuevos ni están resueltos.
            prev, now = ({k: v for k, v in x.items() if not k.startswith("CTM022")} for x in (prev, now))
        point = {"export_date": e["export_date"], "pending": e["pending"], "version": e["version"], "new": None, "resolved": None}
        if prev is not None:
            point["new"] = sorted(now.keys() - prev.keys())
            point["resolved"] = sorted(prev.keys() - now.keys())
        points.append(point)
    first_seen = {}
    for fid in current["findings"]:
        for e in reversed(same):
            if fid not in e["findings"]:
                break
            first_seen[fid] = e["export_date"]
    return {"points": points, "first_seen": first_seen}


def update_history(result: AuditResult, folder: Path, now: datetime, save: bool = True) -> dict:
    """Añade esta auditoría al histórico (sustituye a la anterior del mismo XML) y devuelve la evolución."""
    path = folder / HISTORY_FILE
    current = build_entry(result, now)
    try:
        entries = load_history(path)
    except (OSError, ValueError) as exc:
        log.warning("No se puede leer el histórico %s (%s): no se actualiza", path, exc)
        return trend([], current)
    out = trend(entries, current)
    if save:
        folder.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps([e for e in entries if e["content"] != current["content"]] + [current],
                                  ensure_ascii=False, indent=1), encoding="utf-8")
        os.replace(tmp, path)
    return out
