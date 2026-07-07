"""TDD for signals.seen_store — cross-scan dedup with TTL. Without it, a recurring
signal (e.g. a noisy error cluster) would refile every 30-min scan. Keys filed
within TTL are suppressed; older ones expire so long-running issues re-surface."""
from __future__ import annotations

from datetime import UTC, datetime, timedelta

from signals.seen_store import load_recent, record


def _t(days_ago=0):
    return datetime(2026, 5, 27, 12, 0, tzinfo=UTC) - timedelta(days=days_ago)


def test_record_then_load_roundtrip(tmp_path):
    p = tmp_path / "seen.json"
    record(p, ["k1", "k2"], now=_t())
    assert load_recent(p, ttl_days=7, now=_t()) == {"k1", "k2"}


def test_missing_file_is_empty(tmp_path):
    assert load_recent(tmp_path / "nope.json", ttl_days=7, now=_t()) == set()


def test_entries_expire_after_ttl(tmp_path):
    p = tmp_path / "seen.json"
    record(p, ["old"], now=_t(days_ago=10))
    record(p, ["fresh"], now=_t(days_ago=1))
    seen = load_recent(p, ttl_days=7, now=_t())
    assert seen == {"fresh"}            # 10-day-old key expired, 1-day-old kept


def test_record_refreshes_timestamp(tmp_path):
    p = tmp_path / "seen.json"
    record(p, ["k"], now=_t(days_ago=6))
    record(p, ["k"], now=_t(days_ago=0))      # re-seen → ts refreshed
    assert load_recent(p, ttl_days=7, now=_t()) == {"k"}


def test_record_prunes_old_entries_on_write(tmp_path):
    import json
    p = tmp_path / "seen.json"
    record(p, ["old"], now=_t(days_ago=40))
    record(p, ["new"], now=_t())
    data = json.loads(p.read_text())
    assert "old" not in data            # pruned on write to bound file growth
    assert "new" in data


def test_corrupt_file_tolerated(tmp_path):
    p = tmp_path / "seen.json"
    p.write_text("{not json")
    assert load_recent(p, ttl_days=7, now=_t()) == set()
    record(p, ["k"], now=_t())          # recovers, overwrites
    assert load_recent(p, ttl_days=7, now=_t()) == {"k"}
