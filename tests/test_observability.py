"""OtlpHttpExporter + emit_span — OTLP/HTTP-JSON shape + silent-drop policy."""
import json
from unittest.mock import MagicMock, patch

import pytest

from fixer import observability
from fixer.observability import (
    OtlpHttpExporter,
    SpanRecord,
    _otlp_from_env,
    configure,
    emit_span,
)


def _span(**overrides) -> SpanRecord:
    defaults = dict(
        trace_id="0af7651916cd43dd8448eb211c80319c",
        span_id="b7ad6b7169203331",
        parent_span_id=None,
        name="fix_attempt",
        start_time_ns=1_000_000_000,
        end_time_ns=2_000_000_000,
        status_code="OK",
        attributes={"fixer.issue_number": 14, "fixer.confidence": 0.45},
    )
    defaults.update(overrides)
    return SpanRecord(**defaults)


def _mock_resp(status: int = 200) -> MagicMock:
    cm = MagicMock()
    cm.__enter__.return_value.status = status
    cm.__exit__.return_value = False
    return cm


def test_exporter_posts_otlp_json_shape():
    exp = OtlpHttpExporter(
        endpoint="https://collector.example/v1/traces",
        headers={"x-jwt-token": "abc"},
    )
    with patch("urllib.request.urlopen", return_value=_mock_resp(200)) as urlopen:
        exp.export([_span()])
    body = json.loads(urlopen.call_args.args[0].data.decode("utf-8"))
    span_entry = body["resourceSpans"][0]["scopeSpans"][0]["spans"][0]
    assert span_entry["name"] == "fix_attempt"
    attr_map = {a["key"]: a["value"] for a in span_entry["attributes"]}
    assert attr_map["fixer.issue_number"] == {"stringValue": "14"}
    assert attr_map["fixer.confidence"] == {"stringValue": "0.45"}


def test_exporter_includes_parent_span_id():
    exp = OtlpHttpExporter(endpoint="https://x/v1/traces")
    with patch("urllib.request.urlopen", return_value=_mock_resp(200)) as urlopen:
        exp.export([_span(parent_span_id="cafebabecafebabe")])
    body = json.loads(urlopen.call_args.args[0].data.decode("utf-8"))
    assert body["resourceSpans"][0]["scopeSpans"][0]["spans"][0]["parentSpanId"] \
        == "cafebabecafebabe"


def test_exporter_swallows_network_error():
    exp = OtlpHttpExporter(endpoint="https://x/v1/traces")
    with patch("urllib.request.urlopen", side_effect=ConnectionError("boom")):
        exp.export([_span()])
    assert exp.drop_count == 1


def test_exporter_swallows_non_2xx():
    exp = OtlpHttpExporter(endpoint="https://x/v1/traces")
    with patch("urllib.request.urlopen", return_value=_mock_resp(500)):
        exp.export([_span()])
    assert exp.drop_count == 1


def test_otlp_from_env_returns_none_when_endpoint_unset(monkeypatch):
    monkeypatch.delenv("ISSUE_FIXER_OTLP_ENDPOINT", raising=False)
    assert _otlp_from_env() is None


def test_otlp_from_env_parses_headers_json(monkeypatch):
    monkeypatch.setenv("ISSUE_FIXER_OTLP_ENDPOINT", "https://x/v1/traces")
    monkeypatch.setenv("ISSUE_FIXER_OTLP_HEADERS_JSON",
                       json.dumps({"x-jwt-token": "tok"}))
    exp = _otlp_from_env()
    assert exp is not None
    assert exp.headers["x-jwt-token"] == "tok"
    assert exp.service_name == "issue-fixer"


def test_otlp_from_env_tolerates_bad_headers_json(monkeypatch):
    monkeypatch.setenv("ISSUE_FIXER_OTLP_ENDPOINT", "https://x/v1/traces")
    monkeypatch.setenv("ISSUE_FIXER_OTLP_HEADERS_JSON", "garbage {")
    exp = _otlp_from_env()
    assert exp is not None
    assert exp.headers == {"content-type": "application/json"}


def test_emit_span_no_op_when_unconfigured(monkeypatch):
    monkeypatch.delenv("ISSUE_FIXER_OTLP_ENDPOINT", raising=False)
    configure()
    with patch("urllib.request.urlopen") as urlopen:
        with emit_span("fix_attempt", attrs={"k": 1}) as bag:
            bag["score"] = 75
    assert urlopen.call_count == 0


