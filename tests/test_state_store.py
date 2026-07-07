import fcntl

import pytest

from fixer.state_store import StateLockTimeout, StateStore


def test_get_or_create_default(tmp_path):
    s = StateStore(state_dir=tmp_path / "state")
    st = s.get_or_create(issue_number=9)
    assert st.status == "new"
    assert st.retry_count == 0


def test_update_status_persists(tmp_path):
    s = StateStore(state_dir=tmp_path / "state")
    s.get_or_create(9)
    s.update(9, status="mr_open", mr_url="https://...")
    st2 = s.get_or_create(9)  # idempotent read
    assert st2.status == "mr_open"
    assert st2.mr_url == "https://..."


def test_bump_retry_increments(tmp_path):
    s = StateStore(state_dir=tmp_path / "state")
    s.get_or_create(9)
    s.bump_retry(9)
    s.bump_retry(9)
    st = s.get_or_create(9)
    assert st.retry_count == 2
    assert st.status == "pending_retry"


def test_terminal_states_block_re_entry(tmp_path):
    """Once permanent_failure or mr_open, subsequent runs should treat as 'skip'."""
    s = StateStore(state_dir=tmp_path / "state")
    s.get_or_create(9)
    s.update(9, status="permanent_failure")
    assert s.is_terminal(9)


def test_concurrent_lock_timeout(tmp_path):
    state_dir = tmp_path / "state"
    state_dir.mkdir()
    lock = state_dir / "9.lock"
    # Hold the lock from a side channel
    with open(lock, "w") as fd:
        fcntl.flock(fd, fcntl.LOCK_EX)
        try:
            s = StateStore(state_dir=state_dir, lock_timeout=0.5)
            with pytest.raises(StateLockTimeout):
                s.update(9, status="comment_only")
        finally:
            fcntl.flock(fd, fcntl.LOCK_UN)
