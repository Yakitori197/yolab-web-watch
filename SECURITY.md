# 安全政策 / Security Policy

## 回報漏洞 / Reporting a vulnerability

請不要在公開 issue 張貼漏洞細節。請使用 GitHub 的
**Security → Report a vulnerability**（private vulnerability reporting）回報。
若該功能尚未開啟，請開一個只寫「需要私下聯絡」的 issue，不要附上細節。

Please do not disclose vulnerabilities in public issues. Use GitHub's private vulnerability
reporting (**Security → Report a vulnerability**). If it is not available, open an issue that only
asks for a private contact channel.

支援範圍：最新的 `main` 分支與最新發布版本。 / Supported: latest `main` and latest release.

## 設計上的防護 / Built-in protections

| 風險 | 防護 |
| --- | --- |
| 設定檔被用來掃描內網（SSRF） | 解析主機的所有位址，任一為 loopback、私有、link-local、site-local、CGNAT、multicast、保留、NAT64／6to4 等即拒絕；每次重新導向與 robots.txt 請求都重新檢查；不使用環境變數中的 proxy。loopback 只能用 `network.allow_loopback` 明確開啟（限示範與測試），私有網段無法開啟。 |
| 通知憑證外洩 | 只從環境變數讀取；設定檔若填入看似憑證的值會驗證失敗；日誌 handler 與錯誤訊息都經過遮蔽（已知值、Discord webhook 網址形狀、Bearer token）；Discord webhook 只接受 `https://discord.com/api/webhooks/`。 |
| 擷取內容造成通知濫用 | Discord 訊息設定 `allowed_mentions: {parse: []}`，擷取到的 `@everyone` 不會觸發提及；移除控制字元並截斷過長的值。 |
| 匯出檔的公式注入 | CSV 文字欄位若以 `= + - @` 等開頭會加上 `'`（數字除外）。 |
| 資源耗盡 | 單一回應大小上限、robots.txt 大小上限、最大頁數、分頁迴圈偵測、重新導向次數上限、逾時。 |
| 誤判「全部刪除」 | 抓到 0 筆時預設視為失敗、不存快照。 |
| 依賴漏洞 | 依賴以 hash 鎖定；CI 執行 pip-audit。 |

## 已知限制 / Known limitations

- **DNS rebinding**：位址檢查與 httpx 實際連線各自解析 DNS。惡意 DNS 伺服器可以在檢查時回公開位址、連線時回內網位址。若在內網主機上執行且需防範此情境，請另外用防火牆限制本工具的對外連線。
  The address check and the connection resolve DNS separately; a hostile DNS server could answer differently (DNS rebinding). Use egress firewall rules if this matters in your environment.
- 本工具不驗證你是否有權擷取目標網站，合規判斷見 README 的「合規使用」。
- SQLite 資料庫與 HTTP 快取以明文存放在本機，請自行控管檔案權限。
