"""SignalSource Protocol + CandidateSignal — the signal layer's data contract."""
from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from typing import Protocol, runtime_checkable

VALID_SEVERITY = ("critical", "warning", "risk")


@dataclass(frozen=True)
class CandidateSignal:
    """A potential issue surfaced by a SignalSource, before judge/dedup/issue."""

    source_type: str          # prometheus | apm_scan | slow_query | ...
    severity: str             # critical | warning | risk
    service: str
    title: str
    summary: str
    evidence: dict[str, object] = field(default_factory=dict)
    suspected_area: str = ""   # method / table / module — helps fixer localize
    dedup_key: str = ""        # auto-derived if empty
    is_code_bug_hint: float = 0.0

    def __post_init__(self) -> None:
        if self.severity not in VALID_SEVERITY:
            raise ValueError(f"invalid severity {self.severity!r}; want {VALID_SEVERITY}")
        if not self.dedup_key:
            raw = f"{self.service}|{self.suspected_area}|{self.source_type}"
            object.__setattr__(self, "dedup_key", hashlib.sha256(raw.encode()).hexdigest()[:12])

    def to_issue_title(self) -> str:
        area = f" [{self.suspected_area}]" if self.suspected_area else ""
        return f"[{self.severity}]{area} {self.title}"

    def to_issue_body(self) -> str:
        # Section headers (## Symptom / ## Evidence / ## Expected) stay English so
        # fixer/body_parser.py can locate them via IssueContract.symptom_section /
        # expected_section — those yaml keys are English and must match.  All
        # human-readable *content* (banner, labels, review instruction) is Chinese.
        lines = [
            f"> Auto-filed by signal layer · 由信号层自动建立 · source=`{self.source_type}` · "
            f"severity=**{self.severity}** · code-bug hint={self.is_code_bug_hint:.2f}",
            "",
            "## Symptom",
            self.summary,
            "",
            f"- **Service**: `{self.service}`",
            f"- **疑似模块**: {self.suspected_area or '(未指定)'}",
            "",
            "## Evidence",
        ]
        for k, v in self.evidence.items():
            lines.append(f"- **{k}**: {v}")
        lines += [
            "",
            "## Expected",
            "人工审核（needs-review）：确认这确实是代码层面的问题及疑似模块，"
            "再让 fixer 尝试修复。",
        ]
        return "\n".join(lines)


@runtime_checkable
class SignalSource(Protocol):
    """Pluggable source that polls a backend and yields candidate signals."""

    source_type: str

    def poll(self) -> list[CandidateSignal]: ...
