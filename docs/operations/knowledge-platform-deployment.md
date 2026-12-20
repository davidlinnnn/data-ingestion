# Knowledge Platform 部署文件

**狀態：** Contract companion：說明契約，不另立契約；和規格不一致時以規格為準。2026-12-12 從文件交付指南的第 6.8 到 6.10 節、授權指南的 §6.2 到 §6.6 與 `kp-admission` README 的「現場清單」搬過來，章節的內容不變（#573）；設定值的格式表有三處照程式更正（第 1 節「其他設定的格式」）；#579 加了第 5 節「開始前先問」的代理閒置逾時一列與第 2 節第 8 步的對應現象；#587 加了產生 credential 與 digest 的指令、原文放在哪裡，以及 `check-config` 對 digest 的兩項檢查（第 1 節、第 2 節第 2 步、第 4.1 節、第 5 節）；#596 照 chart、程式與 vendor 的文件更正了一些敘述，加了第 2 節「加一個讀取端」，以及第 5 節「開始前先問」的 CA 與 Istio probe 改寫兩列；#596 的第二個 PR 加了「適用範圍與環境」與第 6 到 9 節，相容的條件從票號改寫成 release 的來源時間；#618 照一次只拿三個產物 repo 的試部署改了第 2 節第 1、3、4、6、7 步的確認方式，加了第 9 步之後的「交給 Source 的」與第 5 節「開始前先問」的入口憑證一列；2026-12-14 加了四項由誰做：平台團隊的驗證 Source（第 2 節第 9 步之後）、查詢端點的使用者、每個 Source 的四個設定（第 5 節「開始前先問」）、第 1 步要開發環境的檢查；#628 在「release 怎麼認」加了一個 release 的 tag。2026-12-18 在第 2 節「平台的設定」的 Knowledge Profile 一條加了從清單拿掉一個讀取端之後：移除何時做完、登記留到何時、退役的條件在哪。#635 在第 1 節加了 Source id 與 `default_resource_id` 的字元規則，第 4 節的表的 `KP_CREDENTIALS` 一列加了它，第 6 節「image 與值的先後」加了它的一列。2026-12-20 在第 2 節「結果不如預期時」的表，request 停在 `phase: projections` 的一列加了讀取端太早列進清單時先把它拿掉。#655 起 ADR 與 `CODING_STANDARDS.md` 三個 repo 都帶：開頭「本文提到的東西在哪個 repo」的表與「image 先於它才認得的值」一條照改。#619 把第 2 節的九步從一張表拆成九個小節，每一步分成做什麼、怎麼確認、出錯時看哪裡，只改排版。#574 拿掉模型服務 Secret 的 `api-key`，憑證只寫在 `headers`：第 2 節第 6 步與「平台的設定」、第 5 節「開始前先問」的模型端點一列、第 8 節的 `optional` 例外照改，第 6 節「image 與值的先後」加了它的一列。#665 補了九步裡少的確認指令與預期值，並調整順序：第 2 節開頭加了「叢集端的確認從哪裡跑」（第 5 節那一列改成指到它）；quick start 的表、「驗證 Source」「交給 Source 的」「結果不如預期時」移到第 9 步底下，表的 request 與文件狀態一種情況一列；第 6 步的摘要服務確認移到第 9 步的「摘要服務」；Prometheus 看得到的採用狀態移到第 8 步。#665 照使用者 2026-12-20 的裁決：第 9 步由平台團隊跑（第 2 步、第 9 步、「驗證 Source」「摘要服務」照改），第 9 步加了參考時間與 10 分鐘的門檻，第 1 步加了查 PostgreSQL 版本與擁有者的一行 SQL、沒有確認的幾項，第 1 步「誰做」的部署的人一條加了這一行 SQL，第 4 步寫明資料庫的連線由哪些步驟驗過、`api` 自己的連線看它的 log，「結果不如預期時」每個呼叫都是 `503 UNAVAILABLE` 的一列指到那裡。

本文給把平台部署起來的人：設定值的格式、第一次部署的順序與驗收、pilot 自建的 PostgreSQL 與 MinIO、授權端點的部署與維運、現場清單。不需要平台的設計背景；平台為什麼這樣設計、部署需求的理由，在下面的「指南」與「授權指南」。

手上有的是三個產物 repo，三個 `SOURCE.md` 應該記著同一個來源 commit。本文在 `knowledge-platform-chart` 的 `docs/operations/knowledge-platform-deployment.md`。本文提到的東西在哪個 repo：

| 本文寫的 | 在 |
|---|---|
| Helm chart `deploy/knowledge-platform`（每個值的說明在它的 `values.yaml`）、`deploy/pilot-values.example.yaml`、`deploy/check-config`、`deploy/sit-dependencies.yaml` | `knowledge-platform-chart`（本文所在的 repo） |
| 「指南」：文件交付指南 `docs/design/knowledge-platform-file-upload.md`；「授權指南」：`docs/design/knowledge-platform-authorization-guide.md`；「規格」：admission 規格 `docs/design/knowledge-platform-admission-spec.md`；Source API 文件 `docs/api/source-api.md`；README 的「部署後怎麼測」「建置、檢查與測試」；`tests/admission/test_storage_contract.py`；`schema.sql`（`src/kp_admission/schema.sql`）與 `src/kp_reference_projection/schema.sql`；端到端流程 `docs/validation/510/README.md`；image `kp-admission` | `kp-admission` |
| 物件儲存的探測程式 `docs/validation/184/storage_probe.py`、契約測試 `tests/ports/test_object_store_contract.py`、`src/kp_canonicalization/` 底下的檔；README 的「現場驗證」「模型端點要提供什麼」；image `kp-canonicalization` | `kp-canonicalization` |
| ADR（`docs/adr/`）、`CODING_STANDARDS.md` | 三個 repo 都有，和來源的 repo 的逐字相同 |
| `docs/validation/` 的其他頁 | 不在任何一個 repo，只在來源的 repo |

文中的 #N 是來源 repo 的票號，在產物 repo 裡打不開。

