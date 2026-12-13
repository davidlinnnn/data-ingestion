# #510：端到端驗證流程

一份 PDF 與一份 Markdown 從送件走到三個讀取端回報完成，涵蓋 projection owner 的八個使用情境；#588 加上時間線與過程中的情境 9 到 16
（處理中重送、送新版、刪除，owner 沉默，Source 讀內容）。
判定條件、對照組與做法的理由在[設計筆記](DESIGN.md)（情境 1 到 8 使用者 2026-12-09 確認；9 到 16 在 §9，預期值都附規格的出處）。

**結果（2026-12-13，本機，commit `e9eb93c9`，假模型端點）：情境 1 到 16 全部通過（預設的 23 項加情境 16 的 2 項，25 項）；
三個對照組都如預期；跑出來的結果沒有和規格不符的。** 證據：[`evidence-fake.json`](evidence-fake.json)。
它取代 2026-12-10 在 `63bc5df8` 上只跑情境 1 到 8 的那一次，以及更早的幾次。

同一支驅動程式對第二個實例（另一組 port，分開啟動）跑情境 1、對照組與 `--files` 的那一次是在 `5ea13435` 上，這次沒有重跑：
[`evidence-second-instance.json`](evidence-second-instance.json)。

**真模型的一次（commit `14440544`，不含 #529；之後沒有重跑）：一篇論文與一份 Markdown 操作手冊都走到
reference projection 回報 `served`，50.12 秒。** 見下面「真模型的一次」；證據：[`evidence-real.json`](evidence-real.json)。

這是流程本身的驗證。公司環境的數字與 pass 的判定在 #83；用假模型量到的處理時間不代表公司環境。

## 本機怎麼跑

需要 Docker、PATH 上的 `temporal`，以及 docling 的權重（`uv run scripts/fetch-models`）。

```sh
scripts/heavy-lock e2e -- .venv/bin/python -m tools.e2e.up --run --evidence OUT.json
```

一個指令：啟動整套、跑預設的情境、收掉。約 4 分鐘（情境 15 與對照組在背景跑，各要一分多鐘）。結束碼 0 表示每個情境通過、每個對照組如預期。
預設是 `--scenarios 1,3,6,7,8,9,11,12,13,14,15,control`，輸出 23 項（情境 1、2、5、6、7、8 各兩種格式，3、4 混合，
9 到 15 各一項，兩個對照組）。情境 16 要一把有 `read` 的憑證，所以不在預設裡：本機的 `tools.e2e.up` 有登記，
加上它是 `--run --scenarios 1,3,6,7,8,9,11,12,13,14,15,16,control`，輸出 25 項。
結束時只停它自己啟動的行程與它命名的容器（`kp-e2e-<run>-*`）；每次執行後我用 `docker ps` 與 `lsof` 看過，沒有留下容器或占著的 port。

- `--port-base N`（預設 18500）：整套用 N 到 N+9，有一個被占用就拒絕啟動。
- `--formats markdown`：只啟動一種格式的 worker。
- `--run` 後面的參數交給驅動程式，例如 `--run --scenarios 1,control`。
- 不加 `--run`：啟動後等 Ctrl-C，設定檔在它印出的 `config.json`。
- `--out DIR`：每個行程的 log、Temporal 的資料庫與 `config.json` 放這裡（預設是暫存目錄）。
- `--models real`：不用假端點，把呼叫端環境裡的 `KP_VLM_*`、`KP_SUMMARY_*`、`KP_D3_*` 交給 worker。
- worker 用 image 內建的正式預設值（#516 之後逾時與上限不在 profile 檔裡）。呼叫端環境的 `KP_CANONICALIZATION_SETTINGS` 會被拿掉：
  那個值每個 family 一份，兩種 worker 共用一份環境的話另一種會以 2 結束。

啟動的東西：PostgreSQL、S3 stand-in（RustFS）、Temporal dev server、`api`、dispatcher、PDF（`paper-pdf@1`，五個佇列）
與 Markdown（內建的 `markdown@1`，四個佇列）的 canonical worker、reference projection 的 puller 與查詢端點、
假模型端點（VLM、摘要、d3），以及四個排程角色的迴圈：`enforce`、`declare` 每 5 秒，`scan`、`reconcile` 每 30 秒
（部署時是 CronJob，1 分鐘與 5 分鐘）。

