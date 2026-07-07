import re
import subprocess
from pathlib import Path
from unittest.mock import MagicMock, patch

from fixer.body_parser import ParsedIssue
from fixer.diagnoser import DiagnosisReport, ProposedChange
from fixer.mr_builder import MRBuilder, MRRef


def _git_init(path: Path) -> None:
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=path, check=True)
    subprocess.run(["git", "config", "user.email", "t@t.t"], cwd=path, check=True)
    subprocess.run(["git", "config", "user.name", "t"], cwd=path, check=True)
    (path / "x.txt").write_text("seed\n")
    subprocess.run(["git", "add", "."], cwd=path, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "seed"], cwd=path, check=True)


def test_branch_naming_and_commit(tmp_path: Path) -> None:
    _git_init(tmp_path)
    parsed = ParsedIssue(
        expected=None, symptom="x", trace_id="abc123", tags=["t"], branch="deep"
    )
    report = DiagnosisReport(
        root_cause="r",
        evidence_quotes=[],
        confidence=0.8,
        proposed_changes=[
            ProposedChange(
                path="x.txt",
                locate_strategy="exact_string",
                before="seed\n",
                after="SEED\n",
                rationale="x",
            )
        ],
    )
    mock_src = MagicMock()
    mock_src.create_mr.return_value = {
        "url": "https://github.com/acme/myservice/pull/42",
        "number": 42,
    }
    builder = MRBuilder(issue_source=mock_src, branch_prefix="fixer/", mr_target="main")
    # patcher already wrote x.txt
    (tmp_path / "x.txt").write_text("SEED\n")

    with patch.object(MRBuilder, "_git") as mock_git:
        ref = builder.build(
            parsed=parsed,
            report=report,
            workspace=tmp_path,
            issue_number=9,
            issue_title="ISSUE9",
        )

    assert mock_git.call_count >= 4  # checkout + add + commit + push
    assert isinstance(ref, MRRef)
    assert ref.url.endswith("/pull/42")
    mock_src.create_mr.assert_called_once()
    call = mock_src.create_mr.call_args.kwargs
    assert re.match(r"fixer/9-[0-9a-f]{6}$", call["source_branch"])
    assert call["target_branch"] == "main"
    assert "ISSUE9" in call["title"]


def test_mr_description_includes_root_cause_and_diagnosis(tmp_path: Path) -> None:
    _git_init(tmp_path)
    (tmp_path / "x.txt").write_text("SEED\n")  # already patched
    parsed = ParsedIssue(
        expected="should X", symptom="bot Y", trace_id="t", tags=[], branch="deep"
    )
    report = DiagnosisReport(
        root_cause="UNIQUE_ROOT_CAUSE_MARKER",
        evidence_quotes=[{"from": "trace", "text": "evidence123"}],
        proposed_changes=[
            ProposedChange(
                path="x.txt",
                locate_strategy="exact_string",
                before="seed",
                after="SEED",
                rationale="r",
            )
        ],
        confidence=0.81,
        meta_repo_changes_needed=["edit X in main repo"],
    )
    mock_src = MagicMock()
    mock_src.repo = "acme/myservice"
    mock_src.create_mr.return_value = {"url": "https://x/42", "number": 42}
    builder = MRBuilder(issue_source=mock_src, branch_prefix="fixer/", mr_target="main")

    with patch.object(MRBuilder, "_git"):
        builder.build(
            parsed=parsed,
            report=report,
            workspace=tmp_path,
            issue_number=9,
            issue_title="t",
        )

    body = mock_src.create_mr.call_args.kwargs["description"]
    assert "UNIQUE_ROOT_CAUSE_MARKER" in body
    assert "evidence123" in body
    assert "edit X in main repo" in body  # meta_repo_changes surfaced in MR description
    # link back to original issue so reviewers can navigate from MR → issue
    assert "https://github.com/acme/myservice/issues/9" in body
    assert "acme/myservice#9" in body


# ---------------------------------------------------------------------------
# zh-CN MR template (2026-06-02): commit/title/description framework Chinese,
# machine-readable `fixer:` prefix on the commit subject preserved.
# ---------------------------------------------------------------------------

def test_commit_message_is_chinese_keeps_machine_prefix() -> None:
    report = DiagnosisReport(
        root_cause="某根因",
        evidence_quotes=[],
        proposed_changes=[],
        confidence=0.8,
    )
    msg = MRBuilder._commit_message(9, "标题", report)
    # machine-readable subject prefix preserved
    assert msg.startswith("fixer: ")
    assert "修复 issue #9" in msg
    assert "address issue" not in msg


def test_mr_description_uses_chinese_framework() -> None:
    parsed = ParsedIssue(
        expected=None, symptom="x", trace_id="", tags=[], branch=None
    )
    report = DiagnosisReport(
        root_cause="ROOT_ZH",
        evidence_quotes=[{"from": "trace", "text": "EV_ZH"}],
        proposed_changes=[],
        confidence=0.81,
    )
    mock_src = MagicMock()
    mock_src.repo = "acme/myservice"
    builder = MRBuilder(issue_source=mock_src, branch_prefix="fixer/", mr_target="develop")
    body = builder._mr_description(parsed, report, 9)
    assert "由 issue-fixer 自动生成" in body
    assert "## 根本原因" in body
    assert "## 证据" in body
    assert "## 来源 issue" in body
    assert "审核人：" in body
    # English framework gone
    assert "Auto-generated by issue-fixer" not in body
    assert "## Root cause" not in body
    assert "## Source issue" not in body
    # variable values preserved
    assert "ROOT_ZH" in body
    assert "EV_ZH" in body
