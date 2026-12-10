# kp-admission

Knowledge Platform 的 admission：平台 API（`api`）、dispatcher、CronJob 與一次性的 Job、reference projection，
以及給 Source 與 projection owner 用的 `kp-sdk`。這個 repo 是發布出來的產物，不在這裡開發；來源的 commit 記在
`SOURCE.md`。現場改了程式或文件，當天帶回來源的 repo，否則下一次發布會蓋掉它；發布不動產物 repo 裡公司的 CI 設定檔
（公司的 pipeline 再拉一次時會不會蓋掉它，在現場清單）。

三個 repo 一起用；三個 `SOURCE.md` 應該記著同一個來源 commit：

| repo | 內容 | 入口 |
|---|---|---|
| `kp-admission` | 這個。image `kp-admission`；文件交付指南（部署步驟）、Source API 文件、端到端流程的驅動程式 | 這份 |
| `kp-canonicalization` | 每個 Processing Profile 版本的 processing worker 與 promoter，image `kp-canonicalization`（帶模型權重）；物件儲存的探測程式 | 它的 `README.md` |
| `knowledge-platform-chart` | Helm chart、pilot 的範例值、`deploy/check-config`、SIT 用的 PostgreSQL 與物件儲存 | 它的 `README.md` |

## 先讀什麼

1. 這份的「現場清單」：開始前先問的事。
2. 文件交付指南 `docs/design/knowledge-platform-file-upload.md`：第 6.8 節（設定值的格式）、第 6.9 節（第一次部署的九步，
   每一步做什麼、怎麼確認、出錯時看哪裡）、第 6.10 節（pilot 自建的 PostgreSQL 與物件儲存）。指南寫的路徑有的在別的 repo，
   見下面的對照表。
3. chart repo：`deploy/knowledge-platform/values.yaml`（每個值一行說明）與 `deploy/pilot-values.example.yaml`。
4. `kp-canonicalization` 的 `README.md`：worker 的 image 與測試、模型端點要提供什麼、`paper-pdf@1` 的狀態。
5. 部署之後：下面的「部署後怎麼測」。

Source 怎麼呼叫平台：`docs/api/source-api.md`（quick start 在第 3 節）。projection owner：
`docs/design/knowledge-platform-projection-owner-guide.md`。

## 建置、檢查與測試

CI 在 repo 的根目錄做（`uv` 照 `uv.lock` 建 `.venv`，`scripts/check` 用 `.venv/bin` 裡的工具）：

```sh
uv sync --frozen
scripts/check                                             # ruff check、ruff format --check、pyright
docker build --platform linux/amd64 -t kp-admission:<timestamp> .
```

- 建置參數（預設都是公開的來源）：`--build-arg PYTHON_IMAGE=...`（Debian 上的 Python 3.12）、`UV_IMAGE=...`、
  `PYPI_URL=...`（PyPI 的鏡像）。lock 裡的套件照 sha256 裝；把專案本身裝進去的 hatchling 從 `PYPI_URL` 取最新版。
  image 以 uid 10001 執行，只帶 `src/`：`tools/`、`examples/`、`tests/` 不在 image 裡。
- 測試：`scripts/check --all` 起 S3 stand-in（`tests/s3/compose.yaml`，RustFS）、設好 `KP_S3_*`，跑全部的 pytest。
  要 Docker（Testcontainers 另外拉 `postgres:17.10-alpine`）與 PATH 上的 `temporal` CLI（`network` 標記的測試用它的
  dev server，沒有時 Temporal 的 SDK 會去下載）。
- `scripts/test-shard N [pytest 參數]`：把測試分成 8 份，跑第 N 份，照 repo 裡的 `.test_durations` 分；不用別的檔，
  不在裡面的測試算平均時間。
- `kp-sdk` 的 wheel（`scripts/check-sdk-wheel` 讀 `git ls-files`，所以 repo 要是 git repo）：

  ```sh
  uv build --wheel sdk -o dist          # dist/kp_sdk-<version>-py3-none-any.whl
  scripts/check-sdk-wheel 3.12
  ```

## 指令

image 的 `PATH` 上有 `kp-admission`、`kp-reference-projection`、`kp-reference-projection-query`；chart 給每個容器
啟動指令（chart repo 的 `deploy/knowledge-platform/templates/`）。每個指令要什麼設定、印什麼：指南第 6 節表格的
「指令」一列與 `src/kp_admission/cli.py`。

