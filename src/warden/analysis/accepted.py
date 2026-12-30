"""Hallazgos aceptados: problemas conocidos que el equipo ha decidido asumir hasta una fecha.

Un hallazgo aceptado no desaparece: se marca, se cuenta aparte y no activa --fail-on. Al caducar vuelve a
contar como los demás.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

import yaml

from ..config.loader import DEFAULT_CONFIG_PATH
from ..rules import AuditResult

DEFAULT_ACCEPTED_PATH = DEFAULT_CONFIG_PATH.with_name("accepted_findings.yaml")


class AcceptedError(Exception):
    """El fichero de aceptados no es válido."""


@dataclass(frozen=True)
class Acceptance:
    id: str
    reason: str
    owner: str
    expires: date


@dataclass
class AcceptedReport:
    applied: list[Acceptance] = field(default_factory=list)
    expired: list[Acceptance] = field(default_factory=list)      # el hallazgo sigue existiendo y vuelve a contar
    not_found: list[Acceptance] = field(default_factory=list)    # corregido, o de otra malla


def load_accepted(path: Path | None = None) -> list[Acceptance]:
    p = path or DEFAULT_ACCEPTED_PATH
    if not p.is_file():
        if path is not None:
            raise AcceptedError(f"No existe el fichero de hallazgos aceptados: {p}")
        return []
    try:
        raw = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
    except (yaml.YAMLError, OSError, ValueError) as exc:
        raise AcceptedError(f"{p}: no se puede leer ({exc})") from exc
    items = raw.get("accepted") if isinstance(raw, dict) else None
    if items is None and isinstance(raw, dict) and set(raw) <= {"accepted"}:
        return []
    if not isinstance(items, list):
        raise AcceptedError(f"{p}: se espera una lista 'accepted'")
    out: dict[str, Acceptance] = {}
    for n, it in enumerate(items, 1):
        if not isinstance(it, dict):
            raise AcceptedError(f"{p}: la entrada {n} no tiene los campos id, reason, owner y expires")
        missing = [k for k in ("id", "reason", "owner", "expires") if not str(it.get(k) or "").strip()]
        if missing:
            raise AcceptedError(f"{p}: a la entrada {n} ({it.get('id', 'sin id')}) le falta: {', '.join(missing)}")
        try:
            expires = date.fromisoformat(str(it["expires"]))
        except ValueError:
            raise AcceptedError(f"{p}: entrada {n}: expires debe ser AAAA-MM-DD, no '{it['expires']}'") from None
        fid = str(it["id"]).strip()
        if fid in out:
            raise AcceptedError(f"{p}: el hallazgo {fid} está repetido")
        out[fid] = Acceptance(fid, str(it["reason"]).strip(), str(it["owner"]).strip(), expires)
    return list(out.values())


def apply_accepted(result: AuditResult, items: list[Acceptance], today: date) -> AcceptedReport:
    """Marca los hallazgos aceptados. La fecha de caducidad es el último día en que la aceptación vale."""
    report = AcceptedReport()
    by_id = {f.id: f for f in result.findings}
    for a in items:
        f = by_id.get(a.id)
        if f is None:
            report.not_found.append(a)
        elif a.expires < today:
            report.expired.append(a)
        else:
            f.accepted = {"reason": a.reason, "owner": a.owner, "expires": a.expires.isoformat()}
            report.applied.append(a)
    # El CTM006 solo resume el impacto de su causa: sigue su misma suerte.
    for f in result.findings:
        cause = by_id.get(f.evidence.get("causa", ""))
        if f.rule_id == "CTM006" and f.accepted is None and cause is not None and cause.accepted:
            f.accepted = {**cause.accepted, "via": cause.id}
    return report


def pending_causes(result: AuditResult) -> list:
    """Hallazgos ALTA sin aceptar que hay que resolver: causas raíz y los que cuelgan de una causa ya aceptada."""
    by_id = {f.id: f for f in result.findings}
    out = []
    for f in result.findings:
        if f.severity.value != "ALTA" or f.accepted or f.rule_id == "CTM006":
            continue
        parent = by_id.get(f.evidence.get("subordinado_a", ""))
        if f.is_root_cause or (parent is not None and parent.accepted):
            out.append(f)
    return out
