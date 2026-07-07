"""Apply DiagnosisReport.proposed_changes to a workspace atomically."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

from fixer.diagnoser import DiagnosisReport


@dataclass(frozen=True)
class PatchResult:
    files_touched: list[str] = field(default_factory=list)
    lines_added: int = 0
    lines_removed: int = 0


def apply(report: DiagnosisReport, workspace: Path) -> PatchResult:
    touched: list[str] = []
    added = 0
    removed = 0
    for ch in report.proposed_changes:
        target = workspace / ch.path
        if ch.locate_strategy == "new_file":
            target.parent.mkdir(parents=True, exist_ok=True)
            _atomic_write(target, ch.after)
            added += ch.after.count("\n")
        elif ch.locate_strategy == "exact_string":
            content = target.read_text(encoding="utf-8")
            assert ch.before is not None, "validator should have caught this"
            new_content = content.replace(ch.before, ch.after, 1)
            _atomic_write(target, new_content)
            added += ch.after.count("\n")
            removed += ch.before.count("\n")
        else:
            raise ValueError(f"unknown locate_strategy: {ch.locate_strategy}")
        touched.append(ch.path)
    return PatchResult(files_touched=touched, lines_added=added, lines_removed=removed)


def _atomic_write(target: Path, content: str) -> None:
    tmp = target.with_suffix(target.suffix + ".tmp")
    tmp.write_text(content, encoding="utf-8")
    os.replace(tmp, target)
