"""Ranking de jobs críticos: cuántos jobs se bloquean si cada uno falla."""
from __future__ import annotations

from dataclasses import dataclass

from ..model import ControlMJob
from ..rules import AuditResult
from .whatif import blocked_by_failure, recovers_from_failure


@dataclass
class JobImpact:
    key: str
    blocked: set[str]
    direct: int
    reactions: list[str]     # qué ocurre si falla: aviso, acción, relanzamiento...

    @property
    def total(self) -> int:
        return len(self.blocked)

    @property
    def unattended(self) -> bool:
        """Ni SHOUT ni ON NOTOK: si falla, la definición del job no avisa ni reacciona."""
        return not self.reactions


def failure_reactions(job: ControlMJob) -> list[str]:
    out = []
    # LATESUB, EXECTIME y similares avisan de retrasos, no de fallos.
    if any((s.get("WHEN") or "").upper() == "NOTOK" for s in job.shouts):
        out.append("SHOUT NOTOK")
    notok = [a for a in job.conditional_actions if (a.code or "").strip().upper() == "NOTOK"]
    if notok:
        kinds = {o["type"] for a in notok for o in a.other_actions}
        kinds |= {"DOCOND" for a in notok if a.do_conditions} | {"DOFORCEJOB" for a in notok if a.force_jobs}
        kinds |= {f"DOACTION {x}" for a in notok for x in a.do_actions}
        out.append("ON NOTOK" + (f" ({', '.join(sorted(kinds))})" if kinds else ""))
    return out


def job_impacts(result: AuditResult) -> dict[str, JobImpact]:
    g = result.graph
    out = {}
    for key, job in result.workspace.jobs.items():
        blocked = set() if recovers_from_failure(job) else blocked_by_failure(g, key)
        out[key] = JobImpact(key, blocked, len(g.split_impact({key}, blocked)[0]), failure_reactions(job))
    return out


def critical_jobs(result: AuditResult, impacts: dict[str, JobImpact]) -> list[JobImpact]:
    rows = [i for i in impacts.values() if i.total >= result.config.critical_job_impact]
    return sorted(rows, key=lambda i: (-i.total, i.key))