## 對已部署的實例怎麼跑

```sh
.venv/bin/python -m tools.e2e.run CONFIG.json --evidence OUT.json
```

驅動程式只讀設定檔，不碰平台的資料庫或排程。它自己扮演 Source，並自己跑兩個範例 owner
（`examples/per_document.py`、`examples/per_resource.py`，原封不動掛在 Temporal worker 上）；
reference projection 是部署的一部分。

**只在測試環境。** 測試環境（pilot 的目標）可以 `kubectl port-forward`；PROD 不能 `port-forward`，也不在 pod 裡下指令，
所以這支驅動程式在 PROD 跑不了（使用者 2026-12-11，#562）。PROD 的驗收是從 Source 經 ingress 走一次（部署文件第 2 節第 9 步；「部署文件」是 `knowledge-platform-chart` 的 `docs/operations/knowledge-platform-deployment.md`）
加上 owner 團隊自己的流程；要在 PROD 跑整套情境得把它包成叢集裡的 Job，另開票。

**在哪裡跑。** 在 `kp-admission` repo 的根目錄，建好開發環境之後（`uv sync --frozen`；`tools/` 與 `examples/` 不在 image 裡）。
那台機器要連得到三個地方：

- `api` 的**每一個路由**：兩個 owner 呼叫 `/handoff/` 與 `/read/`，部署文件第 2 節第 8 步要求 ingress 不開這些路由，
  所以走叢集內的 Service `<release>-api`（`admission.api.port`，預設 8080），填在 `local_http`。
  有 `local_http` 時，Source 的每個呼叫（上傳也是）也送到那裡：這次執行不經過 ingress，ingress 由部署文件第 2 節第 8 步與第 9 步的 quick start 確認。
- 查詢端點：Service `<release>-projection-query`（`referenceProjection.query.port`，預設 8080），chart 只給它 ClusterIP。
- `temporal.address`：兩個 owner 的 workflow 用，不必是平台的 Temporal；連線不加密、不帶憑證，和平台一樣。

從叢集外跑時，一種做法是 `kubectl port-forward`（測試環境准用，使用者 2026-12-11；在 Istio 底下通不通，是現場要確認的事）：

```sh
kubectl -n <namespace> port-forward svc/<release>-api 18680:8080 &
kubectl -n <namespace> port-forward svc/<release>-projection-query 18681:8080 &
temporal server start-dev --headless --namespace e2e-owners &    # the owners' Temporal, on 127.0.0.1:7233
```

`platform_url` 要和 `admission.publicUrl` 同一個 origin（scheme、主機、port）：平台把它寫進 `uploads[].url`，
SDK 拒絕和自己的 base URL 不同 origin 的上傳網址。Source 的呼叫經 `local_http` 送出時，`Host` header 仍是 `platform_url` 的主機；
兩個 owner 直接以 `local_http` 為 base URL，`Host` 是 `local_http` 的主機。所以 `api` 會收到兩種 `Host`。
不給 `local_http` 時每個呼叫都送到 `platform_url`，兩個 owner 的 `/handoff/` 與 `/read/` 會被照第 8 步設定的 ingress 擋下。
本機叢集的預演（#541）就是這樣跑的：`platform_url` 是 `publicUrl`，`local_http` 經一個指向 `api` pod、每個路由都開的 NodePort Service。

`CONFIG.json`：

| 欄位 | 內容 |
|---|---|
| `platform_url` | `admission.publicUrl`：Source 經 ingress 呼叫的 https origin |
| `local_http` | `api` 每個路由都連得到的 http 位址：本機是 `tools.e2e.up` 啟動的 `api`，部署的實例是 Service `<release>-api`（上面的 port-forward 時是 `http://127.0.0.1:18680`）。有它時每個呼叫只換掉 scheme、主機與 port，路徑不變 |
| `source_credential` | 主 Source 的憑證，scope `submit`、`manage_relations` |
| `reference` | reference projection 的名稱，例如 `retrieval` |
| `per_document`、`per_resource` | 各一個 `{"projection": 名稱, "credential": 憑證}` |
| `query_url`、`query_token` | reference projection 的查詢端點，與 `KP_QUERY_USERS` 裡一個使用者的 token |
| `temporal` | `{"address", "namespace"}`：只給兩個範例 owner 的 workflow 用，不必是平台的那一個 |
| `formats` | `["pdf", "markdown"]` |
| `control` | `{"source_credential", "projection"}`：對照組的 Source 與那個沒有人跑的 projection。沒有的話 `--scenarios` 不要列 `control`，否則那一項判失敗 |
| `read_credential`（只有情境 16 要） | 主 Source 的另一把憑證，scope `read`。沒有的話 `--scenarios` 不要列 `16`，否則那一項判失敗 |
| `about`（建議填） | 任意 JSON，原樣印在輸出第一行並寫進證據檔：部署的 commit、`"models": "real"`、profile 版本。驅動程式查不到部署的 commit，要靠這一欄 |