| 指令 | chart 怎麼跑 |
|---|---|
| `kp-admission api`、`kp-admission dispatcher` | Deployment |
| `kp-admission reconcile`、`expire`、`enforce`、`declare`、`scan`、`apply-adoption --tenant <tenant>` | CronJob |
| `kp-admission apply-schema`、`prepare-bucket`、`register-search-attributes`、`set-profile` | 一次性的 Job（`set-profile` 每個 Source 一個） |
| `kp-admission check-config` | 不在 chart 裡：`deploy/check-config` 在同步之前用 image 跑它（第 6.9 節第 2 步） |
| `kp-admission adopt`、`cancel-adoption` | 不在 chart 裡：只給本機開發與測試 |
| `kp-reference-projection`、`kp-reference-projection-query` | reference projection 的 puller 與查詢端點，各一個 Deployment |

## 指南裡在別的 repo 的路徑

| 指南寫的 | 在 |
|---|---|
| `deploy/knowledge-platform`、`deploy/knowledge-platform/values.yaml`、`deploy/pilot-values.example.yaml`、`deploy/check-config` | `knowledge-platform-chart` |
| `src/kp_canonicalization/ports/object_store.py`、`src/kp_canonicalization/families/__init__.py`、`src/kp_canonicalization/profiles/README.md` | `kp-canonicalization` |
| `docs/validation/184/storage_probe.py`、`tests/ports/test_object_store_contract.py` | `kp-canonicalization` |
| `docs/design/knowledge-platform-canonical-content-spec.md`（owner 指南也連到它） | `kp-canonicalization` |
| `docs/validation/541/README.md`（第 6.9 節在本機叢集的預演） | 不在任何一個 repo；它做過的登記與驅動程式設定，寫在 `docs/validation/510/README.md` 的例子 |
| 其他的 ADR（`docs/adr/`）、研究（`docs/research/`）、設計筆記與驗證紀錄（`docs/validation/` 的其他檔） | 不在任何一個 repo |
| `docs/validation/510/README.md`「本機怎麼跑」的 `tools.e2e.up` 與 `scripts/heavy-lock` | `tools/e2e/up.py` 不在任何一個 repo（它同時啟動兩個 unit）；`scripts/heavy-lock` 在 `kp-canonicalization`。部署的實例用同一頁的「對已部署的實例怎麼跑」 |

## 部署後怎麼測

| 對象 | 怎麼確認 |
|---|---|
| 一次性的 Job、Deployment、promoter、採用、CronJob、ingress | 指南第 6.9 節第 3 到 8 步各自的「怎麼確認」 |
| 從 Source 走一次 | 第 6.9 節第 9 步：quick start，預期值在它下面的表。見下面「quick start 的 `readiness`」 |
| reference projection 的查詢端點 | 下面 |
| 物件儲存 | 下面；第 6.9 節第 1 步與第 6.10 節的驗收 |
| 端到端（Source 加兩個 owner，PDF 與 Markdown，情境 1 到 8 與對照組） | `docs/validation/510/README.md` 的「對已部署的實例怎麼跑」：驅動程式在哪裡跑、要連到什麼、要登記的值與 `CONFIG.json` 的例子 |

**quick start 的 `readiness`。** 第 9 步的表寫 `readiness` 是 `canonical_ready`、`serving` 每一列是 `not_ready`：
那是 Source 要求的讀取端還沒開始拿文件的時候。Source 沒有要求讀取端時，request 是 `succeeded`、`readiness` 是
`canonical_ready`、`serving` 是空的。pilot 的範例值開了 reference projection，`km` 要求 `retrieval`：puller 在跑時，
它寫完那份文件之後 request 是 `succeeded`、那一列 `served`，`readiness` 是 `ready`、`serving` 那一列是 `ready`。

**查詢端點。** chart 只給它 ClusterIP 的 Service `<release>-projection-query`（`http` port，預設 8080）。token 是
`referenceProjection.queryUsers` 裡某個 SHA-256 的原文：

```sh
curl -fsS http://<query>/healthz
curl -fsS -X POST http://<query>/v1/entries:search -H "authorization: Bearer $QUERY_TOKEN" \
  -H 'content-type: application/json' -d '{"query": "<文件裡的一個詞>", "limit": 10}'
```

