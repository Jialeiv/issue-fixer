"""Static checks on a DiagnosisReport — does it actually apply cleanly?"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from fixer.diagnoser import DiagnosisReport, ProposedChange


@dataclass(frozen=True)
class ValidationResult:
    pass_rate: float
    fail_reasons: list[dict[str, object]] = field(default_factory=list)


def validate(
    report: DiagnosisReport, workspace: Path, max_diff_lines: int,
) -> ValidationResult:
    fails: list[dict[str, object]] = []
    n = len(report.proposed_changes)
    if n == 0:
        return ValidationResult(pass_rate=0.0, fail_reasons=[{"idx": -1, "why": "no_changes"}])

    ok = 0
    for idx, ch in enumerate(report.proposed_changes):
        why = _check_one(ch, workspace, max_diff_lines)
        if why is None:
            ok += 1
        else:
            fails.append({"idx": idx, "why": why})
    return ValidationResult(pass_rate=ok / n, fail_reasons=fails)


def _check_one(ch: ProposedChange, ws: Path, max_diff_lines: int) -> str | None:
    target = ws / ch.path
    if ch.locate_strategy == "new_file":
        if target.exists():
            return "new_file_path_taken"
        return None if ch.after.count("\n") <= max_diff_lines else "diff_too_large"

    if ch.locate_strategy != "exact_string":
        return "unknown_locate_strategy"

    if not target.exists():
        return "file_not_found"
    content = target.read_text(encoding="utf-8")
    if ch.before is None:
        return "before_required_for_exact_string"
    occurrences = content.count(ch.before)
    if occurrences == 0:
        return "before_no_match"
    if occurrences > 1:
        return "before_ambiguous"
    if ch.after.count("\n") > max_diff_lines:
        return "diff_too_large"
    return None
