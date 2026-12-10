# #541：在本機叢集照第 6.9 節部署並跑通端到端流程

帶進公司之前，在一個空的 kind 叢集上只照[指南第 6.9 節](../../design/knowledge-platform-file-upload.md)的步驟，用 Helm chart [`deploy/knowledge-platform`](../../../deploy/knowledge-platform) 部署整個平台，再用 #510 的驅動程式從叢集外跑情境 1 到 8 與對照組，PDF 與 Markdown 都跑。

Temporal、Vault（Secret）、ingress 與模型端點在公司由別人提供，這裡的替身只在演練時存在。PostgreSQL 與物件儲存用 [`deploy/sit-dependencies.yaml`](../../../deploy/sit-dependencies.yaml)：2026-12-15 SIT 展示用的那一份（沒有備份；pilot release 的做法是 #542），所以預演驗過的就是 SIT 會用的。和公司環境的差別列在最後。

## 結果

**正式的一次（2026-12-11，commit `927b6bb5`，沒有未提交的檔）：全部通過。** `927b6bb5` 是 `dev` 的 `0c6e1e05`（含 #540 的拆分與兩個 Dockerfile，PR #550）合併進這個分支。兩個 image 照 #540 的 `release-units/README.md`：`scripts/split --weights ~/models/docling 927b6bb5 <out>` 拆出的樹，各自在根目錄 `docker build --platform linux/arm64`（這台機器的 kind 是 arm64；公司的機器是 amd64，Dockerfile 一樣）。從空的 kind 叢集（Kubernetes 1.34.3）由 [`rehearse.sh`](rehearse.sh) 一步一步照第 6.9 節跑，PostgreSQL 與物件儲存用 SIT 的 [`deploy/sit-dependencies.yaml`](../../../deploy/sit-dependencies.yaml)。

| 項目 | 結果 |
|---|---|
| 第 2 步 `check-config`（用要上線的 image） | exit 0 |
| 第 4 步 每個 Deployment available | 17 秒 |
| 第 3 步 一次性的 Job，第一次 | `{"schema": "applied"}`、`{"bucket": "created", "lifecycle": "set"}`、三個 search attribute `registered`；兩個 `set-profile` 第一次比 schema 先跑而失敗，由 backoff 重跑成功（[`jobs-first.txt`](evidence/jobs-first.txt)） |
| 第 5、6 步 PDF 與 Markdown 的採用經 promoter 與確認點 `applied` | 同步後 70 秒內兩個都是 |
| 第 7 步 每個 CronJob 至少成功一次 | 182 秒內，`expire` 用 `kubectl create job --from` |
| 一次性的 Job 再跑一次 | 都以 0 結束：`present`、`registered: []`，`set-profile` 印出同一個 `profile_seq`；[`state.sh`](state.sh) 前後完全相同（[`jobs-again.txt`](evidence/jobs-again.txt)） |
| quick start 從叢集外 | `api` 與查詢端點的 `/healthz` |
| 情境 1 到 8 與對照組，PDF 與 Markdown | 16 項全部通過（[`evidence.json`](evidence/evidence.json)、[`driver.log`](evidence/driver.log)） |

每一步的時間在 [`steps.log`](evidence/steps.log)。image 的識別：

| image | 本機 Docker 的 ID | 叢集裡 pod 的 `imageID`（`kind load` 之後） | 大小 |
|---|---|---|---|
| `kp-admission:evidence-arm64` | `sha256:c258ca0d…e190c5` | `sha256:a7a02c6b…f37512` | 409,851,258 bytes |
| `kp-canonicalization:evidence-arm64` | `sha256:2951d53a…28feea8` | `sha256:1d842ad4…c082260` | 3,654,987,480 bytes |

兩個 ID 不同：`kind load` 把 image 匯出再匯入 node 的 containerd，pod 回報的是 node 上的那一份。大小是 arm64、解開後的大小（`docker image inspect` 的 `Size`，Docker 的 containerd image store）；node 上 `crictl images` 顯示的是壓縮後的 93.1 MB 與 1.04 GB。#540 報的 2.489 GB 用的是另一種量法，兩邊要比時先對齊架構與壓縮前後。

