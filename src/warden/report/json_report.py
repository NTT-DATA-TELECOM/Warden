"""Informe JSON estructurado."""
from __future__ import annotations

import json
from collections import Counter
from dataclasses import asdict
from datetime import datetime
from pathlib import Path

from .. import __version__
from ..analysis.accepted import AcceptedReport, pending_causes
from ..analysis.criticality import critical_jobs, job_impacts
from ..analysis.cross_mesh import analyse_meshes
from ..analysis.redundant import redundant_dependencies
from ..analysis.resources import shared_resources
from ..model import Severity
from ..rules import RULE_NAMES, AuditResult


def build_summary(result: AuditResult) -> dict:
    ws, g = result.workspace, result.graph
    sev = Counter(f.severity.value for f in result.findings)
    pending = Counter(f.severity.value for f in result.findings if not f.accepted)
    ext_conds = {c for c in g.consumers if result.config.is_external(c) and not g.producers.get(c)}
    root_alta = [f for f in result.findings if f.severity == Severity.ALTA and f.is_root_cause]
    return {
        "jobs": ws.real_jobs,
        "folders": len(ws.folders),
        "dependencies": len(g.dependencies),
        "graph_edges": g.g.number_of_edges(),
        "conditions_consumed": len(g.consumers),
        "conditions_produced": len(g.producers),
        "external_dependencies": len(ext_conds),
        "isolated_jobs": len(g.isolated_jobs()),
        "severity": {s.value: sev.get(s.value, 0) for s in Severity},
        "severity_pending": {s.value: pending.get(s.value, 0) for s in Severity},
        "accepted": sum(bool(f.accepted) for f in result.findings),
        "root_causes_alta": len(root_alta),
        "root_causes_pending": len(pending_causes(result)),
        "by_rule": dict(sorted(Counter(f.rule_id for f in result.findings).items())),
    }


def _acceptances(items) -> list[dict]:
    return [{**asdict(a), "expires": a.expires.isoformat()} for a in items]


def build_payload(result: AuditResult, generated_at: datetime, accepted: AcceptedReport | None = None,
                  history: dict | None = None) -> dict:
    accepted = accepted or AcceptedReport()
    impacts = job_impacts(result)
    result.job_impacts = impacts   # lo reutiliza el informe HTML
    sim = result.simulator
    ws = result.workspace
    return {
        "tool": "Warden",
        "version": __version__,
        "generated_at": generated_at.isoformat(timespec="seconds"),
        "input_files": ws.source_files,
        "config_file": result.config.source,
        "simulation": {"start": sim.start.isoformat(), "end": sim.end.isoformat(), "days": sim.days},
        "summary": build_summary(result),
        "rules": RULE_NAMES,
        "timings_seconds": {k: round(v, 3) for k, v in result.timings.items()},
        "complete": not result.rule_errors,
        "rule_errors": result.rule_errors,
        "parse_warnings": ws.parse_warnings,
        "folders": [
            {"name": f.name, "order_method": f.order_method, "auto_ordered": f.auto_ordered, "jobs": len(f.job_keys),
             "datacenter": f.datacenter}
            for f in ws.folders.values()
        ],
        "accepted_findings": {"applied": _acceptances(accepted.applied), "expired": _acceptances(accepted.expired),
                              "not_found": _acceptances(accepted.not_found)},
        "critical_jobs": [
            {"job": i.key, "blocked_jobs": i.total, "direct": i.direct, "indirect": i.total - i.direct,
             "failure_reactions": i.reactions, "unattended": i.unattended}
            for i in critical_jobs(result, impacts)
        ],
        "history": history,
        "team_rules": [{"name": n.rule.name, "severity": n.rule.severity, "reason": n.rule.reason, "checked": n.checked, "failed": len(n.failed)}
                       for n in result.norms],
        "redundant_dependencies": redundant_dependencies(result),
        "resources": shared_resources(result),
        "cross_mesh": asdict(analyse_meshes(result)),
        "findings": [f.to_dict() for f in result.findings],
    }


def write_json(payload: dict, path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as fh:
        json.dump(payload, fh, ensure_ascii=False, indent=2, default=str)
    return path
