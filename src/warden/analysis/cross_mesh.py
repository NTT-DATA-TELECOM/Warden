"""Dependencias entre las mallas (XML) auditadas a la vez."""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from itertools import combinations
from pathlib import Path

from ..rules import AuditResult


@dataclass
class CrossLink:
    condition: str
    source: str              # malla que la genera
    target: str              # malla que la espera
    producers: list[str]
    consumers: list[str]
    impact: int              # jobs de la malla destino bloqueados si no llega
    warning: str | None = None


@dataclass
class CrossMesh:
    meshes: list[dict] = field(default_factory=list)
    links: list[CrossLink] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


def mesh_name(path: str | None) -> str:
    return Path(path).stem if path else "?"


def analyse_meshes(result: AuditResult) -> CrossMesh:
    ws, g = result.workspace, result.graph
    out = CrossMesh()
    if len(ws.source_files) < 2:
        return out
    names: dict[str, set] = defaultdict(set)
    dcs: dict[str, set] = defaultdict(set)
    for j in ws.jobs.values():
        names[j.source_file].add((j.folder, j.job_name))
        f = ws.folders.get(j.folder)
        if f and f.datacenter:
            dcs[j.source_file].add(f.datacenter)
    for src in ws.source_files:
        out.meshes.append({"name": mesh_name(src), "jobs": sum(j.source_file == src for j in ws.jobs.values()),
                           "datacenters": sorted(dcs[src])})
    for a, b in combinations(ws.source_files, 2):
        smaller = min(len(names[a]), len(names[b]))
        if smaller and len(names[a] & names[b]) > smaller / 2:
            out.warnings.append(f"{mesh_name(a)} y {mesh_name(b)} parecen dos exports de la misma malla: los resultados "
                                "fusionados no son fiables. Para compararlos usa «warden diff».")
    for cond, cons in sorted(g.consumers.items()):
        prod_by, cons_by = defaultdict(set), defaultdict(set)
        for p in g.producers.get(cond, []):
            prod_by[ws.jobs[p.job].source_file].add(p.job)
        for k, _ in cons:
            cons_by[ws.jobs[k].source_file].add(k)
        for src, prods in prod_by.items():
            for dst, consumers in cons_by.items():
                if src == dst or dst in prod_by:   # si la malla destino también la genera no depende de la otra
                    continue
                impacted = g.blocked_closure(blocked_conds={cond})
                warning = None
                if not (dcs[src] & dcs[dst]) and not result.config.is_external(cond):
                    warning = ("Datacenters distintos y sin prefijo de condición global: confirmar que la condición "
                               "llega realmente de una malla a la otra.")
                out.links.append(CrossLink(cond, mesh_name(src), mesh_name(dst), sorted(prods), sorted(consumers),
                                           sum(ws.jobs[k].source_file == dst for k in impacted), warning))
    out.links.sort(key=lambda l: (-l.impact, l.condition))
    return out
