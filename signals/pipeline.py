"""Signal pipeline: collect → judge (severity gate) → dedup → create issue.

Phase 1 judge is deterministic (severity rank + code-bug hint); critical bypasses
the code-bug gate (money path / user-impacting = file immediately). Sources may
already carry enrich evidence, so there is no separate enrich stage yet.
"""
from __future__ import annotations

import logging
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import Any

from signals.contract import CandidateSignal, SignalSource

log = logging.getLogger(__name__)

_SEVERITY_RANK = {"risk": 1, "warning": 2, "critical": 3}


@dataclass
class SignalJudgeConfig:
    min_severity: str = "warning"
    require_code_bug: bool = True
    code_bug_threshold: float = 0.5


@dataclass
class PipelineResult:
    candidate: CandidateSignal
    filed: bool
    reason: str
    issue_ref: dict[str, Any] | None = None


def judge(c: CandidateSignal, cfg: SignalJudgeConfig) -> tuple[bool, str]:
    if _SEVERITY_RANK[c.severity] < _SEVERITY_RANK[cfg.min_severity]:
        return False, f"below_min_severity({c.severity}<{cfg.min_severity})"
    if c.severity == "critical":
        return True, "critical_immediate"
    if cfg.require_code_bug and c.is_code_bug_hint < cfg.code_bug_threshold:
        return False, f"low_code_bug_hint({c.is_code_bug_hint:.2f}<{cfg.code_bug_threshold})"
    return True, "filed"


IssueCreator = Callable[[str, str], dict[str, Any]]


def run_pipeline(
    sources: Iterable[SignalSource],
    cfg: SignalJudgeConfig,
    *,
    dry_run: bool = True,
    issue_creator: IssueCreator | None = None,
    seen_keys: set[str] | None = None,
) -> list[PipelineResult]:
    seen = set(seen_keys or [])
    results: list[PipelineResult] = []

    candidates: list[CandidateSignal] = []
    for src in sources:
        try:
            candidates.extend(src.poll())
        except Exception:
            log.warning("source %s poll failed; skipping", getattr(src, "source_type", src), exc_info=True)

    for c in candidates:
        if c.dedup_key in seen:
            results.append(PipelineResult(c, False, "duplicate"))
            continue
        seen.add(c.dedup_key)

        ok, reason = judge(c, cfg)
        if not ok:
            results.append(PipelineResult(c, False, reason))
            continue

        if dry_run:
            ref = {"title": c.to_issue_title(), "body": c.to_issue_body(), "dry_run": True}
        else:
            if issue_creator is None:
                raise ValueError("issue_creator required when dry_run=False")
            try:
                ref = issue_creator(c.to_issue_title(), c.to_issue_body())
            except Exception as e:  # noqa: BLE001 — one failed create must not abort the scan
                log.warning("issue create failed for %s; skipping (will retry next scan): %s",
                            c.dedup_key, e)
                results.append(PipelineResult(c, False, f"create_failed:{e}"))
                continue
        results.append(PipelineResult(c, True, reason, ref))

    return results
