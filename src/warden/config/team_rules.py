"""Normas propias del equipo (CTM022), definidas en la configuración."""
from __future__ import annotations

import re
from dataclasses import dataclass, field

CHECKS = {"attribute", "condition_name", "notify_on_failure"}
SEVERITIES = {"MEDIA", "BAJA", "INFO"}
_KEYS = {"check", "attribute", "pattern", "forbidden", "severity", "reason", "folders", "jobs", "except", "min_impact"}


@dataclass
class TeamRule:
    name: str
    check: str
    attribute: str | None = None
    pattern: re.Pattern | None = None       # el valor debe cumplirlo
    forbidden: re.Pattern | None = None     # el valor no puede contenerlo
    severity: str = "BAJA"
    reason: str = ""
    folders: list[str] = field(default_factory=list)   # comodines; vacío = todos
    jobs: list[str] = field(default_factory=list)
    exceptions: list[str] = field(default_factory=list)
    min_impact: int = 0                     # solo jobs que bloquean al menos a estos si fallan


def parse_team_rules(raw: dict) -> list[TeamRule]:
    if not isinstance(raw, dict):
        raise ValueError("team_rules debe ser una lista de nombres de norma con su definición")
    out = []
    for name, d in raw.items():
        bad = lambda msg: ValueError(f"norma «{name}»: {msg}")
        if not isinstance(d, dict) or set(d) - _KEYS:
            extra = f" (sobra: {', '.join(sorted(map(str, set(d) - _KEYS)))})" if isinstance(d, dict) else ""
            raise bad(f"se admiten las claves {', '.join(sorted(_KEYS))}{extra}")
        check = d.get("check")
        if check not in CHECKS:
            raise bad(f"check debe ser {', '.join(sorted(CHECKS))}, no '{check}'")
        if (check == "attribute") != bool(d.get("attribute")):
            raise bad("attribute indica el atributo que se comprueba y solo se usa, obligatoriamente, con check: attribute")
        if check == "notify_on_failure" and (d.get("pattern") or d.get("forbidden")):
            raise bad("notify_on_failure no usa pattern ni forbidden")
        if check == "condition_name" and not (d.get("pattern") or d.get("forbidden")):
            raise bad("condition_name necesita pattern o forbidden")
        severity = str(d.get("severity", "BAJA")).upper()
        if severity not in SEVERITIES:
            raise bad("severity debe ser MEDIA, BAJA o INFO. ALTA se reserva para jobs que no pueden ejecutarse")
        lists = {}
        for k in ("folders", "jobs", "except"):
            v = d.get(k) or []
            lists[k] = [str(x) for x in (v if isinstance(v, list) else [v])]
        try:
            pattern, forbidden = (re.compile(str(d[k])) if d.get(k) else None for k in ("pattern", "forbidden"))
        except re.error as exc:
            raise bad(f"expresión regular no válida ({exc})") from None
        impact = d.get("min_impact", 0)
        if not isinstance(impact, int) or isinstance(impact, bool) or impact < 0:
            raise bad("min_impact debe ser un número de jobs")
        out.append(TeamRule(str(name), check, str(d["attribute"]).upper() if d.get("attribute") else None, pattern, forbidden,
                            severity, str(d.get("reason") or "").strip(), lists["folders"], lists["jobs"], lists["except"], impact))
    return out
