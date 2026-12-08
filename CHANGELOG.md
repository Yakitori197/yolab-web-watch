# 變更紀錄 / Changelog

格式參考 [Keep a Changelog](https://keepachangelog.com/zh-TW/1.1.0/)，版本採用 [Semantic Versioning](https://semver.org/)。

## [0.1.0] - 未發布 / Unreleased

### 新增 / Added

- CLI 指令：`run`、`diff`、`history`、`export`、`validate-config`、`demo`；介面為繁體中文，`--json` 的鍵名維持英文。
- YAML 設定：多個來源、CSS selector 欄位、型別轉換（str／int／decimal／bool）、主鍵、分頁、排程間隔、忽略欄位。
- 守規矩的擷取：robots.txt（RFC 9309 失敗處理、萬用字元、Crawl-delay）、每主機速率與並行上限、可辨識的 User-Agent、ETag／Last-Modified 條件式請求與 SQLite 快取、指數退避重試與 `Retry-After`、最大頁數與回應大小上限。
- 安全預設：阻擋 loopback、私有網段、link-local、CGNAT 等內部位址（每次重新導向都檢查）；只有示範與測試可明確開放 loopback。不支援網址內含帳密。
- 編碼偵測：BOM → HTTP charset → `<meta charset>`；Big5 以 cp950 解碼。
- SQLite 快照與比對：新增、刪除、欄位變動；0 筆結果預設視為失敗；設定新增欄位不會誤報。
- CSV／JSON 匯出；CSV 帶 BOM 並防範公式注入。
- 通知：Discord webhook 與 LINE Messaging API（push），預設只預覽；憑證只從環境變數讀取並在日誌與錯誤中遮蔽；Discord 停用 @mention 解析。
- 離線示範網站（UTF-8 分頁商品頁、Big5 公告頁、robots.txt）與 `demo` 指令。
- 文件：中英 README（含合規使用）、排程說明、SECURITY.md、設定範例。
- 品質：pytest 全離線測試、pyright strict、ruff、hash 鎖定的依賴、pip-audit、GitHub Actions（Windows／Linux × Python 3.12／3.13）與 Docker 離線 smoke test。
