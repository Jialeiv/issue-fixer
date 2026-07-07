"""Build a branch, push, and open an MR with a structured description."""
from __future__ import annotations

import secrets
import subprocess
from dataclasses import dataclass
from pathlib import Path

from fixer.body_parser import ParsedIssue
from fixer.diagnoser import DiagnosisReport
from fixer.issue_source import GitHubIssueSource


@dataclass(frozen=True)
class MRRef:
    url: str
    number: int


class MRBuilder:
    def __init__(
        self,
        issue_source: GitHubIssueSource,
        branch_prefix: str,
        mr_target: str,
    ) -> None:
        self.src = issue_source
        self.branch_prefix = branch_prefix
        self.mr_target = mr_target

    def build(
        self,
        *,
        parsed: ParsedIssue,
        report: DiagnosisReport,
        workspace: Path,
        issue_number: int,
        issue_title: str,
    ) -> MRRef:
        branch = f"{self.branch_prefix}{issue_number}-{secrets.token_hex(3)}"
        self._git(workspace, "checkout", "-b", branch)
        self._git(workspace, "add", "-A")
        self._git(workspace, "commit", "-m", self._commit_message(issue_number, issue_title, report))
        self._git(workspace, "push", "-u", "origin", branch)
        envelope = self.src.create_mr(
            source_branch=branch,
            target_branch=self.mr_target,
            title=self._mr_title(issue_number, issue_title),
            description=self._mr_description(parsed, report, issue_number),
        )
        url = envelope.get("url") or ""
        number = envelope.get("number") or 0
        return MRRef(url=url, number=int(number))

    def _git(self, ws: Path, *args: str) -> None:
        cp = subprocess.run(
            ["git", *args], cwd=ws, capture_output=True, text=True, check=False,
        )
        if cp.returncode != 0:
            raise RuntimeError(f"git {args} failed: {cp.stderr}")

    @staticmethod
    def _commit_message(issue_number: int, title: str, report: DiagnosisReport) -> str:
        # keep machine-readable `fixer:` subject prefix; rest is Chinese.
        return f"fixer: 修复 issue #{issue_number}\n\n{report.root_cause}\n"

    @staticmethod
    def _mr_title(issue_number: int, title: str) -> str:
        return f"fixer: #{issue_number} {title[:60]}"

    def _mr_description(
        self, parsed: ParsedIssue, report: DiagnosisReport, issue_number: int,
    ) -> str:
        evidence_md = "\n".join(
            f"> ({q['from']}) {q['text']}" for q in report.evidence_quotes
        )
        meta_md = ""
        if report.meta_repo_changes_needed:
            meta_md = "\n## 主仓也需改动（需人工处理）\n" + "\n".join(
                f"- {m}" for m in report.meta_repo_changes_needed
            )
        # link back to the original issue so reviewers can open it from the MR
        issue_url = f"https://github.com/{self.src.repo}/issues/{issue_number}"
        source_line = f"[`{self.src.repo}#{issue_number}`]({issue_url})"
        # for trace-bearing issues, also include the original trace/tags/branch metadata
        if parsed.trace_id:
            source_line += (
                f" — trace_id={parsed.trace_id}, tags={parsed.tags}, branch={parsed.branch}"
            )
        return (
            f"**由 issue-fixer 自动生成** — confidence={report.confidence:.2f}\n"
            f"\n## 来源 issue\n{source_line}\n"
            f"\n## 根本原因\n{report.root_cause}\n"
            f"\n## 证据\n{evidence_md}"
            f"{meta_md}\n"
            f"\n---\n"
            f"审核人：请核对下方改动行与「根本原因」是否相符，CI 通过且理由成立再合并\n"
        )
