"""CLI: validación de entrada, códigos de salida y errores visibles en el informe."""
import json

import pytest
from conftest import job, xml

from warden import cli
from warden.rules import RULES

HEALTHY = xml(job("A", outs=["A-B"]), job("B", ins=["A-B"]))
BROKEN_MESH = xml(job("B", ins=["NADIE"]))


@pytest.fixture
def run(tmp_path):
    def _run(content, *args):
        p = tmp_path / "malla.xml"
        p.write_text(content, encoding="utf-8")
        out = tmp_path / "out"
        code = cli.main([str(p), "--start-date", "2026-10-01", "--days", "30", "--output-dir", str(out),
                         "--log-dir", str(tmp_path / "logs"), *args])
        return code, sorted(out.glob("*")) if out.exists() else []
    return _run


@pytest.mark.parametrize("rules", ["CTM999", "CTM001,CTM999", "", ",", "CTM006"])
def test_invalid_rules_are_rejected(run, rules):
    assert run(HEALTHY, "--rules", rules) == (2, [])


def test_valid_rules_are_accepted(run):
    code, files = run(BROKEN_MESH, "--rules", "ctm001, CTM006")
    assert code == 0 and len(files) == 2


@pytest.mark.parametrize("days", ["0", "-5", "x"])
def test_invalid_days_are_rejected(run, days):
    with pytest.raises(SystemExit) as exc:
        run(HEALTHY, "--days", days)
    assert exc.value.code == 2


@pytest.mark.parametrize("content", ["<DEFTABLE><FOLDER", "", "<html/>", "<DEFTABLE/>"])
def test_unusable_xml_gives_message_not_traceback(run, content):
    assert run(content) == (2, [])


def test_missing_xml(tmp_path):
    assert cli.main([str(tmp_path / "no.xml"), "--log-dir", str(tmp_path)]) == 2


@pytest.mark.parametrize("text", ["a: [", "external_condition_patterns: ['(']", "- lista", "disabled_rules: [CTM999]",
                                  "severity_overrides: {CTM001: GRAVE}", "simulation: {default_days: muchos}"])
def test_invalid_config(run, tmp_path, text):
    cfg = tmp_path / "c.yaml"
    cfg.write_text(text, encoding="utf-8")
    assert run(HEALTHY, "--config", str(cfg)) == (2, [])


def test_missing_explicit_config(run, tmp_path):
    assert run(HEALTHY, "--config", str(tmp_path / "no.yaml")) == (2, [])


def test_rule_disabled_in_config_cannot_be_requested(run, tmp_path):
    cfg = tmp_path / "c.yaml"
    cfg.write_text("disabled_rules: [CTM001]", encoding="utf-8")
    assert run(BROKEN_MESH, "--config", str(cfg), "--rules", "CTM001") == (2, [])


def test_fail_on(run):
    assert run(BROKEN_MESH)[0] == 0
    assert run(BROKEN_MESH, "--fail-on", "ALTA")[0] == 1
    assert run(BROKEN_MESH, "--fail-on", "info")[0] == 1
    assert run(HEALTHY, "--fail-on", "ALTA")[0] == 0


def test_rule_failure_is_visible(run, monkeypatch, capsys):
    def boom(ctx):
        raise RuntimeError("fallo </script> simulado")
    monkeypatch.setitem(RULES, "CTM004", ("Ciclo de dependencias", boom))
    code, files = run(HEALTHY)
    assert code == 3
    html, js = (next(f for f in files if f.suffix == s).read_text(encoding="utf-8") for s in (".html", ".json"))
    data = json.loads(js)
    assert data["complete"] is False and "CTM004" in data["rule_errors"]
    assert '"rule_errors":{"CTM004"' in html and "fallo </script>" not in html
    assert "AUDITORÍA INCOMPLETA" in capsys.readouterr().out


# ---------------------------------------------------------------- comandos de la v2
@pytest.fixture
def files(tmp_path):
    a, b = tmp_path / "antes.xml", tmp_path / "ahora.xml"
    a.write_text(xml(job("A", outs=["A-B"], isn=1), job("B", ins=["A-B"], isn=2)), encoding="utf-8")
    b.write_text(xml(job("B", ins=["A-B"], isn=2)), encoding="utf-8")
    common = ["--start-date", "2026-10-01", "--days", "30", "--log-dir", str(tmp_path / "logs")]
    return str(a), str(b), common, tmp_path / "out"


def test_diff_command(files, capsys):
    a, b, common, out = files
    extra = [*common, "--output-dir", str(out), "--fail-on", "ALTA"]
    assert cli.main(["diff", a, b, *extra]) == 1
    text = capsys.readouterr().out
    assert "+0 -1" in text and "CTM001" in text
    assert cli.main(["diff", b, a, *extra]) == 0            # corregir no es un hallazgo nuevo
    data = [json.loads(p.read_text(encoding="utf-8")) for p in out.glob("*.json")]
    assert data and all(d["complete"] for d in data) and list(out.glob("*.html"))


def test_impact_command(files, capsys):
    a, _, common, _ = files
    assert cli.main(["impact", "A", a, *common]) == 0
    assert "Jobs bloqueados: 1 de 2" in capsys.readouterr().out
    assert cli.main(["impact", "NO_EXISTE", a, *common]) == 2
    assert cli.main(["impact", "A-B", a, "--remove", *common]) == 2


def test_audit_command_name_is_optional(files):
    a, _, common, out = files
    assert cli.main(["audit", a, *common, "--output-dir", str(out)]) == 0


def test_accepted_findings_do_not_trigger_fail_on(run, tmp_path, capsys):
    run(BROKEN_MESH)
    data = json.loads(next((tmp_path / "out").glob("*.json")).read_text(encoding="utf-8"))
    ids = [f["id"] for f in data["findings"] if f["severity"] == "ALTA"]
    acc = tmp_path / "a.yaml"
    entry = '  - {{id: {}, reason: r, owner: o, expires: {}}}\n'
    acc.write_text("accepted:\n" + "".join(entry.format(i, "2999-01-01") for i in ids), encoding="utf-8")
    assert run(BROKEN_MESH, "--fail-on", "ALTA", "--accepted", str(acc))[0] == 0
    assert "Aceptados" in capsys.readouterr().out
    acc.write_text("accepted:\n" + "".join(entry.format(i, "2020-01-01") for i in ids), encoding="utf-8")
    assert run(BROKEN_MESH, "--fail-on", "ALTA", "--accepted", str(acc))[0] == 1
    assert run(BROKEN_MESH, "--accepted", str(tmp_path / "no.yaml"))[0] == 2
