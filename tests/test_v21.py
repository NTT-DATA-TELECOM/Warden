"""v2.1: calendarios, condiciones de folder, recursos, dependencias que sobran, histórico, Excel y textos."""
import csv
import json
import zipfile
from datetime import date
from xml.etree import ElementTree as ET

import pytest
from conftest import by_rule, job, xml

from warden import cli
from warden.analysis.history import HISTORY_FILE
from warden.analysis.redundant import redundant_dependencies
from warden.analysis.resources import shared_resources
from warden.config import load_config
from warden.config.calendars import parse_calendars
from warden.config.loader import AuditConfig
from warden.model import PlanState, Schedule
from warden.report.explain import RULE_TEXT, explain, schedule_text
from warden.rules import RULES
from warden.scheduler.calendar_rules import CompiledSchedule

YES, NO, UNK = PlanState.PLANNED, PlanState.NOT_PLANNED, PlanState.UNKNOWN
MONTHS = {m: True for m in range(1, 13)}


def plan(d, config=None, **kw):
    return CompiledSchedule(Schedule(months=MONTHS, **kw), config).evaluate(d)[0]


def cfg(calendars=None, **kw):
    return AuditConfig(calendars=parse_calendars(calendars or {}), **kw)


# ---------------------------------------------------------------- calendarios
CALS = {"FEST": {"dates": ["2027-01-01", "2027-01-06"]}, "LAB1": {"workday_of_month": 1, "holidays": "FEST"},
        "ULT": {"workday_of_month": -1}, "PAGO": {"dates": ["2027-01-15"]}}


def test_dates_calendar_and_uncovered_year():
    c = cfg(CALS)
    assert plan(date(2027, 1, 15), c, days_cal="PAGO") == YES
    assert plan(date(2027, 1, 16), c, days_cal="PAGO") == NO
    assert plan(date(2028, 1, 15), c, days_cal="PAGO") == UNK      # 2028 no está informado
    assert plan(date(2027, 1, 15), c, days_cal="OTRO") == UNK
    assert plan(date(2027, 1, 15), None, days_cal="PAGO") == UNK


def test_workday_calendar_skips_weekends_and_holidays():
    c = cfg(CALS)
    # 1-ene-2027 es viernes y festivo: el primer laborable es el lunes 4.
    assert [d for d in range(1, 11) if plan(date(2027, 1, d), c, days_cal="LAB1") == YES] == [4]
    assert plan(date(2027, 1, 29), c, days_cal="ULT") == YES       # el 30 y 31 son fin de semana
    assert plan(date(2028, 1, 3), c, days_cal="LAB1") == UNK       # sin festivos de 2028 no se puede afirmar


@pytest.mark.parametrize("raw", [
    {"A": {}}, {"A": {"fechas": []}}, {"A": {"dates": ["01/02/2027"]}}, {"A": {"dates": [], "workday_of_month": 1}},
    {"A": {"workday_of_month": 0}}, {"A": {"workday_of_month": 1, "holidays": "B"}}, {"A": {"holidays": "A"}}, ["A"]])
def test_invalid_calendars_are_rejected(raw):
    with pytest.raises(ValueError):
        parse_calendars(raw)


def test_week_of_month_needs_a_configured_meaning():
    # Octubre de 2026 empieza en jueves. Primer sábado: día 3. Primer miércoles: día 7.
    assert plan(date(2026, 10, 3), weekdays="D6W1") == UNK
    occ, week = cfg(week_of_month="occurrence"), cfg(week_of_month="calendar_week", week_start=1)
    assert plan(date(2026, 10, 3), occ, weekdays="D6W1") == YES and plan(date(2026, 10, 10), occ, weekdays="D6W1") == NO
    assert plan(date(2026, 10, 7), occ, weekdays="D3W1") == YES
    assert plan(date(2026, 10, 7), week, weekdays="D3W1") == NO and plan(date(2026, 10, 7), week, weekdays="D3W2") == YES


def test_rule_based_calendars_or_and():
    c, day, other = cfg(CALS), date(2027, 1, 15), date(2027, 1, 18)   # viernes y lunes
    assert plan(other, c, weekdays="1", rule_calendars=["PAGO"]) == YES
    assert plan(day, c, weekdays="1", rule_calendars=["PAGO"]) == YES
    assert plan(day, c, weekdays="1", rule_calendars=["PAGO"], rbc_relationship="A") == NO
    assert plan(day, c, weekdays="5", rule_calendars=["PAGO"], rbc_relationship="A") == YES
    assert plan(other, None, weekdays="1", rule_calendars=["PAGO"]) == YES     # el criterio propio ya lo planifica
    assert plan(day, None, weekdays="1", rule_calendars=["PAGO"]) == UNK


