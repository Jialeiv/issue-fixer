"""Cross-scan dedup store: remembers which signal dedup_keys were already filed,
with a TTL so recurring signals don't refile every scan but long-running ones
re-surface after the window. A small JSON map {dedup_key: iso8601_ts}.

Used by bin/signal_scan to seed run_pipeline's seen_keys and to record freshly
filed keys after a run. Tolerates a missing/corrupt file (starts fresh).
"""
from __future__ import annotations

import json
import logging
import os
from datetime import UTC, datetime
from pathlib import Path

log = logging.getLogger(__name__)

_RETAIN_DAYS = 30          # prune anything older than this on write (bounds file size)


def _now(now: datetime | None) -> datetime:
    return now or datetime.now(UTC)


def _read(path: Path) -> dict[str, str]:
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (FileNotFoundError, json.JSONDecodeError, OSError):
        return {}


def _age_days(ts: str, now: datetime) -> float:
    try:
        return (now - datetime.fromisoformat(ts)).total_seconds() / 86400.0
    except ValueError:
        return 1e9          # unparseable → treat as ancient (expired/pruned)


def load_recent(path: Path | str, *, ttl_days: float = 7.0, now: datetime | None = None) -> set[str]:
    """dedup_keys seen within ttl_days."""
    n = _now(now)
    return {k for k, ts in _read(Path(path)).items() if _age_days(ts, n) <= ttl_days}


def record(
    path: Path | str, keys: list[str], *, now: datetime | None = None,
    retain_days: float = _RETAIN_DAYS,
) -> None:
    """Stamp `keys` with `now`, prune entries older than retain_days, persist."""
    p = Path(path)
    n = _now(now)
    data = _read(p)
    iso = n.isoformat()
    for k in keys:
        data[k] = iso
    data = {k: ts for k, ts in data.items() if _age_days(ts, n) <= retain_days}
    p.parent.mkdir(parents=True, exist_ok=True)
    # atomic write (tmp + replace): overlapping scans must not clobber each other's
    # records and leave a torn file → under-dedup / refile.
    tmp = p.with_suffix(p.suffix + f".tmp.{os.getpid()}")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=0), encoding="utf-8")
    os.replace(tmp, p)
