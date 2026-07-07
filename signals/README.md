# Signal Layer

Turn multi-source monitoring signals into **needs-review issues** — the upstream of
the fixer. A `SignalSource` polls some backend, emits `CandidateSignal`s, a judge
gates them, and survivors are filed as issues (dry-run by default).

## issue vs alert (the core boundary)

**signal→issue only collects problems that are fixable in code/config — not every risk becomes an issue.**

| | alert | issue (signal→fixer) |
|---|---|---|
| timing | real-time, page oncall | async, can wait |
| goal | **stop the bleeding** (scale / restart / roll back) | **root-fix** (change code/config) |
| criterion | blast radius / SLA breach | **can it be fixed in code (is_code_bug)** |
| example | error-rate spike, service down | slow query missing index, missing idempotency, panic |

Rationale: the fixer's downstream action is "edit code, open a PR". Handing it a
"capacity too low" issue produces needs-review noise it cannot act on — that is a
scaling/alerting concern.

**The boundary is enforced by `is_code_bug_hint` + the pipeline's `require_code_bug` gate:**

| hint | meaning | destination |
|---|---|---|
| 0.7+ | clear code bug (panic / missing idempotency / out-of-bounds) | → issue |
| 0.4–0.6 | likely fixable (slow query missing index, downstream call pattern) | → issue (passes the warning gate) |
| < 0.4 | capacity / ops / pure downstream fault (not code-fixable) | gated out → alerting/observability |

`critical` severity bypasses the code-bug gate (money path / user-impacting — file first, triage later).

## Sources

A source implements the `SignalSource` protocol (`source_type: str` + `poll() -> list[CandidateSignal]`).

- **Built-in:** `prometheus` (`signals/sources/prometheus.py`) — polls any
  Prometheus-compatible HTTP API; each configured query whose value breaches a
  threshold becomes one `CandidateSignal`. Zero internal dependencies, so the
  framework runs out of the box.
- **Plugins:** register environment-specific sources (your APM, slow-query log,
  alerting backend) via the `issue_fixer.signal_sources` entry-point group —
  see `signals/registry.py`. No fork required.

## Cross-scan dedup (TTL)

`signals/seen_store.py` persists the `dedup_key` of every filed issue. In real-file
mode `bin/signal_scan` loads recent keys into the pipeline's `seen_keys` and records
new ones after filing. The same signal is not re-filed within the TTL window; once it
expires, an ongoing problem is surfaced again. Applies to all sources.

## Usage

```bash
python bin/signal_scan.py --config myproject.yaml               # dry-run, print drafts
python bin/signal_scan.py --config myproject.yaml --no-dry-run  # file issues to fix_repo
```

Config shape (`signals:` + `signal_judge:`):

```yaml
service: myservice
fix_repo: you/your-repo                # where needs-review issues are filed
signals:
  - type: prometheus
    base_url: http://prometheus.example:9090
    queries:
      - expr: 'sum(rate(http_requests_total{status=~"5.."}[5m]))'
        severity: critical
        threshold: 1.0
        comparator: '>'
        title: '5xx error rate elevated'
        suspected_area: 'http handler'
        is_code_bug_hint: 0.6
signal_judge:
  min_severity: warning
  require_code_bug: true
  code_bug_threshold: 0.5
```