**預演（2026-12-10，commit `768d5697` 加上四個未提交的檔案）：全部通過。** 不是正式證據：admission 的 image 是用 #540 的 Dockerfile 從這個分支建的暫時 image（`kp-admission:541-dev`），因為 #540 建的 image 還沒有這張票加的三個指令。processing 的 image 是 #540 建的 `kp-canonicalization:540-arm64`。

| 驗收條件 | 結果 |
|---|---|
| `helm lint`；範例值 render | 通過（`tests/test_chart.py`） |
| Helm 3 最新版 render 一樣 | Helm 3.22.2 與 Helm 4.3.3 對範例值（30 個物件）與演練值（31 個）解析後的物件完全相同；文字上只差在 Helm 4 在每個 `---` 前多一個空行 |
| 三個反面的設定各自 render 失敗並說明原因 | 通過（Helm 3 與 4 都是）：`current` 不在 `builds`、採用的版本沒有 build、宣告的 queue 沒有 pod |
| 沒有 CRD、Ingress、hook；每個容器 non-root | 通過（`tests/test_chart.py`） |
| 每個 Deployment Ready | 通過：api ×2、dispatcher ×2、puller、查詢端點、`paper-pdf-1` 五條 queue 與 `markdown-1` 四條 queue 的 worker |
| 每個 CronJob 至少成功一次 | 通過：六個 CronJob 與 promoter；`expire` 用 `kubectl create job --from` 跑一次（`{"expired": 0, "cleaned": 0, "left": 0}`）。第一次同步的前 4 分鐘（schema 套用前）有 11 次失敗的執行，之後都成功（第 6.9 節第 7 步） |
| PDF 與 Markdown 的採用經 promoter 與確認點變成 `applied` | 通過。先只部署 Markdown（`markdown@1` 在 15:10 `applied`），再加上 PDF，也演練了「加一個 profile 版本」（`paper-pdf@1` 在 15:12 `applied`） |
| 一次性的 Job 再跑一次以 0 結束、不改任何東西 | 通過：刪掉五個 Job，用同一份 render 再 apply（Argo CD 重建缺少的物件也是這樣），跑了兩次。輸出 `{"schema": "present"}`、`{"bucket": "present", "lifecycle": "present"}`、`{"registered": [], "present": [...]}`，`set-profile` 印出和第一次相同的 `profile_seq`；[`state.sh`](state.sh) 前後的輸出完全相同 |
| quick start 從叢集外通過 | 通過：經 `127.0.0.1:18680`（`api`）與 `127.0.0.1:18681`（查詢端點）；`/healthz` 都回 `200` |
| 情境 1 到 8 與對照組 | 16 項全部通過（`ALL PASS`，驅動程式以 0 結束），PDF 與 Markdown 都有 |
| `check-config` | 用要上線的 image 驗演練值，以 0 結束；`ordering` 不合法時以 2 結束，並說明位置 |

預演那一次的 PostgreSQL 與物件儲存，是 `deps.yaml` 裡較早、沒有 PVC 的版本；SIT 用的檔另外在同一個叢集驗過：PVC 綁定成功、兩個容器都不是 root（uid 70 與 10001）、`projection` 資料庫有建立、`prepare-bucket` 跑通，pod 重建後資料表與 bucket 都還在。


## 演練中找到並修好的

- Kubernetes 的 port 名稱最長 15 個字元，`helm lint` 不檢查，API server 拒絕。`temporal-metrics` 改成 `sdk-metrics`；chart 的測試檢查每個 port 名稱。
- 原本 `KP_ADOPTION` 也算進 `api` 與 `dispatcher` 的設定 checksum，每改一次採用就會換掉它們的 pod，但它們並不讀這個值。現在 checksum 不含它。
- `deploy/check-config` 在 render 失敗時，原本會把空的文件交給 image。現在以 helm 的結束碼結束。
- CronJob 執行失敗的紀錄會一直留著（最多 3 個），讓人以為還在失敗。現在每次執行的紀錄一天後刪掉。

## 怎麼跑

需要 Docker、kind、helm、PATH 上的 `temporal`、兩個 image，以及 docling 的權重（已在 processing 的 image 裡）。processing 的 worker 跑 docling，整段在 `scripts/heavy-lock` 底下跑。

