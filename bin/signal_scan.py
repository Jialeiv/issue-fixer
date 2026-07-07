#!/usr/bin/env python3
"""Signal scan CLI: collect project-defined signals → judge → file needs-review
issues (dry-run by default). The issue-driven upstream of fixer.

    python bin/signal_scan.py --config myproject.yaml               # dry-run, print drafts
    python bin/signal_scan.py --config myproject.yaml --no-dry-run  # actually file issues
"""
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

import yaml

_REPO_ROOT = Path(__file__).resolve().parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from signals.pipeline import PipelineResult, SignalJudgeConfig, run_pipeline  # noqa: E402
from signals.registry import build_sources  # noqa: E402
from signals.seen_store import load_recent, record  # noqa: E402


def scan_project(
    cfg: dict,
    *,
    dry_run: bool = True,
    issue_creator=None,
    seen_keys: set[str] | None = None,
    _runner=None,
) -> list[PipelineResult]:
    """Build sources from cfg, poll, judge, and (optionally) file issues.

    `seen_keys` suppresses dedup_keys filed in a previous scan (cross-scan TTL dedup).
    `_runner` injects a mock backend runner for tests; production leaves it None.
    """
    service = cfg["service"]
    sources = build_sources(cfg.get("signals", []), service=service)
    if _runner is not None:
        for s in sources:
            if hasattr(s, "_runner"):       # inject mock into every backend-backed source
                s._runner = _runner
    judge_cfg = SignalJudgeConfig(**(cfg.get("signal_judge") or {}))
    return run_pipeline(sources, judge_cfg, dry_run=dry_run,
                        issue_creator=issue_creator, seen_keys=seen_keys)


def _seen_store_path(project: str) -> Path:
    override = os.environ.get("SIGNAL_SEEN_STORE")
    if override:
        return Path(override)
    return Path.home() / ".state" / "fixer" / "signals" / f"{project}-seen.json"


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Signal scan → needs-review issues")
    p.add_argument("--config", required=True, help="path to a project config yaml")
    p.add_argument("--no-dry-run", action="store_true", help="actually file issues")
    args = p.parse_args(argv)

    cfg_path = Path(args.config)
    if not cfg_path.exists():
        print(f"no such config: {cfg_path}", file=sys.stderr)
        return 2
    cfg = yaml.safe_load(cfg_path.read_text(encoding="utf-8"))
    project = cfg.get("service") or cfg_path.stem

    dry_run = not args.no_dry_run
    creator = None
    if not dry_run:
        from fixer.issue_source import GitHubIssueSource
        repo = cfg["fix_repo"]
        _src = GitHubIssueSource(repo=repo)

        def creator(title: str, body: str) -> dict:
            data = _src.create_issue(title, body)
            issue = data.get("issue") or data
            return {"number": issue.get("number"), "repo": repo}

    # cross-scan dedup only in real-file mode; dry-run stays a full preview
    store_path = _seen_store_path(project)
    seen = load_recent(store_path) if not dry_run else None
    results = scan_project(cfg, dry_run=dry_run, issue_creator=creator, seen_keys=seen)

    filed = [r for r in results if r.filed]
    if not dry_run and filed:
        record(store_path, [r.candidate.dedup_key for r in filed])
    print(f"project={project} candidates={len(results)} filed={len(filed)} dry_run={dry_run}")
    for r in results:
        tag = "FILE" if r.filed else "skip"
        print(f"  [{tag}] {r.candidate.severity:8} {r.candidate.suspected_area or '-':20} ({r.reason})")
        if r.filed and dry_run:
            print("    ── draft ──  " + r.issue_ref["title"])
        elif r.filed:
            print(f"    → issue #{r.issue_ref.get('number')} in {r.issue_ref.get('repo')}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
