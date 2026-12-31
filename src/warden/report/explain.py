"""Explicación de cada hallazgo en lenguaje llano: qué pasa, qué consecuencias tiene y qué hacer."""
from __future__ import annotations

import re

from ..model import Finding, Schedule
from ..rules import AuditResult

# regla -> (nombre llano, explicación del grupo en una frase)
RULE_TEXT = {
    "CTM001": ("Esperan algo que nadie envía", "Jobs que esperan una condición que ningún job de la malla genera."),
    "CTM002": ("Dependen de un job que ese día no se ejecuta", "Hay días en los que el job se ejecuta pero el job del que depende no."),
    "CTM003": ("La condición llega con otra fecha", "El job anterior genera la condición, pero con una fecha distinta de la que se espera."),
    "CTM004": ("Se esperan unos a otros", "Jobs que forman un círculo de dependencias."),
    "CTM005": ("No pueden ejecutarse ningún día", "La condición que esperan no se genera ninguno de los días en que se ejecutan."),
    "CTM007": ("El horario no encaja", "El job deja de poder arrancar antes de que empiece el job del que depende."),
    "CTM008": ("Generan condiciones que nadie usa", "Condiciones que ningún job de la malla espera. Pueden ser restos antiguos o ir a otro sistema."),
    "CTM009": ("Dependen de otros sistemas", "Condiciones que llegan de fuera de esta malla. No es un error, pero si no llegan se para lo que hay detrás."),
    "CTM010": ("Hacen algo especial si fallan", "Jobs que generan condiciones cuando terminan mal. Suele ser intencionado."),
    "CTM011": ("Esperan a muchos jobs", "Puntos sensibles: cualquier retraso anterior los retrasa."),
    "CTM012": ("El nombre de la condición no cuadra", "El nombre indica un job distinto del que realmente la genera o la espera."),
    "CTM013": ("Borran condiciones de forma dudosa", "Pueden eliminar una condición que otro job todavía necesita, o son restos sin uso."),
    "CTM014": ("Código de resultado mal escrito", "Control-M no lo reconoce como estado, así que la acción puede no ejecutarse nunca."),
    "CTM015": ("Nombre de job repetido", "Varios jobs comparten nombre, lo que se presta a confusión."),
    "CTM016": ("No se ejecutan solos", "Jobs que no se planifican automáticamente: manuales, caducados o sin días asignados."),
    "CTM017": ("No se puede comprobar", "Falta información que no está en el XML, como las fechas de un calendario."),
    "CTM018": ("Dependen de sí mismos", "El job espera una condición que genera él mismo."),
    "CTM019": ("Lanzan un job que no existe", "El job ordena ejecutar otro que no está en la malla."),
    "CTM020": ("La condición de otro día no existe", "El job espera una condición de un día anterior o posterior en el que no se genera."),
    "CTM021": ("Piden más recursos de los que hay", "El job necesita más unidades de un recurso de las disponibles."),
    "CTM022": ("Normas del equipo", "Jobs que no siguen una norma definida por el equipo en la configuración."),
}


def type_text(f: Finding) -> str:
    """Nombre llano del tipo de problema; en las normas del equipo, el de la norma."""
    return f.evidence.get("norma") or RULE_TEXT[f.rule_id][0]


_DAY_PLURAL = ["domingos", "lunes", "martes", "miércoles", "jueves", "viernes", "sábados"]
_MONTHS = ["enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto", "septiembre", "octubre", "noviembre", "diciembre"]


def _join(items: list[str], last: str = "y") -> str:
    return items[0] if len(items) == 1 else f"{', '.join(items[:-1])} {last} {items[-1]}"


def _n(n: int, one: str, many: str) -> str:
    return f"{n} {one if n == 1 else many}"


def _hour(hhmm: str) -> str:
    if re.fullmatch(r"\d{4}", hhmm):
        return f"{hhmm[:2]}:{hhmm[2:]}"
    return f"{hhmm}:00" if re.fullmatch(r"\d\d", hhmm) else hhmm


