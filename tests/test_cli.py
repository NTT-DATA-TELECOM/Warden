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
    assert '"rule_errors": {"CTM004"' in html and "fallo </script>" not in html
    assert "AUDITORÍA INCOMPLETA" in capsys.readouterr().out
