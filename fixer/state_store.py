"""Per-issue persistent state with flock-protected updates."""
from __future__ import annotations

import contextlib
import fcntl
import json
import time
from collections.abc import Generator
from dataclasses import asdict, dataclass
from pathlib import Path


class StateLockTimeout(TimeoutError):
    """Could not acquire issue lock within timeout."""


def project_state_dir(base: Path | str, project: str, *, legacy_owner: str = "legacy") -> Path:
    """Return the per-project state dir under `base`, isolating issue numbers
    across projects (service-a #28 no longer collides with service-b #28).

    On first call, migrates any legacy *flat* state files at the root of `base`
    into the legacy_owner subdir (historically all flat state belonged to
    the default legacy owner). Idempotent and non-clobbering — already-resolved issues keep
    their state so fixer never re-runs them.
    """
    base = Path(base).expanduser()
    _migrate_flat_state(base, legacy_owner)
    pdir = base / project
    pdir.mkdir(parents=True, exist_ok=True)
    return pdir


def _migrate_flat_state(base: Path, legacy_owner: str) -> None:
    if not base.is_dir():
        return
    flat = [p for p in base.glob("*.json") if p.is_file()]
    flat += [p for p in base.glob("*.lock") if p.is_file()]
    if not flat:
        return
    dst = base / legacy_owner
    dst.mkdir(parents=True, exist_ok=True)
    for p in flat:
        target = dst / p.name
        if target.exists():
            p.unlink()  # subdir state wins; drop the stale flat copy
        else:
            p.rename(target)


_TERMINAL = {"mr_open", "permanent_failure", "done", "diagnosis_failed", "comment_only"}
# NOTE: comment_only is terminal *for this attempt*; a new issue body (e.g. user
# edited) is not auto-detected in v1. The user manually clears state if they want a retry.


@dataclass
class State:
    issue_number: int
    status: str = "new"
    retry_count: int = 0
    last_attempt_at: float = 0.0
    mr_url: str | None = None
    error: str | None = None


class StateStore:
    def __init__(self, state_dir: Path | str, lock_timeout: float = 10.0) -> None:
        self.state_dir = Path(state_dir).expanduser()
        self.state_dir.mkdir(parents=True, exist_ok=True)
        self.lock_timeout = lock_timeout

    def _path(self, n: int) -> Path:
        return self.state_dir / f"{n}.json"

    def _lock_path(self, n: int) -> Path:
        return self.state_dir / f"{n}.lock"

    @contextlib.contextmanager
    def _lock(self, n: int) -> Generator[None, None, None]:
        lp = self._lock_path(n)
        deadline = time.monotonic() + self.lock_timeout
        with open(lp, "a+") as fd:
            while True:
                try:
                    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except BlockingIOError as err:
                    if time.monotonic() > deadline:
                        raise StateLockTimeout(f"could not lock issue {n}") from err
                    time.sleep(0.05)
            yield
            fcntl.flock(fd, fcntl.LOCK_UN)

    def get_or_create(self, issue_number: int) -> State:
        with self._lock(issue_number):
            p = self._path(issue_number)
            if p.exists():
                return State(**json.loads(p.read_text()))
            st = State(issue_number=issue_number, last_attempt_at=time.time())
            p.write_text(json.dumps(asdict(st), indent=2))
            return st

    def update(self, issue_number: int, **fields: object) -> None:
        with self._lock(issue_number):
            p = self._path(issue_number)
            st = State(**json.loads(p.read_text())) if p.exists() else State(issue_number=issue_number)
            for k, v in fields.items():
                setattr(st, k, v)
            st.last_attempt_at = time.time()
            p.write_text(json.dumps(asdict(st), indent=2))

    def bump_retry(self, issue_number: int) -> int:
        with self._lock(issue_number):
            p = self._path(issue_number)
            st = State(**json.loads(p.read_text())) if p.exists() else State(issue_number=issue_number)
            st.retry_count += 1
            st.status = "pending_retry"
            st.last_attempt_at = time.time()
            p.write_text(json.dumps(asdict(st), indent=2))
            return st.retry_count

    def is_terminal(self, issue_number: int) -> bool:
        p = self._path(issue_number)
        if not p.exists():
            return False
        st = State(**json.loads(p.read_text()))
        return st.status in _TERMINAL
