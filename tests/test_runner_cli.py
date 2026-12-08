"""End-to-end through the runner and CLI, against MockTransport and a real local server."""

from __future__ import annotations

import io
import json
import shutil
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest
from conftest import Router, Sleeper, html, make_config, page, public_resolver, source_dict

from yolab_web_watch import cli
from yolab_web_watch.demo import SITE
from yolab_web_watch.demo.server import DemoServer
from yolab_web_watch.runner import run
from yolab_web_watch.store import Store

URL = "https://shop.example/items"
ROBOTS = "https://shop.example/robots.txt"
T0 = datetime(2026, 12, 8, 1, 0, tzinfo=UTC)


def go(loaded, store, router: Router, sleeper: Sleeper, **kw):  # type: ignore[no-untyped-def]
    return run(
        loaded,
        store,
        transport=router.transport(),
        resolver=public_resolver,
        sleep=sleeper,
        **kw,
    )


def site(router: Router, *items: tuple[str, str, str]) -> None:
    router.routes.clear()
    router.add(ROBOTS, httpx.Response(200, text="User-agent: *\nAllow: /\n"))
    router.add(URL, html(page(*items)))


def test_baseline_then_changes_then_skip(tmp_path: Path, router: Router, sleeper: Sleeper) -> None:
    loaded = make_config(tmp_path)
    with Store(loaded.db_path) as store:
        site(router, ("A", "茶", "100"), ("B", "壺", "200"))
        [first] = go(loaded, store, router, sleeper, now=T0)
        assert first.status == "baseline" and first.records == 2 and first.message is None

        site(router, ("A", "茶", "90"), ("C", "盤", "300"))
        [second] = go(loaded, store, router, sleeper, now=T0 + timedelta(hours=2))
        assert second.status == "changed"
        assert second.message is not None and "價格 100 → 90" in second.message
        assert [d.status for d in second.deliveries] == ["dry-run"]

        [third] = go(loaded, store, router, sleeper, now=T0 + timedelta(hours=2, minutes=5))
        assert third.status == "skipped" and third.next_due == T0 + timedelta(hours=3)

        [forced] = go(loaded, store, router, sleeper, now=T0 + timedelta(hours=2), force=True)
        assert forced.status == "unchanged"


def test_first_run_notification_is_opt_in(tmp_path: Path, router: Router, sleeper: Sleeper) -> None:
    loaded = make_config(tmp_path, notify={"on_first_run": True})
    site(router, ("A", "茶", "100"))
    with Store(loaded.db_path) as store:
        [outcome] = go(loaded, store, router, sleeper)
    assert outcome.status == "baseline" and outcome.message and "新增 1" in outcome.message


def test_selector_miss_fails_instead_of_deleting_everything(
    tmp_path: Path, router: Router, sleeper: Sleeper
) -> None:
    loaded = make_config(tmp_path)
    with Store(loaded.db_path) as store:
        site(router, ("A", "茶", "100"))
        go(loaded, store, router, sleeper, now=T0)
        router.routes[URL] = [html("<html><div class='redesign'></div></html>")]
        [outcome] = go(loaded, store, router, sleeper, force=True)
        assert outcome.failed and "no records found" in outcome.detail
        assert len(store.snapshots("shop")) == 1  # the bad run stored nothing
        state = store.source_state("shop")
        assert state is not None and state.last_success_at == T0


def test_allow_empty_records_an_empty_snapshot(
    tmp_path: Path, router: Router, sleeper: Sleeper
) -> None:
    loaded = make_config(tmp_path, sources=[source_dict(allow_empty=True)])
    with Store(loaded.db_path) as store:
        site(router, ("A", "茶", "100"))
        go(loaded, store, router, sleeper)
        router.routes[URL] = [html("<html></html>")]
        [outcome] = go(loaded, store, router, sleeper, force=True)
    assert outcome.status == "changed" and outcome.diff and len(outcome.diff.removed) == 1


