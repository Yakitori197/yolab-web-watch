"""命令列介面：run、diff、history、export、validate-config、demo。

介面文字一律使用繁體中文；指令名稱、選項旗標與 `--json` 輸出的鍵名維持英文，
方便腳本與排程器穩定呼叫。
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
from collections.abc import Callable, Sequence
from datetime import datetime
from pathlib import Path
from typing import Any, TextIO
from urllib.parse import urlsplit

from yolab_web_watch import __version__, zh
from yolab_web_watch.config import ConfigError, LoadedConfig, config_warnings, load_config
from yolab_web_watch.diff import DiffResult, compare
from yolab_web_watch.export import to_csv, to_json
from yolab_web_watch.notify import change_lines
from yolab_web_watch.redact import RedactingFilter
from yolab_web_watch.runner import SourceOutcome, run
from yolab_web_watch.store import Snapshot, Store

EXIT_OK = 0
EXIT_FAILED = 1
EXIT_USAGE = 2

DEFAULT_CONFIG = "yww.yaml"


def _local(dt: datetime | None) -> str:
    if dt is None:
        return "-"
    return dt.astimezone().strftime("%Y-%m-%d %H:%M:%S")


def _table(rows: list[list[str]], out: TextIO) -> None:
    widths = [max(zh.width(r[i]) for r in rows) for i in range(len(rows[0]))]
    for row in rows:
        cells = [zh.ljust(c, w) for c, w in zip(row, widths, strict=True)]
        out.write("  ".join(cells).rstrip() + "\n")


class _Formatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        level = zh.LEVEL.get(record.levelname, record.levelname)
        return f"[{level}] {record.getMessage()}"


def setup_logging(verbosity: int) -> None:
    level = {0: logging.WARNING, 1: logging.INFO}.get(verbosity, logging.DEBUG)
    handler = logging.StreamHandler(sys.stderr)
    handler.addFilter(RedactingFilter())
    handler.setFormatter(_Formatter())
    root = logging.getLogger()
    root.handlers[:] = [handler]
    root.setLevel(level)
    if verbosity < 2:
        # httpx 會把每個請求記在 INFO；只在 -vv 時顯示。
        logging.getLogger("httpx").setLevel(logging.WARNING)


# -- run -----------------------------------------------------------------------------


def _counts(o: SourceOutcome) -> tuple[str, str, str]:
    if o.diff is None or o.status == "baseline":
        return "-", "-", "-"
    return str(len(o.diff.added)), str(len(o.diff.removed)), str(len(o.diff.changed))


def _note(o: SourceOutcome) -> str:
    if o.status == "skipped":
        return f"下次執行：{_local(o.next_due)}（加上 --force 可立即執行）"
    if o.status == "failed":
        return o.detail
    if o.status == "baseline":
        return "已建立第一份快照，下次執行起回報變動"
    return f"{len(o.warnings)} 則警告" if o.warnings else ""


def print_run(outcomes: list[SourceOutcome], loaded: LoadedConfig, send: bool, out: TextIO) -> None:
    out.write(
        f"yolab-web-watch {__version__}｜設定檔 {loaded.path.name}｜資料庫 {loaded.db_path}\n\n"
    )
    rows = [["來源", "狀態", "頁數", "筆數", "新增", "刪除", "變動", "說明"]]
    for o in outcomes:
        idle = o.status in ("skipped", "failed")
        pages = "-" if idle else str(o.pages)
        if o.cached_pages:
            pages += f"（{o.cached_pages} 頁沿用快取）"
        records = "-" if idle else str(o.records)
        rows.append(
            [o.name, zh.STATUS.get(o.status, o.status), pages, records, *_counts(o), _note(o)]
        )
    _table(rows, out)

    for o in outcomes:
        if o.warnings:
            out.write(f"\n{o.name} 的警告：\n")
            for w in o.warnings:
                out.write(f"  ! {w}\n")
    for o in outcomes:
        if not o.message:
            continue
        if send:
            sent = "、".join(
                f"{zh.CHANNEL.get(d.channel, d.channel)}："
                + zh.DELIVERY.get(d.status, d.status)
                + (f"（{d.detail}）" if d.detail else "")
                for d in o.deliveries
            )
            out.write(f"\n{o.name} 的通知 → {sent}\n")
        else:
            out.write(f"\n──── 通知預覽：{o.name}（未送出；加上 --send 才會送出）────\n")
            out.write(o.message + "\n")
            out.write("──── 預覽結束 ────\n")


def _outcome_json(o: SourceOutcome) -> dict[str, object]:
    return {
        "source": o.name,
        "status": o.status,
        "detail": o.detail,
        "pages": o.pages,
        "cached_pages": o.cached_pages,
        "records": o.records,
        "snapshot_id": o.snapshot_id,
        "diff": o.diff.to_dict() if o.diff is not None else None,
        "warnings": o.warnings,
        "next_due": o.next_due.isoformat() if o.next_due else None,
        "notification": o.message,
        "deliveries": [
            {"channel": d.channel, "status": d.status, "detail": d.detail} for d in o.deliveries
        ],
    }


def cmd_run(args: argparse.Namespace, loaded: LoadedConfig, out: TextIO) -> int:
    with Store(loaded.db_path) as store:
        outcomes = run(loaded, store, only=args.source, force=args.force, send=args.send)
    if args.json:
        json.dump([_outcome_json(o) for o in outcomes], out, ensure_ascii=False, indent=2)
        out.write("\n")
    else:
        print_run(outcomes, loaded, args.send, out)
    failed = any(o.failed for o in outcomes) or any(
        d.status == "failed" for o in outcomes for d in o.deliveries
    )
    return EXIT_FAILED if failed else EXIT_OK


# -- diff ------------------------------------------------------------------------------


def _pick_pair(
    store: Store, source: str, from_id: int | None, to_id: int | None
) -> tuple[Snapshot, Snapshot]:
    def get(snapshot_id: int) -> Snapshot:
        snap = store.snapshot(snapshot_id)
        if snap is None or snap.source != source:
            raise ConfigError(f"來源 {source} 沒有編號 #{snapshot_id} 的快照")
        return snap

    history = store.snapshots(source)
    if to_id is not None:
        new = get(to_id)
    elif history:
        new = history[0]
    else:
        raise ConfigError(f"來源 {source} 還沒有任何快照，請先執行 run")
    if from_id is not None:
        return get(from_id), new
    older = [s for s in history if s.id < new.id]
    if not older:
        raise ConfigError(f"來源 {source} 需要兩份快照才能比對（目前只有 #{new.id}）")
    return older[0], new


def cmd_diff(args: argparse.Namespace, loaded: LoadedConfig, out: TextIO) -> int:
    source = loaded.config.source(args.source)
    with Store(loaded.db_path) as store:
        old, new = _pick_pair(store, source.name, args.from_id, args.to_id)
        shared = [f for f in new.fields if f in old.fields]
        diff = compare(
            store.records(old.id),
            store.records(new.id),
            compare_fields=shared,
            ignore_fields=source.ignore_fields,
        )
    if args.format == "json":
        payload = {"source": source.name, "from": old.id, "to": new.id, **diff.to_dict()}
        json.dump(payload, out, ensure_ascii=False, indent=2)
        out.write("\n")
        return EXIT_OK
    out.write(
        f"{source.name}：快照 #{old.id}（{_local(old.created_at)}）→ "
        f"#{new.id}（{_local(new.created_at)}）\n"
    )
    _print_diff(diff, source_name=source.name, loaded=loaded, out=out)
    return EXIT_OK


def _print_diff(diff: DiffResult, *, source_name: str, loaded: LoadedConfig, out: TextIO) -> None:
    out.write(f"變動 {len(diff.changed)}、新增 {len(diff.added)}、刪除 {len(diff.removed)}\n")
    if not diff.total:
        out.write("兩份快照沒有差異\n")
        return
    out.write("\n")
    for line in change_lines(diff, loaded.config.source(source_name)):
        out.write(f"  {line}\n")


# -- history ---------------------------------------------------------------------------


def cmd_history(args: argparse.Namespace, loaded: LoadedConfig, out: TextIO) -> int:
    with Store(loaded.db_path) as store:
        if args.source is None:
            rows = [["來源", "間隔", "上次執行", "狀態", "快照數", "最近錯誤"]]
            for source in loaded.config.sources:
                state = store.source_state(source.name)
                status = "尚未執行"
                if state is not None and state.last_status:
                    status = zh.STATUS.get(state.last_status, state.last_status)
                rows.append(
                    [
                        source.name,
                        zh.duration(source.interval),
                        _local(state.last_attempt_at if state else None),
                        status,
                        str(len(store.snapshots(source.name))),
                        (state.last_error or "") if state else "",
                    ]
                )
            _table(rows, out)
            return EXIT_OK
        source = loaded.config.source(args.source)
        snaps = store.snapshots(source.name, limit=args.limit)
    if not snaps:
        out.write(f"{source.name}：還沒有任何快照\n")
        return EXIT_OK
    out.write(f"{source.name}：最近 {len(snaps)} 份快照\n\n")
    rows = [["編號", "時間", "筆數", "頁數", "新增", "刪除", "變動", "警告"]]
    for s in snaps:
        if s.added is None:
            counts = ["基準", "-", "-"]
        else:
            counts = [str(s.added), str(s.removed), str(s.changed)]
        rows.append(
            [
                f"#{s.id}",
                _local(s.created_at),
                str(s.record_count),
                str(s.pages),
                *counts,
                str(len(s.warnings)),
            ]
        )
    _table(rows, out)
    return EXIT_OK


# -- export ----------------------------------------------------------------------------


def cmd_export(args: argparse.Namespace, loaded: LoadedConfig, out: TextIO) -> int:
    source = loaded.config.source(args.source)
    with Store(loaded.db_path) as store:
        snap = store.snapshot(args.snapshot) if args.snapshot else store.latest(source.name)
        if snap is None or snap.source != source.name:
            raise ConfigError(f"來源 {source.name} 沒有可匯出的快照")
        records = list(store.records(snap.id).values())
    text = (to_csv if args.format == "csv" else to_json)(records, snap.fields)
    if args.output:
        path = Path(args.output)
        # CSV 加上 BOM，Windows 的 Excel 開啟中文才不會亂碼。
        encoding = "utf-8-sig" if args.format == "csv" else "utf-8"
        path.write_text(text, encoding=encoding, newline="")
        sys.stderr.write(f"已將快照 #{snap.id} 的 {len(records)} 筆資料寫入 {path}\n")
    else:
        out.write(text)
    return EXIT_OK


# -- validate-config -------------------------------------------------------------------


def cmd_validate(args: argparse.Namespace, loaded: LoadedConfig, out: TextIO) -> int:
    cfg = loaded.config
    out.write(f"設定檔正確：{loaded.path}（{len(cfg.sources)} 個來源）\n")
    out.write(f"User-Agent：{cfg.user_agent.header()}\n")
    out.write(f"資料庫：{loaded.db_path}\n\n")
    rows = [["來源", "主機", "間隔", "頁數上限", "主鍵", "欄位數", "robots.txt"]]
    for s in cfg.sources:
        rows.append(
            [
                s.name,
                urlsplit(s.url).netloc,
                zh.duration(s.interval),
                str(cfg.max_pages(s)),
                "+".join(s.key),
                str(len(s.fields)),
                "遵守" if cfg.respects_robots(s) else "忽略（不建議）",
            ]
        )
    _table(rows, out)
    notify = cfg.notify
    channels = [
        n for n, on in (("Discord", notify.discord.enabled), ("LINE", notify.line.enabled)) if on
    ]
    out.write(
        "\n通知管道："
        + ("、".join(channels) if channels else "未啟用")
        + "（只有執行 run --send 才會真的送出）\n"
    )
    for warning in config_warnings(loaded):
        out.write(f"注意：{warning}\n")
    return EXIT_OK


# -- entry point -----------------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    zh.install_argparse_translations()

    def new(group: Any, name: str, text: str) -> argparse.ArgumentParser:
        sub: argparse.ArgumentParser = group.add_parser(
            name, help=text, description=text, formatter_class=zh.HelpFormatter, add_help=False
        )
        sub.add_argument("-h", "--help", action="help", help="顯示說明後結束")
        return sub

    parser = zh.ArgumentParser(
        prog="yolab-web-watch",
        description="守規矩的網頁資料擷取、變動偵測與通知工具。",
        formatter_class=zh.HelpFormatter,
        add_help=False,
    )
    parser.add_argument("-h", "--help", action="help", help="顯示說明後結束")
    parser.add_argument(
        "--version", action="version", version=f"%(prog)s {__version__}", help="顯示版本後結束"
    )
    parser.add_argument(
        "-c",
        "--config",
        default=DEFAULT_CONFIG,
        metavar="設定檔",
        help=f"YAML 設定檔路徑（預設：{DEFAULT_CONFIG}）",
    )
    parser.add_argument(
        "-v", "--verbose", action="count", default=0, help="顯示更多紀錄：-v 一般、-vv 除錯"
    )
    sub = parser.add_subparsers(dest="command", required=True, metavar="<指令>", title="可用指令")

    p = new(sub, "run", "擷取已到期的來源、儲存快照並回報變動")
    p.add_argument("--source", action="append", metavar="來源", help="只執行這個來源（可重複指定）")
    p.add_argument("--force", action="store_true", help="忽略排程間隔，立即執行")
    p.add_argument("--send", action="store_true", help="真的送出通知（預設只預覽）")
    p.add_argument("--json", action="store_true", help="以 JSON 輸出，供程式讀取")
    p.set_defaults(func=cmd_run)

    p = new(sub, "diff", "比對兩份快照（預設為最近兩份）")
    p.add_argument("--source", required=True, metavar="來源", help="來源名稱")
    p.add_argument("--from", dest="from_id", type=int, metavar="編號", help="較舊的快照編號")
    p.add_argument("--to", dest="to_id", type=int, metavar="編號", help="較新的快照編號")
    p.add_argument("--format", choices=["text", "json"], default="text", help="輸出格式")
    p.set_defaults(func=cmd_diff)

    p = new(sub, "history", "列出快照紀錄；未指定來源時列出所有來源的狀態")
    p.add_argument("--source", metavar="來源", help="來源名稱")
    p.add_argument("--limit", type=int, default=20, metavar="筆數", help="最多列出幾份（預設 20）")
    p.set_defaults(func=cmd_history)

    p = new(sub, "export", "把快照匯出成 CSV 或 JSON")
    p.add_argument("--source", required=True, metavar="來源", help="來源名稱")
    p.add_argument("--snapshot", type=int, metavar="編號", help="快照編號（預設為最新）")
    p.add_argument("--format", choices=["csv", "json"], default="csv", help="輸出格式")
    p.add_argument("-o", "--output", metavar="檔案", help="寫入檔案，而不是印在畫面上")
    p.set_defaults(func=cmd_export)

    p = new(sub, "validate-config", "檢查設定檔，不會送出任何請求")
    p.set_defaults(func=cmd_validate)

    p = new(sub, "demo", "用內附的本機示範網站跑一次完整流程（完全離線）")
    p.add_argument(
        "--workdir", default="demo-output", metavar="資料夾", help="示範設定與資料庫的存放位置"
    )
    p.set_defaults(func=None)
    return parser


def _stdout() -> TextIO:
    stream: TextIO = sys.stdout
    reconfigure: Callable[..., None] | None = getattr(stream, "reconfigure", None)
    if reconfigure is not None:
        # 重新導向時 Windows 的編碼可能是 cp950 或 cp1252，遇到無法編碼的字元時不要當掉。
        reconfigure(errors="replace")
    return stream


def main(argv: Sequence[str] | None = None, out: TextIO | None = None) -> int:
    if out is None:
        out = _stdout()
    args = build_parser().parse_args(argv)
    setup_logging(args.verbose)
    if args.command == "demo":
        from yolab_web_watch.demo import run_demo

        try:
            return run_demo(Path(args.workdir), out=out)
        except ConfigError as exc:
            sys.stderr.write(f"錯誤：{exc}\n")
            return EXIT_USAGE
    try:
        loaded = load_config(args.config)
        return int(args.func(args, loaded, out))
    except ConfigError as exc:
        sys.stderr.write(f"錯誤：{exc}\n")
        return EXIT_USAGE
