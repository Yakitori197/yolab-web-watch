from __future__ import annotations

from pathlib import Path

import pytest
from conftest import source_dict

from yolab_web_watch.config import (
    Config,
    ConfigError,
    config_warnings,
    load_config,
    parse_duration,
)


def write(tmp_path: Path, text: str) -> Path:
    path = tmp_path / "cfg.yaml"
    path.write_text(text, encoding="utf-8")
    return path


VALID = """
version: 1
sources:
  - name: shop
    url: https://shop.example/items
    interval: 30m
    items: "li"
    key: [sku]
    fields:
      sku: { selector: ".sku", label: 品號 }
"""


def test_loads_valid_config_with_chinese_labels(tmp_path: Path) -> None:
    loaded = load_config(write(tmp_path, VALID))
    source = loaded.config.sources[0]
    assert source.interval == 1800
    assert source.fields["sku"].label == "品號"
    assert loaded.db_path == tmp_path / ".yww" / "state.db"
    assert config_warnings(loaded) == []


@pytest.mark.parametrize(
    ("value", "seconds"),
    [(90, 90), ("90", 90), ("90s", 90), ("2m", 120), ("1h", 3600), ("1d", 86400)],
)
def test_parse_duration(value: object, seconds: int) -> None:
    assert parse_duration(value) == seconds


@pytest.mark.parametrize("value", [True, "1w", "abc", 1.5])
def test_parse_duration_rejects(value: object) -> None:
    with pytest.raises(ValueError, match="duration"):
        parse_duration(value)


@pytest.mark.parametrize(
    ("override", "message"),
    [
        ({"url": "ftp://x.example/"}, "only http"),
        ({"url": "https://user:pw@x.example/"}, "credentials"),
        ({"url": "https:///nohost"}, "no host"),
        ({"interval": 10}, "at least 60s"),
        ({"key": ["nope"]}, "undefined field"),
        ({"ignore_fields": ["sku"]}, "cannot be ignored"),
        ({"title_field": "zzz"}, "undefined field"),
        ({"name": "Bad Name"}, "a-z"),
        ({"encoding": "klingon"}, "unknown encoding"),
        ({"surprise": 1}, "Extra inputs"),
    ],
)
def test_source_validation_errors(override: dict[str, object], message: str) -> None:
    with pytest.raises(ValueError, match=message):
        Config.model_validate({"sources": [source_dict(**override)]})


def test_duplicate_source_names_rejected() -> None:
    with pytest.raises(ValueError, match="duplicate source"):
        Config.model_validate({"sources": [source_dict(), source_dict()]})


def test_secret_value_instead_of_env_name_is_rejected() -> None:
    with pytest.raises(ValueError, match="NAME of an environment variable"):
        Config.model_validate(
            {
                "sources": [source_dict()],
                "notify": {"discord": {"webhook_env": "https://discord.com/api/webhooks/1/x"}},
            }
        )


def test_user_agent_contact_must_not_be_email() -> None:
    with pytest.raises(ValueError, match="without user info"):
        Config.model_validate(
            {"sources": [source_dict()], "user_agent": {"contact_url": "mailto:me@example.com"}}
        )
    cfg = Config.model_validate({"sources": [source_dict()]})
    assert cfg.user_agent.header().startswith("yolab-web-watch/")
    assert "@" not in cfg.user_agent.header()


def test_load_errors_are_config_errors(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match="not found"):
        load_config(tmp_path / "missing.yaml")
    with pytest.raises(ConfigError, match="invalid YAML"):
        load_config(write(tmp_path, "a: [unclosed"))
    with pytest.raises(ConfigError, match="mapping"):
        load_config(write(tmp_path, "- just\n- a list\n"))
    with pytest.raises(ConfigError, match=r"sources.0.url"):
        load_config(write(tmp_path, VALID.replace("https://shop", "gopher://shop")))
    bad = tmp_path / "bad.yaml"
    bad.write_bytes("name: 測試".encode("cp950"))
    with pytest.raises(ConfigError, match="cannot read"):
        load_config(bad)


def test_warnings_and_lookups() -> None:
    cfg = Config.model_validate(
        {
            "defaults": {"respect_robots": False},
            "network": {"allow_loopback": True},
            "hosts": {"Shop.Example": {"rate_per_s": 0.1}},
            "sources": [source_dict(respect_robots=False, max_pages=3)],
        }
    )
    from yolab_web_watch.config import LoadedConfig

    warnings = config_warnings(LoadedConfig(config=cfg, path=Path("x.yaml")))
    assert len(warnings) == 3
    source = cfg.sources[0]
    assert cfg.respects_robots(source) is False
    assert cfg.max_pages(source) == 3
    assert cfg.limits_for("other.example").rate_per_s == 0.5
    with pytest.raises(ConfigError):
        cfg.source("missing")
