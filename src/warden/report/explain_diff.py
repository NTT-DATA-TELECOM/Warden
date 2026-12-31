"""Explica en lenguaje llano qué ha cambiado entre dos exports."""
from __future__ import annotations

from collections import defaultdict

from ..analysis.diff import MeshDiff
from ..model import ControlMJob
from .explain import _join, _n, schedule_text

# Cambios que ya recoge la frase «Cuándo se ejecuta».
_IN_SCHEDULE_TEXT = {"DAYS", "WEEKDAYS", "DAYS_AND_OR", "DATE", "DAYSCAL", "WEEKSCAL", "CONFCAL", "TIMEFROM", "TIMETO", "CYCLIC", "CONFIRM",
                     "JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC"}
_WHAT_IT_RUNS = {"CMDLINE", "MEMNAME", "MEMLIB", "NODEID", "RUN_AS", "OVERRIDE_PATH", "TASKTYPE", "VARIABLE"}
_LABELS = {"CMDLINE": "el comando que ejecuta", "MEMNAME": "el script que ejecuta (MEMNAME)", "MEMLIB": "la carpeta del script (MEMLIB)",
           "NODEID": "la máquina donde se ejecuta", "RUN_AS": "el usuario con el que se ejecuta", "DESCRIPTION": "la descripción",
           "MAXRERUN": "el número de reintentos", "MAXWAIT": "los días que puede quedarse esperando (MAXWAIT)", "PRIORITY": "la prioridad",
           "TASKTYPE": "el tipo de job", "APPLICATION": "la aplicación", "SUB_APPLICATION": "la subaplicación",
           "INTERVAL": "cada cuánto se repite", "CYCLIC_TIMES_SEQUENCE": "las horas a las que se repite",
           "ACTIVE_FROM": "la fecha desde la que está activo", "ACTIVE_TILL": "la fecha hasta la que está activo",
           "OVERRIDE_PATH": "la ruta alternativa del script"}


def _values(old: list[str], new: list[str]) -> str:
    clip = lambda v: f"«{v[0][:100]}{'…' if len(v[0]) > 100 else ''}»" if v else "vacío"
    return f"antes {clip(old)}, ahora {clip(new)}"