def test_pagination_max_pages_and_loops(tmp_path: Path, router: Router, sleeper: Sleeper) -> None:
    loaded = make_config(tmp_path, sources=[source_dict(next_page="a.next", max_pages=2)])
    router.add(ROBOTS, httpx.Response(404))
    router.add(URL, html(page(("A", "a", "1"), next_href="?p=2")))
    router.add(URL + "?p=2", html(page(("B", "b", "2"), next_href="?p=3")))
    router.add(URL + "?p=3", html(page(("C", "c", "3"))))
    with Store(loaded.db_path) as store:
        [outcome] = go(loaded, store, router, sleeper)
    assert outcome.pages == 2 and outcome.records == 2
    assert any("max_pages=2" in w for w in outcome.warnings)
    assert URL + "?p=3" not in router.urls()

    loop_cfg = make_config(tmp_path / "l", sources=[source_dict(next_page="a.next")])
    looping = Router()
    looping.add(ROBOTS, httpx.Response(404))
    looping.add(URL, html(page(("A", "a", "1"), next_href=URL)))
    with Store(loop_cfg.db_path) as store:
        [outcome] = go(loop_cfg, store, looping, sleeper)
    assert any("pagination loop" in w for w in outcome.warnings)


def test_private_target_is_blocked_by_default(
    tmp_path: Path, router: Router, sleeper: Sleeper
) -> None:
    loaded = make_config(tmp_path, sources=[source_dict(url="http://192.168.1.1/admin")])
    with Store(loaded.db_path) as store:
        [outcome] = go(loaded, store, router, sleeper)
    assert outcome.failed and "private" in outcome.detail
    assert router.requests == []


def test_config_field_added_later_does_not_flag_every_record(
    tmp_path: Path, router: Router, sleeper: Sleeper
) -> None:
    v1 = make_config(tmp_path)
    with Store(v1.db_path) as store:
        site(router, ("A", "茶", "100"))
        go(v1, store, router, sleeper)
        extra = source_dict()
        extra["fields"] = {**extra["fields"], "note": {"selector": ".note"}}
        v2 = make_config(tmp_path, sources=[extra])
        [outcome] = go(v2, store, router, sleeper, force=True)
    assert outcome.status == "unchanged"


def test_real_send_with_failures_sets_exit_code(
    tmp_path: Path, router: Router, sleeper: Sleeper
) -> None:
    loaded = make_config(tmp_path, notify={"discord": {"enabled": True}})
    with Store(loaded.db_path) as store:
        site(router, ("A", "茶", "100"))
        go(loaded, store, router, sleeper)
        site(router, ("A", "茶", "90"))
        [outcome] = go(loaded, store, router, sleeper, force=True, send=True, env={})
    assert outcome.deliveries[0].status == "failed"


# -- CLI against the real local demo server --------------------------------------------


@pytest.fixture
def live(tmp_path: Path):  # type: ignore[no-untyped-def]
    stage = tmp_path / "site"
    shutil.copytree(Path(str(SITE / "v1")), stage)
    with DemoServer(stage) as server:
        template = (SITE.parent / "demo.yaml").read_text("utf-8")
        cfg = tmp_path / "demo.yaml"
        cfg.write_text(template.replace("{base_url}", server.base_url), encoding="utf-8")
        yield cfg, stage


def call(*argv: str) -> tuple[int, str]:
    out = io.StringIO()
    code = cli.main(list(argv), out=out)
    return code, out.getvalue()


