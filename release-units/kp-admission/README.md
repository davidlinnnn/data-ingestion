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
2. 文件交付指南 `docs/design/knowledge-platform-file-upload.md`：「6.8 設定值的格式」、「6.9 第一次部署的順序與驗收」
   （九步，每一步做什麼、怎麼確認、出錯時看哪裡）、「6.10 pilot 自建的 PostgreSQL 與 MinIO」。指南寫的路徑有的在別的
   repo，見下面的對照表。
3. chart repo：`deploy/knowledge-platform/values.yaml`（每個值一行說明）與 `deploy/pilot-values.example.yaml`。
4. `kp-canonicalization` 的 `README.md`：worker 的 image 與測試、模型端點要提供什麼、`paper-pdf@1` 的狀態。
5. 部署之後：下面的「部署後怎麼測」。

Source 怎麼呼叫平台：`docs/api/source-api.md`（quick start 在第 3 節）。讀取端（Retrieval、LLM-Wiki、MCP）怎麼呼叫
authz API：`docs/api/authz-api.md`（第一次呼叫在第 3 節）。projection owner：
`docs/design/knowledge-platform-projection-owner-guide.md`。

## 建置、檢查與測試

CI 在 repo 的根目錄做（`uv` 照 `uv.lock` 建 `.venv`，`scripts/check` 用 `.venv/bin` 裡的工具）：

```sh
uv sync --frozen
scripts/check          # ruff check、ruff format --check、docs/validation 的 ruff check --select F,B、pyright
docker build --platform linux/amd64 -t kp-admission:<timestamp> .
```

- 建置參數（預設都是公開的來源）：`--build-arg PYTHON_IMAGE=...`（Debian 上的 Python 3.12）、`UV_IMAGE=...`、
  `PYPI_URL=...`（PyPI 的鏡像）。lock 裡的套件照 sha256 裝；把專案本身裝進去的 hatchling 從 `PYPI_URL` 取最新版。
  image 以 uid 10001 執行，只帶 `src/`：`tools/`、`examples/`、`tests/` 不在 image 裡。
- `uv sync --frozen` 從 `uv.lock` 記的網址下載（`files.pythonhosted.org`），不管設了哪個套件來源。只連得到鏡像的機器，
  照 Dockerfile 的做法（匯出帶 hash 的清單、從給的來源裝）建開發環境。在這個 repo 的複本裡用 `pypi.org` 代替鏡像試過：

  ```sh
  uv export --frozen --no-emit-project --format requirements-txt -o requirements.txt
  uv venv -p 3.12 .venv
  uv pip install --python .venv --no-deps --require-hashes -r requirements.txt --index-url "$PYPI_URL"
  uv pip install --python .venv --no-deps --index-url "$PYPI_URL" -e .
  rm requirements.txt
  ```

  之後 `uv run` 會再照 lock 同步一次：設 `UV_NO_SYNC=1`，或直接用 `.venv/bin/...`。
- 測試：`scripts/check --all` 起 S3 stand-in（`tests/s3/compose.yaml`）、設好 `KP_S3_*`，跑全部的 pytest；repo 要是
  git repo（`tests/test_sdk_wheel.py` 跑 `scripts/check-sdk-wheel`，它讀 `git ls-files`）。要 Docker，拉這些 image：
  `postgres:17.10-alpine` 與 `temporalio/temporal:1.9.1`（Testcontainers）、`testcontainers/ryuk:0.8.1`（Testcontainers 收拾
  容器用的；`TESTCONTAINERS_RYUK_DISABLED=true` 不起它，`RYUK_CONTAINER_IMAGE` 換別的 image）、`tests/s3/compose.yaml` 的
  `rustfs/rustfs:1.0.4`。另外要 PATH 上的 `temporal` CLI（一部分測試用它的 dev server，沒有時 Temporal 的 SDK 會去下載）。
