"""TDD for fixer.self_correct — feed workspace truth back and retry on anchor fail.

Uses the real validator + a temp workspace, so the self-correction logic is
verified deterministically without any LLM call.
"""
from __future__ import annotations

from pathlib import Path

from fixer.diagnoser import DiagnosisReport, ProposedChange
from fixer.self_correct import build_correction_feedback, diagnose_with_correction
from fixer.validator import validate


def _report(changes: list[ProposedChange], confidence: float = 0.5) -> DiagnosisReport:
    return DiagnosisReport(
        root_cause="root cause text long enough",
        evidence_quotes=[{"from": "trace", "text": "t"}],
        proposed_changes=changes,
        confidence=confidence,
    )


def _val_fn(ws: Path):
    return lambda rep: validate(rep, workspace=ws, max_diff_lines=200)


# --- build_correction_feedback -------------------------------------------

def test_feedback_new_file_path_taken(tmp_path):
    f = tmp_path / "templates" / "meta" / "SOUL.md.template"
    f.parent.mkdir(parents=True)
    f.write_text("# SOUL.md\nexisting content\n", encoding="utf-8")
    rep = _report([ProposedChange(
        path="templates/meta/SOUL.md.template",
        locate_strategy="new_file", after="new", before=None, rationale="r")])
    valid = validate(rep, tmp_path, max_diff_lines=200)
    assert valid.pass_rate == 0.0
    fb = build_correction_feedback(rep, valid, tmp_path).lower()
    assert "already exists" in fb
    assert "exact_string" in fb
    assert "templates/meta/soul.md.template" in fb


def test_feedback_before_no_match_shows_real_content(tmp_path):
    (tmp_path / "f.md").write_text("actual line one\nactual line two\n", encoding="utf-8")
    rep = _report([ProposedChange(
        path="f.md", locate_strategy="exact_string",
        before="# SOUL", after="x", rationale="r")])
    valid = validate(rep, tmp_path, max_diff_lines=200)
    fb = build_correction_feedback(rep, valid, tmp_path)
    assert "before" in fb.lower() and "not found" in fb.lower()
    assert "actual line one" in fb  # real file content fed back


def test_feedback_before_ambiguous(tmp_path):
    (tmp_path / "f.md").write_text("dup\ndup\n", encoding="utf-8")
    rep = _report([ProposedChange(
        path="f.md", locate_strategy="exact_string",
        before="dup", after="x", rationale="r")])
    valid = validate(rep, tmp_path, max_diff_lines=200)
    fb = build_correction_feedback(rep, valid, tmp_path).lower()
    assert "ambiguous" in fb or "multiple" in fb or "2 times" in fb


# --- diagnose_with_correction --------------------------------------------

def test_recovers_after_feedback(tmp_path):
    (tmp_path / "f.md").write_text("hello world\n", encoding="utf-8")
    bad = _report([ProposedChange(path="f.md", locate_strategy="exact_string",
                                  before="NONEXISTENT", after="x", rationale="r")])
    good = _report([ProposedChange(path="f.md", locate_strategy="exact_string",
                                   before="hello world", after="hello world\nadded", rationale="r")])
    seq = [bad, good]
    calls: list[str] = []

    def diag(correction_feedback: str = ""):
        calls.append(correction_feedback)
        return seq[len(calls) - 1]

    report, valid = diagnose_with_correction(diag, _val_fn(tmp_path), tmp_path, max_retries=1)
    assert valid.pass_rate == 1.0      # recovered
    assert calls[0] == ""              # first attempt: no feedback
    assert calls[1] != ""              # retry carried feedback
    assert "nonexistent" in calls[1].lower() or "not found" in calls[1].lower()


def test_no_retry_when_first_attempt_clean(tmp_path):
    (tmp_path / "f.md").write_text("hello\n", encoding="utf-8")
    good = _report([ProposedChange(path="f.md", locate_strategy="exact_string",
                                   before="hello", after="hello\nx", rationale="r")])
    calls: list[str] = []

    def diag(correction_feedback: str = ""):
        calls.append(correction_feedback)
        return good

    report, valid = diagnose_with_correction(diag, _val_fn(tmp_path), tmp_path, max_retries=2)
    assert valid.pass_rate == 1.0
    assert len(calls) == 1             # no retry needed


def test_gives_up_after_max_retries(tmp_path):
    (tmp_path / "f.md").write_text("hello\n", encoding="utf-8")
    bad = _report([ProposedChange(path="f.md", locate_strategy="exact_string",
                                  before="NOPE", after="x", rationale="r")])

    def diag(correction_feedback: str = ""):
        return bad

    report, valid = diagnose_with_correction(diag, _val_fn(tmp_path), tmp_path, max_retries=2)
    assert valid.pass_rate < 1.0       # still failing, gave up gracefully
