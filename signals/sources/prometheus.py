"""Reference SignalSource: poll a Prometheus-compatible HTTP API.

Zero internal dependencies — this is the source that makes the framework
runnable out of the box and the worked example for writing your own. Each
configured query runs as an instant query against ``{base_url}/api/v1/query``;
any returned series whose scalar value breaches the configured threshold becomes
one :class:`~signals.contract.CandidateSignal`.

Config (one ``signals:`` entry)::

    - type: prometheus
      base_url: http://prometheus.example:9090
      site: prod                      # free-form label, copied into evidence
      timeout: 10
      queries:
        - expr: 'sum(rate(http_requests_total{status=~"5.."}[5m]))'
          severity: critical          # critical | warning | risk
          threshold: 1.0
          comparator: '>'             # '>' (default) or '<'
          title: '5xx error rate elevated'
          suspected_area: 'http handler'   # optional; helps the fixer localize
          is_code_bug_hint: 0.6            # optional; 0..1 prior that it's a code bug
"""
from __future__ import annotations

import json
import logging
import urllib.parse
import urllib.request
from typing import Any

from signals.contract import CandidateSignal

log = logging.getLogger(__name__)


class PrometheusScanSource:
    source_type = "prometheus"

    def __init__(
        self,
        *,
        service: str,
        base_url: str,
        queries: list[dict[str, Any]],
        site: str = "",
        timeout: float = 10.0,
    ) -> None:
        self.service = service
        self.base_url = base_url.rstrip("/")
        self.queries = queries or []
        self.site = site
        self.timeout = timeout

    def poll(self) -> list[CandidateSignal]:
        out: list[CandidateSignal] = []
        for q in self.queries:
            try:
                out.extend(self._eval_query(q))
            except Exception as e:
                log.error("prometheus query %r failed: %r", q.get("expr"), e)
        return out

    def _eval_query(self, q: dict[str, Any]) -> list[CandidateSignal]:
        expr = q["expr"]
        threshold = float(q["threshold"])
        comparator = q.get("comparator", ">")
        results = self._query(expr)
        signals: list[CandidateSignal] = []
        for series in results:
            value = float(series["value"][1])
            breached = value > threshold if comparator == ">" else value < threshold
            if not breached:
                continue
            metric = series.get("metric", {})
            evidence: dict[str, object] = {
                "expr": expr,
                "value": value,
                "threshold": threshold,
                "comparator": comparator,
            }
            if self.site:
                evidence["site"] = self.site
            if metric:
                evidence["labels"] = metric
            signals.append(CandidateSignal(
                source_type=self.source_type,
                severity=q.get("severity", "warning"),
                service=self.service,
                title=q.get("title", f"metric breach: {expr}"),
                summary=(
                    f"`{expr}` = {value:g} {comparator} {threshold:g} "
                    f"(service `{self.service}`)"
                ),
                evidence=evidence,
                suspected_area=q.get("suspected_area", ""),
                is_code_bug_hint=float(q.get("is_code_bug_hint", 0.0)),
            ))
        return signals

    def _query(self, expr: str) -> list[dict[str, Any]]:
        url = f"{self.base_url}/api/v1/query?" + urllib.parse.urlencode({"query": expr})
        req = urllib.request.Request(url, method="GET")
        with urllib.request.urlopen(req, timeout=self.timeout) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
        if payload.get("status") != "success":
            raise RuntimeError(f"prometheus error: {payload.get('error')}")
        return payload.get("data", {}).get("result", []) or []
