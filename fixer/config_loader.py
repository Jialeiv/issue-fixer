"""Load + validate project.yaml into ProjectConfig dataclass."""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml


class ConfigError(ValueError):
    """Raised when project.yaml is malformed or missing required keys."""


@dataclass(frozen=True)
class RepoConfig:
    repo_path: str
    main_branch: str
    trace_dir: str


@dataclass(frozen=True)
class IssueContract:
    expected_section: str
    symptom_section: str
    trace_section: str
    trace_id_regex: str


@dataclass(frozen=True)
class VerifierStep:
    name: str
    cmd: str
    timeout: int
    cwd: str


@dataclass(frozen=True)
class VerificationConfig:
    required: list[VerifierStep]
    optional: list[VerifierStep]


@dataclass(frozen=True)
class StaticValidation:
    max_diff_lines: int


@dataclass(frozen=True)
class FixContract:
    branch_prefix: str
    mr_target: str
    draft_threshold: float
    max_per_batch: int
    static_validation: StaticValidation
    # W4 anchor self-correction: retries to feed workspace truth back to the
    # diagnoser on anchor-invalid. 0 = off (default, production behavior unchanged).
    self_correct_retries: int = 0


@dataclass(frozen=True)
class FeishuMrOpened:
    """Feishu group-notify config for the mr_opened event."""
    chat_id: str
    # env var name holding the open_id to @-mention; read at notify time so the
    # id is never hard-coded into the repo. Empty/missing → no mention.
    mention_open_id_env: str = ""


@dataclass(frozen=True)
class FeishuNotify:
    """Optional Feishu notification config. Absent sub-events → no notify."""
    mr_opened: FeishuMrOpened | None = None


@dataclass(frozen=True)
class ProjectConfig:
    name: str
    repo: RepoConfig
    issue_contract: IssueContract
    verification: VerificationConfig
    fix_contract: FixContract
    context_hints: list[str] = field(default_factory=list)
    # Optional Feishu group notification; None when the project.yaml omits it
    # (backward compatible — notification simply skipped).
    feishu_notify: FeishuNotify | None = None


_REQUIRED_TOP_KEYS = {
    "name", "repo", "issue_contract", "verification", "fix_contract",
}


def load(path: Path | str) -> ProjectConfig:
    text = Path(path).read_text(encoding="utf-8")
    try:
        raw: dict[str, Any] = yaml.safe_load(text) or {}
    except yaml.YAMLError as e:
        raise ConfigError(f"malformed yaml in {path}: {e}") from e
    missing = _REQUIRED_TOP_KEYS - raw.keys()
    if missing:
        raise ConfigError(f"missing top-level keys: {sorted(missing)}")
    return _from_dict(raw)


def _from_dict(raw: dict[str, Any]) -> ProjectConfig:
    repo = RepoConfig(**raw["repo"])
    ic = IssueContract(**raw["issue_contract"])
    verif = VerificationConfig(
        required=[VerifierStep(**s) for s in raw["verification"]["required"]],
        optional=[VerifierStep(**s) for s in (raw["verification"].get("optional") or [])],
    )
    sv = StaticValidation(**raw["fix_contract"]["static_validation"])
    fc_raw = dict(raw["fix_contract"])
    fc_raw["static_validation"] = sv
    fc = FixContract(**fc_raw)
    return ProjectConfig(
        name=raw["name"],
        repo=repo,
        issue_contract=ic,
        verification=verif,
        fix_contract=fc,
        context_hints=list(raw.get("context_hints") or []),
        feishu_notify=_parse_feishu_notify(raw.get("feishu_notify")),
    )


def _parse_feishu_notify(raw: dict[str, Any] | None) -> FeishuNotify | None:
    if not raw:
        return None
    mr = raw.get("mr_opened")
    mr_opened = FeishuMrOpened(**mr) if mr else None
    return FeishuNotify(mr_opened=mr_opened)