- `scripts/test-shard N [pytest 參數]`：把測試分成 8 份，跑第 N 份，照 repo 裡的 `.test_durations` 分；不在裡面的測試算平均時間。
  它不起 S3 stand-in、不設 `KP_S3_*`，所以只用它的話每個 `s3` 測試都跳過，看起來照樣通過。CI 照 `scripts/check --all`
  做：先 `docker compose -f tests/s3/compose.yaml up -d --wait`，每一份帶 `HF_HUB_OFFLINE=1 KP_S3_ENDPOINT=http://127.0.0.1:9100
  KP_S3_BUCKET=kp-dev AWS_ACCESS_KEY_ID=kpdev AWS_SECRET_ACCESS_KEY=kpdev-secret` 跑。
- `kp-sdk` 的 wheel（`scripts/check-sdk-wheel` 讀 `git ls-files`，所以 repo 要是 git repo）：

  ```sh
  uv build --wheel sdk -o dist          # dist/kp_sdk-<version>-py3-none-any.whl
  scripts/check-sdk-wheel 3.12
  ```

## 指令

image 的 `PATH` 上有 `kp-admission`、`kp-reference-projection`、`kp-reference-projection-query`；chart 給每個容器
啟動指令（chart repo 的 `deploy/knowledge-platform/templates/`）。每個指令要什麼設定、印什麼：指南第 6 節表格的
「指令」一列與 `src/kp_admission/cli.py`。
不經 chart 手動起單一 process 或在本機開發時，環境變數的清單是根目錄的 `.env.example`（每個變數給哪個指令、必填或選填、沒設時的預設值），複製成 `.env` 填好，用 `docker run --env-file .env` 帶入。

| 指令 | chart 怎麼跑 |
|---|---|
| `kp-admission api`、`kp-admission dispatcher` | Deployment |
| `kp-admission reconcile`、`expire`、`enforce`、`declare`、`scan`、`apply-adoption --tenant <tenant>` | CronJob |
| `kp-admission apply-schema`、`prepare-bucket`、`register-search-attributes`、`set-profile` | 一次性的 Job（`set-profile` 每個 Source 一個） |
| `kp-admission apply-schema --migration <檔名>` | 選用的一次性 Job：只在 `admission.jobs.migration` 有值時（升級已在跑的資料庫） |
| `kp-admission check-config` | 不在 chart 裡：chart repo 的 `deploy/check-config` 在同步之前用 image 跑它（第 6.9 節第 2 步） |
| `kp-admission adopt`、`cancel-adoption` | 不在 chart 裡：只給本機開發與測試 |
| `kp-reference-projection`、`kp-reference-projection-query` | reference projection 的 puller 與查詢端點，各一個 Deployment |

## 指南裡在別的 repo 的路徑

| 指南寫的 | 在 |
|---|---|
| `deploy/knowledge-platform`、`deploy/knowledge-platform/values.yaml`、`deploy/pilot-values.example.yaml`、`deploy/check-config` | `knowledge-platform-chart` |
| `src/kp_canonicalization/ports/object_store.py`、`src/kp_canonicalization/families/__init__.py`、`src/kp_canonicalization/profiles/README.md` | `kp-canonicalization` |
| `docs/validation/184/storage_probe.py`、`tests/ports/test_object_store_contract.py` | `kp-canonicalization` |
| `docs/design/knowledge-platform-canonical-content-spec.md`（owner 指南與 `docs/api/source-api.md` 也連到它） | `kp-canonicalization` |
| `docs/validation/541/README.md`（第 6.9 節在本機叢集的預演） | 不在任何一個 repo；它做過的登記與驅動程式設定，寫在 `docs/validation/510/README.md` 的例子 |
| `CODING_STANDARDS.md`（第 6.9 節「順序」） | 不在任何一個 repo |
| `docs/validation/510/README.md` 自己連的 `DESIGN.md`、`real.py`、`evidence-*.json` | 不在任何一個 repo |
| 其他的 ADR（`docs/adr/`）、研究（`docs/research/`）、設計筆記與驗證紀錄（`docs/validation/` 的其他檔） | 不在任何一個 repo |
| `docs/validation/510/README.md`「本機怎麼跑」的 `tools.e2e.up` 與 `scripts/heavy-lock` | `tools/e2e/up.py` 不在任何一個 repo（它同時啟動兩個 unit）；`scripts/heavy-lock` 在 `kp-canonicalization`。部署的實例用同一頁的「對已部署的實例怎麼跑」 |

