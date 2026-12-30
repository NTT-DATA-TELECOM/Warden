"""v2: hallazgos aceptados, impacto «¿y si…?», ranking, análisis entre mallas y comparación de exports."""
from datetime import date

import pytest
from conftest import by_rule, job, xml

from warden.analysis.accepted import Acceptance, AcceptedError, apply_accepted, load_accepted, pending_causes
from warden.analysis.criticality import critical_jobs, job_impacts
from warden.analysis.cross_mesh import analyse_meshes
from warden.analysis.diff import align_keys, compare
from warden.analysis.whatif import REMOVE, TargetError, simulate
from warden.config import load_config
from warden.parser import parse_workspace
from warden.rules import AuditEngine

D = date(2026, 10, 1)      # jueves
CHAIN = [job("B", ins=["A-B"], outs=["B-C"], isn=2), job("C", ins=["B-C"], isn=3)]


def names(r, keys):
    return sorted(r.workspace.jobs[k].job_name for k in keys)


def on(code, body):
    return f'<ON STMT="*" CODE="{code}">{body}</ON>'


# ---------------------------------------------------------------- aceptados
BLOCKED = xml(job("A", ins=["NADIE"], outs=["A-B"], isn=1), *CHAIN)


def acceptance(fid, expires=date(2026, 12, 31)):
    return Acceptance(fid, "conocido", "DWH", expires)


def test_accepting_a_cause_also_accepts_its_propagation(audit):
    r = audit(BLOCKED)
    cause, = by_rule(r, "CTM001")
    rep = apply_accepted(r, [acceptance(cause.id)], date(2026, 12, 31))   # el último día aún vale
    assert [a.id for a in rep.applied] == [cause.id]
    assert cause.accepted["owner"] == "DWH" and by_rule(r, "CTM006")[0].accepted["via"] == cause.id
    assert pending_causes(r) == []


def test_expired_and_unknown_acceptances(audit):
    r = audit(BLOCKED)
    cause, = by_rule(r, "CTM001")
    rep = apply_accepted(r, [acceptance(cause.id), acceptance("CTM001-nada", date(2028, 1, 1))], date(2027, 1, 1))
    assert not rep.applied and len(rep.expired) == 1 and [a.id for a in rep.not_found] == ["CTM001-nada"]
    assert cause.accepted is None and pending_causes(r) == [cause]


def test_problem_hidden_behind_accepted_cause_stays_pending(audit):
    r = audit(xml(job("A", ins=["NADIE"], outs=["A-B"]), job("B", ins=["A-B", "NADIE2"])))
    root = next(f for f in by_rule(r, "CTM001") if f.job_name == "A")
    assert [f.job_name for f in pending_causes(r)] == ["A"]
    apply_accepted(r, [acceptance(root.id)], D)
    assert [f.job_name for f in pending_causes(r)] == ["B"]


ENTRY = "{id: X, reason: r, owner: o, expires: 2027-01-01}"


@pytest.mark.parametrize("text", ["accepted: [{id: X}]", "accepted: [texto]", "accepted: {}", "otra: 1", "- x", "a: [",
                                  "accepted: [{id: X, reason: r, owner: o, expires: pronto}]", f"accepted: [{ENTRY}, {ENTRY}]"])
def test_invalid_accepted_file(tmp_path, text):
    p = tmp_path / "a.yaml"
    p.write_text(text, encoding="utf-8")
    with pytest.raises(AcceptedError):
        load_accepted(p)


@pytest.mark.parametrize("text,n", [("", 0), ("accepted:", 0), ("accepted: []", 0), (f"accepted: [{ENTRY}]", 1)])
def test_valid_accepted_file(tmp_path, text, n):
    p = tmp_path / "a.yaml"
    p.write_text(text, encoding="utf-8")
    assert len(load_accepted(p)) == n


