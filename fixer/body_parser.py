"""Parse an issue body into a ParsedIssue (or AmbiguousIssue on failure)."""
from __future__ import annotations

import re
from dataclasses import dataclass

from fixer.config_loader import IssueContract


@dataclass(frozen=True)
class ParsedIssue:
    expected: str | None
    symptom: str
    trace_id: str
    tags: list[str]
    branch: str


@dataclass(frozen=True)
class AmbiguousIssue:
    reason: str


_TAG_LINE = re.compile(r"^-\s*tags:\s*(.+)$", re.MULTILINE)
_BRANCH_LINE = re.compile(r"^-\s*branch:\s*(.+)$", re.MULTILINE)
# Signal-layer issues are aggregate (metric/log) signals with no single request to
# trace. Their body starts with this banner; parse tolerates the missing trace_id and
# returns trace_id="" — orchestrator then skips trace_resolver and feeds the issue
# body straight to the diagnoser.
_SIGNAL_MARKER = "Auto-filed by signal layer"


def parse(body: str, contract: IssueContract) -> ParsedIssue | AmbiguousIssue:
    sections = _split_sections(body)

    trace_block = sections.get(contract.trace_section, "")
    tid_match = re.search(contract.trace_id_regex, trace_block)
    if not tid_match:
        if _SIGNAL_MARKER not in (body or ""):
            return AmbiguousIssue(reason=f"missing trace_id in {contract.trace_section} block")
        trace_id = ""                    # signal sentinel: aggregate, no single trace
    else:
        trace_id = tid_match.group(1)

    tags_m = _TAG_LINE.search(trace_block)
    tags = [t.strip() for t in tags_m.group(1).split(",")] if tags_m else []
    branch_m = _BRANCH_LINE.search(trace_block)
    branch = branch_m.group(1).strip() if branch_m else "unknown"

    return ParsedIssue(
        expected=sections.get(contract.expected_section),
        symptom=sections.get(contract.symptom_section, "").strip(),
        trace_id=trace_id,
        tags=tags,
        branch=branch,
    )


def _split_sections(body: str) -> dict[str, str]:
    """Split issue body by '## ' headers; return {header: body_until_next_header}."""
    result: dict[str, str] = {}
    current_header: str | None = None
    current_lines: list[str] = []
    for line in body.splitlines():
        if line.startswith("## "):
            if current_header is not None:
                result[current_header] = "\n".join(current_lines).strip()
            current_header = line.strip()
            current_lines = []
        else:
            current_lines.append(line)
    if current_header is not None:
        result[current_header] = "\n".join(current_lines).strip()
    return result