def schedule_text(s: Schedule) -> str:
    """Planificación en una frase. Lo que no tiene traducción segura se deja con su valor original."""
    if not s.has_criteria:
        return "Sin días asignados: solo se ejecuta si otro job o una persona lo lanza"
    parts = []
    if s.days_cal:
        parts.append(f"los días del calendario {s.days_cal}")
    elif s.days:
        toks = [t.strip().upper() for t in s.days.split(",") if t.strip()]
        if toks == ["ALL"]:
            parts.append("todos los días")
        elif toks == ["L1"]:
            parts.append("el último día de cada mes")
        elif all(t.isdigit() for t in toks):
            parts.append(("el día " if len(toks) == 1 else "los días ") + _join(toks) + " de cada mes")
        elif all(re.fullmatch(r"\d+|L\d+", t) for t in toks):
            last = lambda t: "último" if t == "L1" else f"{t[1:]}.º por el final"
            parts.append(("el día " if len(toks) == 1 else "los días ") + _join([last(t) if t[0] == "L" else t for t in
                         sorted(toks, key=lambda t: (t[0] == "L", int(t.lstrip("L"))))]) + " de cada mes")
        else:
            parts.append(f"DAYS={s.days}")
    if s.weeks_cal:
        parts.append(f"los días del calendario semanal {s.weeks_cal}")
    elif s.weekdays:
        toks = [t.strip().upper() for t in s.weekdays.split(",") if t.strip()]
        if toks == ["ALL"]:
            parts.append("todos los días de la semana")
        elif all(re.fullmatch("[0-6]", t) for t in toks):
            nums = sorted({int(t) for t in toks}, key=lambda n: (n - 1) % 7)
            if nums == [1, 2, 3, 4, 5]:
                parts.append("de lunes a viernes")
            elif len(nums) == 7:
                parts.append("todos los días de la semana")
            else:
                parts.append("los " + _join([_DAY_PLURAL[n] for n in nums]))
        else:
            parts.append(f"WEEKDAYS={s.weekdays}")
    text = ""
    if len(parts) == 2:
        text = (f"{parts[0]}, solo si además es {parts[1].removeprefix('de ').removeprefix('los ')}" if s.days_and_or == "A" and not s.weeks_cal and s.weekdays
                and re.fullmatch(r"[0-6](,[0-6])*", s.weekdays.replace(" ", "")) else f"{parts[0]} {'y a la vez' if s.days_and_or == 'A' else 'y también'} {parts[1]}")
    elif parts:
        text = parts[0]
    months = [i for i in range(1, 13) if s.months.get(i)]
    if text and 0 < len(months) < 12:
        text += ", solo en " + _join([_MONTHS[m - 1] for m in months])
    elif text and not months:
        text += ", pero con todos los meses desactivados"
    if s.date:
        toks = [t.strip() for t in s.date.split(",")]
        fixed = _join([f"{int(t[2:])} de {_MONTHS[int(t[:2]) - 1]}" if re.fullmatch(r"(0[1-9]|1[0-2])\d\d", t) else t for t in toks])
        text = f"el {fixed}" if not months or not text else f"{text}, y el {fixed}"
    if s.rule_calendars:
        text = (f"{text}, " if text else "") + ("y según" if text else "según") + f" el calendario {', '.join(s.rule_calendars)}"
    if s.conf_cal:
        text += f", solo si el día está en el calendario {s.conf_cal}"
    if s.time_from:
        text += f", a partir de las {_hour(s.time_from)}"
    if s.time_to and s.time_to != ">":
        text += f", hasta las {_hour(s.time_to)}"
    if s.cyclic:
        text += ". Se repite varias veces al día"
    if s.confirm:
        text += ". Necesita confirmación manual"
    return text[:1].upper() + text[1:]


_EFFECTS = {
    "CTM011": "Si uno de los jobs anteriores se retrasa o falla, este se para.",
    "CTM012": "Confunde al mantener la malla, y la dependencia podría no ser la que se quería.",
    "CTM014": "La acción prevista puede no ejecutarse nunca.",
    "CTM016": "Si debería ejecutarse, no lo está haciendo.",
    "CTM017": "No sabemos si hay un problema: hay que revisarlo a mano.",
    "CTM019": "Ese proceso no se lanzará.",
}


def _effect(result: AuditResult, f: Finding) -> str:
    """Consecuencia. Solo se afirma lo que la auditoría ha calculado."""
    if f.evidence.get("external"):
        return f"Si la condición no llega, {_n(f.total_impact, 'job no podrá', 'jobs no podrán')} ejecutarse."
    if f.rule_id == "CTM022":
        return "No significa que vaya a fallar: no sigue una norma del equipo." + (f" Motivo de la norma: {f.evidence['motivo']}" if f.evidence.get("motivo") else "")
    if f.severity.value != "ALTA" and not f.is_root_cause:
        if f.rule_id in _EFFECTS and not (f.rule_id == "CTM019" and f.severity.value == "INFO"):
            return _EFFECTS[f.rule_id]
        return {
            "MEDIA": "No está demostrado que falle, pero puede hacerlo según cómo se opere la malla.",
            "BAJA": "No impide que se ejecute nada. Corregirlo hace la malla más fácil de mantener.",
            "INFO": "Ninguna por sí mismo. Es información de contexto.",
        }.get(f.severity.value, "")
    if f.evidence.get("subordinado_a"):
        return ("Este job ya está bloqueado por otro problema anterior de la cadena. Cuando se corrija aquel, este seguirá "
                "impidiendo que se ejecute.")
    runs = "no se ejecutará" if f.severity.value == "ALTA" else "puede quedarse sin ejecutar"
    if f.dates_total and f.rule_id != "CTM005":
        runs += " esos días"
    if f.total_impact:
        return f"El job {runs}, y tampoco {_n(f.total_impact, 'job que va detrás', 'jobs que van detrás')}."
    return f"El job {runs}. Ningún otro job queda bloqueado por ello."


