"""離線 Demo 的端到端 smoke test（只用標準函式庫）。

執行指定的指令（預設為 `python -m yolab_web_watch demo`），確認結束代碼為 0，
並檢查輸出包含完整流程的關鍵行：建立基準、價格與庫存變動通知、Big5 公告、
304 快取、robots.txt 拒絕。

    python scripts/smoke_demo.py
    python scripts/smoke_demo.py -- docker run --rm --network none yolab-web-watch:ci demo
"""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile

EXPECTED = [
    "建立基準",
    "~ 有機烏龍茶（TEA-001）：價格 450 → 399",
    "~ 阿里山金萱（TEA-003）：庫存 0 → 8",
    "+ 竹製茶盤（CUP-003）：價格 950，庫存 6",
    "- 手作陶壺（CUP-002）",
    "+ 年末盤點，12/28 至 12/31 暫停出貨（N-103）",
    "2（2 頁沿用快取）",
    "已拒絕：robots.txt 不允許擷取",
]


def main(argv: list[str]) -> int:
    if "--" in argv:
        command = argv[argv.index("--") + 1 :]
    else:
        workdir = tempfile.mkdtemp(prefix="yww-smoke-")
        command = [sys.executable, "-m", "yolab_web_watch", "demo", "--workdir", workdir]
    env = {**os.environ, "PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8"}
    print("執行：" + " ".join(command), flush=True)
    result = subprocess.run(  # noqa: S603 - command comes from the caller
        command, capture_output=True, env=env, timeout=300, check=False
    )
    output = result.stdout.decode("utf-8", errors="replace")
    sys.stdout.buffer.write(output.encode("utf-8", errors="replace"))
    if result.stderr:
        sys.stdout.buffer.write(result.stderr)
    missing = [line for line in EXPECTED if line not in output]
    if result.returncode != 0 or missing:
        print(f"\nSMOKE FAIL：結束代碼 {result.returncode}，缺少 {missing}", flush=True)
        return 1
    print(f"\nSMOKE OK：{len(EXPECTED)} 項檢查全部通過", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