部署端要先備好的（驅動程式不做）：

- `application/pdf` 與 `text/markdown` 都有 adopted 的 Processing Profile 版本。
- `KP_PIPELINES` 與 `KP_AUTHZ_PEP_CREDENTIALS` 登記三個讀取端；主 Source 的 Knowledge Profile 要求這三個，不多不少。
  逐篇 owner 的 `max_failed_reports` 至少 2（不設是 8）：設成 1 的話情境 8 第一次失敗、情境 15 第一次沉默就停止交付，request 會是 `failed`。
  兩個 owner 的 `wait_s` 與 `write_window_s` 至少 60（下面的例子就是 60）：情境 9、11、14 讓 owner 停住最多 45 秒，要在這兩個時限之內。
  情境 15 的時間照登記的 `wait_s` 算（驅動程式從 `GET /handoff/v1/summary` 讀），`wait_s` 越大跑得越久。
- 對照組：另一個 Source，它的 Knowledge Profile 只要求一個登記了但沒有人跑的 projection。

### 例子：登記與 `CONFIG.json`

例子寫在這一頁，和它的 credential 必須對上的 `CONFIG.json` 放在一起。下面這份疊在部署 repo 的 values 上（例如存成
`e2e-values.yaml`），登記的內容和本機叢集的預演相同。reference projection 用部署本來的（`referenceProjection.name`，這裡是
`retrieval`）。先產生六把 credential（32 bytes 以上的亂數，例如 `E2E_SOURCE=$(openssl rand -hex 32)`），每個
`<SHA256 E2E_…>` 換成 `printf '%s' "$E2E_SOURCE" | sha256sum` 這樣算出的 64 個字元。values 只放 digest；原文只有驅動程式要
（寫進 `CONFIG.json`），`E2E_ABSENT` 的原文沒有人用，只要它的 digest 登記著。`check-config` 不檢查 digest，
留著預留位置時它照樣以 0 結束，用那把 credential 的呼叫都是 `401`。

```yaml
admission:
  credentials:
    "<SHA256 E2E_SOURCE>":
      {credential_id: e2e-1, tenant_id: t1, source_id: e2e, scopes: [submit, manage_relations]}
    "<SHA256 E2E_CONTROL>":
      {credential_id: e2e-2, tenant_id: t1, source_id: e2e-control, scopes: [submit, manage_relations]}
  pipelines:
    "<SHA256 E2E_PER_DOCUMENT>":
      {pipeline_id: e2e-per-document, track: e2e-per-document, wait_s: 60, removal_wait_s: 60, write_window_s: 60}
    "<SHA256 E2E_PER_RESOURCE>":
      {pipeline_id: e2e-per-resource, track: e2e-per-resource, wait_s: 60, removal_wait_s: 60, write_window_s: 60}
    "<SHA256 E2E_ABSENT>":
      {pipeline_id: e2e-absent, track: e2e-absent, wait_s: 60, removal_wait_s: 60, write_window_s: 60}
  pepCredentials:
    "<SHA256 E2E_PER_DOCUMENT>": e2e-per-document
    "<SHA256 E2E_PER_RESOURCE>": e2e-per-resource
    "<SHA256 E2E_ABSENT>": e2e-absent
  knowledgeProfiles:
    e2e: [retrieval, e2e-per-document, e2e-per-resource]
    e2e-control: [e2e-absent]
referenceProjection:
  queryUsers:
    "<SHA256 E2E_QUERY>": e2e-user
```

