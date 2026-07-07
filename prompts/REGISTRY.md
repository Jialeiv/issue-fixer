# Prompts Registry

This file is the **single source of truth** for every LLM-facing prompt in this
repo. Every prompt change MUST update the corresponding entry below in the SAME
commit, or `tests/test_prompt_registry.py` will fail in CI.

The intent is to make prompt-edit experiments reproducible: future-you (or a
reviewer) can scan this file to see why a prompt was last changed, who owns it,
what observable effect the previous change had, and how to roll it back.

## How to change a prompt

1. Edit the prompt file (e.g. `fixer/diagnoser_prompt.md`).
2. Update **this** REGISTRY:
   - Bump `Last logged commit` to "(pending — will be this commit)" before commit;
     either fix it to the real SHA in a follow-up amend, OR leave it as the
     previous SHA and rely on the test failing to force a real update.
   - Recompute and bump `Last logged sha256` (`sha256sum <path>` or
     `python -c "import hashlib;print(hashlib.sha256(open('<path>','rb').read()).hexdigest())"`).
   - Add a new row to **Change history** describing what + why.
3. `git add` both files and commit them together.
4. Wait for N new pipeline events (>= 5 ideally) before drawing conclusions
   about impact — single-event N=1 is anecdote, not evidence.
5. Once you have data, fill the previously-empty `Impact observed` cell for
   that row.

## Rollback recipe

`git revert <sha>` on the prompt commit also reverts the REGISTRY entry, since
they share a commit. The test will then pass again because the registry's
sha256 will match the reverted file's content.

## Why this exists

2026-05-23 ralph round 2 hit a hard problem: the diagnoser prompt had been
edited 6 times in 7 days (commits `c857645`, `b640b9a`, `d450932`, `9fec3a7`,
`87e4470`, `8ce86cc`) and the resulting confidence-distribution data could
not be cleanly attributed to any single change — confounders dominated. This
registry forces every change to leave a trail with a hypothesis and an impact
field, so the next data analysis has a clean attribution chain.

---

## fixer/diagnoser_prompt.md

- **Purpose**: System prompt for `claude -p` subprocess in `fixer/diagnoser.py`. Tells the LLM how to produce a `DiagnosisReport` JSON for a given (issue + execution trace).
- **Owner**: maintainer
- **Last logged commit**: `(open-source baseline)`
- **Last logged sha256**: `3de258ce2fdf9ee844cf0499a6db7a5de61fd5d89b1bb79848ad4a83fb5e5036`

### Change history

| Commit | Date | Summary | Impact observed |
|---|---|---|---|
| `6a34846` | 2026-05-13 | M6.1: diagnoser introduced (claude CLI subprocess + JSON schema + retry-once). Original prompt. | Baseline; pre-tier era |
| `c857645` | 2026-05-15 | Inject `git ls-files` into prompt for path grounding (workspace_files section) | (not measured) |
| `b640b9a` | 2026-05-14 | Forbid empty `proposed_changes` via prompt rule | (not measured) |
| `d450932` | 2026-05-19 | Forbid `new_file` when path already exists | (not measured) |
| `9fec3a7` | 2026-05-21 | Introduce 5-tier confidence rubric to avoid 0.35 clustering | **Confidence cap ⇒ max=0.55 across N=15 events (UNINTENDED, see calibration doc)** |
| `ac9f952` | 2026-05-21 | P1.1 13-step emit_span + `US-003 exact_string` before guard (prompt touched as side effect) | (orthogonal — observability work) |
| `87e4470` | 2026-05-23 | Rewrite rubric to make tier 1 reachable for single-file verifier-clean patches | (intermediate — superseded by `8ce86cc` before any data landed) |
| `8ce86cc` | 2026-05-23 | Tighten tier 1 with epistemic gate (`trace contains direct evidence`) after critic review | **Issue #27 (first event after commit, 5/24 09:25) ⇒ conf=0.82 — broke 0.55 cap as predicted** |
| `de66232` | 2026-06-02 | zh-CN: translate human-readable instructions/rubric to Chinese so LLM emits root_cause/evidence/rationale in Chinese. JSON schema field names, enum/error values, code examples, file paths, and `{...}` template placeholders kept English verbatim (diagnosis contract unchanged). | (not yet measured — dry-run confirmed schema still valid) |

### Related artifacts

- Rollback verified: `git revert 8ce86cc 87e4470` restores `9fec3a7` rubric

---

## Adding a new prompt to the registry

If you add a new `*_prompt.md` (or similar LLM-facing template) to the repo:

1. Add a new top-level section here matching the schema above (`Purpose`, `Owner`, `Last logged commit`, `Last logged sha256`, `Change history` table).
2. Add the path to the `TRACKED_PROMPTS` constant in `tests/test_prompt_registry.py`.
3. Commit all three (the new prompt, this REGISTRY update, the test update) together.
