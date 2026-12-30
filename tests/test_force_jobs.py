"""CTM019: DOFORCEJOB sin destino."""
import pytest
from conftest import by_rule, job, xml

from warden.model import Severity


def force(table, name, remote="N"):
    return f'<ON STMT="*" CODE="OK"><DOFORCEJOB TABLE_NAME="{table}" NAME="{name}" ODATE="ODAT" REMOTE="{remote}"/></ON>'


F2 = '<FOLDER FOLDER_NAME="F2">' + job("T1", days=None) + "</FOLDER>"


@pytest.mark.parametrize("name", ["T1", "*"])
def test_existing_target(audit, name):
    assert not by_rule(audit(xml(job("A", children=force("F2", name)), extra_folders=F2)), "CTM019")


def test_missing_job_in_known_folder(audit):
    f, = by_rule(audit(xml(job("A", children=force("F2", "T9")), extra_folders=F2)), "CTM019")
    assert f.severity == Severity.MEDIA and f.job_name == "A" and "F2/T9" in f.title


def test_job_moved_to_other_folder_is_hinted(audit):
    f, = by_rule(audit(xml(job("A", children=force("F2", "B")), job("B"), extra_folders=F2)), "CTM019")
    assert "B [F1]" in f.description


@pytest.mark.parametrize("table,name,remote", [("OTRO", "T1", "N"), ("F2", "%%JOB", "N"), ("F2", "T9", "Y")])
def test_unverifiable_target_is_info(audit, table, name, remote):
    f, = by_rule(audit(xml(job("A", children=force(table, name, remote)), extra_folders=F2)), "CTM019")
    assert f.severity == Severity.INFO


def test_target_in_subfolder_is_not_missing(audit):
    sub = '<SMART_FOLDER FOLDER_NAME="F2"><SUB_FOLDER JOBNAME="S">' + job("T1") + "</SUB_FOLDER></SMART_FOLDER>"
    assert not by_rule(audit(xml(job("A", children=force("F2", "T1")), extra_folders=sub)), "CTM019")


def test_same_target_forced_twice_is_one_finding(audit):
    assert len(by_rule(audit(xml(job("A", children=force("F2", "T9") * 2), extra_folders=F2)), "CTM019")) == 1
