# knowledge-platform-chart

Knowledge Platform 的 Helm chart 與第一次部署要用的檔（#541）。這個 repo 是發布出來的產物，不在這裡開發；
來源的 commit 記在 `SOURCE.md`。

| 檔 | 是什麼 |
|---|---|
| `deploy/knowledge-platform/` | Helm chart：admission（`api`、dispatcher、CronJob、一次性的 Job、reference projection）與每個 Processing Profile 版本的 worker、promoter。`values.yaml` 每個值有一行說明 |
| `deploy/pilot-values.example.yaml` | pilot 的範例值，只有預留位置；部署 repo 的值從這份開始寫 |
| `deploy/check-config` | 在 Argo CD 同步之前，用要上線的 `kp-admission` image 驗五個 JSON 設定；要 helm、docker 與 python3 |
| `deploy/sit-dependencies.yaml` | **只給 SIT 展示用**的 PostgreSQL 與物件儲存，沒有備份；不是 pilot release 的做法。和範例值一起用時要改的值：`kp-admission` README 的「SIT：從範例值開始時要改的」 |

部署的步驟、每一步怎麼確認、出錯時看哪裡，在文件交付指南第 6.9 節：`kp-admission` repo 的
`docs/design/knowledge-platform-file-upload.md`。chart 由 Argo CD 自己 render。

三個 repo 一起用；三個 `SOURCE.md` 應該記著同一個來源 commit。閱讀順序：

1. `kp-admission` 的 `README.md`：三個 repo 的關係、怎麼建 image 與跑測試、指南裡在別的 repo 的路徑、部署後怎麼測、現場清單（開始前先問的事）。
2. `kp-admission` 的指南第 6.8 到 6.10 節，配這個 repo 的 `deploy/knowledge-platform/values.yaml` 與 `deploy/pilot-values.example.yaml`。
3. `kp-canonicalization` 的 `README.md`：worker 的 image 與權重、模型端點要提供什麼、`paper-pdf@1` 的狀態。
4. 部署之後的端到端流程：`kp-admission` 的 `docs/validation/510/README.md`「對已部署的實例怎麼跑」（只在測試環境跑得了，PROD 的驗收也寫在那裡）。