- `tenant_id` 和部署的 `tenant` 相同；每個讀取端的 `write_window_s` 最多 300，三個等待值缺一個 `api` 不啟動（部署文件第 1 節）。
- 兩個 e2e Source 還沒有文件，三個新登記的讀取端可以和 `knowledgeProfiles` 在同一次同步（部署文件第 2 節「順序」）。
- 合併前照部署文件第 2 節第 2 步驗：`deploy/check-config <admission image> -f <部署的 values> -f e2e-values.yaml`。
  同步後每個 Source 一個 `set-profile` Job（`e2e`、`e2e-control`）。

`CONFIG.json`（上面的 port-forward 與 owner 的 Temporal）：

```json
{
 "platform_url": "https://<admission.publicUrl 的 origin>",
 "local_http": "http://127.0.0.1:18680",
 "source_credential": "<E2E_SOURCE>",
 "reference": "retrieval",
 "per_document": {"projection": "e2e-per-document", "credential": "<E2E_PER_DOCUMENT>"},
 "per_resource": {"projection": "e2e-per-resource", "credential": "<E2E_PER_RESOURCE>"},
 "query_url": "http://127.0.0.1:18681",
 "query_token": "<E2E_QUERY>",
 "temporal": {"address": "127.0.0.1:7233", "namespace": "e2e-owners"},
 "control": {"source_credential": "<E2E_CONTROL>", "projection": "e2e-absent"},
 "formats": ["pdf", "markdown"],
 "about": {"commit": "<SOURCE.md 記的 commit>", "models": "real", "profiles": ["paper-pdf@1", "markdown@1"]}
}
```

每次執行的 Resource 與 `document_id` 都帶新的 run id，不會撞到上一次的資料；送過的文件會留在那個實例上（情境 7 只刪情境 1 的那兩份，
情境 13、14 刪它們自己的那一份）。情境 9 到 16 還會留下：

- **一份 20 頁 PDF 的 canonical 處理跑到完**（情境 13）：刪除時那個 request 已經在跑，平台不取消 workflow，只丟掉結果（規格 §5.5）。
  它占 PDF worker 的時間，和其他 20 頁的兩份（情境 9、12）一樣。
- **逐篇 owner 的一筆沉默**（情境 15）：那一列約 30 秒顯示 `PROGRESS_STALLED`，算一次連續失敗；第五次連續失敗才告警
  （規格 §7.4 Reports），所以不會響。
- 情境 9、10、11、12、15、16 的文件與它們的版本（情境 10 的兩次重送不建新的 request，但各用掉一個送件額度，規格 §6.4、§11）。

情境 16 另外要一把主 Source 的憑證，只有 `read`（scope 是 image 先、值後：`read` 從 #472 起的 image 都認得）。
疊在上面的 `e2e-values.yaml` 再加一項，`<SHA256 E2E_READ>` 照上面的算法，`CONFIG.json` 加 `"read_credential": "<E2E_READ>"`：

```yaml
admission:
  credentials:
    "<SHA256 E2E_READ>":
      {credential_id: e2e-3, tenant_id: t1, source_id: e2e, scopes: [read]}
```

**對照組會在部署的實例上留下一筆永遠沒人拿的工作**：那個沒有人跑的 projection 欠著對照組的文件，
15 分鐘後平台的「有工作卻沒有 `take`」告警會響（規格 §7.4 Silence），刪除那份文件也會停在 `deleting`。
跑完後把那個 projection 退役，或在有告警的環境不要列 `control`。本機的整套跑完就收掉，沒有這個問題。
退役分兩次同步，兩個值都在 `admission:` 底下（寫在最上層時 render 照樣成功，但 chart 不讀它，什麼都不會發生）。
先清空對照組 Source 的 Knowledge Profile，等 `set-profile` Job 跑完：

```yaml
admission:
  knowledgeProfiles:
    e2e-control: []
```

再加退役的宣告：

```yaml
admission:
  handoffDeclarations: {retire: {e2e-absent: 1}}
```

- Knowledge Profile 還列著它時 `declare` 拒絕（`PROFILE_NAMES_PROJECTION`），以 1 結束。
- 對照組從沒跑過時，平台沒有那個 projection 的紀錄，退役被拒絕（`PROJECTION_UNKNOWN`），以 1 結束；這時它也不欠任何工作，
  清空 Knowledge Profile 就夠了；加了退役的宣告，`declare` 每一次都拒絕它。
