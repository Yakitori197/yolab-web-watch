# AI 交接：yolab-web-watch

最後更新：2026-12-08　執行者：Claude Code

## 已完成（本機，未 push、未建立 GitHub repo）
- 骨架：pyproject（hatchling、Python >=3.12）、requirements.lock／requirements-dev.lock（pip-tools，含 hash）、LICENSE、.gitignore、.gitattributes。
- 模組：config（pydantic）、netpolicy（擋私有／loopback 網段）、redact、fetch（robots、per-host 限速、ETag 快取、重試）、parse、diff、store（SQLite，WAL）、export、notify（Discord／LINE，預設 dry-run）、runner、cli、demo（本機 fixture 網站含 Big5）、zh（繁中介面輔助）。
- 介面全面改為繁體中文（使用者 2026-12-08 要求「純繁體中文」）：表格、狀態、說明、錯誤、argparse 說明與錯誤、pydantic 驗證訊息、通知內容。指令名稱、選項旗標與 `--json` 鍵名維持英文。
- 表格與 `--help` 依顯示寬度對齊（全形字兩格）。
- `scripts/cli_preview.py` 產生 `docs/images/cli-*.svg` 預覽圖與 `demo-output/cli-preview.txt`。
- 檢查：ruff、pyright strict 0 錯誤；pytest 138 passed，覆蓋率 97.3%（全部離線）。

## 重要決策
- 型別檢查改用 pyright（strict）：本機 App Control 封鎖 mypy 2.x 的編譯 DLL（mypy 與 librt），sdist 安裝也無效。
- dev 依賴加入 editables，供 `pip install --no-build-isolation -e .` 使用。
- 輸出沿用系統編碼（Windows 主控台 cp950），不強制 UTF-8，避免 PowerShell 管線亂碼；以 errors=replace 防止當掉。

## 尚未完成
1. 使用者確認繁中 CLI 介面與預覽圖。
2. README（中英、合規段落）、CHANGELOG、SECURITY.md、docs/scheduling.md、examples、Dockerfile、GitHub Actions CI。
3. 在 D:\case\GITHUB DOCS 撰寫驗證報告。

## 重現指令
```powershell
.venv\Scripts\python -m ruff check src tests scripts
.venv\Scripts\python -m pyright
.venv\Scripts\python -m pytest --cov
$env:PYTHONUTF8 = "1"; .venv\Scripts\python scripts\cli_preview.py --out docs\images
```
