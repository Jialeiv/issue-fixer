"""TDD for signals.pipeline — judge (severity gate) → dedup → create_issue."""
from __future__ import annotations

from signals.contract import CandidateSignal
from signals.pipeline import SignalJudgeConfig, judge, run_pipeline


class FakeSource:
    source_type = "fake"

    def __init__(self, sigs):
        self._sigs = sigs

    def poll(self):
        return list(self._sigs)


def _sig(severity="warning", hint=0.7, area="GetEntityQuota", **kw):
    return CandidateSignal(
        source_type="metric_scan", severity=severity,
        service="myservice", title="t", summary="s",
        suspected_area=area, is_code_bug_hint=hint, **kw,
    )


CFG = SignalJudgeConfig(min_severity="warning", require_code_bug=True, code_bug_threshold=0.5)


# --- judge ---------------------------------------------------------------

def test_judge_filters_below_min_severity():
    ok, _ = judge(_sig(severity="risk"), CFG)
    assert not ok


def test_judge_filters_low_code_bug_hint():
    ok, reason = judge(_sig(severity="warning", hint=0.2), CFG)
    assert not ok and "code_bug" in reason


def test_judge_passes_warning_with_high_hint():
    ok, _ = judge(_sig(severity="warning", hint=0.7), CFG)
    assert ok


def test_judge_critical_bypasses_code_bug_gate():
    # critical = 金钱链路/已影响用户, 立即, 不被 code_bug_hint 拦
    ok, reason = judge(_sig(severity="critical", hint=0.1), CFG)
    assert ok and "critical" in reason


# --- pipeline ------------------------------------------------------------

def test_pipeline_files_qualifying_dry_run():
    res = run_pipeline([FakeSource([_sig()])], CFG, dry_run=True)
    assert len(res) == 1 and res[0].filed
    ref = res[0].issue_ref
    assert ref["dry_run"] is True
    assert "GetEntityQuota" in ref["title"]
    assert "myservice" in ref["body"]


def test_pipeline_skips_below_threshold():
    res = run_pipeline([FakeSource([_sig(severity="risk")])], CFG, dry_run=True)
    assert len(res) == 1 and not res[0].filed and res[0].issue_ref is None


def test_pipeline_dedup_within_batch():
    # two identical-key candidates → only first files
    res = run_pipeline([FakeSource([_sig(), _sig()])], CFG, dry_run=True)
    filed = [r for r in res if r.filed]
    assert len(filed) == 1
    assert any(r.reason == "duplicate" for r in res if not r.filed)


def test_pipeline_dedup_against_seen_keys():
    s = _sig()
    res = run_pipeline([FakeSource([s])], CFG, dry_run=True, seen_keys={s.dedup_key})
    assert not res[0].filed and res[0].reason == "duplicate"


def test_pipeline_real_calls_issue_creator():
    calls = []

    def creator(title, body):
        calls.append((title, body))
        return {"url": "https://x/issues/9", "iid": 9}

    res = run_pipeline([FakeSource([_sig()])], CFG, dry_run=False, issue_creator=creator)
    assert len(calls) == 1
    assert res[0].issue_ref["url"] == "https://x/issues/9"


def test_pipeline_create_failure_is_non_fatal():
    # a failing create (e.g. 403 / transient on the real repo) must not abort the scan;
    # the candidate is marked not-filed (so it retries next scan), others still process.
    a = _sig(area="MethodA")
    b = _sig(area="MethodB")

    def flaky_creator(title, body):
        if "MethodA" in title:
            raise RuntimeError("backend exit 1: 403 forbidden")
        return {"url": "https://x/issues/2", "iid": 2}

    res = run_pipeline([FakeSource([a, b])], CFG, dry_run=False, issue_creator=flaky_creator)
    by_area = {r.candidate.suspected_area: r for r in res}
    assert not by_area["MethodA"].filed
    assert by_area["MethodA"].reason.startswith("create_failed")
    assert by_area["MethodB"].filed                     # other candidate unaffected
    assert by_area["MethodB"].issue_ref["iid"] == 2
