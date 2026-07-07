# issue-fixer

**English** | [中文](README.zh-CN.md)

Signal-driven automated fix framework: **detect → diagnose → patch → open a PR**, behind a human-approval gate.

A monitoring signal (or a hand-filed issue) describes a symptom; issue-fixer pulls the
issue, reconstructs the failure from its execution trace, asks an LLM for a structured
diagnosis, applies the proposed change in an isolated workspace, runs your verification
suite, and — only if it stays green — opens a **draft** pull request for a human to review.
Nothing merges automatically.

## Architecture

```mermaid
flowchart TB
    subgraph SIG["Signal layer (upstream)"]
        SRC["SignalSource.poll()<br/>built-in: prometheus<br/>plugins: your APM / logs"] --> JUDGE["judge: hard gate<br/>+ is_code_bug + severity"]
        JUDGE --> FILE["file needs-review issue"]
    end
    FILE -.-> TRACKER[("issue tracker<br/>GitHub via gh")]
    TRACKER --> ORCH
    subgraph FIX["Fixer (orchestrator.py)"]
        ORCH["pull backlog issue"] --> PARSE["body_parser<br/>+ trace_resolver"]
        PARSE --> DIAG["diagnoser<br/>(LLM → DiagnosisReport JSON)"]
        DIAG --> CONF{"confidence ≥ threshold?"}
        CONF -- "no" --> CMT["comment on issue, stop"]
        CONF -- "yes" --> PATCH["patcher (apply changes<br/>in isolated workspace)"]
        PATCH --> VALID["validator<br/>(anchors / diff size)"]
        VALID --> VERIFY["verifier<br/>(run your test suite)"]
        VERIFY -- "red" --> CMT
        VERIFY -- "green" --> MR["mr_builder → draft PR"]
    end
    MR --> REVIEW["human review + merge"]
    ORCH -.-> OBS["observability<br/>(one OTel span per attempt)"]
    DIAG -.-> OBS
    VERIFY -.-> OBS
```

## How it works

1. **Signal layer** (`signals/`) — `SignalSource`s poll backends and emit
   `CandidateSignal`s; a judge keeps only code-fixable ones (see
   [`signals/README.md`](signals/README.md)) and files them as needs-review issues.
2. **Pull + parse** (`orchestrator.py`, `body_parser.py`, `trace_resolver.py`) — read
   `backlog` issues, parse the body against the project's `IssueContract`, and load the
   referenced execution trace.
3. **Diagnose** (`diagnoser.py`) — an LLM (the local `claude` CLI by default) returns a
   strict-JSON `DiagnosisReport`: root cause, evidence quotes, confidence, and proposed
   changes. Below the `draft_threshold` it only comments.
4. **Patch + validate** (`patcher.py`, `validator.py`) — apply the changes in an isolated
   workspace; reject invalid anchors or oversized diffs.
5. **Verify** (`verifier.py`) — run the project's required (and optional) verification
   steps. Red → comment instead of PR.
6. **Open PR** (`mr_builder.py`) — branch, commit, push, and open a **draft** PR via the
   `gh` CLI, linking back to the source issue. A human reviews and merges.

Every attempt emits one OTel span (`observability.py`).

## Extension points

| Seam | Where | How to swap |
|---|---|---|
| **Signal source** | `signals/registry.py` + `issue_fixer.signal_sources` entry points | Ship `prometheus` built-in; register your APM / log / alerting source as a plugin (factory `(entry, *, service) -> SignalSource`). |
| **Issue/PR backend** | `fixer/issue_source.py` (`GitHubIssueSource` via `gh`) | Provide a class with the same surface (`get`/`list_backlog`/`comment`/`create_issue`/`create_mr`) for GitLab/Gitea/an internal tracker. |
| **Diagnosis model** | `fixer/diagnoser.py` | Defaults to the local `claude` CLI; swap for any model that returns the JSON schema. |
| **Verification** | project config `verification:` | Declare your own required/optional shell steps. |

## Quickstart

```bash
python3.11 -m venv .venv && . .venv/bin/activate
pip install -e ".[dev]"
pytest -m "not live_llm" -q     # 154 tests

# 1) signal scan → needs-review issues (dry-run prints drafts)
fixer-signal-scan --config myproject.yaml

# 2) fixer pass: pull backlog issues → diagnose → patch → draft PR (dry-run)
fixer-run --config myproject.yaml --dry-run
```

Requires Python 3.11+, the `gh` CLI (`gh auth login` once) for the issue/PR backend, and
the `claude` CLI on PATH for diagnosis.

## Configuration

A project config yaml declares the repo, the issue contract (section headers + trace-id
regex the parser keys off), the verification steps, and the fix contract (branch prefix,
PR target, draft threshold, diff caps). See
[`tests/fixtures/project_configs/legacy.yaml`](tests/fixtures/project_configs/legacy.yaml)
for a complete annotated example, and [`signals/README.md`](signals/README.md) for the
`signals:` / `signal_judge:` blocks.

## License

MIT — see [LICENSE](LICENSE).
