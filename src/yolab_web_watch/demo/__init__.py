"""Offline end-to-end demo: price/stock changes → diff → notification preview."""

from __future__ import annotations

import asyncio
import shutil
from importlib import resources
from pathlib import Path
from typing import TextIO

from yolab_web_watch.cli import print_run
from yolab_web_watch.config import LoadedConfig, load_config
from yolab_web_watch.demo.server import DemoServer
from yolab_web_watch.fetch.http import FetchError
from yolab_web_watch.runner import build_fetcher, run
from yolab_web_watch.store import Store

SITE = resources.files("yolab_web_watch.demo") / "site"


def _copy_stage(stage: str, live: Path) -> None:
    if live.exists():
        shutil.rmtree(live)
    live.mkdir(parents=True)
    for item in (SITE / stage).iterdir():
        (live / item.name).write_bytes(item.read_bytes())


def run_demo(workdir: Path, out: TextIO) -> int:
    workdir.mkdir(parents=True, exist_ok=True)
    live = workdir / "site"
    for stale in ("state.db", "state.db-journal"):
        (workdir / stale).unlink(missing_ok=True)
    _copy_stage("v1", live)

    with DemoServer(live) as server:
        template = (resources.files("yolab_web_watch.demo") / "demo.yaml").read_text("utf-8")
        config_path = workdir / "demo.yaml"
        config_path.write_text(template.replace("{base_url}", server.base_url), encoding="utf-8")
        loaded = load_config(config_path)
        out.write(f"離線示範：本機示範網站 {server.base_url}（資料皆為虛構）\n")
        out.write(f"設定檔：{config_path}\n")

        def step(title: str) -> None:
            out.write(f"\n══ {title} ══\n")

        failed = False
        with Store(loaded.db_path) as store:
            step("步驟 1/4　第一次執行：建立基準快照")
            outcomes = run(loaded, store, force=True)
            print_run(outcomes, loaded, False, out)
            failed |= any(o.failed for o in outcomes)

            _copy_stage("v2", live)
            step("步驟 2/4　網站更新了價格、庫存與商品：再執行一次")
            outcomes = run(loaded, store, force=True)
            print_run(outcomes, loaded, False, out)
            failed |= any(o.failed for o in outcomes)

            step("步驟 3/4　網站沒有變動：條件式請求取得 304，沿用快取")
            outcomes = run(loaded, store, force=True)
            print_run(outcomes, loaded, False, out)
            failed |= any(o.failed for o in outcomes)

            step("步驟 4/4　robots.txt 禁止 /admin：不會送出請求")
            refused = asyncio.run(_try_admin(loaded, store, server.base_url))
            out.write(refused + "\n")
            if "/admin" in " ".join(r for r in server.requests if "robots" not in r):
                out.write("錯誤：/admin 被請求了\n")
                failed = True

        out.write(
            "\n接下來可以試試：\n"
            f"  yolab-web-watch -c {config_path} history --source demo-shop\n"
            f"  yolab-web-watch -c {config_path} diff --source demo-shop\n"
            "（示範網站會在示範結束時關閉；history、diff、export 仍可使用。）\n"
        )
    return 1 if failed else 0


async def _try_admin(loaded: LoadedConfig, store: Store, base_url: str) -> str:
    async with build_fetcher(loaded.config, store) as fetcher:
        try:
            await fetcher.fetch(base_url + "/admin.html")
        except FetchError as exc:
            return f"已拒絕：{exc}"
    return "錯誤：/admin.html 被擷取了"
