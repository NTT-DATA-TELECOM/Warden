"""Evaluación determinista de criterios de planificación de Control-M.

Cada evaluación devuelve PlanState más un motivo. Toda expresión no soportada produce UNKNOWN,
nunca FALSE: la regla fundamental es no inventar.

Semántica implementada (Control-M/Server, folders regulares):
  DAYS        ALL | n | Ln (n-ésimo día desde el final, L1 = último) | -n / -Ln (exclusión)
              Un día inexistente en el mes (31 en abril) no planifica.
  WEEKDAYS    ALL | 0..6 (0 = domingo) | -n (exclusión)
              DnWm: según simulation.week_of_month; si no se configura -> UNKNOWN.
              Dn, >n, <n, +n y similares requieren semántica no confirmada -> UNKNOWN.
  DAYS_AND_OR O: DAYS o WEEKDAYS. A: ambos. Si solo uno está informado se usa ese.
  Meses       JAN..DEC aplican a DAYS/WEEKDAYS.
  DATE        Lista de MMDD; independiente de los meses.
  ACTIVE_FROM / ACTIVE_TILL  fuera del periodo -> no planificado.
  DAYSCAL / WEEKSCAL  con DAYS / WEEKDAYS vacío o ALL: los días del calendario definido en la configuración.
              Combinados con otros valores, o sin definir -> UNKNOWN.
  CONFCAL     además, la fecha debe estar en ese calendario (solo sin SHIFT).
  RULE_BASED_CALENDARS  sus días se suman (relación O) o se exigen (relación A) a los criterios del job.
  SHIFT       solo es relevante con CONFCAL; con 'Ignore Job' o sin CONFCAL no altera nada.
"""
from __future__ import annotations

import calendar
import re
from datetime import date, datetime

from ..config import AuditConfig
from ..model import PlanState, Schedule

_TOKEN_DAY = re.compile(r"^(-)?(L)?(\d{1,2})$")
_TOKEN_WD = re.compile(r"^(-)?([0-6])$")
_TOKEN_DW = re.compile(r"^D([0-6])W([1-6])$")


class _Unknown(Exception):
    pass


def _parse_day_tokens(expr: str) -> tuple[bool, list[tuple[bool, int]], list[tuple[bool, int]]]:
    """-> (all, incluidos[(es_L, n)], excluidos[(es_L, n)])"""
    expr = expr.strip().upper()
    if expr == "ALL":
        return True, [], []
    inc, exc = [], []
    for tok in expr.split(","):
        tok = tok.strip()
        if not tok:
            continue
        m = _TOKEN_DAY.match(tok)
        if not m:
            raise _Unknown(f"DAYS='{expr}': token '{tok}' no soportado")
        neg, is_last, n = bool(m.group(1)), bool(m.group(2)), int(m.group(3))
        if n < 1 or n > 31:
            raise _Unknown(f"DAYS='{expr}': día fuera de rango '{tok}'")
        (exc if neg else inc).append((is_last, n))
    return (not inc and bool(exc)), inc, exc


def _parse_weekday_tokens(expr: str) -> tuple[bool, set[int], set[int], set[tuple[int, int]]]:
    """-> (all, incluidos, excluidos, {(día, semana)})"""
    expr = expr.strip().upper()
    if expr == "ALL":
        return True, set(), set(), set()
    inc, exc, nth = set(), set(), set()
    for tok in expr.split(","):
        tok = tok.strip()
        if not tok:
            continue
        m = _TOKEN_DW.match(tok)
        if m:
            nth.add((int(m.group(1)), int(m.group(2))))
            continue
        m = _TOKEN_WD.match(tok)
        if not m:
            raise _Unknown(f"WEEKDAYS='{expr}': token '{tok}' no soportado")
        (exc if m.group(1) else inc).add(int(m.group(2)))
    return (not inc and not nth and bool(exc)), inc, exc, nth


def _day_matches(d: date, items: list[tuple[bool, int]]) -> bool:
    last = calendar.monthrange(d.year, d.month)[1]
    for is_last, n in items:
        target = last - n + 1 if is_last else n
        if target == d.day and 1 <= target <= last:
            return True
    return False


def _cm_weekday(d: date) -> int:
    """Control-M: 0 = domingo ... 6 = sábado."""
    return (d.weekday() + 1) % 7


def _parse_yyyymmdd(value: str) -> date | None:
    try:
        return datetime.strptime(value.strip(), "%Y%m%d").date()
    except ValueError:
        return None


def _and(a: bool | None, b: bool | None) -> bool | None:
    return False if a is False or b is False else (None if a is None or b is None else True)


def _or(a: bool | None, b: bool | None) -> bool | None:
    return True if a or b else (None if a is None or b is None else False)