def test_confirmation_calendar():
    c = cfg(CALS)
    assert plan(date(2027, 1, 15), c, days="ALL", conf_cal="PAGO") == YES
    assert plan(date(2027, 1, 16), c, days="ALL", conf_cal="PAGO") == NO
    assert plan(date(2027, 1, 15), c, days="ALL", conf_cal="PAGO", shift="Next Day") == UNK


def test_undefined_rule_calendar_is_never_alta(audit):
    """Falso positivo de v2.0: se ignoraba el calendario y se afirmaba que el productor nunca se ejecuta."""
    prod = job("A", outs=["A-B"], days=None, children='<RULE_BASED_CALENDARS NAME="MENSUAL"/>')
    m = xml(prod, job("B", ins=["A-B"], days="15"))
    assert not [f for f in audit(m).findings if f.severity.value == "ALTA"] and by_rule(audit(m), "CTM017")
    ok = AuditConfig(calendars=parse_calendars({"MENSUAL": {"dates": ["2026-10-15", "2026-11-15"]}}))
    assert not [f for f in audit(m, config=ok).findings if f.severity.value == "ALTA" or f.rule_id == "CTM017"]


# ---------------------------------------------------------------- condiciones de folder
def test_folder_conditions_block_and_release(audit):
    inc, out = '<INCOND NAME="NADIE" ODATE="ODAT" AND_OR="A"/>', '<OUTCOND NAME="FIN" ODATE="ODAT" SIGN="+"/>'
    next_folder = f'<FOLDER FOLDER_NAME="F2" DATACENTER="DC" FOLDER_ORDER_METHOD="SYSTEM">{job("C", ins=["FIN"])}</FOLDER>'
    good = audit(xml(out, job("A"), job("B"), extra_folders=next_folder))
    assert not [f for f in good.findings if f.severity.value == "ALTA"] and not by_rule(good, "CTM008")
    assert good.workspace.real_jobs == 3
    bad = audit(xml(inc, out, job("A"), job("B"), extra_folders=next_folder))
    cause, = by_rule(bad, "CTM001")
    stopped = {bad.workspace.jobs[k].job_name for k in (*cause.direct_impact, *cause.indirect_impact) if not bad.workspace.jobs[k].synthetic}
    assert stopped == {"A", "B", "C"}


# ---------------------------------------------------------------- recursos
def test_resource_over_capacity_only_with_known_capacity(audit):
    m = xml(job("A", children='<QUANTITATIVE NAME="R" QUANT="6"/>'), job("B", children='<QUANTITATIVE NAME="R" QUANT="5"/>'))
    assert not by_rule(audit(m), "CTM021")
    r = audit(m, config=AuditConfig(resources={"R": 5}))
    assert [f.job_name for f in by_rule(r, "CTM021")] == ["A"]
    res, = shared_resources(r)
    assert res["capacity"] == 5 and len(res["jobs"]) == 2


# ---------------------------------------------------------------- dependencias que sobran
def red(r):
    n = lambda k: r.workspace.jobs[k].job_name
    return [(n(d["producer"]), n(d["consumer"]), n(d["via"])) for d in redundant_dependencies(r)]


def triangle(a_extra="", b_ins=("A-B",), c_ins=("A-C", "B-C"), **a):
    return xml(job("A", outs=["A-B", "A-C"], extra=a_extra, isn=1, **a), job("B", ins=b_ins, outs=["B-C"], isn=2), job("C", ins=c_ins, isn=3))


def test_redundant_dependency(audit):
    assert red(audit(triangle())) == [("A", "C", "B")]


@pytest.mark.parametrize("mesh", [
    triangle(b_ins=()),                                                    # B no espera a A
    triangle(c_ins=[("A-C", "ODAT", "O"), ("B-C", "ODAT", "O")]),          # alternativas
    triangle(c_ins=[("A-C", "PREV"), "B-C"]),                              # la de A es la de ayer
    triangle(a_extra='CYCLIC="1"')])
def test_not_redundant_when_order_is_not_guaranteed(audit, mesh):
    assert red(audit(mesh)) == []


# ---------------------------------------------------------------- histórico
def export(day, *jobs, folder="F1"):
    return xml(*jobs, folder=folder).replace("<DEFTABLE>", f"<!--Exported at {day}-11-2026 10:00:00--><DEFTABLE>")


@pytest.fixture
def run(tmp_path):
    def _run(content, *args):
        p = tmp_path / "malla.xml"
        p.write_text(content, encoding="utf-8")
        for f in (tmp_path / "out").glob("controlm_*"):
            f.unlink()
        code = cli.main([str(p), "--start-date", "2026-10-01", "--days", "30", "--output-dir", str(tmp_path / "out"),
                         "--log-dir", str(tmp_path / "logs"), *args])
        rep = next((tmp_path / "out").glob("*.json"), None) if code != 2 else None
        reports = [f for f in (tmp_path / "out").glob("controlm_*.json")]
        return code, json.loads(reports[0].read_text(encoding="utf-8")) if reports else rep, tmp_path / "out"
    return _run


