from fixer.config_loader import VerificationConfig, VerifierStep
from fixer.verifier import verify


def test_required_green(tmp_path):
    cfg = VerificationConfig(
        required=[VerifierStep(name="t", cmd="true", timeout=5, cwd=".")],
        optional=[],
    )
    result = verify(cfg, workspace=tmp_path)
    assert result.required_passed is True
    assert result.optional_passed is True   # no optionals → vacuously true
    assert result.required_stderr_tail == ""


def test_required_red_returns_stderr_tail(tmp_path):
    cfg = VerificationConfig(
        required=[VerifierStep(
            name="fail",
            cmd="echo 'line1' 1>&2 && echo 'line2' 1>&2 && exit 1",
            timeout=5, cwd=".",
        )],
        optional=[],
    )
    result = verify(cfg, workspace=tmp_path)
    assert result.required_passed is False
    assert "line1" in result.required_stderr_tail
    assert "line2" in result.required_stderr_tail


def test_optional_red_does_not_block(tmp_path):
    cfg = VerificationConfig(
        required=[VerifierStep(name="r", cmd="true", timeout=5, cwd=".")],
        optional=[VerifierStep(name="o", cmd="exit 1", timeout=5, cwd=".")],
    )
    result = verify(cfg, workspace=tmp_path)
    assert result.required_passed is True
    assert result.optional_passed is False


def test_required_timeout(tmp_path):
    cfg = VerificationConfig(
        required=[VerifierStep(name="t", cmd="sleep 5", timeout=1, cwd=".")],
        optional=[],
    )
    result = verify(cfg, workspace=tmp_path)
    assert result.required_passed is False
    assert "timeout" in result.required_stderr_tail.lower()



# ---------------------------------------------------------------------------
# 2026-05-20 Fix C2 · pre-vs-post diff verifier
# ---------------------------------------------------------------------------

from unittest.mock import MagicMock, patch as _patch
from fixer.config_loader import VerificationConfig, VerifierStep
from fixer.verifier import (
    collect_baseline_failures,
    verify_with_baseline,
    _parse_pytest_failures,
)


def _cfg_one_step():
    return VerificationConfig(
        required=[VerifierStep(name="tests", cmd="pytest", timeout=60, cwd=".")],
        optional=[],
    )


def _mock_subprocess(returncode: int, stdout: str = "", stderr: str = ""):
    cp = MagicMock()
    cp.returncode = returncode
    cp.stdout = stdout
    cp.stderr = stderr
    return _patch("subprocess.run", return_value=cp)


def test_collect_baseline_failures_parses_pytest_output(tmp_path):
    sample = (
        "tests/test_a.py::test_one PASSED\n"
        "tests/test_a.py::test_two FAILED\n"
        "FAILED tests/test_a.py::test_two - assert\n"
        "FAILED tests/test_b.py::test_three - Error\n"
        "==== 2 failed, 1 passed ====\n"
    )
    with _mock_subprocess(1, stdout=sample):
        failures = collect_baseline_failures(_cfg_one_step(), tmp_path)
    assert failures == {"tests/test_a.py::test_two", "tests/test_b.py::test_three"}


def test_verify_with_baseline_green_post_green_passes(tmp_path):
    with _mock_subprocess(0, stdout=""):
        result = verify_with_baseline(_cfg_one_step(), tmp_path, baseline=set())
    assert result.required_passed is True
    assert result.new_failures == ()
    assert result.pre_existing_failures == ()


def test_verify_with_baseline_red_post_same_red_passes(tmp_path):
    """If patch does not introduce NEW failures, verifier passes even with baseline failures."""
    stdout = "FAILED tests/test_a.py::test_pre1\nFAILED tests/test_a.py::test_pre2\n"
    baseline = {"tests/test_a.py::test_pre1", "tests/test_a.py::test_pre2"}
    with _mock_subprocess(1, stdout=stdout):
        result = verify_with_baseline(_cfg_one_step(), tmp_path, baseline)
    assert result.required_passed is True
    assert result.new_failures == ()
    assert set(result.pre_existing_failures) == baseline


def test_verify_with_baseline_red_post_introduces_new_fail_red(tmp_path):
    """If patch introduces ANY new failure, verifier reports red and lists the new ones."""
    stdout = (
        "FAILED tests/test_a.py::test_pre1\n"
        "FAILED tests/test_a.py::test_pre2\n"
        "FAILED tests/test_a.py::test_new_one\n"
    )
    baseline = {"tests/test_a.py::test_pre1", "tests/test_a.py::test_pre2"}
    with _mock_subprocess(1, stdout=stdout):
        result = verify_with_baseline(_cfg_one_step(), tmp_path, baseline)
    assert result.required_passed is False
    assert result.new_failures == ("tests/test_a.py::test_new_one",)
    assert set(result.pre_existing_failures) == baseline


def test_parse_pytest_failures_handles_empty_stdout():
    assert _parse_pytest_failures("") == set()
    assert _parse_pytest_failures("nothing matching\nother lines\n") == set()


def test_parse_pytest_failures_also_matches_error_lines():
    """Collection / fixture errors print 'ERROR <id>' rather than 'FAILED <id>'."""
    stdout = (
        "FAILED tests/a.py::test_one - assert\n"
        "ERROR tests/b.py::test_two - fixture setup failed\n"
    )
    assert _parse_pytest_failures(stdout) == {
        "tests/a.py::test_one",
        "tests/b.py::test_two",
    }
