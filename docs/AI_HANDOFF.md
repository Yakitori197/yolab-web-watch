# AI 交接：yolab-web-watch

最後更新：2026-12-08　執行者：Claude Code
完整驗證紀錄：`D:\case\GITHUB DOCS\yolab-web-watch-建置與驗證-2026-12-08.md`

## 狀態
- 第一版功能、繁中 CLI（使用者已確認定案）、測試、文件、Dockerfile、CI 都已在本機 `main` 完成並 commit。
- 已 push 到 https://github.com/Yakitori197/yolab-web-watch （`main`）。CI Run #1 全部通過：test（Windows／Ubuntu × 3.12／3.13，各 138 passed、覆蓋率 97%）、pip-audit、Docker 建置＋離線 smoke。

## 已驗證（本機 Windows、Python 3.12.0）
- ruff、ruff format、pyright strict：0 錯誤。
- pytest：138 passed，覆蓋率 97%（全部離線）。
- `scripts/smoke_demo.py`：通過。
- pip-audit（runtime 與 dev lock）：沒有已知漏洞。
- 從乾淨 clone 照 README 快速開始執行：通過。

## 未驗證
- 本機 Docker（引擎因 Virtual Machine Platform 未啟用而無法啟動；映像已由 CI 驗證）、macOS。
- 真實 Discord／LINE 發送、真實網站擷取、排程註冊。

## 重要決策
- 型別檢查用 pyright（strict）：本機應用程式控制原則封鎖 mypy 2.x 的編譯模組。
- 文件與 CI 一律使用 `python -m yolab_web_watch`：pip 產生的 `yolab-web-watch.exe` 會被同一政策封鎖。
- dev lock 含 hatchling 與 editables，供 `pip install --no-deps --no-build-isolation -e .`。
- 輸出沿用系統編碼（Windows cp950），不強制 UTF-8，避免 PowerShell 管線亂碼。
- 擷取並行、存檔依設定順序，快照編號固定。

## 下一步（需使用者授權）
1. 視需要以測試憑證驗證 `run --send`。
2. 可加 CI badge；actions 版本升級以消除 Node.js 20 棄用警告。

## 重現指令
```powershell
.venv\Scripts\python -m ruff check src tests scripts
.venv\Scripts\python -m pyright
.venv\Scripts\python -m pytest --cov
.venv\Scripts\python scripts\smoke_demo.py
.venv\Scripts\python -m pip_audit --require-hashes --disable-pip -r requirements.lock
$env:PYTHONUTF8 = "1"; .venv\Scripts\python scripts\cli_preview.py --out docs\images
```
