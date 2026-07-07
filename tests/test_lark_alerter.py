from unittest.mock import MagicMock, patch

from fixer.lark_alerter import push, push_to_group


def test_push_success() -> None:
    cp = MagicMock(returncode=0, stdout="", stderr="")
    with patch("subprocess.run", return_value=cp):
        assert push("hello", chat_id="oc_x") is True


def test_push_failure_swallowed() -> None:
    cp = MagicMock(returncode=1, stdout="", stderr="bad")
    with patch("subprocess.run", return_value=cp):
        assert push("hello", chat_id="oc_x") is False


# ---------------------------------------------------------------------------
# push_to_group (2026-06-02): send markdown to a group chat via lark-cli,
# optionally prefixing an <at> mention. Best-effort.
# ---------------------------------------------------------------------------

def test_push_to_group_builds_correct_lark_cli_command() -> None:
    cp = MagicMock(returncode=0, stdout="", stderr="")
    with patch("subprocess.run", return_value=cp) as run:
        ok = push_to_group("hello body", chat_id="oc_abc")
    assert ok is True
    argv = run.call_args.args[0]
    assert argv[0] == "lark-cli"
    assert "im" in argv
    assert "+messages-send" in argv
    # chat-id flag + value
    assert "--chat-id" in argv
    assert argv[argv.index("--chat-id") + 1] == "oc_abc"
    # markdown flag + value (the message)
    assert "--markdown" in argv
    assert argv[argv.index("--markdown") + 1] == "hello body"
    # sent as bot
    assert "--as" in argv
    assert argv[argv.index("--as") + 1] == "bot"


def test_push_to_group_prepends_at_mention() -> None:
    cp = MagicMock(returncode=0, stdout="", stderr="")
    with patch("subprocess.run", return_value=cp) as run:
        push_to_group("body", chat_id="oc_abc", mention_open_id="ou_self")
    argv = run.call_args.args[0]
    md = argv[argv.index("--markdown") + 1]
    assert '<at user_id="ou_self"></at>' in md
    assert "body" in md
    # mention comes first
    assert md.index('<at user_id="ou_self"></at>') < md.index("body")


def test_push_to_group_no_mention_has_no_at_tag() -> None:
    cp = MagicMock(returncode=0, stdout="", stderr="")
    with patch("subprocess.run", return_value=cp) as run:
        push_to_group("body", chat_id="oc_abc", mention_open_id=None)
    md = run.call_args.args[0][run.call_args.args[0].index("--markdown") + 1]
    assert "<at" not in md


def test_push_to_group_failure_swallowed() -> None:
    cp = MagicMock(returncode=1, stdout="", stderr="boom")
    with patch("subprocess.run", return_value=cp):
        assert push_to_group("body", chat_id="oc_abc") is False


def test_push_to_group_exception_swallowed() -> None:
    with patch("subprocess.run", side_effect=OSError("no binary")):
        assert push_to_group("body", chat_id="oc_abc") is False
