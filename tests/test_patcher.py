from fixer.diagnoser import DiagnosisReport, ProposedChange
from fixer.patcher import PatchResult, apply


def _report(changes):
    return DiagnosisReport(
        root_cause="x", evidence_quotes=[], proposed_changes=changes, confidence=0.8,
    )


def test_apply_exact_string(tmp_path):
    f = tmp_path / "a.py"
    f.write_text("hello\nworld\n")
    report = _report([
        ProposedChange(path="a.py", locate_strategy="exact_string",
                       before="hello\n", after="HELLO\n", rationale=""),
    ])
    result = apply(report, workspace=tmp_path)
    assert isinstance(result, PatchResult)
    assert f.read_text() == "HELLO\nworld\n"
    assert "a.py" in result.files_touched


def test_apply_new_file(tmp_path):
    report = _report([
        ProposedChange(path="new.md", locate_strategy="new_file",
                       before=None, after="# New\n", rationale=""),
    ])
    apply(report, workspace=tmp_path)
    assert (tmp_path / "new.md").read_text() == "# New\n"


def test_apply_creates_parent_dirs(tmp_path):
    report = _report([
        ProposedChange(path="deep/sub/new.md", locate_strategy="new_file",
                       before=None, after="x", rationale=""),
    ])
    apply(report, workspace=tmp_path)
    assert (tmp_path / "deep" / "sub" / "new.md").read_text() == "x"
