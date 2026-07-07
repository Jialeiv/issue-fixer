from fixer.diagnoser import DiagnosisReport, ProposedChange
from fixer.validator import validate


def _report(changes):
    return DiagnosisReport(
        root_cause="x", evidence_quotes=[], proposed_changes=changes, confidence=0.8,
    )


def test_exact_string_unique_passes(tmp_path):
    f = tmp_path / "a.py"
    f.write_text("hello\nworld\n")
    report = _report([
        ProposedChange(path="a.py", locate_strategy="exact_string",
                       before="hello\n", after="HELLO\n", rationale="x"),
    ])
    result = validate(report, workspace=tmp_path, max_diff_lines=50)
    assert result.pass_rate == 1.0
    assert result.fail_reasons == []


def test_file_not_found(tmp_path):
    report = _report([
        ProposedChange(path="missing.py", locate_strategy="exact_string",
                       before="x", after="y", rationale=""),
    ])
    result = validate(report, workspace=tmp_path, max_diff_lines=50)
    assert result.pass_rate == 0.0
    assert result.fail_reasons[0]["why"] == "file_not_found"


def test_before_string_not_found(tmp_path):
    f = tmp_path / "a.py"
    f.write_text("hello\n")
    report = _report([
        ProposedChange(path="a.py", locate_strategy="exact_string",
                       before="goodbye", after="x", rationale=""),
    ])
    result = validate(report, workspace=tmp_path, max_diff_lines=50)
    assert result.pass_rate == 0.0
    assert result.fail_reasons[0]["why"] == "before_no_match"


def test_before_string_ambiguous(tmp_path):
    f = tmp_path / "a.py"
    f.write_text("foo\nfoo\nfoo\n")
    report = _report([
        ProposedChange(path="a.py", locate_strategy="exact_string",
                       before="foo\n", after="bar\n", rationale=""),
    ])
    result = validate(report, workspace=tmp_path, max_diff_lines=50)
    assert result.fail_reasons[0]["why"] == "before_ambiguous"


def test_new_file_path_taken(tmp_path):
    (tmp_path / "x.py").write_text("exists")
    report = _report([
        ProposedChange(path="x.py", locate_strategy="new_file",
                       before=None, after="new", rationale=""),
    ])
    result = validate(report, workspace=tmp_path, max_diff_lines=50)
    assert result.fail_reasons[0]["why"] == "new_file_path_taken"


def test_diff_too_large(tmp_path):
    f = tmp_path / "a.py"
    f.write_text("x")
    report = _report([
        ProposedChange(path="a.py", locate_strategy="exact_string",
                       before="x", after="y\n" * 300, rationale=""),
    ])
    result = validate(report, workspace=tmp_path, max_diff_lines=50)
    assert result.fail_reasons[0]["why"] == "diff_too_large"
