"""CTM022: normas propias del equipo. No indican que un job vaya a fallar, sino que no sigue lo acordado."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from fnmatch import fnmatchcase

from ..config.team_rules import TeamRule
from ..model import ControlMJob, Severity
from .base import AuditContext, rule

# Su valor puede contener datos sensibles: no se copia al hallazgo.
_HIDDEN_VALUES = {"CMDLINE"}
_NOTICES = {"DOMAIL", "DOSHOUT", "DOREMEDY"}


@dataclass
class NormResult:
    rule: TeamRule
    checked: int = 0
    failed: list[str] = field(default_factory=list)


def covers_any_failure(code: str | None) -> bool:
    """El código ON se cumple siempre que el job falla. «COMPSTAT EQ 3» o un texto de la salida solo cubren un caso."""
    c = " ".join((code or "").upper().split())
    return c in ("NOTOK", "*") or bool(re.fullmatch(r"COMPSTAT (NE 0|GT 0|GE 1|EQ ANY)", c))


def failure_notice(job: ControlMJob) -> tuple[bool, list[str]]:
    """-> (avisa siempre que falla, casos concretos en los que avisa)."""
    if any((s.get("WHEN") or "").upper() == "NOTOK" for s in job.shouts):
        return True, []
    partial = []
    for a in job.conditional_actions:
        if not any(o["type"] in _NOTICES for o in a.other_actions) or (a.code or "").strip().upper() == "OK":
            continue
        if covers_any_failure(a.code) and (a.stmt or "*").strip() in ("", "*"):
            return True, []
        partial.append(a.code or "?")
    return False, partial


def _breaks(value: str, r: TeamRule) -> bool:
    return bool((r.pattern and not r.pattern.search(value)) or (r.forbidden and r.forbidden.search(value)))


def _problem(job: ControlMJob, r: TeamRule) -> tuple[str, str] | None:
    """-> (qué pasa, qué hacer), o None si la cumple."""
    n = job.job_name
    if r.check == "notify_on_failure":
        ok, partial = failure_notice(job)
        if ok:
            return None
        some = f" Solo avisa en casos concretos: {', '.join(partial[:3])}." if partial else ""
        return f"Si {n} termina mal, no envía ningún aviso.{some}", "Añade un aviso (correo o SHOUT) para cuando termine NOTOK."
    if r.check == "condition_name":
        bad = sorted({c.name for c in (*job.out_conditions, *job.do_conditions) if c.is_add and _breaks(c.name, r)})
        if not bad:
            return None
        more = f" y {len(bad) - 3} más" if len(bad) > 3 else ""
        return (f"{n} genera condiciones cuyo nombre no sigue la norma: {', '.join(bad[:3])}{more}.",
                "Cambia el nombre de la condición aquí y en los jobs que la esperan.")
    value = (job.attributes.get(r.attribute) or "").strip()
    if not value:
        # Sin pattern se exige que tenga valor; con forbidden, un valor vacío no lo incumple.
        return None if r.forbidden and not r.pattern else (f"{n} no tiene informado {r.attribute}.", f"Informa {r.attribute} en la definición del job.")
    if not _breaks(value, r):
        return None
    shown = "" if r.attribute in _HIDDEN_VALUES else f" («{value[:120]}»)"
    return f"El valor de {r.attribute} en {n}{shown} no sigue la norma.", f"Corrige {r.attribute} en la definición del job."


def _applies(ctx: AuditContext, key: str, job: ControlMJob, r: TeamRule) -> bool:
    match = lambda text, globs: any(fnmatchcase(text, g) for g in globs)
    if job.synthetic or ctx.excluded(key, "CTM022") or match(job.job_name, r.exceptions):
        return False
    if (r.folders and not match(job.folder, r.folders)) or (r.jobs and not match(job.job_name, r.jobs)):
        return False
    if r.check == "notify_on_failure" and (job.task_type or "").strip().lower() == "dummy":
        return False    # no ejecuta nada, así que no falla
    if r.min_impact:
        from ..analysis.whatif import blocked_by_failure
        impacts = ctx.cache.setdefault("failure_impact", {})
        if key not in impacts:
            impacts[key] = len(blocked_by_failure(ctx.graph, key))
        return impacts[key] >= r.min_impact
    return True


@rule("CTM022")
def team_rules(ctx: AuditContext):
    """Jobs que no siguen las normas definidas en team_rules."""
    findings, results = [], []
    for r in ctx.config.team_rules:
        res = NormResult(r)
        for key, job in ctx.ws.jobs.items():
            if not _applies(ctx, key, job, r):
                continue
            res.checked += 1
            problem = _problem(job, r)
            if problem is None:
                continue
            res.failed.append(key)
            what, fix = problem
            findings.append(ctx.finding(
                "CTM022", Severity(r.severity), f"{job.job_name} no cumple la norma «{r.name}»", what, key,
                identity=f"{r.name}|{key}", recommendation=fix, evidence={"norma": r.name, "motivo": r.reason}))
        results.append(res)
    ctx.cache["norms"] = results
    return findings