class CompiledSchedule:
    """Planificación precompilada para evaluar muchas fechas rápidamente."""

    def __init__(self, s: Schedule, config: AuditConfig | None = None) -> None:
        self.s = s
        self.config = config or AuditConfig()
        self.static_unknown: str | None = None
        self.days = self.weekdays = None
        self.dates: set[tuple[int, int]] = set()
        try:
            if s.days:
                self.days = _parse_day_tokens(s.days)
            if s.weekdays:
                self.weekdays = _parse_weekday_tokens(s.weekdays)
                if self.weekdays[3] and not self.config.week_of_month:
                    raise _Unknown(f"WEEKDAYS='{s.weekdays}': falta indicar simulation.week_of_month en la configuración")
            if s.date:
                for tok in s.date.split(","):
                    tok = tok.strip()
                    if len(tok) != 4 or not tok.isdigit():
                        raise _Unknown(f"DATE='{s.date}' no soportado")
                    self.dates.add((int(tok[:2]), int(tok[2:])))
            if s.days_cal and self.days and (s.days or "").strip().upper() != "ALL":
                raise _Unknown(f"DAYS='{s.days}' combinado con DAYSCAL no está soportado")
            if s.weeks_cal and self.weekdays and (s.weekdays or "").strip().upper() != "ALL":
                raise _Unknown(f"WEEKDAYS='{s.weekdays}' combinado con WEEKSCAL no está soportado")
            if s.conf_cal and (s.shift or "Ignore Job").strip().lower() != "ignore job":
                raise _Unknown(f"CONFCAL con SHIFT='{s.shift}' no está soportado")
        except _Unknown as exc:
            self.static_unknown = str(exc)
        self.active_from = _parse_yyyymmdd(s.active_from) if s.active_from else None
        self.active_till = _parse_yyyymmdd(s.active_till) if s.active_till else None
        if (s.active_from and not self.active_from) or (s.active_till and not self.active_till):
            self.static_unknown = self.static_unknown or "ACTIVE_FROM/ACTIVE_TILL con formato no soportado"
        names = [n for n in (s.days_cal, s.weeks_cal, s.conf_cal, *s.rule_calendars) if n]
        undefined = [n for n in names if n not in self.config.calendars]
        self.calendar_reason = ("calendario sin definir en la configuración: " + ", ".join(undefined) if undefined
                                else "la definición de " + ", ".join(names) + " no cubre ese año")

    @property
    def uncertain(self) -> bool:
        """No se puede recorrer su calendario con certeza (para PREV/NEXT)."""
        return self.static_unknown is not None

    def _in_calendar(self, name: str, d: date) -> bool | None:
        cal = self.config.calendars.get(name)
        return cal.contains(d) if cal else None

    def _nth_weekday(self, d: date, n: int, week: int) -> bool:
        if _cm_weekday(d) != n:
            return False
        if self.config.week_of_month == "occurrence":
            return (d.day - 1) // 7 + 1 == week
        offset = (_cm_weekday(d.replace(day=1)) - (self.config.week_start or 0)) % 7
        return (d.day - 1 + offset) // 7 + 1 == week

    def _own_criteria(self, d: date) -> tuple[bool | None, str]:
        s = self.s
        if (d.month, d.day) in self.dates:
            return True, f"DATE={s.date}"
        by_days, by_week = self.days is not None or bool(s.days_cal), self.weekdays is not None or bool(s.weeks_cal)
        if not by_days and not by_week:
            return False, f"DATE={s.date} no coincide" if s.date else "sin criterio propio"
        month_flag = s.months.get(d.month)
        if month_flag is None:
            return None, "flag de mes ausente"
        if not month_flag:
            if s.days_cal or s.weeks_cal:
                return None, "calendario combinado con meses desactivados"
            return False, "mes no seleccionado"
        checks: list[bool | None] = []
        if by_days:
            if s.days_cal:
                checks.append(self._in_calendar(s.days_cal, d))
            else:
                all_, inc, exc = self.days
                checks.append((all_ or _day_matches(d, inc)) and not _day_matches(d, exc))
        if by_week:
            if s.weeks_cal:
                checks.append(self._in_calendar(s.weeks_cal, d))
            else:
                all_, inc, exc, nth = self.weekdays
                wd = _cm_weekday(d)
                checks.append((all_ or wd in inc or any(self._nth_weekday(d, n, w) for n, w in nth)) and wd not in exc)
        ok = checks[0] if len(checks) == 1 else (_and if s.days_and_or == "A" else _or)(*checks)
        return ok, "criterios cumplidos" if ok else (self.calendar_reason if ok is None else "criterios no cumplidos")

    def evaluate(self, d: date) -> tuple[PlanState, str]:
        s = self.s
        if self.static_unknown:
            return PlanState.UNKNOWN, self.static_unknown
        if not s.has_criteria:
            return PlanState.NOT_PLANNED, "sin criterio de planificación (no se ordena automáticamente)"
        if self.active_from and self.active_till and self.active_from > self.active_till:
            # Periodo inverso: Control-M lo interpreta como inactivo entre ambas fechas.
            if self.active_till < d < self.active_from:
                return PlanState.NOT_PLANNED, "fuera del periodo activo"
        else:
            if self.active_from and d < self.active_from:
                return PlanState.NOT_PLANNED, f"antes de ACTIVE_FROM={s.active_from}"
            if self.active_till and d > self.active_till:
                return PlanState.NOT_PLANNED, f"después de ACTIVE_TILL={s.active_till}"
        ok, why = self._own_criteria(d)
        if s.rule_calendars:
            rbc: bool | None = False
            for name in s.rule_calendars:
                rbc = _or(rbc, self._in_calendar(name, d))
            own = bool(s.days or s.weekdays or s.date or s.days_cal or s.weeks_cal)
            if (s.rbc_relationship or "O").upper() == "A":
                ok = _and(ok, rbc) if own else rbc
            else:
                ok = _or(ok, rbc)
            why = self.calendar_reason if ok is None else why
        if s.conf_cal:
            ok = _and(ok, self._in_calendar(s.conf_cal, d))
            why = self.calendar_reason if ok is None else why
        return {True: PlanState.PLANNED, False: PlanState.NOT_PLANNED, None: PlanState.UNKNOWN}[ok], why