## 部署後怎麼測

| 對象 | 怎麼確認 |
|---|---|
| 一次性的 Job、Deployment、promoter、採用、CronJob、ingress | 指南第 6.9 節第 3 到 8 步各自的「怎麼確認」 |
| 從 Source 走一次 | 第 6.9 節第 9 步：quick start，預期值在它下面的表（三種情況：Source 沒有要求讀取端、讀取端還沒開始拿、讀取端在跑） |
| reference projection 的查詢端點 | 下面 |
| 物件儲存 | 哪個 bucket、誰建、用哪組憑證：第 6.9 節第 1 步。這個 repo 的契約測試在下面；探測程式與另一個契約測試在 `kp-canonicalization` 的 README「現場驗證」 |
| search attribute 與 `worker-probes/` 的生命週期規則 | 第 6.9 節第 3 步的 Job log 之外，直接查：下面 |
| worker 的回報 token | 下面 |
| `/docs`、`/redoc` | 下面 |
| worker、Temporal（priority 與 routing 檢查）、模型端點、inference worker | `kp-canonicalization` 的 README「現場驗證」 |
| 端到端（Source 加兩個 owner，PDF 與 Markdown，情境 1 到 8 與對照組） | `docs/validation/510/README.md` 的「對已部署的實例怎麼跑」：驅動程式在哪裡跑、要連到什麼、要登記的值與 `CONFIG.json` 的例子。只在測試環境跑得了，PROD 怎麼驗收見那一節的「只在測試環境」 |

**查詢端點。** chart 只給它 ClusterIP 的 Service `<release>-projection-query`（`http` port，預設 8080），所以 `<query>`
要從叢集網路裡連，或經 port-forward（現場清單）。token 是 `referenceProjection.queryUsers` 裡某個 SHA-256 的原文：

```sh
curl -fsS http://<query>/healthz
curl -fsS -X POST http://<query>/v1/entries:search -H "authorization: Bearer $QUERY_TOKEN" \
  -H 'content-type: application/json' -d '{"query": "<文件裡的一個詞>", "limit": 10}'
```

回答是 `{"results": [...]}`，每筆帶 `document_uid`、`resource_id`、`stale`、`snippet` 等；`latest_only: true` 不回 `stale` 的結果。
token 不對是 `401`；平台給不出授權決定或資料庫讀不到是 `503`。查詢只讀 puller 建的資料表，puller 第一次啟動前每個查詢都失敗。

**物件儲存。** 測試 bucket、環境變數（`KP_S3_*`、`AWS_*`）、為什麼要 `-m s3 -rs`、checksum 錯誤時怎麼做，寫在
`kp-canonicalization` 的 README「現場驗證」的「物件儲存」，用同一組環境變數在這個 repo 的根目錄跑：

```sh
.venv/bin/pytest -m s3 -rs tests/admission/test_storage_contract.py
```

預期 `11 passed, 1 skipped, 11 deselected`，唯一的 skip 是 `only S3 has buckets`；沒設 `KP_S3_ENDPOINT` 時 12 個都是 skipped
（原因寫 `KP_S3_ENDPOINT not set`），就是沒測到。它在測試 bucket 的 `documents/` 底下留下物件，
bucket 不存在時建它（要 `s3:CreateBucket`）。

**search attribute 與生命週期規則。** 第 6.9 節第 3 步的 `search-attributes` 與 `bucket` Job 做的，直接查：

```sh
temporal operator search-attribute list --address <temporal.address> --namespace <temporal.namespace> \
  | grep -E 'DocumentUid|SourceRevisionId|TraceId'
.venv/bin/python -c 'import boto3, os; print(boto3.client("s3", endpoint_url=os.environ["KP_S3_ENDPOINT"]).get_bucket_lifecycle_configuration(Bucket=os.environ["KP_S3_BUCKET"])["Rules"])'
```

