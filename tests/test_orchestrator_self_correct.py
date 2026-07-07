"""End-to-end wiring test: self_correct_retries makes the orchestrator retry an
anchor-invalid diagnosis with workspace-truth feedback instead of giving up."""
from __future__ import annotations

import dataclasses as dc
import json
from pathlib import Path
from unittest.mock import MagicMock

from fixer.config_loader import load
from fixer.diagnoser import DiagnosisReport, ProposedChange
from fixer.issue_source import Issue
from fixer.orchestrator import run_once

FIX = Path(__file__).parent / "fixtures"


def _stub_workspace(monkeypatch, prepared_file: Path) -> None:
    from fixer import workspace_manager
    from fixer.workspace_manager import WorkspaceRef
    monkeypatch.setattr(
        workspace_manager, "create",
        lambda root, branch, issue: WorkspaceRef(path=prepared_file.parent, branch=None),
    )
    monkeypatch.setattr(workspace_manager, "cleanup", lambda root, ws: None)


def _green_pipeline(monkeypatch) -> None:
    from fixer.mr_builder import MRRef
    from fixer.trace_resolver import TraceRecord
    from fixer.verifier import VerificationResult
    monkeypatch.setattr("fixer.verifier.verify", lambda cfg, workspace: VerificationResult(
        required_passed=True, required_stderr_tail="", optional_passed=True, duration_s=0.0))
    monkeypatch.setattr("fixer.mr_builder.MRBuilder.build",
                        lambda self, **kw: MRRef(url="https://x/mr/7", number=7))
    monkeypatch.setattr("fixer.trace_resolver.load_trace",
                        lambda d, tid: TraceRecord(turn_span={"name": "turn"}, tool_uses=[], duration_ms=100))


def _src_issue9() -> MagicMock:
    src = MagicMock()
    issue_data = json.loads((FIX / "gh_envelopes" / "issue_get_success.json").read_text())
    src.list_backlog.return_value = [Issue(
        number=9, title=issue_data["title"], body=issue_data["body"], status="backlog")]
    src.create_mr.return_value = {"url": "https://x/mr/7", "number": 7}
    return src


def _bad() -> DiagnosisReport:  # new_file on an existing path -> new_file_path_taken
    return DiagnosisReport(
        root_cause="bot needs an explicit rule added to its persona",
        evidence_quotes=[{"from": "trace", "text": "x"}],
        proposed_changes=[ProposedChange(path="SOUL.md", locate_strategy="new_file",
                                          after="new stuff\n", before=None, rationale="r")],
        confidence=0.85)


def _good() -> DiagnosisReport:
    return DiagnosisReport(
        root_cause="bot needs an explicit rule added to its persona",
        evidence_quotes=[{"from": "trace", "text": "x"}],
        proposed_changes=[ProposedChange(path="SOUL.md", locate_strategy="exact_string",
                                          before="## Tool calls\n",
                                          after="## Tool calls\n\n(rule added)\n", rationale="r")],
        confidence=0.85)


def _cfg(tmp_path, retries: int):
    cfg = load(FIX / "project_configs" / "legacy.yaml")
    return dc.replace(
        cfg,
        repo=dc.replace(cfg.repo, trace_dir=str(tmp_path)),
        fix_contract=dc.replace(cfg.fix_contract, self_correct_retries=retries, draft_threshold=0.5),
    )


def test_self_correction_recovers_anchor_invalid(tmp_path, monkeypatch):
    target = tmp_path / "ws" / "SOUL.md"
    target.parent.mkdir()
    target.write_text("## Tool calls\n")
    _stub_workspace(monkeypatch, target)
    _green_pipeline(monkeypatch)

    diagnoser = MagicMock()
    diagnoser.run.side_effect = [_bad(), _good()]  # bad first, recover on retry

    result = run_once(cfg=_cfg(tmp_path, retries=1), repo_root=tmp_path,
                      state_dir=tmp_path / "state", diagnoser=diagnoser,
                      src=_src_issue9(), dry_run=False)

    assert diagnoser.run.call_count == 2
    second = diagnoser.run.call_args_list[1].kwargs
    assert second.get("correction_feedback")
    assert "exact_string" in second["correction_feedback"].lower()
    assert len(result.mrs_opened) == 1  # recovered → MR opened, not comment_only


def test_self_correction_off_by_default_gives_up(tmp_path, monkeypatch):
    target = tmp_path / "ws" / "SOUL.md"
    target.parent.mkdir()
    target.write_text("## Tool calls\n")
    _stub_workspace(monkeypatch, target)
    _green_pipeline(monkeypatch)

    diagnoser = MagicMock()
    diagnoser.run.side_effect = [_bad()]  # only one attempt expected

    result = run_once(cfg=_cfg(tmp_path, retries=0), repo_root=tmp_path,
                      state_dir=tmp_path / "state", diagnoser=diagnoser,
                      src=_src_issue9(), dry_run=False)

    assert diagnoser.run.call_count == 1   # no retry when feature off
    assert len(result.mrs_opened) == 0     # anchor-invalid → comment_only
