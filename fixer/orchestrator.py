"""Glue: pull backlog → diagnose → patch → verify → MR/comment, per issue."""
from __future__ import annotations

import hashlib
import json
import logging
from dataclasses import asdict, dataclass, field
from pathlib import Path

from fixer import (
    body_parser,
    lark_alerter,
    patcher,
    trace_resolver,
    workspace_manager,
)
from fixer import (
    diagnoser as diagnoser_mod,
)
from fixer import (
    mr_builder as mrb_mod,
)
from fixer import observability as obs
from fixer import (
    state_store as ss_mod,
)
from fixer import (
    validator as vmod,
)
from fixer import (
    verifier as vmod2,
)
from fixer.config_loader import ProjectConfig
from fixer.issue_source import GhCliError, GitHubIssueSource, AuthExpiredError
from fixer.self_correct import diagnose_with_correction

log = logging.getLogger(__name__)

DIAGNOSES_DIR_DEFAULT = Path.home() / ".state" / "fixer" / "diagnoses"



def _classify_validator_failure(fail_reasons: list) -> str:
    """Pick a specific error label from validator fail_reasons rather than collapsing to anchors_invalid.

    Returns one of: no_proposed_changes, file_not_found, before_no_match,
    before_ambiguous, before_required_for_exact_string, new_file_path_taken,
    unknown_locate_strategy, diff_too_large, mixed, anchors_invalid (fallback).
    """
    if not fail_reasons:
        return "anchors_invalid"
    whys = {str(f.get("why", "")) for f in fail_reasons}
    if whys == {"no_changes"}:
        return "no_proposed_changes"
    if len(whys) == 1:
        return next(iter(whys))
    return "mixed"


def _list_workspace_files(ws_path: Path) -> list[str]:
    """Return repo-relative file paths via git ls-files. Empty list if not a git workspace."""
    import subprocess as _sp
    out = _sp.run(
        ["git", "-C", str(ws_path), "ls-files"],
        capture_output=True, text=True, timeout=10,
    )
    if out.returncode != 0:
        log.warning("git ls-files failed in %s (rc=%d): %s", ws_path, out.returncode, out.stderr[:200])
        return []
    return [line for line in out.stdout.splitlines() if line]

def _persist_diagnosis(
    diagnoses_dir: Path,
    issue_number: int,
    report: diagnoser_mod.DiagnosisReport,
) -> Path:
    """Atomically write a DiagnosisReport JSON to diagnoses_dir.

    Filename: {issue#}-{sha8}.json where sha8 is first 8 hex of sha256
    over the report's root_cause+confidence — gives a deterministic but
    distinguishable key when the same issue is re-diagnosed.
    """
    diagnoses_dir.mkdir(parents=True, exist_ok=True)
    payload = asdict(report)
    body = json.dumps(payload, indent=2, ensure_ascii=False, sort_keys=True)
    sha = hashlib.sha256(
        f"{report.root_cause}|{report.confidence}".encode()
    ).hexdigest()[:8]
    target = diagnoses_dir / f"{issue_number}-{sha}.json"
    tmp = target.with_suffix(target.suffix + ".tmp")
    tmp.write_text(body, encoding="utf-8")
    tmp.replace(target)
    return target


