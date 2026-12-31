"""v2.2: comparación en lenguaje llano y normas del equipo."""
import json
from datetime import date

import pytest
from conftest import by_rule, job, xml

from warden import cli
from warden.analysis.criticality import failure_reactions
from warden.analysis.diff import align_keys, compare
from warden.config.loader import AuditConfig
from warden.config.team_rules import parse_team_rules
from warden.parser import parse_workspace
from warden.report.diff_report import build_diff_payload
from warden.report.explain import explain, type_text
from warden.report.explain_diff import explain_diff
from warden.rules import AuditEngine

D = date(2026, 10, 1)


def on(code, body='<DOMAIL DEST="x"/>', stmt="*"):
    return f'<ON STMT="{stmt}" CODE="{code}">{body}</ON>'


# ---------------------------------------------------------------- comparación
@pytest.fixture
def diff(tmp_path):
    def _diff(a, b):
        ws = []
        for n, content in (("a", a), ("b", b)):
            p = tmp_path / f"{n}.xml"
            p.write_text(content, encoding="utf-8")
            ws.append(parse_workspace(p))
        align_keys(*ws)
        d = compare(*(AuditEngine(AuditConfig()).run(w, D, 60) for w in ws))
        heads, jobs = explain_diff(d)
        return d, [h["text"] for h in heads], {k.split("/")[1].split("#")[0]: v for k, v in jobs.items()}, heads
    return _diff


def test_same_mesh_has_no_headlines(diff):
    m = xml(job("A", outs=["A-B"], isn=1), job("B", ins=["A-B"], isn=2))
    assert diff(m, m)[1:3] == ([], {})


def test_many_jobs_sharing_a_cause_are_one_headline(diff):
    names = [f"J{i}" for i in range(6)]
    before = xml(job("HUB", outs=[f"H-{n}" for n in names], isn=99), *(job(n, ins=[f"H-{n}"], isn=i) for i, n in enumerate(names)))
    after = xml(job("HUB", isn=99), *(job(n, isn=i) for i, n in enumerate(names)))
    _, heads, jobs, raw = diff(before, after)
    assert "6 jobs dejan de esperar a HUB" in heads and raw[0]["items"] == names
    assert "6 jobs ya no esperan a nadie y arrancarán a su hora" in heads
    assert jobs["J0"] == ["Ya no espera a HUB.", "Ya no espera a nadie: arrancará a su hora."]
    assert jobs["HUB"] == ["J0, J1, J2 y 3 más ya no esperan a este job."]


def test_lost_producer_is_not_described_as_no_longer_waiting(diff):
    """El consumidor sigue esperando: decir que «ya no espera» ocultaría el problema."""
    _, heads, jobs, _ = diff(xml(job("A", outs=["A-B"], isn=1), job("B", ins=["A-B"], isn=2)), xml(job("A", isn=1), job("B", ins=["A-B"], isn=2)))
    assert heads == ["B sigue esperando una condición que A ya no genera"]
    assert jobs["A"] == ["Ya no genera A-B, que B sigue esperando."]


def test_renamed_condition_keeps_the_dependency(diff):
    _, heads, jobs, _ = diff(xml(job("A", outs=["C1"], isn=1), job("B", ins=["C1"], isn=2)), xml(job("A", outs=["C2"], isn=1), job("B", ins=["C2"], isn=2)))
    assert heads == [] and jobs["B"] == ["Cambia la condición con la que espera a A."]
    assert jobs["A"] == ["Cambia la condición con la que B espera a este job."]


def test_schedule_added_and_removed_jobs(diff):
    _, heads, jobs, _ = diff(xml(job("A", isn=1), job("B", isn=2), job("OLD", isn=3)), xml(job("A", days=None, isn=1), job("B", days=None, weekdays="1", isn=2), job("NEW", isn=4)))
    assert {"A deja de ejecutarse automáticamente", "B cambia los días en que se ejecuta", "NEW es un job nuevo", "OLD se ha eliminado"} <= set(heads)
    assert "Deja de ejecutarse automáticamente (antes, 60 días de 60)." in jobs["A"]
    assert "Cuándo se ejecuta: antes «Todos los días»; ahora «Los lunes»." in jobs["B"]


def test_actions_and_other_fields(diff):
    a = xml(job("A", isn=1, extra='CMDLINE="x.sh" DOCMEM="ALTA"', children=on("NOTOK")), job("B", isn=2, days=None))
    b = xml(job("A", isn=1, extra='CMDLINE="y.sh" DOCMEM="BAJA"', children=on("OK", '<DOFORCEJOB TABLE_NAME="F1" NAME="B" ODATE="ODAT"/>')), job("B", isn=2, days=None))
    _, heads, jobs, _ = diff(a, b)
    text = " ".join(jobs["A"])
    assert "Ahora lanza B." in text and "Cambia lo que hace si falla." in text and "«x.sh»" in text and "Cambia DOCMEM: antes «ALTA», ahora «BAJA»." in text
    assert any("cambia sus avisos" in h for h in heads) and any("cambia lo que ejecuta" in h for h in heads)


def test_every_change_is_explained_and_variables_stay_private(diff):
    var = '<VARIABLE NAME="%%CLAVE" VALUE="{}"/>'
    d, _, jobs, _ = diff(xml(job("A", isn=1, children=var.format("secreto1"), ins=["X"])), xml(job("A", isn=1, children=var.format("secreto2"), ins=[("X", "PREV")])))
    assert len(jobs["A"]) == 2 and all(jobs.values())
    payload = json.dumps(build_diff_payload(d, __import__("datetime").datetime(2026, 1, 1)), ensure_ascii=False)
    assert "secreto" not in payload and "CLAVE" in payload


