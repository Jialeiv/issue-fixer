"""PromptHub MVP: enforce that every TRACKED_PROMPTS file has its current
sha256 logged in prompts/REGISTRY.md. If you edit a prompt without updating
the registry, this test fails and tells you which line to bump.

This is the cheapest reproducibility guard we have until prompt-versioning
is more formal (e.g. per-prompt git submodule). See prompts/REGISTRY.md for
why this exists and how to add a new prompt.
"""
from __future__ import annotations

import hashlib
import re
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
REGISTRY = REPO_ROOT / "prompts" / "REGISTRY.md"

# Paths are relative to REPO_ROOT.
TRACKED_PROMPTS = [
    "fixer/diagnoser_prompt.md",
]

_SHA_LINE_RE = re.compile(
    r"^- \*\*Last logged sha256\*\*: `(?P<sha>[0-9a-f]{64})`\s*$",
    flags=re.MULTILINE,
)


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _registry_text() -> str:
    if not REGISTRY.exists():
        pytest.fail(f"REGISTRY.md missing at {REGISTRY}. See prompts/REGISTRY.md schema.")
    return REGISTRY.read_text()


def _registry_section_for(prompt_relpath: str, text: str) -> str:
    """Return the slice of REGISTRY.md describing this prompt.

    We split on '## <relpath>' headers. Robust enough for the current
    one-section-per-prompt layout.
    """
    marker = f"## {prompt_relpath}"
    idx = text.find(marker)
    if idx == -1:
        pytest.fail(
            f"REGISTRY.md has no '## {prompt_relpath}' section. "
            f"Add one matching the schema in prompts/REGISTRY.md."
        )
    # The section ends at the next '## ' or '---' boundary, whichever is first.
    after = text[idx + len(marker):]
    end_h2 = after.find("\n## ")
    end_hr = after.find("\n---")
    end_candidates = [e for e in (end_h2, end_hr) if e != -1]
    end = min(end_candidates) if end_candidates else len(after)
    return after[:end]


@pytest.mark.parametrize("prompt_relpath", TRACKED_PROMPTS)
def test_prompt_sha256_matches_registry(prompt_relpath: str) -> None:
    prompt_path = REPO_ROOT / prompt_relpath
    assert prompt_path.exists(), f"tracked prompt missing on disk: {prompt_path}"

    actual_sha = _sha256(prompt_path)
    section = _registry_section_for(prompt_relpath, _registry_text())

    m = _SHA_LINE_RE.search(section)
    assert m, (
        f"REGISTRY.md section for '{prompt_relpath}' has no parseable "
        f"'Last logged sha256' line. Expected format:\n"
        f"  - **Last logged sha256**: `<64-hex>`"
    )
    logged_sha = m.group("sha")
    assert actual_sha == logged_sha, (
        f"\n\nPROMPT CHANGED WITHOUT REGISTRY UPDATE\n"
        f"  prompt:         {prompt_relpath}\n"
        f"  current sha256: {actual_sha}\n"
        f"  logged sha256:  {logged_sha}\n\n"
        f"Fix: edit prompts/REGISTRY.md\n"
        f"  - bump 'Last logged sha256' to {actual_sha}\n"
        f"  - bump 'Last logged commit' (use the SHA you're about to create)\n"
        f"  - add a row to 'Change history' table describing the edit\n"
        f"Commit prompt + REGISTRY together so this test passes again."
    )
