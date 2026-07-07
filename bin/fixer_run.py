#!/usr/bin/env python3
"""Entry point: fixer-run --config <path> [--repo-root DIR] [--dry-run]"""
from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path

from fixer import observability
from fixer.config_loader import load
from fixer.diagnoser import Diagnoser
from fixer.orchestrator import DIAGNOSES_DIR_DEFAULT, run_once
from fixer.state_store import project_state_dir

STATE_BASE = Path.home() / ".state" / "fixer" / "state"


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--config", required=True, help="path to a project config yaml")
    p.add_argument("--repo-root", default=".",
                   help="parent dir holding the target repo checkout (default: cwd)")
    p.add_argument("--dry-run", action="store_true")
    p.add_argument("--verbose", "-v", action="store_true")
    args = p.parse_args(argv)

    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )

    cfg_path = Path(args.config)
    if not cfg_path.exists():
        print(f"no such config: {cfg_path}", file=sys.stderr)
        return 2

    cfg = load(cfg_path)
    observability.configure()
    repo_root = Path(args.repo_root) / cfg.name
    state_dir = project_state_dir(STATE_BASE, cfg.name)  # per-project isolation + legacy migration
    diagnoser = Diagnoser()
    result = run_once(
        cfg=cfg, repo_root=repo_root, state_dir=state_dir,
        diagnoser=diagnoser, dry_run=args.dry_run,
        diagnoses_dir=DIAGNOSES_DIR_DEFAULT,
    )
    print(f"processed={result.processed} mrs={len(result.mrs_opened)} comments={len(result.comments_left)} fails={len(result.failures)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
