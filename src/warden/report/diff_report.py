"""Informe de comparación entre dos exports (HTML y JSON)."""
from __future__ import annotations

import json
from dataclasses import asdict
from datetime import datetime
from pathlib import Path

from .. import __version__
from ..analysis.diff import MeshDiff
from ..model import Finding
from ..rules import RULE_NAMES
from .assets_loader import render
from .explain import RULE_TEXT, explain, type_text
from .explain_diff import explain_diff


def build_diff_payload(d: MeshDiff, generated_at: datetime) -> dict:
    oj, nj = d.old.workspace.jobs, d.new.workspace.jobs

    def label(k: str) -> str:
        j = nj.get(k) or oj.get(k)
        return f"{j.job_name} [{j.folder}]" if j else k

    def finding(f: Finding, r=d.new) -> dict:
        return {"id": f.id, "rule": f.rule_id, "severity": f.severity.value, "title": f.title, "job": f.job,
                "description": f.description, "recommendation": f.recommendation, "impact": f.total_impact,
                "accepted": f.accepted, "type": type_text(f) if f.rule_id in RULE_TEXT else f.rule_name, "explanation": explain(r, f),
                "changed_jobs": [label(k) for k in d.related_jobs(f)]}

    def by_severity(items: list[Finding], r=d.new) -> list[dict]:
        return [finding(f, r) for f in sorted(items, key=lambda f: (f.severity.rank, -f.total_impact, f.id))]

    sim = d.new.simulator
    headlines, sentences = explain_diff(d)
    return {
        "tool": "Warden", "version": __version__, "generated_at": generated_at.isoformat(timespec="seconds"),
        "old_file": d.old.workspace.source_files[0], "new_file": d.new.workspace.source_files[0],
        "simulation": {"start": sim.start.isoformat(), "end": sim.end.isoformat(), "days": sim.days},
        "complete": not (d.old.rule_errors or d.new.rule_errors),
        "rule_errors": {"old": d.old.rule_errors, "new": d.new.rule_errors}, "warnings": d.warnings,
        "summary": {
            "jobs_old": len(oj), "jobs_new": len(nj), "jobs_added": len(d.added), "jobs_removed": len(d.removed),
            "jobs_modified": sum(not m.only_effect for m in d.modified),
            "jobs_rescheduled_indirectly": sum(m.only_effect for m in d.modified),
            "dependencies_added": len(d.deps_added), "dependencies_removed": len(d.deps_removed),
            "findings_new": len(d.new_findings), "findings_resolved": len(d.resolved_findings),
            "findings_severity_changed": len(d.severity_changes), "findings_unchanged": d.unchanged_findings,
        },
        "headlines": headlines,
        "jobs_added": [label(k) for k in d.added], "jobs_removed": [label(k) for k in d.removed],
        "jobs_modified": [{**asdict(m), "explanation": sentences[m.key], "only_effect": m.only_effect} for m in d.modified],
        "folder_changes": d.folder_changes,
        "dependencies_added": [{"producer": label(p), "consumer": label(c), "condition": n} for p, c, n in d.deps_added],
        "dependencies_removed": [{"producer": label(p), "consumer": label(c), "condition": n} for p, c, n in d.deps_removed],
        "findings_new": by_severity(d.new_findings), "findings_resolved": by_severity(d.resolved_findings, d.old),
        "findings_severity_changed": [{**finding(f), "old_severity": o.severity.value} for o, f in d.severity_changes],
    }


def write_diff_json(d: MeshDiff, path: Path, generated_at: datetime) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(build_diff_payload(d, generated_at), ensure_ascii=False, indent=2), encoding="utf-8")
    return path


def write_diff_html(d: MeshDiff, path: Path, generated_at: datetime) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    data = {**build_diff_payload(d, generated_at), "rules": RULE_NAMES}
    path.write_text(render("diff.html", "Warden · Comparación de mallas", data), encoding="utf-8")
    return path