def explain(result: AuditResult, f: Finding) -> dict:
    """-> {head, what, effect, do}. `head` se lee sin contexto; el resto son frases completas."""
    jobs = result.workspace.jobs
    name = lambda k: jobs[k].job_name if k in jobs else k
    j, c, e = f.job_name or "", f.condition or "", f.evidence
    job = jobs.get(f.job or "")
    prods = list(dict.fromkeys(name(p) for p in f.producers if p != f.job))
    prod = _join(prods[:3], "o") + (f" (y {len(prods) - 3} más)" if len(prods) > 3 else "") if prods else ""
    head, what, do = f.title, f.description, f.recommendation or ""

    def when(p: str) -> str:
        if p not in jobs:
            return ""
        text = schedule_text(jobs[p].schedule)
        return f"{jobs[p].job_name}: {text[:1].lower()}{text[1:]}"

    if f.rule_id == "CTM001":
        head = f"{j} espera una condición que nadie genera"
        what = f"Para arrancar, {j} necesita la condición {c}. Ningún job de la malla la genera."
        if e.get("alternativas_or"):
            what += f" Puede arrancar igualmente con otra: {_join(e['alternativas_or'][:3], 'o')}."
        similar, named = e.get("condiciones_parecidas") or [], e.get("productor_segun_nombre")
        if similar:
            do = f"Comprueba si se ha renombrado: existe {similar[0]}, que es muy parecida. Si es la correcta, cámbiala en {j}."
        elif named and e.get("productor_segun_nombre_existe"):
            do = f"Por el nombre, debería generarla {c.split(result.config.naming_separator)[0]}. Ese job existe pero no la genera: revisa sus condiciones de salida."
        elif named:
            do = f"Por el nombre, la genera {c.split(result.config.naming_separator)[0]}, que no está en esta malla. Confirma si existe en otro sistema."
        else:
            do = "Averigua quién debería generarla."
        do += (" Si llega de otro sistema o se añade a mano, decláralo en external_conditions (config/controlm_rules.yaml) "
               "y dejará de salir como problema.")
    elif f.rule_id in ("CTM002", "CTM003", "CTM005", "CTM020"):
        total, bad, kind = e.get("fechas_planificadas", 0), e.get("fechas_fallidas", 0), e.get("clasificacion")
        always = f.rule_id == "CTM005"
        reason = {"CTM002": f"{prod} no se ejecuta esos días",
                  "CTM003": f"{prod} la genera con otra fecha",
                  "CTM020": f"es de otro día, y ese día {prod} no se ejecuta"}.get(kind, "nadie la genera para esa fecha")
        head = f"{j} no puede ejecutarse ningún día" if always else f"{j} se queda esperando {_n(bad, 'día', 'días')}"
        what = (f"{j} está planificado {_n(total, 'día', 'días')} del periodo analizado y "
                f"{'en ninguno' if always else f'en {bad} de ellos no'} recibe la condición que espera: {reason}.")
        lines = [when(k) for k in dict.fromkeys([f.job, *f.producers[:3]]) if k]
        what += "\n• " + "\n• ".join(x for x in lines if x)
        do = {"CTM002": f"Decide cuál es el calendario correcto: haz que {j} se ejecute solo los días en que lo hace {prod}, "
                        "o quita la dependencia si esos días no la necesita.",
              "CTM003": f"Haz que la fecha (ODATE) de la condición sea la misma en {j} y en {prod}.",
              "CTM020": f"Revisa si {j} debe esperar la condición de otro día (PREV/NEXT) y cuándo se ejecuta {prod}."}.get(kind, do)
    elif f.rule_id == "CTM004":
        names = _join([x.split(" [")[0] for x in e.get("ciclo", [])]) if e.get("ciclo") else j
        head = f"{names} se esperan entre sí"
        what = f"{names} forman un círculo: cada uno espera a que termine otro."
        what += (" Existe un camino alternativo que lo rompe, así que pueden ejecutarse." if e.get("tiene_salida")
                 else " Ninguno puede arrancar.")
        do = "Elimina la dependencia que cierra el círculo."
    elif f.rule_id == "CTM007" and job:
        head = f"{j} deja de poder arrancar antes de que empiece el job anterior"
        what = f"{j} solo puede arrancar hasta las {_hour(job.time_to or '')}, pero espera a {prod}, que empieza más tarde."
        do = f"Amplía la hora límite de {j} o adelanta {prod}."
    elif f.rule_id == "CTM008":
        broken = e.get("consumidor_indicado_existe") or []
        head = f"{j} genera condiciones que nadie espera"
        n = len(e.get("sin_consumidor_locales", [])) + len(e.get("sin_consumidor_externas", []))
        what = f"{j} genera {_n(n, 'condición que ningún job espera', 'condiciones que ningún job espera')} en esta malla."
        if broken:
            what += " " + ("Su nombre" if n == 1 else f"El nombre de {len(broken)} de ellas") + " apunta a un job que sí existe pero no la espera: puede ser una dependencia perdida."
        do = "Comprueba si la usa otro sistema. Si no, elimínala."
    elif f.rule_id == "CTM009":
        head = f"{_n(len(f.consumers), 'job depende', 'jobs dependen')} de {c}"
        if not e.get("external"):
            what, do = f.description, f.recommendation or ""
        else:
            what = f"La condición {c} llega de otro sistema. Desde esta malla no se puede comprobar si llegará."
            do = "Vigila su llegada. Si es crítica, añade un aviso por retraso en el job que la espera."
    elif f.rule_id == "CTM010":
        head = f"{j} genera condiciones cuando falla"
        what = f"Si {j} termina mal, genera igualmente: {', '.join(x.split(' (')[0] for x in e.get('condiciones', [])[:4])}."
        do = "Confirma que es lo que se quiere: normalmente sirve para que la cadena continúe aunque falle."
    elif f.rule_id == "CTM011":
        head = f"{j} espera a {e.get('predecesores', 0)} jobs"
        what = f"{j} no arranca hasta recibir {e.get('fan_in')} condiciones de {e.get('predecesores')} jobs. Si uno se retrasa, este también."
        do = "Revisa si todas son necesarias."
    elif f.rule_id == "CTM012":
        n = len(e.get("inconsistencias", []))
        head = f"{j} tiene {_n(n, 'condición con un nombre que no cuadra', 'condiciones con un nombre que no cuadra')}"
        what = "El nombre indica un job distinto del que la usa:\n• " + "\n• ".join(e.get("inconsistencias", [])[:4])
        do = "Suele venir de copiar o renombrar jobs. Confirma que la dependencia es la correcta y renombra la condición."
    elif f.rule_id == "CTM014":
        head = f"{j} usa un código que Control-M no reconoce: {e.get('code')}"
        what = (f"La acción solo se ejecuta si el resultado es «{e.get('code')}», que no es un estado válido. Control-M lo busca "
                "como texto en la salida del job, así que puede no cumplirse nunca.")
        do = "Si querías decir «si falla», escribe NOTOK. Si buscabas ese texto en la salida, es correcto."
    elif f.rule_id == "CTM015":
        head = f"Hay {len(f.producers)} jobs llamados {j}"
        what = "Están en: " + ", ".join(sorted({jobs[k].folder for k in f.producers if k in jobs})) + "."
    elif f.rule_id == "CTM016":
        head = f"{j} no se ejecuta automáticamente"
        what = "Motivo: " + "; ".join(e.get("motivos", [])) + "."
    elif f.rule_id == "CTM017":
        head = f"No se puede comprobar cuándo se ejecuta {j}" if "Condiciones afectadas" not in f.description else f"No se puede comprobar si {j} recibe lo que espera"
        do = "Define el calendario que falta en config/controlm_rules.yaml, o revísalo a mano."
    elif f.rule_id == "CTM018":
        head = f"{j} depende de sí mismo"
        what = f"{j} espera la condición {c}, que genera él mismo."
        what += (f" También la genera {prod}, así que puede arrancar." if f.severity.value == "BAJA" else
                 " Nadie más la genera, así que no puede arrancar." if f.severity.value == "ALTA" else
                 " Es la de otro día: cada ejecución espera a la anterior.")
        do = "Quita la condición de una de las dos listas, o corrige su nombre." if f.severity.value != "INFO" else "Confirma que es lo que se quiere."
    elif f.rule_id == "CTM019":
        target = e.get("job_destino") or "*"
        head = f"{j} lanza {target if target != '*' else 'el folder ' + e.get('folder_destino', '')}, que no está en la malla"
        if f.severity.value == "MEDIA":
            what = f"{j} da la orden de ejecutar {target if target != '*' else 'todos los jobs'} del folder {e.get('folder_destino')}, pero ahí no existe."
        do = "Si se eliminó o cambió de nombre, corrige la orden en este job o quítala. Si está en otra malla, audita los dos XML juntos."
    return {"head": head, "what": what, "effect": _effect(result, f), "do": do}
