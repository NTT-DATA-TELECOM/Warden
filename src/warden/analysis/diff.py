"""Comparación de dos exports de la misma malla: qué ha cambiado y qué efecto tiene en los hallazgos."""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field

from ..model import ControlMJob, ControlMWorkspace, Finding
from ..rules import AuditResult

# Atributos que cambian solos al guardar o exportar y no alteran el comportamiento del job.
IGNORED_ATTRS = {"JOBNAME", "JOBISN", "PARENT_FOLDER", "JOBS_IN_GROUP", "CREATED_BY", "CREATION_USER", "CREATION_DATE",
                 "CREATION_TIME", "CHANGE_USERID", "CHANGE_DATE", "CHANGE_TIME", "VERSION_OPCODE", "VERSION_SERIAL",
                 "VERSION_HOST", "IS_CURRENT_VERSION", "SYSDB"}
SCHEDULE_ATTRS = {"DAYS", "WEEKDAYS", "DAYS_AND_OR", "DATE", "ACTIVE_FROM", "ACTIVE_TILL", "DAYSCAL", "WEEKSCAL",
                  "CONFCAL", "SHIFT", "SHIFTNUM", "TIMEFROM", "TIMETO", "MAXWAIT", "CYCLIC", "INTERVAL", "IND_CYCLIC",
                  "CYCLIC_TYPE", "CYCLIC_TIMES_SEQUENCE", "CYCLIC_INTERVAL_SEQUENCE", "CONFIRM", "RETRO", "TIMEZONE",
                  "RULE_BASED_CALENDAR_RELATIONSHIP",
                  "JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC"}


@dataclass
class Change:
    group: str                # planificación | condiciones | acciones | ejecución | efecto
    field: str
    old: list[str]            # valor anterior, o elementos quitados
    new: list[str]            # valor nuevo, o elementos añadidos


@dataclass
class JobDiff:
    key: str
    job_name: str
    folder: str
    changes: list[Change]
    last_change: str | None = None

    @property
    def only_effect(self) -> bool:
        """El job no se ha tocado, pero cambia cuándo se ordena por algo externo a él."""
        return all(c.group == "efecto" for c in self.changes)


@dataclass
class MeshDiff:
    old: AuditResult
    new: AuditResult
    added: list[str] = field(default_factory=list)
    removed: list[str] = field(default_factory=list)
    modified: list[JobDiff] = field(default_factory=list)
    folder_changes: list[str] = field(default_factory=list)
    deps_added: list[tuple[str, str, str]] = field(default_factory=list)      # (productor, consumidor, condición)
    deps_removed: list[tuple[str, str, str]] = field(default_factory=list)
    new_findings: list[Finding] = field(default_factory=list)
    resolved_findings: list[Finding] = field(default_factory=list)
    severity_changes: list[tuple[Finding, Finding]] = field(default_factory=list)
    unchanged_findings: int = 0
    warnings: list[str] = field(default_factory=list)

    def related_jobs(self, f: Finding) -> list[str]:
        """Jobs del hallazgo que han cambiado: orienta sobre por qué aparece o desaparece."""
        touched = {d.key for d in self.modified} | set(self.added) | set(self.removed)
        return sorted({k for k in [f.job, *f.producers, *f.consumers, *f.root_jobs] if k} & touched)


def align_keys(old: ControlMWorkspace, new: ControlMWorkspace) -> None:
    """Da a los jobs de `old` la clave que tienen en `new` cuando solo cambia el JOBISN o el folder.

    Solo empareja nombres únicos en ambos lados entre los que quedan sin pareja, para no unir jobs distintos.
    Debe hacerse antes de auditar: la clave forma parte del ID de los hallazgos.
    """
    renames: dict[str, str] = {}
    for ident in (lambda j: (j.folder, j.job_name), lambda j: j.job_name):
        sides = []
        for ws, other, used in ((old, new, set(renames)), (new, old, set(renames.values()))):
            idx = defaultdict(list)
            for k, j in ws.jobs.items():
                if k not in other.jobs and k not in used:
                    idx[ident(j)].append(k)
            sides.append(idx)
        for name, ks in sides[0].items():
            if len(ks) == 1 and len(sides[1].get(name, [])) == 1:
                renames[ks[0]] = sides[1][name][0]
    if not renames:
        return
    for k, j in old.jobs.items():
        j.key = renames.get(k, k)
    old.jobs = {renames.get(k, k): j for k, j in old.jobs.items()}
    for f in old.folders.values():
        f.job_keys = [renames.get(k, k) for k in f.job_keys]


def _text(d: dict) -> str:
    return " ".join(f"{k}={v}" for k, v in sorted(d.items()) if k != "type" and v)


