"""GitHubIssueSource.create_issue (used by the signal layer)."""
from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest

from fixer.issue_source import GhCliError, GitHubIssueSource


def _cp(stdout="", stderr="", code=0):
    return MagicMock(returncode=code, stdout=stdout, stderr=stderr)


def test_create_issue_calls_gh_issue_create():
    src = GitHubIssueSource(repo="acme/legacy")
    out = "https://github.com/acme/legacy/issues/77\n"
    with patch("subprocess.run", return_value=_cp(stdout=out)) as m:
        data = src.create_issue("my title", "my body")
    args = m.call_args.args[0]
    assert args[:3] == ["gh", "issue", "create"]
    assert "-R" in args and "acme/legacy" in args
    assert args[args.index("--title") + 1] == "my title"
    assert args[args.index("--body") + 1] == "my body"
    assert data["number"] == 77
    assert data["url"].endswith("/issues/77")


def test_create_issue_raises_on_error():
    src = GitHubIssueSource(repo="x/y")
    with patch("subprocess.run", return_value=_cp(code=1, stderr="repo not found")), \
            pytest.raises(GhCliError):
        src.create_issue("t", "b")
