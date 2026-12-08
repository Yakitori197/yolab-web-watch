# 排程執行 / Scheduling

`yolab-web-watch run` 本身不是常駐程式：外部排程器只負責定時叫醒它，
每個來源要不要真的擷取，由設定檔的 `interval` 與上次執行時間決定（還沒到期就顯示「未到期」並跳過）。
因此排程器的頻率可以設得比最短的 `interval` 更密，例如每 15 分鐘叫醒一次。

`run` is not a daemon. The scheduler only wakes it up; each source is fetched only when
its own `interval` has elapsed since the last attempt, so the scheduler may fire more
often than the shortest interval (e.g. every 15 minutes).

> 下列指令是設定範例，專案開發時**沒有**在本機實際註冊排程。請先手動執行一次確認可用。
> The commands below are examples; they were **not** registered on the development machine.

## 共同注意事項

- 先手動跑過：`yolab-web-watch -c yww.yaml validate-config`，再 `run`（不加 `--send`）確認輸出。
- 排程裡要真的送通知才加 `--send`。
- 憑證（`YWW_DISCORD_WEBHOOK`、`YWW_LINE_TOKEN`、`YWW_LINE_TO`）只放在環境變數，不要寫進設定檔或排程指令列。
- 結束代碼：`0` 成功、`1` 有來源擷取失敗或通知失敗、`2` 設定或參數錯誤。排程器可依此判斷是否告警。
- 不要讓兩個排程同時執行同一份設定；SQLite 會等待鎖定（最多 30 秒），但重疊執行沒有意義。

## Windows 工作排程器

1. 建立執行用的 PowerShell 腳本（例如 `D:\yww\run-yww.ps1`），在腳本內設定憑證並把輸出寫入紀錄檔：

   ```powershell
   $ErrorActionPreference = "Stop"
   Set-Location "D:\yww"
   # 憑證建議改用 Windows 認證管理員或其他秘密管理方式取得；不要提交到 Git。
   $env:YWW_DISCORD_WEBHOOK = (Get-Content "D:\yww\secrets\discord-webhook.txt" -Raw).Trim()
   $env:PYTHONUTF8 = "1"
   New-Item -ItemType Directory -Force "D:\yww\logs" | Out-Null
   & "D:\yww\.venv\Scripts\python.exe" -m yolab_web_watch -c "D:\yww\yww.yaml" run --send *>> "D:\yww\logs\yww.log"
   exit $LASTEXITCODE
   ```

   `secrets` 資料夾請設定只有你的帳號能讀取。

2. 註冊每 15 分鐘執行一次的工作（以目前使用者身分，不需系統管理員）：

   ```powershell
   $action  = New-ScheduledTaskAction -Execute "powershell.exe" -Argument '-NoProfile -ExecutionPolicy Bypass -File "D:\yww\run-yww.ps1"'
   $trigger = New-ScheduledTaskTrigger -Once -At (Get-Date) -RepetitionInterval (New-TimeSpan -Minutes 15)
   $settings = New-ScheduledTaskSettingsSet -MultipleInstances IgnoreNew -ExecutionTimeLimit (New-TimeSpan -Minutes 10)
   Register-ScheduledTask -TaskName "yolab-web-watch" -Action $action -Trigger $trigger -Settings $settings
   ```

   `-MultipleInstances IgnoreNew` 可避免上一次還沒結束又啟動新的一次。

3. 移除：`Unregister-ScheduledTask -TaskName "yolab-web-watch" -Confirm:$false`

## Linux / macOS：cron

1. 把憑證放在只有自己能讀的檔案（`chmod 600 /opt/yww/.env`）：

   ```sh
   YWW_DISCORD_WEBHOOK=https://discord.com/api/webhooks/...
   ```

2. `crontab -e` 加入（每 15 分鐘；`flock` 避免重疊執行）：

   ```cron
   */15 * * * * cd /opt/yww && flock -n /tmp/yww.lock sh -c 'set -a; . ./.env; set +a; PYTHONUTF8=1 .venv/bin/python -m yolab_web_watch -c yww.yaml run --send' >> logs/yww.log 2>&1
   ```

   macOS 沒有內建 `flock`，可拿掉 `flock -n /tmp/yww.lock`，或改用 launchd。

## Docker

映像的進入點就是 CLI，資料與設定放在掛載的 `/work`：

```sh
docker build -t yolab-web-watch .
docker run --rm \
  --user "$(id -u):$(id -g)" \
  -v "$PWD:/work" \
  --env-file .env \
  yolab-web-watch -c /work/yww.yaml run --send
```

`--user` 讓容器以你的帳號寫入掛載資料夾中的 SQLite 資料庫。
離線試跑：`docker run --rm --network none yolab-web-watch demo --workdir /tmp/demo`。

再用主機的 cron 或工作排程器定時執行這個指令。專案的 CI 只建置映像並跑離線 smoke test，沒有任何部署步驟。