- 退役的 projection 不會再活過來，之後再跑對照組要登記一個新名稱的 projection；宣告過的數字一直留在值裡（規格 §7.4 Declarations）。

**最初 20 篇**（#83 範圍 1 的 1 小時目標，使用者 2026-12-09：本票不量）：加 `--files a.pdf b.pdf …`，
這些檔案會在一個 batch 送出，量到每一份的 reference projection 那一列 `served` 為止，和 3600 秒並列。給 `.md` 檔只送主檔；給一個目錄（裡面一份 `.md` 與它引用的檔案）會把其他檔案當附件、照原路徑帶上。每 5 秒查一次。只跑這一批用 `--scenarios none`。

## 情境與結果

| # | 情境 | PDF | Markdown |
|---|---|---|---|
| 1 | 送件到查得到：三個讀取端 `served`，request `succeeded`，文件 `ready`，查詢查到這一版才有的詞 | 過 | 過 |
| 2 | 逐篇處理的 owner：每次 `confirm`、`done` 只帶一份 | 過 | 過 |
| 3 | mini-batch 的 owner：同一個 Resource 的 2 份 PDF + 2 份 Markdown，一次 `confirm`、一次 `done` 帶 4 份 | 過（混合） | |
| 4 | 處理中的進度：Source 看到那一列 `waiting`、有 `taken_at`、`details` 是 `generate` 與 n/4 | 過（混合） | |
| 5 | Source 全程查狀態：每一步都在規格 §5.5、§5.6 的表裡，只往前不倒退 | 過 | 過 |
| 6 | 送新版：讀取端與查詢都換成新版，舊版的詞查不到 | 過 | 過 |
| 7 | 刪除：三列 `removed`，文件 `deleted`，查詢與兩個 owner 的 store 都沒有 | 過 | 過 |
| 8 | 失敗後重試：owner 回報 `failed`，那一列顯示 `failed` 而 request 仍在 `processing`；30 秒後重新交付，第二次成功 | 過 | 過 |

#588 加上的時間線與過程中的情境（預期值與出處在[設計筆記 §9](DESIGN.md)；每個只跑一種格式，看的是 admission 的規則，不是格式）：

| # | 情境 | PDF | Markdown |
|---|---|---|---|
| 9 | 時間線：20 頁的 PDF 看得到 `processing/canonical`；檢索那一列 `served`、B 那一列 `waiting` 有 `taken_at`、文件 `partially_ready`、查詢查得到，同一次輪詢；每次的 `readiness` 都和同一個回應的 `serving` 相符 | 過 | — |
| 10 | 重送同樣的檔案：canonical 處理中是 `queued`、結束後是 `unchanged`，都帶原本的 `request_id`，沒有新的 request | 過 | — |
| 11 | owner 還在寫舊版時送新版：舊版的 request 先 `succeeded`，文件 `ready_stale`、那個 owner 的 `serving` 是舊版 `stale`，新版那一列 `waiting` 沒有 `taken_at`；最後新版 `ready` | — | 過 |
| 12 | 舊版還在 canonical 處理時送新版：兩個 request 都 `succeeded`，新版是目前的內容，`canonical` 不倒退，只查得到新版的詞 | 過 | — |
| 13 | canonical 處理中刪除：request 立刻 `cancelled`、沒有列；文件只有 `deleting` 與 `deleted`；兩個 owner 都沒拿到它；整次執行最後再查一次 | 過 | — |
| 14 | owner 寫入中刪除：時間窗開著的 15 秒裡刪除不會判定完成、那個 owner 在 `held_by`；removal 在寫入回報之後才交付；最後三列 `removed` | — | 過 |
| 15 | owner 拿了不回報：`wait_s` 內沒有錯誤，之後那一列 `waiting` 帶 `PROGRESS_STALLED`（request 沒有錯誤）；`wait_s` + 30 秒後重新交付，成功 | — | 過 |
| 16（選用） | Source 讀 Canonical content：還沒有內容時 `404 CANONICAL_NOT_READY`；之後內容與一個 artifact 的 `X-Content-SHA256`、`X-Canonical-Revision-Id`、`X-Document-Uid` 都對得上 | 過 | 過 |

