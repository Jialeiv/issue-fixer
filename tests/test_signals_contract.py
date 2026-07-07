"""TDD for signals.contract — SignalSource Protocol + CandidateSignal."""
from __future__ import annotations

import pytest

from signals.contract import CandidateSignal


def _sig(**kw) -> CandidateSignal:
    base = dict(
        source_type="metric_scan", severity="warning",
        service="myservice", title="GetEntityQuota error rate spike",
        summary="error_rate 12% on GetEntityQuota, downstream suite.admin.core timeouts",
        evidence={"reasoning": "metrics saw 12% errs", "window": "last 1h"},
        suspected_area="GetEntityQuota", is_code_bug_hint=0.7,
    )
    base.update(kw)
    return CandidateSignal(**base)


def test_construct_and_fields():
    s = _sig()
    assert s.service == "myservice"
    assert s.severity == "warning"
    assert s.is_code_bug_hint == 0.7


def test_invalid_severity_rejected():
    with pytest.raises(ValueError, match="severity"):
        _sig(severity="bogus")


def test_dedup_key_auto_generated_when_empty():
    s = _sig()
    assert s.dedup_key  # non-empty
    # same service+area+source → same key (stable dedup within a window)
    assert _sig().dedup_key == s.dedup_key
    # different suspected_area → different key
    assert _sig(suspected_area="ListEntitlements").dedup_key != s.dedup_key


def test_explicit_dedup_key_preserved():
    s = _sig(dedup_key="custom-123")
    assert s.dedup_key == "custom-123"


def test_to_issue_title_includes_severity_and_area():
    s = _sig()
    t = s.to_issue_title()
    assert "warning" in t.lower()
    assert "GetEntityQuota" in t


def test_to_issue_body_includes_key_sections():
    s = _sig()
    body = s.to_issue_body()
    assert "myservice" in body          # service
    assert "GetEntityQuota" in body                      # suspected area
    assert "metrics saw 12% errs" in body               # evidence reasoning
    assert "metric_scan" in body                       # provenance
    # severity + code-bug hint surfaced for the human reviewer
    assert "warning" in body.lower()


def test_to_issue_body_renders_all_evidence_items():
    s = _sig(evidence={"reasoning": "R", "window": "1h", "log_link": "http://x"})
    body = s.to_issue_body()
    assert "http://x" in body and "1h" in body


# ---------------------------------------------------------------------------
# zh-CN issue template (2026-06-02):
# Section HEADERS stay English (## Symptom / ## Evidence / ## Expected) so
# fixer/body_parser can locate them via IssueContract config.
# Human-readable CONTENT (banner, labels, review instruction) is Chinese.
# ---------------------------------------------------------------------------

def test_to_issue_body_section_headers_english_content_chinese():
    body = _sig().to_issue_body()
    # section headers are English (fixer contract — must not change)
    assert "## Symptom" in body
    assert "## Evidence" in body
    assert "## Expected" in body
    # Chinese content present
    assert "由信号层自动建立" in body
    assert "Auto-filed by signal layer" in body   # signal-marker for body_parser detection
    assert "疑似模块" in body
    assert "人工审核" in body
    # variable values preserved verbatim
    assert "Service" in body
    assert "myservice" in body
    assert "warning" in body
    # Chinese section headers must NOT be present (they'd break fixer parsing)
    assert "## 症状" not in body
    assert "## 证据" not in body
    assert "## 预期" not in body


# ---------------------------------------------------------------------------
# Cross-contract integration: signal body must parse correctly via body_parser
# using the actual IssueContract from the legacy.yaml fixture.
# Nails down signal-generator ↔ fixer-parser contract consistency.
# ---------------------------------------------------------------------------

def test_signal_body_parses_with_myservice_contract():
    """Round-trip: CandidateSignal.to_issue_body() must parse cleanly via
    body_parser using the real IssueContract from the legacy.yaml fixture, so that
    symptom/expected are populated (not silently dropped) and the issue is NOT
    treated as AmbiguousIssue."""
    from pathlib import Path

    from fixer.body_parser import ParsedIssue, parse
    from fixer.config_loader import load

    # Load the real project config so we use exactly the same contract the
    # fleet uses — any drift between signal format and yaml config will fail here.
    cfg_path = Path(__file__).parent / "fixtures" / "project_configs" / "legacy.yaml"
    cfg = load(cfg_path)
    contract = cfg.issue_contract

    sig = _sig(
        summary="error_rate 12% on GetEntityQuota — downstream timeouts",
        evidence={"reasoning": "metrics saw 12% errs", "window": "last 1h"},
    )
    body = sig.to_issue_body()

    result = parse(body, contract)

    # Must parse as a valid issue (not AmbiguousIssue)
    assert isinstance(result, ParsedIssue), f"Expected ParsedIssue, got {result!r}"

    # Signal issues carry no trace_id by design — sentinel empty string
    assert result.trace_id == ""

    # Symptom section must be populated (not empty/None)
    assert result.symptom, f"symptom was empty; body_parser couldn't find {contract.symptom_section!r} in body"
    assert "error_rate 12%" in result.symptom

    # Expected section may be present (Chinese review instruction)
    # body_parser returns None if section missing — here it should be present
    assert result.expected is not None, f"expected section missing; body_parser couldn't find {contract.expected_section!r}"
    assert "人工審核" in result.expected or "人工审核" in result.expected


def test_signal_issue_no_trace_is_not_ambiguous():
    """Signal issues (no ## Trace block, no trace_id) must NOT be
    AmbiguousIssue — orchestrator handles empty trace_id via empty TraceRecord."""
    from pathlib import Path

    from fixer.body_parser import ParsedIssue, parse
    from fixer.config_loader import load

    cfg = load(Path(__file__).parent / "fixtures" / "project_configs" / "legacy.yaml")
    body = _sig().to_issue_body()
    result = parse(body, cfg.issue_contract)

    assert isinstance(result, ParsedIssue)
    assert result.trace_id == ""