第一個印三行，每行是名稱與 `Keyword`（少一個時每個 workflow 都啟動不了）。第二個要 `KP_S3_BUCKET` 是正式的 bucket、憑證是
`bucket` Job 那一組（讀生命週期要 `s3:GetLifecycleConfiguration`），印出的規則裡有一條 `'ID': 'worker-probes'`、
`'Filter': {'Prefix': 'worker-probes/'}`、`'Expiration': {'Days': 1}`、`'Status': 'Enabled'` 的；沒有任何規則時是
`NoSuchLifecycleConfiguration` 的錯誤：`bucket` Job 沒跑完，看它的 log。

**worker 的回報 token。** 採用的測試 workflow 與每個 request 的狀態回報都用它（`workers.reportToken`，它的 SHA-256 登記在
`pipelines` 的 canonical processing 那一項）。`/report/` 不經過 ingress，從叢集網路裡或經 port-forward 打 Service
`<release>-api`。`chk_` 開頭的 request ID 是採用的測試 workflow 的，平台不記錄它，所以這個呼叫什麼都不改：

```sh
curl -sS -o /dev/null -w '%{http_code}\n' -X POST "http://<api>/report/v1/requests/chk_onsite/status-reports" \
  -H "authorization: Bearer $REPORT_TOKEN" -H 'content-type: application/json' \
  -d '{"request_id": "chk_onsite", "attempt_id": "onsite", "seq": 1, "stages_version": "onsite", "stage": "prepare", "state": "running", "progress": null, "message": "", "method_version": "onsite", "manifest_ref": null, "observed_at": "2026-01-01T00:00:00Z", "error": null}'
```

`202` 是對的。`401`：這把 token 的 SHA-256 不在 `pipelines`（或算 digest 時多了換行）；`403`：它登記成讀取端，不是 canonical processing。

**`/docs`、`/redoc`。** 這兩頁的 script 從公開的 CDN 載入（FastAPI 的預設：兩頁都從 `cdn.jsdelivr.net`），瀏覽器連不到外部網站時
頁面是空白的，平台本身沒有問題。API 的規格不受影響：`api` 的 `/openapi.json`、這個 repo 的 `docs/api/openapi-v1.json` 與
`docs/api/source-api.md`。

## 現場清單

整理自建 image 與部署時給現場的兩份交接（#540、#541）。

### 開始前先問

