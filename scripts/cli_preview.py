"""產生 CLI 預覽：實際執行指令，存成文字紀錄與 SVG 終端機截圖。

用法（在 repo 根目錄）：

    python scripts/cli_preview.py --out docs/images

完全離線：所有指令都對內附的本機示範網站執行。SVG 逐字指定座標，
全形字佔兩格，因此中文表格在任何字型下都能對齊。
"""

from __future__ import annotations

import argparse
import html
import io
import shutil
import sqlite3
import sys
import unicodedata
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

from yolab_web_watch import cli

CELL = 8.6  # 半形字寬（px）
LINE = 21  # 行高（px）
FONT = 14.5
PAD_X = 18
PAD_TOP = 46
COLOURS = {
    "bg": "#1b1d23",
    "bar": "#2a2d35",
    "text": "#d7dae0",
    "prompt": "#7ec7ff",
    "dim": "#8b919c",
    "add": "#8fd694",
    "del": "#ff8a80",
    "chg": "#ffd479",
    "head": "#c5a3ff",
}


def cells(ch: str) -> int:
    return 2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1


def colour(line: str) -> str:
    stripped = line.strip()
    if line.startswith("$ "):
        return COLOURS["prompt"]
    if stripped.startswith("~ "):
        return COLOURS["chg"]
    if stripped.startswith("+ "):
        return COLOURS["add"]
    if line.startswith(("══", "────", "來源  ", "編號  ", "用法：")):
        return COLOURS["head"]
    if stripped.startswith("- ") or "錯誤" in line or "失敗" in line or "已拒絕" in line:
        return COLOURS["del"]
    if line.startswith(("yolab-web-watch 0", "（", "注意：")):
        return COLOURS["dim"]
    return COLOURS["text"]


def render_svg(text: str, title: str) -> str:
    lines = text.rstrip("\n").split("\n")
    columns = max(80, *(sum(cells(c) for c in line) for line in lines))
    width = int(PAD_X * 2 + columns * CELL)
    height = int(PAD_TOP + len(lines) * LINE + 16)
    out = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" '
        f'viewBox="0 0 {width} {height}" role="img" aria-label="{html.escape(title)}">',
        f'<rect width="{width}" height="{height}" rx="10" fill="{COLOURS["bg"]}"/>',
        f'<rect width="{width}" height="30" rx="10" fill="{COLOURS["bar"]}"/>',
        f'<rect y="20" width="{width}" height="10" fill="{COLOURS["bar"]}"/>',
        '<circle cx="20" cy="15" r="6" fill="#ff5f57"/>',
        '<circle cx="40" cy="15" r="6" fill="#febc2e"/>',
        '<circle cx="60" cy="15" r="6" fill="#28c840"/>',
        f'<text x="{width / 2}" y="20" fill="{COLOURS["dim"]}" font-size="13" '
        'text-anchor="middle" font-family="Microsoft JhengHei, Noto Sans TC, sans-serif">'
        f"{html.escape(title)}</text>",
        '<g font-family="Cascadia Mono, Consolas, Menlo, Noto Sans Mono CJK TC, '
        f'Microsoft JhengHei, monospace" font-size="{FONT}" xml:space="preserve">',
    ]
    for row, line in enumerate(lines):
        if not line:
            continue
        xs: list[str] = []
        chars: list[str] = []
        col = 0
        for ch in line:
            if ch != " ":
                xs.append(f"{PAD_X + col * CELL:.1f}")
                chars.append(ch)
            col += cells(ch)
        if not chars:
            continue
        y = PAD_TOP + row * LINE
        out.append(
            f'<text x="{" ".join(xs)}" y="{y}" fill="{colour(line)}">'
            f"{html.escape(''.join(chars))}</text>"
        )
    out.append("</g></svg>")
    return "\n".join(out) + "\n"


def run(argv: list[str]) -> str:
    buffer = io.StringIO()
    errors = io.StringIO()
    shown = " ".join(a if " " not in a else f'"{a}"' for a in argv)
    try:
        with redirect_stderr(errors), redirect_stdout(buffer):
            code = cli.main(argv, out=buffer)
    except SystemExit as exc:  # --help / argparse errors
        code = int(exc.code or 0)
    body = buffer.getvalue() + errors.getvalue()
    suffix = f"（結束代碼 {code}）\n" if code else ""
    return f"$ yolab-web-watch {shown}\n{body}{suffix}"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", default="docs/images", help="輸出資料夾")
    parser.add_argument("--workdir", default="demo-output", help="示範資料夾（會清空重建）")
    args = parser.parse_args()
    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    work = Path(args.workdir)
    if work.exists():
        shutil.rmtree(work)
    cfg = str(work / "demo.yaml")

    demo = run(["demo", "--workdir", str(work)])

    db = sqlite3.connect(work / "state.db")
    first = db.execute("SELECT MIN(id) FROM snapshots WHERE source = 'demo-shop'").fetchone()[0]
    db.close()

    bad = work / "bad.yaml"
    bad.write_text(
        "sources:\n"
        "  - name: Shop A\n"
        "    url: ftp://shop.example/list\n"
        "    interval: 10s\n"
        "    items: li\n"
        "    key: [sku]\n"
        "    fields: { sku: { selector: .sku } }\n"
        "notify:\n"
        '  discord: { enabled: true, webhook_env: "https://discord.com/api/webhooks/1/abc" }\n',
        encoding="utf-8",
    )
    lan = work / "lan.yaml"
    lan.write_text(
        "storage: { path: lan.db }\n"
        "sources:\n"
        "  - name: router-admin\n"
        "    url: http://192.168.1.1/status\n"
        "    items: tr\n"
        "    key: [k]\n"
        "    fields: { k: { selector: td } }\n",
        encoding="utf-8",
    )

    sections = {
        "cli-help": ("yolab-web-watch：說明", [run(["--help"]), run(["run", "--help"])]),
        "cli-demo": ("yolab-web-watch demo：離線完整流程", [demo]),
        "cli-commands": (
            "yolab-web-watch：查詢與匯出",
            [
                run(["-c", cfg, "validate-config"]),
                run(["-c", cfg, "history"]),
                run(["-c", cfg, "history", "--source", "demo-shop"]),
                run(["-c", cfg, "diff", "--source", "demo-shop", "--from", str(first)]),
                run(["-c", cfg, "export", "--source", "demo-shop", "--format", "csv"]),
                run(["-c", cfg, "run"]),
            ],
        ),
        "cli-errors": (
            "yolab-web-watch：錯誤與安全防護",
            [
                run(["-c", str(bad), "validate-config"]),
                run(["-c", str(lan), "run"]),
                run(["diff"]),
            ],
        ),
    }
    transcript: list[str] = []
    for name, (title, blocks) in sections.items():
        text = "\n".join(blocks)
        (out_dir / f"{name}.svg").write_text(render_svg(text, title), encoding="utf-8")
        transcript.append(f"# {title}\n\n{text}")
        print(f"已產生 {out_dir / (name + '.svg')}", file=sys.stderr)
    (work / "cli-preview.txt").write_text("\n\n".join(transcript), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
