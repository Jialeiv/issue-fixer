"""GitHubIssueSource — gh CLI wrapper (mocked subprocess, no real gh/network)."""
import json
from unittest.mock import MagicMock, patch

import pytest

from fixer.issue_source import (
    AuthExpiredError,
    GhCliError,
    GitHubIssueSource,
    Issue,
)


def _cp(stdout="", stderr="", code=0):
    return MagicMock(returncode=code, stdout=stdout, stderr=stderr)


def test_get_issue_returns_dataclass():
    src = GitHubIssueSource(repo="acme/legacy")
    payload = json.dumps({"number": 9, "title": "[medium] bug", "body": "## Trace\nabc", "state": "open"})
    with patch("subprocess.run", return_value=_cp(stdout=payload)) as m:
        issue = src.get(9)
    assert isinstance(issue, Issue)
    assert issue.number == 9
    assert issue.title.startswith("[medium]")
    assert "Trace" in issue.body
    assert issue.status == "open"
    argv = m.call_args.args[0]
    assert argv[:3] == ["gh", "issue", "view"]
    assert "-R" in argv and "acme/legacy" in argv


def test_list_backlog_parses_array():
    src = GitHubIssueSource(repo="acme/legacy")
    payload = json.dumps([
        {"number": 1, "title": "a", "body": "", "state": "open"},
        {"number": 2, "title": "b", "body": "", "state": "open"},
    ])
    with patch("subprocess.run", return_value=_cp(stdout=payload)):
        issues = src.list_backlog(limit=5)
    assert isinstance(issues, list)
    assert all(isinstance(i, Issue) for i in issues)
    assert [i.number for i in issues] == [1, 2]


def test_list_backlog_passes_label_when_configured():
    src = GitHubIssueSource(repo="acme/legacy", backlog_label="fixer-backlog")
    with patch("subprocess.run", return_value=_cp(stdout="[]")) as m:
        src.list_backlog(limit=3)
    argv = m.call_args.args[0]
    assert "--label" in argv and "fixer-backlog" in argv


def test_auth_failure_raises_typed_error():
    src = GitHubIssueSource(repo="acme/legacy")
    fail = _cp(code=1, stderr="gh: To get started with GitHub CLI, please run: gh auth login")
    with patch("subprocess.run", return_value=fail), pytest.raises(AuthExpiredError):
        src.get(9)


# --- transient retry: gh hits sporadic 5xx / rate limits ---

_TRANSIENT_STDERR = "HTTP 502: Bad Gateway"


def test_retries_on_transient_then_succeeds(monkeypatch):
    monkeypatch.setattr("fixer.issue_source.time.sleep", lambda _s: None)
    src = GitHubIssueSource(repo="acme/legacy")
    transient = _cp(code=1, stderr=_TRANSIENT_STDERR)
    success = _cp(stdout="ok")
    with patch("subprocess.run", side_effect=[transient, success]) as r:
        src.comment(9, "body")
    assert r.call_count == 2


def test_gives_up_after_max_transient_retries(monkeypatch):
    monkeypatch.setattr("fixer.issue_source.time.sleep", lambda _s: None)
    src = GitHubIssueSource(repo="acme/legacy")
    transient = _cp(code=1, stderr=_TRANSIENT_STDERR)
    with patch("subprocess.run", return_value=transient) as r:
        with pytest.raises(GhCliError, match="exit 1"):
            src.comment(9, "body")
    assert r.call_count == 3


def test_does_not_retry_non_transient(monkeypatch):
    monkeypatch.setattr("fixer.issue_source.time.sleep", lambda _s: None)
    src = GitHubIssueSource(repo="acme/legacy")
    fail = _cp(code=1, stderr="unknown flag")
    with patch("subprocess.run", return_value=fail) as r:
        with pytest.raises(GhCliError):
            src.comment(9, "body")
    assert r.call_count == 1


def test_create_mr_parses_pr_url():
    src = GitHubIssueSource(repo="acme/legacy")
    out = "https://github.com/acme/legacy/pull/42\n"
    with patch("subprocess.run", return_value=_cp(stdout=out)) as m:
        ref = src.create_mr("fixer/9-abc", "main", "title", "desc")
    assert ref["number"] == 42
    assert ref["url"].endswith("/pull/42")
    argv = m.call_args.args[0]
    assert argv[:3] == ["gh", "pr", "create"]
    assert "--draft" in argv