# ---------------------------------------------------------------- ¿y si…?
def test_failure_propagates(audit):
    r = audit(xml(job("A", outs=["A-B"]), *CHAIN))
    w = simulate(r, "a")
    assert names(r, w.direct) == ["B"] and names(r, w.indirect) == ["C"]


def test_on_notok_condition_keeps_chain_alive_unless_removed(audit):
    keep = on("NOTOK", '<DOCOND NAME="A-B" ODATE="ODAT" SIGN="+"/>')
    r = audit(xml(job("A", outs=["A-B"], children=keep), *CHAIN))
    assert simulate(r, "A").total == 0
    assert simulate(r, "A", REMOVE).total == 2


def test_failure_turned_into_ok_blocks_nothing(audit):
    r = audit(xml(job("A", outs=["A-B"], children=on("NOTOK", '<DOACTION ACTION="OK"/>')), *CHAIN))
    w = simulate(r, "A")
    assert w.total == 0 and "OK" in w.notes[0]
    assert job_impacts(r)[w.target].total == 0


def test_date_only_blocks_same_day_dependencies(audit):
    r = audit(xml(job("A", outs=["A-B", "A-P"]), job("B", ins=["A-B"]), job("P", ins=[("A-P", "PREV")]),
                  job("W", ins=["A-B"], days=None, weekdays="1")))
    w = simulate(r, "A", on_date=D)
    assert names(r, w.direct + w.indirect) == ["B"]
    assert names(r, w.later) == ["P", "W"]


def test_date_when_job_does_not_run(audit):
    r = audit(xml(job("A", days="2", outs=["A-B"]), *CHAIN))
    w = simulate(r, "A", on_date=D)
    assert w.total == 0 and "no se ordena" in w.notes[0]


def test_condition_target_and_lost_external(audit):
    r = audit(xml(job("A", ins=["GDW-X"], outs=["A-B", "GBI-SALIDA"]), *CHAIN))
    w = simulate(r, "GDW-X")
    assert w.is_condition and names(r, w.direct) == ["A"] and names(r, w.indirect) == ["B", "C"]
    assert w.lost_external == ["GBI-SALIDA"]


def test_target_errors(audit):
    r = audit(xml(job("JOB_UNO", isn=1), job("DOS", isn=2), job("DOS", isn=3)))
    with pytest.raises(TargetError, match="JOB_UNO"):
        simulate(r, "JOB_UN0")
    with pytest.raises(TargetError, match="Hay 2 jobs"):
        simulate(r, "DOS")
    assert simulate(r, "F1/DOS#3").target == "F1/DOS#3"


def test_ranking_uses_threshold_and_reactions(audit, tmp_path):
    c = tmp_path / "c.yaml"
    c.write_text("thresholds: {critical_job_impact: 1}", encoding="utf-8")
    r = audit(xml(job("A", outs=["A-B"], children=on("NOTOK", '<DOMAIL DEST="x"/>')), *CHAIN), config=load_config(c))
    rows = critical_jobs(r, job_impacts(r))
    assert [(r.workspace.jobs[i.key].job_name, i.total, i.unattended) for i in rows] == [("A", 2, False), ("B", 1, True)]


# ---------------------------------------------------------------- entre mallas
@pytest.fixture
def two(tmp_path):
    def _two(a, b):
        for n, c in (("uno", a), ("dos", b)):
            (tmp_path / f"{n}.xml").write_text(c, encoding="utf-8")
        ws = parse_workspace([tmp_path / "uno.xml", tmp_path / "dos.xml"])
        return AuditEngine(load_config()).run(ws, D, 30)
    return _two


def test_cross_mesh_links_and_global_prefix(two):
    r = two(xml(job("P", outs=["GBI-X", "LOCAL"])),
            xml(job("Q", ins=["GBI-X"], outs=["Q-R"]), job("R", ins=["Q-R"]), job("S", ins=["LOCAL"]), folder="G1").replace('"DC"', '"DC2"'))
    x = analyse_meshes(r)
    assert [(l.condition, l.source, l.target, l.impact, bool(l.warning)) for l in x.links] == [
        ("GBI-X", "uno", "dos", 2, False), ("LOCAL", "uno", "dos", 1, True)]
    assert not x.warnings
    assert by_rule(r, "CTM009")[0].status == "RESUELTA ENTRE MALLAS"


