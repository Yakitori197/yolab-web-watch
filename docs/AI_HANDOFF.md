# AI 交接：yolab-web-watch

日期：2026-12-08　執行者：Claude Code

## 已完成（本機，未 push、未建立 GitHub repo）
- 骨架：pyproject（hatchling、Python >=3.12）、requirements.lock／requirements-dev.lock（pip-tools，含 hash）、LICENSE、.gitignore、.gitattributes。
- 模組：config（pydantic）、netpolicy（擋私有／loopback 網段）、redact、fetch（robots、per-host 限速、ETag 快取、重試）、parse、diff、store（SQLite）、export、notify（Discord／LINE，預設 dry-run）、runner、cli、demo（本機 fixture 網站含 Big5）。
- 實測：`python -m yolab_web_watch demo --workdir <tmp>` exit 0，四個步驟（baseline → 變動通知預覽 → 304 cached → robots 拒絕 /admin）都符合預期。

## 重要決策
- 型別檢查改用 pyright（strict）：本機 App Control 封鎖 mypy 2.x 的編譯 DLL（mypy 與 librt），sdist 安裝也無效。
- dev 依賴加入 editables，供 `pip install --no-build-isolation -e .` 使用。

## 尚未完成
1. 修正 ruff 9 項（`ruff check src --output-format concise`）與 pyright strict 約 24 項錯誤。
2. 撰寫 pytest（不連網）：robots、429／5xx、304、Big5、selector 缺失、diff 邊界、私有位址、憑證不外洩；coverage ≥ 90%。
3. 向使用者展示完整 CLI 介面並等待確認（使用者要求）。
4. README（中英、合規段落）、CHANGELOG、SECURITY.md、docs/scheduling.md、examples、Dockerfile、GitHub Actions CI。
5. 在 D:\case\GITHUB DOCS 撰寫驗證報告。
