from fixer.body_parser import AmbiguousIssue, ParsedIssue, parse

# Real shape from issue #9 (no ## Expected section yet — fallback path)
ISSUE_9_BODY = """## Symptom
识别了SSO认证需求，但工具调用序列全空。应尝试调用数据库查询工具...

## Trace
- trace_id: 27bc3443dfff8cfd93f6b35c7802df5f
- turn_span: 60f981dc1537d4f5
- chat: oc_example
- msg: om_example
- branch: deep
- is_alert: False
- score: 52
- tags: missing_tool_call,responsibility_dodge

## Tool calls (in order)
- Skill:
- Bash:
"""

# Hypothetical future issue body that HAS ## Expected
ISSUE_FUTURE_BODY = """## Symptom
foo

## Expected
bot should call push_auth_request.sh instead of inlining the URL.

## Trace
- trace_id: aaaa1111bbbb2222cccc3333dddd4444
- branch: deep
- tags: missing_tool_call
"""


def _contract():
    from fixer.config_loader import IssueContract
    return IssueContract(
        expected_section="## Expected",
        symptom_section="## Symptom",
        trace_section="## Trace",
        trace_id_regex=r"trace_id:\s*([a-f0-9]{32})",
    )


def test_parse_fallback_no_expected():
    parsed = parse(ISSUE_9_BODY, _contract())
    assert isinstance(parsed, ParsedIssue)
    assert parsed.expected is None
    assert parsed.symptom.startswith("识别了SSO")
    assert parsed.trace_id == "27bc3443dfff8cfd93f6b35c7802df5f"
    assert "missing_tool_call" in parsed.tags
    assert "responsibility_dodge" in parsed.tags
    assert parsed.branch == "deep"


def test_parse_with_expected():
    parsed = parse(ISSUE_FUTURE_BODY, _contract())
    assert isinstance(parsed, ParsedIssue)
    assert parsed.expected and "push_auth_request" in parsed.expected
    assert parsed.trace_id == "aaaa1111bbbb2222cccc3333dddd4444"


def test_parse_missing_trace_id_returns_ambiguous():
    body = "## Symptom\nfoo\n\n## Trace\n- no trace id here\n"
    result = parse(body, _contract())
    assert isinstance(result, AmbiguousIssue)
    assert "trace_id" in result.reason


# --- Signal-layer issues (no ## Trace block; metrics/log-based, not trace-based) ---

SIGNAL_BODY = """> Auto-filed by signal layer · source=`error_log_scan` · severity=**warning** · code-bug hint=0.55

## Symptom
Error 日志簇(出现 521 次)经 LLM 判定为 **log_hygiene**:GORM 'record not found' on a tenant_id lookup is an expected miss.

建议:Downgrade to Debug/Info and handle expected cache misses explicitly in the access_rules lookup.

样例:`APP LOG SELECT * FROM access_rules WHERE ... Error: record not found Cost:1.17ms`

- **Service**: `myservice`
- **Suspected area**: dao/access_rules GetAccessRules lookup

## Evidence
- **category**: log_hygiene
- **occurrences**: 521
- **recommendation**: Downgrade to Debug/Info and handle gorm.ErrRecordNotFound explicitly.

## Expected
Human review (needs-review): confirm this is a real code-level issue.
"""


def test_signal_issue_without_trace_block_is_tolerated():
    # signal issues are aggregate (metric/log) — they have no single trace_id by design.
    # body_parser must NOT bail to AmbiguousIssue; orchestrator handles empty trace_id
    # by skipping trace_resolver.
    parsed = parse(SIGNAL_BODY, _contract())
    assert isinstance(parsed, ParsedIssue)
    assert parsed.trace_id == ""                # sentinel: "no trace, this is a signal"
    assert parsed.branch == "unknown"


def test_non_signal_issue_without_trace_still_ambiguous():
    # don't break existing strictness for non-signal issues — they MUST have trace_id.
    body = "## Symptom\nplain bug report\n"
    result = parse(body, _contract())
    assert isinstance(result, AmbiguousIssue)
