# knowledge-platform-chart

Knowledge Platform 的 Helm chart 與第一次部署要用的檔（#541）。這個 repo 是發布出來的產物，不在這裡開發；
來源的 commit 記在 `SOURCE.md`。

| 檔 | 是什麼 |
|---|---|
| `deploy/knowledge-platform/` | Helm chart：admission（`api`、dispatcher、CronJob、一次性的 Job、reference projection）與每個 Processing Profile 版本的 worker、promoter。`values.yaml` 每個值有一行說明 |
| `deploy/pilot-values.example.yaml` | pilot 的範例值，只有預留位置；部署 repo 的值從這份開始寫 |
| `deploy/check-config` | 在 Argo CD 同步之前，用要上線的 `kp-admission` image 驗五個 JSON 設定；要 helm、docker 與 python3 |
| `deploy/sit-dependencies.yaml` | **只給 SIT 展示用**的 PostgreSQL 與物件儲存，沒有備份；不是 pilot release 的做法 |

部署的步驟、每一步怎麼確認、出錯時看哪裡，在文件交付指南第 6.9 節：`kp-admission` repo 的
`docs/design/knowledge-platform-file-upload.md`。chart 由 Argo CD 自己 render。
