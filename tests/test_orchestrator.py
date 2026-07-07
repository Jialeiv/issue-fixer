import dataclasses as dc
import json
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from fixer.config_loader import ProjectConfig, load
from fixer.diagnoser import DiagnosisReport, ProposedChange
from fixer.issue_source import GhCliError, Issue
from fixer.orchestrator import run_once

FIX = Path(__file__).parent / "fixtures"


def _make_diagnoser_returning(report: DiagnosisReport) -> MagicMock:
    d = MagicMock()
    d.run.return_value = report
    return d


def _stub_workspace(repo_root: Path, monkeypatch: pytest.MonkeyPatch, prepared_file: Path) -> None:
    """Replace workspace_manager.create with one that points to prepared_file's dir."""
    from fixer import workspace_manager
    from fixer.workspace_manager import WorkspaceRef

    monkeypatch.setattr(
        workspace_manager, "create",
        lambda root, branch, issue: WorkspaceRef(path=prepared_file.parent, branch=None),
    )
    monkeypatch.setattr(workspace_manager, "cleanup", lambda root, ws: None)


def test_happy_path_opens_mr(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # 1) Prep a "workspace" with a file we'll patch
    target = tmp_path / "ws" / "SOUL.md"
    target.parent.mkdir()
    target.write_text("## Tool calls\n")

    # 2) Stub workspace_manager
    _stub_workspace(tmp_path, monkeypatch, target)

    # 3) Mock issue source — return 1 backlog issue
    src = MagicMock()
    issue9_body = (FIX / "gh_envelopes" / "issue_get_success.json").read_text()
    issue_data = json.loads(issue9_body)
    src.list_backlog.return_value = [Issue(
        number=9, title=issue_data["title"], body=issue_data["body"],
        status="backlog",
    )]
    src.create_mr.return_value = {
        "url": "https://x/mr/42", "number": 42
    }

    # 4) Mock diagnoser to return a high-conf report
    report = DiagnosisReport(
        root_cause="bot inlined SSO URL",
        evidence_quotes=[{"from": "trace", "text": "x"}],
        proposed_changes=[ProposedChange(
            path="SOUL.md", locate_strategy="exact_string",
            before="## Tool calls\n",
            after="## Tool calls\n\n(use push_auth)\n", rationale="x",
        )],
        confidence=0.85,
    )

    # 5) Patch verifier to always green
    from fixer.verifier import VerificationResult
    monkeypatch.setattr(
        "fixer.verifier.verify",
        lambda cfg, workspace: VerificationResult(
            required_passed=True, required_stderr_tail="",
            optional_passed=True, duration_s=0.0,
        ),
    )

    # 6) Patch mr_builder.build to skip real git push
    from fixer.mr_builder import MRRef
    monkeypatch.setattr(
        "fixer.mr_builder.MRBuilder.build",
        lambda self, **kwargs: MRRef(url="https://x/mr/42", number=42),
    )

    # 7) Patch trace_resolver
    from fixer.trace_resolver import TraceRecord
    monkeypatch.setattr(
        "fixer.trace_resolver.load_trace",
        lambda dir, tid: TraceRecord(turn_span={"name": "turn"}, tool_uses=[], duration_ms=100),
    )

    cfg = load(FIX / "project_configs" / "legacy.yaml")
    # Override trace_dir on the frozen ProjectConfig.repo by rebuilding it
    cfg = dc.replace(cfg, repo=dc.replace(cfg.repo, trace_dir=str(tmp_path)))

    result = run_once(
        cfg=cfg, repo_root=tmp_path, state_dir=tmp_path / "state",
        diagnoser=_make_diagnoser_returning(report), src=src, dry_run=False,
    )
    assert result.processed == 1
    assert len(result.mrs_opened) == 1
    assert result.mrs_opened[0] == "https://x/mr/42"


# ---------------------------------------------------------------------------
# Shared helpers for M11.2 scenarios
# ---------------------------------------------------------------------------

def _make_src_with_issue9(fixtures_path: Path) -> MagicMock:
    """Return a mock GitHubIssueSource that yields 1 backlog issue (number=9)."""
    src = MagicMock()
    src.repo = "acme/legacy"  # matches fixture legacy.yaml repo_path
    issue9_body = (fixtures_path / "gh_envelopes" / "issue_get_success.json").read_text()
    issue_data = json.loads(issue9_body)
    src.list_backlog.return_value = [Issue(
        number=9, title=issue_data["title"], body=issue_data["body"],
        status="backlog",
    )]
    src.create_mr.return_value = {
        "url": "https://x/mr/42", "number": 42
    }
    return src


def _base_report(confidence: float = 0.85, before: str = "## Tool calls\n") -> DiagnosisReport:
    return DiagnosisReport(
        root_cause="bot inlined SSO URL",
        evidence_quotes=[{"from": "trace", "text": "x"}],
        proposed_changes=[ProposedChange(
            path="SOUL.md", locate_strategy="exact_string",
            before=before,
            after="## Tool calls\n\n(use push_auth)\n", rationale="x",
        )],
        confidence=confidence,
    )


def _patch_common(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    target: Path,
) -> None:
    """Apply monkeypatches shared across M11.2 scenarios."""
    _stub_workspace(tmp_path, monkeypatch, target)

    from fixer.verifier import VerificationResult
    monkeypatch.setattr(
        "fixer.verifier.verify",
        lambda cfg, workspace: VerificationResult(
            required_passed=True, required_stderr_tail="",
            optional_passed=True, duration_s=0.0,
        ),
    )

    from fixer.mr_builder import MRRef
    monkeypatch.setattr(
        "fixer.mr_builder.MRBuilder.build",
        lambda self, **kwargs: MRRef(url="https://x/mr/42", number=42),
    )

    from fixer.trace_resolver import TraceRecord
    monkeypatch.setattr(
        "fixer.trace_resolver.load_trace",
        lambda dir, tid: TraceRecord(turn_span={"name": "turn"}, tool_uses=[], duration_ms=100),
    )


def _make_cfg(tmp_path: Path) -> ProjectConfig:
    cfg = load(FIX / "project_configs" / "legacy.yaml")
    return dc.replace(cfg, repo=dc.replace(cfg.repo, trace_dir=str(tmp_path)))


# ---------------------------------------------------------------------------
# M11.2a: low confidence → comment_only
# ---------------------------------------------------------------------------

def test_low_confidence_comments_no_mr(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    target = tmp_path / "ws" / "SOUL.md"
    target.parent.mkdir()
    target.write_text("## Tool calls\n")

    _patch_common(monkeypatch, tmp_path, target)
    src = _make_src_with_issue9(FIX)

    # Low confidence (0.3) → final_conf = 0.3 * 1.0 * 1.0 = 0.3 < threshold 0.7
    report = _base_report(confidence=0.3)

    result = run_once(
        cfg=_make_cfg(tmp_path),
        repo_root=tmp_path, state_dir=tmp_path / "state",
        diagnoser=_make_diagnoser_returning(report), src=src, dry_run=False,
    )

    assert result.comments_left == [9]
    assert result.mrs_opened == []
    comment_body: str = src.comment.call_args[0][1]
    assert "confidence" in comment_body


# ---------------------------------------------------------------------------
# M11.2b: anchors invalid (pass_rate == 0) → comment_only
# ---------------------------------------------------------------------------

def test_anchors_invalid_comments_no_mr(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    target = tmp_path / "ws" / "SOUL.md"
    target.parent.mkdir()
    target.write_text("## Tool calls\n")

    _patch_common(monkeypatch, tmp_path, target)
    src = _make_src_with_issue9(FIX)

    # before string not present in target → pass_rate == 0; high confidence proves validator gates it
    report = _base_report(confidence=0.9, before="this string is not in SOUL.md")

    result = run_once(
        cfg=_make_cfg(tmp_path),
        repo_root=tmp_path, state_dir=tmp_path / "state",
        diagnoser=_make_diagnoser_returning(report), src=src, dry_run=False,
    )

    assert result.comments_left == [9]
    assert result.mrs_opened == []
    comment_body: str = src.comment.call_args[0][1]
    assert "anchors no longer exist" in comment_body


# ---------------------------------------------------------------------------
# M11.2c: verification.required red → comment_only
# ---------------------------------------------------------------------------

def test_verification_red_comments_no_mr(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    target = tmp_path / "ws" / "SOUL.md"
    target.parent.mkdir()
    target.write_text("## Tool calls\n")

    _patch_common(monkeypatch, tmp_path, target)

    # Override new verifier API: baseline empty, post-patch introduces new fail
    from fixer.verifier import VerificationResult
    monkeypatch.setattr("fixer.verifier.collect_baseline_failures", lambda cfg, ws: set())
    monkeypatch.setattr(
        "fixer.verifier.verify_with_baseline",
        lambda cfg, workspace, baseline: VerificationResult(
            required_passed=False,
            required_stderr_tail="FAILED tests/test_x.py::test_foo",
            optional_passed=False,
            duration_s=0.1,
            new_failures=("tests/test_x.py::test_foo",),
            pre_existing_failures=(),
        ),
    )

    src = _make_src_with_issue9(FIX)
    report = _base_report(confidence=0.9)

    result = run_once(
        cfg=_make_cfg(tmp_path),
        repo_root=tmp_path, state_dir=tmp_path / "state",
        diagnoser=_make_diagnoser_returning(report), src=src, dry_run=False,
    )

    assert result.comments_left == [9]
    assert result.mrs_opened == []
    comment_body: str = src.comment.call_args[0][1]
    assert "FAILED tests/test_x.py" in comment_body


# ---------------------------------------------------------------------------
# M11.2d: state already terminal → skipped (processed == 0)
# ---------------------------------------------------------------------------

def test_terminal_state_skipped(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    target = tmp_path / "ws" / "SOUL.md"
    target.parent.mkdir()
    target.write_text("## Tool calls\n")

    _patch_common(monkeypatch, tmp_path, target)
    src = _make_src_with_issue9(FIX)

    # Pre-write a terminal state (mr_open) for issue 9
    state_dir = tmp_path / "state"
    state_dir.mkdir(parents=True)
    (state_dir / "9.json").write_text(
        '{"issue_number":9,"status":"mr_open","retry_count":0,'
        '"last_attempt_at":0,"mr_url":"https://prev/mr/1","error":null}'
    )

    report = _base_report(confidence=0.9)

    result = run_once(
        cfg=_make_cfg(tmp_path),
        repo_root=tmp_path, state_dir=state_dir,
        diagnoser=_make_diagnoser_returning(report), src=src, dry_run=False,
    )

    assert result.processed == 0
    src.create_mr.assert_not_called()
    src.comment.assert_not_called()


# ---------------------------------------------------------------------------
# M11.2e: SSO expired on list_backlog → silent batch skip
# ---------------------------------------------------------------------------

def test_sso_expired_silent_skip(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from fixer.issue_source import AuthExpiredError

    target = tmp_path / "ws" / "SOUL.md"
    target.parent.mkdir()
    target.write_text("## Tool calls\n")

    _patch_common(monkeypatch, tmp_path, target)
    src = MagicMock()
    src.list_backlog.side_effect = AuthExpiredError("auth expired")

    report = _base_report(confidence=0.9)

    # Must NOT raise — returns normally with processed == 0
    result = run_once(
        cfg=_make_cfg(tmp_path),
        repo_root=tmp_path, state_dir=tmp_path / "state",
        diagnoser=_make_diagnoser_returning(report), src=src, dry_run=False,
    )

    assert result.processed == 0


# ---------------------------------------------------------------------------
# M11.2f: uncaught exception → internal_error state, no raise to caller
# ---------------------------------------------------------------------------

def test_uncaught_exception_records_internal_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    target = tmp_path / "ws" / "SOUL.md"
    target.parent.mkdir()
    target.write_text("## Tool calls\n")

    _patch_common(monkeypatch, tmp_path, target)
    src = _make_src_with_issue9(FIX)

    # Diagnoser raises arbitrary exception — orchestrator's outer try/except
    # should swallow it, record as internal_error, and continue (no re-raise).
    diagnoser = MagicMock()
    diagnoser.run.side_effect = RuntimeError("disk full")

    state_dir = tmp_path / "state"

    # Must NOT raise to caller
    result = run_once(
        cfg=_make_cfg(tmp_path),
        repo_root=tmp_path, state_dir=state_dir,
        diagnoser=diagnoser, src=src, dry_run=False,
    )

    # The batch records the failure
    assert len(result.failures) == 1
    issue_num, err_msg = result.failures[0]
    assert issue_num == 9
    assert "disk full" in err_msg

    # State file written with internal_error status
    state_file = state_dir / "9.json"
    assert state_file.exists()
    state_data = json.loads(state_file.read_text())
    assert state_data["status"] == "internal_error"
    assert "disk full" in (state_data.get("error") or "")


# ---------------------------------------------------------------------------
# M11.3: permanent_failure after 3 retries → lark alert
# ---------------------------------------------------------------------------

def test_permanent_failure_after_3_retries_alerts_lark(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """When gh mr create fails 3 times, status becomes permanent_failure and lark.push is called."""
    target = tmp_path / "ws" / "SOUL.md"
    target.parent.mkdir()
    target.write_text("## Tool calls\n")

    _patch_common(monkeypatch, tmp_path, target)

    # Override builder.build to raise GhCliError
    monkeypatch.setattr(
        "fixer.mr_builder.MRBuilder.build",
        lambda self, **kw: (_ for _ in ()).throw(GhCliError("mr create exit 1")),
    )

    # Pre-write state for issue 9 with retry_count=2 (next bump becomes 3 → permanent_failure)
    state_dir = tmp_path / "state"
    state_dir.mkdir(parents=True)
    (state_dir / "9.json").write_text(
        '{"issue_number":9,"status":"pending_retry","retry_count":2,'
        '"last_attempt_at":0,"mr_url":null,"error":null}'
    )

    # Mock lark_alerter.push to capture invocation
    push_calls: list[str] = []

    def _fake_push(msg: str, **kw: object) -> bool:
        push_calls.append(msg)
        return True

    monkeypatch.setattr("fixer.lark_alerter.push", _fake_push)

    src = _make_src_with_issue9(FIX)
    report = _base_report(confidence=0.9)

    # Must NOT raise
    run_once(
        cfg=_make_cfg(tmp_path),
        repo_root=tmp_path, state_dir=state_dir,
        diagnoser=_make_diagnoser_returning(report), src=src, dry_run=False,
    )

    # State shows permanent_failure
    state_data = json.loads((state_dir / "9.json").read_text())
    assert state_data["status"] == "permanent_failure"

    # lark_alerter.push was called exactly once with right message
    assert len(push_calls) == 1
    assert "permanent_failure" in push_calls[0]
    assert "#9" in push_calls[0]


# ---------------------------------------------------------------------------
# K-residual lesson (spec § 14.3): verbose per-stage INFO logging
# ---------------------------------------------------------------------------

def test_verbose_logging_per_stage(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Happy path must emit at least 5 per-stage INFO log lines."""
    target = tmp_path / "ws" / "SOUL.md"
    target.parent.mkdir()
    target.write_text("## Tool calls\n")

    _patch_common(monkeypatch, tmp_path, target)
    src = _make_src_with_issue9(FIX)
    report = _base_report(confidence=0.85)

    import logging
    with caplog.at_level(logging.INFO, logger="fixer.orchestrator"):
        run_once(
            cfg=_make_cfg(tmp_path),
            repo_root=tmp_path, state_dir=tmp_path / "state",
            diagnoser=_make_diagnoser_returning(report), src=src, dry_run=False,
        )

    text = caplog.text
    assert "parsed: trace=" in text, "missing: issue parsed log"
    assert "trace loaded:" in text, "missing: trace loaded log"
    assert "diagnosed: conf=" in text, "missing: diagnosis complete log"
    assert "validator: pass_rate=" in text, "missing: validation result log"
    assert "patcher:" in text, "missing: patch applied log"
    assert "verifier: passed=" in text, "missing: verification tier-1 log"
    assert "baseline:" in text, "missing: baseline collection log"
    assert "final_conf=" in text, "missing: final confidence log"
    assert "MR opened" in text, "missing: MR opened log"


# ---------------------------------------------------------------------------
# spec § 4.2: DiagnosisReport JSON persisted to diagnoses_dir
# ---------------------------------------------------------------------------

def test_diagnosis_report_persisted_to_disk(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Happy path: after run_once a JSON file is written to diagnoses_dir."""
    import re

    target = tmp_path / "ws" / "SOUL.md"
    target.parent.mkdir()
    target.write_text("## Tool calls\n")

    _patch_common(monkeypatch, tmp_path, target)
    src = _make_src_with_issue9(FIX)
    report = _base_report(confidence=0.85)

    diagnoses_dir = tmp_path / "diagnoses"

    run_once(
        cfg=_make_cfg(tmp_path),
        repo_root=tmp_path, state_dir=tmp_path / "state",
        diagnoser=_make_diagnoser_returning(report), src=src, dry_run=False,
        diagnoses_dir=diagnoses_dir,
    )

    # Exactly 1 JSON file written
    files = list(diagnoses_dir.glob("*.json"))
    assert len(files) == 1

    # Filename matches {issue#}-{8 hex chars}.json
    assert re.match(r"^9-[0-9a-f]{8}\.json$", files[0].name), f"bad filename: {files[0].name}"

    # Content round-trips correctly
    data = json.loads(files[0].read_text())
    assert data["root_cause"] == report.root_cause
    assert data["confidence"] == pytest.approx(0.85)


# ---------------------------------------------------------------------------
# 2026-05-20 ADR · anchors_invalid label refinement
# ---------------------------------------------------------------------------

def _read_state(state_dir: Path, issue_number: int) -> dict:
    """Helper: load persisted state for an issue."""
    import json as _json
    return _json.loads((state_dir / f"{issue_number}.json").read_text())


def test_validator_fail_labeled_before_no_match_not_anchors_invalid(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """When validator fails because before-string is absent, state.error must be the specific label."""
    target = tmp_path / "ws" / "SOUL.md"
    target.parent.mkdir()
    target.write_text("## Tool calls\n")
    _patch_common(monkeypatch, tmp_path, target)
    src = _make_src_with_issue9(FIX)
    report = _base_report(confidence=0.9, before="this string is not in SOUL.md")

    state_dir = tmp_path / "state"
    run_once(
        cfg=_make_cfg(tmp_path),
        repo_root=tmp_path, state_dir=state_dir,
        diagnoser=_make_diagnoser_returning(report), src=src, dry_run=False,
    )

    persisted = _read_state(state_dir, 9)
    assert persisted["status"] == "comment_only"
    got = persisted["error"]
    assert got == "before_no_match", f"expected before_no_match, got {got}"


def test_no_proposed_changes_labeled_specifically(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """When diagnoser returns 0 changes, state.error must be no_proposed_changes (not anchors_invalid)."""
    target = tmp_path / "ws" / "SOUL.md"
    target.parent.mkdir()
    target.write_text("## Tool calls\n")
    _patch_common(monkeypatch, tmp_path, target)
    src = _make_src_with_issue9(FIX)

    # diagnoser returns empty proposed_changes list
    report = DiagnosisReport(
        root_cause="bot drift",
        evidence_quotes=[],
        proposed_changes=[],
        confidence=0.9,
    )

    state_dir = tmp_path / "state"
    run_once(
        cfg=_make_cfg(tmp_path),
        repo_root=tmp_path, state_dir=state_dir,
        diagnoser=_make_diagnoser_returning(report), src=src, dry_run=False,
    )

    persisted = _read_state(state_dir, 9)
    assert persisted["status"] == "comment_only"
    got = persisted["error"]
    assert got == "no_proposed_changes", f"expected no_proposed_changes, got {got}"


def test_mixed_validator_fail_reasons_labeled_mixed() -> None:
    """Heterogeneous fail_reasons → state.error == \"mixed\"."""
    from fixer.orchestrator import _classify_validator_failure
    assert _classify_validator_failure([
        {"idx": 0, "why": "file_not_found"},
        {"idx": 1, "why": "before_no_match"},
    ]) == "mixed"
    assert _classify_validator_failure([{"idx": 0, "why": "no_changes"}]) == "no_proposed_changes"
    assert _classify_validator_failure([{"idx": 0, "why": "file_not_found"}]) == "file_not_found"
    assert _classify_validator_failure([]) == "anchors_invalid"


# ---------------------------------------------------------------------------
# 2026-05-20 Fix B+D · workspace_files propagation
# ---------------------------------------------------------------------------

def test_workspace_files_passed_to_diagnoser(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """orchestrator must call diagnoser.run with workspace_files kwarg present."""
    target = tmp_path / "ws" / "SOUL.md"
    target.parent.mkdir()
    target.write_text("## Tool calls\n")
    _patch_common(monkeypatch, tmp_path, target)
    src = _make_src_with_issue9(FIX)
    report = _base_report(confidence=0.9)
    diagnoser = _make_diagnoser_returning(report)

    run_once(
        cfg=_make_cfg(tmp_path),
        repo_root=tmp_path, state_dir=tmp_path / "state",
        diagnoser=diagnoser, src=src, dry_run=False,
    )

    assert diagnoser.run.call_count == 1
    kwargs = diagnoser.run.call_args.kwargs
    assert "workspace_files" in kwargs, "workspace_files kwarg missing from diagnoser.run call"
    assert isinstance(kwargs["workspace_files"], list)


# ---------------------------------------------------------------------------
# feishu_notify (2026-06-02): push_to_group on mr_open only.
# ---------------------------------------------------------------------------

def _cfg_with_feishu(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> ProjectConfig:
    from fixer.config_loader import FeishuMrOpened, FeishuNotify
    monkeypatch.setenv("LARK_SELF_OPEN_ID", "ou_test")
    cfg = _make_cfg(tmp_path)
    return dc.replace(
        cfg,
        feishu_notify=FeishuNotify(
            mr_opened=FeishuMrOpened(
                chat_id="oc_group", mention_open_id_env="LARK_SELF_OPEN_ID",
            )
        ),
    )


def test_mr_open_pushes_feishu_group_notification(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    target = tmp_path / "ws" / "SOUL.md"
    target.parent.mkdir()
    target.write_text("## Tool calls\n")
    _patch_common(monkeypatch, tmp_path, target)
    src = _make_src_with_issue9(FIX)
    report = _base_report(confidence=0.9)

    calls: list[dict] = []

    def _fake_group(message: str, **kw: object) -> bool:
        calls.append({"message": message, **kw})
        return True

    monkeypatch.setattr("fixer.lark_alerter.push_to_group", _fake_group)

    run_once(
        cfg=_cfg_with_feishu(tmp_path, monkeypatch),
        repo_root=tmp_path, state_dir=tmp_path / "state",
        diagnoser=_make_diagnoser_returning(report), src=src, dry_run=False,
    )

    assert len(calls) == 1
    c = calls[0]
    assert c["chat_id"] == "oc_group"
    assert c["mention_open_id"] == "ou_test"
    # message carries issue #, repo, issue url, root_cause, MR url
    assert "#9" in c["message"]
    assert "acme/legacy" in c["message"]
    assert "https://github.com/acme/legacy/issues/9" in c["message"]
    assert "bot inlined SSO URL" in c["message"]
    assert "https://x/mr/42" in c["message"]
    # issue url appears before MR url in message
    msg = c["message"]
    assert msg.index("issues/9") < msg.index("https://x/mr/42")


def test_comment_only_does_not_push_feishu_group(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    target = tmp_path / "ws" / "SOUL.md"
    target.parent.mkdir()
    target.write_text("## Tool calls\n")
    _patch_common(monkeypatch, tmp_path, target)
    src = _make_src_with_issue9(FIX)
    # low confidence → comment_only, no MR
    report = _base_report(confidence=0.2)

    calls: list = []
    monkeypatch.setattr(
        "fixer.lark_alerter.push_to_group",
        lambda message, **kw: calls.append(message) or True,
    )

    run_once(
        cfg=_cfg_with_feishu(tmp_path, monkeypatch),
        repo_root=tmp_path, state_dir=tmp_path / "state",
        diagnoser=_make_diagnoser_returning(report), src=src, dry_run=False,
    )

    assert calls == []


def test_mr_open_notification_issue_url_uses_src_repo(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """issue_url in notification uses src.repo (not cfg.repo.repo_path).

    For myservice signal issues, fix_repo = "acme/myservice" which
    happens to equal repo.repo_path = "acme/myservice".  This test exercises
    the path explicitly by overriding src.repo to a distinct value so we can
    verify the URL is constructed from src.repo rather than cfg.repo.
    """
    target = tmp_path / "ws" / "SOUL.md"
    target.parent.mkdir()
    target.write_text("## Tool calls\n")
    _patch_common(monkeypatch, tmp_path, target)

    # Use a src whose .repo mimics acme/myservice (different from the fixture
    # cfg's repo_path = acme/legacy).
    src = _make_src_with_issue9(FIX)
    src.repo = "acme/myservice"

    report = _base_report(confidence=0.9)

    calls: list[dict] = []

    def _fake_group(message: str, **kw: object) -> bool:
        calls.append({"message": message, **kw})
        return True

    monkeypatch.setattr("fixer.lark_alerter.push_to_group", _fake_group)

    run_once(
        cfg=_cfg_with_feishu(tmp_path, monkeypatch),
        repo_root=tmp_path, state_dir=tmp_path / "state",
        diagnoser=_make_diagnoser_returning(report), src=src, dry_run=False,
    )

    assert len(calls) == 1
    msg = calls[0]["message"]
    # issue URL uses acme/myservice (src.repo), not acme/legacy (cfg.repo)
    assert "https://github.com/acme/myservice/issues/9" in msg
    assert "acme/legacy/issues" not in msg
    # MR url still present
    assert "https://x/mr/42" in msg
    # ordering: issue url before MR url
    assert msg.index("acme/myservice/issues/9") < msg.index("https://x/mr/42")


def test_mr_open_without_feishu_config_does_not_raise(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """feishu_notify absent → MR still opens, no notification, no crash."""
    target = tmp_path / "ws" / "SOUL.md"
    target.parent.mkdir()
    target.write_text("## Tool calls\n")
    _patch_common(monkeypatch, tmp_path, target)
    src = _make_src_with_issue9(FIX)
    report = _base_report(confidence=0.9)

    calls: list = []
    monkeypatch.setattr(
        "fixer.lark_alerter.push_to_group",
        lambda message, **kw: calls.append(message) or True,
    )

    result = run_once(
        cfg=_make_cfg(tmp_path),  # no feishu_notify
        repo_root=tmp_path, state_dir=tmp_path / "state",
        diagnoser=_make_diagnoser_returning(report), src=src, dry_run=False,
    )

    assert len(result.mrs_opened) == 1
    assert calls == []  # never called when config absent


def test_fixer_mr_span_records_gh_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """P2.c regression guard: when builder.build raises GhCliError, the
    fixer.mr span must record status=ERROR and error.kind=GhCliError.

    This is the orchestrator-level integration of:
    - P2.b wrap (commit 4a07d16): fixer.mr wraps builder.build
    - P2.c universal error.kind (commit d92c31c): emit_span auto-tags bag
      with type(e).__name__ on exception

    If either is reverted, this test fails. Without this test, the wrap-then-
    fail path is only exercised by the existing permanent_failure test which
    doesn't inspect span content.
    """
    target = tmp_path / "ws" / "SOUL.md"
    target.parent.mkdir()
    target.write_text("## Tool calls\n")

    _patch_common(monkeypatch, tmp_path, target)
    monkeypatch.setattr(
        "fixer.mr_builder.MRBuilder.build",
        lambda self, **kw: (_ for _ in ()).throw(GhCliError("mr create exit 1")),
    )

    # Install a span-collecting exporter so we can introspect what got emitted.
    from fixer import observability as obs

    collected: list = []

    class _Collector:
        drop_count = 0

        def export(self, records):
            collected.extend(records)

    monkeypatch.setattr(obs._state, "exporter", _Collector())

    # Pre-write state so a single failed attempt does NOT escalate to permanent_failure.
    state_dir = tmp_path / "state"
    state_dir.mkdir(parents=True)
    (state_dir / "9.json").write_text(
        '{"issue_number":9,"status":"pending_retry","retry_count":0,'
        '"last_attempt_at":0,"mr_url":null,"error":null}'
    )

    src = _make_src_with_issue9(FIX)
    report = _base_report(confidence=0.9)

    run_once(
        cfg=_make_cfg(tmp_path),
        repo_root=tmp_path, state_dir=state_dir,
        diagnoser=_make_diagnoser_returning(report), src=src, dry_run=False,
    )

    # Find the fixer.mr span among collected
    mr_spans = [s for s in collected if s.name == "fixer.mr"]
    assert len(mr_spans) == 1, (
        f"expected exactly one fixer.mr span; got {len(mr_spans)} (names: {[s.name for s in collected]})"
    )
    mr = mr_spans[0]
    assert mr.status_code == "ERROR", (
        f"expected ERROR status on failed builder.build; got {mr.status_code}"
    )
    assert mr.attributes.get("error.kind") == "GhCliError", (
        f"expected error.kind=GhCliError; got {mr.attributes.get('error.kind')!r} "
        f"(all attrs: {mr.attributes})"
    )
    # And the start-time-known attrs still made it onto the span.
    assert mr.attributes.get("fixer.issue_id") == 9
    # mr_url should NOT be set since build never returned a ref.
    assert "fixer.mr_url" not in mr.attributes
