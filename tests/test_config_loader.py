from pathlib import Path

import pytest

from fixer.config_loader import ConfigError, ProjectConfig, load

FIXTURES = Path(__file__).parent / "fixtures" / "project_configs"


def test_load_legacy_config():
    cfg = load(FIXTURES / "legacy.yaml")
    assert isinstance(cfg, ProjectConfig)
    assert cfg.name == "legacy"
    assert cfg.repo.repo_path == "acme/legacy"
    assert cfg.repo.main_branch == "main"
    assert cfg.fix_contract.draft_threshold == 0.7
    assert cfg.fix_contract.max_per_batch == 3
    assert len(cfg.verification.required) == 1
    assert cfg.verification.required[0].cmd.startswith("pytest")
    assert cfg.verification.optional == []
    assert len(cfg.context_hints) >= 1


def test_load_minimal_config():
    cfg = load(FIXTURES / "minimal.yaml")
    assert cfg.name == "minimal"
    assert cfg.fix_contract.draft_threshold == 0.5


def test_missing_top_level_key_raises(tmp_path):
    p = tmp_path / "bad.yaml"
    p.write_text("name: x\n")  # everything else missing
    with pytest.raises(ConfigError, match="missing top-level keys"):
        load(p)


def test_malformed_yaml_raises(tmp_path):
    p = tmp_path / "bad.yaml"
    p.write_text("name: x\n  bad-indent: y\n")  # broken
    with pytest.raises(ConfigError):
        load(p)


def test_optional_section_defaults_to_empty(tmp_path):
    p = tmp_path / "noopt.yaml"
    p.write_text((FIXTURES / "minimal.yaml").read_text())
    cfg = load(p)
    assert cfg.verification.optional == []


def test_self_correct_retries_defaults_zero():
    """Feature is off by default — production behavior unchanged unless opted in."""
    cfg = load(FIXTURES / "legacy.yaml")
    assert cfg.fix_contract.self_correct_retries == 0


def test_self_correct_retries_read_from_yaml(tmp_path):
    import yaml
    raw = yaml.safe_load((FIXTURES / "legacy.yaml").read_text())
    raw["fix_contract"]["self_correct_retries"] = 2
    p = tmp_path / "sc.yaml"
    p.write_text(yaml.safe_dump(raw, allow_unicode=True))
    cfg = load(p)
    assert cfg.fix_contract.self_correct_retries == 2


# ---------------------------------------------------------------------------
# feishu_notify (2026-06-02): optional notification config; absent → None
# (backward compatible).
# ---------------------------------------------------------------------------

def test_feishu_notify_absent_defaults_none():
    cfg = load(FIXTURES / "legacy.yaml")
    assert cfg.feishu_notify is None


def test_feishu_notify_read_from_yaml(tmp_path):
    import yaml
    raw = yaml.safe_load((FIXTURES / "legacy.yaml").read_text())
    raw["feishu_notify"] = {
        "mr_opened": {
            "chat_id": "oc_xyz",
            "mention_open_id_env": "LARK_SELF_OPEN_ID",
        }
    }
    p = tmp_path / "fn.yaml"
    p.write_text(yaml.safe_dump(raw, allow_unicode=True))
    cfg = load(p)
    assert cfg.feishu_notify is not None
    assert cfg.feishu_notify.mr_opened is not None
    assert cfg.feishu_notify.mr_opened.chat_id == "oc_xyz"
    assert cfg.feishu_notify.mr_opened.mention_open_id_env == "LARK_SELF_OPEN_ID"