| 項目 | 為什麼 |
|---|---|
| 公司的 Temporal 要不要 TLS 或驗證 | 程式只用 `TEMPORAL_ADDRESS`、`TEMPORAL_NAMESPACE` 連線，不加密、不帶憑證（指南第 6.8 節）；要的話程式要先改 |
| Temporal：位址、server 版本、誰建 namespace | 填 `temporal.address`、`temporal.namespace`。server 要 1.31 以上；namespace 由 Temporal 的管理者建，dynamic config 的 `matching.useNewMatcher` 不是 `false`（指南第 6.9 節「Temporal」） |
| Temporal：task queue 的 partition 數 | 每個 task queue 一個 partition：`matching.numTaskqueueReadPartitions=1` 與 `matching.numTaskqueueWritePartitions=1`，可以只對平台的 namespace 設。理由、少了它的後果與怎麼設：指南第 6.9 節「Temporal」。用這兩個 key 問 Temporal 的管理者 |
| Temporal：和別人共用一個 server 時 | namespace 只放這個平台的 Worker Deployment：promoter 會退役不在 `profiles` 上的（`values.yaml` 的 `temporal.namespace`）。要驗證的話，平台用的身分要能註冊與列出 search attribute（`search-attributes` Job）、列出與描述 Worker Deployment 和它的版本、設 current version、刪除版本與 deployment（promoter、`apply-adoption`），以及啟動 workflow |
| 模型端點（VLM、摘要、d3）的位址、key、header 與模型名稱 | `inference.<queue>.baseUrl` 與它的 Secret（選填的 `api-key`、`headers`），只掛到那一種 worker；d3 要在 `{baseUrl}/v1/systemone`。每個服務實際接受的模型名稱（服務端的模型名稱）：和 Processing Profile 檔送的不同時，寫在 `profiles.<版本>.models`（`vlm`、`summary`、`d3`，每個版本各一份），變成那個版本那一種 worker 的 `KP_<SERVICE>_MODEL`；它不進 reuse key。d3 只能是同一個模型、同一個 revision 的另一個名稱。關掉 d3 是新的 Processing Profile 版本，沒有設定可以關。VLM 或 d3 的名稱不對或端點缺了的話那個格式不會被採用；摘要的不會擋住採用（採用前的測試頁太短，不呼叫摘要服務），要到第一份有 500 字元以上段落的文件才失敗，所以採用之後送一份這樣的文件確認（用哪個 Source、怎麼收：指南第 6.9 節第 6 步；失敗了怎麼查、要不要重送：第 9 步「結果不如預期時」）。細節在 `kp-canonicalization` 的 README「模型端點要提供什麼」 |
| 公司的 d3 服務是不是 `vllm-sr/d3-mini` 的 revision `bd0090dd758d32ba59ef5c749910a8e87fc4391f` | 填 `profiles.<版本>.models` 的 `d3` 之前先問提供服務的團隊。`d3-check` 的校準與門檻只對這個 revision 成立，每筆結果也照樣記這個模型與 revision；不是的話不要用名稱指過去（結果照樣產生，判定卻不可信，紀錄上看不出來），要先出新的 `d3-check` 版本與新的 Processing Profile 版本 |
| 對外的 https origin 與 ingress | `admission.publicUrl`，也是 SDK 與端到端驅動程式用的位址。ingress 只開 `/v1/`，上傳路徑放寬 body 上限、關閉緩衝、放寬 timeout（指南第 6.2 節、第 6.9 節第 8 步） |
| registry 與 Secret 同步（Vault）的路徑 | `image.*`、`imagePullSecrets`、`promoter.tag`：tag 照公司的 `<release unit>:<timestamp>`，`promoter.tag` 用最新的。values 引用的每個 Secret（指南第 6.9 節「平台的設定」）；SIT 另有 `kp-sit-postgres`，`kp-storage` 兼作物件儲存的 root 憑證 |
| 開發環境：套件與 Python 從哪裡來 | CI 的檢查、測試、探測程式與端到端驅動程式都從 `uv sync --frozen` 開始，它從 `uv.lock` 記的網址下載（這個 repo：`files.pythonhosted.org`；`kp-canonicalization` 另有 `download.pytorch.org` 與 `download-r2.pytorch.org`）。只連得到鏡像時，照上面「建置、檢查與測試」的另一種做法。Python 3.12：機器上沒有時 `uv` 會去下載。`scripts/check` 的 pyright 第一次執行時用 npm 下載 pyright 本體（`npm install pyright@<version>`，放在使用者的快取），要 Node.js 與連得到 npm registry 或它的鏡像 |
| 叢集端的確認從哪裡跑 | 第 6.9 節的確認要 `kubectl get`、`kubectl logs`、`kubectl create job --from`，連得到 Temporal frontend 的 `temporal` CLI，以及到 ClusterIP Service 的 `curl`（查詢端點）：從哪台機器、用 `kubectl port-forward`（測試環境准用，PROD 不准，使用者 2026-12-11）或一台在叢集網路裡的機器 |
| 端到端的驅動程式怎麼連到叢集裡的 `api` 與查詢端點 | `kubectl port-forward` 在測試環境准用、PROD 不准（使用者 2026-12-11）；在 Istio 底下通不通。`api` 會收到兩種 `Host`：Source 的呼叫帶 `platform_url` 的主機，兩個 owner 的帶 `local_http` 的主機。兩個 owner 的 Temporal：PATH 上有沒有 `temporal` CLI，或另一個 namespace |
| Istio 與 Job | 指南第 6 節表格「Mesh sidecar」一列：沒有 native sidecar 時，CronJob 與 Job 的 pod 可能因為 sidecar 不退出而結束不了。chart 只有一個給每個 pod 的 `podAnnotations`，不能只對 Job 關掉注入：問叢集是不是 native sidecar |
| Argo CD 的 Application | chart repo 與部署 repo 的 values 怎麼合在一個 Application、release 名稱（Service 叫 `<release>-api` 等）、namespace，由公司決定；這些 repo 只要求開 `syncPolicy.automated.prune`（指南第 6.9 節第 3 步） |
| 跑測試的機器 | Docker 與它拉得到的 image：`kp-admission` 的測試要 `postgres:17.10-alpine`、`temporalio/temporal:1.9.1`、`testcontainers/ryuk:0.8.1`、`rustfs/rustfs:1.0.4`；`kp-canonicalization` 的要 `rustfs/rustfs:1.0.4`。兩邊都要 `temporal` CLI；`kp-canonicalization` 另外要權重 |

