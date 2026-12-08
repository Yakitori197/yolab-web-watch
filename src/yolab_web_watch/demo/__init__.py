"""Offline end-to-end demo: price/stock changes → diff → notification preview."""

from __future__ import annotations

import asyncio
import shutil
from importlib import resources
from pathlib import Path
from typing import TextIO

from yolab_web_watch.cli import print_run
from yolab_web_watch.config import load_config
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
        out.write(f"Offline demo: local site at {server.base_url} (fictional data)\n")
        out.write(f"config: {config_path}\n")

        def step(title: str) -> None:
            out.write(f"\n=== {title} ===\n")

        failed = False
        with Store(loaded.db_path) as store:
            step("1/4 first run: save a baseline snapshot")
            outcomes = run(loaded, store, force=True)
            print_run(outcomes, loaded, False, out)
            failed |= any(o.failed for o in outcomes)

            _copy_stage("v2", live)
            step("2/4 the site changed (price, stock, items): run again")
            outcomes = run(loaded, store, force=True)
            print_run(outcomes, loaded, False, out)
            failed |= any(o.failed for o in outcomes)

            step("3/4 nothing changed: conditional requests return 304")
            outcomes = run(loaded, store, force=True)
            print_run(outcomes, loaded, False, out)
            failed |= any(o.failed for o in outcomes)

            step("4/4 robots.txt: /admin is disallowed and is not requested")
            refused = asyncio.run(_try_admin(loaded, store, server.base_url))
            out.write(refused + "\n")
            if "/admin" in " ".join(r for r in server.requests if "robots" not in r):
                out.write("ERROR: /admin was requested\n")
                failed = True

        out.write(
            "\nNext: try `yolab-web-watch -c "
            f"{config_path} history --source demo-shop` or `diff --source demo-shop`.\n"
            "(The local server stops when the demo ends; history/diff/export still work.)\n"
        )
    return 1 if failed else 0


async def _try_admin(loaded: object, store: Store, base_url: str) -> str:
    from yolab_web_watch.config import LoadedConfig

    assert isinstance(loaded, LoadedConfig)
    async with build_fetcher(loaded.config, store) as fetcher:
        try:
            await fetcher.fetch(base_url + "/admin.html")
        except FetchError as exc:
            return f"refused: {exc}"
    return "ERROR: /admin.html was fetched"
