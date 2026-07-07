"""TDD for bin/signal_scan scan_project — yaml → sources → pipeline, end-to-end
against the built-in prometheus source with its HTTP query stubbed (no network)."""
from __future__ import annotations

import sys
from pathlib import Path
from unittest.mock import patch

_REPO = Path(__file__).parent.parent
if str(_REPO / "bin") not in sys.path:
    sys.path.insert(0, str(_REPO / "bin"))

from signal_scan import scan_project  # noqa: E402

CFG = {
    "service": "myservice",
    "fix_repo": "acme/myservice",
    "signals": [{
        "type": "prometheus",
        "base_url": "http://prom.example:9090",
        "queries": [{
            "expr": "success_rate{handler='GetEntityQuota'}",
            "severity": "warning",
            "threshold": 99.0,
            "comparator": "<",
            "title": "GetEntityQuota error rate spike",
            "suspected_area": "GetEntityQuota",
            "is_code_bug_hint": 0.6,
        }],
    }],
    "signal_judge": {"min_severity": "warning", "require_code_bug": True, "code_bug_threshold": 0.5},
}


def _series(value: float):
    """Patch target: PrometheusScanSource._query returns one series at `value`."""
    return lambda self, expr: [{"metric": {}, "value": [0, str(value)]}]


def _patch_query(value: float):
    return patch(
        "signals.sources.prometheus.PrometheusScanSource._query",
        _series(value),
    )


def test_scan_project_dry_run_produces_draft():
    with _patch_query(98.0):  # 98 < 99 → breach
        res = scan_project(CFG, dry_run=True)
    filed = [r for r in res if r.filed]
    assert len(filed) == 1
    ref = filed[0].issue_ref
    assert ref["dry_run"] is True
    assert "GetEntityQuota" in ref["title"]
    assert "myservice" in ref["body"]


def test_scan_project_healthy_files_nothing():
    with _patch_query(100.0):  # 100 < 99 is False → no breach
        res = scan_project(CFG, dry_run=True)
    assert [r for r in res if r.filed] == []


def test_scan_project_warning_below_threshold_filed():
    with _patch_query(97.0):
        res = scan_project(CFG, dry_run=True)
    assert len([r for r in res if r.filed]) == 1


def test_scan_project_real_calls_creator():
    calls = []

    def creator(title, body):
        calls.append(title)
        return {"url": "https://x/issues/1", "number": 1}

    with _patch_query(90.0):
        res = scan_project(CFG, dry_run=False, issue_creator=creator)
    assert len(calls) == 1
    assert res[0].issue_ref["url"] == "https://x/issues/1"


def test_scan_project_seen_keys_suppress_refile():
    # cross-scan dedup: a dedup_key filed last scan is suppressed this scan
    with _patch_query(90.0):
        first = scan_project(CFG, dry_run=True)
    key = next(r.candidate.dedup_key for r in first if r.filed)
    with _patch_query(90.0):
        again = scan_project(CFG, dry_run=True, seen_keys={key})
    assert [r for r in again if r.filed] == []


def test_seen_store_path_env_override(monkeypatch, tmp_path):
    from signal_scan import _seen_store_path
    monkeypatch.setenv("SIGNAL_SEEN_STORE", str(tmp_path / "x.json"))
    assert _seen_store_path("myservice") == tmp_path / "x.json"
