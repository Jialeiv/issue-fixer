"""Create + cleanup git worktrees for issue-scoped sandboxes."""
from __future__ import annotations

import secrets
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class WorkspaceRef:
    path: Path
    branch: str | None


def create(repo_root: Path, main_branch: str, issue_number: int) -> WorkspaceRef:
    """Add a detached worktree fresh-checked-out from main_branch."""
    suffix = secrets.token_hex(3)
    ws = Path(f"/tmp/fixer-{issue_number}-{suffix}")
    if ws.exists():
        shutil.rmtree(ws)
    cp = subprocess.run(
        ["git", "worktree", "add", "--detach", str(ws), main_branch],
        cwd=repo_root, capture_output=True, text=True,
    )
    if cp.returncode != 0:
        raise RuntimeError(f"git worktree add failed: {cp.stderr}")
    return WorkspaceRef(path=ws, branch=None)


def cleanup(repo_root: Path, ws: WorkspaceRef) -> None:
    subprocess.run(
        ["git", "worktree", "remove", "--force", str(ws.path)],
        cwd=repo_root, capture_output=True, text=True,
    )
    if ws.path.exists():
        shutil.rmtree(ws.path, ignore_errors=True)
