from __future__ import annotations

import io
from pathlib import Path

import pytest

from yolab_web_watch import cli, zh
from yolab_web_watch.config import ConfigError, load_config


def test_width_and_padding() -> None:
    assert zh.width("abc") == 3
    assert zh.width("來源") == 4
    assert zh.ljust("狀態", 6) == "狀態  "


@pytest.mark.parametrize(
    ("seconds", "text"), [(86400, "1 天"), (7200, "2 小時"), (90, "90 秒"), (1800, "30 分鐘")]
)
def test_duration(seconds: int, text: str) -> None:
    assert zh.duration(seconds) == text


def test_pydantic_messages_are_translated(tmp_path: Path) -> None:
    cfg = tmp_path / "c.yaml"
    cfg.write_text(
        "defaults: { retries: 99, timeout_s: abc }\n"
        "hosts: { a.example: { rate_per_s: 50 } }\n"
        "version: 2\n"
        "oops: 1\n"
        "sources: []\n",
        encoding="utf-8",
    )
    with pytest.raises(ConfigError) as info:
        load_config(cfg)
    text = str(info.value)
    for expected in (
        "defaults.retries：必須小於或等於 10",
        "defaults.timeout_s：必須是數字",
        "rate_per_s：必須小於或等於 5",
        "version：只能是 1",
        "oops：不認得的設定項目",
        "sources：至少需要 1 項",
    ):
        assert expected in text


def test_unknown_pydantic_type_falls_back() -> None:
    assert zh.pydantic_message({"type": "something_new", "msg": "raw"}) == "raw"
    assert zh.pydantic_message({"type": "greater_than", "msg": "x"}) == "必須大於 {gt}"


def test_help_and_argparse_errors_are_chinese(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit):
        cli.main(["--help"], out=io.StringIO())
    help_text = capsys.readouterr().out
    assert help_text.startswith("用法：yolab-web-watch")
    assert "守規矩的網頁資料擷取" in help_text and "顯示說明後結束" in help_text
    with pytest.raises(SystemExit):
        cli.main(["diff"], out=io.StringIO())
    assert "缺少必要參數：--source" in capsys.readouterr().err
    with pytest.raises(SystemExit):
        cli.main(["export", "--source", "x", "--format", "xml"], out=io.StringIO())
    assert "無效的選項 'xml'" in capsys.readouterr().err
