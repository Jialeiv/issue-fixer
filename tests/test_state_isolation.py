"""TDD: per-project state isolation + safe migration of legacy flat state.

Before this, fixer_run used a single flat state_dir keyed by issue_number, so
myservice #28 would collide with legacy #28. We move to
state/<project>/, migrating the existing flat state into the legacy
subdir on first call (idempotent — must not re-run the already-resolved issues).
"""
from __future__ import annotations

from fixer.state_store import StateStore, project_state_dir


def test_project_state_dir_isolates_same_issue_number(tmp_path):
    da = StateStore(project_state_dir(tmp_path, "legacy"))
    sb = StateStore(project_state_dir(tmp_path, "myservice"))
    da.update(28, status="mr_open")
    sb.update(28, status="comment_only")
    assert da.is_terminal(28)                      # legacy #28 = mr_open
    assert sb.is_terminal(28)                      # myservice #28 = comment_only
    # they are distinct files, not the same state
    assert StateStore(tmp_path / "legacy").get_or_create(28).status == "mr_open"
    assert StateStore(tmp_path / "myservice").get_or_create(28).status == "comment_only"


def test_migrates_legacy_flat_state_into_legacy(tmp_path):
    # simulate existing flat state (legacy issues 9, 28 already resolved)
    (tmp_path / "9.json").write_text('{"issue_number": 9, "status": "comment_only"}')
    (tmp_path / "9.lock").write_text("")
    (tmp_path / "28.json").write_text('{"issue_number": 28, "status": "mr_open"}')

    pdir = project_state_dir(tmp_path, "legacy")

    # flat files moved under legacy/, root no longer has them
    assert (pdir / "9.json").exists()
    assert (pdir / "28.json").exists()
    assert not (tmp_path / "9.json").exists()
    # migrated state is preserved → fixer won't re-run these resolved issues
    assert StateStore(pdir).is_terminal(28)
    assert StateStore(pdir).is_terminal(9)


def test_migration_is_idempotent(tmp_path):
    (tmp_path / "9.json").write_text('{"issue_number": 9, "status": "mr_open"}')
    project_state_dir(tmp_path, "legacy")
    # second call must not error or move anything new
    project_state_dir(tmp_path, "legacy")
    assert (tmp_path / "legacy" / "9.json").exists()
    assert StateStore(tmp_path / "legacy").is_terminal(9)


def test_migration_does_not_clobber_existing_subdir_state(tmp_path):
    # legacy/ already has #9 = mr_open; a stray flat #9 = new must NOT overwrite
    (tmp_path / "legacy").mkdir()
    (tmp_path / "legacy" / "9.json").write_text('{"issue_number": 9, "status": "mr_open"}')
    (tmp_path / "9.json").write_text('{"issue_number": 9, "status": "new"}')
    project_state_dir(tmp_path, "legacy")
    # existing terminal state wins
    assert StateStore(tmp_path / "legacy").get_or_create(9).status == "mr_open"


def test_no_flat_state_is_a_noop(tmp_path):
    pdir = project_state_dir(tmp_path, "myservice")
    assert pdir == tmp_path / "myservice"
    assert pdir.is_dir()
