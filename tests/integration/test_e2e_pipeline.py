import dataclasses as dc
import json
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from fixer.config_loader import load
from fixer.diagnoser import DiagnosisReport, ProposedChange
from fixer.issue_source import Issue
from fixer.orchestrator import run_once

FIX = Path(__file__).parent.parent / "fixtures"


@pytest.fixture
def workspace(tmp_path):
    """Simulate a legacy repo checkout with files diagnoser will patch."""
    (tmp_path / "SOUL.md").write_text("# SOUL\n## Tool calls\n")
    return tmp_path


def test_e2e_three_issues_mocked(tmp_path, monkeypatch, workspace):
    """Full pipeline against 3 ground-truth issues — all paths exercised."""
    src = MagicMock()

    # Build 3 Issues from harvested envelopes
    real_9 = json.loads((FIX / "gh_envelopes" / "issue_get_success.json").read_text())
    backlog = [
        Issue(number=9, title=real_9["title"], body=real_9["body"], status="backlog"),
        Issue(number=10, title="t10", body="## Symptom\nx\n\n## Trace\ntrace_id: 13641e8bee6ee8d16ba973bc947006a1\n- tags: hallucinated_psm\n- branch: deep\n", status="backlog"),
        Issue(number=11, title="t11", body="## Symptom\nx\n\n## Trace\ntrace_id: 10469146f5ac2edfbd5317c7568e340d\n- tags: responsibility_dodge\n- branch: deep\n", status="backlog"),
    ]
    src.list_backlog.return_value = backlog
    src.create_mr.return_value = {"url": "https://x/mr/1", "number": 1}

    # Diagnoser returns increasing-confidence reports
    d = MagicMock()
    d.run.side_effect = [
        DiagnosisReport(
            root_cause="r1",
            evidence_quotes=[{"from": "trace", "text": "x"}],
            proposed_changes=[ProposedChange(path="SOUL.md", locate_strategy="exact_string",
                                              before="## Tool calls\n", after="## Tool calls\n\n+\n", rationale="x")],
            confidence=0.85,
        ),
        DiagnosisReport(
            root_cause="r2",
            evidence_quotes=[{"from": "trace", "text": "x"}],
            proposed_changes=[ProposedChange(path="missing.py", locate_strategy="exact_string",
                                              before="x", after="y", rationale="x")],
            confidence=0.9,  # but anchors won't match → comment_only
        ),
        DiagnosisReport(
            root_cause="r3",
            evidence_quotes=[{"from": "trace", "text": "x"}],
            proposed_changes=[ProposedChange(path="SOUL.md", locate_strategy="exact_string",
                                              before="# SOUL\n", after="# soul\n", rationale="x")],
            confidence=0.5,  # below threshold → comment_only
        ),
    ]

    # Stub workspace_manager + verifier + mr_builder
    from fixer import verifier, workspace_manager
    from fixer.mr_builder import MRBuilder, MRRef
    from fixer.workspace_manager import WorkspaceRef

    monkeypatch.setattr(workspace_manager, "create", lambda r, b, n: WorkspaceRef(path=workspace, branch=None))
    monkeypatch.setattr(workspace_manager, "cleanup", lambda r, w: None)
    monkeypatch.setattr(verifier, "verify",
        lambda cfg, workspace: verifier.VerificationResult(
            required_passed=True, required_stderr_tail="", optional_passed=True, duration_s=0.0,
        ))
    monkeypatch.setattr(MRBuilder, "build", lambda self, **kw: MRRef(url="https://x/mr/1", number=1))

    # Stub trace_resolver for 3 trace_ids
    from fixer import trace_resolver
    from fixer.trace_resolver import TraceRecord
    monkeypatch.setattr(trace_resolver, "load_trace",
        lambda d, tid: TraceRecord(turn_span={"name": "turn"}, tool_uses=[], duration_ms=100))

    cfg = load(FIX / "project_configs" / "legacy.yaml")
    cfg = dc.replace(cfg, repo=dc.replace(cfg.repo, trace_dir=str(tmp_path)))
    result = run_once(
        cfg=cfg, repo_root=workspace, state_dir=tmp_path / "state",
        diagnoser=d, src=src, dry_run=False,
    )
    assert result.processed == 3
    assert len(result.mrs_opened) == 1   # issue 9 (conf 0.85, anchors match)
    assert len(result.comments_left) == 2  # 10 (anchors invalid), 11 (below threshold)