def _action_labels(job: ControlMJob) -> set[str]:
    out = set()
    for a in job.conditional_actions:
        on = f"ON {a.stmt or '*'} {a.code}"
        items = [f"DOCOND {c.name} {c.odate} {c.sign}" for c in a.do_conditions]
        items += [f"DOFORCEJOB {f.table}/{f.name} {f.odate}" for f in a.force_jobs]
        items += [f"DOACTION {x}" for x in a.do_actions] + [f"{o['type']} {_text(o)}".strip() for o in a.other_actions]
        out |= {f"{on}: {i}" for i in items} or {on}
    return out | {f"SHOUT {_text(s)}" for s in job.shouts}


def compare_jobs(a: ControlMJob, b: ControlMJob) -> list[Change]:
    out: list[Change] = []
    if a.folder != b.folder:
        out.append(Change("ejecución", "FOLDER", [a.folder], [b.folder]))
    for attr in sorted((set(a.attributes) | set(b.attributes)) - IGNORED_ATTRS):
        x, y = a.attributes.get(attr) or "", b.attributes.get(attr) or ""
        if x != y:
            out.append(Change("planificación" if attr in SCHEDULE_ATTRS else "ejecución", attr, [x] if x else [], [y] if y else []))
    lists = (
        ("condiciones", "INCOND", *({f"{c.name} {c.odate} {c.and_or}" for c in j.in_conditions} for j in (a, b))),
        ("condiciones", "OUTCOND", *({f"{c.name} {c.odate} {c.sign}" for c in j.out_conditions} for j in (a, b))),
        ("acciones", "ON / SHOUT", _action_labels(a), _action_labels(b)),
        ("ejecución", "Recursos y otros", *({f"{e['type']} {_text(e)}" for e in j.other_elements}
                                           | {f"CONTROL {_text(c)}" for c in j.controls} for j in (a, b))),
    )
    for group, name, x, y in lists:
        if x != y:
            out.append(Change(group, name, sorted(x - y), sorted(y - x)))
    # De las variables solo se muestra el nombre: el valor puede ser sensible.
    va, vb = a.variables, b.variables
    changed = sorted(k for k in va.keys() & vb.keys() if va[k] != vb[k])
    gone, came = sorted(va.keys() - vb.keys()), sorted(vb.keys() - va.keys())
    if changed or gone or came:
        out.append(Change("ejecución", "VARIABLE", gone + [f"{k} (valor anterior)" for k in changed],
                          came + [f"{k} (valor nuevo)" for k in changed]))
    return out


def _last_change(job: ControlMJob) -> str | None:
    a = job.attributes
    d = a.get("CHANGE_DATE") or ""
    if len(d) != 8:
        return None
    return f"{d[:4]}-{d[4:6]}-{d[6:]}" + (f" por {a['CHANGE_USERID']}" if a.get("CHANGE_USERID") else "")


def compare(old: AuditResult, new: AuditResult) -> MeshDiff:
    """Compara dos auditorías hechas con el mismo periodo y configuración, tras align_keys()."""
    d = MeshDiff(old, new)
    oj, nj = old.workspace.jobs, new.workspace.jobs
    d.added, d.removed = [k for k in nj if k not in oj], [k for k in oj if k not in nj]
    common = [k for k in nj if k in oj]
    if len(common) < min(len(oj), len(nj)) / 2:
        d.warnings.append(f"Solo coinciden {len(common)} jobs: los dos XML parecen de mallas distintas.")
    for k in common:
        changes = compare_jobs(oj[k], nj[k])
        x, y = len(old.simulator.run_dates(k)), len(new.simulator.run_dates(k))
        if x != y:
            changes.append(Change("efecto", f"Días que se ordena (de {new.simulator.days})", [str(x)], [str(y)]))
        if changes:
            d.modified.append(JobDiff(k, nj[k].job_name, nj[k].folder, changes, _last_change(nj[k])))
    of, nf = old.workspace.folders, new.workspace.folders
    d.folder_changes += [f"Folder añadido: {n}" for n in nf if n not in of]
    d.folder_changes += [f"Folder eliminado: {n}" for n in of if n not in nf]
    for n in nf:
        if n in of and (of[n].order_method or "") != (nf[n].order_method or ""):
            d.folder_changes.append(f"{n}: FOLDER_ORDER_METHOD {of[n].order_method or '(vacío)'} → {nf[n].order_method or '(vacío)'}")
    deps = [{(x.producer, x.consumer, x.condition) for x in r.graph.dependencies} for r in (old, new)]
    d.deps_added, d.deps_removed = sorted(deps[1] - deps[0]), sorted(deps[0] - deps[1])
    fo, fn = {f.id: f for f in old.findings}, {f.id: f for f in new.findings}
    d.new_findings = [f for i, f in fn.items() if i not in fo]
    d.resolved_findings = [f for i, f in fo.items() if i not in fn]
    d.severity_changes = [(fo[i], f) for i, f in fn.items() if i in fo and fo[i].severity != f.severity]
    d.unchanged_findings = len(fo.keys() & fn.keys()) - len(d.severity_changes)
    return d
