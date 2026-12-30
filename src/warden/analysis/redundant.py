"""Dependencias que sobran: A -> C cuando C ya espera, con seguridad, a otro job que a su vez espera a A."""
from __future__ import annotations

from collections import defaultdict

import networkx as nx

from ..model import OdateKind
from ..rules import AuditResult


def redundant_dependencies(result: AuditResult) -> list[dict]:
    """Solo usa dependencias obligatorias: del mismo día, sin alternativa OR, con un único productor que las genera
    al terminar OK y sin jobs cíclicos. Así, si C puede arrancar es que A ya ha terminado, esté o no el arco A -> C."""
    g, jobs = result.graph, result.workspace.jobs
    must = nx.DiGraph()
    conds: dict[tuple[str, str], list[str]] = defaultdict(list)
    for key, job in jobs.items():
        groups, ambiguous = job.in_condition_groups()
        if ambiguous or job.schedule.cyclic:
            continue
        for group in groups:
            c = group[0]
            prods = g.producers.get(c.name, [])
            if len(group) > 1 or c.odate_kind != OdateKind.ODAT or len({p.job for p in prods}) != 1:
                continue
            p = prods[0].job
            if p == key or jobs[p].schedule.cyclic or any(x.conditional or x.condition.odate_kind != OdateKind.ODAT for x in prods):
                continue
            must.add_edge(p, key)
            conds[(p, key)].append(c.name)
    if not nx.is_directed_acyclic_graph(must):
        must.remove_nodes_from([n for scc in list(nx.strongly_connected_components(must)) if len(scc) > 1 for n in scc])
    order = list(nx.topological_sort(must))
    bit = {n: 1 << i for i, n in enumerate(order)}
    anc: dict[str, int] = {}
    out = []
    for n in order:
        preds = list(must.predecessors(n))
        anc[n] = 0
        for p in preds:
            anc[n] |= anc[p] | bit[p]
        for p in preds:
            via = next((q for q in preds if q != p and anc[q] & bit[p]), None)
            if via and not jobs[p].synthetic:
                out.append({"producer": p, "consumer": n, "via": via, "conditions": conds[(p, n)]})
    return sorted(out, key=lambda x: (x["consumer"], x["producer"]))
