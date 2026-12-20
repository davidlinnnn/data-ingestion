# knowledge-platform-chart

Knowledge Platform 的 Helm chart 與第一次部署要用的檔（#541）。這個 repo 是發布出來的產物，不在這裡開發；
來源的 commit 記在 `SOURCE.md`。

用 coding agent（Claude Code、opencode）在這個 repo 工作時，agent 的規則在 `AGENTS.md`（`CLAUDE.md` 只匯入它）。

**部署平台的人從這裡開始。** 部署文件是這個 repo 的 `docs/operations/knowledge-platform-deployment.md`：設定值的格式、
第一次部署的九步（每一步做什麼、怎麼確認、出錯時看哪裡）、pilot 自建的 PostgreSQL 與 MinIO、授權端點的部署與維運、
現場清單，以及適用範圍與環境、升級與回滾、備份與還原、平台的 credential 與 Secret、監控的抓取目標與告警規則。它的開頭寫著它提到的每個檔在哪個 repo。

| 檔 | 是什麼 |
|---|---|
| `docs/operations/knowledge-platform-deployment.md` | 部署文件 |
| `deploy/knowledge-platform/` | Helm chart：admission（`api`、dispatcher、CronJob、一次性的 Job、reference projection）與每個 Processing Profile 版本的 worker、promoter。`values.yaml` 每個值有一行說明 |
| `deploy/pilot-values.example.yaml` | pilot 的範例值，只有預留位置；部署 repo 的值從這份開始寫 |
| `deploy/check-config` | 在 Argo CD 同步之前，用要上線的 `kp-admission` image 驗五個 JSON 設定；要 helm、docker 與 python3 |
| `deploy/sit-dependencies.yaml` | **只給 SIT 展示用**的 PostgreSQL 與物件儲存，沒有備份；不是 pilot release 的做法。和範例值一起用時要改的值：部署文件第 5 節的「SIT：從範例值開始時要改的」 |

chart 由 Argo CD 自己 render。

三個 repo 一起用；三個 `SOURCE.md` 應該記著同一個來源 commit。`kp-canonicalization` 帶著模型權重，clone 要下載約 400 MB、
在磁碟上約 780 MB，比另外兩個慢得多。閱讀順序：

1. 部署文件第 5 節「現場清單」的「開始前先問」：開始之前要向公司問的事。
2. 部署文件第 1 到 3 節，配這個 repo 的 `deploy/knowledge-platform/values.yaml` 與 `deploy/pilot-values.example.yaml`。
3. 寫好部署設定之後、合併之前，用要上線的 image 跑 `deploy/check-config <admission image> -f <values>`，以 0 結束才往下
   （部署文件第 2 節第 2 步）。
4. `kp-admission` 的 `README.md`：三個 repo 的關係、怎麼建 image 與跑測試、指南裡在別的 repo 的路徑、部署後怎麼測。
5. `kp-canonicalization` 的 `README.md`：worker 的 image 與權重、模型端點要提供什麼、`paper-pdf@1` 的狀態。
6. 部署之後的端到端流程：`kp-admission` 的 `docs/validation/510/README.md`「對已部署的實例怎麼跑」（只在測試環境跑得了，PROD 的驗收也寫在那裡）。