BAD_A, BAD_B, OK_C = job("A", ins=["X"], isn=1), job("B", ins=["Y"], isn=2), job("C", isn=3)


def test_history_tracks_new_and_resolved(run):
    run(export("10", BAD_A, OK_C))
    _, rep, out = run(export("20", BAD_A, BAD_B, OK_C))
    p = rep["history"]["points"]
    assert [x["export_date"][:10] for x in p] == ["2026-11-10", "2026-11-20"]
    assert len(p[1]["new"]) == 1 and p[1]["resolved"] == [] and p[0]["new"] is None
    first = {k: v[:10] for k, v in rep["history"]["first_seen"].items()}
    assert sorted(first.values()) == ["2026-11-10", "2026-11-20"]
    _, rep, _ = run(export("25", OK_C))
    assert len(rep["history"]["points"][-1]["resolved"]) == 2
    # Repetir un export antiguo no duplica ni mira al futuro.
    _, rep, _ = run(export("20", BAD_A, BAD_B, OK_C))
    assert len(rep["history"]["points"]) == 2 and len(json.loads((out / HISTORY_FILE).read_text(encoding="utf-8"))) == 3


def test_history_keeps_meshes_apart(run):
    run(export("10", BAD_A))
    _, rep, _ = run(export("20", BAD_A, folder="OTRA"))
    assert len(rep["history"]["points"]) == 1


def test_history_can_be_skipped_and_never_destroys_unreadable_file(run, tmp_path):
    _, _, out = run(export("10", BAD_A), "--no-history")
    assert not (out / HISTORY_FILE).exists()
    (out / HISTORY_FILE).write_text("{roto", encoding="utf-8")
    code, rep, _ = run(export("20", BAD_A))
    assert code == 0 and len(rep["history"]["points"]) == 1 and (out / HISTORY_FILE).read_text(encoding="utf-8") == "{roto"


def test_partial_audit_is_not_recorded(run):
    _, _, out = run(export("10", BAD_A), "--rules", "CTM001")
    assert not (out / HISTORY_FILE).exists()


# ---------------------------------------------------------------- Excel y CSV
def test_excel_and_csv(run):
    run(xml(job("=1+1", ins=["X&amp;Y"], isn=1), job("B", isn=2)), "--excel", "--csv")
    out = run(xml(job("=1+1", ins=["X&amp;Y"], isn=1), job("B", isn=2)), "--excel", "--csv")[2]
    with zipfile.ZipFile(next(out.glob("*.xlsx"))) as z:
        assert z.testzip() is None
        parts = {n: ET.fromstring(z.read(n)) for n in z.namelist()}
    sheet = parts["xl/worksheets/sheet1.xml"]
    ns = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
    text = [t.text for t in sheet.iter(f"{ns}t")]
    assert "=1+1" in text and "Pendiente" in text and not list(sheet.iter(f"{ns}f"))
    with next(out.glob("*.csv")).open(encoding="utf-8-sig", newline="") as fh:
        rows = list(csv.DictReader(fh, delimiter=";"))
    assert rows and rows[0]["Job"] == "'=1+1" and rows[0]["Regla"] == "CTM001"


# ---------------------------------------------------------------- textos
@pytest.mark.parametrize("kw,text", [
    (dict(days="ALL"), "Todos los días"), (dict(days="L1"), "El último día de cada mes"), (dict(days="1,15"), "Los días 1 y 15 de cada mes"),
    (dict(weekdays="1,2,3,4,5"), "De lunes a viernes"), (dict(weekdays="0,6"), "Los sábados y domingos"),
    (dict(weekdays="1", time_from="0830"), "Los lunes, a partir de las 08:30"), (dict(days="ALL", time_from="08"), "Todos los días, a partir de las 08:00"),
    (dict(days_cal="Pago_Mes"), "Los días del calendario Pago_Mes"), (dict(weekdays="D6W1"), "WEEKDAYS=D6W1")])
def test_schedule_in_plain_words(kw, text):
    assert schedule_text(Schedule(months=MONTHS, **kw)) == text


def test_every_rule_has_plain_text(audit):
    assert set(RULE_TEXT) == set(RULES) - {"CTM006"}
    r = audit(xml(job("A", ins=["NADIE"], outs=["A-B", "SOBRA"], isn=1), job("B", ins=["A-B"], isn=2), job("S", ins=["S-S"], outs=["S-S"], isn=3)))
    for f in r.findings:
        if f.rule_id != "CTM006":
            assert all(explain(r, f)[k] for k in ("head", "what", "effect")), f.rule_id
    x = explain(r, next(f for f in by_rule(r, "CTM001")))
    assert x["head"] == "A espera una condición que nadie genera" and "1 job que va detrás" in x["effect"]


def test_default_config_loads_new_sections():
    c = load_config()
    assert c.calendars == {} and c.resources == {} and c.week_of_month is None
