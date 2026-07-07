"""Call claude CLI once per issue, parse + validate DiagnosisReport JSON."""
from __future__ import annotations

import json
import logging
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import jsonschema

log = logging.getLogger(__name__)


class DiagnosisFailedError(RuntimeError):
    """Failed to produce a valid DiagnosisReport (JSON / schema / timeout)."""


DIAGNOSIS_SCHEMA = {
    "type": "object",
    "required": ["root_cause", "evidence_quotes", "proposed_changes", "confidence"],
    "properties": {
        "root_cause": {"type": "string", "minLength": 10},
        "evidence_quotes": {
            "type": "array",
            "items": {
                "type": "object",
                "required": ["from", "text"],
                "properties": {
                    "from": {"enum": ["trace", "code"]},
                    "text": {"type": "string", "minLength": 1},
                },
            },
        },
        "proposed_changes": {
            "type": "array",
            "items": {
                "type": "object",
                "required": ["path", "locate_strategy", "after", "rationale"],
                "properties": {
                    "path": {"type": "string"},
                    "locate_strategy": {"enum": ["exact_string", "new_file"]},
                    "before": {"type": ["string", "null"]},
                    "after": {"type": "string"},
                    "rationale": {"type": "string"},
                },
            },
        },
        "confidence": {"type": "number", "minimum": 0.0, "maximum": 1.0},
        "why_low_confidence": {"type": "string"},
        "meta_repo_changes_needed": {"type": "array", "items": {"type": "string"}},
    },
}


@dataclass(frozen=True)
class ProposedChange:
    path: str
    locate_strategy: str  # "exact_string" | "new_file"
    after: str
    rationale: str
    before: str | None = None


@dataclass(frozen=True)
class DiagnosisReport:
    root_cause: str
    evidence_quotes: list[dict[str, str]]
    proposed_changes: list[ProposedChange]
    confidence: float
    why_low_confidence: str = ""
    meta_repo_changes_needed: list[str] = field(default_factory=list)


_PROMPT_PATH = Path(__file__).parent / "diagnoser_prompt.md"


class Diagnoser:
    def __init__(
        self,
        claude_cmd: str = "claude",
        model: str = "claude-opus-4-7",
        # 2026-06-02: bumped 180->300. ~5% of opus diagnose runs hit the 180s
        # ceiling (occasional). Keep model unchanged —
        # diagnosis quality drives MR correctness; only widen the wall-clock budget.
        timeout: float = 300.0,
        retry_on_invalid: bool = True,
    ) -> None:
        self.claude_cmd = claude_cmd
        self.model = model
        self.timeout = timeout
        self.retry_on_invalid = retry_on_invalid
        self._template = _PROMPT_PATH.read_text(encoding="utf-8")

    def run(
        self,
        *,
        issue_title: str,
        issue_body: str,
        expected: str | None,
        trace_json: dict[str, Any],
        context_hints: list[str],
        workspace_files: list[str],
        correction_feedback: str = "",
        cwd: str | None = None,
    ) -> DiagnosisReport:
        prompt = self._render(
            issue_title, issue_body, expected, trace_json, context_hints,
            workspace_files, correction_feedback,
        )
        attempts = 2 if self.retry_on_invalid else 1
        last_err: Exception | None = None
        for i in range(attempts):
            try:
                stdout = self._call_claude(prompt, cwd=cwd)
                raw = json.loads(stdout)
                jsonschema.validate(instance=raw, schema=DIAGNOSIS_SCHEMA)
                return _from_dict(raw)
            except subprocess.TimeoutExpired as e:
                raise DiagnosisFailedError(f"claude CLI timeout after {self.timeout}s") from e
            except (json.JSONDecodeError, jsonschema.ValidationError) as e:
                last_err = e
                log.warning("diagnose attempt %d invalid: %s", i + 1, e)
                continue
        raise DiagnosisFailedError(f"schema/parse failure after {attempts} attempts: {last_err}")

    def _call_claude(self, prompt: str, cwd: str | None = None) -> str:
        # `cwd` lets claude's Read/Grep/Glob tools operate inside the worktree, so the
        # diagnoser can locate actual source files instead of guessing from a path list.
        cp = subprocess.run(
            [self.claude_cmd, "-p", "--model", self.model, "--print", prompt],
            capture_output=True, text=True, timeout=self.timeout, cwd=cwd,
        )
        if cp.returncode != 0:
            raise DiagnosisFailedError(f"claude exit {cp.returncode}: {cp.stderr[-500:]}")
        return cp.stdout.strip()

    _WORKSPACE_FILES_LIMIT = 200

    def _render(
        self, title: str, body: str, expected: str | None,
        trace_json: dict[str, Any], hints: list[str], workspace_files: list[str],
        correction_feedback: str = "",
    ) -> str:
        files_block = self._format_workspace_files(workspace_files)
        prompt = (self._template
            .replace("{issue_title}", title)
            .replace("{issue_body}", body)
            .replace("{expected}", expected or "(not provided — infer from Symptom)")
            .replace("{trace_json}", json.dumps(trace_json, indent=2, ensure_ascii=False))
            .replace("{context_hints}", "\n".join(f"- {h}" for h in hints))
            .replace("{workspace_files}", files_block)
            .replace("{schema}", json.dumps(DIAGNOSIS_SCHEMA, indent=2))
        )
        if correction_feedback:
            prompt += (
                "\n\n## Correction — previous attempt failed validation\n"
                + correction_feedback
                + "\n"
            )
        return prompt

    @classmethod
    def _format_workspace_files(cls, files: list[str]) -> str:
        if not files:
            return "(workspace empty or listing failed)"
        total = len(files)
        shown = files[: cls._WORKSPACE_FILES_LIMIT]
        body = "\n".join(shown)
        if total > cls._WORKSPACE_FILES_LIMIT:
            body += f"\n(truncated, showing first {cls._WORKSPACE_FILES_LIMIT} of {total})"
        return body


def _from_dict(raw: dict[str, Any]) -> DiagnosisReport:
    return DiagnosisReport(
        root_cause=raw["root_cause"],
        evidence_quotes=raw["evidence_quotes"],
        proposed_changes=[ProposedChange(**c) for c in raw["proposed_changes"]],
        confidence=float(raw["confidence"]),
        why_low_confidence=raw.get("why_low_confidence", ""),
        meta_repo_changes_needed=list(raw.get("meta_repo_changes_needed") or []),
    )