回答是 `{"results": [...]}`，每筆帶 `document_uid`、`resource_id`、`stale`、`snippet` 等；`latest_only: true` 不回 `stale` 的結果。
token 不對是 `401`；平台給不出授權決定或資料庫讀不到是 `503`。查詢只讀 puller 建的資料表，puller 第一次啟動前每個查詢都失敗。

**物件儲存。** 都在開發環境跑（repo 的根目錄、`uv sync --frozen` 之後），`KP_S3_ENDPOINT`、`KP_S3_BUCKET`、
`AWS_ACCESS_KEY_ID`、`AWS_SECRET_ACCESS_KEY` 指向同一個物件儲存上另開的測試 bucket，不用正式的（第 6.10 節）：

```sh
.venv/bin/python docs/validation/184/storage_probe.py                          # kp-canonicalization：exit 0
.venv/bin/pytest -m s3 -rs tests/ports/test_object_store_contract.py           # kp-canonicalization
.venv/bin/pytest -m s3 -rs tests/admission/test_storage_contract.py            # kp-admission
```

- 探測程式不建 bucket，`KP_S3_BUCKET` 要已存在；它寫在 `probe184/` 底下，跑完刪掉。缺一項必要的行為時 exit 1，
  印出 `MISSING` 的那一行。
- 兩個契約測試檔的每個測試各有 fake 與 S3 兩份。**沒設 `KP_S3_ENDPOINT` 時 S3 那一份全部跳過，fake 那一份照樣通過，
  看起來像全過。** 用 `-m s3 -rs` 只跑 S3 那一份：要全部通過、0 個 skipped。測試會建不存在的 bucket，並在裡面留下
  物件（worker 的在 `contract-test/`，admission 的在 `documents/`），跑完把測試 bucket 刪掉。

## 現場清單

原本在票上（#540 與 #541 給 #137 的交接），這裡是發布當下（2026-12-11）的複本。

### 開始前先問

| 項目 | 為什麼 |
|---|---|
| 公司的 Temporal 要不要 TLS 或驗證 | 程式只用 `TEMPORAL_ADDRESS`、`TEMPORAL_NAMESPACE` 連線，不加密、不帶憑證（指南第 6.8 節）；要的話程式要先改 |
| Temporal server 的版本；誰建 namespace | server 要 1.31 以上；namespace 由 Temporal 的管理者建，dynamic config 的 `matching.useNewMatcher` 不是 `false`（指南第 6.9 節「Temporal」）；#541 的交接另記「partition 數設為 1」 |
| 模型端點（VLM、摘要、d3）的位址、key 與 header | `inference.<queue>.baseUrl` 與它的 Secret（選填的 `api-key`、`headers`），只掛到那一種 worker；端點要提供什麼見 `kp-canonicalization` 的 README |
| 對外的 https origin 與 ingress | `admission.publicUrl`，也是 SDK 與端到端驅動程式用的位址。ingress 只開 `/v1/`，上傳路徑放寬 body 上限、關閉緩衝、放寬 timeout（指南第 6.2 節、第 6.9 節第 8 步） |
| registry 與 Secret 同步（Vault）的路徑 | `image.*`、`imagePullSecrets`；values 引用的每個 Secret（指南第 6.9 節「平台的設定」） |
| 端到端的驅動程式怎麼連到叢集裡的 `api` 與查詢端點 | `kubectl port-forward` 准不准用、在 Istio 底下通不通（送到 `local_http` 的呼叫帶 `platform_url` 的 `Host`），或改用一台在叢集網路裡的機器；兩個 owner 的 Temporal：PATH 上有沒有 `temporal` CLI，或另一個 namespace |
| 跑測試的機器 | Docker 與它拉得到的 image（`postgres:17.10-alpine`、`tests/s3/compose.yaml` 的 RustFS）、`temporal` CLI；`kp-canonicalization` 的測試另外要權重 |

### 建 image 與 repo（#540）