### 建 image 與 repo

| 項目 | 影響 | 開發機上的預設 |
|---|---|---|
| base image 的來源：Debian 上的 Python 3.12，與 uv 的 image | `PYTHON_IMAGE`、`UV_IMAGE` | Docker Hub 的 `python:3.12-slim-bookworm`、`ghcr.io/astral-sh/uv:0.11.14` |
| Python 套件的來源：PyPI 與 PyTorch CPU 版的鏡像 | `PYPI_URL`、`TORCH_URL`（只有 worker） | `pypi.org`、`download.pytorch.org/whl/cpu` |
| Debian 套件的來源 | worker 的 image 用 apt 裝 `libgl1`、`libglib2.0-0`、`libxcb1`。`DEBIAN_URL`、`DEBIAN_SECURITY_URL` 是 `deb.debian.org/debian` 與 `deb.debian.org/debian-security` 的鏡像，各換掉 base image 的 `debian.sources` 裡那一行。給了任一個時，apt 讀不到任何一個來源就建置失敗（`apt-get update --error-on=any`；不給時照 base image 的預設，連不到的來源只印警告）。網址不能含 `&`、`|` 或反斜線；它留在 image 的 sources 檔與建置紀錄裡，不能帶帳密。鏡像的 TLS 憑證與套件簽章怎麼驗，在現場確認 | 不給：base image 本來的來源，`deb.debian.org` |
| 節點的 CPU 架構 | `--platform`；公司機器是 Ubuntu VM，多半是 `linux/amd64`，用 `uname -m` 或 `kubectl get nodes -o wide` 確認 | `linux/amd64` 與 `linux/arm64` 都建過 |
| 公司 CI 的建置工具 | Dockerfile 只用一般的寫法；`--platform` 是 docker 的參數，其他工具有各自的寫法 | Docker 29 與 BuildKit |
| 一個 repo 能不能出 image 再加 wheel | 不行的話，`kp-sdk` 的 wheel 在開發機建好，手動交給 owner 團隊 | |
| pipeline 再拉一次時，公司加的 CI 設定檔會不會被蓋掉 | 會的話，GitLab 可以把 CI 設定檔指到另一個 project | |
| 公司的 CI 設定檔的路徑（放在內部拉進來的那一份） | 拆分時 `--ci-file` 的值 | `.gitlab-ci.yml` |
| 公司的 CI 有沒有保留建置快取 | 有的話，只改程式碼的發布只多一層約 1.6 MB；每次從零建的話，套件與權重那兩層也可能換新 | |
| GitLab 與 pipeline 有沒有 repo 或單檔大小的上限 | `kp-canonicalization` 約 400 MB，最大的單檔 45 MiB | |

### 部署

上面「先問」以外的：