```sh
export KUBECONFIG=<scratchpad>/kp-541.kubeconfig    # 不碰 ~/.kube/config
kind create cluster --name kp-541 --kubeconfig "$KUBECONFIG" --config docs/validation/541/kind.yaml
kind load docker-image --name kp-541 <kp-admission image> <kp-canonicalization image>
kubectl apply -f docs/validation/541/deps.yaml                 # Temporal
sh docs/validation/541/secrets.sh                              # what Vault syncs at the company
kubectl apply -n kp -f deploy/sit-dependencies.yaml            # PostgreSQL and the object store, as the SIT applies them
kubectl apply -n kp -f docs/validation/541/ingress-standin.yaml
.venv/bin/python docs/validation/541/models.py &               # the model stand-in, port 18603
deploy/check-config <kp-admission image> -f docs/validation/541/values-rehearsal.yaml
helm template kp deploy/knowledge-platform -n kp -f docs/validation/541/values-rehearsal.yaml | kubectl apply -n kp -f -
```

之後照第 6.9 節第 3 到 7 步確認。要先演練只有 Markdown 的那一次，就先拿掉 `profiles.paper-pdf-1` 與 `admission.adoption.application/pdf` 再 apply；之後加回來再 apply 一次。

端到端：

```sh
temporal server start-dev --headless --port 18611 --ui-port 18612 --namespace e2e-owners &   # the owners' Temporal
.venv/bin/python docs/validation/541/driver_config.py > CONFIG
.venv/bin/python -m tools.e2e.run CONFIG --evidence docs/validation/541/evidence.json
```

一次性的 Job 重跑：

```sh
sh docs/validation/541/state.sh > before.txt
kubectl -n kp delete $(kubectl -n kp get jobs -o name | grep -E "kp-(schema|bucket|search-attributes|set-profile)-")
helm template kp deploy/knowledge-platform -n kp -f docs/validation/541/values-rehearsal.yaml | kubectl apply -n kp -f -   # recreates them, as Argo CD would
sh docs/validation/541/state.sh > after.txt && diff before.txt after.txt
```

收掉：`kind delete cluster --name kp-541 --kubeconfig "$KUBECONFIG"`，再停掉模型替身與 owner 的 Temporal。

## 和公司環境不同的地方

| 這裡 | 公司 | 交給 |
|---|---|---|
| `helm template \| kubectl apply` | Argo CD 自動同步並 prune | #137 |
| `kind load`，`pullPolicy: Never` | registry 與 `imagePullSecrets` | #137 |
| ingress 替身：NodePort，純 http，每個路由都開 | infra team 的 ingress：https，只開 `/v1/`，上傳的 body 上限、緩衝與 timeout（第 6.2 節） | #137 |
| `deploy/sit-dependencies.yaml` 的 PostgreSQL 17.10（PVC，沒有備份），一個擁有者角色連兩個 database。SIT 展示也用這個檔 | #542 的 instance，角色與連線數（第 6.9 節「資料庫」） | #78、#542 |
| 同一個檔的 RustFS 1.0.4（PVC），一組憑證給所有角色。SIT 換成公司 registry 裡有的 image | 公司的物件儲存，每個角色的憑證與權限 | #137 |
| Temporal dev server 1.9.1（CLI），namespace 由它建 | Temporal 的管理者建 namespace，確認 dynamic config | #137 |
| 假模型（#510 的固定答案），在這台機器上 | 公司的 VLM、摘要與 d3 端點與 header | #83 |
| 沒有 Istio | Istio 原生 sidecar | #137 |
| worker 的 inference 資源調低成 2 CPU / 3Gi（這台機器放不下兩個版本各一個 4 CPU 的 inference worker 加上其他 pod） | chart 預設的 4 CPU / 4Gi–5Gi（量測值，#78） | #78 |

假模型量到的處理時間不代表公司環境；公司環境的數字與 pass 的判定在 #83。

## 本機的坑

- Docker Desktop 的 `host.docker.internal` 在 pod 裡會解析成 IPv6 位址，但那個位址連不到。模型替身改用 IPv4 的 `192.168.65.254`。
- `kind load docker-image` 載不了多架構的公開 image（找不到 content digest），所以 PostgreSQL、RustFS 與 Temporal 讓 node 自己拉。`kp-*` 是單一架構，可以載入。
- 正常的啟動順序效應會自己收斂：schema Job 完成前，`dispatcher` 會因為沒有資料表結束；bucket 建好前，worker 會因為 `NoSuchBucket` 結束。