| 項目 | 影響 | 開發機上的預設 |
|---|---|---|
| base image 的來源：Debian 上的 Python 3.12，與 uv 的 image | `PYTHON_IMAGE`、`UV_IMAGE` | Docker Hub 的 `python:3.12-slim-bookworm`、`ghcr.io/astral-sh/uv:0.11.14` |
| Python 套件的來源：PyPI 與 PyTorch CPU 版的鏡像 | `PYPI_URL`、`TORCH_URL`（只有 worker） | `pypi.org`、`download.pytorch.org/whl/cpu` |
| Debian 套件的來源 | worker 的 image 用 apt 裝 `libgl1`、`libglib2.0-0`、`libxcb1`；Dockerfile 沒有換 apt 來源的參數，連不到 Debian 的來源時，base image 要先帶著它們或設好鏡像 | `deb.debian.org` |
| 節點的 CPU 架構 | `--platform`；用 `uname -m` 或 `kubectl get nodes -o wide` 確認 | `linux/amd64` 與 `linux/arm64` 都建過 |
| 公司 CI 的建置工具 | Dockerfile 只用一般的寫法；`--platform` 是 docker 的參數，其他工具有各自的寫法 | Docker 29 與 BuildKit |
| 一個 repo 能不能出 image 再加 wheel | 不行的話，`kp-sdk` 的 wheel 在開發機建好，手動交給 owner 團隊 | |
| pipeline 再拉一次時，公司加的 CI 設定檔會不會被蓋掉 | 會的話，GitLab 可以把 CI 設定檔指到另一個 project | |
| 公司的 CI 設定檔的路徑 | 拆分時 `--ci-file` 的值 | `.gitlab-ci.yml` |
| 公司的 CI 有沒有保留建置快取 | 有的話，只改程式碼的發布只多一層約 1.6 MB；每次從零建的話，套件與權重那兩層也可能換新 | |
| GitLab 與 pipeline 有沒有 repo 或單檔大小的上限 | `kp-canonicalization` 約 400 MB，最大的單檔 45 MiB | |

### 部署（#541）

上面「先問」以外的：

| 項目 | 填在哪 | 說明 |
|---|---|---|
| Argo CD 的版本與它內建的 Helm | — | chart 由 Argo CD render；Helm 3.22.2 與 4.3.3 render 出的物件相同，用公司 Argo CD 內建的那一版再 render 一次範例值 |
| Kubernetes 版本 | — | 本機的預演用 1.34.3 |
| 部署的身分 | `deployment: pilot`、`tenant` | `deployment` 不是 `pilot` 時，`api` 拒絕以 allow-all 授權啟動 |
| SIT 的 PostgreSQL 與物件儲存的 image、StorageClass | chart repo 的 `deploy/sit-dependencies.yaml`：兩個 image 與兩個 PVC 的 `storageClassName` | |
| SIT 的物件儲存換成別的產品時 | `deploy/sit-dependencies.yaml` 的物件儲存那一段 | 環境變數名稱、uid、資料路徑與 health 的路徑都和 RustFS 不同，這一段要跟著改；最省事的是把同一個 RustFS image 帶進公司的 registry |
| SIT 的 volume 在 NFS 上的寫入權 | 兩個 PVC | `fsGroup` 在 NFS 上不一定生效；uid 70（PostgreSQL）與 10001（物件儲存）要能寫它們的 volume。PostgreSQL 放在 NFS 上能不能用，問 infra 有沒有 block storage 的 StorageClass |
| SIT 的平台用物件儲存的 root 憑證 | `kp-storage` | 平台的各角色和物件儲存共用同一組 root 憑證；SIT 展示可以接受，pilot release 之前換成各角色自己的帳號 |
| 每把 credential 的 SHA-256 | `admission.credentials`、`pipelines`、`pepCredentials`、`referenceProjection.queryUsers` | 原文只放 Vault |
| `KP_CANONICALIZATION_SETTINGS` | `profiles.<版本>.settings` | 照公司的模型設；一個版本一份，給到別的 family 的 worker 以 2 結束 |
| Istio sidecar 的資源 | `podAnnotations` | 例如 `sidecar.istio.io/proxyCPU`；pilot 的值在現場定 |
| 各容器的資源 | `admission.*.resources`、`workers.queues.*.resources` | inference 是量測值（4 CPU、4–5 GiB）；其餘是暫定值 |
| CD 的 pipeline 跑 `deploy/check-config` | pipeline 設定 | 在 Argo CD 同步之前，用要上線的 admission image 跑；要 helm、docker 與 python3 |

chart 沒有做、還是現場的事：Temporal 的 namespace 與 dynamic config、ingress、告警規則、PodDisruptionBudget。