def test_two_exports_of_same_mesh_are_flagged(two):
    m = xml(job("A", isn=1), job("B", isn=2))
    assert "warden diff" in analyse_meshes(two(m, m)).warnings[0]


def test_single_mesh_has_no_cross_analysis(audit):
    assert analyse_meshes(audit(BLOCKED)).meshes == []


# ---------------------------------------------------------------- comparación
@pytest.fixture
def diff(tmp_path):
    def _diff(a, b):
        ws = []
        for n, c in (("old", a), ("new", b)):
            (tmp_path / f"{n}.xml").write_text(c, encoding="utf-8")
            ws.append(parse_workspace(tmp_path / f"{n}.xml"))
        align_keys(*ws)
        return compare(*(AuditEngine(load_config()).run(w, D, 30) for w in ws))
    return _diff


def test_same_mesh_has_no_differences(diff):
    d = diff(BLOCKED, BLOCKED)
    assert not (d.added or d.removed or d.modified or d.new_findings or d.resolved_findings or d.deps_added)
    assert d.unchanged_findings


def test_removed_producer_creates_finding_and_points_to_change(diff):
    d = diff(xml(job("A", outs=["A-B"], isn=1), *CHAIN), xml(*CHAIN))
    assert d.removed == ["F1/A#1"] and d.deps_removed == [("F1/A#1", "F1/B#2", "A-B")]
    assert {f.rule_id for f in d.new_findings} >= {"CTM001", "CTM006"}


def test_field_changes_and_indirect_effect(diff):
    force = on("OK", '<DOFORCEJOB TABLE_NAME="F2" NAME="*" ODATE="ODAT" REMOTE="N"/>')
    f2 = '<FOLDER FOLDER_NAME="F2">' + job("T", days=None, isn=9) + "</FOLDER>"
    d = diff(xml(job("A", children=force, isn=1, extra='CHANGE_DATE="20261101"'), extra_folders=f2),
             xml(job("A", days="1", children=force, isn=1, extra='CHANGE_DATE="20261115" CHANGE_USERID="u1"'), extra_folders=f2))
    a, t = d.modified
    assert [(c.field, c.old, c.new) for c in a.changes if c.group == "planificación"] == [("DAYS", ["ALL"], ["1"])]
    assert a.last_change == "2026-11-15 por u1" and not a.only_effect
    assert t.job_name == "T" and t.only_effect and t.changes[0].old == ["30"] and t.changes[0].new == ["1"]


def test_variable_values_are_not_shown(diff):
    var = '<VARIABLE NAME="%%CLAVE" VALUE="{}"/>'
    d = diff(xml(job("A", isn=1, children=var.format("secreto1"))), xml(job("A", isn=1, children=var.format("secreto2"))))
    assert "%%CLAVE" in str(d.modified) and "secreto" not in str(d.modified)


@pytest.mark.parametrize("new", [xml(job("A", ins=["NADIE"], isn=77)), xml(job("A", ins=["NADIE"], isn=5), folder="OTRO")])
def test_renumbered_or_moved_job_is_the_same_job(diff, new):
    d = diff(xml(job("A", ins=["NADIE"], isn=1)), new)
    assert not (d.added or d.removed or d.new_findings or d.resolved_findings)


def test_ambiguous_names_are_not_paired(diff):
    d = diff(xml(job("A", isn=1), job("A", isn=2)), xml(job("A", isn=8), job("A", isn=9)))
    assert len(d.added) == len(d.removed) == 2


def test_unrelated_meshes_are_flagged(diff):
    assert "mallas distintas" in diff(xml(job("A", isn=1)), xml(job("Z", isn=2), folder="F9")).warnings[0]