1. [設定值的格式](#1-設定值的格式)
2. [第一次部署的順序與驗收](#2-第一次部署的順序與驗收)：[叢集端的確認從哪裡跑](#叢集端的確認從哪裡跑)；九步，每一步做什麼、怎麼確認、出錯時看哪裡，第 9 步另有驗證 Source、摘要服務、交給 Source 的、結果不如預期時；之後[重跑一次性的 Job](#重跑一次性的-job)、[加一個讀取端](#加一個讀取端)
3. [pilot 自建的 PostgreSQL 與 MinIO](#3-pilot-自建的-postgresql-與-minio)
4. [授權端點的部署與維運](#4-授權端點的部署與維運)
5. [現場清單](#5-現場清單)：開始前先問、部署、SIT 從範例值開始時要改的
6. [升級與回滾](#6-升級與回滾)：image 與值的先後、admission 的 image 與 migration、worker 的 build
7. [備份與還原](#7-備份與還原)：平台資料庫還原之後的五步
8. [平台的 credential 與 Secret](#8-平台的-credential-與-secret)：Secret 改了哪些 pod 換、輪替與撤銷
9. [監控](#9-監控)：抓取目標與告警規則

開始之前先看[適用範圍與環境](#適用範圍與環境)。

## 適用範圍與環境

本文適用於 `deployment: pilot` 的部署，它們跑在測試環境：SIT 與 pilot release 都在測試環境，PROD 在之後（使用者 2026-12-13）。資料在 PostgreSQL 與 S3 相容的物件儲存（第 3 節），授權只有 allow-all，`api` 只在 `deployment` 是 `pilot` 時以它啟動（第 4.1 節）。PROD 的平台資料在公司代管的 MongoDB、物件儲存是公司的託管服務（第 3 節）：本文不適用於那種部署。

**release 怎麼認。** 產物 repo 的每個 release 是一個 commit，它的 `SOURCE.md` 記著來源 commit 與那個 commit 的時間；image 從產物 repo 的哪個 commit 建，就屬於哪個 release。本文說「來源時間在 X（含）之後的 release」，比的就是這個時間。image 的 tag 帶的時間不是來源時間：一個跑著的 image 屬於哪個 release，從公司 CI pipeline 對那次建置的紀錄找（它建的是哪個產物 repo commit）。從 `v0.8.0` 起，一個 release 另有一個 git 的 tag `vX.Y.Z`，三個產物 repo 同名，各自指向那一版在那個 repo 的 commit。把產物 repo 拉進來時，三個 pipeline 給同一個 tag。手上的 commit 是哪一版：在那個 repo 裡 `git describe --tags --exact-match`（tag 沒有跟著拉進來時認不出來，看 `SOURCE.md`）。三個 repo 是同一版：tag 相同，三個 `SOURCE.md` 記著同一個來源 commit。一個 tag 只在其中一兩個 repo 上時，那一版沒有發布完整，不要用。這個 tag 不移動，和 image 的 tag 是兩回事。

**SIT**：PostgreSQL 與物件儲存用 chart repo 的 `deploy/sit-dependencies.yaml` 跑起來的環境：沒有備份，平台的各角色共用物件儲存的 root 憑證（第 5 節「部署」）。

| 操作 | 准不准 | 依據 |
|---|---|---|
| 直接用 `kubectl` 操作叢集：本文用到的 `port-forward`、`create job --from`、`delete job`、`rollout restart` | 測試環境准，PROD 不准；PROD 怎麼做：未定，可能是經 Argo CD 與 CD pipeline 觸發的 Kubernetes Job | 使用者 2026-12-11（`port-forward`）、使用者 2026-12-13 |
| 在 pod 裡下指令 | PROD 不准；測試環境照上一列 | 規格 §3 的採用：「nobody runs a command inside a pod in the company's production clusters」；規格 §13「Upgrading a database」 |
| 從 release 分支建的 image | PROD 只放預設分支建的 image：Processing Profile 的 patch 改走 `dev`。README 把這條規則寫給「pilot 的目標環境」，而 pilot release 現在跑在測試環境（使用者 2026-12-13）：它適不適用測試環境，未定 | `kp-canonicalization` 的 `src/kp_canonicalization/profiles/README.md` 的 Patch |
| 端到端的驅動程式 | 測試環境能跑，PROD 跑不了 | `kp-admission` 的 `docs/validation/510/README.md` |
| ingress 全開 | SIT 可以；PROD 關哪些路徑在 PROD 之前決定 | 第 2 節第 8 步 |
| http 的模型端點 | SIT 可以（使用者 2026-12-13）；其他環境未定 | — |

| 捷徑 | 用在哪 | 什麼時候拿掉 | 依據 |
|---|---|---|---|
| PostgreSQL 沒有備份 | SIT | pilot release 上線的條件是 WAL 歸檔 | `deploy/sit-dependencies.yaml` 開頭；第 3 節「備份」 |
| 各角色共用物件儲存的 root 憑證 | SIT | pilot release 之前換成各角色自己的帳號 | 第 5 節「部署」 |
| 純 http 的物件儲存 | SIT | 第 3 節寫 pilot 的物件儲存是 https 端點；什麼時候換：未定 | 第 5 節「SIT：從範例值開始時要改的」；第 3 節「存取方式」 |
| PostgreSQL 沒有 TLS | SIT | 第 3 節寫 pilot 的 PostgreSQL 走 TLS；什麼時候換：未定 | 第 5 節「SIT：從範例值開始時要改的」；第 3 節「連線加密」 |
| 不放 PgBouncer | pilot | 未定 | 第 3 節「PgBouncer」 |

## 1. 設定值的格式

指南第 6 節的表列出有哪些設定；這裡是五個 JSON 設定的格式：下表的前四個是平台的登記，第五個 `KP_HANDOFF_DECLARATIONS` 放交接的宣告（格式在讀取端那一段之後）。名稱都是暫定的，由 #78 定案。`KP_CREDENTIALS`、`KP_PIPELINES` 與 `KP_AUTHZ_PEP_CREDENTIALS` 的 key 是 credential 的 SHA-256，不放 credential 本身。

產生一把 credential 與它的 digest，三行依序執行：

```sh
TOKEN=$(openssl rand -base64 32)
printf '%s' "$TOKEN" | sha256sum | cut -d' ' -f1
printf '%s\n' "$TOKEN"
```

- 第一行產生 credential：32 bytes 的亂數，44 個字元，留在 shell 的 `TOKEN` 裡，不印出來。沒有 `openssl` 的機器用 `TOKEN=$(head -c 32 /dev/urandom | base64)`，結果相同。
- 第二行印出它的 digest：64 個小寫的十六進位字元，寫進設定的就是這一行。`sha256sum` 印出的是 `<digest>  -`，`cut` 只留第一欄。沒有 `sha256sum` 的機器把 `sha256sum` 換成 `shasum -a 256`，輸出相同。
- 第三行印出原文，交給用它呼叫的一方（下面最後一點）。交出之後清掉終端機的畫面與捲動紀錄，或關掉那個視窗：原文只留在呼叫方的 Vault。
- 算出的 digest 是 `e3b0c442…b855` 時，`TOKEN` 是空的：第一行沒有執行成功，例如把指令連同行尾註解貼進 macOS 預設的 zsh，`#` 被當成指令。`api` 與 `check-config` 拒絕這個 digest（下面「前四個設定共同的行為」）。
- 用 base64 產生，原文就不會是 64 個十六進位字元：原文誤貼到 digest 的位置時，`api` 與 `check-config` 認得出來。`openssl rand -hex 32` 產生的原文和 digest 長得一樣，認不出來。
- 用 `printf '%s'`，不要用 `echo`：`echo` 多算一個換行，得到的是另一個 digest，格式正確、程式認不出來，用那把 credential 的每個呼叫都是 `401`。
- 原文只交給用它呼叫的一方，放在它自己的 Vault：Source、讀取端的團隊、查詢端。平台的 namespace 只同步平台自己的兩個呼叫方的原文：canonical processing 回報用的 `workers.reportToken` 與 reference projection 的 `referenceProjection.credential`。平台不需要其他任何一把的原文：`api` 只比對 digest。

| 設定 | 誰讀 | 內容 |
|---|---|---|
| `KP_CREDENTIALS` | `api`、`check-config` | 每個 Source credential 是誰、有什麼權限 |
| `KP_SOURCES` | `api`、`check-config` | 每個 Source 的排序方式與預設 Resource；選填 |
| `KP_PIPELINES` | `api`、`set-profile`、`check-config` | 哪些 credential 可以回報處理狀態；`set-profile` 只接受它登記的讀取端名稱 |
| `KP_AUTHZ_PEP_CREDENTIALS` | `api`、`check-config` | 哪些讀取端可以呼叫授權 API 與 `/read/`；格式在第 4.1 節 |
| `KP_HANDOFF_DECLARATIONS` | `api`、`enforce`、`declare`、`check-config` | 還原與退役的宣告；不放 credential，沒有預設值 |

`KP_CREDENTIALS`：一個 Source 要交文件，至少要一筆有 `submit` 的；要登記 Resource，要一筆有 `manage_relations` 的；要讀自己文件的 Canonical 內容，要一筆有 `read` 的。可以是同一筆。Source 以外的應用要讀某個 Source 的文件，發給它一筆那個 Source、只有 `read` 的 credential（自己的 `credential_id`），撤銷時拿掉那一筆；它讀得到 Canonical 內容與單一文件的紀錄、狀態，文件清單、request、刪除、交件與 Resource 的路由回 `403`（#492）。已發布的每個 release 都認得 `read`（第 6 節「image 與值的先後」）。

```json
{
  "<km credential 的 SHA-256>": { "credential_id": "km-1", "tenant_id": "t1", "source_id": "km",
                                  "scopes": ["submit", "manage_relations"] }
}
```

- `tenant_id`：這套部署只有一個 tenant，所有 Source credential 都要相同，也要等於 chart 的 `tenant`：`set-profile` 用 `tenant` 寫 Knowledge Profile。`api` 與 `check-config` 只比對各筆 credential 彼此，不和 `tenant` 比；兩者不同時沒有錯誤，Knowledge Profile 寫不到這個 Source（第 2 節「結果不如預期時」）。
- `credential_id`：不能重複；log 與變更紀錄用它識別 credential。
- 同一個 Source 放兩筆就能重疊輪替，拿掉一筆就是撤銷。
- `source_id`：只能是英文字母、數字、`-` 與 `_`（暫定，等 #86；長度上限還沒定）。不符合時 `api` 以 exit code 2 結束、`check-config` 以 2 結束，印出 `KP_CREDENTIALS is not valid at <digest>.source_id (not a Source id: ASCII letters, digits, - and _)`。

`KP_SOURCES`：沒列在裡面的 Source 依 `source_version` 排序，沒有預設 Resource。

```json
{
  "km":      { "ordering": "source_version", "default_resource_id": "inbox" },
  "scanner": { "ordering": "arrival" }
}
```

- `ordering`：`source_version`（Source 自己給版本，預設）或 `arrival`（依到達順序，item 不用填 `source_version`）。
- `default_resource_id`：新文件沒填 `resources` 時用的 key。Source 仍然要先登記這個 key。
- 每個 key 是一個 `source_id`，字元規則和 `KP_CREDENTIALS` 的相同；`default_resource_id` 是 1 到 200 個英文字母、數字、`-` 與 `_`（Resource key 的規則，同樣暫定，等 #86）。不符合時 `api` 與 `check-config` 以 2 結束，每一處一個位置，例如 `KP_SOURCES is not valid at k/m (not a Source id: ASCII letters, digits, - and _), km.default_resource_id (not a Resource key: 1 to 200 ASCII letters, digits, - and _)`。

`KP_PIPELINES`：canonical processing 的登記如下。兩個期限暫定各 1800 秒，等 #99 的叢集層量測。摘要的 chunk 或最後 overview 的請求持續完成時，canonical processing 最多每 600 秒回報一次 `enrich` 的進度，所以 `update_interval_s` 不能低於 600 秒加上兩次完成之間最久的間隔，overview 開始時再加上它等 worker 的時間。一個請求最久 366 秒，所以是 966 秒加上等待；overview 重試時約 1,630 秒加上等待，等待不到 170 秒時 1800 秒涵蓋得住，尖峰時沒有量過（規格 §7.3）。

```json
{
  "<回報用 credential 的 SHA-256>": {
    "pipeline_id": "kp-canonicalization", "track": "canonical",
    "stages": ["prepare", "parse", "enrich", "finalize"],
    "start_deadline_s": 1800, "update_interval_s": 1800
  }
}
```

- 同一把 credential 的原文放在 orchestration worker 的 `KP_ADMISSION_TOKEN`（從 Secret 掛載）。
- `stages` 要和 workflow 實際回報的階段相同、順序相同：最後一個階段回報成功，canonical processing 才算成功（request 進入 `phase: projections`；Source 沒有要求讀取端時是 `succeeded`）。
- `start_deadline_s` 是派送後多久內要有第一筆回報，`update_interval_s` 是兩筆回報之間最長多久；超過就在 request 與文件狀態的 `latest` 的 `error` 顯示 `PROGRESS_STALLED`。
- 輪替時放兩筆，內容要完全相同；不同的話 `api` 不啟動。

讀取端（projection）也登記在 `KP_PIPELINES`，`track` 是它的名稱，和 `set-profile` 用的名稱相同，例如 `{"pipeline_id": "kp-retrieval", "track": "retrieval", ...}`（規格 §7.4）。加一個讀取端的步驟：第 2 節「加一個讀取端」。

- 同一把 credential 也要登記在 `KP_AUTHZ_PEP_CREDENTIALS`，名稱相同：讀取端用它讀 `/read/v1/` 的 Canonical 內容（規格 §7.4）。少了它時 `api` 不啟動、`check-config` 以 2 結束：`KP_PIPELINES is not valid at <digest>.track (a projection's credential that KP_AUTHZ_PEP_CREDENTIALS does not register)`。反過來不檢查：只登記在 `KP_AUTHZ_PEP_CREDENTIALS` 的是查詢端；canonical processing 的 credential 也不用登記在那裡。
- 兩個 pipeline 不能用同一個 `track`，否則 `api` 不啟動。
- 讀取端的登記另帶 `wait_s`、`removal_wait_s`、`write_window_s`（規格 §7.4，已實作），缺了任何一個 `api` 不啟動；可以再帶第四個值 `max_failed_reports`（1 到 50 的整數，沒寫時是 8，#479）；`start_deadline_s`、`update_interval_s` 與 `stages` 不適用（規格 §7.3）。

`KP_HANDOFF_DECLARATIONS`：交接的宣告，意思在規格 §7.4 Declarations。沒有宣告過時是 `{}`。

```json
{ "restore": 1, "retire": { "retrieval": 1 } }
```

- `restore`：平台資料庫的還原宣告，0 以上的整數，沒寫時是 0。`retire`：讀取端名稱對它的退役宣告，1 以上的整數。不能有別的 key。
- chart 的值是 `admission.handoffDeclarations`，預設 `{}`，chart 一律給這個變數，所以沒有宣告時不用寫。不經 chart、自己設環境變數時它沒有預設值：環境裡沒有它時，`api`、`enforce` 與 `declare` 以 exit code 2 結束，`check-config` 印出 `KP_HANDOFF_DECLARATIONS is required`。格式不對時印出的訊息和下面另外四個相同。

前四個設定共同的行為（格式錯誤的訊息與最後一點「改了之後」也適用於 `KP_HANDOFF_DECLARATIONS`）：

- 預設值是 `{}`。`KP_CREDENTIALS` 是 `{}` 時沒有任何 Source 能呼叫；`KP_PIPELINES` 是 `{}` 時 `api` 照常啟動，但每筆回報都是 `401`。`set-profile` 沒有預設值：環境裡沒有 `KP_PIPELINES` 時它以 exit code 2 結束。經 chart 時，`set-profile` 的 Job 讀和 `api` 同一個 ConfigMap。
- 格式不對時，`api` 在 stderr 印出是哪個設定，以 exit code 2 結束。`KP_AUTHZ_PEP_CREDENTIALS`、`KP_CREDENTIALS`、`KP_PIPELINES`、`KP_SOURCES` 與 `KP_HANDOFF_DECLARATIONS` 的每個錯誤，跨筆的檢查（例如兩筆同一個 `credential_id`）也算，還印出位置與原因：哪一筆（key 是 digest 時印出 digest）、哪個欄位、為什麼，例如 `KP_PIPELINES is not valid at <digest>.write_window_s (Input should be less than or equal to 300)`；整個值不是合法的 JSON 物件時，位置是 `(root)`。`KP_PIPELINES` 的一筆少了必要的值時，位置只到那一筆，少的是哪個值寫在原因裡。`KP_CREDENTIALS` 的一筆有錯時，兩種 credential（`SourceCredential`、`ClientCredential`）各列出自己的錯誤，看要寫的那一種。
- `KP_AUTHZ_PEP_CREDENTIALS`、`KP_CREDENTIALS` 與 `KP_PIPELINES` 的 key 必須是 64 個小寫的十六進位字元，而且不能是空字串的 digest `e3b0c442…b855`（`TOKEN` 是空的時算出的那一個），否則 `api` 與 `check-config` 以 2 結束；`set-profile` 讀 `KP_PIPELINES`，對它也是。這一行不印出那個 key，因為它可能是誤貼的原文；改用那一筆的 `credential_id` 或 `track` 指出是哪一筆，例如 `KP_PIPELINES is not valid at the key of track retrieval (not a SHA-256 hex digest: 64 lowercase hexadecimal characters; the key is not shown)`。`KP_AUTHZ_PEP_CREDENTIALS` 的一筆、以及沒有這些欄位的一筆，寫成 `a key`：key 與 value 寫反時，value 可能是原文。同一個設定的其他錯誤，等 key 改對之後才列出。
- key 是原文時，那把 credential 已經進了部署 repo 的歷史：產生一把新的交給呼叫方，登記新的 digest，舊的不再使用。不要拿舊的原文去算 digest。
- 格式正確、內容錯的 digest（算進了換行、從別把 credential 算的）程式認不出來：`api` 照常啟動，用那把 credential 的每個呼叫都是 `401`。
- `referenceProjection.queryUsers` 的 key 也是 digest，但它由 reference projection 的查詢端讀，`check-config` 不檢查它：格式錯時查詢端照常啟動，那個使用者的查詢都是 `401`。
- 換 image 時：來源時間在 2026-12-13T18:02:35+08:00（含）之後的 release 拒絕格式不對的 key、空字串的 digest 與沒登記讀取權的讀取端；更早的 release 接受它們（那一筆對不上任何呼叫；讀取端讀內容都是 `401`）。`v0.8.0` 起的 release 另外拒絕不符合字元規則的 Source id 與 `default_resource_id`（上面 `KP_CREDENTIALS` 與 `KP_SOURCES` 兩段），更早的接受。換上新 image 之前先改對；CD 在同步前用新 image 跑的 `check-config` 會擋下。退回較早的 image 不用改設定。
- 改了之後：`api` 只在啟動時讀它們。經 chart 時，chart 把 ConfigMap 的內容（`KP_ADOPTION` 除外）hash 進 `api` 與 `dispatcher` 的 pod annotation，同步後自動換 pod；CronJob 每次執行本來就是新的 pod。從 Vault 同步的 Secret（例如 `workers.reportToken`、`referenceProjection.credential`、資料庫 URL）內容改了，pod template 不變，chart 不會換任何 pod。

其他設定的格式：

| 設定 | 誰讀 | 格式與行為 |
|---|---|---|
| `KP_ADMISSION_DATABASE_URL` | 每個角色與每個指令，`check-config`、`prepare-bucket` 與 `register-search-attributes` 除外 | PostgreSQL 的連線字串（libpq 格式），例如 `postgresql://<user>:<password>@<host>:5432/<db>?sslmode=verify-full`。`verify-full` 預設用 `~/.postgresql/root.crt` 裡的 CA 驗證 server 的憑證，`sslrootcert` 改用別的來源（[PostgreSQL](https://www.postgresql.org/docs/17/libpq-ssl.html)）。chart 目前沒有把 CA 檔放進 pod 的值，image 也沒有放（第 5 節「開始前先問」） |
| `TEMPORAL_ADDRESS`、`TEMPORAL_NAMESPACE` | `dispatcher`、`reconcile`、`apply-adoption`、`register-search-attributes` | `host:port`（預設 `localhost:7233`）與 namespace（預設 `default`）。目前只有這兩個設定：連線不加密，也不帶憑證。Temporal 要求 TLS 或驗證的話要先改程式（指南第 7.1 節） |
| `KP_S3_ENDPOINT`、`KP_S3_BUCKET`、`AWS_ACCESS_KEY_ID`、`AWS_SECRET_ACCESS_KEY`、`AWS_REGION` | `api`、`expire`、`apply-adoption`、`prepare-bucket` | endpoint 是含 scheme 的完整 URL，例如 `https://<host>:9000`；用 path-style 定址；region 預設 `us-east-1`。storage 連不上時 `api` 照常啟動，上傳與 finalize 回 `503` |
| `KP_ADMISSION_PUBLIC_URL` | `api` | Source 呼叫的 https origin，不帶路徑，例如 `https://kp.example` |
| `KP_MAX_FILE_SIZE` | `api` | bytes，預設 52,428,800 |
| `KP_PAUSE_BACKLOG` | `api` | 整數；不設就永不暫停。排隊中、由 Source 交的處理 request（不算平台掃描開的）達到這個數量時，新的宣告回 `503 ADMISSION_PAUSED`；數量降下來就自動恢復。上傳、finalize 與查詢不受影響 |
| `KP_ADMISSION_API_PORT` | `api` | 預設 8080 |
| `--metrics-port`（參數） | `api`、`dispatcher` | 沒有預設值，給了才開；路徑是 `/metrics` |
| `KP_ADMISSION_URL`、`KP_ADMISSION_TOKEN` | orchestration worker | `api` 的叢集內 base URL，例如 `http://<service>:8080`，worker 在後面接 `/report/v1/…`；token 是環境變數，值來自 Secret |
| `KP_AUTHZ_PEP_CREDENTIALS` | `api`、`check-config` | JSON 物件：讀取端 credential 的 SHA-256 對它的名稱 |
| `KP_ADOPTION` | `apply-adoption` | JSON 物件：部署設定的 `adoption` 對照表，chart 用 `toJson` 放進 ConfigMap。格式與規則在規格 §3。沒設或不是 JSON 物件時 exit code 2 |

credential 用本節開頭的指令產生；平台只保存它的 SHA-256。

每個 Source 要求哪些讀取端，不是環境變數，而是寫進資料庫的指令：`kp-admission set-profile --tenant <tenant> <source_id> [projection ...]`。沒設定的 Source 不要求任何讀取端，它有 Canonical 內容的文件會一直是 `canonical_ready`。`set-profile` 讀和 `api` 相同的 `KP_PIPELINES`，只接受它登記的讀取端名稱（`track`，`canonical` 不算）：清單裡有別的名稱時，它在 stderr 列出那些名稱（`KP_PIPELINES registers no projection named <名稱>`），以 exit code 2 結束，資料庫不變。環境裡沒有 `KP_PIPELINES` 或它的格式不對時，清單是空的也一樣以 exit code 2 結束；格式不對時印出的訊息和 `api` 相同。從清單拿掉名稱不受影響；重跑同一份清單時，每個名稱都會再檢查一次。

## 2. 第一次部署的順序與驗收

用 Helm chart [`deploy/knowledge-platform`](../../deploy/knowledge-platform) 部署（#541）。一個 chart，兩個 image：`kp-admission`（`api`、`dispatcher`、六個 CronJob、一次性的 Job、reference projection）與 `kp-canonicalization`（每個 build 的 worker 與 promoter）。chart 不含 CRD、`Ingress`、HPA 與 Helm 或 Argo CD 的 hook；每個容器以 image 的數字 `USER` 執行，`runAsNonRoot`。公司的 CI 建 image，CD 用 Azure Pipeline 加 Argo CD 部署；chart 由 Argo CD 用它內建的 Helm render（使用者 2026-12-10），Helm 3 最新版與 Helm 4 render 出的物件相同。部署設定（values）放在公司的部署 repo，從 [`deploy/pilot-values.example.yaml`](../../deploy/pilot-values.example.yaml) 開始寫；每個值的意思在 [`values.yaml`](../../deploy/knowledge-platform/values.yaml)。這些步驟在本機的 kind 叢集從空的狀態照做過一次，紀錄在 `docs/validation/541/README.md`（不在任何一個 repo，只在來源的 repo；它做過的登記與驅動程式設定，寫在 `kp-admission` 的 `docs/validation/510/README.md` 的例子）。預演和公司環境不同：用 `helm template | kubectl apply`，沒有經過 Argo CD；image 直接載進叢集、`pullPolicy: Never`，沒有經過 registry 與 `imagePullSecrets`；沒有 Istio；ingress 是純 http、每個路徑都開；PostgreSQL 與物件儲存用 `deploy/sit-dependencies.yaml`，所有角色一組憑證，PostgreSQL 沒有備份；Temporal 是 dev server，namespace 由它建；`kp-*` 的 image 是 arm64 的單一架構；模型是假的；inference worker 的資源調低成 2 CPU、3Gi。這幾點在公司環境是第一次。

第 9 步之後的[「資料庫」](#資料庫)、[「物件儲存」](#物件儲存)、[「Temporal」](#temporal)與[「平台的設定」](#平台的設定)是第 1、2 步要對照的細節。

### 叢集端的確認從哪裡跑

- 第 2 節的確認要 `kubectl get`、`kubectl logs`、`kubectl create job --from`、`kubectl delete job`，連得到 Temporal frontend 的 `temporal` CLI，以及到 ClusterIP Service 的 `curl`（第 4 步 `api` 的 `/healthz`）。
- `temporal` 的指令都帶 `--address <temporal.address>`，它是 Temporal frontend 的 `host:port`。這個位址從叢集外可能解析不到；經 port-forward 時要轉哪個 Service，問 Temporal 的管理者（第 5 節[「開始前先問」](#開始前先問)的「Temporal：位址、server 版本、誰建 namespace」）。
- 從哪台機器跑：用 `kubectl port-forward`（測試環境准用，PROD 不准，使用者 2026-12-11），或一台在叢集網路裡的機器。
- `kubectl create job` 與 `kubectl delete job` 會寫入叢集，不是確認：測試環境准，PROD 不准（使用者 2026-12-13，「適用範圍與環境」）。
- `<release>` 是 Argo CD Application 的 release 名稱，chart 的物件都叫 `<release>-…`（例如 Service `<release>-api`）；平台的 Kubernetes namespace 是 Application 部署到的那一個。兩者由公司決定（第 5 節[「開始前先問」](#開始前先問)的「Argo CD 的 Application」）。
- 第 2 節的 `kubectl` 指令都沒寫 `-n`：在每個指令加 `-n <namespace>`（`<namespace>` 是平台的 Kubernetes namespace），或先用下面這一行把目前 context 的 namespace 設成它（[Kubernetes](https://kubernetes.io/docs/reference/kubectl/quick-reference/)）。

  ```
  kubectl config set-context --current --namespace=<namespace>
  ```

### 第 1 步：chart 以外要先有的

開始之前：第 5 節[「開始前先問」](#開始前先問)，要先向公司問的事。

**做什麼**（現場）：

- PostgreSQL 17 以上，兩個空的 database，admission 的與 reference projection 的，各自由平台連線用的角色擁有（[「資料庫」](#資料庫)）；
- 物件儲存的端點與憑證，bucket 可以還不存在（[「物件儲存」](#物件儲存)）；
- Temporal 的 namespace，由 Temporal 的管理者建（[「Temporal」](#temporal)），以及 routing 檢查用的另一個 namespace（下面「怎麼確認」）；
- Vault 同步成 Secret 的每一個值（[「平台的設定」](#平台的設定)的「Secret」）。其中 `workers.reportToken` 與 `referenceProjection.credential` 的原文在第 2 步產生（第 1 節開頭），要在第 3 步同步之前放進 Vault：引用的 Secret 不存在時，pod 的容器不啟動（第 8 節）。例外是模型服務 Secret 的 `headers`（`inference.<queue>.secret`）：它是選用的，少了時 worker 照常啟動，要憑證的端點拒絕它的呼叫（第 8 節）；
- 兩個 image 在 registry 裡。

**怎麼確認**：

- 誰做：
  - 要開發環境（那個 repo 的根目錄 `uv sync --frozen`，第 5 節「開始前先問」的「開發環境」）的這幾項由平台團隊在每個環境做一次，做完告訴部署的人：物件儲存的探測程式與兩個契約測試、`api` 的憑證讀不存在的 key 是 `404`、Temporal 的 priority 與 routing 檢查。部署的人不是平台團隊時不做這幾項。
  - 探測程式、`kp-canonicalization` 的契約測試與 Temporal 的兩項檢查要 `kp-canonicalization` 的開發環境（它裝 torch），`kp-admission` 的契約測試要 `kp-admission` 的，`404` 的檢查兩個都可以。`api` 的儲存憑證換了時，平台團隊再做一次 `404` 的檢查。
  - 部署的人做：PostgreSQL 的版本與擁有者（手上有 `psql` 時）與 Temporal 的 namespace（下面最後兩項）；Temporal 的只要 `temporal` CLI。
- 物件儲存（平台團隊）：對同一個物件儲存上另開的測試 bucket 跑 `kp-canonicalization` 的 `docs/validation/184/storage_probe.py` 與兩個契約測試（第 3 節的「驗收」）。
  - 預期：探測程式以 exit code 0 結束，契約測試照第 3 節說的結果；指令、預期的數字與不對時看哪裡在 `kp-canonicalization` 的 README「現場驗證」（`kp-admission` 的契約測試在它的 README「部署後怎麼測」）。
  - 正式的 bucket 留給第 3 步的 `bucket` Job。探測程式不建 bucket：測試 bucket 要先由有 `s3:CreateBucket` 的帳號建好，或先跑第 3 節的契約測試，它們在 bucket 不存在時建它（同樣要這個權限）。各角色的憑證分開時，只有 `bucket` Job 那一組（`storage.credentialsSecretByRole.prepareBucket`）能建。
  - 探測程式驗的是物件儲存的行為，不是某個角色的權限：它還列出未完成的分段上傳、刪除物件，所以用一組有 `s3:GetObject`、`s3:PutObject`、`s3:ListBucket`、`s3:AbortMultipartUpload`、`s3:ListBucketMultipartUploads` 與 `s3:DeleteObject` 的憑證，例如所有角色共用的 `storage.credentialsSecret`。各角色的憑證分開時，沒有一個角色的權限涵蓋這六項（指南第 6 節「物件儲存」一列），`api` 的那一組也不夠，要另一組有這些權限的憑證。
- `api` 的憑證讀一個不存在的 key 是 `404`，不是 `403`（平台團隊；[「物件儲存」](#物件儲存)的第三點）：
  - 什麼時候跑：正式的 bucket 事先建好時，在這一步就可以跑；由第 3 步的 `bucket` Job 建時，在它完成之後跑。
  - `KP_S3_ENDPOINT` 是 `storage.endpoint`，`KP_S3_BUCKET` 是正式的 bucket，`AWS_REGION` 是 `storage.region`，`AWS_ACCESS_KEY_ID`、`AWS_SECRET_ACCESS_KEY` 是 `api` 那一組（`storage.credentialsSecretByRole.api`，沒設時 `storage.credentialsSecret`）。SIT 的端點是 ClusterIP 的 Service：怎麼從開發機連，在 `kp-canonicalization` 的 README「現場驗證」的「物件儲存」。
  - 設環境變數：第一行照填；第二行單獨執行，貼上 secret key、按 Enter，值不顯示，也不進 shell 的歷史。

    ```
    export KP_S3_ENDPOINT=<storage.endpoint> KP_S3_BUCKET=<storage.bucket> AWS_REGION=<storage.region> AWS_ACCESS_KEY_ID=<api 那一組的 access key id>
    read -rs AWS_SECRET_ACCESS_KEY && export AWS_SECRET_ACCESS_KEY
    ```

  - 指令：

    ```
    .venv/bin/python -c 'import boto3, os; from botocore.config import Config; boto3.client("s3", endpoint_url=os.environ["KP_S3_ENDPOINT"], region_name=os.environ.get("AWS_REGION", "us-east-1"), config=Config(s3={"addressing_style": "path"})).get_object(Bucket=os.environ["KP_S3_BUCKET"], Key="documents/absent-check/files/absent")'
    ```

  - 預期：Python 印出 traceback、以非 0 結束，最後一行有 `(NoSuchKey)`：這就是通過。
  - `(AccessDenied)`：少了 `s3:ListBucket` 或 `s3:GetObject`；`(NoSuchBucket)`：bucket 還不存在，第 3 步的 `bucket` Job 之後再跑。
- Temporal 的 priority 與 routing 檢查（平台團隊）：指令與預期的 `PASS` 那一行在 `kp-canonicalization` 的 README「現場驗證」的「Temporal」。priority 檢查在平台的 Temporal namespace（`temporal.namespace`）跑；routing 檢查不在那裡跑，先請 Temporal 的管理者另建一個 Temporal namespace，給它和 `temporal.namespace` 一樣的 dynamic config。
- 沒有自己的確認的幾項：兩個 database 是空的、兩個 image 在 registry 裡，以及沒有 `psql` 時的擁有者（下面 `psql` 那一項）。其中 admission 的 database 錯了時，第 3 步的 `schema` Job 看得到：
  - 擁有者不是平台連線用的角色：log 有 `permission denied for schema public` 或 `must be owner of database`；
  - 已經有一部分的資料表：exit 1，log 列出缺的。
- image 拉不到時（例如不在 registry 裡），第 3、4 步用它的 pod 不啟動：`kubectl describe pod <pod 的名稱>` 裡容器停在 Waiting，原因是 `ImagePullBackOff`，Kubernetes 以加長的間隔一直重試（[Kubernetes](https://kubernetes.io/docs/concepts/containers/images/)）。
- PostgreSQL 的版本與兩個 database 的擁有者（部署的人，手上有 `psql` 時）：用 `psql` 連上 admission 的 database（同一台 server 上的哪個 database 都可以）跑下面這一行，兩個名稱換成 admission 的與 reference projection 的 database；兩個 database 在不同的 server 時，在各自的 server 上跑（[`pg_database`](https://www.postgresql.org/docs/17/catalog-pg-database.html)、[`pg_get_userbyid`](https://www.postgresql.org/docs/17/functions-info.html)、[`current_setting`](https://www.postgresql.org/docs/17/functions-admin.html)、[`server_version`](https://www.postgresql.org/docs/17/runtime-config-preset.html)）。

  ```
  SELECT current_setting('server_version') AS server_version, datname, pg_get_userbyid(datdba) AS owner FROM pg_database WHERE datname IN ('<admission 的 database>', '<reference projection 的 database>');
  ```

  - 預期：兩列，兩個 database 在不同的 server 時每台一列；名稱打錯時那一列不出現，也沒有錯誤；
  - `server_version` 的主版本是 17 以上；
  - admission 那一列的 `owner` 是 `database.ownerUrl` 的角色，也就是 `database.url` 的角色（[「資料庫」](#資料庫)的「套用的角色」）；reference projection 那一列的是 `referenceProjection.databaseUrl` 裡的使用者。
- Temporal 的 namespace（部署的人）：

  ```
  temporal operator namespace describe --address <temporal.address> --namespace <temporal.namespace>
  ```

  - 預期：`NamespaceInfo.Name` 那一行是 `<temporal.namespace>`；
  - `NamespaceInfo.State` 那一行是 `Registered`。

**出錯時看哪裡**：

- 探測程式有一行 `MISSING`、那一行是 `403`，或契約測試的 skip 原因是 `KP_S3_ENDPOINT not set`：`kp-canonicalization` 的 README「現場驗證」的「物件儲存」的「不對時」。
- `404` 的檢查印出 `(AccessDenied)` 或 `(NoSuchBucket)`：上面那一項。
- priority 檢查印出 `FAIL`：同一份 README「Temporal」的 priority 檢查的「不對時」；routing 檢查印出 `FAIL`：routing 檢查的「`FAIL` 時」那一點。
- namespace 找不到：問 Temporal 的管理者（第 5 節「開始前先問」的「Temporal：位址、server 版本、誰建 namespace」）。
- PostgreSQL 的版本或擁有者角色：[「資料庫」](#資料庫)，第 3 節 PostgreSQL 表的「版本」「角色與 schema」。
- 物件儲存的 conditional write、版本保留：第 3 節 MinIO 表的「conditional write」「bucket」。

### 第 2 步：寫部署設定

**做什麼**：

- 每把 credential 用第 1 節開頭的三行產生、算出 digest、印出原文，把 digest 寫進 `admission.credentials`、`pipelines`、`pepCredentials` 與 `referenceProjection.queryUsers`；原文交給用它呼叫的一方放進它的 Vault，平台的 namespace 只同步 `workers.reportToken` 與 `referenceProjection.credential` 兩把（第 1 節）。
- `deployment: pilot`（`api` 只在它是 `pilot` 時以 allow-all 授權啟動，留空時 render 失敗）。`tenant` 要等於每個 Source credential 的 `tenant_id`，沒有任何檢查（[第 1 節](#1-設定值的格式)的 `tenant_id`）。
- `profiles` 的 key 怎麼寫：[第 5 步](#第-5-步promoter-切-current)；`promoter.tag` 用最新的 image（第 5 步的「出錯時看哪裡」）。`profiles` 列出每個 Processing Profile 版本的 `builds`、`current` 與 `queues`（照抄 profile 檔的 `queues`；`paper-pdf@1` 是五條，`markdown@1` 是沒有 `d3` 的四條，沒有東西自動檢查兩者一致）；`admission.adoption` 寫每個要收的格式，chart 從同一個 `profiles` 項目補上 `queues`。
- `admission.knowledgeProfiles` 列每個 Source 要求的讀取端：第一次部署可以和讀取端在同一次同步；之後加讀取端照下面「加一個讀取端」。其中一個 Source 是平台團隊的驗證 Source（第 9 步的[「驗證 Source」](#驗證-source)），第 9 步的「摘要服務」與驗收用它：用它呼叫的是平台團隊，所以它的原文交給平台團隊，留在平台團隊的 Vault，第 9 步由平台團隊跑。
- CD 的 pipeline 在 Argo CD 同步之前，用要上線的 image 跑下面的指令（要 helm、docker 與 python3；它只執行 image 裡的 `kp-admission`），以 0 結束才往下：

  ```
  deploy/check-config <admission image> -f <values>
  ```

**怎麼確認**：

- `deploy/check-config` 以 0 結束、不印任何東西。
- 它先用同一份 values 對整個 chart 跑 `helm template`，所以以 0 結束時 render 也成功了，不用另外跑。

**出錯時看哪裡**：

- 以 2 結束：五個 JSON 設定有不合法的，每個印一行，帶位置與原因（第 1 節）。
- 以 1 結束、印出 `Error: execution error at (knowledge-platform/templates/<檔>:<行>:<欄>): <原因>`：render 失敗。常見的原因有：
  - 必填的值是空的（`<名稱> is required`）；
  - `current` 不在 `builds`；
  - 採用的版本在 `profiles` 沒有 build；
  - 某個版本宣告的 queue 在 `workers.queues` 沒有 pod；
  - `profiles.<版本>.models` 不是 map、有 `vlm`、`summary`、`d3` 以外的 key 或那個版本沒宣告的 queue、有不是字串的值。

### 第 3 步：合併，Argo CD 同步

**做什麼**：

- 所有物件一起建立；一次性的 Job 各跑一次：
  - `schema`（`kp-admission apply-schema`，用 `database.ownerUrl`）
  - `bucket`（`prepare-bucket`，用 `storage.credentialsSecretByRole.prepareBucket` 的憑證，沒設時 `storage.credentialsSecret`）
  - `search-attributes`（`register-search-attributes`）
  - 每個 Source 一個 `set-profile`。
- Job 的名稱帶整個 pod template 的 hash：換 image、參數、`PGOPTIONS`、資源或 annotation 就是新的 Job，舊的由 Argo CD prune（Application 要開 `syncPolicy.automated.prune`，Argo CD 預設是關的）。

**怎麼確認**：

- Job 的名稱是 `<release>-<Job>-<8 個十六進位字元>`（`<Job>` 是 `schema`、`bucket`、`search-attributes` 或 `set-profile`）。找名稱：

  ```
  kubectl get jobs -l app.kubernetes.io/instance=<release>,app.kubernetes.io/component=<Job>
  ```

- `set-profile` 每個 Source 一個 Job；哪個 Job 是哪個 Source，看 annotation `kp/command`（它的參數，Source 在 `--tenant <tenant>` 之後）：

  ```
  kubectl get jobs -l app.kubernetes.io/instance=<release>,app.kubernetes.io/component=set-profile -o jsonpath='{range .items[*]}{.metadata.name}{" "}{.metadata.annotations.kp/command}{"\n"}{end}'
  ```

- 成功的那個 pod 的 log，`<Job 的名稱>` 是上面找到的：

  ```
  kubectl logs "$(kubectl get pods -l job-name=<Job 的名稱> --field-selector=status.phase=Succeeded -o name)"
  ```

- 第一次部署時預期：
  - `schema`：`{"schema": "applied"}`
  - `bucket`：`{"bucket": "created", "lifecycle": "set"}`
  - `bucket`，bucket 事先建好時：`{"bucket": "present", "lifecycle": "set"}`
  - `search-attributes`：`{"registered": ["DocumentUid", "SourceRevisionId", "TraceId"], "present": []}`
  - `set-profile`：`{"profile_seq": "<UUID>"}`
- 再跑一次時預期（什麼都不改）：
  - `schema`：`{"schema": "present"}`
  - `bucket`：`{"bucket": "present", "lifecycle": "present"}`
  - `search-attributes`：`{"registered": [], "present": ["DocumentUid", "SourceRevisionId", "TraceId"]}`
  - `set-profile`：清單沒變時，和上一次相同的 `profile_seq`
- `kubectl logs job/<Job 的名稱>` 只讀其中一個 pod：第一次同步時它可能是 `set-profile` 失敗的那一個（下面「出錯時看哪裡」），印出 `relation "source" does not exist` 的 traceback。
- 指令什麼都不印或印出 kubectl 的錯誤（沒有給 pod）時，還沒有 pod 成功，例如 `set-profile` 還在 backoff：等 `kubectl get jobs` 的 COMPLETIONS 是 `1/1` 再跑一次。
- 第一次部署、正式的 bucket 由 `bucket` Job 建時，它完成之後就跑第 1 步的 `404` 檢查（平台團隊）。
- 直接查 search attribute 與生命週期規則：`kp-admission` 的 README「部署後怎麼測」。

**出錯時看哪裡**：Job 的 pod log。

- `set-profile` 比 schema 先跑時失敗，由 backoff 重跑。
- `schema` exit 1：資料庫只有一部分的資料表，log 列出缺的，不會自己修；`permission denied for schema public` 或 `must be owner of database`：角色不是 database 的擁有者。
- `search-attributes` exit 1：名稱已註冊成別的型別，Temporal 改不了型別，要換 namespace。
- `bucket` exit 1：事先建好的 bucket 開過版本保留，刪除只會加上標記、內容還在（第 3 節），要換一個沒開過的 bucket。
- 修好原因之後要讓 Job 再跑一次：設定沒變時 Job 的名稱也不變，不會自己重跑，做法在下面「重跑一次性的 Job」。
- Job 一直沒有完成、pod 還在跑：有 Istio sidecar 時，第 5 節[「開始前先問」](#開始前先問)的「Istio 與 Job」。
- pod 的容器不啟動：看 `kubectl describe pod <pod 的名稱>` 的 event，說找不到 Secret 或 key 時，是它引用的 Secret 或 key 不存在（[第 8 節](#8-平台的-credential-與-secret)）；SIT 從範例值開始時的例子在第 5 節「SIT：從範例值開始時要改的」。

### 第 4 步：Deployment 收斂

**做什麼**：Job 完成之前，`dispatcher` 因為沒有資料表、worker 因為 bucket 不存在（log 有 `NoSuchBucket`）而結束並被重啟，是正常的；之後不再重啟。

**怎麼確認**：

- `kubectl get deploy` 每個都 available（worker 的 Deployment 名稱：第 6 節[「worker 的 build」](#worker-的-build)）。
- `dispatcher` 的 pod 沒有在重啟：下面的指令再跑一次，RESTARTS 不再增加。它沒有 probe，只看 available 不夠（第 6 節[「admission 的 image 與 migration」](#admission-的-image-與-migration)的「換 image」同樣這樣看）。

  ```
  kubectl get pods -l app.kubernetes.io/instance=<release>,app.kubernetes.io/component=dispatcher
  ```

- 資料庫的連線：
  - `dispatcher` 讀和 `api` 同一個 `database.url`，連不到資料庫時結束、被重啟，所以上面的 RESTARTS 檢查也涵蓋這個 URL；第 3 步的 `set-profile` Job 與第 7 步的 `reconcile`、`expire`、`enforce`、`declare`、`scan`、`apply-adoption` 也讀它。`schema` Job 讀的是 `database.ownerUrl`，和 `database.url` 是同一個角色（[「資料庫」](#資料庫)的「套用的角色」）。
  - `api` 的 probe 看不到資料庫的問題：`/healthz` 刻意不讀資料庫（資料庫停機時不讓 pod 被重啟，下面「維運上要知道的幾件事」）。`api` 每 15 秒用自己的連線查一次資料庫，查不到時寫一行 warning `job metrics not measured: <錯誤的類型>`。讀每個 `api` pod 最近一分鐘的 log：

    ```
    kubectl logs -l app.kubernetes.io/instance=<release>,app.kubernetes.io/component=api --since=1m --tail=-1 --prefix
    ```

    - 預期：沒有 `job metrics not measured` 的行。第 3 步的 `schema` Job 完成之前有這一行是正常的：資料表還不存在。
- `api` 的 `GET /healthz` 回 `200`（它不讀資料庫，資料庫停機時也是 `200`）。入口第 8 步才有，所以從叢集網路裡打，或經 port-forward（上面「叢集端的確認從哪裡跑」）：第一行在背景開 port-forward，等它印出 `Forwarding from …` 再跑第二行，第二行印出狀態碼；做完用第三行停掉 port-forward。`<admission.api.port>` 預設 8080。

  ```
  kubectl port-forward svc/<release>-api <本機 port>:<admission.api.port> &
  curl -s -o /dev/null -w '%{http_code}\n' http://127.0.0.1:<本機 port>/healthz
  kill $!
  ```

  - 預期：`200`
- `dispatcher` 與 worker 沒有健康檢查端點，worker 的 readiness 是它的 metrics port 開了。
- worker 連上 Temporal、開始 poll，與 vlm、summary、d3 worker 啟動 log 的 `model name sent to <service>: <名稱>`：怎麼看在 `kp-canonicalization` 的 README「現場驗證」的「worker 啟動」。

**出錯時看哪裡**：

- worker 以 exit code 2（設定錯）或 1（連不到 Temporal，或 bucket 還不存在）結束：每種原因在 `kp-canonicalization` 的 README「現場驗證」的「worker 啟動」；stderr 說是哪一個。
- 以 2 結束的 worker 永遠不 ready，promoter 看不到它，只有 Deployment 的 readiness 告警看得到（#137）。
- 有 Istio sidecar、叢集關掉了 probe 的改寫時，worker 與 puller 沒起來也可能是 ready：第 5 節[「開始前先問」](#開始前先問)的「Istio 有沒有關掉 probe 的改寫」。
- pod 的容器不啟動：看 `kubectl describe pod <pod 的名稱>` 的 event，說找不到 Secret 或 key 時，是它引用的 Secret 或 key 不存在（[第 8 節](#8-平台的-credential-與-secret)）。

### 第 5 步：promoter 切 current

**做什麼**：CronJob 每分鐘一次，等 Temporal 列出這個 build 的每條 queue，再把它設成 current。

**怎麼確認**：

- `profiles` 的每個版本各查一次。`<版本>` 就是 `profiles` 的 key（例如 `paper-pdf-1`、`markdown-1`）：Processing Profile 版本的 `@` 換成 `-`，`admission.adoption` 的 `paper-pdf@1` 就是 `profiles.paper-pdf-1`。

  ```
  temporal worker deployment describe --address <temporal.address> --namespace <temporal.namespace> --name <版本>
  ```

  - 預期：`CurrentVersionBuildID` 那一行是那個版本的 `current`。
- 切過去的那一次執行，log 有 `<版本>: current <原來的 build，第一次部署是 none> -> <build>`。讀 promoter 的 log（每行是 JSON，看 `message`）：

  ```
  kubectl logs -l app.kubernetes.io/instance=<release>,app.kubernetes.io/component=promoter --tail=-1 --prefix
  ```

  - 一個 pod 還在啟動時整個指令失敗：再跑一次。
  - 叢集只留最後一次成功的執行，所以之後要從公司的 log 系統找。
- 只看 `promoter ok` 不夠：還在等的執行也以它結束。

**出錯時看哪裡**：

- 等待中的 log 說在等什麼：`no pod of it has polled yet`、`<build> has not polled yet`、`<build> has no version in Temporal yet`、`<build> does not poll [...] yet`；
- 十分鐘還沒切過去時 `ERROR` 並 exit 1。
- 它跑的 image 要含每個列出的版本的 profile 檔（`promoter.tag` 用最新的），否則它等五條 queue，`markdown-1` 一直不會變成 current。

### 第 6 步：採用

**做什麼**：

- `apply-adoption` 每分鐘一次：等 profile 宣告的 queue 都在 current build 上，再用一份合成的測試頁（Markdown 是一份帶一張 PNG 附件的小文件）跑一次 workflow，結果是 `complete` 才套用。
- VLM 與 d3 服務（只有 PDF 要 d3）要連得到，回報用的 token 要已設好（沒設時每次測試 workflow 的回報被拒，晚一兩分鐘才結束；怎麼驗：`kp-admission` 的 README「部署後怎麼測」）。
- **測試頁不呼叫摘要服務**：`document-summary` 一節一節寫句子。
  - 一節是一個標題到下一個標題之間的段落與清單項目（表格與程式碼不算），比 500 小的節併進上一層標題的節；大小是字元數，一個中日韓字元算 4.5。
  - 只有大小 500 以上的節有句子（`kp-canonicalization` 的 `src/kp_canonicalization/methods/document_summary/__init__.py` 的 `MIN_SECTION_SIZE`），測試頁的每一節都比它小。
  - 摘要服務的位址或模型名稱錯了，採用照樣通過，第一份有這種節的文件才失敗；所以摘要的名稱在第 4 步的啟動 log 對，送件的路徑有了之後，照第 9 步的[「摘要服務」](#摘要服務)送一份有大小 500 以上的節的文件確認。
  - 「採用前的測試頁要讓每個宣告了的模型服務都收到請求」（#565）做完之後，採用就會擋下摘要服務的錯誤，第 9 步的那一項就不需要了。

**怎麼確認**：

- 每個 media type 的 log 有一行 `"result": "applied"`，或已經是 `skipped`（同一個宣告已經生效）：叢集只留最後一次成功的執行（第 7 步），一分鐘後下一次執行取代它，log 就只有 `skipped`，這也是通過。讀 `apply-adoption` 的 log（一個 pod 還在啟動時整個指令失敗：再跑一次）：

  ```
  kubectl logs -l app.kubernetes.io/instance=<release>,app.kubernetes.io/component=apply-adoption --tail=-1 --prefix
  ```

- Prometheus 開始抓 `api` 之後看得到的值：第 8 步。

**出錯時看哪裡**：之前是 `waiting`，`reason` 說在等什麼：

- `not_deployed`、`no_current_build`、`queues_not_polled`、`routing_in_progress`、`check_started`、`check_running`
- `check_failed`（失敗的測試 workflow 十分鐘後才換新的；log 的 `check_id` 是它的 workflow ID。請求被拒或服務答不了時，它在 Temporal 的狀態是 Completed，不是 Failed，原因在它的結果裡：下面的指令的 `error`；`error.metadata.item_id` 是哪個 method 的項目，`error.metadata.status` 是端點回的狀態碼。不是 Completed 時看它的 history）

  ```
  temporal workflow result --address <temporal.address> --namespace <temporal.namespace> --workflow-id <check_id>
  ```

- `no_check_file`（這個格式沒有測試檔，目前只有 PDF 與 Markdown 有）。
- 端點拒絕請求時，測試 workflow 以 `INFERENCE_REQUEST_REJECTED` 失敗，狀態是 `check_failed`：
  - 狀態碼 401 或 403 是 `headers` 錯（憑證寫在 `headers` 裡，例如 `Authorization`；啟動 log 的 `model name sent to` 那一行的 `headers` 列出送的 header 名稱），404 多半是模型名稱或 `baseUrl` 錯。
  - 結果只指出第一個被拒的服務（VLM 先於 d3），所以改值之前照第 4 步把每個模型 worker 的啟動 log 都對過，一次改完。
  - 值改對之後不用手動做任何事：下一次測試在失敗的那一次開始十分鐘後才開始，之後一兩分鐘內變成 `applied`，從失敗的那一次算起最多約 11 分鐘；新的 pod 起來之前就開始的那一次可能再失敗一次，要再等十分鐘。
- `gate_unavailable`（連不到 Temporal 或物件儲存，exit code 1；bucket 建好之前也是這個）。

`KP_ADOPTION` 不是 JSON 物件時 exit code 2。`refused` 時 exit code 1，`reason` 是違反的規則（規格 §3）。

### 第 7 步：CronJob

**做什麼**：`reconcile` 與 `scan` 每 5 分鐘，`enforce`、`declare` 與 `apply-adoption` 每分鐘，`expire` 每小時，都是 `concurrencyPolicy: Forbid`；promoter 每分鐘。

**怎麼確認**：

- 每個至少成功跑完一次：`kubectl get jobs` 列出每個 CronJob 最後一次成功的執行與最多 3 次失敗的（`successfulJobsHistoryLimit: 1`、`failedJobsHistoryLimit: 3`，promoter 也是），名稱是 `<release>-<CronJob>-<數字>`（例如 `<release>-apply-adoption-<數字>`），COMPLETIONS 是 `1/1` 的是成功的那一次。
- 讀一個 CronJob 的 log，`<CronJob>` 是 `reconcile`、`expire`、`enforce`、`declare`、`scan` 或 `apply-adoption`（`--prefix` 在每行前面寫出是哪個 pod）：

  ```
  kubectl logs -l app.kubernetes.io/instance=<release>,app.kubernetes.io/component=<CronJob> --tail=-1 --prefix
  ```

  - 一個 pod 還在啟動時整個指令失敗：再跑一次。
  - 下面的預期值印在 stdout，是每次執行的最後一行；它前面可能有寫在 stderr 的 JSON log 行（`kubectl logs` 兩者都讀），例如 `scan` 每次先寫一行 `"message": "scan run"`。
- 第一次部署、還沒有文件時，每次執行預期印：
  - `reconcile`：`{}`
  - `enforce`：`{}`
  - `scan`：`{}`
  - `expire`：`{"expired": 0, "cleaned": 0, "left": 0}`
  - `declare`：stdout 什麼都不印，以 0 結束；`kubectl logs` 讀到的它寫在 stderr 的 JSON log 行不是失敗
  - `apply-adoption`：只寫 log（第 6 步）；promoter 也是（第 5 步）
- 之後：`reconcile`、`enforce` 與 `scan` 有事可做時印計數，沒有時印 `{}`；宣告的還原還沒套用時，`enforce` 印 `{"suspended_restore": <刪除數>}`（第 7 節）。`declare` 只在套用或拒絕一個宣告時印一行，已經套用過的宣告不再印。
- `expire` 等下一個整點；測試環境也可以用下面的指令跑一次（「適用範圍與環境」）。

  ```
  kubectl create job --from=cronjob/<release>-expire <名稱>
  kubectl get job <名稱>
  kubectl logs job/<名稱>
  ```

  - 第二行重跑到 COMPLETIONS 是 `1/1`，再跑第三行讀它的 log；
  - 預期：`{"expired": 0, "cleaned": 0, "left": 0}`。

**出錯時看哪裡**：

- 第一次同步的前幾分鐘，schema 與 bucket 還沒好時跑到的那幾次會失敗（`kubectl get jobs` 看得到 `Failed`），之後正常：看每個 CronJob 最近一次的結果。
- 叢集只留每個 CronJob 最後一次成功的與最多 3 次失敗的執行，留下的也在結束一天後自動刪掉（`ttlSecondsAfterFinished`）。
- `reconcile` 連不到 Temporal、`expire` 有 batch 沒清完、`declare` 拒絕宣告時以非 0 結束；它們的 gauge 由 `api` 匯出（下面「維運上要知道的幾件事」）。

### 第 8 步：ingress

**做什麼**（infra team）：

- 指向 Service `<release>-api` 的 `http` port（`admission.api.port`，預設 8080）。
- Prometheus 抓這些 Service 背後的每個 pod：`<release>-api` 與 `<release>-dispatcher-metrics` 的 `metrics` port、reference projection 兩個 Service 的 `metrics` port，以及每個 worker pod 的 `metrics` 與 `sdk-metrics` port（worker 沒有 Service；label、port 與讀法在第 9 節）。
- Source 要連得到 `/v1/`，以及 API 頁面 `/docs`、`/redoc` 和它們讀的 `/openapi.json`。這三個頁面不用 credential，連得到 ingress 的人都讀得到，`/openapi.json` 列出整個 API。
- SIT 的 ingress 可以全開；PROD 關哪些路徑在 PROD 之前決定（2026-12-13 的裁決，取代「對外只開放 `/v1/`」）。
- 上傳路徑放寬 body 上限、關閉緩衝、放寬 timeout（指南第 6.2 節）。

**怎麼確認**：

- 下面的 `<admission.publicUrl>` 貼上那個值本身，它已經是 `https://` 開頭的 origin，例如 `https://kp.example`。入口的憑證由私有 CA 簽時，每個 `curl` 都加 `--cacert <CA 檔>`。
- 從 Source 的網段連得到 `/v1/`：不帶 credential 的下面這個呼叫印出 `401`，表示它到了 `api`（沒帶 credential 時什麼都不改）。

  ```
  curl -s -o /dev/null -w '%{http_code}\n' -X PUT <admission.publicUrl>/v1/resources/reach-check
  ```

  - 預期：`401`
  - 其他狀態碼或連不到：ingress 沒有把 `/v1/` 指到 `api`（上面「做什麼」）。
- `/docs`：

  ```
  curl -s -o /dev/null -w '%{http_code}\n' <admission.publicUrl>/docs
  ```

  - 預期：`200`
- 瀏覽器開 `/docs`：頁面標題是 `Knowledge Platform API`，先列出 Source 的 `/v1/` 各組（Resources、Submitting、Requests、Documents、Canonical content），再列出 `Internal:` 開頭的各組（它的 script 從 `cdn.jsdelivr.net` 載入，瀏覽器要連得到）。
- Prometheus 抓得到 `api` 之後：每個採用的 media type 有一個 `kp_admission_adoption_status` 的 series 值是 `1`，它的 label 是 `media_type`、`result`（第 6 步之後是 `applied`，再之後是 `skipped`）與 `reason`（`waiting` 時說在等什麼，第 6 步「出錯時看哪裡」）。
- ingress 全開時，內部路徑也連得到，只靠各自的 credential 擋：不帶 credential 的下面這個呼叫印出 `401`（路徑要寫完整，`/authz` 是 `404`）。ingress 沒開內部路徑時，這個呼叫連不到也對。

  ```
  curl -s -o /dev/null -w '%{http_code}\n' -X POST <admission.publicUrl>/authz/v1/check
  ```

- PROD 決定關哪些路徑之後，再檢查那些路徑連不到。

**出錯時看哪裡**：

- 指南第 6.2 節。
- 零星的呼叫（不是每一個）回 `502` 或 `503`、沒有 `X-Trace-Id`，直接連到 `api` 的那個代理（有 sidecar 時是 `api` pod 的 `istio-proxy`）的 log 說 upstream 的連線被關或被 reset（Envoy 的 access log 是 response flag `UC`，帶 `503`，[Envoy 的文件](https://www.envoyproxy.io/docs/envoy/latest/configuration/advanced/substitution_formatter)）：代理對 `api` 連線的閒置逾時不比 `api` 的短（第 5 節「開始前先問」）。

### 第 9 步：驗收

**做什麼**（平台團隊）：

- 從 Source 的網段，用[驗證 Source](#驗證-source)（下面）的 credential 跑 `kp-admission` 的 Source API 文件 `docs/api/source-api.md` 第 3 節的 quick start（它送一份 PDF）；之後照下面[「摘要服務」](#摘要服務)再送一份文件。
- 這一步由平台團隊跑：驗證 Source 的 credential 原文交給用它呼叫的平台團隊，留在平台團隊的 Vault（[第 1 節](#1-設定值的格式)、第 2 步）。部署的人不是平台團隊時，做完第 1 到 8 步，通知平台團隊。

**怎麼確認**：quick start 每一步的預期在下表。request 與文件狀態依 `admission.knowledgeProfiles` 分三種情況，一種一列；照 pilot 的範例值（reference projection 開著，驗證 Source `platform-verify` 要求 `retrieval`）看到的是「要求的讀取端在跑」那兩列。

| 步驟 | 預期 |
|---|---|
| 登記 Resource | `201`；再呼叫一次 `200` |
| 宣告 | `201`；`uploads[].url` 的開頭是對外網址（`KP_ADMISSION_PUBLIC_URL`） |
| 上傳 | `204` |
| finalize | `202`，item 帶 `request_id` |
| `GET /v1/requests/{request_id}` | 先是 `queued`，worker 開始回報後是 `processing`、`phase` 是 `canonical` |
| `GET /v1/requests/{request_id}`：Source 沒有要求任何讀取端 | 之後是 `succeeded`，`projections` 是空的 |
| `GET /v1/requests/{request_id}`：要求的讀取端還沒開始拿文件 | 之後是 `processing`、`phase` 是 `projections`，`projections` 每一列都是 `waiting`，沒有 `error` |
| `GET /v1/requests/{request_id}`：要求的讀取端在跑（pilot 的範例值） | 它寫完這份文件之後是 `succeeded`，那一列是 `served` |
| `GET /v1/documents/{document_id}/status` | `canonical.state` 是 `ready`，`latest` 是上面那個 request |
| `GET /v1/documents/{document_id}/status`：Source 沒有要求任何讀取端 | `readiness` 是 `canonical_ready`，`serving` 是空的 |
| `GET /v1/documents/{document_id}/status`：要求的讀取端還沒開始拿文件 | `readiness` 是 `canonical_ready`，`serving` 每一列都是 `not_ready` |
| `GET /v1/documents/{document_id}/status`：要求的讀取端在跑（pilot 的範例值） | 每個要求的讀取端都寫完這一版時，`readiness` 是 `ready`，`serving` 每一列都是 `ready` |

要等多久：

- 參考時間：`kp-admission` 的 `docs/validation/586/README.md` 2026-12-13 在一台 arm64 筆電上量的，平台的各個程式直接跑在那台機器上（沒有 Kubernetes），用的是開發用的 Processing Profile 檔（`paper-pdf-dev`、`markdown-dev`），不是發布的 `paper-pdf@1` 與 `markdown@1`；VLM 與摘要是經網路呼叫的 Sonnet 5.5，d3 是本機的 d3-mini、一次一個請求，文件一次送一份。從 finalize 到 reference projection 寫完：
  - PDF，12、22、31 頁的三篇論文：46.13、56.42、100.90 秒；
  - Markdown 三份：13.24、16.09、16.74 秒。
- 這些不是公司環境的數字；quick start 的 PDF 與「摘要服務」的文件也不是量過的那幾份。
- 從 finalize 算起 10 分鐘 request 還沒到上表預期的狀態：照下面[「結果不如預期時」](#結果不如預期時)查。這個門檻約是上面最慢值的六倍，不是量出來的；公司的量測（#203）出來之後換掉。
- 平台自己的訊號照[第 1 節](#1-設定值的格式)的 `KP_PIPELINES`：派送後 `start_deadline_s`（1800 秒）內沒有第一筆回報，或兩筆回報之間超過 `update_interval_s`（1800 秒）時，request 與文件狀態的 `latest` 的 `error` 是 `PROGRESS_STALLED`。

**出錯時看哪裡**：下面[「結果不如預期時」](#結果不如預期時)。

#### 驗證 Source

平台團隊在每個環境登記一個自己用的 Source（例如 `platform-verify`），credential 有 `submit` 與 `manage_relations`，原文由寫部署設定的人產生後交給平台團隊、留在平台團隊的 Vault（[第 1 節](#1-設定值的格式)、第 2 步），所以第 9 步由平台團隊跑；要驗 reference projection 時，它的 Knowledge Profile 要求 `retrieval`（`admission.knowledgeProfiles`）。它一直留著，升級之後重跑第 9 步與「摘要服務」也用它；驗完只刪它送的文件（`DELETE /v1/documents/{document_id}`），不移除這個 Source。這樣測試文件不會混進真的 Source 的文件與額度。

#### 摘要服務

採用前的測試頁不呼叫摘要服務，摘要服務的位址或名稱錯了採用照樣通過（第 6 步）：這一項另外確認它。

- **做什麼**：
  - 用驗證 Source，照同一個 quick start 送一份有大小 500 以上的節（第 6 步）的文件。
  - 本文所在的 repo 的 `README.md` 就是一份（`text/markdown`，沒有圖片；Markdown 怎麼宣告在 Source API 文件第 5.5 節），它只經過 `markdown-1` 的 summary worker。`paper-pdf-1` 的要一份 PDF：產物 repo 沒有附（唯一的 PDF 是採用的測試頁，刻意比門檻小），平台團隊自己帶一份內文有這種節的 PDF，例如一篇論文。
  - 確認之後由同一個 Source 用 `DELETE /v1/documents/{document_id}` 刪掉（Source API 文件第 8 節）。驗證 Source 要求 `retrieval` 時，這份文件也會進 reference projection。
- **怎麼確認**：
  - 預期：request 是 `succeeded`；
  - 驗證 Source 要求 `retrieval`、reference projection 在跑時，那一列是 `served`；沒有要求讀取端時，`projections` 是空的（上表）。
  - 要等多久：門檻與平台的訊號和第 9 步相同；參考時間 Markdown 看第 9 步「要等多久」的三份 Markdown，PDF 看三篇論文。
- **出錯時看哪裡**：request 是 `failed`：下面「結果不如預期時」的「短的文件 `succeeded`，有大小 500 以上的節的文件 `failed`」那一列。名稱改對之前失敗的文件不用重送（同一列）。

#### 交給 Source 的

`kp-admission` 的 Source API 文件 `docs/api/source-api.md` 第 4 節「Before you start」列的每一項；Source 呼叫的 origin（`admission.publicUrl`）；以及只有部署的人知道的兩項：入口的憑證由私有 CA 簽時，那個 CA 的憑證（第 5 節「開始前先問」）；Canonical 內容規格的位置，`kp-admission` 的 `docs/design/knowledge-platform-canonical-content-spec.md`（`kp-canonicalization` 也有一份）。

#### 結果不如預期時

| 現象 | 可能的原因 |
|---|---|
| `api` 一啟動就結束，exit code 2 | 設定缺少或格式不對；stderr 會印出是哪一個。`KP_AUTHZ_PEP_CREDENTIALS`、`KP_CREDENTIALS`、`KP_PIPELINES`、`KP_SOURCES` 與 `KP_HANDOFF_DECLARATIONS` 的每個錯誤還印出位置與原因（第 1 節）。這五個 JSON 設定在合併之前用 `check-config` 先驗（第 2 節第 2 步）；其他設定它不驗 |
| 每個呼叫都是 `401` | credential 的 digest 沒有寫進 `KP_CREDENTIALS`，或算 digest 時多了換行 |
| 登記 Resource 回 `403` | 這把 credential 沒有 `manage_relations` |
| 每個呼叫都是 `503 UNAVAILABLE` | `api` 連不到資料庫：看第 2 節第 4 步「資料庫的連線」的 `api` log 有沒有 `job metrics not measured` |
| 某一種格式的 item 都是 `UNSUPPORTED_FORMAT` | 那個 media type 在第 6 步的採用還沒套用：看 `apply-adoption` 的 log 停在哪個 `reason` |
| 每個宣告的 item 都是 `RESOURCE_NOT_FOUND` | Resource 還沒登記，或登記在另一個 Source 底下 |
| `uploads[].url` 是錯的主機 | `KP_ADMISSION_PUBLIC_URL` 的值不是 ingress 的對外 origin |
| 上傳回 `413`，或連線被中斷，回應沒有 `X-Trace-Id` | 被 ingress 或 sidecar 擋下：body 上限、緩衝或 timeout（指南第 6.2 節） |
| 上傳一直回 `503` | storage 連不到，或憑證少了 `s3:PutObject`、`s3:AbortMultipartUpload` |
| finalize 一直回 `503` | storage 連不到，或憑證少了 `s3:ListBucket` |
| request 一直是 `queued` | dispatcher 沒在跑、連不到 Temporal，或沒有 worker 在輪詢那個 task queue |
| request 不經過 `phase: canonical`，幾分鐘後直接進入 `phase: projections`，或變成 `succeeded`、`failed` | 回報沒送到，結果是 reconciler 補記的。檢查 `KP_PIPELINES`、worker 的 `KP_ADMISSION_URL` 與 `KP_ADMISSION_TOKEN`。token 沒有登記時，`api` 的 warning log 有 `call without a registered pipeline credential from <peer>`；這種 `401` 在對到 route 之前就回了，不算進 `kp_api_calls_total` |
| 短的文件 `succeeded`，有大小 500 以上的節的文件 `failed`（第 2 節第 6 步） | 先看摘要服務的設定：採用前的測試頁不呼叫它（第 2 節第 6 步）。request 的 `error.reason` 是 `INFERENCE_REQUEST_REJECTED` 時，端點拒絕了請求，summary worker 的 log 有一行同名的 warning，帶端點回的 `status`：多半是 `profiles.<版本>.models` 的 `summary`、`inference.summary.baseUrl` 或它的 Secret 錯（第 2 節第 6 步的狀態碼對照）；是 `ENRICHMENT_INCOMPLETE` 時多半是連不到摘要服務。對照 summary worker 啟動 log 的 `model name sent to summary` 改對之後，Source 不用重送：狀態碼是 401、403、404 或 3xx、或連不到時，這個失敗是 `retryable: true`，scan 會在 10 分鐘到 1 小時的間隔內重跑它；要早一點，Source 再宣告一次同樣的檔案（`kp-admission` 的 Source API 文件 `docs/api/source-api.md` 第 6.2 節） |
| `readiness` 一直是 `canonical_ready`，request 停在 `phase: projections` | 讀取端還沒部署或還沒開始拿文件時是正常的結果：讀取端不呼叫 `take` 時，列一直是 `waiting`，沒有錯誤（規格 §7.2）；之後加的讀取端照下面「加一個讀取端」，確認它在 `take` 之後才列進 Knowledge Profile。已經列進去、而它一時不會開始拿時，先和那個 Source 的 owner 說好，再把它從那個 Source 的清單拿掉（清單只剩它時寫 `[]`，拿掉那個 key 什麼都不改；下面「平台的設定」的 Knowledge Profile 一條）：`set-profile` 把它從還在等的 request 記下的讀取端裡拿掉，這些 request 只等剩下的讀取端，之後把它列回去也不會讓它們再等它（規格 §5.5）。清單只剩它時，Job 跑完這些 request 就是 `succeeded`、`projections` 是空的，文件仍是 `canonical_ready`：和下一列的現象相同，這裡是預期的結果。它開始 `take` 之後照「加一個讀取端」列回去。讀取端在跑卻還是這樣：`set-profile` 只在執行時拒絕沒登記的名稱，所以檢查它和 `api` 讀的 `KP_PIPELINES` 相同、讀取端的登記之後沒有被拿掉，以及 `set-profile` 檢查名稱之前寫進的 Knowledge Profile 沒有打錯的名稱；credential 不在 `KP_PIPELINES` 時它的 `take` 都是 `401`，`api` 的 warning log 有 `call without a registered pipeline credential from <peer>`，不算進 `kp_api_calls_total`（第 1 節） |
| `knowledgeProfiles` 要求了讀取端，request 卻直接 `succeeded`、`projections` 是空的，`readiness` 是 `canonical_ready` | Knowledge Profile 沒有寫到這個 Source：chart 的 `tenant` 和 Source credential 的 `tenant_id` 不同（沒有任何檢查比對兩者，第 1 節），或這個 Source 的 `set-profile` Job 沒有成功（第 2 節第 3 步） |

### 資料庫

- **版本**：PostgreSQL 17 以上（`transaction_timeout` 是 17 才有的參數）。pilot 不放 PgBouncer，每個角色直接連 PostgreSQL（使用者 2026-12-10，[#542 的紀錄](https://github.com/davidlinnnn/data-ingestion/issues/542#issuecomment-7587943915)）；instance 的參數、備份與還原在 #542 與第 3 節。
- **`schema.sql` 設的參數**：只有 database 層級的兩個逾時，`transaction_timeout = 60s` 與 `idle_in_transaction_session_timeout = 30s`（暫定；第 3 節「交易逾時」）。
- **index 與 extension**：不用手動建。`schema.sql` 含全部 11 個 index 與 `authz` schema，也含 0008 為止每個 migration 的結果；不用任何 extension。
- **套用的角色**：database 的擁有者（`ALTER DATABASE` 要它）。`schema.sql` 沒有 `GRANT`，所以 pilot 的每個 admission 角色都用這同一個角色連線，`database.url` 與 `database.ownerUrl` 可以是同一個 Secret；兩個 Secret 時也要是同一個角色，否則讀每張表都是 permission denied。
- **連線數**：每個 `api` pod 最多 5 條（2 個 pod 是 10 條），每個 `dispatcher` pod 1 條，每個 CronJob 與 Job 每次執行 1 條；同時最多約 20 條。
- **reference projection 自己的資料庫**：另一個 database（`referenceProjection.databaseUrl`），puller 啟動時自己建它的資料表（`kp_reference_projection/schema.sql`，可以重跑）。puller 最多 `KP_PROJECTION_WORKERS` 條（預設 4），每個查詢端點的 pod 最多 4 條。

### 物件儲存

- 一個 bucket，原始檔與處理結果共用；不開版本保留，不開物件鎖定。`bucket` Job 建它，並設 `worker-probes/` 的 1 天生命週期規則：每個 worker 啟動時在那裡寫一個探測物件，確認儲存支援 write-once（不支援時 worker 不啟動）。`apply-adoption` 的測試頁寫在 `checks/` 底下。
- 每個角色要的權限在指南第 6 節「物件儲存」一列與第 3 節「帳號與權限」；pilot 可以讓所有角色共用一組憑證（`storage.credentialsSecret`），要分開時用 `storage.credentialsSecretByRole`。`bucket` Job 的憑證另外要能建 bucket、設生命週期與讀版本保留的狀態（`s3:CreateBucket`、`s3:PutLifecycleConfiguration`、`s3:GetLifecycleConfiguration`、`s3:GetBucketVersioning`），其他角色不需要。
- 用 `api` 的憑證讀一個不存在的 key 要回 `404`，不是 `403`（少了 `s3:ListBucket`）：否則 finalize 一直回 `503`。指令在第 1 步的「怎麼確認」。

### Temporal

- **namespace**：每個環境一個，由 Temporal 的管理者建（`temporal operator namespace create --address <temporal.address> --namespace <temporal.namespace>`），`temporal.namespace` 指向它。它只放這個平台的 Worker Deployment：promoter 會退役不在 `profiles` 上的版本，owner 團隊的 workflow 放在別的 namespace。
- **search attribute**：`DocumentUid`、`SourceRevisionId`、`TraceId`，都是 Keyword，由 `search-attributes` Job 註冊；沒註冊時每個 workflow 都啟動不了，採用停在 `gate_unavailable`。
- **dynamic config**：確認 `matching.useNewMatcher` 沒有被設成 `false`（Task Queue Priority 要它；self-hosted 預設是開的，[Temporal 的文件](https://docs.temporal.io/develop/task-queue-priority-fairness)）。Worker Deployment 的 API 從 Server 1.31.0 GA，所以 server 要 1.31 以上；一個 namespace 最多 100 個 Worker Deployment、一個 deployment 最多 100 個版本（`kp-canonicalization` 的 `src/kp_canonicalization/profiles/README.md` 的 Shape）。
- **task queue 的 partition**：每個 task queue 一個 read 與一個 write partition，`matching.numTaskqueueReadPartitions=1`、`matching.numTaskqueueWritePartitions=1`。理由：dispatcher 啟動的 workflow 與它的 Activity 都帶 priority（Source 交的文件是 `normal`，scan 開的重刷與重做是 `low`，排在後面），而 Temporal 只在一個 partition 之內照 priority 派送；task 隨機分到各個 partition，一個 partition 裡低 priority 的 task 可能先於另一個 partition 裡高 priority 的被派送（[Temporal 的文件](https://docs.temporal.io/develop/task-queue-priority-fairness)）；這兩個 key 的預設值是 4（[dynamic config 的文件](https://docs.temporal.io/references/dynamic-configuration)）。開發時量過：預設的 partition 數之下，三次試驗有一次是另一個 partition 的低 priority Activity 先跑，一個 partition 時都照順序。少了它不會啟動失敗，也沒有錯誤可看，只是順序不嚴格：重刷進行中時，Source 交的文件可能排在 scan 開的 `low` request 後面。共用的 Temporal server 上可以只對平台的 namespace 設：這兩個 key 接受 `namespace` 的 constraint（也可以再加 `taskQueueName`，但那樣下面的 priority 檢查用的是自己的 queue，不在設定的範圍內，會判成失敗；只帶 `namespace` 就夠），沒有 constraint 的值套用到其他每個 namespace；read 與 write 要設成相同的值（[Temporal 的 dynamic config 文件](https://docs.temporal.io/references/dynamic-configuration)的 Constraints）。怎麼確認（第 1 步）：`kp-canonicalization` 的 README「現場驗證」的 priority 檢查。
- 連線不加密、不帶憑證（指南第 7.1 節）。

### 平台的設定

- **五個 JSON 設定**（第 1 節）由 chart 從 `admission.credentials`、`sources`、`pipelines`、`pepCredentials`、`handoffDeclarations` 放進一個 ConfigMap，每個 admission 角色都讀它；`deploy/check-config` 驗的就是 render 出來的這一份。
- **採用**：`admission.adoption`，格式在規格 §3；chart 從 `profiles` 補上 `queues`，並在採用的版本沒有 build 時 render 失敗。
- **Knowledge Profile**：`admission.knowledgeProfiles`，每個 Source 一個 `set-profile` Job。要清空一個 Source 的，寫 `[]`；拿掉那個 key 什麼都不改，它最後一次的設定留著。從一個 Source 的清單拿掉一個讀取端之後，它要移除哪些文件在下面「加一個讀取端」第 5 步；`kp_handoff_raising{projection="<名稱>"}` 與 `kp_handoff_owed{projection="<名稱>",kind="removal"}` 都是 0 時移除做完，讀哪一次的值和第 6 步相同。它在 `admission.pipelines` 的登記至少留到那時：沒有登記，它的 `take` 都是 `401`（第 9 步「結果不如預期時」的表），它持有的文件的刪除一直是 `deleting`（`kp-admission` 的 projection owner 指南 `docs/design/knowledge-platform-projection-owner-guide.md`〈平台的 restore 與退役〉）。整個平台不再用它時，退役的條件在同一段：沒有 Source 的清單列它，它的團隊先銷毀它的儲存；宣告寫在 `admission.handoffDeclarations` 的 `retire`，之後一直留在值裡（規格 §7.4 Declarations）。
- **worker**：chart 給每個 pod `TEMPORAL_DEPLOYMENT_NAME`（`paper-pdf-1`）與 `TEMPORAL_WORKER_BUILD_ID`（image tag；沒有它 worker 不帶版本，promoter 與採用的確認點會一直等）；orchestration worker 的 `KP_ADMISSION_URL` 是 `api` 的 Service，`KP_ADMISSION_TOKEN` 來自 `workers.reportToken`；VLM、摘要與 d3 的位址與 Secret（`inference.<queue>`，Secret 裡選填的 `headers`，憑證也寫在這裡，例如 `{"Authorization": "Bearer <key>"}`）只給那一種 worker。`KP_CANONICALIZATION_SETTINGS` 寫在 `profiles.<版本>.settings`，一個版本一份：給到別的 family 的 worker 會以 2 結束（`kp-canonicalization` 的 `src/kp_canonicalization/profiles/README.md` 的 Settings）。
- **服務端的模型名稱**（served model name，#562）：VLM、摘要與 d3 的服務以和 Processing Profile 檔不同的名稱提供模型時，寫在 `profiles.<版本>.models`（選填的 `vlm`、`summary`、`d3`），chart 給那個版本那一種 worker `KP_<SERVICE>_MODEL`（`KP_VLM_MODEL`、`KP_SUMMARY_MODEL`、`KP_D3_MODEL`），每個請求以它為 `model`。沒寫或空字串時送 Processing Profile 檔的名稱：VLM 與摘要是 component 第一個 `/` 之後的部分，d3 是 `d3-check` 的請求帶的名稱。它不進 reuse key，Processing Result 記的 component 與 d3 的 signal 不變（ADR-0010 的 #562 amendment）。這一段引用的兩份 ADR 不在任何產物 repo 裡；它們和這裡有關的重點寫在 `kp-canonicalization` 的 `README.md`「模型端點要提供什麼」。
  - 一個版本一份，因為升級時新舊版本的 worker 並存，各自呼叫自己的模型。render 在這些情況失敗：`models` 不是 map；有 `vlm`、`summary`、`d3` 以外的 key，或那個版本沒宣告的 queue；有不是字串的值。值前後有空白，或任何位置有不可列印的字元（控制字元、全形或不換行空白、零寬字元）時，worker 以 exit code 2 結束。
  - 端點接受哪個名稱：OpenAI 相容的端點有實作 `GET {baseUrl}/models` 時，從那裡列出；d3 問提供服務的團隊。
  - 部署能改什麼、什麼要新的 Processing Profile 版本：同一個模型而公司的名稱不同，給這個值，處理紀錄的標籤仍是 component。VLM 或摘要的模型改版而不重刷，改這個值（名稱沒變就不改），已處理的文件保留舊結果，之後的用新模型。要重刷的改版，以及 d3 的任何改版，是新的 Processing Profile 版本（d3 是新的 `d3-check` 版本，只重跑檢查與 finalize），走採用與 refresh。d3 的值只能是同一個模型、同一個 revision 的另一個名稱：校準與 `t_d` 只對那個 revision 成立，signal 照樣記 `d3-check` 的模型與 revision（ADR-0011，不在任何一個 repo）。代價：名稱指到另一個模型而不出新版本時，重用把兩者當成同一個身分；名稱不變時，沒有任何紀錄保證分得出兩者（回應的 `model` 只看得出服務端的名稱換了；`system_fingerprint` 只在服務有送時才記，d3 不記）。
  - 升級與退回：這個值可以和 image 在同一次同步加上，不認得它的 image 不讀它（和下面「image 先於它才認得的值」不同；哪些 release 認得：第 6 節「image 與值的先後」）。端點不再接受 Processing Profile 檔的名稱之後，不要退回不認得它的 image：它送 Processing Profile 檔的名稱，每個請求被拒（`INFERENCE_REQUEST_REJECTED`），拿掉這個值也沒用。
  - worker 啟動時的 log 有一行 `model name sent to <service>: <名稱>`，帶 `model_source`（`deployment`，或送 Processing Profile 檔的名稱時是 `profile`）、`component` 與 `headers`（送的 header 名稱，沒有值）。
- **reference projection**：`referenceProjection`。它的名稱要登記在 `admission.pipelines`（帶 `wait_s`、`removal_wait_s`、`write_window_s`）與 `admission.pepCredentials`，同一把 credential 的原文在 `referenceProjection.credential`；`KP_PLATFORM_URL` 是 `api` 的 Service。puller 一個 pod；查詢端點的使用者在 `referenceProjection.queryUsers`，只登記平台團隊自己：reference projection 只用來驗證平台，不給 Source 或使用者用。
- **Secret**（Vault 同步）：`database.url`、`database.ownerUrl`、`storage.credentialsSecret`（`AWS_ACCESS_KEY_ID`、`AWS_SECRET_ACCESS_KEY`）與 `credentialsSecretByRole` 的、`workers.reportToken`、`referenceProjection.credential`、`referenceProjection.databaseUrl`、`inference.<queue>.secret`。

**順序：反了會出錯、大多沒有錯誤可看的幾件事。**

- **`api` 先於會回報的 worker**：worker 的回報在 `api` 起來前被拒，重試到它的預算用完；採用的測試 workflow 因此失敗時是 `check_failed`，十分鐘後重來。chart 一起部署兩者，`api` 通常先 ready；換 image 時，回報帶新欄位的 worker 要等接受它的 `api` 先上（規格 §13）。
- **讀取端先登記並開始 `take`，Source 才把它列進 Knowledge Profile**：列進去的那一刻起它就計入 `readiness`，讀取端沒在跑時那一列一直是 `waiting`，沒有錯誤；已在使用的 Source 加上讀取端，每份 `ready` 的文件一起變成 `partially_ready`（規格 §7.1）。第一次部署還沒有文件，可以在同一次同步；之後加讀取端分兩次同步，步驟在下面「加一個讀取端」。
- **puller 先於查詢端點**：查詢端點不建資料表，只讀 puller 建的；puller 第一次啟動之前每個查詢都失敗。之後 puller 停了，查詢照樣回答舊的內容、沒有錯誤，只是不再有新的。
- **image 先於它才認得的值**：新的 key 或 scope 等新的 image 上了才加，退回 image 之前先拿掉（`CODING_STANDARDS.md` 的 Deployment）；反了時 `api` 以 2 結束，看得到。經 Argo CD 時是兩次同步：先換 image，再加值。哪些值有這種界線：第 6 節「image 與值的先後」。

維運上要知道的幾件事：

- `GET /healthz` 不讀資料庫，資料庫停機時仍回 `200`。chart 用它當 `api` 的 startup、liveness 與 readiness probe：pod 不會因為資料庫停機被重啟；它不能代表「資料庫連得到」。
- 資料庫連線數：每個 `api` pod 最多 5 條，等不到連線 2 秒後那個呼叫回 `503`；每個 `dispatcher` 1 條；CronJob 每次執行 1 條。
- 進件配額存在資料庫，所有 `api` pod 共用一份。
- `reconcile` 連不到 Temporal 時以非 0 結束；`expire` 有 batch 沒清完時以 exit code 1 結束，下一次接著清。兩者重跑都安全，`enforce` 與 `scan` 也是。chart 的每個 CronJob（包括 promoter）都設 `concurrencyPolicy: Forbid`：兩次執行重疊的情況沒有測過。
- `enforce`、`scan`、`reconcile` 與 `expire` 的 pod 跑完就結束，所以它們把量到的值寫進資料庫，由 `api` 的 metrics port 匯出：`kp_admission_deletions_unenforced{reason}`（刪除記下超過 10 分鐘還沒判定完成：Source 看到 `DELETION_STALLED` 的刪除）、`kp_admission_reruns_retrying{reason}`（連續可重試地失敗 5 次以上）、`kp_admission_reruns_stopped{reason}`（等下一次採用）、`kp_admission_documents_on_withdrawn{version}`、`kp_admission_documents_without_current{source_id}`（建立超過 1 小時還沒有 Canonical Revision，而且沒有還在自己預算內的進行中 request）、`kp_admission_requests_overdue{adopted_version}`（派送超過 1 小時還沒結束，而且最後一筆回報帶有 `due_at` 時已經超過它；規格 §7.3、§9），`reconcile` 上一次各去向的件數 `kp_admission_reconciled_requests{outcome}`（`running`、`recorded`、`redispatched`、`withdrawn`）與耗時 `kp_admission_reconcile_duration_seconds`、`expire` 上一次的 `kp_admission_expired_batches{outcome}`（`expired`、`cleaned`、`left`），以及每個 CronJob 最後一次跑完的時間 `kp_admission_job_last_run_timestamp_seconds{job}`。`api` 另外每 15 秒直接查資料庫量派送的積壓：`kp_admission_requests_awaiting_dispatch`（還沒派送的件數，被 in-flight 預算擋住的、啟動失敗正在等重試的都算）、`kp_admission_requests_awaiting_dispatch_oldest_seconds`（最舊一件從 request 建立起多久了，被 reconciler 送回的也從建立算；沒有時是 0；Temporal 停機或預算滿時它一直變大；被送回的那一次會跳到整個年紀，通常只維持一次取樣，告警規則要持續 1 分鐘以上才發）、`kp_admission_requests_in_flight`（全體 in-flight 預算計入的件數，上限 1000；單一 Source 到 500 時，這個數字較低也會等）。`api` 連不到資料庫時，這些值停在最後一次量到的，第一次量到之前是 0；跨 `api` pod 用 `max` 讀。`reconcile` 或 `expire` 執行中出錯時什麼都不寫；`expire` 留下沒清完的 batch 時照樣寫下計數，再以 exit code 1 結束。每個 `dispatcher` pod 用 `--metrics-port` 只匯出自己的 `kp_admission_dispatches_total{outcome}`（與 library 附帶的 `_created`）（`dispatched`、`start_failed`、`document_deleted`、`version_withdrawn`，每取一列加一；同一件啟動失敗幾次就加幾次），跨 pod 用 `sum` 讀。
- `declare` 同樣把交接的 gauge 寫進資料庫，由 `api` 匯出（規格 §7.4 Logs and metrics）：`kp_handoff_owed{projection,kind}`、`kp_handoff_oldest_owed_seconds`、`kp_handoff_seconds_since_pull`、`kp_handoff_records_failing`（連續失敗 5 次以上）、`kp_handoff_records_stopped`（停止交付的紀錄）、`kp_handoff_offers_over_24h`、`kp_handoff_offers_kept`（保留的交付還沒結束的紀錄）、`kp_handoff_raising`、`kp_handoff_reset_pending`、`kp_handoff_redo_pending`（都依 `projection`），以及 `kp_handoff_declaration_applied{projection,kind}`（最後套用的宣告數字）；跨 `api` pod 用 `max` 讀。
- 這些 gauge 什麼時候過時、什麼時候不在或是 0：CronJob 沒跑時其他值不會更新，用最後一次跑完的時間判斷它們是否過時。`scan` 的 gauge 數量降到 0 的 label 會消失而不是回 0，例如退版做完後 `documents_on_withdrawn` 就沒有那個 `version`。`reconcile` 與 `expire` 每次都寫下每個 `outcome`，包括 0。`enforce` 每次寫下每個 `reason`，包括 0；只有宣告的還原還沒套用時，它一個都不寫。`declare` 對每個有**讀取端的狀態列**、或 Knowledge Profile 列了它的讀取端寫下每個值，包括 0。讀取端的狀態列是平台為整個讀取端存的一列狀態，不是每份文件各一筆的交接紀錄；它在讀取端第一次 `take`、宣告 Reset 或 Redo，或平台為它 raise 第一份文件時建立。只登記在 `KP_PIPELINES` 的讀取端沒有任何 series。另外兩種 series 不在的情況：退役的讀取端只留 `kp_handoff_declaration_applied`；Knowledge Profile 列了它、它的狀態列還沒建立時，沒有 `kp_handoff_seconds_since_pull`（下面「加一個讀取端」）。告警規則：第 9 節。
- batch 過期是呼叫當下依 `expires_at` 判斷的，不等 `expire` 跑；`expire` 沒跑只會讓沒受理的檔案留在 bucket。

### 重跑一次性的 Job

第 2 節第 3 步的 Job 失敗、修好原因之後，Job 不會自己再跑：設定沒變時 Job 的名稱也不變。

- **測試環境的做法**：刪掉失敗的 Job，再按一次 Sync（Application 開了 `selfHeal` 時 Argo CD 自己建回）。PROD 不准直接用 `kubectl`，怎麼重跑：未定，可能是經 Argo CD 與 CD pipeline 觸發的 Kubernetes Job（使用者 2026-12-13）（「適用範圍與環境」）。
- **什麼讓 Job 重跑**：一次性的 Job 的名稱帶它 pod template 的 hash，template 變了就是新的 Job，會再跑一次。template 含：image（`migration` 用 `admission.jobs.migrationTag`，沒寫時和其他 Job 一樣用 `image.admission.tag`）、`image.pullPolicy`、`imagePullSecrets`、參數（`set-profile` 的 `tenant` 與讀取端清單）、它讀的 Secret 的名稱與 key（`database.ownerUrl` 或 `database.url`；`bucket` 另有物件儲存憑證的 Secret）、`podAnnotations` 與 `admission.jobs.resources`；`schema` 與 `migration` 另含 `admission.jobs.pgOptions`。ConfigMap 與 Secret 的內容不在 template 裡，改了不會重跑。改 `admission.jobs.resources`（Job 的資源設定）時每個一次性的 Job 都重跑；改 `pgOptions`（`schema` 與 `migration` 的 `PGOPTIONS`）時只有這兩個重跑；改 `podAnnotations` 時每個一次性的 Job 都重跑，其他的 pod 也都換；改一個 Job 讀的 Secret 的名稱或 key 時，只有讀它的 Job 重跑。chart 沒有專門用來重跑 Job 的值。
- **重跑改了什麼**：重跑的 `schema`、`bucket`、`search-attributes` 與 `migration` 不改 schema 與資料（第 2 節第 3 步的「怎麼確認」；每個 migration 檔的開頭寫著它可以重跑）。`admission.jobs.migration` 還設著時，重跑 `migration` 會再取一次它的語句要的表鎖：0003 起每個 migration 檔的開頭寫了它取哪些鎖，以及要用 `lock_timeout` 套用。`set-profile` 的清單沒變時印出同一個 `profile_seq`，Knowledge Profile 不變。

### 加一個讀取端

第一次部署之後，加一個別的團隊的讀取端（projection）。平台團隊寫它的登記、產生它的 credential；讀取端的團隊交名稱與時間值。分兩次同步：Source 的 Knowledge Profile 一列進它，Source 的文件就等它（上面「順序」），所以等它開始 `take` 再列。每一步是部署 repo 的變更，或讀 `api` 的 metric。

1. **拿到名稱與時間值。**
   - 做什麼：向讀取端的團隊拿名稱（`track`）與三個時間值 `wait_s`、`removal_wait_s`、`write_window_s`，需要時加 `max_failed_reports`，以及要它的 Source（`source_id`，第 5 步用）。界限：`wait_s` 與 `removal_wait_s` 是正整數秒；`write_window_s` 是正整數秒，最多 300；`max_failed_reports` 可以不寫，寫時是 1 到 50 的整數（第 1 節的讀取端）。
   - 怎麼確認：名稱不是 `canonical`，和 `admission.pipelines` 裡的每個 `track` 都不同，也不在 `admission.handoffDeclarations` 的 `retire` 裡；`api` 也沒有 `kp_handoff_declaration_applied{projection="<名稱>",kind="retire"}` 大於 0 的 series：退役過、之後從 `handoffDeclarations` 拿掉的名稱，在資料庫裡仍是退役的。退役的名稱不能再用（規格 §7.4）。
   - 不對時：其他寫錯的，第 2 步的檢查擋得下。
2. **登記。**
   - 做什麼：用第 1 節開頭的三行產生一把 credential。同一個 digest 寫進 `admission.pipelines`（`pipeline_id` 由平台團隊取，`track` 是讀取端的名稱，加上第 1 步的值）與 `admission.pepCredentials`（值是同一個名稱）。這一步不改 `knowledgeProfiles`。
   - 怎麼確認：照第 2 節第 2 步，Argo CD 同步之前用要上線的 image 跑 `deploy/check-config`，以 0 結束。`api` 啟動時做同樣的檢查（下一步）。
   - 不對時：少了 `pepCredentials` 那一筆、少了時間值、`write_window_s` 超過 300、key 不是 digest：`check-config` 以 2 結束，印出哪一筆、為什麼（第 1 節）。兩處的名稱不同、digest 算錯，它認不出來。
3. **第一次同步，交出 credential。**
   - 做什麼：合併、同步；`api` 自動換 pod（第 1 節「改了之後」）。交出位址之前，先問 infra：讀取端的 worker 所在的 namespace 連不連得到 `api`，要不要為它開跨 namespace 的網路政策（例如 NetworkPolicy）或 mesh 的授權政策、由誰開；讀取端的團隊也會問平台團隊這件事。把 credential 的原文交給讀取端的團隊放進它的 Vault，連同 `api` 的叢集內位址 `http://<release>-api.<namespace>:<admission.api.port>`（`<namespace>` 是平台的 Kubernetes namespace，`<admission.api.port>` 預設 8080）與 infra 的答案。今天的安排是讀取端的 worker 和 `api` 在同一個叢集裡，用叢集內的位址呼叫它；別的 namespace 的 pod 要帶上 namespace 才找得到 Service（[Kubernetes](https://kubernetes.io/docs/concepts/services-networking/dns-pod-service/)）。
   - 怎麼確認：`api` 的 rollout 換完新的 pod：Argo CD 顯示 `<release>-api` 這個 Deployment 是 Healthy（更新過的 replica 數等於要的數，[Argo CD](https://argo-cd.readthedocs.io/en/stable/operator-manual/health/)），或 `kubectl rollout status deployment/<release>-api` 回報 successfully rolled out。只看 Deployment available 不夠：chart 沒有設 strategy、`api` 有 2 個 pod，Kubernetes 預設的 rolling update 不讓可用的 pod 少於 2 個（[Kubernetes](https://kubernetes.io/docs/concepts/workloads/controllers/deployment/)），所以新 pod 起不來時舊的 pod 照常服務，對新的 credential 回 `401`。這個判斷的前提是 Argo CD 的 Application 是 Synced、同步到合併後的 commit（[Argo CD](https://argo-cd.readthedocs.io/en/stable/core_concepts/) 的 Sync status）：同步之前，舊的 rollout 也讀作完成。本文其他地方說「rollout 完成」都照這一步判斷。
   - 不對時：新的 pod 以 exit code 2 結束，stderr 說是哪個設定（第 1 節）。
4. **等讀取端開始 `take`。**
   - 做什麼：讀取端的團隊部署它的 worker。
   - 怎麼確認：`api` 匯出 `kp_handoff_seconds_since_pull{projection="<名稱>"}`：距離這個讀取端上一次 `take` 的秒數，`declare` 每分鐘量一次，每次 `take` 把它歸回接近 0。看的是值回到接近 0，不是 series 在不在：讀取端的狀態列（上面「維運上要知道的幾件事」）在它第一次 `take`、宣告 Reset 或 Redo，或 Knowledge Profile 列了它之後平台為它 raise 第一份文件時建立，在那之前沒有這個 series；它讀 summary（`GET /handoff/v1/summary`）不建立狀態列。規格的告警是有欠的工作、而且 15 分鐘沒有 `take`（規格 §7.4 Silence）。
   - 不對時：讀取端的團隊說在跑，值卻沒有回到接近 0（或一直沒有這個 series）：`api` 的 warning log 有 `call without a registered pipeline credential from <peer>` 時，它用的 credential 沒有登記或 digest 算錯（第 1 節）；log 也沒有時，它連不到 `api`：對照第 3 步向 infra 問到的答案。
5. **列進 Knowledge Profile，第二次同步。**
   - 做什麼：先和要求它的 Source 的 owner 說好：那個 Source `ready` 與 `ready_stale` 的文件會一起變成 `partially_ready`，直到這個讀取端寫入它們（規格 §7.1）。再把名稱加進 `admission.knowledgeProfiles.<source_id>`。清單整個取代舊的，原有的名稱要留著，例如 `km: [retrieval, <名稱>]`：清單少了一個原有的名稱，那個讀取端就被要求移除這個 Source 它可能持有的每一份文件：Knowledge Profile 不再列它時，每份文件的 target 都是 nothing，但只有可能持有的紀錄欠一次移除，從沒持有的不交付（規格 §7.4 Target、Owed、Possibly held）；之後再加回去要重新以 `bulk` 補齊。合併、同步。等那個 Source 的 `set-profile` Job 跑完（下面「怎麼確認」），才告訴讀取端的團隊它已經列進去：Job 跑完之前，它的 summary 仍讀到 0 與 0。列進去之前讀到的 0 不代表補齊結束：讀取端第一次 `take` 之後，下一次 `declare` 也為它走過每個 Source 的文件，`raising` 數著還沒走到的，走完回到 0，這時沒有任何 Knowledge Profile 列它。它要知道列進去了，才能把列進去之後的「都是 0」讀成補齊結束。
   - 怎麼確認：合併之前，看 pull request 的 diff：`knowledgeProfiles` 只多了這個名稱，原有的名稱一個都沒少。同步之後，那個 Source 的 `set-profile` Job 換了名稱、跑完，log 是 `{"profile_seq": ...}`（第 2 節第 3 步）。
   - 不對時：Job 以 exit code 2 結束，stderr 是 `KP_PIPELINES registers no projection named <名稱>`：名稱和第 2 步的 `track` 不同（第 1 節）。
6. **等補齊結束。**
   - 做什麼：`declare` 每分鐘走過這個 Source 的文件，為每份有 Canonical 內容的文件建立這個讀取端的紀錄；讀取端以 `bulk` 拿到它們（規格 §7.4）。
   - 怎麼確認：
     - 讀哪一次的值：`set-profile` Job 完成之後才開始的那一次 `declare`，也就是 `kp_admission_job_last_run_timestamp_seconds{job="declare"}` 在 Job 完成之後換過兩次（`declare` 不重疊執行，第二次換值的那一次是在 Job 完成之後開始的）。只看 Job 之後跑完的那一次不夠：它可能在 Job 之前就開始，量到的是列進去之前的 0。`declare` 每次執行先登記要走的 Source，再量 gauge，最後才走文件（規格 §7.4 Logs and metrics：gauge 在走之前量），所以照這個規則讀到的那一次不會是那種舊的 0。
     - 結束的條件：`kp_handoff_raising{projection="<名稱>"}`（還沒走到的文件數）與 `kp_handoff_owed{projection="<名稱>",kind="bulk"}` 都是 0：補齊結束，和讀取端的團隊看 summary 的 `raising` 與 `owed.bulk` 是同一個條件。
     - 停止的紀錄：這時 `kp_handoff_records_stopped{projection="<名稱>"}` 大於 0，表示有那麼多份文件平台停止交付、沒有寫入：停止的紀錄不算進 `owed`。
     - Source 看到的：文件一份一份回到 `ready` 或 `ready_stale`；讀取端回報 `skipped` 的文件一直是 `partially_ready`（沒有別的讀取端 serve 它時是 `canonical_ready`）：只有寫入的 `done` 算 serve（規格 §7.4 The record）。
   - 不對時：`kp_handoff_records_failing` 或 `kp_handoff_records_stopped` 大於 0：讀取端處理某些文件一再失敗，告訴讀取端的團隊。`kp_handoff_seconds_since_pull` 一直變大：讀取端停了。

## 3. pilot 自建的 PostgreSQL 與 MinIO

pilot 的 PostgreSQL 與物件儲存由平台團隊自己部署在公司的叢集，不用公司中央託管的服務（PostgreSQL：[#78 的補充 C44](https://github.com/davidlinnnn/data-ingestion/issues/78#issuecomment-7008966592)，2026-11-19；MinIO：使用者 2026-12-05，[#78 的交接](https://github.com/davidlinnnn/data-ingestion/issues/78#issuecomment-7430815208)）。這一節是部署前要備好的清單，它補充指南第 6 節的表與第 2 節的第 1 步；寫「#78」的還沒定，標「暫定」的數值由 #78 定案。PROD 不適用：PROD 的平台資料在公司代管的 MongoDB（#239），物件儲存是公司的託管服務（#57）。

pilot 用一個 database、一個 bucket，所有 Source 共用。Source 的實體隔離在 pilot 之後才做（使用者 2026-12-08，[#323](https://github.com/davidlinnnn/data-ingestion/issues/323#issuecomment-7518836885)）。

**PostgreSQL**

| 項目 | 需求 | 依據 |
|---|---|---|
| 版本 | 17 以上：`transaction_timeout` 是 17 才有的參數 | 指南第 6 節；`schema.sql` |
| 部署 | 一個 instance，不用 operator，資料放在 persistent volume。公司的 persistent volume 是 NFS（[#78 C29](https://github.com/davidlinnnn/data-ingestion/issues/78#issuecomment-6872340740)）：PostgreSQL 可以放在 NFS，唯一的硬性條件是用 `hard` 掛載，並強烈建議 NFS server 端用 `sync` 匯出（[PostgreSQL](https://www.postgresql.org/docs/17/creating-cluster.html)）。掛載選項由 StorageClass 與 NFS server 決定，要向 infra 確認。磁碟大小與 CPU、記憶體：#78 | 規格 §9；公司不能裝 operator |
| 交易逾時 | `schema.sql` 用 `ALTER DATABASE` 在 admission 的 database 設 `transaction_timeout = 60s`、`idle_in_transaction_session_timeout = 30s`（兩個都暫定）：開太久的交易一直持有它的列鎖，也擋住 vacuum。角色或 session 層級的設定會蓋過 database 的值（[PostgreSQL](https://www.postgresql.org/docs/17/config-setting.html)），共用的元件不能在自己那一層放寬。平台只要求這兩個 database 層級的值：instance 層級的逾時、`max_prepared_transactions`，以及共用這個 instance 的其他元件的交易長度，都沒有要求 | [#78 C44](https://github.com/davidlinnnn/data-ingestion/issues/78#issuecomment-7008857883) |
| 長時間的維護作業 | 大型 migration、回填、建大索引要不要給豁免的專用帳號、誰能用，寫進 runbook：#78。豁免的交易開著時一樣持有列鎖、擋住 vacuum | #78 C44 |
| 角色與 schema | 空的 database 由 chart 的 schema Job 整份套用 `schema.sql`，執行的角色要是 database 的擁有者（`ALTER DATABASE`）。已在跑的資料庫升級時的 migration 與它們和 image 的先後，見第 6 節「admission 的 image 與 migration」。pilot 的每個 admission 角色都用這同一個角色連線：`schema.sql` 沒有 `GRANT`，角色分開的話要另外授權（#78） | 第 2 節第 1 步 |
| 連線數 | admission 自己約 20 條：`api` 2 個 pod × 5 條、`dispatcher` 每個 pod 1 條、CronJob 每次執行 1 條。共用的元件另計；`max_connections`：#78 | 第 2 節 |
| PgBouncer | pilot 不放，每個角色直接連 PostgreSQL（使用者 2026-12-10，[#542 的紀錄](https://github.com/davidlinnnn/data-ingestion/issues/542#issuecomment-7587943915)）。之後要加時：版本 1.22 以上、`max_prepared_statements` 大於 0，否則程式要關掉 psycopg 的自動 prepare；`query_wait_timeout` 預設 120 秒，不調的話，`api` 等 2 秒拿不到連線回的 `503` 等的是 PgBouncer，不再代表 server 飽和 | #78 C44、C134 |
| 備份 | **pilot 上線的條件：** WAL 連續歸檔到 PostgreSQL 磁碟區之外的儲存，歸檔間隔目標一分鐘（例如 `archive_timeout = 60s`），加上排程的 base backup。歸檔放哪裡、工具與還原程序：#78。放在下面那個沒有冗餘的 MinIO 的話，一次磁碟毀損會同時失去資料庫的歸檔與已受理的內容；使用者 2026-11-23 接受的是遺失物件內容（#57 F2），不包含資料庫的歸檔。C29 說公司的 MinIO 和 persistent volume 不在同一處、備份不會和資料庫一起消失；pilot 的 MinIO 改成自己部署之後，它如果也放在同一套 NFS，這個前提就不成立。還原時平台這一側要做的：第 7 節 | 規格 §9；指南第 7.1 節 |
| 連線加密 | 走 TLS（指南第 6.5 節）。驗證的模式（例如 `sslmode=verify-full`）：#78。chart 目前沒有把 CA 放進 pod 的值（第 1 節） | 指南第 6.5 節 |

**MinIO**

| 項目 | 需求 | 依據 |
|---|---|---|
| 用哪個 image | **未定，#78 要先決定。** MinIO 社群版的 repo 已不再維護，只發原始碼，不再提供預先編好的 binary（[minio/minio README](https://github.com/minio/minio)）。CVE-2025-62506 只在 RELEASE.2025-10-15T17-29-55Z 修正（[NVD](https://nvd.nist.gov/vuln/detail/CVE-2025-62506)），比它舊的 image 已經缺這個修正。可選的有：自己從原始碼建置（AGPLv3）、README 指向的 AIStor Free，或其他 S3 相容的產品。RustFS 1.0.4 是 CI 的 S3 stand-in，每個 PR 都跑 `pytest -m s3`；SeaweedFS 只跑過 `storage_probe.py`（指南第 6.7 節）。不論選哪一個，都要通過下面的驗收 | 使用者 2026-12-05；`kp-admission` 與 `kp-canonicalization` 的 `tests/s3/compose.yaml` |
| conditional write | 處理端寫物件時帶 `If-None-Match: *`，key 已存在要回 `412`；不支援的話 worker 不啟動。MinIO 要 2023-02 之後的版本；多節點的叢集還要確認已修正「read quorum 不足時 conditional PUT 仍照常寫入」的問題 | `kp-canonicalization` 的 `src/kp_canonicalization/ports/object_store.py`；`src/kp_canonicalization/families/__init__.py`；#137 |
| 節點 | 單一節點可以：使用者 2026-11-23 裁決 pilot 接受沒有冗餘的風險，代價見指南第 7.1 節 | [#57 F2](https://github.com/davidlinnnn/data-ingestion/issues/57#issuecomment-7086855069) |
| 磁碟 | persistent volume。MinIO 的文件在分散式部署下說 NFS 不是嚴格一致，放在 NFS 上不保證 MinIO 的一致性，非用不可時至少用 NFSv4（[MinIO](https://github.com/minio/minio/blob/master/docs/distributed/README.md)）；單一節點的情況文件沒有明說。公司的 persistent volume 是 NFS（C29）：叢集有沒有 block storage 的 StorageClass 要問 infra，只有 NFS 時怎麼做：#78。大小：#78；一次 burst 上傳約 10 GB（指南第 6.3 節），已受理的內容與處理結果會一直累積 | 指南第 6.3 節 |
| bucket | 一個 bucket，原始檔與處理結果共用。不開版本保留，也不開物件鎖定：開了的話刪除只加刪除標記，內容沒有真的清除。`worker-probes/` 前綴設 1 天的生命週期規則：每個 worker 啟動時在那裡寫一個探測物件 | 指南第 6 節；Custody Purge（#267）；#137 |
| 帳號與權限 | 各角色的權限照指南第 6 節「物件儲存」一列。processing worker 要 `s3:GetObject`、`s3:PutObject`、`s3:ListBucket`（它會列出前綴，也用 HeadObject 判斷物件在不在）。每個角色能碰的 key 範圍照 [#78 摘要](https://github.com/davidlinnnn/data-ingestion/issues/78)第 5 節（C24、C25、C52）：例如 admission 只及 `documents/*/files/*`，清除的 CronJob 列出與刪除 `documents/*` 與 `requests/*`；Custody Purge 的工作要能照 key 樣式給權限（#267）。部署時用 `api` 的憑證讀一個不存在的 key，要回 `404` 而不是 `403`（C61；指令在第 2 節第 1 步）。MinIO 的 root 帳號不給任何角色用，密碼不用預設值；管理介面的 port 不對外 | 指南第 6 節；`kp-canonicalization` 的 `src/kp_canonicalization/ports/object_store.py`；#137 |
| 存取方式 | path-style 定址、https 端點，例如 `https://<host>:9000`；region 照預設 `us-east-1`。chart 目前沒有把 CA 放進 pod 的值（第 5 節「開始前先問」） | 第 1 節 |
| 驗收 | 在開發環境，`KP_S3_*` 指向同一個 MinIO 上另開的測試 bucket，不用正式的 bucket（誰建這個 bucket、用哪組憑證：第 2 節第 1 步）。`storage_probe.py` 以 exit code 0 結束；兩個契約測試檔用 `-m s3 -rs` 跑，每個檔都有 passed、沒有 failed，`-rs` 印出的 skip 沒有一個是 `KP_S3_ENDPOINT not set`（有的話是整個檔沒測到）：指令、預期的數字、看起來像通過的陷阱、checksum 錯誤時怎麼做與留下的物件，在 `kp-canonicalization` 的 README「現場驗證」的「物件儲存」（`tests/admission/test_storage_contract.py` 在 `kp-admission` 的 README「部署後怎麼測」）。這兩個檔決定相容與否；`pytest -m s3` 其他的測試另有條件，例如 V9 的 100 ms 門檻從開發機連叢集會因為網路延遲失敗，不算。跑完把測試 bucket 刪掉（它不是空的，要先清空：指令在 `kp-canonicalization` 的 README「現場驗證」的「物件儲存」） | 第 2 節第 1 步；#137 |

## 4. 授權端點的部署與維運

authz API 為什麼這樣部署（部署形態與依賴）在授權指南 §6.1；這一節是部署與維運要做的。

### 4.1 設定

名稱是暫定的，由 #78 定案。

| 設定 | 內容 |
|---|---|
| `KP_ADMISSION_DATABASE_URL` | Admission DB 的連線字串。沒有設定時，程式直接結束（exit code 2） |
| `KP_AUTHZ_PROVIDER` | 授權來源。目前只有 `allow-all` |
| `KP_DEPLOYMENT` | 必須是 `pilot`，`allow-all` 才能啟動 |
| `KP_AUTHZ_PEP_CREDENTIALS` | JSON 物件：key 是讀取端憑證的 SHA-256，value 是讀取端的名稱。只放 digest，不放憑證本身。一個讀取端放兩筆就能重疊輪替。改了之後 `api` 要換 pod；經 chart 時同步就會換（第 1 節） |
| `KP_CREDENTIALS` | JSON 物件：key 是憑證的 SHA-256，value 是 Source 憑證 `{"credential_id", "tenant_id", "source_id", "scopes"}`（`scopes` 至少一個：`submit`、`manage_relations`、`read`；`read` 讀這個 Source 自己文件的 Canonical 內容與單一文件的紀錄、狀態，pilot 由 `/v1/` 的這些路由自己當 PEP，#472、#492），或 client 憑證 `{"credential_id", "client_id", "delegate"}`。`delegate` 預設 `false`，在 v1 沒有作用。`tenant_id` 是這套部署唯一的 tenant，所有 Source 憑證都要相同，也要等於 chart 的 `tenant`（第 1 節）；`credential_id` 不能重複，變更紀錄與 log 用它識別憑證。同一個 Source 放多筆就能重疊輪替，拿掉一筆就撤銷。格式不對、tenant 不只一個、`credential_id` 重複或 `source_id` 不符合字元規則（第 1 節）時程式直接結束（exit code 2）。改了之後 `api` 要換 pod；經 chart 時同步就會換（第 1 節，#114） |
| `KP_ADMISSION_API_PORT` | 預設 8080 |

`KP_CREDENTIALS` 的例子，一個 Source 憑證與一個 client 憑證：

```json
{
  "<km 憑證的 SHA-256>": {"credential_id": "km-1", "tenant_id": "t1", "source_id": "km",
                          "scopes": ["submit", "manage_relations"]},
  "<agent 憑證的 SHA-256>": {"credential_id": "agent-1", "client_id": "research-agent",
                             "delegate": true}
}
```

`KP_AUTHZ_PEP_CREDENTIALS` 與 `KP_CREDENTIALS` 都要注意三件事：

- 產生憑證與算 digest 的指令、原文放在哪裡：第 1 節開頭。
- 預設值是 `{}`，也就是沒有任何呼叫方能呼叫。
- key 不是 64 個小寫的十六進位字元時 `api` 不啟動（第 1 節）；格式正確、算錯的 digest 認不出來，用那個憑證的每個呼叫都得到 `401`。

### 4.2 健康檢查、metrics 與 log（#204）

| 項目 | 內容 |
|---|---|
| 健康檢查 | `GET /healthz`，不需憑證、不碰資料庫。chart 用它當 `api` 的 startup、liveness 與 readiness probe（HTTP）。Istio 預設改寫 HTTP 與 TCP probe，由 sidecar agent 檢查應用程式的 port（[Istio](https://istio.io/latest/docs/ops/configuration/mesh/app-health-check/)）；叢集關掉改寫時，TCP probe 只要 sidecar 活著就會通過（第 5 節「開始前先問」）。路徑是暫定的，#78 可以調整 |
| metrics | 判定次數，依操作、結果（`allow`、`deny`、`unavailable`）、讀取端區分；判定耗時的 histogram。`/v1/`、`/read/v1/`、`/report/v1/` 與 `/handoff/v1/` 對到操作的呼叫次數 `kp_api_calls_total`，依操作（route 的名稱，例如 `register_resource`、`list_resources_of_source`、`get_resource`、`delete_resource`）與狀態碼區分。用 `--metrics-port` 開啟。`401` 在對到操作之前就回了，不算判定，也不算進這個次數 |
| log | JSON，寫到 stderr。每一行帶 `trace_id`；`/v1/` 的呼叫再帶 `source_id`（或 `client_id`）與 `credential_id`。無法判定時另外記 `decision_id`、操作、讀取端名稱、例外的型別。`allow` 與 `deny` 沒有逐筆的 log，Source 讀 Canonical 內容的判定，與只有 `read` 的 credential 查單一文件紀錄、狀態的判定除外（授權指南 §1，#472、#492）；判定次數也不含那些判定。每個 HTTP 呼叫有一行 uvicorn 的 access log，帶 method、路徑（含 key）與狀態碼。log 不含憑證，也不含使用者帳號 |

### 4.3 要看什麼

| 訊號 | 代表什麼 |
|---|---|
| `503` 或 `unavailable` 的比例上升 | 資料庫或授權來源有問題。這時所有讀取端都不給內容 |
| `401` 出現 | 某個讀取端的憑證設定錯誤。從 service mesh 的狀態碼統計或 `api` 的 warning log 看 |
| `deny` 的比例突然改變 | 權限被大量調整，或 Resource 沒有登記 |
| 判定耗時接近 500 ms | 快要開始出現無法判定。量測值：全放行在單機、32 個同時呼叫下，最慢的 p99 是 22 ms（量測紀錄 `docs/validation/113/README.md`，不在任何一個 repo） |

### 4.4 部署替換

部署替換期間，讀取端可能短暫收到無法判定。要把這段時間縮到最短，需要 `preStop` 延遲、逐一替換，以及 service mesh 對 `503` 的重試設定。這些要求已經交給 #78（[交接](https://github.com/davidlinnnn/data-ingestion/issues/78#issuecomment-6875922904)）。

### 4.5 追查一次請求

兩邊對得上的鍵是 `trace_id`。

1. 使用者或讀取端回報問題時，取得那次回應的 `X-Trace-Id`，或讀取端紀錄裡的 `trace_id`。
2. 用它在平台的 log 找到那次呼叫。無法判定的呼叫有一行紀錄，帶讀取端名稱與例外的型別。`allow` 與 `deny` 在平台沒有逐筆紀錄，只有 metrics；Source 讀 Canonical 內容的判定例外，每次一行 log（授權指南 §1）。
3. 用同一個 `trace_id` 在讀取端自己的紀錄找到對應的使用者與內容。`200` 的回應還可以用 `decision_id` 對照。

`trace_id` 和 `request_id`（`req_…`）不同：前者識別一次呼叫鏈，後者是平台受理的一件文件處理工作。定義在 admission 規格 §4。

## 5. 現場清單

整理自建 image 與部署時給現場的兩份交接（#540、#541）。

### 開始前先問

| 項目 | 為什麼 |
|---|---|
| 公司的 Temporal 要不要 TLS 或驗證 | 程式只用 `TEMPORAL_ADDRESS`、`TEMPORAL_NAMESPACE` 連線，不加密、不帶憑證（第 1 節）；要的話程式要先改 |
| Temporal：位址、server 版本、誰建 namespace | 填 `temporal.address`、`temporal.namespace`。server 要 1.31 以上；namespace 由 Temporal 的管理者建，dynamic config 的 `matching.useNewMatcher` 不是 `false`（第 2 節「Temporal」）。routing 檢查要另一個 namespace，也請管理者建（第 2 節第 1 步） |
| Temporal：task queue 的 partition 數 | 每個 task queue 一個 partition：`matching.numTaskqueueReadPartitions=1` 與 `matching.numTaskqueueWritePartitions=1`，可以只對平台的 namespace 設。理由、少了它的後果與怎麼設：第 2 節「Temporal」。用這兩個 key 問 Temporal 的管理者 |
| Temporal：和別人共用一個 server 時 | namespace 只放這個平台的 Worker Deployment：promoter 會退役不在 `profiles` 上的（`values.yaml` 的 `temporal.namespace`）。要驗證的話，平台用的身分要能註冊與列出 search attribute（`search-attributes` Job）、列出與描述 Worker Deployment 和它的版本、設 current version、刪除版本與 deployment（promoter、`apply-adoption`），以及啟動 workflow |
| 模型端點（VLM、摘要、d3）的位址、header（含憑證）與模型名稱 | `inference.<queue>.baseUrl` 與它的 Secret（選填的 `headers`，憑證也寫在這裡），只掛到那一種 worker；d3 要在 `{baseUrl}/v1/systemone`。每個服務實際接受的模型名稱（服務端的模型名稱）：和 Processing Profile 檔送的不同時，寫在 `profiles.<版本>.models`（`vlm`、`summary`、`d3`，每個版本各一份），變成那個版本那一種 worker 的 `KP_<SERVICE>_MODEL`；它不進 reuse key。d3 只能是同一個模型、同一個 revision 的另一個名稱。關掉 d3 是新的 Processing Profile 版本，沒有設定可以關。VLM 或 d3 的名稱不對或端點缺了的話那個格式不會被採用；摘要的不會擋住採用（採用前的測試頁太短，不呼叫摘要服務），要到第一份有大小 500 以上的節（第 2 節第 6 步）的文件才失敗，所以採用之後送一份這樣的文件確認（用哪個 Source、怎麼收：第 2 節第 9 步的「摘要服務」；失敗了怎麼查、要不要重送：第 9 步「結果不如預期時」）。細節在 `kp-canonicalization` 的 README「模型端點要提供什麼」 |
| 公司的 d3 服務是不是 `vllm-sr/d3-mini` 的 revision `bd0090dd758d32ba59ef5c749910a8e87fc4391f` | 填 `profiles.<版本>.models` 的 `d3` 之前先問提供服務的團隊。`d3-check` 的校準與門檻只對這個 revision 成立，每筆結果也照樣記這個模型與 revision；不是的話不要用名稱指過去（結果照樣產生，判定卻不可信，紀錄上看不出來），要先出新的 `d3-check` 版本與新的 Processing Profile 版本 |
| 對外的 https origin 與 ingress | `admission.publicUrl`，也是 SDK 與端到端驅動程式用的位址。ingress 開哪些路徑照第 2 節第 8 步，上傳路徑放寬 body 上限、關閉緩衝、放寬 timeout（指南第 6.2 節、第 2 節第 8 步） |
| 直接連到 `api` 容器的那個代理，閒置多久就關它的連線 | 要比 `api` 自己的短：`api` 把閒置 75 秒的 keep-alive 連線關掉（來源時間在 2026-12-13T03:34:23+08:00（含）之後的 release；更早的是 5 秒，第 6 節；寫在 image 裡，`kp_admission.cli` 的 `KEEP_ALIVE_S`，不是 chart 的值），這個代理要先關；反過來時，它在 `api` 剛關掉的連線上送出請求，那個呼叫失敗（#579）。這個代理是 `api` pod 自己的 sidecar，沒有注入 sidecar 時是 ingress。ingress-nginx 的 `upstream-keepalive-timeout` 預設 60 秒，`api` 是 75 秒的 release 沒改過就不用動；`api` 是 5 秒的 release，60 秒的代理正是會失敗的情況（[ingress-nginx ConfigMap](https://kubernetes.github.io/ingress-nginx/user-guide/nginx-configuration/configmap/#upstream-keepalive-timeout)）。Istio 的 sidecar（Envoy）對 upstream 連線的 `idleTimeout` 預設 1 小時（[DestinationRule 的 `ConnectionPoolSettings.HTTPSettings`](https://istio.io/latest/docs/reference/config/networking/destination-rule/#ConnectionPoolSettings-HTTPSettings)；Envoy 的 [`HttpProtocolOptions.idle_timeout`](https://www.envoyproxy.io/docs/envoy/latest/api-v3/config/core/v3/protocol.proto)），比 75 秒長：請 mesh 的管理者把它設短，例如 60 秒（對 75 秒的 release；5 秒的 release 要比 5 秒短）。`api` 這個 host 的 DestinationRule 的 `trafficPolicy.connectionPool.http.idleTimeout` 也套用到 `api` pod 自己的 sidecar；Sidecar 的 `inboundConnectionPool` 有設時取代它，不合併（[Istio 的 Sidecar](https://istio.io/latest/docs/reference/config/networking/sidecar/)）。用其他代理時，問它對 upstream 連線的閒置逾時。不成立時看得到什麼：第 2 節第 8 步 |
| registry 與 Secret 同步（Vault）的路徑 | `image.*`、`imagePullSecrets`、`promoter.tag`：tag 照公司的 `<release unit>:<timestamp>`，`promoter.tag` 用最新的。values 引用的每個 Secret（第 2 節「平台的設定」）；SIT 另有 `kp-sit-postgres`，`kp-storage` 兼作物件儲存的 root 憑證 |
| Vault 輪替的值怎麼送到跑著的 pod | 測試環境的兩種做法在第 8 節。要問的：公司的 Vault 怎麼更新 Secret 的內容，或是同步成新的 Secret 或 key；PROD 怎麼送：未定 |
| 開發環境：套件與 Python 從哪裡來 | CI 的檢查、測試、探測程式與端到端驅動程式都從 `uv sync --frozen` 開始，它從 `uv.lock` 記的網址下載（`kp-admission`：`files.pythonhosted.org`；`kp-canonicalization` 另有 `download.pytorch.org` 與 `download-r2.pytorch.org`）。只連得到鏡像時，照 `kp-admission` 的 README「建置、檢查與測試」的另一種做法。Python 3.12：機器上沒有時 `uv` 會去下載。`scripts/check` 的 pyright 第一次執行時用 npm 下載 pyright 本體（`npm install pyright@<version>`，放在使用者的快取），要 Node.js 與連得到 npm registry 或它的鏡像 |
| 每個 Source 的四個設定 | Source API 文件第 4 節「Before you start」的四項。版本排序、預設 Resource 與要求哪些讀取端由 Source 團隊提出，平台團隊寫進 `admission.sources` 與 `admission.knowledgeProfiles`；檔案上限是整個部署一個值（`admission.maxFileSize`），由平台團隊定，不分 Source |
| 叢集端的確認從哪裡跑 | 第 2 節的確認要 `kubectl` 與連得到 Temporal frontend 的 `temporal` CLI：從哪台機器跑，用 `kubectl port-forward`（測試環境准用，PROD 不准，使用者 2026-12-11）或一台在叢集網路裡的機器，哪些 `kubectl` 指令會寫入叢集：第 2 節「叢集端的確認從哪裡跑」 |
| 端到端的驅動程式怎麼連到叢集裡的 `api` 與查詢端點 | `kubectl port-forward` 在測試環境准用、PROD 不准（使用者 2026-12-11）；在 Istio 底下通不通。`api` 會收到兩種 `Host`：Source 的呼叫帶 `platform_url` 的主機，兩個 owner 的帶 `local_http` 的主機。兩個 owner 的 Temporal：PATH 上有沒有 `temporal` CLI，或另一個 namespace |
| Istio 與 Job | 指南第 6 節表格「Mesh sidecar」一列：沒有 native sidecar 時，CronJob 與 Job 的 pod 可能因為 sidecar 不退出而結束不了。chart 只有一個給每個 pod 的 `podAnnotations`，不能只對 Job 關掉注入：問叢集是不是 native sidecar |
| Istio 有沒有關掉 probe 的改寫 | worker 與 puller 的 readiness 是 TCP probe，`api` 與查詢端點是 HTTP probe（chart）。Istio 預設改寫這些 probe，由 sidecar agent 檢查應用程式的 port。關掉時（pod 的 annotation `sidecar.istio.io/rewriteAppHTTPProbers: "false"`，或安裝時的 `values.sidecarInjectorWebhook.rewriteAppHTTPProbe=false`），TCP probe 只要 sidecar 活著就通過，worker 與 puller 沒起來時 readiness 也看不出來（[Istio](https://istio.io/latest/docs/ops/configuration/mesh/app-health-check/)） |
| PostgreSQL、物件儲存與模型端點的 server 憑證由哪個 CA 簽 | chart 沒有把 CA 憑證放進 pod 的值（沒有 volume，也不能加環境變數），兩個 image 也沒有加入 CA。PostgreSQL 的 `sslmode=verify-full` 預設用 pod 裡 `~/.postgresql/root.crt` 的 CA 驗證（第 1 節）。任何一個由公司內部 CA 簽時，要先改 chart 或 image：開始之前告訴平台團隊 |
| 入口（ingress）的憑證由哪個 CA 簽 | 由私有 CA 簽時，呼叫 `admission.publicUrl` 的每一方都要信任那個 CA：它的憑證交給每個 Source（第 2 節第 9 步的「交給 Source 的」）；第 2 節第 8、9 步從 Source 的網段確認時，`curl` 也要帶它（`--cacert <CA 檔>`） |
| Argo CD 的 Application | chart repo 與部署 repo 的 values 怎麼合在一個 Application、release 名稱（Service 叫 `<release>-api` 等）、namespace，由公司決定；這些 repo 只要求開 `syncPolicy.automated.prune`（第 2 節第 3 步） |
| 跑測試的機器 | Docker 與它拉得到的 image：`kp-admission` 的測試要 `postgres:17.10-alpine`、`temporalio/temporal:1.9.1`、`testcontainers/ryuk:0.8.1`、`rustfs/rustfs:1.0.4`；`kp-canonicalization` 的要 `rustfs/rustfs:1.0.4`。兩邊都要 `temporal` CLI；`kp-canonicalization` 另外要權重 |

### 部署

上面「先問」以外的：

| 項目 | 填在哪 | 說明 |
|---|---|---|
| Argo CD 的版本與它內建的 Helm | — | chart 由 Argo CD render；Helm 3.22.2 與 4.3.3 render 出的物件相同，用公司 Argo CD 內建的那一版再 render 一次範例值 |
| Kubernetes 版本 | — | 本機的預演用 1.34.3 |
| 部署的身分 | `deployment: pilot`、`tenant` | `deployment` 不是 `pilot` 時，`api` 拒絕以 allow-all 授權啟動。`tenant` 要等於每個 Source credential 的 `tenant_id`，沒有任何檢查（第 1 節） |
| SIT 的 PostgreSQL 與物件儲存的 image、StorageClass | chart repo 的 `deploy/sit-dependencies.yaml`：兩個 image 與兩個 PVC 的 `storageClassName` | |
| SIT 的物件儲存換成別的產品時 | chart repo 的 `deploy/sit-dependencies.yaml` 的物件儲存那一段 | 環境變數名稱、uid、資料路徑與 health 的路徑都和 RustFS 不同，這一段要跟著改；最省事的是把同一個 RustFS image 帶進公司的 registry |
| SIT 的 volume 在 NFS 上的寫入權 | 兩個 PVC | `fsGroup` 在 NFS 上不一定生效；uid 70（PostgreSQL）與 10001（物件儲存）要能寫它們的 volume。PostgreSQL 放在 NFS 上能不能用，問 infra 有沒有 block storage 的 StorageClass |
| SIT 的平台用物件儲存的 root 憑證 | `kp-storage` | 平台的各角色和物件儲存共用同一組 root 憑證；SIT 展示可以接受，pilot release 之前換成各角色自己的帳號 |
| 每把 credential 的 SHA-256 | `admission.credentials`、`pipelines`、`pepCredentials`、`referenceProjection.queryUsers` | 產生的指令在第 1 節開頭。原文只放在用它呼叫的一方的 Vault；平台的 namespace 只同步 `workers.reportToken` 與 `referenceProjection.credential` |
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
  `.../projection`。SIT 的 PostgreSQL 沒有設定 TLS，URL 不帶 `sslmode`（第 1 節的例子帶 `sslmode=verify-full`）。
- Vault 另外同步 `kp-sit-postgres`（key `password`）與 `kp-storage`（物件儲存的 root 憑證）；其餘的值和 pilot 一樣填。

## 6. 升級與回滾

每個變更是部署 repo 的一個 pull request，經 Argo CD 同步（第 2 節）。chart 在一次同步裡不排先後：要有先後的，分兩次同步。哪個 release 是哪個：開頭的「release 怎麼認」。

### image 與值的先後

本文提到的值，已發布的每個 release 都認得（第一個 release 的來源時間是 2026-12-11T00:41:30+08:00），下表的除外。

| 值或變更 | 換上新 image 時 | 退回較早的 image 時 | 依據 |
|---|---|---|---|
| `profiles.<版本>.models` | 來源時間在 2026-12-11T22:36:52+08:00（含）之後的 release 才讀它；可以和 image 同一次同步 | 端點不再接受 Processing Profile 檔的名稱之後，不要退回不讀它的 image | 第 2 節「平台的設定」 |
| 三個 credential 設定的 key 的兩項檢查、沒登記讀取權的讀取端 | 來源時間在 2026-12-13T18:02:35+08:00（含）之後的 release 拒絕啟動：先改對 | 不用改設定 | 第 1 節 |
| `KP_CREDENTIALS` 的 `source_id`、`KP_SOURCES` 的 key 與 `default_resource_id` 的字元規則 | `v0.8.0` 起的 release 拒絕啟動：先改對 | 不用改設定 | 第 1 節 |
| 模型服務 Secret 的 `api-key`（`inference.<queue>.secret`） | `v0.8.0` 起的 release（chart 與 image 都是）不再讀它。**先改 Secret，再同步新的 chart 或換上新的 image：** 把 key 改寫進同一個 Secret 的 `headers` 的 `Authorization`（`{"Authorization": "Bearer <key>"}`），之後再拿掉 `api-key`。較早的 image 也讀 `headers`，同名時以它為準，所以 Secret 可以先改。新的 chart 由同一個 template render 每個列出的 build 的 worker Deployment，所以同步的那一刻，正在處理請求、跑較早 image 的 build 也換 pod、失去 `KP_<SERVICE>_API_KEY`，它的啟動 log 沒有 `headers` 可以看出來。漏改時 worker 照常啟動，新 image 啟動 log 的 `model name sent to` 那一行的 `headers` 沒有 `authorization`，端點回 401 或 403；只換 build（下面「worker 的 build」）時不跑採用的測試，第一個看到的是真的文件以 `INFERENCE_REQUEST_REJECTED` 失敗 | 不用改設定：較早的 image 讀 `headers` | `kp-canonicalization` 的 README「模型端點要提供什麼」 |
| worker 回報的新欄位（從 release 看不出有沒有） | 先換 admission image，它的 rollout 完成之後才加 worker 的 build | 先把 `current` 改回舊的 build，等新的 build 讀到 `drained`（下面「worker 的 build」第 2 步；或照那裡的回滾，終止那些 workflow、重新處理文件），再退 admission image：workflow 留在它開始時的 build 上，`api` 退回之後它們帶新欄位的每筆回報都是 `400`（規格 §13） | 這個順序滿足規格的規則：接受新欄位的 `api` 先上（§13，回報拒絕不認得的欄位）；第 2 節「順序」 |
| `api` 關掉閒置 keep-alive 連線的時間 | 來源時間在 2026-12-13T03:34:23+08:00（含）之後的 release 是 75 秒 | 更早的 release 是 uvicorn 預設的 5 秒（[uvicorn](https://uvicorn.dev/settings/)）：代理留著閒置連線比它久時，第 2 節第 8 步零星的 `502`、`503` 又會出現 | 第 5 節「開始前先問」 |
| `profiles.<版本>.settings` 的 key（`KP_CANONICALIZATION_SETTINGS`） | 讀新 key 的 image 先上，值才寫那個 key；之後的 image 不再有的 key，那個 image 上之前先從值拿掉 | 先從值拿掉那個 image 不認得的 key | `kp-canonicalization` 的 `src/kp_canonicalization/profiles/README.md` 的 Settings（Order）。family 沒有的 key 讓 worker 以 exit code 2 結束、印出那個 key：看得到的是 worker 的 Deployment 沒有 ready（第 2 節第 4 步，第 9 節第 1 條） |
| `profiles` 的新版本 | `promoter.tag` 是含那個版本 profile 檔的 image；可以同一次同步 | — | 第 2 節第 5 步 |
| migration | 下面「admission 的 image 與 migration」 | 每個 migration 檔的開頭 | 規格 §13「Upgrading a database」 |

退回較早的 admission image 之前，用它跑 `deploy/check-config <要退回的 admission image> -f <values>`，以 0 結束才換（已發布的每個 release 都有 `check-config`；它只驗第 1 節的五個 JSON 設定）。

### admission 的 image 與 migration

- migration 是 `kp-admission` 的 `src/kp_admission/migrations/` 裡的檔，在 image 裡。每個檔的開頭寫：在新 image 之前或之後套用、取哪些鎖（0003 起），0002 起還寫較早的 image 能不能在套用後的資料庫上跑；0001 的這一點寫在規格 §13「Upgrading a database」第 1 項：套用之後不能再部署較早的 image。重跑不改任何東西。
- 已發布的每個 release 的 `schema.sql` 都含 0001 到 0008 的結果：用其中任何一個建的資料庫，今天沒有要套用的 migration。之後的 release 帶來哪些新的：比對兩個 release 的 `kp-admission` 的 `src/kp_admission/migrations/`。
- 資料庫不記錄套用過哪些 migration（`apply-schema --migration` 只印出檔名）；部署 repo 的歷史記著 `admission.jobs.migration` 設過哪些值。
- `admission.jobs.migration` 一次一個檔名，`admission.jobs.migrationTag` 是那個 Job 用的 image tag（沒寫時用 `image.admission.tag`）。

在新 image **之前**套用的 migration，一次一個檔：

1. **套用 migration。**
   - 做什麼：`admission.jobs.migration` 設成檔名，`migrationTag` 設成新 image 的 tag，`image.admission.tag` 不動；合併、同步。
   - 怎麼確認：Job `<release>-migration-<hash>` 完成，`kubectl logs` 是 `{"migration": "<檔名>"}`：檔案跑完才印。
   - 不對時：exit code 2 並列出 image 裡的檔名：檔名打錯。等不到鎖時失敗（等多久是 `admission.jobs.pgOptions` 的 `lock_timeout`，預設 `-c lock_timeout=500ms`，chart 給 `schema` 與 `migration` 兩個 Job），Job 最多重試 10 次；之後照第 2 節「重跑一次性的 Job」。
2. **換 image。**
   - 做什麼：Job 完成之後，`image.admission.tag` 改成新的；合併、同步。
   - 怎麼確認：`<release>-api` 的 rollout 完成（第 2 節「加一個讀取端」第 3 步）；`api` 與 `dispatcher` 的每個 pod 跑新的 tag（`kubectl get pods -l app.kubernetes.io/instance=<release>,app.kubernetes.io/component=<api 或 dispatcher> -o jsonpath='{.items[*].spec.containers[*].image}'`），`dispatcher` 的 pod 沒有在重啟：`kubectl get pods -l …` 的 RESTARTS 不再增加。它沒有 probe，rollout 在它 crash-loop 時可能讀作完成。
   - 不對時：新的 pod 以 exit code 2 結束，stderr 說是哪個設定（第 1 節）。
3. **清掉 migration。**
   - 做什麼：清掉 `admission.jobs.migration` 與 `migrationTag`；合併、同步。`migration` 留著而 `migrationTag` 是空的時，每次換 image 都重跑一次、再取一次鎖（`values.yaml`）。
   - 怎麼確認：Argo CD 的 Application 裡沒有 `<release>-migration-*` 的 Job。
   - 不對時：Job 還在：Application 沒開 `syncPolicy.automated.prune`（第 2 節第 3 步）。

在新 image **之後**套用的 migration：檔的開頭寫 after；設 `migration` 之前，舊 image 的 pod 一個都不剩。今天唯一的一個 0001，只用於比任何已發布的 release 都舊的資料庫。

退回 admission image：先看上面的表與這次套用過的每個 migration 檔的開頭，再照上面跑 `check-config`；`image.admission.tag` 改回、同步，確認同第 2 步。

### worker 的 build

一個 build 是 `profiles.<版本>.builds` 裡的一個 `kp-canonicalization` image tag，每條宣告的 queue 一個 Deployment（`<release>-<版本>-<queue>-<tag>`，`<tag>` 是 tag 轉小寫、`_` 與 `.` 換成 `-`）。workflow 留在它開始時的 build 上。下面是同一個 Processing Profile 版本換 build（patch）的步驟，出自 `kp-canonicalization` 的 `src/kp_canonicalization/profiles/README.md` 的 Patch 第 2 到 5 步；新的 Processing Profile 版本、退役（不能省）與 method 的回滾，在同一份 README 的 Upgrade、Retire 與「Roll a method back」。

1. **加上新的 build，切過去。**
   - 做什麼：新 tag 加進 `builds`，`current` 改成它，`promoter.tag` 用最新的 image；合併、同步。新 build 的 Deployment 和舊的並存。
   - 怎麼確認：`temporal worker deployment describe` 的 current 是新 tag（第 2 節第 5 步）。
   - 不對時：第 2 節第 5 步的等待 log 與十分鐘後的 `ERROR`。
2. **等舊 build 讀到 `drained`。**
   - 做什麼：不用做事。舊 build 不再是 current 之後是 `draining`，它的最後一個 workflow 結束幾分鐘後是 `drained`（預設 3 分鐘 grace 加 3 分鐘 refresh）。
   - 怎麼確認：`temporal worker deployment describe-version --address <temporal.address> --namespace <temporal.namespace> --deployment-name <版本> --build-id <舊 tag>` 讀到 `drained`。
   - 不對時：一直是 `draining`：舊 build 上還有 workflow 在跑，等它們結束。
3. **拿掉舊 tag。**
   - 做什麼：從 `builds` 拿掉舊 tag；合併、同步。Argo CD 刪掉它的 Deployment，poller window（預設 5 分鐘）過後 promoter 刪掉它的 version。
   - 怎麼確認：`temporal worker deployment describe --address <temporal.address> --namespace <temporal.namespace> --name <版本>` 不再列出舊 tag。第二個訊號：刪掉 version 的那一次 promoter 執行，log 有 `<版本>:<舊 tag>: version deleted`（之前是 `not deleted yet: …`；叢集只留最後一次成功的執行，第 2 節第 5 步）。
   - 不對時：promoter 的 `ERROR` `… open workflows are pinned to a build that is off the deployment values; put its tag back until it reads drained`：tag 放回 `builds`、同步，回到第 2 步。

回滾：舊 tag 還在 `builds` 時，`current` 改回它、同步，promoter 一分鐘內切回；在壞的 build 上開始的 workflow 留在它上面，讓它們跑完，或終止後重新處理那些文件（README 的 Patch 第 5 步）。舊 tag 已經拿掉、version 已經刪掉之後能不能回到它：未定；現在能做的是照第 1 步往前出一個新的 build（README 的 Patch）。

## 7. 備份與還原

備份的要求在第 3 節「備份」；工具、排程與還原程序：未定，#78。要還原的是 admission 的 PostgreSQL：文件、request、Knowledge Profile、採用、交接的紀錄、CronJob 寫的 gauge，以及交付 token 的簽章金鑰（規格 §7.4 Offers）。pilot 的物件儲存沒有第二份，遺失時 Source 刪掉再交（第 3 節「節點」，指南第 7.1 節）。

資料庫還原之後，平台這樣做（規格 §7.4 Declarations、§8、§9）：

- `admission.handoffDeclarations.restore` 比資料庫套用過的數字大時，`/handoff/v1/` 對登記的讀取端回 `503 UNAVAILABLE`，`enforce` 不判定任何刪除（印 `{"suspended_restore": <刪除數>}`，`kp_admission_deletions_unenforced` 沒有 series）。`api` 只在啟動時讀這個值。
- `declare` 套用它，等於對每個讀取端做一次 Reset；套用之後 300 秒內 `take` 什麼都不交。
- 備份時間點之後的請求，Source 要重送，包括刪除；那段時間刪掉的文件在還原的資料庫裡又存在，直到 Source 重送刪除。
- 備份時間點之後建立的文件或 rebind，還原的資料庫不知道，讀取端可能留著副本；怎麼找出來：未定（restore 演練，#78）。

磁碟區遺失、從歸檔還原時（規格 §9）：

1. **提高 `restore`。**
   - 做什麼：`admission.handoffDeclarations.restore` 設成部署 repo 裡現在的值加 1（沒寫過時是 1）；`check-config`、合併、同步。在還原的資料庫接受連線之前做完：規格要求任何 `api` pod 在還原的資料庫上服務之前，數字已經提高。這個數字之後一直留在值裡：拿掉或改小，`declare` 每次以 exit code 1 結束、`DECLARATION_STALE`（規格 §7.4 Declarations）。
   - 怎麼確認：ConfigMap `<release>-admission` 的 `KP_HANDOFF_DECLARATIONS`（JSON）的 `restore` 是新的數字（`kubectl get configmap <release>-admission -o jsonpath='{.data.KP_HANDOFF_DECLARATIONS}'`），每個 `api` pod 都在那次同步之後啟動，`<release>-api` 的 rollout 完成；資料庫還沒回來時 `api` 照常啟動、ready（`/healthz` 不讀資料庫）。同一次同步也換了 `dispatcher` 與 CronJob：`dispatcher` 啟動時連不到資料庫就以 exit code 1 結束，資料庫回來之前一直重啟，CronJob 每次都失敗，這兩件是預期的。
   - 不對時：新的 `api` pod 以 exit code 2 結束，stderr 說是哪個設定（第 1 節）。
2. **還原資料庫。**
   - 做什麼：從備份還原。工具與程序：未定，#78。
   - 怎麼確認：`kp_admission_job_last_run_timestamp_seconds` 有一個 `job` 的值晚於還原完成的時刻。還原的資料庫帶著備份當時的值，只有比它新的值表示 CronJob 寫進了平台指向的資料庫；那是不是還原的那一個，由還原程序確認：未定。
   - 不對時：未定。
3. **等 `declare` 套用。**
   - 做什麼：不用做事，`declare` 每分鐘一次。
   - 怎麼確認：`kp_handoff_declaration_applied{kind="restore"}` 是第 1 步的數字，讀的時候 `kp_admission_job_last_run_timestamp_seconds{job="declare"}` 已經晚於還原完成的時刻。這個 series 依 `projection` 分，沒有任何讀取端狀態列（第 2 節「維運上要知道的幾件事」）的部署沒有它：那時看 `declare` 的 log `{"kind": "restore", "number": <數字>, "applied": true, "records": <筆數>}`：只有套用的那一次執行印它，叢集只留最後一次成功的執行，一分鐘之後要從公司的 log 系統找。套用之後 `/handoff/v1/` 不再回 `503`。
   - 不對時：`declare` 以 exit code 1 結束，log 有 `"reason": "DECLARATION_STALE"`：數字比資料庫套用過的小。等於套用過的數字時什麼都不套用，以 0 結束，series 停在那個數字。兩種都是再提高，回到第 1 步。
4. **通知讀取端的團隊。**
   - 做什麼：告訴每個讀取端的團隊：比對 summary 的 `declarations` 與自己最後的數字，把 rewind 弄丟的 Redo 再宣告一次（規格 §7.4）；平台這一側的數字是 `kp_handoff_declaration_applied{projection,kind="redo"}`。
   - 怎麼確認：每個讀取端的 `kp_handoff_reset_pending{projection}` 回到 0（規格 §7.4 Logs and metrics：restore 演練讀它）。
   - 不對時：不回到 0，而且 `kp_handoff_seconds_since_pull` 一直變大：那個讀取端沒在拉，告訴它的團隊。
5. **通知 Source。**
   - 做什麼：告訴每個 Source 重送備份時間點之後的請求，包括刪除（指南第 7.1 節）。怎麼通知、說什麼：未定。
   - 怎麼確認：平台這一側沒有訊號：未定。
   - 不對時：未定。

其他情況，例如資料庫還在跑、要倒回較早的時間點，或 failover 遺失了已回答的寫入，也要宣告 restore（規格 §7.4）；步驟未定。

限制：

- reference projection 的資料庫還原之後要做一次 Reset，它的程式讀 `KP_PROJECTION_RESET`（`kp-admission` 的 `src/kp_reference_projection/cli.py`）；chart 沒有這個值：未定。
- 交付 token 的簽章金鑰跟著資料庫備份、還原，v1 不輪替。外洩時規格與 projection owner 指南寫「由一次性的 Job 換掉」，chart 與 image 都沒有這個 Job：未定。

## 8. 平台的 credential 與 Secret

- 容器以環境變數從 Secret 拿值（`secretKeyRef`）。chart 在 pod template 寫 Secret 的名稱與 key，不寫內容：名稱或 key 改了，只有引用它的 pod 換（下表）；內容改了，沒有 pod 換（第 1 節「改了之後」）。CronJob 每次執行是新的 pod，讀當時的內容。
- 引用的 Secret 不存在，pod 的容器不啟動；Secret 在而 key 不在，pod 啟動失敗（[Kubernetes](https://kubernetes.io/docs/concepts/configuration/secret/)）。例外：`inference.<queue>.secret` 的 `headers` 是 `optional: true`（`workers.yaml`；`optional` 是「Specify whether the Secret or its key must be defined」，[Kubernetes API](https://kubernetes.io/docs/reference/kubernetes-api/workload-resources/pod-v1/)），Secret 或 key 少了時 worker 照常啟動，要憑證的端點拒絕它的呼叫。看得到的地方：VLM 與 d3 服務在第 2 節第 6 步（採用的測試 workflow 以 `INFERENCE_REQUEST_REJECTED` 失敗），摘要服務在第 2 節第 9 步的[「摘要服務」](#摘要服務)（採用的測試頁不呼叫它）。
- 輪替的值怎麼送到跑著的 pod，測試環境有兩種做法：(a) Secret 的內容更新之後，`kubectl rollout restart deployment/<名稱>` 重新 rollout 那個 Deployment（[kubectl](https://kubernetes.io/docs/reference/kubectl/generated/kubectl_rollout/kubectl_rollout_restart/)），新的 pod 啟動時讀到新的內容；(b) 部署 repo 把值改指新的 Secret 名稱或 key，只有引用它的 pod 換，不用 `kubectl`。Secret 的內容怎麼由公司的 Vault 更新，由公司決定。PROD：未定（「適用範圍與環境」）。

| 值 | 名稱或 key 改了時換的 |
|---|---|
| `workers.reportToken` | 每個 build 的 orchestration worker |
| `referenceProjection.credential`、`referenceProjection.databaseUrl` | puller 與查詢端點 |
| `database.url` | `api`、`dispatcher`；六個 admission CronJob 的下一次執行；每個 `set-profile` Job 重跑（印出同一個 `profile_seq`） |
| `database.ownerUrl` | `schema` Job 重跑（印 `present`）；`migration` Job 設著時也重跑 |
| `storage.credentialsSecret` | `api`、每個 worker；`expire` 與 `apply-adoption` 的下一次執行；沒設 `credentialsSecretByRole.prepareBucket` 時 `bucket` Job 重跑（`credentialsSecretByRole` 另外指定的角色除外） |
| `storage.credentialsSecretByRole.<角色>` | 那個角色的 pod；`prepareBucket` 是 `bucket` Job 重跑 |
| `inference.<queue>.secret` | 那條 queue 的 worker |

`referenceProjection.queryUsers` 不是 Secret，是 digest 對使用者名稱的值：改了換 puller 與查詢端點。

輪替與撤銷：

- **用 digest 登記的 credential**（Source、client、讀取端、canonical processing 的回報、查詢端點的使用者）：先加新的 digest、同步，呼叫方換用新的，再拿掉舊的、同步；拿掉就是撤銷（第 1 節）。`KP_PIPELINES` 的兩筆登記要完全相同；`KP_CREDENTIALS` 的新一筆是同一個 Source 或 client，`credential_id` 不同；`queryUsers` 的兩個 digest 可以對到同一個使用者。讀取端的步驟和 projection owner 指南〈上線須知〉的「服務憑證」相同。
- **平台自己的兩把**（`workers.reportToken`、`referenceProjection.credential`）原文也在平台的 namespace：下面三步。reference projection 的那一把，digest 加在 `admission.pipelines` 與 `pepCredentials` 兩處，worker 換成 puller 與查詢端點，看的 `operation` 是 `take`。
- **資料庫、物件儲存與模型端點的憑證**：輪替的做法未定。pilot 的 admission 角色都是同一個擁有者角色（第 2 節「資料庫」），沒有第二個角色可以重疊。
- **交付 token 的簽章金鑰**：第 7 節「限制」。

輪替 canonical processing 的回報 credential：

1. **加新的 digest。**
   - 做什麼：用第 1 節開頭的三行產生新的 credential，digest 加進 `admission.pipelines`，登記和舊的完全相同；`check-config`、合併、同步。
   - 怎麼確認：`check-config` 以 0 結束；`<release>-api` 的 rollout 完成（Application 同步到合併後的 commit 之後，第 2 節「加一個讀取端」第 3 步）；用新的原文跑`kp-admission` 的 README「部署後怎麼測」的「worker 的回報 token」那個呼叫（它什麼都不改），回 `202`。
   - 不對時：兩筆的登記不同時 `api` 不啟動（第 1 節）。
2. **worker 拿到新的原文。**
   - 做什麼：用上面 (a) 或 (b) 把新原文送到 orchestration worker。它們的 Deployment 是 `kubectl get deployment -l app.kubernetes.io/instance=<release>,kp.queue=orchestration`；(a) 是對它們 `kubectl rollout restart`。(a) 在重啟之前、(b) 在合併改指新 Secret 的變更之前，先確認 Secret 裝的是新原文，不印出它：`kubectl get secret <名稱> -o jsonpath='{.data.<key>}' | base64 -d | sha256sum | cut -d' ' -f1` 等於新的 digest。
   - 怎麼確認：上面的 digest 相同；每個 orchestration worker 的 rollout 完成，之後 `kp_api_calls_total{operation="report_status"}`（跨 `api` pod 加總）增加：沒登記的 credential 不算進這個次數（第 4.2 節），所以要有一份文件正在處理。限制：舊的 digest 還在，這個次數分不出 worker 用的是哪一把，要到第 3 步才分得出。
   - 不對時：pod 起不來，`kubectl describe pod` 的 event 說找不到 Secret 或 key；次數不增加而 `api` 的 warning log 有 `call without a registered pipeline credential from <peer>`：新原文和第 1 步的 digest 對不上。
3. **拿掉舊的 digest。**
   - 做什麼：從 `admission.pipelines` 拿掉舊的；合併、同步。
   - 怎麼確認：`<release>-api` 的 rollout 完成（Application 同步到合併後的 commit 之後，第 2 節「加一個讀取端」第 3 步）之後，`kp_api_calls_total{operation="report_status"}` 仍在增加（同樣要有一份文件正在處理），`api` 的 log 也沒有新的 `call without a registered pipeline credential` 行；用舊的原文跑同一個呼叫，回 `401`。
   - 不對時：`api` 的 warning log 有 `call without a registered pipeline credential from <peer>`：還有 worker 用舊的原文；舊 digest 加回去，回到第 2 步。

## 9. 監控

### 抓取目標

路徑都是 `/metrics`。每個 pod 都帶 `app.kubernetes.io/instance=<release>`。

| 元件 | pod 的 `app.kubernetes.io/component` | port 名稱（預設） | Service |
|---|---|---|---|
| `api` | `api` | `metrics`（9090，`admission.api.metricsPort`） | `<release>-api` |
| `dispatcher` | `dispatcher` | `metrics`（9090） | `<release>-dispatcher-metrics` |
| puller | `projection-puller` | `metrics`（9100） | `<release>-projection-puller` |
| 查詢端點 | `projection-query` | `metrics`（9101） | `<release>-projection-query` |
| worker | `worker-<版本>-<queue>`，另有 label `kp.profile`、`kp.queue`、`kp.build` | `metrics`（9090）、`sdk-metrics`（9091，Temporal SDK 的） | 沒有 |

- 抓每個 pod，不是 Service 的位址：計數（名稱以 `_total` 結尾）是每個 pod 各自的，`api` 的 gauge 每個 pod 各量一次（規格 §9）。
- CronJob、一次性的 Job 與 promoter 沒有 metrics port：CronJob 量到的值由 `api` 匯出（第 2 節「維運上要知道的幾件事」）。
- `podAnnotations` 是套到每個 pod 的同一組值（`values.yaml`），而各元件的 port 不同：公司的 Prometheus 怎麼找到每個 pod 的 port，問 infra。
- 規格 §9 的 Metrics 一項列的名稱（`dispatcher` 的計數，`api` 量的派送、reconcile 與 `expire` 的 gauge）暫定，等 #78 的命名規則。

### 告警規則

讀法：`api` 匯出的 gauge 跨 `api` pod 用 `max`；計數跨 pod 用 `sum`（`api` 的 `kp_api_calls_total`、`kp_handoff_stops_total`，`dispatcher` 的 `kp_admission_dispatches_total`；規格 §9、§7.4）。CronJob 寫的 gauge 在 CronJob 停了之後不再更新，所以每條這種規則搭配第 2 條；`apply-adoption` 不寫 `kp_admission_job_last_run_timestamp_seconds`，第 3、4 條的值過時看 `kp_admission_adoption_runs` 不再增加（規格 §3：它只增不減）。門檻與持續時間寫「未定」的，規格沒有數字，由 #78 定；規格有數字的照寫。現在能做的：把每條規則連同它的 metric 與條件交給 infra；pilot 的數字由平台團隊和 infra 在現場定（使用者 2026-12-10：等部署拓樸決定的 pilot 值在現場定）。「持續」寫「—」的列，條件本身已帶時間或次數：第 2、4、9、13 條比的是秒數，第 12 條是超過 24 小時，第 10 條是連續失敗 5 次，第 11 條是每一次停止。

| # | 條件 | 持續 | 先看哪裡 | 依據 |
|---|---|---|---|---|
| 1 | Deployment 沒有 ready：要叢集的 Deployment 狀態 metric，問 infra | 未定 | 第 2 節第 4 步；以 exit code 2 結束的 worker 只在這裡看得到 | profiles README 的 Promoter |
| 2 | 現在減去 `kp_admission_job_last_run_timestamp_seconds{job}`（`reconcile`、`enforce`、`declare`、`scan`、`expire`）超過門檻：未定，各 CronJob 的週期在第 2 節第 7 步 | — | `kubectl get jobs`、最後一次的 log | 規格 §8、§9 |
| 3 | `kp_admission_adoption_status{media_type,result="refused"}` 是 1；規則算連續的拒絕：晚啟動、拿到舊 ConfigMap 的 pod 會被拒一次 | 未定 | 第 2 節第 6 步的 `reason` | 規格 §3 |
| 4 | `kp_admission_adoption_status{media_type,result="waiting"}` 是 1，而且 `kp_admission_adoption_status_seconds{media_type}` 超過門檻：未定 | — | 同上 | 規格 §3 |
| 5 | promoter 失敗：它只寫 log、以 exit code 1 結束，Job 失敗的 metric 問 infra；或 `promoter ok` 太久沒出現 | 未定 | 第 2 節第 5 步 | profiles README 的 Promoter |
| 6 | `kp_admission_requests_awaiting_dispatch_oldest_seconds` 超過門檻：未定 | 至少 1 分鐘 | `kp_admission_dispatches_total{outcome="start_failed"}`、`dispatcher` 的 log、Temporal | 規格 §9 |
| 7 | `kp_admission_deletions_unenforced{reason}` 大於 0 | 未定 | `reason` 是 `silent`：第 9 條；`reset`：`kp_handoff_reset_pending`；`held`：`enforce` 的 log 列出擋住的讀取端 | 規格 §8 Alerting |
| 8 | `kp_admission_requests_overdue{adopted_version}` 大於 0 | 未定 | worker 的 log、Temporal | 規格 §9 |
| 9 | 有欠的工作（`kp_handoff_owed{projection,kind}` 有一個 `kind` 大於 0），而且 `kp_handoff_seconds_since_pull{projection}` 超過 900（15 分鐘，暫定） | — | 告訴那個讀取端的團隊 | 規格 §7.2、§7.4 Silence |
| 10 | `kp_handoff_records_failing{projection}` 大於 0（連續失敗 5 次） | — | 告訴那個團隊 | 規格 §7.4 Logs and metrics |
| 11 | `kp_handoff_stops_total{projection}` 增加（停止交付一份紀錄） | — | `kp_handoff_records_stopped`；告訴那個團隊 | 規格 §7.4 Logs and metrics |
| 12 | `kp_handoff_offers_over_24h{projection}` 大於 0 | — | 告訴那個團隊 | 規格 §7.4 |
| 13 | `kp_handoff_oldest_owed_seconds{projection}` 超過門檻：未定 | — | 只拿移除的讀取端，寫入一直在等 | 規格 §7.4 Silence |
| 14 | `kp_admission_reruns_retrying{reason}` 超過門檻：未定 | 未定 | `reason`；scan 的重跑 | 規格 §7.2、§9 |
| 15 | `kp_admission_reruns_stopped{reason}` 超過門檻：未定 | 未定 | 等下一次採用 | 規格 §7.2、§9 |
| 16 | 上傳失敗率：`kp_api_calls_total{operation="upload_file",status}` 中不是 `204` 的比例超過門檻：未定 | 未定 | 第 2 節「結果不如預期時」的上傳幾列 | 指南第 6.4 節 |
| 17 | `kp_admission_expired_batches{outcome="left"}` 大於 0（`expire` 這時也以 exit code 1 結束） | 未定 | `expire` 的 log：storage 連不到，或憑證少了權限 | 指南第 6.4 節要的是等待清理的 batch 數；匯出的只有上一次 `expire` 因 storage 失敗而留到下一次的，沒有 metric 算全部 |

`kp_admission_documents_on_withdrawn`、`kp_admission_documents_without_current` 與 `kp_admission_requests_settled_by_scan` 也由 `api` 匯出，規格沒有寫它們的告警（「Alert rules are #78's」，規格 §9）。授權的訊號在第 4.3 節，metric 是 `kp_authz_decisions_total{operation,outcome,pep}` 與 `kp_authz_decision_duration_seconds{operation}`，沒有寫成規則。worker 自己的 metric、Temporal SDK 的與 reference projection 的：規則未定。