對照組（應該失敗的）：

| 對照 | 結果 |
|---|---|
| 一個從不 `take` 的讀取端（另一個 Source） | 觀察 60 秒：request 一直是 `processing`／`projections`，那一列 `waiting`、`taken_at` 是 null，文件 `canonical_ready`；套情境 1 的判定不過 |
| 查一個不在任何文件裡的詞（在最後查，索引裡已有這次送的文件） | 0 筆 |
| 判定函式餵壞的狀態序列（倒退、缺 `projections` 階段、規格外的狀態、沒有結束在 `ready`；#588 的每個判定也各有：`readiness` 和 `serving` 不符、查詢在那一刻之後才查到、重送開了新的 request、時間點沒夾住、刪除後 request 還在跑、沉默的 owner 太早重新交付或顯示 `failed`、讀到的 header 不對） | 每個都判不過：`tests/test_e2e_verdict.py`，在 CI 裡 |

## 時間

秒。除了「結束」與「刪除」（兩端都是平台的時間戳），都從 finalize 回 `202` 起算、用驅動程式的時鐘，輪詢間隔 0.5 秒。
各段是各自量的，不相加。**假模型端點：處理時間不代表公司環境。**

| 情境 | 格式 | 受理 | 排隊＋處理 | reference projection | owner A | owner B | 結束 | 可搜尋（目標 ≤ 600） |
|---|---|---|---|---|---|---|---|---|
| 1 | PDF | 0.08 | 3.63 | 4.66 | 4.06 | 7.20 | 7.22 | **4.66** |
| 1 | Markdown | 0.05 | 1.03 | 1.03 | 0.78 | 3.98 | 3.99 | **1.03** |
| 6 | PDF | 0.05 | 2.06 | 2.06 | 2.03 | 5.21 | 5.22 | **2.07** |
| 6 | Markdown | 0.05 | 1.54 | 2.06 | 2.04 | 4.34 | 4.35 | **2.06** |
| 8 | PDF | 0.04 | 1.54 | 2.06 | 35.69 | 4.52 | 35.69 | 2.06 |
| 8 | Markdown | 0.06 | 1.54 | 2.57 | 35.26 | 5.14 | 35.27 | 2.57 |
| 9 | PDF（20 頁） | 0.04 | 6.68 | 6.68 | 7.40 | 9.87 | 9.88 | **6.69** |
| 11 | Markdown（第二版） | 0.05 | 1.04 | 1.56 | 1.28 | 3.64 | 7.72 | 1.05 |
| 12 | PDF（第二版，1 頁） | 0.05 | 4.62 | 4.62 | 5.11 | 7.63 | 7.63 | 4.63 |
| 15 | Markdown | 0.10 | 2.07 | 2.59 | 92.69 | 5.13 | 92.71 | 2.59 |

| 情境 | 格式 | 刪除判定完成（目標 ≤ 600） | 刪除到查不到 |
|---|---|---|---|
| 7 | PDF | **2.92** | 0.26 |
| 7 | Markdown | **5.62** | 0.26 |
| 13 | PDF（canonical 處理中刪除） | **1.16** | |
| 14 | Markdown（寫入時間窗開著時刪除，停 15 秒） | **16.59** | |

- 有裁決的目標都過：一般更新 10 分鐘內可搜尋（#83 範圍 1）、刪除 10 分鐘內判定完成（規格 §8）。每個都檢查 0 ≤ t ≤ 上限。
- owner B 的時間含它自己的 batching window（3 秒）。情境 3 的 B 是 23.73 秒：驅動程式讓它每份停 5 秒，好讓情境 4 看得到進度。
- 情境 8 的 owner A 是 35 秒：第一次失敗後，平台最少等 30 秒才重新交付（規格 §7.4 Reports）；量到 30.55 與 30.55 秒。
- 情境 15 的 owner A 是 93 秒：`wait_s` 60 秒沒有回報，那一列在 62 秒時顯示 `PROGRESS_STALLED`；再等一次失敗的 30 秒才重新交付，量到 90.70 秒。
- 情境 11 的「owner A」是它寫完第一版的時刻；第二版要等驅動程式看到第一版先結束的那一刻才放它拿，所以「結束」是 7.72 秒。
- 情境 12 這一次是第二版（1 頁）先做完 canonical、先成為目前的內容，第一版（20 頁）後完成、沒有取代它；另一種順序規格一樣允許，判定不看順序。
- 情境 14 的刪除比時間窗多 1 秒多：removal 等 owner 寫完回報才交付，之後還要一次 `enforce`。情境 13 沒有人持有它，下一次 `enforce` 就判定完成。
- 刪除的時間含 `enforce` 的間隔：本機 5 秒，部署是每分鐘的 CronJob，所以公司的數字最多會多 60 秒。
- 讀取端的時間可能比「排隊＋處理」還早零點幾秒：它在輪詢看到 `projections` 階段之前就回報完了。「可搜尋」也可能比 reference projection 那一列早，同一個原因。
- 「排隊」與「處理」從 Source 的路由分不開，合成一段；證據檔的 `seen` 有每次狀態變化的時刻。