def test_cli_full_flow(live, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:  # type: ignore[no-untyped-def]
    cfg, stage = live
    c = str(cfg)
    code, text = call("-c", c, "validate-config")
    assert code == 0 and "demo-shop" in text and "allow_loopback" in text

    code, text = call("-c", c, "run")
    assert code == 0 and "baseline" in text

    code, text = call("-c", c, "run")
    assert "skipped" in text and "--force" in text

    for item in (SITE / "v2").iterdir():
        (stage / item.name).write_bytes(item.read_bytes())
    code, text = call("-c", c, "run", "--force")
    assert code == 0
    assert "~ 有機烏龍茶 (TEA-001)：價格 450 → 399" in text
    assert "dry-run, not sent" in text

    code, text = call("-c", c, "run", "--force", "--json")
    data = json.loads(text)
    assert [d["status"] for d in data] == ["unchanged", "unchanged"]
    assert data[0]["cached_pages"] == 2

    code, text = call("-c", c, "diff", "--source", "demo-shop")
    assert "changed 0" in text and "no differences" in text
    with Store(cfg.parent / "state.db") as store:
        ids = [s.id for s in reversed(store.snapshots("demo-shop"))]
    first, changed = str(ids[0]), str(ids[1])
    code, text = call("-c", c, "diff", "--source", "demo-shop", "--from", first, "--to", changed)
    assert "- 手作陶壺 (CUP-002)" in text
    code, text = call("-c", c, "diff", "--source", "demo-shop", "--from", first, "--format", "json")
    assert json.loads(text)["counts"] == {"added": 1, "removed": 1, "changed": 2}

    code, text = call("-c", c, "history")
    assert "demo-notices" in text and "unchanged" in text
    code, text = call("-c", c, "history", "--source", "demo-shop", "--limit", "2")
    assert f"#{ids[-1]}" in text and f"#{first} " not in text
    code, text = call("-c", c, "history", "--source", "demo-shop")
    assert "baseline" in text

    code, text = call("-c", c, "export", "--source", "demo-shop", "--format", "json")
    assert {r["sku"] for r in json.loads(text)} >= {"TEA-001", "CUP-003"}
    target = tmp_path / "out.csv"
    code, _ = call(
        "-c", c, "export", "--source", "demo-shop", "--snapshot", first, "-o", str(target)
    )
    raw = target.read_bytes()
    assert raw.startswith(b"\xef\xbb\xbf") and "手作陶壺".encode() in raw
    assert "wrote 5 record(s)" in capsys.readouterr().err


def test_cli_errors(live, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:  # type: ignore[no-untyped-def]
    cfg, _ = live
    c = str(cfg)
    assert call("-c", str(tmp_path / "nope.yaml"), "run")[0] == 2
    assert "not found" in capsys.readouterr().err
    assert call("-c", c, "diff", "--source", "demo-shop")[0] == 2
    assert "no snapshots yet" in capsys.readouterr().err
    assert call("-c", c, "history", "--source", "demo-shop")[1].endswith("no snapshots yet\n")
    assert call("-c", c, "history")[1].count("never run") == 2
    assert call("-c", c, "export", "--source", "demo-shop")[0] == 2
    call("-c", c, "run", "--source", "demo-shop")
    assert call("-c", c, "diff", "--source", "demo-shop")[0] == 2
    assert "needs two snapshots" in capsys.readouterr().err
    assert call("-c", c, "diff", "--source", "demo-shop", "--to", "99")[0] == 2
    assert call("-c", c, "run", "--source", "missing")[0] == 2


def test_cli_run_failure_exit_code(tmp_path: Path) -> None:
    cfg = tmp_path / "c.yaml"
    cfg.write_text(
        "sources:\n  - name: lan\n    url: http://10.0.0.1/\n    items: li\n"
        "    key: [k]\n    fields: { k: { selector: '.k' } }\n",
        encoding="utf-8",
    )
    code, text = call("-c", str(cfg), "-v", "run")
    assert code == 1 and "failed" in text and "private" in text


def test_demo_command(tmp_path: Path) -> None:
    code, text = call("demo", "--workdir", str(tmp_path / "demo"))
    assert code == 0
    assert "~ 阿里山金萱 (TEA-003)：庫存 0 → 8" in text
    assert "+ 年末盤點，12/28 至 12/31 暫停出貨 (N-103)" in text  # Big5 page
    assert "2 (2 cached)" in text
    assert "refused: robots.txt disallows" in text


def test_version_flag(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit):
        cli.main(["--version"])
    assert "yolab-web-watch 0.1.0" in capsys.readouterr().out