class _Explainer:
    def __init__(self, d: MeshDiff) -> None:
        self.d = d
        self.oj, self.nj = d.old.workspace.jobs, d.new.workspace.jobs
        self.pairs = [{(x.producer, x.consumer) for x in r.graph.dependencies if x.producer != x.consumer} for r in (d.old, d.new)]

    def name(self, k: str) -> str:
        return (self.nj.get(k) or self.oj[k]).job_name

    def names(self, keys, limit: int = 3) -> str:
        ks = sorted({self.name(k) for k in keys})
        return _join(ks) if len(ks) <= limit else f"{', '.join(ks[:limit])} y {len(ks) - limit} más"

    def runs(self, key: str) -> tuple[int, int, bool]:
        """Días que se ordena antes y ahora, y si alguno de los dos no se puede comprobar."""
        a, b = self.d.old.simulator, self.d.new.simulator
        return len(a.run_dates(key)), len(b.run_dates(key)), bool(a.summary(key)["UNKNOWN"] or b.summary(key)["UNKNOWN"])

    # ------------------------------------------------------------------ un job
    def _waits(self, key: str, a: ControlMJob, b: ControlMJob) -> list[str]:
        out, seen = [], set()
        old, new = ({c.name for c in j.in_conditions} for j in (a, b))
        for names, r, now in ((old - new, self.d.old, False), (new - old, self.d.new, True)):
            for cond in sorted(names):
                prods = {x.job for x in r.graph.producers_of(cond, key)}
                if not prods:
                    src = "" if not now else ", que llega de otro sistema" if r.config.is_external(cond) else ", que ningún job genera"
                    out.append(f"{'Ahora' if now else 'Ya no'} espera la condición {cond}{src}.")
                for p in sorted(prods, key=self.name):
                    both = all((p, key) in s for s in self.pairs)
                    if (p, both) not in seen:
                        seen.add((p, both))
                        out.append(f"Cambia la condición con la que espera a {self.name(p)}." if both
                                   else f"{'Ahora' if now else 'Ya no'} espera a {self.name(p)}.")
        ways = [{(c.name, c.odate, c.and_or) for c in j.in_conditions} for j in (a, b)]
        for cond in sorted({x[0] for x in ways[0] ^ ways[1]} & old & new):
            show = lambda w: _join(sorted(" ".join(x[1:]) for x in w if x[0] == cond))
            out.append(f"Cambia cómo espera la condición {cond}: antes {show(ways[0])}, ahora {show(ways[1])}.")
        if a.in_conditions and not b.in_conditions and self.runs(key)[1]:
            out.append("Ya no espera a nadie: arrancará a su hora.")
        return out

    def _sends(self, key: str, a: ControlMJob, b: ControlMJob) -> list[str]:
        out = []
        adds = lambda j: {c.name for c in (*j.out_conditions, *j.do_conditions) if c.is_add}
        old, new = adds(a), adds(b)
        gone, came = set(), set()
        for cond in sorted(old - new):
            before, still = ({k for k in r.graph.consumers_of(cond) if k != key} for r in (self.d.old, self.d.new))
            if still:
                out.append(f"Ya no genera {cond}, que {self.names(still)} {'sigue' if len(still) == 1 else 'siguen'} esperando.")
            elif before:
                gone |= before
            else:
                out.append(f"Ya no genera {cond}, que nadie esperaba.")
        for cond in sorted(new - old):
            after = {k for k in self.d.new.graph.consumers_of(cond) if k != key}
            came |= after
            if not after:
                out.append(f"Ahora genera {cond}, que ningún job de la malla espera.")
        for keys, when in ((gone - came, "ya no"), (came - gone, "ahora")):
            if keys:
                out.append(f"{self.names(keys)} {when} {'espera' if len({self.name(k) for k in keys}) == 1 else 'esperan'} a este job.")
        if gone & came:
            out.append(f"Cambia la condición con la que {self.names(gone & came)} {'espera' if len(gone & came) == 1 else 'esperan'} a este job.")
        ways = [{(c.name, c.odate) for c in j.out_conditions if c.is_add} for j in (a, b)]
        for cond in sorted({x[0] for x in ways[0] ^ ways[1]} & {x[0] for x in ways[0]} & {x[0] for x in ways[1]}):
            out.append(f"Cambia la fecha con la que genera {cond}.")
        # Borrar una condición que se deja de esperar o de generar es parte del mismo cambio.
        related = ({c.name for c in a.in_conditions} ^ {c.name for c in b.in_conditions}) | (old ^ new)
        dels = [{(c.name, c.odate) for c in (*j.out_conditions, *j.do_conditions) if not c.is_add} for j in (a, b)]
        for title, conds in (("Ya no borra", dels[0] - dels[1]), ("Ahora borra", dels[1] - dels[0])):
            rest = sorted({n for n, _ in conds} - related)
            if rest:
                out.append(f"{title} {_n(len(rest), 'condición', 'condiciones')} al terminar: {', '.join(rest[:3])}{'…' if len(rest) > 3 else ''}.")
        return out

    def _actions(self, a: ControlMJob, b: ControlMJob, old: list[str], new: list[str]) -> list[str]:
        out = []
        force = [{f.name if f.name not in ("*", "") else f"el folder {f.table}" for _, f in j.force_jobs} for j in (a, b)]
        out += [f"Ya no lanza {_join(sorted(force[0] - force[1]))}."] if force[0] - force[1] else []
        out += [f"Ahora lanza {_join(sorted(force[1] - force[0]))}."] if force[1] - force[0] else []
        adds = [{c.name for c in (*j.out_conditions, *j.do_conditions) if c.is_add} for j in (a, b)]
        covered = lambda x: any(f"DOCOND {c} " in x for c in adds[0] ^ adds[1]) or (out and "DOFORCEJOB" in x)
        rest = [x for x in old + new if not covered(x)]
        if any("NOTOK" in x for x in rest):
            out.append("Cambia lo que hace si falla.")
        if any("NOTOK" not in x for x in rest):
            out.append("Cambian sus avisos o las acciones que hace según el resultado.")
        return out

    def job(self, m) -> list[str]:
        a, b = self.oj[m.key], self.nj[m.key]
        out: list[str] = []
        fields = {c.field for c in m.changes}
        n0, n1, unknown = self.runs(m.key)
        if any(c.group == "efecto" for c in m.changes):
            days = self.d.new.simulator.days
            if unknown:
                out.append("Cambia cuándo se ejecuta, pero no se puede comprobar en todos los días.")
            elif not n1:
                out.append(f"Deja de ejecutarse automáticamente (antes, {_n(n0, 'día', 'días')} de {days}).")
            elif not n0:
                out.append(f"Empieza a ejecutarse automáticamente: {_n(n1, 'día', 'días')} de {days}.")
            else:
                out.append(f"Se ejecutará {_n(n1, 'día', 'días')} de {days} (antes, {n0}).")
            if m.only_effect:
                out.append("Nadie ha tocado este job: cambia porque depende de otro que sí ha cambiado.")
        x, y = schedule_text(a.schedule), schedule_text(b.schedule)
        if x != y:
            out.append(f"Cuándo se ejecuta: antes «{x}»; ahora «{y}».")
        if fields & {"INCOND"}:
            out += self._waits(m.key, a, b)
        if fields & {"OUTCOND", "ON / SHOUT"}:
            out += self._sends(m.key, a, b)
        for c in m.changes:
            if c.field == "FOLDER":
                out.append(f"Se mueve del folder {c.old[0]} al folder {c.new[0]}.")
            elif c.field == "ON / SHOUT":
                out += self._actions(a, b, c.old, c.new)
            elif c.field == "VARIABLE":
                names = sorted({v.split(" (valor")[0] for v in c.old + c.new})
                out.append(f"Cambian sus variables: {', '.join(names[:5])}{'…' if len(names) > 5 else ''}.")
            elif c.field == "Recursos y otros":
                out.append("Cambian los recursos o calendarios que usa.")
            elif c.group in ("planificación", "ejecución") and not (c.field in _IN_SCHEDULE_TEXT and x != y):
                out.append(f"Cambia {_LABELS.get(c.field, c.field)}: {_values(c.old, c.new)}.")
        # Nunca se oculta un cambio: si no hay frase para él, se dice qué campo es.
        return list(dict.fromkeys(out)) or [f"Cambia un dato técnico: {', '.join(sorted(fields))}."]

    # ------------------------------------------------------------------ la malla
    def _dependency_headlines(self) -> list[dict]:
        d, out = self.d, []
        waits = lambda jobs, k: {c.name for c in jobs[k].in_conditions} if k in jobs else set()
        groups: dict[str, set] = defaultdict(set)
        for p, c in self.pairs[0] - self.pairs[1]:
            if c not in self.nj:
                continue
            conds = {x.condition for x in d.old.graph.dependencies if (x.producer, x.consumer) == (p, c)}
            groups["orphan" if conds & waits(self.nj, c) else "removed"].add((p, c))
        for p, c in self.pairs[1] - self.pairs[0]:
            if c in self.oj:
                groups["added"].add((p, c))
        many_c = {"removed": "{n} jobs dejan de esperar a {x}", "added": "{n} jobs pasan a esperar a {x}",
                  "orphan": "{n} jobs siguen esperando una condición que {x} ya no genera"}
        many_p = {"removed": "{x} deja de esperar a {n} jobs", "added": "{x} pasa a esperar a {n} jobs",
                  "orphan": "{x} sigue esperando condiciones que {n} jobs ya no generan"}
        one = {"removed": "{c} deja de esperar a {p}", "added": "{c} pasa a esperar a {p}", "orphan": "{c} sigue esperando una condición que {p} ya no genera"}
        for kind in ("orphan", "removed", "added"):
            left = set(groups[kind])
            while left:
                # El job con más dependencias cambiadas explica todas ellas de una vez.
                hubs: dict[tuple[int, str], set] = defaultdict(set)
                for p, c in left:
                    hubs[(0, p)].add((p, c))
                    hubs[(1, c)].add((p, c))
                (side, hub), ps = max(hubs.items(), key=lambda h: (len(h[1]), -h[0][0], h[0][1]))
                left -= ps
                if len(ps) == 1:
                    (p, c), = ps
                    out.append({"text": one[kind].format(p=self.name(p), c=self.name(c)), "items": []})
                else:
                    text = (many_c if side == 0 else many_p)[kind].format(n=len(ps), x=self.name(hub))
                    out.append({"text": text, "items": sorted({self.name(x[1 - side]) for x in ps})})
        out.sort(key=lambda h: -len(h["items"]))
        return out if len(out) <= 12 else out[:11] + [{"text": f"Otros {len(out) - 11} cambios de dependencias", "items": [h["text"] for h in out[11:]]}]

    def headlines(self) -> list[dict]:
        """Lo que ha cambiado, agrupado: [{text, items}]. Los más importantes primero."""
        d, out = self.d, []

        def add(keys: list[str], one: str, many: str) -> None:
            if keys:
                names = sorted(self.name(k) for k in keys)
                out.append({"text": f"{names[0]} {one}" if len(keys) == 1 else f"{len(keys)} jobs {many}", "items": names if len(keys) > 1 else []})

        out += [{"text": c, "items": []} for c in d.folder_changes]
        add(d.added, "es un job nuevo", "nuevos")
        add(d.removed, "se ha eliminado", "eliminados")
        stop, begin, days, timing, runs, actions, free = ([] for _ in range(7))
        for m in d.modified:
            a, b = self.oj[m.key], self.nj[m.key]
            fields = {c.field for c in m.changes}
            n0, n1, unknown = self.runs(m.key)
            if n0 != n1:
                (days if unknown or (n0 and n1) else begin if n1 else stop).append(m.key)
            elif schedule_text(a.schedule) != schedule_text(b.schedule):
                timing.append(m.key)
            if fields & _WHAT_IT_RUNS:
                runs.append(m.key)
            if any(self._actions(a, b, c.old, c.new) for c in m.changes if c.field == "ON / SHOUT"):
                actions.append(m.key)
            if a.in_conditions and not b.in_conditions and n1:
                free.append(m.key)
        add(stop, "deja de ejecutarse automáticamente", "dejan de ejecutarse automáticamente")
        add(begin, "empieza a ejecutarse automáticamente", "empiezan a ejecutarse automáticamente")
        add(days, "cambia los días en que se ejecuta", "cambian los días en que se ejecutan")
        add(timing, "cambia de horario o de planificación", "cambian de horario o de planificación")
        add(runs, "cambia lo que ejecuta (comando, máquina, usuario o variables)", "cambian lo que ejecutan (comando, máquina, usuario o variables)")
        add(actions, "cambia sus avisos o lo que hace según el resultado", "cambian sus avisos o lo que hacen según el resultado")
        out += self._dependency_headlines()
        add(free, "ya no espera a nadie y arrancará a su hora", "ya no esperan a nadie y arrancarán a su hora")
        return out


def explain_diff(d: MeshDiff) -> tuple[list[dict], dict[str, list[str]]]:
    """-> (titulares, {clave de job modificado: frases})"""
    e = _Explainer(d)
    return e.headlines(), {m.key: e.job(m) for m in d.modified}
