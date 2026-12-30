"""Recursos compartidos entre jobs: cuantitativos (QUANTITATIVE) y de control (CONTROL)."""
from __future__ import annotations

from ..rules import AuditResult


def shared_resources(result: AuditResult) -> list[dict]:
    res: dict[tuple[str, str], dict] = {}
    for key, job in result.workspace.jobs.items():
        uses = [("cuantitativo", e.get("NAME", "?"), e.get("QUANT") or "?") for e in job.other_elements if e["type"] == "QUANTITATIVE"]
        uses += [("control", c.get("NAME", "?"), {"E": "exclusivo", "S": "compartido"}.get(c.get("TYPE", ""), c.get("TYPE") or "?"))
                 for c in job.controls]
        for kind, name, use in uses:
            r = res.setdefault((kind, name), {"name": name, "kind": kind, "capacity": None, "jobs": []})
            r["jobs"].append({"job": key, "use": use})
            if kind == "cuantitativo":
                r["capacity"] = result.config.resources.get(name)
    return sorted(res.values(), key=lambda r: (-len(r["jobs"]), r["name"]))