def test_emit_span_posts_when_configured(monkeypatch):
    monkeypatch.setenv("ISSUE_FIXER_OTLP_ENDPOINT", "https://x/v1/traces")
    configure()
    with patch("urllib.request.urlopen", return_value=_mock_resp(200)) as urlopen:
        with emit_span("fix_attempt", attrs={"fixer.issue_number": 14}) as bag:
            bag["fixer.confidence"] = 0.45
    assert urlopen.call_count == 1
    body = json.loads(urlopen.call_args.args[0].data.decode("utf-8"))
    span_entry = body["resourceSpans"][0]["scopeSpans"][0]["spans"][0]
    assert span_entry["name"] == "fix_attempt"
    attr_map = {a["key"]: a["value"] for a in span_entry["attributes"]}
    assert attr_map["fixer.issue_number"] == {"stringValue": "14"}
    assert attr_map["fixer.confidence"] == {"stringValue": "0.45"}


def test_emit_span_marks_error_status_on_exception(monkeypatch):
    monkeypatch.setenv("ISSUE_FIXER_OTLP_ENDPOINT", "https://x/v1/traces")
    configure()
    with patch("urllib.request.urlopen", return_value=_mock_resp(200)) as urlopen:
        with pytest.raises(RuntimeError, match="fix boom"):
            with emit_span("fix_attempt"):
                raise RuntimeError("fix boom")
    body = json.loads(urlopen.call_args.args[0].data.decode("utf-8"))
    assert body["resourceSpans"][0]["scopeSpans"][0]["spans"][0]["status"]["code"] == 2


def test_emit_span_never_raises_into_caller_when_exporter_dies(monkeypatch):
    monkeypatch.setenv("ISSUE_FIXER_OTLP_ENDPOINT", "https://x/v1/traces")
    configure()
    with patch("urllib.request.urlopen", side_effect=ConnectionError("dns")):
        with emit_span("fix_attempt") as bag:
            bag["ok"] = True
    assert observability._state.exporter is not None
    assert observability._state.exporter.drop_count == 1
def test_emit_span_records_error_kind_on_exception(monkeypatch):
    """P2.c: emit_span should record error.kind=<type name> on the bag and
    therefore on the exported span attrs whenever the body raises. This lets
    the OTLP collector facet ERROR spans by exception type without per-callsite changes.
    """
    monkeypatch.setenv("ISSUE_FIXER_OTLP_ENDPOINT", "https://x/v1/traces")
    configure()
    with patch("urllib.request.urlopen", return_value=_mock_resp(200)) as urlopen:
        with pytest.raises(ValueError, match="kaboom"):
            with emit_span("fix_attempt") as bag:
                # mutate before raising — exercises both the success-style attr
                # capture pattern AND the new error.kind enrichment
                bag["fixer.partial_progress"] = "started"
                raise ValueError("kaboom")
    body = json.loads(urlopen.call_args.args[0].data.decode("utf-8"))
    span_entry = body["resourceSpans"][0]["scopeSpans"][0]["spans"][0]
    attr_map = {a["key"]: a["value"] for a in span_entry["attributes"]}
    assert attr_map["error.kind"] == {"stringValue": "ValueError"}
    # Pre-raise attr writes are still preserved
    assert attr_map["fixer.partial_progress"] == {"stringValue": "started"}
    # And status is still ERROR
    assert span_entry["status"]["code"] == 2


def test_emit_span_does_not_record_error_kind_on_success(monkeypatch):
    """Mirror guard: clean exits must NOT pollute the bag with error.kind."""
    monkeypatch.setenv("ISSUE_FIXER_OTLP_ENDPOINT", "https://x/v1/traces")
    configure()
    with patch("urllib.request.urlopen", return_value=_mock_resp(200)) as urlopen:
        with emit_span("fix_attempt") as bag:
            bag["fixer.ok"] = True
    body = json.loads(urlopen.call_args.args[0].data.decode("utf-8"))
    attr_map = {a["key"]: a["value"]
                for a in body["resourceSpans"][0]["scopeSpans"][0]["spans"][0]["attributes"]}
    assert "error.kind" not in attr_map
