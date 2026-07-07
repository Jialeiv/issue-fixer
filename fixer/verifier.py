"""Run project-defined verification commands in the workspace."""
from __future__ import annotations

import re
import subprocess
import time
from dataclasses import dataclass, field
from pathlib import Path

from fixer.config_loader import VerificationConfig, VerifierStep


_PYTEST_FAILED_LINE = re.compile(r"^(?:FAILED|ERROR) (\S+)")


@dataclass(frozen=True)
class VerificationResult:
    required_passed: bool
    required_stderr_tail: str
    optional_passed: bool
    duration_s: float
    # New (2026-05-20): pre-vs-post diff fields. Tuple keeps the dataclass frozen.
    new_failures: tuple[str, ...] = field(default_factory=tuple)
    pre_existing_failures: tuple[str, ...] = field(default_factory=tuple)


def verify(cfg: VerificationConfig, workspace: Path) -> VerificationResult:
    """Legacy all-required-must-pass semantics. Kept for backward compat."""
    t0 = time.monotonic()
    req_ok, req_err, _ = _run_steps(cfg.required, workspace)
    opt_ok, _, _ = _run_steps(cfg.optional, workspace) if cfg.optional else (True, "", "")
    return VerificationResult(
        required_passed=req_ok,
        required_stderr_tail=req_err,
        optional_passed=opt_ok,
        duration_s=time.monotonic() - t0,
    )


def collect_baseline_failures(cfg: VerificationConfig, workspace: Path) -> set[str]:
    """Run cfg.required and return the set of failing test IDs (parsed from pytest stdout)."""
    _ok, _stderr, stdout = _run_steps(cfg.required, workspace)
    return _parse_pytest_failures(stdout)


def verify_with_baseline(
    cfg: VerificationConfig, workspace: Path, baseline: set[str],
) -> VerificationResult:
    """required_passed = patch introduces no new failures relative to baseline."""
    t0 = time.monotonic()
    _ok, req_err, stdout = _run_steps(cfg.required, workspace)
    post = _parse_pytest_failures(stdout)
    new = sorted(post - baseline)
    pre = sorted(baseline & post)
    opt_ok, _, _ = _run_steps(cfg.optional, workspace) if cfg.optional else (True, "", "")
    return VerificationResult(
        required_passed=(len(new) == 0),
        required_stderr_tail=req_err,
        optional_passed=opt_ok,
        duration_s=time.monotonic() - t0,
        new_failures=tuple(new),
        pre_existing_failures=tuple(pre),
    )


def _parse_pytest_failures(stdout: str) -> set[str]:
    """Extract test IDs from pytest -v 'FAILED <id>' and 'ERROR <id>' lines."""
    return {
        m.group(1) for m in (_PYTEST_FAILED_LINE.match(line) for line in stdout.splitlines())
        if m
    }


def _run_steps(steps: list[VerifierStep], workspace: Path) -> tuple[bool, str, str]:
    """Returns (ok, stderr_tail, full_stdout). stdout is accumulated for FAILED parsing."""
    if not steps:
        return True, "", ""
    full_stdout: list[str] = []
    for step in steps:
        cwd = workspace / step.cwd if step.cwd != "." else workspace
        try:
            cp = subprocess.run(
                step.cmd, shell=True, capture_output=True, text=True,
                timeout=step.timeout, cwd=cwd,
            )
        except subprocess.TimeoutExpired:
            return False, f"[{step.name}] timeout after {step.timeout}s", "\n".join(full_stdout)
        full_stdout.append(cp.stdout or "")
        if cp.returncode != 0:
            tail = "\n".join((cp.stderr or "").splitlines()[-20:])
            return False, f"[{step.name}] exit {cp.returncode}\n{tail}", "\n".join(full_stdout)
    return True, "", "\n".join(full_stdout)