def _notify_mr_opened(
    cfg: ProjectConfig,
    issue_number: int,
    mr_url: str,
    report: diagnoser_mod.DiagnosisReport,
    *,
    issue_repo: str,
) -> None:
    """Best-effort Feishu group notification when an MR is opened.

    Skips silently when feishu_notify.mr_opened is not configured (backward
    compatible). The open_id to @-mention is read from the env var named in
    mention_open_id_env, so it is never hard-coded into the repo.

    issue_repo: the repo path where the issue lives (src.repo, which equals
    cfg.repo.repo_path is the GitHub owner/repo for both trace issues and signal
    issues — both resolve to the same value via GitHubIssueSource.repo).
    """
    notify = getattr(cfg, "feishu_notify", None)
    mr_cfg = notify.mr_opened if notify else None
    if not mr_cfg or not mr_cfg.chat_id:
        return
    import os
    mention = os.environ.get(mr_cfg.mention_open_id_env or "", "") or None
    root_cause = (report.root_cause or "").strip().replace("\n", " ")
    if len(root_cause) > 200:
        root_cause = root_cause[:200] + "…"
    issue_url = f"https://github.com/{issue_repo}/issues/{issue_number}"
    message = (
        f"**fixer 已为 issue #{issue_number} 开 MR** · `{issue_repo}`\n"
        f"Issue：{issue_url}\n"
        f"根本原因：{root_cause}\n"
        f"MR：{mr_url}"
    )
    lark_alerter.push_to_group(
        message, chat_id=mr_cfg.chat_id, mention_open_id=mention,
    )


@dataclass
class BatchResult:
    processed: int = 0
    mrs_opened: list[str] = field(default_factory=list)
    comments_left: list[int] = field(default_factory=list)
    failures: list[tuple[int, str]] = field(default_factory=list)


def run_once(
    cfg: ProjectConfig,
    *,
    repo_root: Path,
    state_dir: Path,
    diagnoser: diagnoser_mod.Diagnoser,
    src: GitHubIssueSource | None = None,
    dry_run: bool = False,
    diagnoses_dir: Path = DIAGNOSES_DIR_DEFAULT,
) -> BatchResult:
    src = src or GitHubIssueSource(repo=cfg.repo.repo_path)
    state = ss_mod.StateStore(state_dir=state_dir)
    builder = mrb_mod.MRBuilder(
        issue_source=src,
        branch_prefix=cfg.fix_contract.branch_prefix,
        mr_target=cfg.fix_contract.mr_target,
    )
    result = BatchResult()

    try:
        backlog = src.list_backlog(limit=cfg.fix_contract.max_per_batch)
    except AuthExpiredError:
        log.warning("SSO expired; skipping batch")
        return result
    except GhCliError as e:
        log.error("list_backlog failed: %s", e)
        return result

    for issue in backlog:
        if state.is_terminal(issue.number):
            log.info("issue %d terminal; skip", issue.number)
            continue
        result.processed += 1
        try:
            _process_one(issue, cfg, repo_root, state, builder, diagnoser, src, dry_run, result, diagnoses_dir)
        except Exception as e:
            log.exception("issue %d uncaught failure", issue.number)
            state.update(issue.number, status="internal_error", error=str(e))
            result.failures.append((issue.number, str(e)))
    return result


