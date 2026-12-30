"""«¿Y si…?»: qué se bloquea si un job falla, se elimina, o si una condición no llega."""
from __future__ import annotations

import difflib
from dataclasses import dataclass, field
from datetime import date

from ..graph import DependencyGraph
from ..model import ControlMJob, PlanState
from ..rules import AuditResult

FAIL, REMOVE = "falla", "elimina"


class TargetError(Exception):
    """El job o condición indicado no existe o es ambiguo."""


@dataclass
class WhatIf:
    target: str                          # clave del job o nombre de la condición
    is_condition: bool
    mode: str
    on_date: date | None
    direct: list[str] = field(default_factory=list)
    indirect: list[str] = field(default_factory=list)
    later: list[str] = field(default_factory=list)       # con fecha: afectados solo en otras fechas (PREV/NEXT)
    lost_external: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    @property
    def total(self) -> int:
        return len(self.direct) + len(self.indirect)


def resolve_target(graph: DependencyGraph, text: str) -> tuple[str, bool]:
    """-> (clave de job, False) o (condición, True). Acepta JOBNAME, FOLDER/JOBNAME, clave completa o condición."""
    jobs = graph.ws.jobs
    if text in jobs:
        return text, False
    t = text.strip().upper()
    found = [k for k, j in jobs.items() if t in (j.job_name.upper(), f"{j.folder}/{j.job_name}".upper(), k.upper())]
    if len(found) == 1:
        return found[0], False
    if found:
        raise TargetError(f"Hay {len(found)} jobs llamados {text}. Indica cuál: {', '.join(found)}")
    conds = {c.upper(): c for c in list(graph.consumers) + list(graph.producers)}
    if t in conds:
        return conds[t], True
    near = difflib.get_close_matches(t, {j.job_name.upper() for j in jobs.values()} | set(conds), n=4, cutoff=0.6)
    raise TargetError(f"No existe ningún job ni condición llamado {text}." + (f" ¿Quizá {', '.join(near)}?" if near else ""))


def recovers_from_failure(job: ControlMJob) -> bool:
    """ON NOTOK con DOACTION OK: Control-M convierte el fallo en OK y la cadena continúa."""
    return any((a.code or "").strip().upper() == "NOTOK" and (a.stmt or "*").strip() in ("", "*")
               and any(x.strip().upper() == "OK" for x in a.do_actions) for a in job.conditional_actions)


def _on_failure(graph: DependencyGraph, job: ControlMJob) -> tuple[set[str], set[str]]:
    """Condiciones que genera y jobs que ordena cuando termina NOTOK."""
    conds, forced = set(), set()
    for a in job.conditional_actions:
        if (a.code or "").strip().upper() != "NOTOK":
            continue
        conds |= {c.name for c in a.do_conditions if c.is_add}
        for f in a.force_jobs:
            forced |= set(graph.ws.find_jobs(f.table, f.name))
    return conds, forced


def blocked_by_failure(graph: DependencyGraph, key: str, alive=None, same_day: bool = False) -> set[str]:
    """Jobs bloqueados si `key` termina NOTOK, teniendo en cuenta sus acciones ON NOTOK."""
    job = graph.ws.jobs[key]
    if recovers_from_failure(job):
        return set()
    conds, forced = _on_failure(graph, job)
    return graph.blocked_closure({key}, alive=alive, live_conds=conds, live_forced=forced, same_day=same_day)


def simulate(result: AuditResult, target: str, mode: str = FAIL, on_date: date | None = None) -> WhatIf:
    graph, sim, jobs = result.graph, result.simulator, result.workspace.jobs
    key, is_cond = resolve_target(graph, target)
    w = WhatIf(key, is_cond, mode, on_date)
    alive = (lambda k: sim.state(k, on_date) != PlanState.NOT_PLANNED) if on_date else None

    if is_cond:
        closure = lambda **kw: graph.blocked_closure(blocked_conds={key}, **kw)
        if graph.producers.get(key):
            w.notes.append("La generan en la malla: " + ", ".join(sorted({jobs[p.job].job_name for p in graph.producers[key]})))
    elif mode == REMOVE:
        closure = lambda **kw: graph.blocked_closure({key}, **kw)
    else:
        closure = lambda **kw: blocked_by_failure(graph, key, **kw)

    if on_date and not is_cond:
        st = sim.state(key, on_date)
        if st == PlanState.NOT_PLANNED:
            w.notes.append(f"El job no se ordena el {on_date}: no hay impacto ese día.")
            return w
        if st == PlanState.UNKNOWN:
            w.notes.append(f"No se puede verificar si el job se ordena el {on_date}; se supone que sí.")
    impacted = closure(alive=alive, same_day=True) if on_date else closure()
    if on_date:
        w.later = sorted(closure() - impacted)
    if is_cond:
        consumers = set(graph.consumers_of(key))
        w.direct, w.indirect = sorted(impacted & consumers), sorted(impacted - consumers)
    else:
        w.direct, w.indirect = graph.split_impact({key}, impacted)
        _job_notes(graph, jobs[key], mode, w)
    dead = impacted | (set() if is_cond else {key})
    if is_cond or mode == REMOVE or not recovers_from_failure(jobs[key]):
        live = _on_failure(graph, jobs[key])[0] if not is_cond and mode == FAIL else set()
        w.lost_external = sorted({c.name for k in dead for c in jobs[k].out_conditions if c.is_add and c.name not in graph.consumers
                                  and c.name not in live and result.config.is_external(c.name)})
    return w


def _job_notes(graph: DependencyGraph, job: ControlMJob, mode: str, w: WhatIf) -> None:
    if mode != FAIL:
        return
    if recovers_from_failure(job):
        w.notes.append("Tiene ON NOTOK con acción OK: el fallo se convierte en OK y la cadena continúa.")
        return
    conds, forced = _on_failure(graph, job)
    if conds:
        w.notes.append(f"Aunque falle, genera {len(conds)} condición(es) por ON NOTOK: {', '.join(sorted(conds)[:5])}")
    if forced:
        w.notes.append(f"Si falla, fuerza {len(forced)} job(s) por ON NOTOK.")
    other = sorted({(a.code or "").strip() for a in job.conditional_actions if any(c.is_add for c in a.do_conditions)}
                   - {"OK", "NOTOK"} - {(a.code or "").strip() for a in job.conditional_actions if (a.code or "").strip().upper() in ("OK", "NOTOK")})
    if other:
        w.notes.append(f"También genera condiciones según otros resultados ({', '.join(other)}), que aquí no se tienen en cuenta.")