| 項目 | 填在哪 | 說明 |
|---|---|---|
| Argo CD 的版本與它內建的 Helm | — | chart 由 Argo CD render；Helm 3.22.2 與 4.3.3 render 出的物件相同，用公司 Argo CD 內建的那一版再 render 一次範例值 |
| Kubernetes 版本 | — | 本機的預演用 1.34.3 |
| 部署的身分 | `deployment: pilot`、`tenant` | `deployment` 不是 `pilot` 時，`api` 拒絕以 allow-all 授權啟動 |
| SIT 的 PostgreSQL 與物件儲存的 image、StorageClass | chart repo 的 `deploy/sit-dependencies.yaml`：兩個 image 與兩個 PVC 的 `storageClassName` | |
| SIT 的物件儲存換成別的產品時 | chart repo 的 `deploy/sit-dependencies.yaml` 的物件儲存那一段 | 環境變數名稱、uid、資料路徑與 health 的路徑都和 RustFS 不同，這一段要跟著改；最省事的是把同一個 RustFS image 帶進公司的 registry |
| SIT 的 volume 在 NFS 上的寫入權 | 兩個 PVC | `fsGroup` 在 NFS 上不一定生效；uid 70（PostgreSQL）與 10001（物件儲存）要能寫它們的 volume。PostgreSQL 放在 NFS 上能不能用，問 infra 有沒有 block storage 的 StorageClass |
| SIT 的平台用物件儲存的 root 憑證 | `kp-storage` | 平台的各角色和物件儲存共用同一組 root 憑證；SIT 展示可以接受，pilot release 之前換成各角色自己的帳號 |
| 每把 credential 的 SHA-256 | `admission.credentials`、`pipelines`、`pepCredentials`、`referenceProjection.queryUsers` | 原文只放 Vault |
| `KP_CANONICALIZATION_SETTINGS` | `profiles.<版本>.settings` | 照公司的模型設；一個版本一份，給到別的 family 的 worker 以 2 結束 |
| Istio sidecar 的資源 | `podAnnotations` | 例如 `sidecar.istio.io/proxyCPU`；pilot 的值在現場定 |
| 各容器的資源 | `admission.*.resources`、`workers.queues.*.resources` | inference 是量測值（4 CPU、4–5 GiB）；其餘是暫定值 |
| CD 的 pipeline 跑 chart repo 的 `deploy/check-config` | pipeline 設定 | 在 Argo CD 同步之前，用要上線的 admission image 跑；要 helm、docker 與 python3 |

chart 沒有做、還是現場的事：Temporal 的 namespace 與 dynamic config、ingress、告警規則、PodDisruptionBudget。

### SIT：從範例值開始時要改的

從 chart repo 的 `deploy/pilot-values.example.yaml` 開始寫、PostgreSQL 與物件儲存用 `deploy/sit-dependencies.yaml` 時：

- `storage.credentialsSecretByRole`：範例給 bucket Job 指了 `kp-storage-owner`，SIT 沒有這個 Secret，那個 Job 的 pod 起不來。
  拿掉這一項（每個角色都用 `storage.credentialsSecret` 的 `kp-storage`，本機的預演就是這樣），或另外同步一個有
  `AWS_ACCESS_KEY_ID`、`AWS_SECRET_ACCESS_KEY` 的 `kp-storage-owner`。
- `storage.endpoint: http://kp-sit-s3:9000`：SIT 的物件儲存是純 http、ClusterIP 的 Service。
- 資料庫 URL 的 Secret（`database.url` 與 `database.ownerUrl` 指的、`referenceProjection.databaseUrl` 指的）照
  chart repo 的 `deploy/sit-dependencies.yaml` 開頭寫的格式自己建：`postgresql://kp:<password>@kp-sit-postgres:5432/admission` 與
  `.../projection`。SIT 的 PostgreSQL 沒有設定 TLS，URL 不帶 `sslmode`（指南第 6.8 節的例子帶 `sslmode=verify-full`）。
- Vault 另外同步 `kp-sit-postgres`（key `password`）與 `kp-storage`（物件儲存的 root 憑證）；其餘的值和 pilot 一樣填。