# ---------------------------------------------------------------- normas
def norms(**rules):
    return AuditConfig(team_rules=parse_team_rules({k.replace("_", " "): v for k, v in rules.items()}))


def failing(r):
    return sorted(f.job_name for f in by_rule(r, "CTM022"))


@pytest.mark.parametrize("rule", [
    {}, {"check": "otra"}, {"check": "attribute"}, {"check": "condition_name"}, {"check": "attribute", "attribute": "X", "pattern": "("},
    {"check": "notify_on_failure", "pattern": "x"}, {"check": "notify_on_failure", "attribute": "X"}, {"check": "attribute", "attribute": "X", "patern": "x"},
    {"check": "attribute", "attribute": "X", "severity": "ALTA"}, {"check": "notify_on_failure", "min_impact": "muchos"}])
def test_invalid_norms_are_rejected(rule):
    with pytest.raises(ValueError, match="Norma"):
        parse_team_rules({"Norma": rule})


def test_attribute_norms(audit):
    m = xml(job("EXA_1", extra='DESCRIPTION="ok"'), job("OTRO"), job("LIBRE"))
    assert failing(audit(m, config=norms(D={"check": "attribute", "attribute": "description"}))) == ["LIBRE", "OTRO"]
    assert failing(audit(m, config=norms(N={"check": "attribute", "attribute": "JOBNAME", "pattern": "^EXA_", "except": "LIB*"}))) == ["OTRO"]
    assert failing(audit(m, config=norms(N={"check": "attribute", "attribute": "DESCRIPTION", "forbidden": "ok"}))) == ["EXA_1"]
    assert failing(audit(m, config=norms(N={"check": "attribute", "attribute": "DESCRIPTION", "folders": ["Z*"]}))) == []


def test_command_line_is_not_copied(audit):
    r = audit(xml(job("A", extra='CMDLINE="run -p secreto"')), config=norms(N={"check": "attribute", "attribute": "CMDLINE", "forbidden": "-p "}))
    f, = by_rule(r, "CTM022")
    assert "secreto" not in json.dumps(f.to_dict(), default=str)


def test_condition_name_norm_ignores_deletions(audit):
    m = xml(job("A", outs=["BIEN-X", "mal"]), job("B", outs=[("mal", "ODAT", "-")]))
    assert failing(audit(m, config=norms(N={"check": "condition_name", "pattern": "^BIEN-"}))) == ["A"]


@pytest.mark.parametrize("children,ok", [
    ("", False), (on("NOTOK"), True), (on("NOT OK"), False), (on("OK"), False), (on("COMPSTAT EQ 3"), False), (on("COMPSTAT NE 0"), True),
    (on("NOTOK", stmt="paso1"), False), (on("NOTOK", '<DOCOND NAME="X" ODATE="ODAT" SIGN="+"/>'), False),
    ('<SHOUT WHEN="NOTOK" DEST="x"/>', True), ('<SHOUT WHEN="LATESUB" DEST="x"/>', False)])
def test_failure_notice(audit, children, ok):
    r = audit(xml(job("A", children=children)), config=norms(N={"check": "notify_on_failure"}))
    assert (failing(r) == []) is ok


def test_late_shout_is_not_a_failure_reaction(audit):
    r = audit(xml(job("A", children='<SHOUT WHEN="LATESUB" DEST="x"/>'), job("B", children='<SHOUT WHEN="NOTOK" DEST="x"/>')))
    assert [failure_reactions(j) for j in r.workspace.jobs.values()] == [[], ["SHOUT NOTOK"]]


def test_min_impact_severity_and_texts(audit):
    m = xml(job("A", outs=["A-B"], isn=1), job("B", ins=["A-B"], isn=2))
    r = audit(m, config=norms(Los_críticos_avisan={"check": "notify_on_failure", "min_impact": 1, "severity": "media", "reason": "De noche"}))
    f, = by_rule(r, "CTM022")
    assert (f.job_name, f.severity.value, type_text(f)) == ("A", "MEDIA", "Los críticos avisan")
    assert "De noche" in explain(r, f)["effect"] and (r.norms[0].checked, len(r.norms[0].failed)) == (1, 1)


def test_two_norms_on_the_same_job_have_different_ids(audit):
    r = audit(xml(job("A")), config=norms(N1={"check": "attribute", "attribute": "DESCRIPTION"}, N2={"check": "notify_on_failure"}))
    assert len({f.id for f in by_rule(r, "CTM022")}) == 2


def test_cli_with_norms(tmp_path):
    mesh, conf, out = tmp_path / "m.xml", tmp_path / "c.yaml", tmp_path / "out"
    base = ["--start-date", "2026-10-01", "--days", "10", "--output-dir", str(out), "--log-dir", str(tmp_path), "--config", str(conf)]

    def run(day, rules):
        mesh.write_text(xml(job("A", isn=1), job(f"B{day}", isn=2)).replace("<DEFTABLE>", f"<!--Exported at {day}-11-2026 10:00:00--><DEFTABLE>"), encoding="utf-8")
        conf.write_text(rules, encoding="utf-8")
        for f in out.glob("controlm_*"):
            f.unlink()
        code = cli.main([str(mesh), *base, "--excel"])
        rep = list(out.glob("controlm_*.json"))
        return code, json.loads(rep[0].read_text(encoding="utf-8")) if rep else None

    assert run(10, "")[0] == 0
    code, rep = run(20, "team_rules:\n  Con descripción: {check: attribute, attribute: DESCRIPTION}\n")
    assert code == 0 and rep["team_rules"][0]["failed"] == 2
    assert rep["history"]["points"][-1]["new"] == []            # la norma es nueva, el incumplimiento no
    assert run(21, "team_rules:\n  Mala: {check: nada}\n")[0] == 2
    assert run(21, "severity_overrides: {CTM022: ALTA}\n")[0] == 2
