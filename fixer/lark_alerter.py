"""Best-effort Feishu/Lark alerting via the public ``lark-cli`` tool.

Optional: both functions swallow every error and return a bool, so a missing
``lark-cli`` or an unset target never breaks the orchestrator. The single-target
``push`` sends to the chat id in ``FIXER_ALERT_CHAT_ID`` (no-op if unset);
``push_to_group`` takes an explicit chat id.
"""
from __future__ import annotations

import logging
import os
import subprocess

log = logging.getLogger(__name__)


def push(message: str, *, chat_id: str | None = None) -> bool:
    """Best-effort: returns True on success, False on swallowed error / no target."""
    target = chat_id or os.environ.get("FIXER_ALERT_CHAT_ID", "").strip()
    if not target:
        log.info("lark_alerter.push: no FIXER_ALERT_CHAT_ID configured; skipping")
        return False
    try:
        env = {**os.environ, "NO_PROXY": "*", "http_proxy": "", "https_proxy": ""}
        cp = subprocess.run(
            [
                "lark-cli", "im", "+messages-send",
                "--as", "bot", "--chat-id", target, "--markdown", message,
            ],
            capture_output=True, text=True, env=env, timeout=15,
        )
        if cp.returncode != 0:
            log.error("lark-cli send exit %d: %s", cp.returncode, cp.stderr[-300:])
            return False
        return True
    except Exception as e:
        log.exception("lark push failed: %s", e)
        return False


def push_to_group(
    message: str,
    *,
    chat_id: str,
    mention_open_id: str | None = None,
) -> bool:
    """Best-effort: send a markdown message to a group chat via lark-cli.

    When mention_open_id is non-empty, an `<at user_id="...">` block is prepended
    so the message @-mentions that user. Returns True on success, False on any
    swallowed error (never raises).
    """
    body = f'<at user_id="{mention_open_id}"></at> {message}' if mention_open_id else message
    try:
        env = {**os.environ, "NO_PROXY": "*", "http_proxy": "", "https_proxy": ""}
        cp = subprocess.run(
            [
                "lark-cli", "im", "+messages-send",
                "--as", "bot",
                "--chat-id", chat_id,
                "--markdown", body,
            ],
            capture_output=True, text=True, env=env, timeout=15,
        )
        if cp.returncode != 0:
            log.error("lark-cli group send exit %d: %s", cp.returncode, cp.stderr[-300:])
            return False
        return True
    except Exception as e:
        log.exception("push_to_group failed: %s", e)
        return False
