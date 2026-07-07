"""Resolve a trace_id to a complete TraceRecord (turn span + tool_use children)."""
from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any


class TraceNotFoundError(LookupError):
    """trace_id not present in any jsonl file under trace_dir."""


@dataclass(frozen=True)
class TraceRecord:
    turn_span: dict[str, Any]
    tool_uses: list[dict[str, Any]]
    judge_score: int | None = None
    duration_ms: int = 0


def load_trace(trace_dir: Path | str, trace_id: str) -> TraceRecord:
    trace_dir = Path(trace_dir).expanduser()
    files = sorted(trace_dir.glob("*.jsonl"))
    if not files:
        raise TraceNotFoundError(f"no jsonl files in {trace_dir}")

    turn_span: dict[str, Any] | None = None
    tool_uses: list[dict[str, Any]] = []

    for f in files:
        with f.open() as fh:
            for line in fh:
                line = line.strip()
                if not line or trace_id not in line:
                    continue
                try:
                    span = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if span.get("trace_id") != trace_id:
                    continue
                name = span.get("name", "")
                if name == "turn":
                    if turn_span is None:
                        turn_span = span
                elif name.startswith("tool.") or name in {"tool_use", "Bash", "Read", "Grep", "Edit", "Skill"}:
                    tool_uses.append(span)
        if turn_span is not None:
            break  # earliest jsonl with the turn wins

    if turn_span is None:
        raise TraceNotFoundError(f"trace_id {trace_id} not found under {trace_dir}")

    duration = int(turn_span.get("end_time_ns", 0) - turn_span.get("start_time_ns", 0)) // 1_000_000
    return TraceRecord(
        turn_span=turn_span,
        tool_uses=tool_uses,
        judge_score=None,
        duration_ms=max(duration, 0),
    )
