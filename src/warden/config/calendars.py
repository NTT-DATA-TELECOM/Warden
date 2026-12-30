"""Calendarios definidos por el usuario: el XML solo contiene su nombre, no sus fechas."""
from __future__ import annotations

import calendar
from dataclasses import dataclass, field
from datetime import date

_KEYS = {"dates", "workday_of_month", "holidays"}


@dataclass
class CalendarDef:
    """Días en que un calendario está activo.

    dates             lista de fechas. Un año sin ninguna fecha se considera no informado.
    workday_of_month  n-ésimo día laborable del mes (lunes a viernes); -1 es el último.
    holidays          otro calendario cuyas fechas no son laborables.
    """
    name: str
    dates: set[date] = field(default_factory=set)
    workdays: list[int] = field(default_factory=list)
    holidays: "CalendarDef | None" = None

    def contains(self, d: date) -> bool | None:
        """True / False, o None si la definición no cubre ese año."""
        if not self.workdays:
            return d in self.dates if any(x.year == d.year for x in self.dates) else None
        days = []
        for n in range(1, calendar.monthrange(d.year, d.month)[1] + 1):
            x = date(d.year, d.month, n)
            if x.weekday() >= 5:
                continue
            free = self.holidays.contains(x) if self.holidays else False
            if free is None:
                return None
            if not free:
                days.append(x)
        return any(-len(days) <= (n - 1 if n > 0 else n) < len(days) and days[n - 1 if n > 0 else n] == d for n in self.workdays)


def parse_calendars(raw: dict) -> dict[str, CalendarDef]:
    if not isinstance(raw, dict):
        raise ValueError("calendars debe ser una lista de nombres con su definición")
    out: dict[str, CalendarDef] = {}
    for name, d in raw.items():
        if not isinstance(d, dict) or not d or set(d) - _KEYS:
            raise ValueError(f"calendario {name}: se admiten las claves {', '.join(sorted(_KEYS))}")
        if ("dates" in d) == ("workday_of_month" in d):
            raise ValueError(f"calendario {name}: indica dates o workday_of_month (uno de los dos)")
        try:
            dates = {date.fromisoformat(str(x)) for x in d.get("dates") or []}
        except ValueError:
            raise ValueError(f"calendario {name}: las fechas deben ser AAAA-MM-DD") from None
        wd = d.get("workday_of_month") or []
        wd = [int(x) for x in (wd if isinstance(wd, list) else [wd])]
        if "workday_of_month" in d and (not wd or 0 in wd):
            raise ValueError(f"calendario {name}: workday_of_month debe ser 1, 2... o -1, -2...")
        out[str(name)] = CalendarDef(str(name), dates, wd)
    for name, d in raw.items():
        if d.get("holidays"):
            h = out.get(str(d["holidays"]))
            if h is None or h.workdays:
                raise ValueError(f"calendario {name}: holidays debe ser el nombre de otro calendario definido con dates")
            out[str(name)].holidays = h
    return out
