"""Diagnose → validate → feed workspace truth back → retry (anchor self-correction).

The #1 fixer quality problem (anchor-invalid, ~38% of diagnoses) is the LLM
guessing wrong about the workspace: choosing new_file for an existing path, or
an exact_string `before` that isn't in the file. The validator already detects
these — this module turns each failure into a concrete, ground-truth correction
message and retries the diagnosis, instead of giving up at comment_only.
"""
from __future__ import annotations

import logging
from collections.abc import Callable
from pathlib import Path
from typing import Protocol

from fixer.diagnoser import DiagnosisReport

log = logging.getLogger(__name__)

_HEAD_LINES = 25  # how much real file content to show the LLM on a before mismatch


class _Validation(Protocol):
    pass_rate: float
    fail_reasons: list[dict[str, object]]


def _file_head(path: Path, n: int = _HEAD_LINES) -> str:
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return "(file unreadable)"
    head = "\n".join(lines[:n])
    if len(lines) > n:
        head += f"\n… ({len(lines) - n} more lines)"
    return head


def build_correction_feedback(
    report: DiagnosisReport, valid: _Validation, workspace: Path
) -> str:
    """Render each anchor failure into a concrete, ground-truth correction."""
    parts: list[str] = [
        "Your previous proposed_changes failed static validation against the "
        "actual workspace. Fix ONLY the issues below and re-emit the full "
        "DiagnosisReport JSON (keep the parts that were fine):",
        "",
    ]
    changes = report.proposed_changes
    for fail in valid.fail_reasons:
        idx_obj = fail.get("idx", -1)
        idx = idx_obj if isinstance(idx_obj, int) else -1
        why = str(fail.get("why", ""))
        if idx < 0 or idx >= len(changes):
            parts.append(f"- {why}: a proposed change is invalid; review all anchors.")
            continue
        ch = changes[idx]
        path = ch.path
        target = workspace / path

        if why == "new_file_path_taken":
            parts.append(
                f"- `{path}`: you chose locate_strategy=new_file, but this file "
                f"ALREADY EXISTS in the workspace. You MUST use "
                f"locate_strategy=\"exact_string\" with a unique `before` string "
                f"copied verbatim from the file. Current file starts with:\n"
                f"```\n{_file_head(target)}\n```"
            )
        elif why == "before_no_match":
            parts.append(
                f"- `{path}`: your exact_string `before` was NOT FOUND in the "
                f"file. Pick a `before` copied verbatim from the real content "
                f"below:\n```\n{_file_head(target)}\n```"
            )
        elif why == "before_ambiguous":
            parts.append(
                f"- `{path}`: your exact_string `before` matches MULTIPLE times "
                f"(ambiguous). Provide a longer `before` that is unique in the file."
            )
        elif why == "file_not_found":
            siblings = _sibling_hint(target)
            parts.append(
                f"- `{path}`: this path does NOT exist in the workspace. Pick a "
                f"real path or use new_file.{siblings}"
            )
        elif why == "before_required_for_exact_string":
            parts.append(
                f"- `{path}`: exact_string requires a non-null `before`. Supply a "
                f"unique anchor copied from the file, or switch to new_file."
            )
        elif why == "diff_too_large":
            parts.append(f"- `{path}`: the change is too large; keep it focused.")
        elif why == "no_changes":
            parts.append(
                "- You returned no proposed_changes. Provide at least one concrete "
                "change, or move the analysis to meta_repo_changes_needed and lower "
                "confidence below 0.5."
            )
        else:
            parts.append(f"- `{path}`: {why}")
    return "\n".join(parts)


def _sibling_hint(target: Path) -> str:
    parent = target.parent
    if not parent.is_dir():
        return ""
    names = sorted(p.name for p in parent.iterdir() if p.is_file())[:10]
    return f" Files in {parent.name}/: {', '.join(names)}" if names else ""


DiagnoseFn = Callable[..., DiagnosisReport]
ValidateFn = Callable[[DiagnosisReport], "_Validation"]


def diagnose_with_correction(
    diagnose_fn: DiagnoseFn,
    validate_fn: ValidateFn,
    workspace: Path,
    max_retries: int = 1,
) -> tuple[DiagnosisReport, _Validation]:
    """Run diagnose_fn(); if validation isn't clean, feed the workspace truth
    back via diagnose_fn(correction_feedback=...) and retry up to max_retries."""
    report = diagnose_fn()
    valid = validate_fn(report)
    attempts = 0
    while valid.pass_rate < 1.0 and attempts < max_retries:
        feedback = build_correction_feedback(report, valid, workspace)
        log.info(
            "self_correct retry %d/%d: pass_rate=%.2f fails=%s",
            attempts + 1, max_retries, valid.pass_rate,
            [f.get("why") for f in valid.fail_reasons],
        )
        report = diagnose_fn(correction_feedback=feedback)
        valid = validate_fn(report)
        attempts += 1
    return report, valid
