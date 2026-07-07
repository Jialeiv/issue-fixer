"""Issue/PR backend via the GitHub ``gh`` CLI.

All GitHub interaction goes through :class:`GitHubIssueSource`. It shells out to
``gh`` (run ``gh auth login`` once); credentials and transport are whatever the
CLI is configured with, so there is no token handling here.

Swapping backends (GitLab, Gitea, an internal tracker) means providing a class
with the same method surface — ``get`` / ``list_backlog`` / ``comment`` /
``create_issue`` / ``create_mr`` — and constructing it where the CLIs wire one up.
"""
from __future__ import annotations

import json
import logging
import re
import subprocess
import time
from dataclasses import dataclass
from typing import Any

log = logging.getLogger(__name__)


class GhCliError(RuntimeError):
    """gh CLI call failed."""


class AuthExpiredError(GhCliError):
    """gh returned an authentication failure (transient — re-login required)."""


@dataclass(frozen=True)
class Issue:
    number: int
    title: str
    body: str
    status: str


_AUTH_MARKERS = ("authentication required", "gh auth login", "HTTP 401")
# gh can hit transient network/abuse-rate errors that succeed on a fresh call.
_TRANSIENT_MARKERS = ("timeout", "connection reset", "HTTP 502", "HTTP 503", "secondary rate limit")
_RETRY_MAX = 3
_RETRY_BASE_SECONDS = 1.0

_URL_NUMBER_RE = re.compile(r"/(\d+)(?:\s|$)")


def _is_transient(stderr: str) -> bool:
    low = stderr.lower()
    return any(m.lower() in low for m in _TRANSIENT_MARKERS)


def _is_auth(stderr: str) -> bool:
    low = stderr.lower()
    return any(m.lower() in low for m in _AUTH_MARKERS)


class GitHubIssueSource:
    def __init__(self, repo: str, *, backlog_label: str | None = None) -> None:
        self.repo = repo
        self.backlog_label = backlog_label

    # ---- gh plumbing -----------------------------------------------------

    def _run(self, *args: str) -> str:
        cmd = ["gh", *args]
        cp: subprocess.CompletedProcess | None = None
        for attempt in range(1, _RETRY_MAX + 1):
            cp = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
            if cp.returncode == 0:
                return cp.stdout
            if _is_auth(cp.stderr):
                raise AuthExpiredError(cp.stderr.strip())
            if attempt == _RETRY_MAX or not _is_transient(cp.stderr):
                break
            backoff = _RETRY_BASE_SECONDS * (2 ** (attempt - 1))
            log.warning("gh transient (attempt %d/%d); retry in %.1fs", attempt, _RETRY_MAX, backoff)
            time.sleep(backoff)
        assert cp is not None
        raise GhCliError(f"gh exit {cp.returncode}: {cp.stderr[-500:]}")

    def _run_json(self, *args: str) -> Any:
        out = self._run(*args)
        try:
            return json.loads(out)
        except json.JSONDecodeError as e:
            raise GhCliError(f"non-json gh output: {out[:500]}") from e

    @staticmethod
    def _number_from_url(out: str) -> int:
        # gh issue/pr create prints the resource URL on stdout.
        m = _URL_NUMBER_RE.search(out.strip() + " ")
        return int(m.group(1)) if m else 0

    @staticmethod
    def _to_issue(d: dict[str, Any]) -> Issue:
        return Issue(
            number=int(d["number"]),
            title=d.get("title") or "",
            body=d.get("body") or "",
            status=d.get("state") or "",
        )

    # ---- issue / pr surface ---------------------------------------------

    def get(self, number: int) -> Issue:
        d = self._run_json(
            "issue", "view", str(number), "-R", self.repo,
            "--json", "number,title,body,state",
        )
        return self._to_issue(d)

    def list_backlog(self, limit: int = 3) -> list[Issue]:
        args = [
            "issue", "list", "-R", self.repo, "--state", "open",
            "--limit", str(limit), "--json", "number,title,body,state",
        ]
        if self.backlog_label:
            args += ["--label", self.backlog_label]
        rows = self._run_json(*args) or []
        return [self._to_issue(r) for r in rows]

    def comment(self, number: int, body: str) -> None:
        self._run("issue", "comment", str(number), "-R", self.repo, "--body", body)

    def create_issue(self, title: str, body: str) -> dict[str, Any]:
        out = self._run(
            "issue", "create", "-R", self.repo, "--title", title, "--body", body,
        )
        return {"number": self._number_from_url(out), "url": out.strip()}

    def create_mr(
        self, source_branch: str, target_branch: str, title: str, description: str,
    ) -> dict[str, Any]:
        out = self._run(
            "pr", "create", "-R", self.repo,
            "--head", source_branch, "--base", target_branch,
            "--title", title, "--body", description, "--draft",
        )
        return {"number": self._number_from_url(out), "url": out.strip()}
