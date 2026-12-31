"""Informe HTML autocontenido (sin dependencias externas: funciona sin conexión)."""
from __future__ import annotations

import base64
from collections import Counter
from datetime import date, datetime
from pathlib import Path

from ..analysis.accepted import pending_causes
from ..analysis.cross_mesh import mesh_name
from ..rules import RULE_NAMES, AuditResult
from .assets_loader import render
from .explain import RULE_TEXT, explain, schedule_text

_LIMIT_IMPACT_LIST = 300


def _finding_view(result: AuditResult, f, index: dict[str, int]) -> dict:
    jobs = result.workspace.jobs
    label = lambda k: f"{jobs[k].job_name} [{jobs[k].folder}]" if k in jobs else k
    start = result.simulator.start
    return {
        "id": f.id, "rule": f.rule_id, "sev": f.severity.value, "norm": f.evidence.get("norma"), "title": f.title, "x": explain(result, f),
        "desc": f.description, "job": f.job_name, "job_key": f.job, "j": index.get(f.job), "folder": f.folder,
        "app": f.application, "subapp": f.sub_application, "cond": f.condition, "status": f.status,
        "producers": [label(p) for p in f.producers[:50]], "consumers": [label(c) for c in f.consumers[:50]],
        "planning": f.planning, "root": f.root_cause if f.root_cause not in jobs else label(f.root_cause),
        "is_root": f.is_root_cause, "rec": f.recommendation, "accepted": f.accepted,
        "direct": [label(x) for x in f.direct_impact[:_LIMIT_IMPACT_LIST]],
        "indirect": [label(x) for x in f.indirect_impact[:_LIMIT_IMPACT_LIST]],
        "n_direct": len(f.direct_impact), "n_indirect": len(f.indirect_impact),
        "dates": f.dates, "dates_total": f.dates_total, "related": f.related_findings,
        "fail": [(date.fromisoformat(d) - start).days for d in f.evidence.get("failing_dates_iso", [])],
        "graph": f.subgraph if f.subgraph and len(f.subgraph.get("nodes") or []) > 1 else None,
    }


def _bitset(blocked: set[str], index: dict[str, int], size: int) -> str:
    buf = bytearray((size + 7) // 8)
    for k in blocked:
        buf[index[k] >> 3] |= 1 << (index[k] & 7)
    return base64.b64encode(bytes(buf)).decode("ascii")


def _jobs_view(result: AuditResult, payload: dict, index: dict[str, int]) -> tuple[list[dict], list[list]]:
    ws, g, sim = result.workspace, result.graph, result.simulator
    meshes = {src: i for i, src in enumerate(ws.source_files)}
    spare: dict[str, list] = {}
    for d in payload["redundant_dependencies"]:
        spare.setdefault(d["consumer"], []).append([index[d["producer"]], index[d["via"]]])
    shares: dict[str, list] = {}
    for r in payload["resources"]:
        for u in r["jobs"]:
            shares.setdefault(u["job"], []).append([r["name"], u["use"], [index[o["job"]] for o in r["jobs"] if o is not u]])
    jobs = []
    for key, j in ws.jobs.items():
        imp = result.job_impacts[key]
        jobs.append({
            "k": key, "n": j.job_name, "f": j.folder, "a": "/".join(x for x in (j.application, j.sub_application) if x),
            "s": schedule_text(j.schedule) if not j.synthetic else "Los días en que se ejecuta algún job del folder",
            "raw": j.schedule.describe(), "red": spare.get(key, []), "res": shares.get(key, []), "d": len(sim.run_dates(key)), "u": sim.summary(key)["UNKNOWN"],
            "desc": j.description, "m": meshes.get(j.source_file, 0), "t": imp.total, "di": imp.direct,
            "r": imp.reactions, "b": _bitset(imp.blocked, index, len(index)) if imp.blocked else "",
            "w": [[c.name, "ext" if result.config.is_external(c.name) else "miss"]
                  for c in j.in_conditions if not g.producers.get(c.name)],
        })
    edges = [[index[u], index[v], {"force": "f", "folder": "o"}.get(d.get("kind"), "c"), d.get("conds", [])]
             for u, v, d in g.g.edges(data=True) if u in index and v in index and u != v]
    return jobs, edges


def _overview(result: AuditResult) -> dict:
    causes = sorted(pending_causes(result), key=lambda f: (-f.total_impact, f.id))
    affected: set[str] = set()
    for f in causes:
        affected |= {*f.direct_impact, *f.indirect_impact, *f.root_jobs}
    per_day: Counter[str] = Counter()
    for f in result.findings:
        if not f.accepted and f.severity.value == "ALTA":
            per_day.update(f.evidence.get("failing_dates_iso", []))
    start = result.simulator.start
    return {
        "causes": [f.id for f in causes], "affected": len(affected),
        "externals": [f.id for f in result.findings if f.evidence.get("critica")],
        "per_day": {(date.fromisoformat(d) - start).days: n for d, n in per_day.items()},
    }


def write_html(result: AuditResult, payload: dict, path: Path, generated_at: datetime) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    index = {k: i for i, k in enumerate(result.workspace.jobs)}
    jobs, edges = _jobs_view(result, payload, index)
    sim = result.simulator
    data = {
        "summary": payload["summary"], "version": payload["version"],
        "generated": generated_at.strftime("%Y-%m-%d %H:%M:%S"),
        "files": [Path(x).name for x in result.workspace.source_files],
        "meshes": [mesh_name(x) for x in result.workspace.source_files],
        "sim": {"start": sim.start.isoformat(), "end": sim.end.isoformat(), "days": sim.days},
        "history": payload["history"], "norms": payload["team_rules"], "n_redundant": len(payload["redundant_dependencies"]), "rule_text": RULE_TEXT,
        "rules": RULE_NAMES, "rule_errors": result.rule_errors, "parse_warnings": result.workspace.parse_warnings,
        "overview": _overview(result), "accepted": payload["accepted_findings"],
        "critical": [index[c["job"]] for c in payload["critical_jobs"]],
        "critical_threshold": result.config.critical_job_impact,
        "cross": payload["cross_mesh"], "jobs": jobs, "edges": edges,
        "findings": [_finding_view(result, f, index) for f in result.findings if f.rule_id != "CTM006"],
    }
    # Los cruces entre mallas enlazan con la ficha de cada job.
    data["cross"] = {**data["cross"], "links": [
        {**l, "producers": [index[k] for k in l["producers"]], "consumers": [index[k] for k in l["consumers"]]}
        for l in data["cross"]["links"]]}
    path.write_text(render("report.html", "Warden · Revisión de la malla", data), encoding="utf-8")
    return path
