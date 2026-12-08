# yolab-web-watch

**守規矩的網頁資料擷取、變動偵測與通知工具** · *A polite web scraper with change detection and notifications*

[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
![Python 3.12 | 3.13](https://img.shields.io/badge/python-3.12%20%7C%203.13-blue)

[繁體中文](#繁體中文) · [English](#english)

![離線示範：價格與庫存變動 → 通知預覽](docs/images/cli-demo.svg)

---

## 繁體中文

### 這是什麼

用 YAML 設定要觀察的網頁，定時擷取成結構化資料、存成 SQLite 快照，
和上一次比對出 **新增、刪除、欄位變動**，再透過 Discord 或 LINE 通知你。
例如：商品價格／庫存變動、公告清單新增項目。

設計重點是「守規矩」：

- 預設遵守 **robots.txt**（含萬用字元與 Crawl-delay）；robots.txt 回 5xx 或無法連線時視為全部禁止。
- 每個主機都有 **速率限制與並行上限**（預設每 2 秒 1 個請求、最多 2 個並行）。
- 送出可辨識、**不含個資** 的 User-Agent：`yolab-web-watch/0.1.0 (+專案網址)`。
- **ETag／Last-Modified 條件式請求** 與本機快取；網站沒變時只拿到 304。
- 逾時、**指數退避重試**（遵守 `Retry-After`）、每個來源的最大頁數、單一回應大小上限。
- **拒絕內網位址**：loopback、私有網段、link-local、CGNAT 等一律擋下，每次重新導向都重新檢查，避免設定檔被拿來掃描內網。只有示範與測試可以明確開放 loopback。
- 通知 **預設只預覽**，加上 `--send` 才送出；憑證只從環境變數讀取，日誌、錯誤訊息與報告都會遮蔽。

### 快速開始（從乾淨 clone 照抄即可，全程離線示範）

需要 Python 3.12 以上與 Git。

**Windows（PowerShell）**

```powershell
git clone https://github.com/Yakitori197/yolab-web-watch.git
cd yolab-web-watch
py -3.12 -m venv .venv
.venv\Scripts\python -m pip install --require-hashes -r requirements-dev.lock
.venv\Scripts\python -m pip install --no-deps --no-build-isolation -e .
.venv\Scripts\python -m yolab_web_watch demo
```

**Linux / macOS**

```sh
git clone https://github.com/Yakitori197/yolab-web-watch.git
cd yolab-web-watch
python3.12 -m venv .venv
.venv/bin/python -m pip install --require-hashes -r requirements-dev.lock
.venv/bin/python -m pip install --no-deps --no-build-isolation -e .
.venv/bin/python -m yolab_web_watch demo
```

`demo` 會在 127.0.0.1 啟動內附的靜態示範網站（虛構的茶舖商品頁與 Big5 編碼公告頁），依序示範：
建立基準快照 → 網站價格／庫存變動後產生通知預覽 → 網站沒變時以 304 沿用快取 → robots.txt 禁止的頁面不會被請求。
示範資料留在 `demo-output/`，之後可以繼續試：

```powershell
.venv\Scripts\python -m yolab_web_watch -c demo-output\demo.yaml history --source demo-shop
.venv\Scripts\python -m yolab_web_watch -c demo-output\demo.yaml diff --source demo-shop --from 1
.venv\Scripts\python -m yolab_web_watch -c demo-output\demo.yaml export --source demo-shop --format csv
```

（Linux／macOS 把 `.venv\Scripts\` 換成 `.venv/bin/`、`\` 換成 `/`。）

安裝後也會有 `yolab-web-watch` 指令，下文以它代表 `python -m yolab_web_watch`。
若電腦的應用程式控制原則封鎖 pip 產生的 `yolab-web-watch.exe`，請一律改用 `python -m yolab_web_watch`。

### 指令

| 指令 | 用途 |
| --- | --- |
| `run [--source 來源] [--force] [--send] [--json]` | 擷取已到期的來源、存快照、比對並通知（預設只預覽） |
| `diff --source 來源 [--from 編號] [--to 編號] [--format text\|json]` | 比對兩份快照，預設為最近兩份 |
| `history [--source 來源] [--limit 筆數]` | 列出所有來源狀態，或某來源的快照紀錄 |
| `export --source 來源 [--snapshot 編號] [--format csv\|json] [-o 檔案]` | 匯出快照；CSV 檔帶 BOM 方便 Excel 開啟，並防範公式注入 |
| `validate-config` | 只檢查設定檔，不送任何請求 |
| `demo [--workdir 資料夾]` | 離線完整示範 |

共用選項：`-c 設定檔`（預設 `yww.yaml`）、`-v`／`-vv`。
結束代碼：`0` 成功、`1` 有來源或通知失敗、`2` 設定或參數錯誤。介面文字為繁體中文；`--json` 的鍵名維持英文，方便程式讀取。

更多畫面：[查詢與匯出](docs/images/cli-commands.svg) · [錯誤與安全防護](docs/images/cli-errors.svg) · [說明](docs/images/cli-help.svg)

### 設定檔

完整註解版見 [examples/yww.example.yaml](examples/yww.example.yaml)。最小範例：

```yaml
version: 1
sources:
  - name: my-shop
    url: https://shop.example.com/products
    interval: 1h
    items: "ul.products > li"
    key: [sku]
    title_field: name
    fields:
      sku:   { selector: ".sku", required: true, label: 品號 }
      name:  { selector: ".name", label: 品名 }
      price: { selector: ".price", type: decimal, label: 價格 }
      stock: { selector: ".stock", attr: data-qty, type: int, label: 庫存 }
    next_page: "a.next"
notify:
  discord: { enabled: true, webhook_env: YWW_DISCORD_WEBHOOK }
```

- 欄位型別：`str`、`int`、`decimal`（`NT$ 1,290` → `1290`）、`bool`（是／否、有貨／缺貨…）。
- 頁面編碼：`auto` 依 BOM → HTTP charset → `<meta charset>` 判斷；`big5` 會以 cp950 解碼（涵蓋台灣網站常見的延伸字）。
- 抓到 0 筆時預設視為失敗、不存快照，避免網站改版時誤報「全部刪除」；清單本來就可能為空時設 `allow_empty: true`。
- 設定檔新增欄位後，舊快照沒有的欄位不會被當成變動。
- 通知憑證：Discord 用 `YWW_DISCORD_WEBHOOK`；LINE Messaging API 用 `YWW_LINE_TOKEN`（channel access token）與 `YWW_LINE_TO`（userId／groupId）。

排程設定（Windows 工作排程器、cron、Docker）見 [docs/scheduling.md](docs/scheduling.md)。

### 合規使用

本工具只提供「有禮貌的擷取方式」，**是否可以擷取某個網站、能怎麼使用擷取到的資料，由使用者自行判斷並負責**。

- **robots.txt**：預設遵守。可以用 `respect_robots: false` 關閉，但 `validate-config` 會發出警告；除非你取得網站同意，否則不要關閉。
- **網站服務條款**：很多網站的條款禁止自動擷取或再利用內容，即使 robots.txt 沒有禁止。使用前請閱讀條款；網站有官方 API 或開放資料下載時，優先使用官方管道。
- **速率**：預設每個主機每 2 秒最多 1 個請求，設定上限為每秒 5 個；robots.txt 的 Crawl-delay 更嚴格時以它為準。請依網站規模設得更保守，間隔不要短於實際需要。
- **個人資料**：不要用來蒐集姓名、聯絡方式、帳號等個人資料。擷取與保存資料時，請遵守個人資料保護法等適用法規。
- **不做的事**：不提供登入繞過、CAPTCHA 繞過、代理輪替、偽裝瀏覽器或無頭瀏覽器；這些需求不在本工具範圍內。
- **使用者責任**：目標網站的選擇、設定內容、執行頻率、資料用途與保存，以及通知送出的內容，都由使用者負責。本軟體依 MIT 授權「按現狀」提供，不附任何擔保。

### 限制

- 只處理伺服器回傳的 HTML，不執行 JavaScript（不做無頭瀏覽器）。由前端動態載入的內容擷取不到。
- 單機 CLI 加上 SQLite；沒有分散式佇列，也沒有 Web UI。
- 內網位址檢查與實際連線分別解析 DNS，惡意 DNS 理論上可以在兩次解析之間換成內網位址（DNS rebinding）。詳見 [SECURITY.md](SECURITY.md)。
- 時間間隔依「上次嘗試」計算；網站持續失敗時，也要等下一個間隔才會重試。
- `run --send` 的真實 Discord／LINE 發送只以模擬傳輸測試過，見 [測試方式](#測試方式)。

### 測試方式

所有測試都 **不連網**：使用 `httpx.MockTransport` 的錄製／腳本化回應、假的 DNS 解析器，以及在 127.0.0.1 執行的內附示範伺服器。

```powershell
.venv\Scripts\python -m ruff check src tests scripts
.venv\Scripts\python -m ruff format --check src tests scripts
.venv\Scripts\python -m pyright
.venv\Scripts\python -m pytest --cov
.venv\Scripts\python scripts\smoke_demo.py
.venv\Scripts\python -m pip_audit --require-hashes --disable-pip -r requirements.lock
```

測試涵蓋：robots.txt 拒絕（含萬用字元、5xx、無法連線、重新導向）、429／5xx 重試與 `Retry-After`、304 條件式請求、Big5／cp950／UTF-8／BOM 編碼、selector 找不到、比對的邊界情況、私有位址與重新導向到內網的阻擋、通知憑證不會出現在日誌與錯誤中。核心覆蓋率門檻 90%。

GitHub Actions 在 Windows／Linux × Python 3.12／3.13 執行 ruff、pyright、pytest＋coverage、離線 demo smoke test；另跑 pip-audit，以及 Docker 映像建置與離線 smoke test（沒有任何部署步驟）。

依賴以 `pip-tools` 鎖定版本與 hash（`requirements.lock`、`requirements-dev.lock`）。更新方式：

```powershell
.venv\Scripts\python -m piptools compile --generate-hashes --strip-extras --allow-unsafe -o requirements.lock pyproject.toml
.venv\Scripts\python -m piptools compile --generate-hashes --strip-extras --allow-unsafe --extra dev -o requirements-dev.lock pyproject.toml
```

### 專案結構

```
src/yolab_web_watch/
  config.py      設定檔 schema 與驗證
  netpolicy.py   內網位址阻擋
  fetch/         擷取層：robots.txt、每主機限速、條件式請求、重試、編碼
  parse.py       CSS selector 解析與正規化
  diff.py        快照比對
  store.py       SQLite 快照、來源狀態、HTTP 快取
  export.py      CSV／JSON 匯出
  notify/        通知訊息、Discord、LINE
  runner.py      流程串接
  cli.py, zh.py  繁體中文命令列介面
  demo/          離線示範網站與設定
```

---

## English

### What it is

Describe the pages you want to watch in YAML. `yolab-web-watch` fetches them on a schedule,
turns them into structured records, stores SQLite snapshots, diffs each snapshot against the
previous one (**added / removed / changed fields**) and notifies you via Discord or LINE —
e.g. price or stock changes, new items in an announcements list.

It is built to be polite and safe by default:

- Honours **robots.txt** (wildcards and Crawl-delay included); a 5xx or unreachable robots.txt means "disallow everything".
- **Per-host rate limit and concurrency cap** (default: one request every 2 s, at most 2 in flight).
- An identifying User-Agent with **no personal data**: `yolab-web-watch/0.1.0 (+project URL)`.
- **Conditional requests** (ETag / Last-Modified) with a local cache.
- Timeouts, **exponential backoff** (honours `Retry-After`), per-source page limit and response size limit.
- **Blocks internal addresses** (loopback, private, link-local, CGNAT, …) on every request and redirect hop, so a config file cannot be used to probe an internal network. Loopback can be opened explicitly for demos and tests only.
- Notifications are **dry-run by default** (`--send` to deliver). Credentials come from environment variables only and are masked in logs, errors and reports.

The CLI speaks Traditional Chinese; command names, flags and the `--json` keys are English.

### Quick start (offline demo, from a clean clone)

Requires Python 3.12+ and Git.

```sh
git clone https://github.com/Yakitori197/yolab-web-watch.git
cd yolab-web-watch
python3.12 -m venv .venv            # Windows: py -3.12 -m venv .venv
.venv/bin/python -m pip install --require-hashes -r requirements-dev.lock
.venv/bin/python -m pip install --no-deps --no-build-isolation -e .
.venv/bin/python -m yolab_web_watch demo   # Windows: .venv\Scripts\python -m yolab_web_watch demo
```

The demo serves a bundled static site (a fictional tea shop plus a Big5-encoded notice page) on
127.0.0.1 and walks through: baseline snapshot → price/stock changes with a notification preview →
304 responses reusing the cache → a robots.txt-disallowed page that is never requested.

### Commands

`run`, `diff`, `history`, `export`, `validate-config`, `demo` — see the table in the Chinese section
or `yolab-web-watch <command> --help`. Exit codes: `0` ok, `1` a source or notification failed,
`2` invalid config or arguments.

### Configuration

See [examples/yww.example.yaml](examples/yww.example.yaml) (fully commented) and the minimal
example above. Field types are `str`, `int`, `decimal` and `bool`; `encoding: auto` detects BOM,
HTTP charset and `<meta charset>`, and treats Big5 as cp950. A run that finds zero records fails
instead of reporting every record as removed (set `allow_empty: true` if an empty list is legitimate).
Scheduling with Windows Task Scheduler, cron or Docker: [docs/scheduling.md](docs/scheduling.md).

### Responsible use

This tool makes scraping polite; **whether you may scrape a site, and what you do with the data, is your responsibility.**

- **robots.txt** is honoured by default. Turning it off (`respect_robots: false`) triggers a warning; do not do so without the site owner's permission.
- **Terms of service** often forbid automated access or reuse even where robots.txt does not. Read them, and prefer official APIs or open-data downloads when available.
- **Rate**: default one request per 2 s per host, hard cap 5/s; a stricter Crawl-delay wins. Be more conservative for small sites.
- **Personal data**: do not collect names, contact details or account data. Follow the data-protection laws that apply to you.
- **Out of scope**: login bypass, CAPTCHA solving, proxy rotation, browser impersonation and headless browsers.
- **Your responsibility**: choice of targets, configuration, frequency, data use and retention, and notification content. The software is provided "as is" under the MIT licence.

### Limitations

Server-rendered HTML only (no JavaScript execution); single-machine CLI with SQLite (no queue, no web UI);
the address check and the connection resolve DNS separately (DNS rebinding, see [SECURITY.md](SECURITY.md));
real Discord/LINE delivery is tested with mocked transports only.

### Testing

All tests are offline (mock transports, a fake resolver, the bundled server on 127.0.0.1).
Run ruff, pyright, `pytest --cov` (90% gate), `scripts/smoke_demo.py` and pip-audit as shown above.
CI runs them on Windows/Linux × Python 3.12/3.13, plus pip-audit and an offline Docker smoke test — no deployment steps.

## License

[MIT](LICENSE) © 2026 YoLab 軟體開發工作室
