"""Minimal OTLP HTTP/JSON exporter for fixer-side meta-tracing.

Each fixer cron tick emits its own span to your OTLP collector. Lets us correlate fix
attempts with their source issues and confidence outcomes.

Self-contained OTLP HTTP/JSON exporter (no opentelemetry-sdk dep) using the
OTel GenAI semantic conventions schema, with a
silent-drop failure policy (log.error + drop_count).


Wiring (all env vars optional; OTLP is no-op when endpoint unset):
  ISSUE_FIXER_OTLP_ENDPOINT       full URL of OTLP HTTP/JSON collector
  ISSUE_FIXER_OTLP_HEADERS_JSON   JSON object of header → value
  ISSUE_FIXER_OTLP_SERVICE_NAME   defaults to 'issue-fixer'

Trace emission MUST NEVER raise into the orchestrator.
"""
from __future__ import annotations

import json
import logging
import os
import secrets
import threading
import time
import urllib.error
import urllib.request
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any, Iterator

log = logging.getLogger(__name__)


@dataclass
class SpanRecord:
    trace_id: str
    span_id: str
    parent_span_id: str | None
    name: str
    start_time_ns: int
    end_time_ns: int
    status_code: str
    attributes: dict[str, Any] = field(default_factory=dict)


_STATUS_CODE_TO_OTLP = {"OK": 1, "ERROR": 2, "UNSET": 0}


def _attr_value(v: Any) -> dict[str, Any]:
    # Some OTLP collectors reject intValue/doubleValue (HTTP 200 with embedded
    # json Unmarshal error). Coerce numbers to stringValue for portability.
    
    if isinstance(v, bool):
        return {"boolValue": v}
    if isinstance(v, (int, float)):
        return {"stringValue": str(v)}
    if isinstance(v, str):
        return {"stringValue": v}
    return {"stringValue": json.dumps(v, ensure_ascii=False)}


def _kv(attrs: dict[str, Any]) -> list[dict[str, Any]]:
    return [{"key": k, "value": _attr_value(v)} for k, v in attrs.items()]


class OtlpHttpExporter:
    def __init__(
        self,
        *,
        endpoint: str,
        headers: dict[str, str] | None = None,
        service_name: str = "issue-fixer",
        timeout: float = 5.0,
    ) -> None:
        self.endpoint = endpoint
        self.headers = {"content-type": "application/json", **(headers or {})}
        self.service_name = service_name
        self.timeout = timeout
        self.drop_count = 0
        self._lock = threading.Lock()

    def _build_payload(self, spans: list[SpanRecord]) -> dict[str, Any]:
        otlp_spans = []
        for s in spans:
            entry: dict[str, Any] = {
                "traceId": s.trace_id,
                "spanId": s.span_id,
                "name": s.name,
                "kind": 1,
                "startTimeUnixNano": str(s.start_time_ns),
                "endTimeUnixNano": str(s.end_time_ns),
                "status": {"code": _STATUS_CODE_TO_OTLP.get(s.status_code, 0)},
                "attributes": _kv(s.attributes),
            }
            if s.parent_span_id:
                entry["parentSpanId"] = s.parent_span_id
            otlp_spans.append(entry)
        return {
            "resourceSpans": [{
                "resource": {"attributes": _kv({"service.name": self.service_name})},
                "scopeSpans": [{
                    "scope": {"name": self.service_name},
                    "spans": otlp_spans,
                }],
            }],
        }

    def export(self, spans: list[SpanRecord]) -> None:
        if not spans:
            return
        try:
            body = json.dumps(self._build_payload(spans), ensure_ascii=False).encode("utf-8")
            req = urllib.request.Request(
                self.endpoint, data=body, headers=self.headers, method="POST",
            )
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                if resp.status >= 400:
                    raise RuntimeError(f"OTLP ingest non-2xx: {resp.status}")
                # Some collectors return 200 with an embedded json Unmarshal error.
                raw = resp.read(2048)
                if isinstance(raw, (bytes, bytearray)) and raw:
                    try:
                        env = json.loads(raw.decode("utf-8", errors="replace"))
                    except (ValueError, TypeError):
                        env = None
                    if isinstance(env, dict):
                        code = env.get("code")
                        if isinstance(code, int) and code != 0:
                            raise RuntimeError(f"OTLP server error code={code}: {env.get('msg')}")
        except Exception as e:
            with self._lock:
                self.drop_count += len(spans)
            log.error("OtlpHttpExporter dropped %d span(s): %r", len(spans), e)


class _State:
    exporter: OtlpHttpExporter | None = None


_state = _State()


def _otlp_from_env(default_service_name: str = "issue-fixer") -> OtlpHttpExporter | None:
    endpoint = os.environ.get("ISSUE_FIXER_OTLP_ENDPOINT", "").strip()
    if not endpoint:
        return None
    headers: dict[str, str] = {}
    raw = os.environ.get("ISSUE_FIXER_OTLP_HEADERS_JSON", "").strip()
    if raw:
        try:
            parsed = json.loads(raw)
            if isinstance(parsed, dict):
                headers = {str(k): str(v) for k, v in parsed.items()}
        except Exception as e:
            log.error("ISSUE_FIXER_OTLP_HEADERS_JSON invalid: %r", e)
    service_name = os.environ.get("ISSUE_FIXER_OTLP_SERVICE_NAME", default_service_name)
    return OtlpHttpExporter(
        endpoint=endpoint, headers=headers, service_name=service_name,
    )


def configure() -> None:
    """Idempotent: reads ISSUE_FIXER_OTLP_* env vars and wires the singleton."""
    _state.exporter = _otlp_from_env()


def _gen_id(byte_len: int) -> str:
    return secrets.token_hex(byte_len)


@contextmanager
def emit_span(
    name: str,
    *,
    attrs: dict[str, Any] | None = None,
    parent_trace_id: str | None = None,
    parent_span_id: str | None = None,
) -> Iterator[dict[str, Any]]:
    """Emit one span via OTLP. The yielded dict is a mutable attrs holder."""
    bag: dict[str, Any] = dict(attrs or {})
    if _state.exporter is None:
        yield bag
        return
    trace_id = parent_trace_id or _gen_id(16)
    span_id = _gen_id(8)
    start = time.time_ns()
    status = "OK"
    try:
        yield bag
    except Exception as e:
        status = "ERROR"
        bag["error.kind"] = type(e).__name__
        raise
    finally:
        end = time.time_ns()
        record = SpanRecord(
            trace_id=trace_id, span_id=span_id,
            parent_span_id=parent_span_id, name=name,
            start_time_ns=start, end_time_ns=end,
            status_code=status, attributes=bag,
        )
        try:
            _state.exporter.export([record])
        except Exception as e:
            log.error("observability flush failed: %r", e)