def _process_one(
    issue: object,
    cfg: ProjectConfig,
    repo_root: Path,
    state: ss_mod.StateStore,
    builder: mrb_mod.MRBuilder,
    diagnoser: diagnoser_mod.Diagnoser,
    src: GitHubIssueSource,
    dry_run: bool,
    result: BatchResult,
    diagnoses_dir: Path,
) -> None:
    from fixer.issue_source import Issue
    assert isinstance(issue, Issue)

    state.get_or_create(issue.number)

    parsed = body_parser.parse(issue.body, cfg.issue_contract)
    if isinstance(parsed, body_parser.AmbiguousIssue):
        msg = f"fixer: cannot parse issue body — {parsed.reason}"
        log.info("issue %d ambiguous: %s", issue.number, parsed.reason)
        if not dry_run:
            src.comment(issue.number, msg)
        state.update(issue.number, status="comment_only", error=parsed.reason)
        result.comments_left.append(issue.number)
        return

    log.info(
        "issue %d parsed: trace=%s tags=%s branch=%s",
        issue.number, parsed.trace_id[:8], parsed.tags, parsed.branch,
    )
    with obs.emit_span(
        "fixer.parse",
        attrs={
            "fixer.issue_id": issue.number,
            "fixer.trace_id_ref": parsed.trace_id,
            "fixer.tags": ",".join(parsed.tags or []),
            "fixer.branch": parsed.branch or "",
        },
        parent_trace_id=parsed.trace_id or None,
    ):
        pass

    if parsed.trace_id:
        try:
            trace = trace_resolver.load_trace(cfg.repo.trace_dir, parsed.trace_id)
        except trace_resolver.TraceNotFoundError as e:
            log.info("issue %d trace expired: %s", issue.number, str(e))
            msg = f"fixer: trace expired ({parsed.trace_id[:8]} not in {cfg.repo.trace_dir})"
            if not dry_run:
                src.comment(issue.number, msg)
            state.update(issue.number, status="comment_only", error=str(e))
            result.comments_left.append(issue.number)
            return
    else:
        # signal-flavored issue (aggregate, no single trace): synthesize empty TraceRecord
        # so the rest of the pipeline runs unchanged. Diagnoser falls back to issue_body
        # + workspace_files for evidence (signal body already carries LLM reason +
        # recommendation + suspected_area).
        trace = trace_resolver.TraceRecord(turn_span={}, tool_uses=[])
        log.info("issue %d signal-flavored (no trace_id) — using empty trace", issue.number)

    log.info(
        "issue %d trace loaded: %d tool_uses, duration_ms=%d",
        issue.number, len(trace.tool_uses), trace.duration_ms,
    )
    with obs.emit_span(
        "fixer.trace_load",
        attrs={
            "fixer.issue_id": issue.number,
            "fixer.tool_use_count": len(trace.tool_uses),
            "fixer.trace_duration_ms": trace.duration_ms,
        },
        parent_trace_id=parsed.trace_id or None,
    ):
        pass

    ws = workspace_manager.create(repo_root, cfg.repo.main_branch, issue.number)
    try:
        ws_files = _list_workspace_files(ws.path)
        log.info("issue %d workspace_files: %d files", issue.number, len(ws_files))
        with obs.emit_span(
            "fixer.workspace_files",
            attrs={"fixer.issue_id": issue.number, "fixer.workspace_files_count": len(ws_files)},
            parent_trace_id=parsed.trace_id or None,
        ):
            pass
        # P2.a: wrap diagnose so the collector sees real duration (diagnoser.run() can take 60-90s).
        with obs.emit_span(
            "fixer.diagnose",
            attrs={"fixer.issue_id": issue.number},
            parent_trace_id=parsed.trace_id or None,
        ) as diag_bag:
            def _diag(correction_feedback: str = ""):
                return diagnoser.run(
                    issue_title=issue.title,
                    issue_body=issue.body,
                    expected=parsed.expected,
                    trace_json={"turn": trace.turn_span, "tools": trace.tool_uses},
                    context_hints=cfg.context_hints,
                    workspace_files=ws_files,
                    correction_feedback=correction_feedback,
                    cwd=str(ws.path),     # let claude's Read/Grep/Glob see the worktree
                )

            # W4 anchor self-correction: on anchor-invalid, feed the workspace
            # truth back and retry instead of giving up at comment_only.
            retries = cfg.fix_contract.self_correct_retries
            if retries > 0:
                report, _ = diagnose_with_correction(
                    _diag,
                    lambda rep: vmod.validate(
                        rep, workspace=ws.path,
                        max_diff_lines=cfg.fix_contract.static_validation.max_diff_lines,
                    ),
                    ws.path,
                    max_retries=retries,
                )
                diag_bag["fixer.self_correct_retries"] = retries
            else:
                report = _diag()
            diag_bag["fixer.diagnose_conf"] = report.confidence
            diag_bag["fixer.changes_count"] = len(report.proposed_changes)
            diag_bag["fixer.meta_changes_count"] = len(report.meta_repo_changes_needed)
            diag_bag["fixer.root_cause_preview"] = (report.root_cause or "")[:400]

        log.info(
            "issue %d diagnosed: conf=%.2f changes=%d meta=%d",
            issue.number, report.confidence, len(report.proposed_changes),
            len(report.meta_repo_changes_needed),
        )

        try:
            diag_path = _persist_diagnosis(diagnoses_dir, issue.number, report)
            log.info("issue %d diagnosis persisted: %s", issue.number, diag_path.name)
        except Exception:
            log.warning("issue %d diagnosis persist failed", issue.number, exc_info=True)

        valid = vmod.validate(
            report, workspace=ws.path,
            max_diff_lines=cfg.fix_contract.static_validation.max_diff_lines,
        )
        log.info(
            "issue %d validator: pass_rate=%.2f fails=%s",
            issue.number, valid.pass_rate, [f["why"] for f in valid.fail_reasons],
        )
        with obs.emit_span(
            "fixer.validate",
            attrs={
                "fixer.issue_id": issue.number,
                "fixer.pass_rate": valid.pass_rate,
                "fixer.fail_reasons": ",".join(str(f.get("why","")) for f in valid.fail_reasons),
            },
            parent_trace_id=parsed.trace_id or None,
        ):
            pass
        if valid.pass_rate == 0.0:
            error_label = _classify_validator_failure(valid.fail_reasons)
            log.info("issue %d %s → comment_only", issue.number, error_label)
            msg = "fixer: diagnosis anchors no longer exist in source — manual audit:\n\n" + report.root_cause
            if not dry_run:
                src.comment(issue.number, msg)
            state.update(issue.number, status="comment_only", error=error_label)
            result.comments_left.append(issue.number)
            return

        # P2.c: wrap collect_baseline_failures (runs pytest, can take 30-60s)
        # so the collector sees real duration. Mirrors P2.a/P2.b pattern.
        with obs.emit_span(
            "fixer.baseline",
            attrs={"fixer.issue_id": issue.number},
            parent_trace_id=parsed.trace_id or None,
        ) as baseline_bag:
            baseline = vmod2.collect_baseline_failures(cfg.verification, ws.path)
            baseline_bag["fixer.baseline_failures"] = len(baseline)
        log.info("issue %d baseline: %d pre-existing failures", issue.number, len(baseline))

        patch = patcher.apply(report, workspace=ws.path)
        log.info(
            "issue %d patcher: %d files touched (+%d/-%d lines)",
            issue.number, len(patch.files_touched), patch.lines_added, patch.lines_removed,
        )
        with obs.emit_span(
            "fixer.patcher",
            attrs={
                "fixer.issue_id": issue.number,
                "fixer.files_touched": len(patch.files_touched),
                "fixer.lines_added": patch.lines_added,
                "fixer.lines_removed": patch.lines_removed,
            },
            parent_trace_id=parsed.trace_id or None,
        ):
            pass

        # P2.a: wrap verify (~30-60s of pytest) so the collector sees real duration.
        with obs.emit_span(
            "fixer.verify",
            attrs={"fixer.issue_id": issue.number},
            parent_trace_id=parsed.trace_id or None,
        ) as verif_bag:
            verif = vmod2.verify_with_baseline(cfg.verification, ws.path, baseline)
            verif_bag["fixer.required_passed"] = verif.required_passed
            verif_bag["fixer.new_failures"] = len(verif.new_failures)
            verif_bag["fixer.pre_existing_failures"] = len(verif.pre_existing_failures)
            verif_bag["fixer.verify_duration_s"] = verif.duration_s

        log.info(
            "issue %d verifier: passed=%s new_failures=%d pre_existing=%d (%.1fs)",
            issue.number, verif.required_passed,
            len(verif.new_failures), len(verif.pre_existing_failures), verif.duration_s,
        )
        if not verif.required_passed:
            log.info("issue %d verification_red → comment_only (%d new failures)",
                     issue.number, len(verif.new_failures))
            new_failures_list = "\n".join(f"- {t}" for t in verif.new_failures[:30])
            msg = (
                f"fixer: patch applied but introduced new test failures:\n\n"
                f"{new_failures_list}\n\n"
                f"stderr tail:\n```\n{verif.required_stderr_tail[:1000]}\n```\n\n"
                f"## Diagnosis (for human follow-up)\n{report.root_cause}"
            )
            if not dry_run:
                src.comment(issue.number, msg)
            state.update(issue.number, status="comment_only", error="verification_red")
            result.comments_left.append(issue.number)
            return

        if verif.pre_existing_failures:
            log.info("issue %d tolerated %d baseline failures (no new ones introduced)",
                     issue.number, len(verif.pre_existing_failures))

        boost = 1.2 if (cfg.verification.optional and verif.optional_passed) else 1.0
        final_conf = min(1.0, report.confidence * valid.pass_rate * boost)
        log.info(
            "issue %d final_conf=%.2f (LLM=%.2f × static=%.2f × boost=%s)",
            issue.number, final_conf, report.confidence, valid.pass_rate,
            "1.2" if (cfg.verification.optional and verif.optional_passed) else "1.0",
        )
        gate_decision = "mr_open" if (final_conf >= cfg.fix_contract.draft_threshold and not dry_run) else "comment_only_low_confidence"
        # Emit fixer.confidence_gate uniformly on both branches (observability
        # invariant — every fixer pipeline run produces this span).
        with obs.emit_span(
            "fixer.confidence_gate",
            attrs={
                "fixer.issue_id": issue.number,
                "fixer.final_conf": final_conf,
                "fixer.threshold": cfg.fix_contract.draft_threshold,
                "fixer.decision": gate_decision,
                "fixer.changes_count": len(report.proposed_changes),
                "fixer.repo": cfg.repo.repo_path,
            },
            parent_trace_id=parsed.trace_id or None,
        ):
            pass

        if final_conf >= cfg.fix_contract.draft_threshold and not dry_run:
            try:
                # P2.b: wrap builder.build() so the collector sees real duration
                # (MR-create + git push can take 5-15s). Mirrors the
                # P2.a pattern used for fixer.diagnose and fixer.verify.
                with obs.emit_span(
                    "fixer.mr",
                    attrs={
                        "fixer.issue_id": issue.number,
                        "fixer.final_conf": final_conf,
                        "fixer.repo": cfg.repo.repo_path,
                    },
                    parent_trace_id=parsed.trace_id or None,
                ) as mr_bag:
                    ref = builder.build(
                        parsed=parsed, report=report, workspace=ws.path,
                        issue_number=issue.number, issue_title=issue.title,
                    )
                    mr_bag["fixer.mr_url"] = ref.url
                log.info("issue %d MR opened: %s", issue.number, ref.url)
                state.update(issue.number, status="mr_open", mr_url=ref.url)
                result.mrs_opened.append(ref.url)
                _notify_mr_opened(cfg, issue.number, ref.url, report, issue_repo=src.repo)
            except GhCliError as e:
                log.warning("issue %d MR build failed: %s", issue.number, e)
                retries = state.bump_retry(issue.number)
                if retries >= 3:
                    state.update(issue.number, status="permanent_failure", error=str(e))
                    lark_alerter.push(
                        f"[fixer] issue #{issue.number} permanent_failure after {retries} retries: {e}"
                    )
                else:
                    state.update(issue.number, status="pending_retry", error=str(e))
        else:
            log.info(
                "issue %d below threshold (final_conf=%.2f) → comment_only",
                issue.number, final_conf,
            )
            msg = (
                f"fixer: confidence={final_conf:.2f} below threshold "
                f"{cfg.fix_contract.draft_threshold} — only commenting.\n\n"
                f"## Root cause\n{report.root_cause}"
            )
            if not dry_run:
                src.comment(issue.number, msg)
            state.update(issue.number, status="comment_only", error="low_confidence")
            result.comments_left.append(issue.number)
    finally:
        workspace_manager.cleanup(repo_root, ws)