## CI

**整套不放進 PR 的 CI；判定函式的測試放。**（使用者 2026-12-09 同意。）整套要 Docker、Temporal、docling 的權重與九個
worker 行程，情境 8 固定要 30 秒以上；它驗的是一個 commit 的整條路，在帶進公司前與合併主線前手動跑一次，
把 commit 記在證據檔裡。

## 真模型的一次

使用者 2026-12-09 同意估價（約 US$0.3，上看 US$1）後跑的，[`real.py`](real.py) 的開頭有指令。送的是兩份公開文件：

- 論文：Alita（arXiv 2505.20286v1，12 頁），#199 的 20 篇之一。
- 操作手冊：Harbor 的 garbage-collection 頁（一份 `.md` 與它引用的 4 張圖），#351 抓的公開文件。

結果：兩份都通過，50.12 秒後 reference projection 那一列都是 `served`；花費 **US$0.3752**（從收據的 token 數照 Sonnet 5.5 的牌價算：每百萬 token 輸入 US$2、輸出 US$10；不是帳單）。worker 的 log 沒有逾時或失敗的模型呼叫；論文的 3 次圖片解讀與 #199 跑同一篇時相同。

| method | 請求數 | 輸入 token | 輸出 token | 模型 |
|---|---|---|---|---|
| `d3-check@1` | 7 | 5,103 | 0 | d3-mini |
| `document-summary@3` | 49 | 76,882 | 10,648 | claude-sonnet-5-5 |
| `picture-interpretation@1` | 3 | 15,831 | 2,248 | claude-sonnet-5-5 |
| `standalone-picture-interpretation@1` | 4 | 19,543 | 2,175 | claude-sonnet-5-5 |

和正式環境不同的地方：

- VLM 與摘要是 Anthropic 的 Sonnet 5.5，d3 是這台機器上的 `d3_server.py`（d3-mini，MPS）；公司的 VLM 與 d3 沒有用到。
- PDF 的 worker 載入的是 `tests/profiles/paper-pdf-dev.yaml`（VLM 的 component 換成 Sonnet 5.5），不是內建的 `paper-pdf@1`：
  後者指名公司的模型，這台機器連不到。用正式 profile 的那一次只能在公司做，由 #83 負責。
- PDF 的 worker 帶 `KP_CANONICALIZATION_SETTINGS`（d3 逾時 120 秒、每份文件併發 1，值記在證據檔的 `about.settings`）。
- 這一次只判定「reference projection 回報 `served`」；兩個範例 owner 也在跑，但它們的列沒有列入判定。時間是真模型的，但不是公司環境的。

## 還沒做的

- 用正式的 `paper-pdf@1` 與公司模型的真模型執行：在公司做（#83）。
- 用內建的 `markdown@1` 與公司模型的真模型執行：在公司做（#83）。真模型的那一次（上面）Markdown 用的是
  `tests/profiles/markdown-dev.yaml`，和內建的檔只差模型的 component。
- promoter 與採用的 gate 不在這個流程裡：launcher 用 `kp-admission adopt` 直接採用，worker 帶 `--profile`。
  內建的 `markdown@1.yaml` 經 promoter（四條 queue）與 `apply-adoption` 的那一次是 #355 在 `3adc63ca` 上跑的，
  之後沒有重跑；公司的部署會走這一段（部署文件第 2 節第 5、6 步）。
- 驗證只對它跑的那個 commit 成立。
