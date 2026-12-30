"""El mismo problema conserva su ID; problemas distintos no lo comparten."""
from conftest import by_rule, job, xml

MESH = xml(job("P", days="1", outs=["P-C"], isn=1), job("C", ins=["P-C"], isn=2))


def test_id_does_not_depend_on_simulated_period(audit):
    a, = by_rule(audit(MESH, days=60), "CTM002")
    b, = by_rule(audit(MESH, days=90), "CTM002")
    assert a.title != b.title and a.id == b.id


def test_grouped_finding_keeps_id_when_its_list_changes(audit):
    a, = by_rule(audit(xml(job("P", outs=["X1"], isn=1))), "CTM008")
    b, = by_rule(audit(xml(job("P", outs=["X0", "X1"], isn=1))), "CTM008")
    assert a.id == b.id


def test_external_id_survives_change_of_first_consumer(audit):
    a, = by_rule(audit(xml(job("B", ins=["GDW-X"], isn=2))), "CTM009")
    b, = by_rule(audit(xml(job("A", ins=["GDW-X"], isn=1), job("B", ins=["GDW-X"], isn=2))), "CTM009")
    assert a.id == b.id


def test_ids_are_unique_even_with_repeated_conditions(audit):
    r = audit(xml(job("B", ins=["X", "X", ("X", "PREV"), "Y"], isn=1)))
    ids = [f.id for f in r.findings]
    assert len(by_rule(r, "CTM001")) == 4 and len(ids) == len(set(ids))
