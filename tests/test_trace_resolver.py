from pathlib import Path

import pytest

from fixer.trace_resolver import TraceNotFoundError, TraceRecord, load_trace

FIXTURES = Path(__file__).parent / "fixtures" / "traces"


def test_load_bug_o_trace():
    rec = load_trace(FIXTURES, "27bc3443dfff8cfd93f6b35c7802df5f")
    assert isinstance(rec, TraceRecord)
    assert rec.turn_span["name"] == "turn"
    assert len(rec.tool_uses) >= 1
    # judge_score from observer ledger is optional — None if not co-located
    assert rec.duration_ms > 0


def test_missing_trace_raises():
    with pytest.raises(TraceNotFoundError, match="not found"):
        load_trace(FIXTURES, "ff" * 16)


def test_multi_jsonl_picks_first_match(tmp_path):
    """If trace_id appears in more than one jsonl file, return first chronologically."""
    (tmp_path / "2026-04.jsonl").write_text(
        '{"trace_id":"a"*32,"name":"turn","attributes":{},"start_time_ns":1,"end_time_ns":2}\n'.replace('"a"*32', '"' + "a"*32 + '"')
    )
    (tmp_path / "2026-05.jsonl").write_text(
        '{"trace_id":"' + "a"*32 + '","name":"turn","attributes":{},"start_time_ns":3,"end_time_ns":4}\n'
    )
    rec = load_trace(tmp_path, "a" * 32)
    assert rec.turn_span["start_time_ns"] == 1  # earliest wins (covers replays after rotation)
