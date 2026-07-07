import json
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from fixer.diagnoser import (
    Diagnoser,
    DiagnosisFailedError,
    DiagnosisReport,
)

FIX = Path(__file__).parent / "fixtures" / "diagnosis_reports"


SAMPLE_VALID = {
    "root_cause": "bot inlined the SSO URL into reply instead of using push_auth_request.sh",
    "evidence_quotes": [{"from": "trace", "text": "tool_use Bash with db client failed 403"}],
    "proposed_changes": [
        {
            "path": "templates/meta/CLAUDE.md",
            "locate_strategy": "exact_string",
            "before": "## Tool calls\n",
            "after": "## Tool calls\n\nWhen any tool returns SSO error, run scripts/push_auth_request.sh and reply 'sent auth link'.\n",
            "rationale": "teach the bot the standard auth-recovery protocol",
        }
    ],
    "confidence": 0.75,
    "meta_repo_changes_needed": [],
}


def _mock_claude_returns(stdout: str):
    cp = MagicMock()
    cp.returncode = 0
    cp.stdout = stdout
    cp.stderr = ""
    return patch("subprocess.run", return_value=cp)


def test_diagnoser_happy_path():
    d = Diagnoser()
    with _mock_claude_returns(json.dumps(SAMPLE_VALID)):
        report = d.run(
            issue_title="x", issue_body="y", expected=None,
            trace_json={"turn": {"name": "turn"}, "tools": []},
            context_hints=[],
            workspace_files=['templates/meta/CLAUDE.md.template'],
        )
    assert isinstance(report, DiagnosisReport)
    assert report.confidence == 0.75
    assert len(report.proposed_changes) == 1


def test_invalid_json_raises_after_retry_once():
    d = Diagnoser(retry_on_invalid=True)
    cp = MagicMock()
    cp.returncode = 0
    cp.stdout = "not json"
    cp.stderr = ""
    with patch("subprocess.run", return_value=cp) as m:
        with pytest.raises(DiagnosisFailedError):
            d.run(issue_title="x", issue_body="y", expected=None,
                  trace_json={}, context_hints=[], workspace_files=['x'])
        assert m.call_count == 2  # original + 1 retry


def test_schema_invalid_raises():
    d = Diagnoser()
    bad = dict(SAMPLE_VALID)
    bad["confidence"] = 1.5  # > 1.0
    with _mock_claude_returns(json.dumps(bad)), pytest.raises(DiagnosisFailedError, match="schema"):
        d.run(issue_title="x", issue_body="y", expected=None,
              trace_json={}, context_hints=[], workspace_files=['x'])


def test_default_timeout_is_300s():
    # 2026-06-02 tune: bumped 180->300 because ~5% of opus diagnose runs hit the
    # 180s ceiling (occasional, not model-quality driven). See commit message.
    assert Diagnoser().timeout == 300.0


def test_timeout_raises():
    import subprocess
    d = Diagnoser(timeout=0.1)
    with (
        patch("subprocess.run", side_effect=subprocess.TimeoutExpired("claude", 0.1)),
        pytest.raises(DiagnosisFailedError, match="timeout"),
    ):
        d.run(issue_title="x", issue_body="y", expected=None,
              trace_json={}, context_hints=[], workspace_files=['x'])


# ---------------------------------------------------------------------------
# 2026-05-20 Fix B+D · workspace_files injection (path grounding)
# ---------------------------------------------------------------------------

def test_render_includes_workspace_files_section():
    d = Diagnoser()
    rendered = d._render(
        title="t", body="b", expected=None,
        trace_json={}, hints=["hint A"],
        workspace_files=["templates/meta/SOUL.md.template", "fixer/orchestrator.py"],
    )
    assert "## Workspace files" in rendered
    assert "templates/meta/SOUL.md.template" in rendered
    assert "fixer/orchestrator.py" in rendered


def test_render_truncates_at_200_files():
    d = Diagnoser()
    files = [f"src/file_{i:03d}.py" for i in range(250)]
    rendered = d._render(
        title="t", body="b", expected=None,
        trace_json={}, hints=[],
        workspace_files=files,
    )
    assert "src/file_000.py" in rendered
    assert "src/file_199.py" in rendered
    assert "src/file_200.py" not in rendered  # truncated
    assert "(truncated, showing first 200 of 250)" in rendered


def test_render_handles_empty_workspace_files():
    d = Diagnoser()
    rendered = d._render(
        title="t", body="b", expected=None,
        trace_json={}, hints=[],
        workspace_files=[],
    )
    assert "(workspace empty or listing failed)" in rendered


def test_prompt_forbids_empty_proposed_changes():
    """Regression guard: the diagnoser prompt must explicitly forbid empty proposed_changes.

    The instruction text is Chinese (2026-06-02 zh-CN translation) but the
    schema field names (proposed_changes / meta_repo_changes_needed) stay
    English — that contract is what this guard protects.
    """
    from fixer.diagnoser import _PROMPT_PATH
    template = _PROMPT_PATH.read_text()
    assert "永远不要返回空的 proposed_changes" in template
    assert "proposed_changes" in template
    assert "meta_repo_changes_needed" in template



def test_prompt_forbids_exact_string_without_before():
    """Regression guard: prompt must explicitly require non-null before for exact_string."""
    from fixer.diagnoser import _PROMPT_PATH
    template = _PROMPT_PATH.read_text()
    assert "exact_string" in template
    assert "requires a non-null" in template or "before_required_for_exact_string" in template


# ---------------------------------------------------------------------------
# 2026-05-25 W4 · self-correction feedback injection
# ---------------------------------------------------------------------------

def test_render_includes_correction_feedback():
    d = Diagnoser()
    rendered = d._render(
        title="t", body="b", expected=None, trace_json={}, hints=[],
        workspace_files=["x"],
        correction_feedback="`f.md` already exists; use exact_string with a unique before.",
    )
    assert "`f.md` already exists" in rendered
    assert "previous attempt" in rendered.lower() or "correction" in rendered.lower()


def test_render_no_correction_section_by_default():
    d = Diagnoser()
    rendered = d._render(
        title="t", body="b", expected=None, trace_json={}, hints=[],
        workspace_files=["x"],
    )
    assert "previous attempt" not in rendered.lower()


def test_run_passes_correction_feedback_into_prompt():
    d = Diagnoser()
    captured = {}

    def fake_call(prompt, cwd=None):
        captured["prompt"] = prompt
        return json.dumps(SAMPLE_VALID)

    with patch.object(d, "_call_claude", side_effect=fake_call):
        d.run(issue_title="x", issue_body="y", expected=None,
              trace_json={}, context_hints=[], workspace_files=["x"],
              correction_feedback="ANCHOR_FEEDBACK_MARKER")
    assert "ANCHOR_FEEDBACK_MARKER" in captured["prompt"]
