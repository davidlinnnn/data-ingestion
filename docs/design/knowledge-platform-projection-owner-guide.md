# Knowledge Platform projection owner 指南：handoff 機制與 consumer SDK

**狀態：** 2026-12-01 起是讀取端（projection）與平台之間 handoff 的現行契約（[#301](https://github.com/davidlinnnn/data-ingestion/issues/301)），決策改變時更新本文。本文只寫現在的結果；決策的經過與理由在 [canonical consumption 設計紀錄](knowledge-platform-canonical-consumption.md)（下稱 DR）與 [admission 規格](knowledge-platform-admission-spec.md)（下稱規格）。兩者和本文不一致時，以規格為準，並回報為本文的錯誤。

**讀者是 projection owner**：在 LLM-Wiki、RAG 等團隊裡，要把平台的文件變化接進自己服務的開發者。讀完本文，不必讀規格、設計紀錄或程式，就能做出一個符合契約的 projection，不論用 Python SDK，還是直接打 HTTP（例如 TypeScript 服務）。

| 你想知道 | 先讀 |
|---|---|
| 整套機制在做什麼 | §1、§2 |
| 每個機制的細節：什麼時候做、平台怎麼回、失敗怎麼辦、要存什麼 | §3 |
| 所有時限與上限 | §4 |
| 怎麼接上平台、怎麼用 SDK | §5、§6、§7 |
| 一個能跑的例子 | §8 |
| 上線前與上線後 | §9 |
| 直接的問題（heartbeat 怎麼做、有沒有 ack、怎麼 retry……） | §10 |

**本文怎麼標來源。** 每一條陳述附來源：規格或 DR 的條文，以及驗過它的測試（`檔案::測試名`，都在 repo 的 `tests/` 下）。只是 reference projection 的做法、規格沒有要求的，標成**做法**。

**不在本文：** 平台的部署與維運（[#78](https://github.com/davidlinnnn/data-ingestion/issues/78)）、TypeScript SDK、表格內容的讀取端規則（[#295](https://github.com/davidlinnnn/data-ingestion/issues/295)）。合成產物、mini-batch 與義務檢查表由 [#296](https://github.com/davidlinnnn/data-ingestion/issues/296) 寫進 §12。

## 1. 一頁看懂

平台把每份文件處理成 Canonical 內容（Markdown 加上圖、表等產物），並在 **Change Feed** 記下每一次變化。projection 讀 feed、讀內容、寫進自己的儲存（搜尋索引、Wiki 頁面），再把「我現在存了什麼」回報給平台。平台用這份回報算出每份文件的 readiness，也用它判斷一份被刪除的文件是不是真的從所有 projection 消失了。

```mermaid
flowchart LR
  subgraph Platform["平台（api）"]
    Feed[("Change Feed")]
    Read["讀取 API<br/>/read/v1/"]
    Report["回報 API<br/>/report/v1/"]
    Mirror[("serving 事實<br/>（平台的鏡像）")]
    Ready["readiness<br/>刪除判定"]
    Authz["authz API<br/>/authz/v1/"]
    Feed --> Read
    Report --> Mirror --> Ready
  end
  subgraph Owner["projection（owner 的服務）"]
    Reader["reader<br/>讀 feed、存 cursor"]
    Worker["worker<br/>reconcile 一份文件"]
    Store[("owner 的儲存<br/>索引、頁面")]
    State[("owner 的狀態<br/>cursor、fact_version、<br/>未完成的登記、待送的事實")]
    Query["查詢端"]
  end
  Read -- "事件、文件狀態、內容" --> Reader
  Reader --> Worker
  Worker -- "登記、事實、heartbeat、<br/>repair view、Build 狀態" --> Report
  Worker --> Store
  Worker --> State
  Query --> Store
  Query -- "readable" --> Authz
```

名詞（完整定義在 [`CONTEXT.md`](../../CONTEXT.md)）：

| 名詞 | 意思 |
|---|---|
| projection | 一個把 Canonical 內容做成產品的讀取端，例如 `retrieval`、`llm-wiki`。名稱由平台維運者登記（§5.2） |
| Change Feed（feed） | 平台記錄文件變化的有序紀錄。每個事件只說「哪份文件變了」，不帶內容 |
| cursor | projection 在 feed 上讀到的位置。不透明的字串，平台替每個 projection 存一個 |
| Build | 一個 projection 的資料的一份完整實例。狀態：`building`、`serving`、`retained`、`retired`。同一時間只有一個 `serving` |
| serving 事實（fact） | 「Build B 的文件 D、在 Resource R 下、是哪個版本」的一筆回報。狀態 `pending`（登記了、還沒寫完）、`included`（已存）、`removed`（已移除） |
| `fact_version` | 每筆事實的版本號。Build 內只增不減的整數，由 owner 分配 |
| 登記（registration） | 寫入儲存之前，先向平台報一筆 `pending` 事實。平台同時檢查這份文件還能不能寫 |
| heartbeat | 定期回報儲存的筆數與 digest，讓平台比對鏡像；也是 Build 還活著的訊號 |
| repair view | 一個 Build 在某一刻的完整內容，分頁送給平台，整份替換平台的鏡像 |
| readiness | 一份文件現在能被讀到的程度：`ready`、`ready_stale`、`not_ready` 等。只算 `serving` 的 Build |
| Knowledge Profile | 一個 Source 開了哪些 projection。`profile_seq` 是它的版本（一個 feed 位置） |
| Resource | 權限的單位。一份文件屬於一個 Resource，`resource_id` 是不透明的字串 |
| narrowing | 縮小可讀範圍的變化：刪除、改綁出原 Resource。優先處理，有清理時限（§3.1） |
| Source | 把文件交給平台的系統（例如 KM），每份文件屬於一個 Source |
| Source Revision、Canonical Revision | 一份文件的一次提交（`source_revision_id`），與平台處理它得到的一版 Canonical 內容（`canonical_revision_id`，`crv_` 開頭）。文件狀態的 `current` 指向目前的這一對 |
| pipeline | 平台維運者替每個 projection 登記的回報身分（§5.2），帶兩個期限：`start_deadline_s`、`update_interval_s` |
| attention | 平台告訴 Source 與維運者「誰要處理」的標記：`processing_failed`（重試用完仍失敗）、`skipped`、`progress_stalled`（attempt 超過期限沒更新，而且 projection 還沒提供那個 attempt 的 Source Revision）、`status_unverified`（serving 的 Build 失聯） |
| 被要求 serve 的 Build | owner 的部署設定說「這個程序要讓哪個 Build serve」的那個 `build_id`。**做法：** reference projection 用 `KP_PROJECTION_BUILD_ID` |

`CONTEXT.md` 的 Build 是「一個 Published View 的資料的一份實例」；本文說「一個 projection 的資料」，指的是同一件事。readiness 在 `CONTEXT.md` 叫 Context Readiness。本文引用的 DR 與規格條文編號（A2、C3、B5、R-a 等）只是來源，讀者不必查。

## 2. 一份文件的流程

### 2.1 新文件：從事件到 `ready`

```mermaid
sequenceDiagram
  autonumber
  participant P as 平台
  participant O as projection
  participant S as owner 的儲存
  P->>P: 文件被接受（Canonical Acceptance），feed 寫入 current_revision_changed
  O->>P: GET /read/v1/feed?cursor=C
  P-->>O: events、next_cursor
  O->>P: GET /read/v1/documents/D/state?at_least=事件位置
  P-->>O: resource_id、current（revision ID）、status active
  O->>O: 分配 fact_version v1，存下「D 已登記」
  O->>P: POST /report/v1/builds/B/registrations（pending，v1）
  P-->>O: 200（平台已記下 pending）
  O->>P: GET /read/v1/documents/D/revisions/crv
  P-->>O: 內容
  O->>S: 寫入
  O->>O: 分配 v2，存下「待送 included v2」
  O->>P: POST /report/v1/builds/B/facts（included，v2）
  P-->>O: 200（readiness 變成 ready）
  O->>P: PUT /read/v1/consumers/{projection}/cursor（next_cursor）
```

順序的重點：登記被接受之後才寫儲存；寫完之後用**新的** `fact_version` 確認；這一頁事件都處理完、結果都存下來之後，才回報 cursor。來源：DR §5.2、規格 §7.4 Facts；`test_reference_projection.py::test_an_accepted_document_is_written_confirmed_and_ready`（由 feed 事件走到 `ready`）、`test_minimal_projection.py::test_a_document_goes_to_ready_and_a_deletion_removes_it`（由 bootstrap 走到 `ready`）。

### 2.2 更新、刪除、改綁

```mermaid
sequenceDiagram
  autonumber
  participant P as 平台
  participant O as projection
  Note over P,O: 更新：新的 Source Revision 被接受
  P->>O: current_revision_changed（normal）
  O->>P: 登記新版本（pending）
  Note over P: 寫入期間 readiness 是 ready_stale，舊版本照常算在 serving
  O->>P: included（新版本、新的 fact_version）
  Note over P: readiness 回到 ready
  Note over P,O: 刪除：Source 刪了文件
  P->>O: document_deleted（narrowing）
  O->>P: 讀文件狀態
  P-->>O: status deleted
  O->>O: 從儲存移除
  O->>P: removed（新的 fact_version）
  Note over P: 所有沒退役的 Build 都不再持有 D 的 included 或 pending，刪除判定為完成
  Note over P,O: 改綁：文件移到另一個 Resource
  P->>O: inclusion_changed（narrowing）
  O->>P: 讀文件狀態
  P-->>O: resource_id 是新的 Resource
  O->>P: 舊 Resource 的 removed
  O->>P: 新 Resource 的登記，寫入後 included
```

- 更新：平台在新版本確認之前，仍把舊版本算成 serving，所以文件是 `ready_stale`，不會掉成 `not_ready`（規格 §7.4 Facts；`test_serving.py::test_a_document_written_over_keeps_its_served_revision_until_confirmed`、`test_reference_projection.py::test_an_update_reads_ready_stale_while_it_is_written_then_ready`）。
- 刪除：刪除的判定是「沒有任何未退役的 Build 持有 D 的 `included` 或 `pending` 事實」（DR C3；`test_reference_projection.py::test_a_deletion_is_removed_and_then_judged_enforced`）。
- 改綁：事實的 key 含 `resource_id`，所以舊 Resource 的 key 要回報 `removed`，新 Resource 是另一個 key（規格 §7.4 Facts；`test_reference_projection.py::test_a_rebind_removes_the_old_resource_and_includes_the_new`）。

## 3. 機制

每一節回答同一組問題：做什麼與為什麼、什麼時候做、平台怎麼回（哪個回應是 ack）、失敗怎麼辦、要自己持久化什麼、做錯會怎樣。HTTP 細節在 §7。

### 3.1 讀 feed 與回報 cursor

| 問題 | 回答 |
|---|---|
| 做什麼、為什麼 | 從 feed 得知哪些文件變了。平台替每個 projection 只存**一個** cursor，用它算這個 projection 落後多少；你自己存的 cursor 讓你當機重啟後從原處接著讀 |
| 什麼時候做 | 持續讀。`GET /read/v1/feed?cursor=C&limit=N`（N 為 1–1000，預設 100）。不帶 cursor 時回傳空的 `events` 與目前的 feed 頭（新 projection 的起點）。處理完一頁、結果都持久化之後，`PUT /read/v1/consumers/{projection}/cursor` 回報 `next_cursor`。每讀一次就回報一次，讀到空頁也回報（§3.9 說明為什麼） |
| 平台怎麼回 | feed：`200 {"events", "next_cursor"}`。每個事件有 `position`、`kind`、`document_uid`（`source_profile_changed` 沒有）、`source_id`、`priority`、`occurred_at`。cursor：`204` 是 ack，平台已記下位置。`409 CURSOR_BACKWARDS`：送的位置比平台記的舊（例如你從還原的資料庫重讀），平台保留它自己的位置（`metadata.cursor`）。**你繼續從自己的 cursor 讀，不要改用平台的位置**，否則會跳過要重讀的事件。`403`：回報了別的 projection 的 cursor。`400`：格式不對，或比 feed 還新（平台的資料庫還原了，§3.9） |
| 失敗怎麼辦 | 讀不到（連線錯誤、`5xx`）就重試，下次從自己存的 cursor 重讀。`410 CURSOR_EXPIRED`：cursor 超過 feed 的保留期（90 天），做一次 bootstrap（§3.2）。cursor 回報的連線錯誤、`5xx` 只是重送；`400` 則停止讀 feed（§3.9） |
| 要自己持久化什麼 | 自己讀到的 cursor。只有在這一頁每個事件的結果都已持久化（寫進儲存，或交給會自己重試的持久執行）之後，才把 cursor 往前存 |
| 做錯會怎樣 | cursor 先存、事件沒做完就當機：那些事件永遠不會再被讀到，文件停在舊版本，刪除的內容留在索引裡。cursor 不回報：平台的落後指標一直上升 |

**一個 projection 一個 reader。** 平台只有一個 cursor，所以 feed 由一個 reader 讀。同時有幾個沒退役的 Build（`serving`、`retained`、`building` 的候選）時，reader 把每個事件交給**每一個**沒退役的 Build 各自 reconcile；cursor 要等每個 Build 都處理完那一頁才往前。新 Build 的起點是 reader 當下的位置：從那裡開始，事件也交給新 Build，同時新 Build 列舉所有文件（§3.2 bootstrap）。切換時的 `feed_position` 就是 reader 已經讀到並處理完的位置（DR A7、D2；**做法：** reference projection 的 `Projection.enqueue`）。

**位置不是事件的識別。** 平台的資料庫還原後，同一個位置可能指向另一個事件。不要用位置來去重。

**事件種類。** `current_revision_changed`（文件的目前版本變了，可能變成沒有可用版本）、`document_deleted`、`inclusion_changed`（改綁）、`source_profile_changed`（只帶 `source_id`）。不認得的種類：有 `document_uid` 的照樣 reconcile，沒有的記 log 後跳過（DR A2，2026-11-22 修訂）。

**優先序。** `priority` 是 `narrowing`（刪除、改綁出原 Resource）、`normal`（一般更新）、`background`（方法重算、profile 變更）。narrowing 先處理，background 不能擋住另外兩種（DR §3、A3）。narrowing 的清理時限是 10 分鐘：被刪除或改綁出去的內容，要在這段時間內從查詢結果消失（[ADR-0014](../adr/0014-removal-by-projection-cleanup.md)，目標值，尚未量測）。**做法：** reference projection 有專門處理 narrowing 的 worker（`KP_PROJECTION_NARROWING_WORKERS`）；最小範例按 feed 順序逐一處理，不分優先序，只適合事件量小的時候。

**順序不可依賴。** 同一份文件的事件可能亂序到達。每個事件的意思都是「去讀這份文件現在的狀態」，處理方式是 level-triggered（DR A3）。

來源：DR A2–A5、§3；`test_feed_api.py::test_a_feed_page_carries_identities_only_and_each_read_is_counted`、`::test_a_cursor_report_that_steps_back_gets_409_with_the_platform_position`、`::test_a_projection_paused_beyond_retention_is_consistent_again_after_bootstrap`。

### 3.2 從事件到一次 reconcile；bootstrap

| 問題 | 回答 |
|---|---|
| 做什麼、為什麼 | 不論事件是什麼種類，都收斂成同一個動作：`reconcile(document_uid)`，讀文件現況，讓儲存跟著它。這樣亂序、重複、漏掉中間狀態都不會出錯 |
| 什麼時候做 | 每個帶 `document_uid` 的事件一次。`GET /read/v1/documents/{uid}/state?at_least={事件的 position}` 讀現況：平台保證回答的狀態至少和那個位置一樣新 |
| 平台怎麼回 | `200 {"resource_id", "current", "status", "copy_of"}`。`current` 是 `{"source_revision_id", "canonical_revision_id", "source_revision_created_at"}` 或 `null`（還沒有可用版本）。`status` 是 `active`、`deleted`、`withdrawn`（pilot 不會出現 `withdrawn`）。刪除的文件回 `status: deleted`、`current: null`，仍帶 `resource_id`，不是 `404`。`copy_of` 在 v1 一律是 `null`（文件複製還沒有）。`404 DOCUMENT_NOT_FOUND`：平台從來沒有這個 uid，當成刪除處理（移除你持有的）。`503 STATE_BEHIND`：狀態還沒追上 `at_least`，稍後重試。`400`：`at_least` 不是位置 |
| 失敗怎麼辦 | `503` 重試。整個 reconcile 失敗就整個重做：它是冪等的 |
| 要自己持久化什麼 | 每個儲存項目屬於哪個 Source（文件狀態不回 Source，判斷 profile 要用；事件帶 `source_id`）。事件的結果持久化之前，cursor 不往前（§3.1）。另外，同一份文件同一時間只能有一個 reconcile 在跑；正在跑時又來一個事件，要在目前這次結束後**再跑一次**，不能因為「已經在跑」就丟掉（DR A9） |
| 做錯會怎樣 | 同一份文件兩個 reconcile 同時跑：舊結果可能蓋掉新結果，`fact_version` 交錯。丟掉「已在跑」的事件：錯過最後一次變化，直到下一個事件才修正 |

**判斷規則**（[DR B1](knowledge-platform-canonical-consumption.md#b-input-scope-and-publication)）：文件該出現在產品裡，若且唯若 `status` 是 `active`、`current` 不是 `null`、而且文件的 Source 的 Knowledge Profile 開了這個 projection。否則移除。feed 不依 Source 過濾，登記的檢查也不看 profile，所以 profile 要你自己查：每次 reconcile 讀一次 `source_profile`，或快取每個 Source 的 profile、收到 `source_profile_changed` 時更新。Wiki 頁面一頁有多個來源時，序列化的單位是頁面上每一個來源（DR A9）。

**bootstrap**（新 projection、新 Build、或 `410 CURSOR_EXPIRED`）：先 `GET /read/v1/feed`（不帶 cursor）記下 feed 頭當起點；再 `GET /read/v1/sources` 列出 Source，對每個 Source 讀 profile（`GET /read/v1/sources/{id}/profile`），有開這個 projection 的就分頁列出文件（`GET /read/v1/sources/{id}/documents?after=&limit=`，`next_after` 為 `null` 是最後一頁）並逐一 reconcile；最後把**儲存裡有、但列舉沒列出來**的文件也 reconcile 一次（R-a：被刪除的文件不會出現在列舉裡）。之後從記下的起點讀 feed（DR A4）。

**`source_profile_changed`**：重讀這個 Source 的 profile。開了這個 projection：reconcile 它的每份文件；關了：移除它的每份文件。完成後回報 backfill（§3.8）。這是低優先的工作（DR A9）。

來源：DR A3、A4、A6、A9；`test_feed_api.py::test_document_state_answers_its_fields_404_for_an_unknown_uid_and_503_when_behind`、`test_reference_builds.py::test_a_source_that_stops_listing_the_projection_has_its_documents_removed`。

### 3.3 先登記再寫入

| 問題 | 回答 |
|---|---|
| 做什麼、為什麼 | 寫儲存之前，先向平台登記一筆 `pending` 事實。平台在同一個交易裡檢查：文件存在、沒被刪除、綁在事實的 Resource、事實的 Source Revision 與 Canonical Revision 都是目前的。通過才記下 `pending`。這樣「寫入已經落地、確認還在路上」時文件被刪除，平台也看得到 `pending`，不會誤判刪除已完成 |
| 什麼時候做 | 每次要寫入（新增或更新）一個 key（Build、`document_uid`、`resource_id`）之前。一次 1–1000 筆，全部記下或全部不記，所以一次登記只放**一次寫入**的事實（例如一個 Wiki 頁面的每個來源）。把互不相干的文件放在同一次登記裡，一份被拒會讓其他的也沒記下 |
| 平台怎麼回 | `200 {"repair_requested"}` 是 ack：平台持有這些 key 的 `pending`（或更新的版本），可以寫入。`409 SUPERSEDED`：檢查沒過，`metadata.document_uid` 是第一個沒過的文件，**一筆都沒記**。`409 FENCED`：版本被過期 tombstone 擋下（§3.4），一筆都沒記。`409 BUILD_STATE`：Build 已退役 |
| 失敗怎麼辦 | `SUPERSEDED`：丟掉這次的結果，不寫。之後的事件會再 reconcile。如果把互不相干的文件放在一起登記，拿掉 `metadata.document_uid` 那份，其餘的重新登記。這筆登記若送過不只一次（例如第一次沒收到回應），前一次可能已被記下，所以要把登記裡的**每個 key** 當成「放棄的寫入」處理：用新的 `fact_version` 回報儲存裡實際有的東西，有舊版本就 `included`（舊的 revision），沒有就 `removed`。最簡單的正確做法是每次 `SUPERSEDED` 都這樣做，不必記送了幾次。`FENCED`（`metadata.document_uid`）：同樣放棄，平台會要求 repair（§3.6）。連線錯誤、`5xx`：原樣重送，重送是安全的。從 `issued_at` 起 24 小時還沒收到 ack：放棄這次寫入（刪掉本地的登記，不寫），送 repair view；view 照儲存實際的內容寫 |
| 要自己持久化什麼 | 送出登記**之前**，把這筆登記（key、revision、`fact_version`）存下。寫入完成並確認之後才移除。當機重啟後，對每一筆還在的登記：要不重新做完寫入，要不當成放棄的寫入回報 |
| 做錯會怎樣 | 不登記就寫：寫入完成、確認還沒送到時文件被刪除，平台判定刪除完成，但內容還在被查詢（模擬中 1,000 次有 7 次）。登記沒存下就當機：`pending` 留在平台上，超過 30 分鐘（`PENDING_MAX`）平台要求 repair，期間這份文件的刪除判定一直等它 |

`pending` 疊在 `included` 上：同一個 key 已經 `included`、又登記新版本時，平台在確認之前仍把舊的 Source Revision 算成 serving；對刪除判定與其他讀者，這個事實是 `pending`（規格 §7.4，使用者 2026-11-22 的裁定）。

`pending` 太久：從登記到確認超過 `PENDING_MAX`（30 分鐘），平台要求 repair（`pending_expired`）。這只會多一次 repair，不會出錯。一次寫入（含暫停、重試）要遠小於這個值；**做法：** reference projection 一次執行最長 600 秒就結束。

來源：DR §5.2、B5、K1；規格 §7.4 Facts；`test_serving.py::test_a_registration_passes_the_check_or_records_nothing`、`::test_an_abandoned_write_over_a_served_revision_reports_what_the_store_holds`、`::test_a_pending_fact_past_pending_max_requests_a_repair`、`test_deletion.py::test_sc15_a_registered_write_holds_the_deletion_until_it_is_removed`。

### 3.4 回報事實與 `fact_version`

| 問題 | 回答 |
|---|---|
| 做什麼、為什麼 | 寫入完成後回報 `included`，移除後回報 `removed`。平台用這些事實維護鏡像，算 readiness 與刪除判定 |
| 什麼時候做 | 每次寫入或移除之後。一次 1–1000 筆；可以合併多筆一起送 |
| 平台怎麼回 | `200 {"fenced", "repair_requested"}` 是 ack：`fenced` 以外的事實都已處理（較舊的版本也回 `200`，但不改任何東西）。`fenced` 是 `[{"document_uid", "resource_id"}]`，列出被過期 tombstone 擋下的 key：這些**不要再送**，平台會要求 repair。`409 BUILD_STATE`：Build 已退役 |
| 失敗怎麼辦 | 連線錯誤、`5xx`：原樣重送（同樣的 `fact_version`、同樣的 `issued_at`），結果相同。從 `issued_at` 起算 24 小時內還送不成功，就不要再送這筆，改送 repair view（§3.6） |
| 要自己持久化什麼 | 分配出去的最大 `fact_version`；每個儲存項目最後回報的 `fact_version`；還沒被平台接受的事實（含 `issued_at`），當機後要重送。分配版本與記下「這個版本給了誰」要在同一個交易裡 |
| 做錯會怎樣 | 版本號重複使用或倒退：新的事實被當成舊的，平台不更新，readiness 回不來，或刪除判定不了。忘了回報 `removed`：平台以為內容還在，刪除永遠判定不完成 |

**`fact_version` 的取號規則**（規格 §7.4 Facts、DR C2）：

- 從 1 開始的整數，在一個 Build 內只增不減，可以跳號，永遠不重設（移除之後也不重設）。
- 每筆事實各取一個新號，包括：登記、寫入後的 `included` 確認（**新的號**，不沿用登記的號）、`removed`、放棄寫入時的回報。
- 平台對每個 key 只保留最高版本；較舊的回 `200` 但不改任何東西。所以重送與亂序都安全。
- 自己的資料庫遺失或還原之後，新號要大於 `GET /report/v1/builds` 列出的 `fact_version`（§3.10）。

**事實的欄位：** `document_uid`、`resource_id`（照文件狀態回答的完整值，不要自己組）、`source_revision_id`、`canonical_revision_id`、`fact_version`、`issued_at`（RFC 3339，帶時區；第一次產生這筆回報的時間，重送不改）、`state`（`included` 或 `removed`）。`removed` 的 revision 填儲存項目的那一版；儲存裡沒有（放棄了第一次寫入）就填登記的那一版。

**tombstone 與過期擋板。** `removed` 事實保留 30 天。過期後，平台仍記得它的版本與過期時間：一筆版本不高於它、而且 `issued_at` 早於過期時間的回報會被擋下（`fenced` 或 `FENCED`），避免一個非常晚到的 `included` 讓已刪除的文件復活（DR §5.3）。

來源：DR C2、§5.3；規格 §7.4 Facts；`test_serving.py::test_the_highest_fact_version_wins_and_a_removed_fact_ends_serving`、`::test_an_old_report_after_a_tombstone_expired_is_fenced`、`::test_a_registration_naming_a_key_twice_keeps_its_highest_version`、`test_reference_repair.py::test_a_fact_unsent_for_24_hours_is_not_sent_again_and_a_view_restates_it`。

### 3.5 heartbeat

| 問題 | 回答 |
|---|---|
| 做什麼、為什麼 | 兩個用途。一、比對：平台用同樣的算法算自己的鏡像，不一致就要求 repair，抓出筆數沒變的靜默漂移。二、存活：Build 一段時間沒有任何回報，平台就當它失聯 |
| 什麼時候做 | 每個沒退役的 Build（`building`、`retained` 也要）定期送，間隔要小於這個 projection 登記的 `update_interval_s`（§5.2）。**做法：** reference projection 預設 60 秒。算的時候這個 Build 不能有回報在途中（在途的回報會造成不一致）：多個 worker 時，用一把讀寫鎖（每個 Build 一把，或整個程序一把）：回報持有共享鎖，heartbeat 持有獨占鎖。**做法：** reference projection 整個程序一把，`Projection.window` 與 `quiet`。view 傳送期間 heartbeat 照常送 |
| 平台怎麼回 | `200 {"repair_requested"}` 是 ack：比對完成。`repair_requested` 是 `null`，或 `{"reason", "requested_at"}`，表示平台要求這個 Build 送 repair view。`409 BUILD_STATE`：Build 已退役 |
| 失敗怎麼辦 | 連線錯誤、`5xx`：下一次照常送。`repair_requested` 不是 `null`：送 repair view（§3.6）。要求會一直留著，直到一份 view 裝上；在那之前它不擋任何回報。不只 heartbeat，Build 狀態、登記、事實、view 的回應也都帶 `repair_requested`，哪一個帶回非 `null` 都要處理 |
| 要自己持久化什麼 | 不用另外存。筆數與 digest 從儲存與未完成的登記算出來 |
| 做錯會怎樣 | 不送：超過 `update_interval_s`，這個 Build 失聯。serving 的 Build 失聯時，它的文件顯示 `status_unverified`；只要有任何未退役的 Build 失聯，**整個平台**的刪除判定都暫停。digest 算錯：每次都要求 repair，白做整份 view |

**筆數與 digest 怎麼算**（規格 §7.4 Repairs and heartbeats、DR §5.5）：

- 集合：這個 Build 儲存裡的每個項目，加上每筆未完成的登記。同一個 key 兩者都有時，算一次，以登記為準（用登記的 `canonical_revision_id`）。
- `count`：集合的筆數。
- `digest`：對每個項目，把 `document_uid`、`resource_id`、`canonical_revision_id` 用位元組 `0x1F` 接起來，UTF-8 編碼後取 SHA-256；所有項目的 32 位元組 SHA-256 逐位元組做 XOR；寫成 64 個小寫十六進位字元。集合是空的時候是 64 個 `0`。
- `repair_requested.reason` 的值：`heartbeat_mismatch`、`pending_expired`（§3.3）、`fenced`（§3.4）、`view_expired`、`view_fenced`（§3.6）、`writes_lost`（§3.9）。它只顯示第一個原因，之後的原因不取代它，`writes_lost` 例外。

```python
digest = 0
for e in entries:  # 儲存項目加上未完成的登記，同一個 key 只取登記
    joined = "\x1f".join((e["document_uid"], e["resource_id"], e["canonical_revision_id"]))
    digest ^= int.from_bytes(hashlib.sha256(joined.encode()).digest(), "big")
body = {"count": len(entries), "digest": f"{digest:064x}"}
```

**存活怎麼算**（規格 §7.4 Liveness）：任何一個被平台接受的回報都算，不只 heartbeat；被拒的不算，但 `FENCED` 的登記、attempt 回報的 `409` 與 `VIEW_DISCARDED` 的頁算。

來源：規格 §7.4 Repairs and heartbeats、Liveness；DR §5.5、§5.6；`test_serving.py::test_the_heartbeat_digest_is_the_xor_of_each_entrys_sha256`、`::test_a_heartbeat_that_disagrees_with_the_mirror_requests_a_repair`、`::test_a_silent_attempt_is_stalled_and_a_silent_build_unverified`、`test_deletion.py::test_no_judgment_while_a_build_has_no_liveness`、`test_reference_builds.py::test_every_build_not_retired_sends_a_heartbeat_while_building_and_retained`、`test_minimal_projection.py::test_a_heartbeat_that_does_not_match_is_answered_by_a_repair_view`。

### 3.6 repair view

| 問題 | 回答 |
|---|---|
| 做什麼、為什麼 | 把一個 Build 在某一刻的完整內容送給平台，平台用它一次替換整個鏡像。它修復一切漂移：漏送的事實、放棄送出的事實、平台遺失的寫入 |
| 什麼時候做 | `repair_requested` 不是 `null`、而且這個 Build 沒有 view 正在傳送時；把 Build 切換成 `serving` 之前也送一份（平台不檢查這一條）；其他時候隨時可以送 |
| 平台怎麼回 | 每頁 `200 {"view", "repair_requested"}`：`view` 是 `incomplete`（還缺頁）或 `installed`（最後一頁到了，鏡像已替換，這是 ack）。`409 VIEW_DISCARDED`，`metadata.reason` 說明原因（下表）。`400`：頁的 `captured_at`、`watermark`、`pages` 和這份 view 第一頁不同、頁碼超過 `pages`、或 `captured_at` 比平台時鐘快一分鐘以上 |
| 失敗怎麼辦 | 單頁連線錯誤、`5xx`：重送那一頁，頁可以亂序、可以重複。`VIEW_DISCARDED`：看原因 |
| 要自己持久化什麼 | 不用存 view 本身。但 view 要從**一個一致的快照**取：讀 `watermark`（Build 內分配過的最大 `fact_version`）與所有項目要在同一個交易（或等效機制）裡，確保每個不高於 `watermark` 的版本都反映在 view 裡 |
| 做錯會怎樣 | 不送：repair 要求一直在；如果原因是平台遺失寫入，整個平台的刪除判定一直暫停。快照不一致：view 漏掉的 key 會被變成 `removed`，文件從 readiness 消失，之後再寫入才回來 |

**view 的內容**（規格 §7.4 Repair views）：每頁帶同樣的 `captured_at`（RFC 3339 帶時區，時鐘和平台差一分鐘以內）、`watermark`、`pages`（總頁數），以及 0–1000 筆 `entries`。每筆 entry 有 `document_uid`、`resource_id`、`state`（儲存項目是 `included`，未完成的登記是 `pending`；同一個 key 兩者都有就兩筆都列）、`source_revision_id`、`canonical_revision_id`、`fact_version`（這個項目最後回報的版本，不高於 `watermark`）。`view_id` 由 owner 取，最多 64 字元，一次快照一個 id。頁碼從 1 開始。沒有任何 entry 的 view 是 `pages: 1`、`entries: []`。`watermark`、`pages`、頁碼、`fact_version` 都是整數。

**平台怎麼替換**：版本高於 `watermark` 的事實是快照之後才回報的，保留；view 裡的 key 取 view 的狀態；view 裡沒有的 key 變成 `removed`。所以 view 不需要停下寫入，只要快照一致。

| `VIEW_DISCARDED` 的 `reason` | 意思 | 要做的事 |
|---|---|---|
| `superseded` | 有一份更晚快照的 view 取代了它 | 停止送這份的頁。不必重拍，更晚的那份會回應要求 |
| `expired` | 從 `captured_at` 起 24 小時內沒送完 | 重拍一份新的 view，用新的 `view_id` |
| `fenced` | 裡面有 entry 被過期 tombstone 擋下，整份作廢 | 重拍一份新的 view |
| `writes_lost` | 平台遺失了寫入（§3.9），宣告之前（含當時）拍的 view 都不算 | 重拍一份新的 view |

重送一份已作廢的 view 的頁，回同樣的原因。一份已 `installed` 的 view 的頁重送，回 `installed`，並重算一次 readiness。

**期限與大小。** 一份 view 要在 `captured_at` 起 24 小時內送完。替換在平台資料庫的一個交易裡做，交易上限 60 秒（合併期間閒置 30 秒）；太大的 Build 永遠裝不上 view。唯一的量測：50,000 筆 entry 的最後一頁花了 20 秒，一份真實文件的 readiness 重算約 1.2 ms（規格 §7.4 Readiness changes）。最後一頁的逾時要設得比這個長（§6.3）。

來源：DR §5.4；規格 §7.4 Repair views；`test_repair.py::test_a_complete_view_replaces_the_mirror_and_ends_the_request`、`::test_pages_out_of_order_or_repeated_install_the_same_mirror`、`::test_a_view_past_its_lifetime_is_discarded_and_a_fresh_one_asked`、`::test_a_view_the_expiry_fence_stops_is_discarded_whole`、`::test_a_key_stored_and_registered_is_pending_and_keeps_serving`、`test_reference_repair.py::test_a_superseded_view_sends_no_more_pages_and_the_next_heartbeat_answers_the_request`、`::test_a_view_is_sent_once_before_a_switch_and_not_again_when_the_switch_is_retried`。

### 3.7 Build 生命週期

| 問題 | 回答 |
|---|---|
| 做什麼、為什麼 | 方法不相容的改版、儲存格式改變、或要整個重建時，開一個新 Build 從頭讀，追上之後切換；舊的保留一段時間，可以切回去（rollback） |
| 什麼時候做 | 新 Build：第一次 `PUT /report/v1/builds/{build_id}` `{"state": "building"}`，Build 從此存在。切換：新 Build 讀完所有文件、追上 feed、送完 repair view 之後，報 `serving`。退役：Build 的資料已經清掉、查詢再也找不到之後，報 `retired` |
| 平台怎麼回 | `200 {"state", "repair_requested"}` 是 ack。`409 GATE_FAILED`，`metadata.gate` 是第一個沒過的 gate（下表）。`409 BUILD_STATE`：不允許的轉換（例如回到 `building`、或 Build 已退役），`metadata.state` 是目前狀態。`400`：`feed_position` 不是 feed 已經到過的位置。Build 第一次回報狀態之前，它的其他路徑（登記、事實、heartbeat、view、attempt）都回 `404` |
| 失敗怎麼辦 | `GATE_FAILED`：依 gate 等待後重試（下表）。連線錯誤、`5xx`：原樣重送；重送同一個狀態回 `200`、狀態不變，並把 readiness 的重算再做一次 |
| 要自己持久化什麼 | `build_id`；每次切換的 `switch_seq`，**送出之前**先存；每個 Build 的狀態 |
| 做錯會怎樣 | Build 的資料還在就報 `retired`：刪除判定不再看這個 Build，已刪除的內容可能還被查到。不報 `retired`：失聯的 Build 讓整個平台的刪除判定暫停 |

**狀態與轉換**（規格 §7.4 Builds、DR §4、D2）：`building` →（切換）`serving` →（被下一次切換取代）`retained` →（再切回來，rollback）`serving`；任何狀態 →（owner 回報）`retired`，`retired` 是終點。平台從不自己退役 Build。只有 `serving` 的 Build 算進 readiness。

**切換的報告：** `{"state": "serving", "switch_seq", "replaces", "feed_position", "approval_ref", "evidence_ref"}`。

- `switch_seq`：大於這個 projection 先前每一次切換的數字。
- `replaces`：目前 serving 的 Build；沒有就 `null`。
- `feed_position`：這個 Build 已經讀到的 feed 位置。
- `approval_ref`、`evidence_ref`：owner 的核准與驗證證據的參照，字串或 `null`。正式環境裡方法或儲存的改變要 Published View Owner 核准；repair 重建與非正式環境的切換可以自動；正式環境的切換在 gate 失敗後重送，要重新取得核准（DR D2）。平台只記下，不檢查內容。

`switch_seq` 是從 1 起的整數。`build_id` 是 owner 取的任意字串，最多 128 字元，projection 內唯一。

| gate | 沒過的意思 | 要做的事 |
|---|---|---|
| `replaces` | `replaces` 不是目前 serving 的 Build（例如兩個切換同時送，後到的那個） | 重讀 `GET /report/v1/builds`，用正確的 `replaces` 重送 |
| `caught_up` | `feed_position` 之後最舊的 feed 事件已經等了 300 秒以上 | 繼續讀 feed，讀到空頁（已追上）後用新的 `feed_position` 重送 |
| `coverage` | 這個 Build serve 的文件數比它要取代的少 | 等它寫完更多文件再重送 |
| `removed_documents` | 它有 `included` 或 `pending` 事實指向已刪除、不存在、或已改綁到別處的文件 | 處理完那些文件的 narrowing 事件再重送 |

`switch_seq` 不高於上一次切換的 `serving` 報告，是遲到的報告：平台回 `200` 和 Build 目前的狀態，不改任何東西。

**保留與退役。** 被取代的 Build 變成 `retained`，繼續讀 feed、送 heartbeat。DR D2 預設保留 7 天，到期後 owner 清掉資料、報 `retired`。一個候選 Build（`building`）被放棄時，也要清掉資料後報 `retired`。退役一個 serving 的 Build 會讓它的文件重算 readiness，逾時要照切換的建議設（§6.3）。**做法：** reference projection 的保留期由 `KP_PROJECTION_RETENTION_S` 設定。

**讀回 Build。** `GET /report/v1/builds` 回傳這個 projection 的每個 Build（含已退役的）：`build_id`、`state`、`switch_seq`（它最後一次切換的編號，沒有就 0）、`fact_version`（平台持有它的最高版本，沒有就 0）。它不改任何東西。

來源：DR §4、D1、D2；規格 §7.4 Builds；`test_serving.py::test_only_a_serving_build_counts_and_a_switch_moves_readiness`、`::test_a_switch_that_fails_a_gate_changes_nothing`、`::test_a_build_moves_only_forward_and_its_owner_retires_it`、`::test_two_switches_racing_leave_one_serving_build`、`::test_a_retired_build_takes_no_more_reports`、`::test_the_builds_read_back_with_their_last_switch_and_highest_fact_version`、`test_reference_builds.py::test_a_new_build_reads_everything_from_a_fixed_start_switches_and_readiness_follows_it`、`::test_a_retained_build_follows_the_feed_and_a_rollback_serves_what_changed_meanwhile`、`::test_a_switch_refused_as_behind_the_feed_is_tried_again_once_caught_up`。

### 3.8 backfill 的回報

| 問題 | 回答 |
|---|---|
| 做什麼、為什麼 | Source 的 Knowledge Profile 後來才加上這個 projection 時，平台要等 owner 說「這個 Source 的文件我都讀過了」，才把這個 projection 算進這些文件的 readiness；在那之前文件維持原本的 readiness |
| 什麼時候做 | 一個 Source 的 reconcile 跑完之後（`source_profile_changed` 或 bootstrap）。`PUT /report/v1/sources/{source_id}/backfill` `{"profile_seq"}`，`profile_seq` 是你讀到的 profile 的值 |
| 平台怎麼回 | `204` 是 ack。`404`：這個 Source 沒有 Knowledge Profile。`400`：`profile_seq` 比 Source 目前的還新。比平台記的舊：`204`，不改任何東西 |
| 失敗怎麼辦 | 連線錯誤、`5xx`：重送。重送是安全的 |
| 要自己持久化什麼 | 不必。backfill 是每個 projection 一份，不分 Build。重送一次已回報的 backfill 沒有副作用；**做法：** reference projection 記下已回報的值，啟動時補送沒成功的 |
| 做錯會怎樣 | 不回報：這個 projection 在這個 Source 永遠不算進 readiness。Source 的第一個 profile 就有的 projection 不需要回報 |

來源：DR B1；規格 §7.4 Backfill；`test_serving.py::test_an_added_projection_counts_once_its_backfill_is_reported`、`test_reference_builds.py::test_a_projection_added_to_a_profile_later_backfills_and_counts_only_after_its_report`、`::test_a_backfill_report_that_fails_is_sent_again`。

### 3.9 平台遺失寫入之後的恢復

| 問題 | 回答 |
|---|---|
| 做什麼、為什麼 | 平台的資料庫還原或 failover 時，可能遺失已提交的寫入：你送過、被接受的事實、Build、切換，可能不見了。平台維運者宣告這件事之後，平台要求每個 Build 送一份宣告之後才拍的 view，把鏡像修回來 |
| 什麼時候做 | 收到 `repair_requested.reason` 是 `writes_lost`，或者一個你報過的 Build 的回報得到 `404`（平台不再認得它）時 |
| 平台怎麼回 | 宣告之前（含當時）拍的 view，頁回 `409 VIEW_DISCARDED` `writes_lost`。宣告之後 `update_interval_s` 內才第一次回報的 Build，平台分不出它是新的還是被遺失抹掉的，所以也帶 `writes_lost` 的要求 |
| 失敗怎麼辦 | 照下面的順序做。中途當機就從頭再做一次，每一步都可以重做 |
| 要自己持久化什麼 | 每個 Build 的狀態與每次切換（`switch_seq`、`replaces`、`feed_position`）。恢復靠它們把平台補回來 |
| 做錯會怎樣 | 不送 view：整個平台的刪除判定一直暫停。順序錯（先報 `retired` 再重送切換）：重送的切換的 `replaces` 對不上，`GATE_FAILED` |

**恢復順序**（規格 §7.4 Lost writes）：

1. 平台已經不認得的 Build，報 `building`。
2. 每個你持有、沒退役的 Build，送一份新拍的 view。
3. 平台沒顯示的切換，依 `switch_seq` 順序重送；`feed_position` 用 cursor 倒回之後讀到的位置（下段）。回 `400` 或 `GATE_FAILED` 就等追上 feed 再試。
4. 以上都完成後，才把還原點之後退役的 Build 報 `retired`。
5. 重送 backfill 的回報。

**cursor 倒回。** 平台的資料庫還原到較早的時間時，feed 也回到那個時間，新事件的位置會落在你已經讀過的範圍裡：feed 讀取**不會**報錯，只回 cursor 之後的事件，所以你會靜默地跳過它們。從還原到平台維運者放行為止，整個 `/read/v1/` 不對外回應。放行的條件之一是每個 projection 的 cursor 已退回到還原點或更早：平台維運者會告訴你要倒回到哪個位置（或重新 bootstrap），不論你有沒有看到任何錯誤。唯一的訊號是 cursor 回報的 `400`（比 feed 還新），而且只在 feed 重新長到那個位置之前出現，放行時可能已經消失，所以它不能取代維運者的通知。收到一次就停止讀 feed，即使重啟也不要自己恢復，等倒回的指示（[canonical persistence 設計 §7.2](knowledge-platform-canonical-persistence.md#72-還原之後的語意)）。倒回的做法與時機屬於 #78 的 runbook。**做法：** reference projection 用 `KP_PROJECTION_CURSOR_RESET` 與 `KP_PROJECTION_CURSOR_RESET_TO` 接收這個指示，並在等待期間把 `kp_projection_reader_halted` 設成 1。

**[#294](https://github.com/davidlinnnn/data-ingestion/issues/294) 的已知限制：** 從還原點到現在經過多次切換、中間的 Build 已在本地退役時，上面的順序還不完整。#294 若改了順序，由它的 PR 更新這一節。

來源：DR §5.6、G7、K2；規格 §7.4 Lost writes；`test_repair.py::test_after_lost_writes_only_a_view_captured_later_ends_the_repair`、`::test_a_build_reported_soon_after_lost_writes_may_be_an_erased_one`、`::test_an_owner_puts_erased_builds_back_in_order`、`test_reference_repair.py::test_after_lost_writes_the_builds_are_put_back_in_order_and_readiness_returns`、`::test_a_refused_old_cursor_stops_the_reader_until_a_reset_even_across_a_restart`、`test_deletion.py::test_sc20r_no_judgment_after_lost_writes_until_repaired_and_an_interval_passed`。

### 3.10 projection 自己的資料庫遺失或還原

| 問題 | 回答 |
|---|---|
| 做什麼、為什麼 | 你的資料庫被重建或從備份還原後，可能遺失平台已經接受的寫入。繼續用同一個 Build，會用重複的 `fact_version` 或漏掉的切換造成錯誤。所以每次啟動都先比對 |
| 什麼時候做 | **每次啟動、送任何回報之前**：`GET /report/v1/builds`，和自己的資料庫比對 |
| 平台怎麼回 | 每個 Build 的 `state`、`switch_seq`、`fact_version`（§3.7） |
| 失敗怎麼辦 | 判斷規則如下 |
| 要自己持久化什麼 | 每次切換**送出前**先記下；分配過的最大 `fact_version`（也就是 view 的 `watermark`） |
| 做錯會怎樣 | 繼續用遺失過寫入的 Build：新事實的版本不高於平台持有的，被當成舊的忽略，readiness 回不來、刪除判定不了 |

**資料庫遺失了寫入，當平台列出：** 一個資料庫沒有的 Build；一個比資料庫記錄的都高的切換；或某個 Build 的 `fact_version` 比資料庫分配過的都高。

- **被要求 serve 的那個 Build**（你的部署設定指定的 `build_id`）不再繼續用，當：平台列它 `retired`；平台有、資料庫沒有它；資料庫遺失了它的切換或事實；或它有比資料庫記錄的都高的切換（除非它還是 `building` 的候選）。這時改開一個新 Build 重建（DR D2、B4 的 repair 重建）。
- **不論哪種情況**：新的切換與事實的編號，都要高於平台列出的每一個 `switch_seq` 與 `fact_version`；view 的 `watermark` 至少是平台列出的那個 Build 的 `fact_version`。平台有、資料庫沒有、而且沒退役的 Build（包括正在 serve 的那個），在它留在資料庫外的資料都清掉之後報 `retired`。它 serve 的文件會是 `not_ready`，直到新 Build 切換（沒有 Build 在 serve 時 `replaces` 是 `null`）。
- **資料庫還持有的 Build**：平台列它 `retired`，或有比資料庫記錄的都高的切換時，照平台的狀態。它們繼續回報：heartbeat 不一致就送 view，reader 從還原的 cursor 重讀 feed。

**重建或還原時要停機。** 不要在執行中的程序底下重建或還原資料庫，因為比對只在啟動時做。先停 projection（含查詢端），重建或還原，再啟動。還原之後，在 reader 從還原的 cursor 讀到 feed 頭、而且排隊的工作做完之前，查詢端保持停止，並請平台維運者讓刪除判定不要跑：儲存可能又有還原點之後才刪除的內容。**做法：** reference projection 用 `kp_projection_reader_caught_up` 等於 1 表示讀完；它在不該繼續的情況下以 exit code 4 結束。

來源：規格 §7.4 A projection's own database lost or restored；[#293 的使用者裁定](https://github.com/davidlinnnn/data-ingestion/issues/293#issuecomment-7309294668)；`test_reference_rebuild.py::test_a_recreated_database_asked_for_the_build_the_platform_holds_sends_nothing`、`::test_a_database_asked_for_a_build_the_platform_retired_sends_nothing`、`::test_a_recreated_database_rebuilds_in_a_new_build_once_the_lost_ones_are_retired`、`::test_a_restored_database_rebuilds_in_a_new_build`、`::test_content_deleted_after_the_restore_point_is_removed_once_the_reader_caught_up`。

### 3.11 讀 Canonical 內容與產物

| 問題 | 回答 |
|---|---|
| 做什麼、為什麼 | 拿到文件某一版的內容（JSON 內容物件）與它列出的產物（圖、表的檔案） |
| 什麼時候做 | 登記被接受之後、寫入之前。內容：`GET /read/v1/documents/{uid}/revisions/{canonical_revision_id}`。產物：`.../artifacts/{reference}`，`reference` 是內容物件的 manifest `artifacts` 列出的值，不透明；可以照原樣當多段路徑送，或把 `/` 編成 `%2F` 當一段送（SDK 是後者）。產物一次讀一個 |
| 平台怎麼回 | `200` 與內容，header 有 `Content-Length`、`X-Content-SHA256`（小寫十六進位）、`X-Source-Revision-Created-At`。錯誤見下表 |
| 失敗怎麼辦 | 見下表 |
| 要自己持久化什麼 | 不用另外存。revision 用精確的 ID 讀：舊版本、被取代的版本照樣讀得到，直到被清除 |
| 做錯會怎樣 | 不檢查長度與 SHA-256：把不完整或錯的內容寫進儲存 |

| 回應 | 意思 | 要做的事 |
|---|---|---|
| `200` | 內容 | 檢查長度與 `X-Content-SHA256`：短少就重讀；長度對但 SHA-256 不對，當成 `CONTENT_MISSING` |
| `404 REVISION_NOT_FOUND` | 沒有這份文件或這個 revision，或 revision 屬於別份文件 | 放棄這次寫入（§3.3），重讀文件狀態 |
| `404 ARTIFACT_NOT_FOUND` | `reference` 格式不對，或 manifest 沒列 | 放棄這個產物 |
| `410 DOCUMENT_DELETED` | 文件已刪除 | 停止讀它，和收到 `document_deleted` 一樣 |
| `410 CONTENT_NOT_RETAINED` | 這個 revision 已被清除 | 重讀文件狀態，照 `current` 走 |
| `503 CONTENT_MISSING`（`Retry-After: 3600`） | 平台的儲存遺失了這個物件，pilot 裡沒有東西會修它 | 放棄這次寫入（§3.3），這份文件沒有被 serve；等下一個 `current_revision_changed` 再讀，**不要迴圈重試** |
| `503 STORAGE_UNAVAILABLE`、`503 UNAVAILABLE` | 儲存或資料庫暫時不能回答 | 依 `Retry-After` 重試 |

**內容物件**（[Canonical 內容規格](knowledge-platform-canonical-content-spec.md)，它是內容格式的契約，做產品時要讀）：UTF-8 JSON，頂層欄位 `schema`（`"canonical-content/v1"`）、`revision`、`source_files`、`processing`、`pages`、`blocks`、`enrichments`、`limitations`、`omitted`、`artifacts`。本文只交代 handoff 用得到的：

- `blocks`：本文依閱讀順序的區塊，每個有 `ref`（區塊在這個 revision 裡的識別，例如 `#/texts/3`）、`kind`、`markdown`。整份文件的 Markdown 是所有 `markdown` 用空行（`"\n\n"`）接起來。
- `artifacts`：產物清單，每筆 `{"ref", "kind", "media_type", "sha256", "size"}`。`ref` 就是讀產物用的 `reference`；用 `sha256` 與 `size` 檢查讀到的產物（產物讀取的 header 就是這兩個值；用 SDK 時它已檢查過）。
- 產品要守的內容義務（DR E1）：由 enrichment 產生的內容要帶它的狀態與指回原圖或原表的位置；表格的狀態要到達結果（規則見 #295）；文件的已知限制要到達引用；原文與生成的內容要分得開。細節在內容規格 §3.3、§3.5。

`X-Source-Revision-Created-At` 是這份內容的 Source Revision 建立的時間，你的查詢結果要帶的「新鮮度」就是它（DR B6、E4）；文件狀態的 `current.source_revision_created_at` 是同一個值。內容物件的格式在 [Canonical 內容規格](knowledge-platform-canonical-content-spec.md)。

**SDK 做的部分：** `content()` 與 `artifact()` 回傳 `Served`：`body`（bytes）、`sha256`（`X-Content-SHA256`）、`source_revision_created_at`（`X-Source-Revision-Created-At`，字串）。SDK 替你檢查長度與 SHA-256：body 比 `Content-Length` 短就重讀（算在 `attempts` 裡，用完丟 `UNREACHABLE`）；SHA-256 不符丟 `PlatformError(503, "CONTENT_MISSING")`。`503 CONTENT_MISSING` 只送一次就丟出，不照 `Retry-After: 3600` 等。剩下的是你的事：接到 `CONTENT_MISSING` 時放棄這次寫入（§3.3），等下一個 `current_revision_changed` 再讀。

回應少了 `X-Content-SHA256` 或 `X-Source-Revision-Created-At` 時無從檢查，同樣丟 `CONTENT_MISSING`（`message` 是 `headers missing`）。回應帶 `Content-Encoding`（中間的 proxy 壓縮過）時 `Content-Length` 不是解開後的長度，SDK 不比長度，只比 SHA-256。

SHA-256 不符或缺 header 的 `CONTENT_MISSING` 是 SDK 自己丟的：HTTP 的回應是 `200`，`message` 是 `SHA-256 differs` 或 `headers missing`。平台把這次讀取算成 `served`，它的遺失資料指標看不到，所以找平台維運者時帶上 `trace_id`。

來源：規格 §5.9；`tests/test_projection_sdk.py::test_content_missing_is_raised_after_one_request_and_other_503s_are_still_repeated`、`::test_a_short_content_is_read_again_and_a_wrong_sha256_is_content_missing`；兩個範例的 `CONTENT_MISSING`：`tests/admission/test_minimal_projection.py::test_content_storage_lost_abandons_the_write_without_waiting_out_retry_after`、`tests/admission/test_reference_projection.py::test_content_storage_lost_is_reported_failed_and_not_read_again_until_an_event`、`tests/admission/test_reference_composite.py::test_a_document_whose_content_storage_lost_is_given_up_at_once`；`test_content_read.py::test_the_content_read_returns_the_recorded_bytes_with_sha256_size_and_time`、`::test_a_deleted_document_is_refused_and_a_purged_one_is_no_longer_retained`、`::test_a_recorded_object_storage_says_is_absent_is_503_content_missing_and_counted`、`::test_storage_that_cannot_answer_is_503_storage_unavailable_and_not_counted_as_missing`、`::test_the_sdk_reads_both_through_the_real_routes`。

### 3.12 查詢時的授權

| 問題 | 回答 |
|---|---|
| 做什麼、為什麼 | 平台不在查詢時替你過濾。查詢端自己問 authz API「這個使用者能讀哪些 Resource」，只在那些 Resource 裡找 |
| 什麼時候做 | 每一次查詢。`POST /authz/v1/list_resources`，讀完所有頁 |
| 平台怎麼回 | `200 {"decision_id", "resource_ids", "next_cursor"}`；`next_cursor` 不在就是最後一頁，空頁不代表結束。`503`：無法判定 |
| 失敗怎麼辦 | `200` 以外（含 `503`、連線錯誤、逾時）一律不給內容。可以從第一頁重來一次 |
| 要自己持久化什麼 | 不要快取判定結果跨使用者使用。記下每次的 `decision_id` 與 `trace_id` |
| 做錯會怎樣 | 只讀第一頁：漏掉使用者能讀的內容。出錯時照樣給內容：洩漏 |

單一文件（搜尋命中、引用的段落）與 Wiki 頁面，改用 `POST /authz/v1/check` 對它所屬的 Resource 判定，`allow` 才給；SDK 沒有包這個呼叫。完整規則（`actor`、逾時、記錄、快取）在[授權指南 §5](knowledge-platform-authorization-guide.md#5-讀取端接入指南)，本文不重寫。SDK 的 `readable()` 照那裡的規則實作（§7）。

### 3.13 attempt 回報

| 問題 | 回答 |
|---|---|
| 做什麼、為什麼 | 回報一份文件在這個 Build 的處理進度與結果。平台用它顯示 `processing_failed`、`skipped`、`progress_stalled`，讓 Source 與平台維運者知道誰要處理。它不影響 readiness 與刪除判定 |
| 什麼時候做 | 單位是（Build、`document_uid`、`canonical_revision_id`）。`POST /report/v1/builds/{build_id}/status-reports`。每次嘗試一個 `attempt_no`（owner 持久分配、只增不減），一次嘗試內 `seq` 從 1 遞增 |
| 平台怎麼回 | `202` 是 ack（已接受）；`200` 是重送。`409 {"attempt_no", "seq"}`（沒有 `error` 欄位）：順序不對，body 是平台目前的位置。`409 BUILD_STATE`（有 `error` 欄位）：Build 已退役 |
| 失敗怎麼辦 | 連線錯誤、`5xx`：重送。`409` 位置：從平台的位置接著送 |
| 要自己持久化什麼 | 每個單位的 `attempt_no` |
| 做錯會怎樣 | 不送：這個 projection 的失敗不會顯示，平台看不出它卡住。送了 `pending` 或 `running` 卻不再更新：超過 pipeline 的期限、而且你還沒有提供那個 attempt 的 Source Revision 時，顯示 `progress_stalled` |

**body**（每個欄位都要有）：

| 欄位 | 值 |
|---|---|
| `document_uid`、`source_revision_id`、`canonical_revision_id` | 單位與它的版本 |
| `attempt_no` | 從 1 起的整數，這個單位的第幾次嘗試 |
| `attempt_id` | owner 對這次執行的命名（例如 workflow 的 run ID），平台只記下 |
| `seq` | 從 1 起的整數，同一次嘗試內遞增，可以跳號 |
| `stages_version` | owner 的 stage 清單的版本字串 |
| `stage` | 必須是 pipeline 登記的 `stages` 之一，否則 `400`。**做法：** reference projection 登記 `["write"]` |
| `state` | `pending`、`running`、`succeeded`、`failed`、`skipped` |
| `progress` | `{"done", "total", "unit"}` 或 `null` |
| `message` | 給人看的訊息 |
| `method_version` | owner 的方法版本 |
| `manifest_ref` | 字串或 `null` |
| `observed_at` | RFC 3339，帶時區 |
| `error` | `state` 是 `failed` 或 `skipped` 時是錯誤區塊，否則 `null`。錯誤區塊必填 `domain`、`reason`、`message`、`retryable`，選填 `metadata`（字串值；`metadata.cause` 為 `source` 時，`skipped` 的處理人是 Source）、`support_ref`、`occurred_at` |

body 不合格是 `400`；Build 沒回報過是 `404`。登記被拒、結果被丟掉時，回報 `failed`，理由寫 owner 自己的字，例如 `SUPERSEDED`。在 `building` 的 Build 裡的失敗不會顯示（DR C4）。

`progress_stalled` 比的是 attempt 自己的 Source Revision（[#302](https://github.com/davidlinnnn/data-ingestion/issues/302)）：

- 你已經提供那個 Source Revision 時，留在 `pending` 或 `running` 的 attempt 不產生 attention。兩個回報者交錯、或回報 `included` 之後、回報 `succeeded` 之前崩潰，留下的 `pending` 或 `running` 不必補報。
- 這只在你提供它的期間成立。那個版本不再算提供時（裝了一個不含它的 repair view、改綁），那筆 attempt 的最後回報又會算，期限照它原本的時間，所以可能馬上顯示。
- 更新的 Source Revision 還在 canonical 處理時，卡在現行版本、而你還沒提供現行版本的 attempt 仍會顯示。
- 後果：卡在已提供版本上的重寫（同一個 Source Revision 的新 Canonical Revision、修復時的重寫）不產生 attention。serving 的 Build 停止回報時會顯示 `status_unverified`；已經登記的，超過 `PENDING_MAX` 時平台會要求 `pending_expired` 的 repair（§3.3）。除此之外，要靠你自己的 metric 看到它（§9.2 的「最舊未完成寫入的年齡」）。

**做法：** 最小範例不送 attempt；reference projection 送。

來源：規格 §7.2、§7.4 Attempts；DR C4；`test_serving.py::test_a_unit_takes_the_reports_of_its_highest_attempt_in_seq_order`、`::test_a_projection_failure_shows_until_the_latest_revision_is_served`、`::test_a_silent_attempt_is_stalled_and_a_silent_build_unverified`、`::test_an_attempt_past_its_deadline_stalls_only_while_its_revision_is_not_served`、`::test_an_attempt_at_an_older_revision_stalls_until_that_revision_is_served`。

## 4. 數值總表

| 項目 | 值 | 誰定、來源 |
|---|---|---|
| feed 保留期；cursor 過期 | 90 天 | DR A4 |
| feed 一頁的事件數 `limit` | 1–1000，預設 100 | 程式 `kp_admission/api.py` `_Limit` |
| 列舉文件一頁 `limit` | 1–1000，預設 100 | 同上 |
| narrowing 的清理時限 | 10 分鐘，**暫定**（目標值，尚未量測） | ADR-0014；#56 定、#98 量 |
| 一次登記或事實回報的筆數 | 1–1000 | 規格 §7.4 Facts |
| repair view 一頁的 entry 數 | 0–1000 | 規格 §7.4 Repair views |
| `build_id` 長度 | 最多 128 字元 | 規格 §7.4 Facts |
| `document_uid`、revision ID 長度 | 最多 64 字元 | 同上 |
| `resource_id` 長度 | 最多 512 字元 | 同上 |
| `view_id` 長度 | 最多 64 字元 | 規格 §7.4 Repair views |
| `PENDING_MAX`：`pending` 到 repair 的時間 | 30 分鐘（#281 量測後保留） | 規格 §7.4 Repairs and heartbeats |
| tombstone 保留期 | 30 天 | 規格 §7.4 Facts、DR §5.3 |
| 一筆回報的重送期限（從 `issued_at`） | 24 小時，之後改送 view | 規格 §7.4 Repair views、Readiness changes |
| repair view 的期限（從 `captured_at`） | 24 小時 | 規格 §7.4 Repair views |
| `captured_at` 與平台時鐘的差距 | 1 分鐘以內 | 同上 |
| 切換的 `caught_up` gate | feed 位置之後最舊的事件等待不超過 300 秒（#281 量測後保留） | 規格 §7.4 Builds |
| heartbeat 間隔 | 小於 `update_interval_s`；**做法：** reference projection 預設 60 秒 | 規格 §7.4 Liveness |
| `update_interval_s`、`start_deadline_s` | 每個 projection 的 pipeline 各自登記，由平台維運者設定 | 規格 §7.3、§7.4 Identity |
| 被取代的 Build 的保留期 | 預設 7 天，owner 決定 | DR D2 |
| 平台資料庫的交易上限 | 60 秒；合併 view 時閒置 30 秒 | 規格 §7.4 Readiness changes |
| 一份文件的 readiness 重算 | 約 1.2 ms，**量測一次**（500 份文件的 Build，一台機器）；#99 在真實環境重量 | 同上 |
| repair view 最後一頁 | 50,000 筆 entry 約 20 秒，**量測一次**（合成資料，一台機器） | 同上 |
| 切換、退役 serving 的 Build、view 最後一頁的逾時 | 大於「文件數 × 1.2 ms」；50,000 份文件建議至少 120 秒，**本文的建議**，不是契約 | 規格 §7.4 Readiness changes；§6.3 |
| 一次寫入（登記到確認）的上限 | 遠小於 `PENDING_MAX`；**做法：** reference projection 600 秒 | 規格 §7.4 |
| SDK 的 HTTP 逾時 | `timeout` 預設 60 秒；`report_build()`、`repair_page()` 用 `long_timeout`，預設同 `timeout` | `kp_sdk/projection.py`；§6.3 |
| SDK 的嘗試次數 | 預設 5 次（重試 4 次） | 同上 |
| SDK 的重試間隔 | `Retry-After` 的秒數；沒有就 2、4、8、16 秒 | 同上；§6.2 |
| authz API 的逾時 | 建議約 1 秒（平台是 500 ms）；SDK 固定 1 秒 | 授權指南 §5 第 12 點 |
| `CONTENT_MISSING` 的 `Retry-After` | 3600 秒 | 規格 §5.9 |

## 5. 接上平台

### 5.1 取得 SDK

SDK 目前和平台在同一個 repo（`src/kp_sdk/`），沒有自己的套件與版本號，怎麼發布還沒決定（#78 的 C58）。現在的做法：從 repo 的 `dev` 分支取 `kp_sdk` 目錄，它只依賴 `httpx` 與標準函式庫，需要 Python 3.12 以上。

- `kp_sdk/projection.py`：`ProjectionClient`（本文 §7），以及內容讀取回傳的 `Served`（§3.11）。
- `kp_sdk/__init__.py`：`PlatformError`（例外），以及 Source 用的 `Client`（不在本文範圍）。
- `kp_sdk/minimal_projection.py`：最小範例（§8）。

不用 Python 的 projection 直接打 HTTP：§7 每個呼叫都列出 HTTP 的 method、路徑、body 與回應。

### 5.2 上線前要平台維運者做的登記

| 項目 | 內容 | 沒做會怎樣 |
|---|---|---|
| projection 名稱 | 例如 `retrieval`。Knowledge Profile 用這個名字開啟 projection | — |
| service 憑證 | 一個 bearer token。平台存它的 SHA-256 | — |
| 讀取身分 | 憑證登記在 `KP_AUTHZ_PEP_CREDENTIALS`，身分名稱是 projection 名稱。讀 feed、文件狀態、內容與 authz API 都靠它 | `/read/v1/`、`/authz/v1/` 回 `401` |
| 回報身分（pipeline） | 憑證登記在 `KP_PIPELINES`：`{"pipeline_id", "track", "stages", "start_deadline_s", "update_interval_s"}`，`track` 是 projection 名稱 | `/report/v1/` 回 `401` |
| Knowledge Profile | 每個要讓這個 projection 處理的 Source，profile 要列這個名稱 | 文件不會出現在列舉裡，也不算進 readiness |
| 退場 | projection 要停用時，它的每個 Build 都報 `retired` 之後，才從 `KP_PIPELINES` 移除 | 移除時還有沒退役的 Build：它一直算失聯，刪除判定一直暫停 |

`update_interval_s` 決定 heartbeat 要多密；`start_deadline_s` 決定 attempt 停在 `pending` 多久會被當成卡住（只算你還沒提供的 Source Revision，§3.13）。和維運者確認這兩個值。

來源：規格 §7.3、§7.4 Identity、Liveness；DR C1、D1。

### 5.3 建立 client

```python
from kp_sdk import PlatformError
from kp_sdk.projection import ProjectionClient

sdk = ProjectionClient(
    "https://kp.example.internal",  # 平台 api 的 origin
    credential,                      # service 憑證
    "retrieval",                     # projection 名稱，用在 cursor 回報的路徑
    attempts=5,                      # 每個呼叫最多送幾次
    timeout=60,                      # 每次 HTTP 的逾時秒數
    long_timeout=120,                # report_build、repair_page 的逾時秒數，預設同 timeout（§6.3）
)
...
await sdk.aclose()
```

`ProjectionClient` 是 async 的，背後是一個 `httpx.AsyncClient`。`transport` 與 `sleep` 參數給測試用。

### 5.4 SDK 做什麼、不做什麼

| SDK 做 | SDK 不做（owner 的事） |
|---|---|
| 組 HTTP 呼叫、編碼路徑參數、帶上憑證 | 持久化任何東西：cursor、`fact_version`、登記、待送的事實 |
| 連線錯誤、`429`、`5xx` 自己重試，`CONTENT_MISSING` 除外（§6.2） | 排程：什麼時候讀 feed、送 heartbeat、送 view |
| 把拒絕轉成 `PlatformError`，帶 `status`、`reason`、`metadata`、`trace_id` | 跑 worker、同一份文件的序列化 |
| 把 attempt 回報的 `409` 位置轉成回傳值 | 24 小時重送期限、算 digest、拍 view |
| `readable()` 讀完所有頁、照授權指南重試一次 | 判斷事件該怎麼處理 |
| 檢查內容與產物的長度與 SHA-256（§3.11） | 接到 `CONTENT_MISSING` 後放棄這次寫入，等下一個 `current_revision_changed` |

## 6. 重試與錯誤

### 6.1 協定的規則（不論用不用 SDK）

- **每個呼叫重送都安全。** 讀取沒有副作用；每個回報都是冪等的：同樣的事實重送、較舊的版本、同一狀態的 Build、重複的 view 頁、重複的 attempt 回報，都回成功、不改變結果（規格 §7.4 Readiness changes、DR C1）。所以沒收到回應時，原樣重送。
- **要重試的：** 沒有回應（連線錯誤、逾時）、`429`、`5xx`。有 `Retry-After` 就照它等；沒有就用指數退避，例如 SDK 的 2、4、8、16 秒，上限自訂。例外：`503 CONTENT_MISSING` 不要迴圈重試（§3.11）。
- **不要重試的：** `400`（body 錯了，修正它；cursor 回報的 `400` 例外，見 §3.9）、`401`、`403`（登記或憑證的問題，找平台維運者）、`404`、`409`、`410`：每個的意思見下表與 §3 各節。attempt 回報的 `409` 位置不是錯誤，從平台的位置接著送。
- **放棄的時機：** 一筆事實或登記從 `issued_at` 起 24 小時內送不成功，就不要再送，改送 repair view（§3.3、§3.4、§3.6）。讀取、Build 狀態、cursor、backfill、heartbeat 沒有放棄的期限：持續重試（下一個週期再送），並讓 metrics 告警（§9.2）。
- **逾時：** 一個呼叫逾時，平台可能已經做完。重送會再做一次重算，可能和第一次同時跑；沒有壞處，但會加重平台負擔。切換、退役 serving 的 Build、view 的最後一頁會在呼叫內重算整個 Build 的 readiness，逾時要設得比「Build 的文件數 × 1.2 ms」長（§6.3）。
- **`readable` 不同：** `200` 以外一律不給內容，最多從第一頁重來一次（授權指南 §5 第 6 點）。

| `409` 的 `reason` | 來自 | 意思 | 見 |
|---|---|---|---|
| `CURSOR_BACKWARDS` | cursor 回報 | 送的位置比平台記的舊，平台的位置在 `metadata.cursor` | §3.1 |
| `SUPERSEDED` | 登記 | 文件不能寫（版本不是目前的、已刪除、已改綁），`metadata.document_uid` | §3.3 |
| `FENCED` | 登記 | 被過期 tombstone 擋下 | §3.3、§3.4 |
| `GATE_FAILED` | Build 狀態 | 切換沒過 gate，`metadata.gate` | §3.7 |
| `BUILD_STATE` | 所有 Build 的回報 | Build 已退役，或不允許的轉換，`metadata.state` | §3.7 |
| `VIEW_DISCARDED` | repair view 的頁 | view 作廢，`metadata.reason` | §3.6 |
| （沒有 `error` 欄位） | attempt 回報 | 順序不對，body 是 `{"attempt_no", "seq"}` | §3.13 |

錯誤的格式是 AIP-193：`{"error": {"code", "status", "message", "details": [{"reason", "metadata"}]}}`。回應的 `X-Trace-Id` header 是這次呼叫的 trace id，找平台維運者時帶上。

### 6.2 SDK 的重試

| 情況 | SDK 的行為 | 測試 |
|---|---|---|
| 連線錯誤、逾時 | 等 2、4、8、16 秒後重送，最多 `attempts` 次；用完丟 `PlatformError(status=0, reason="UNREACHABLE")` | `tests/test_projection_sdk.py::test_a_retry_waits_the_retry_after_else_doubles_and_gives_up_after_the_attempts` |
| `429`、`5xx` | 有 `Retry-After` 而且是秒數就等那麼久，否則等 2、4、8、16 秒；用完丟最後一次的 `PlatformError` | 同上；`::test_a_lost_answer_or_a_5xx_is_sent_again_with_the_same_body` |
| `503 CONTENT_MISSING` | 不重試，馬上丟 `PlatformError` | `::test_content_missing_is_raised_after_one_request_and_other_503s_are_still_repeated` |
| 內容或產物的 body 比 `Content-Length` 短 | 當成連線錯誤重讀 | `::test_a_short_content_is_read_again_and_a_wrong_sha256_is_content_missing` |
| 內容或產物的 SHA-256 和 `X-Content-SHA256` 不符，或缺這兩個 header 之一 | 丟 `PlatformError(503, "CONTENT_MISSING")`，`message` 是 `SHA-256 differs` 或 `headers missing` | 同上 |
| 重送的內容 | 同一個 method、路徑與 body | `::test_a_lost_answer_or_a_5xx_is_sent_again_with_the_same_body` |
| `4xx` | 不重試，馬上丟 `PlatformError`，`reason` 與 `metadata` 取自 ErrorInfo | `::test_a_4xx_is_raised_at_once_and_readable_lists_again_once_from_the_first_page`、`::test_a_refusal_raises_its_reason_and_an_unknown_document_reads_as_none`、`::test_a_repair_view_page_is_put_under_its_view_and_a_discard_raises_its_reason` |
| 例外：`document_state` 的 `404 DOCUMENT_NOT_FOUND`、`source_profile` 的 `404 SOURCE_NOT_FOUND` | 回傳 `None` | `::test_a_refusal_raises_its_reason_and_an_unknown_document_reads_as_none`、`::test_a_source_without_a_profile_reads_as_none_and_readable_restarts_after_no_answer` |
| 例外：attempt 回報的 `409` 位置 | 回傳 `{"attempt_no", "seq"}` | `::test_an_out_of_order_attempt_report_returns_the_position_and_a_retired_build_raises` |
| `readable()` | 逾時 1 秒；`200` 以外、連線錯誤或逾時，從第一頁重來一次，再失敗就丟 `PlatformError` | `::test_a_4xx_is_raised_at_once_and_readable_lists_again_once_from_the_first_page`、`::test_a_source_without_a_profile_reads_as_none_and_readable_restarts_after_no_answer` |

`PlatformError` 的欄位：`status`（HTTP 狀態，沒收到回應是 0；SHA-256 不符時是 SDK 定的 503）、`reason`、`message`、`trace_id`、`metadata`、`items`。

### 6.3 逾時：長呼叫用 `long_timeout`

切換、退役 serving 的 Build、view 的最後一頁會在呼叫內重算整個 Build 的 readiness，需要比較長的逾時。SDK 的 `long_timeout` 用在 `report_build()` 與 `repair_page()` 的每一次呼叫，其他呼叫用 `timeout`（`readable()` 固定 1 秒）；`long_timeout` 不設時等於 `timeout`。例如 50,000 份文件的 Build：50,000 × 1.2 ms = 60 秒，已經到 `timeout` 的預設值，建議 `long_timeout` 至少設 120 秒。

來源：`tests/test_projection_sdk.py::test_the_calls_that_recompute_a_builds_readiness_are_sent_with_the_long_timeout`。

## 7. 呼叫一覽：HTTP 與 SDK

所有路徑相對於平台 api 的 origin，帶 `Authorization: Bearer <憑證>`。body 不合格（欄位缺少、多出、型別或長度不對）都是 `400`，什麼都不改。`/report/v1/builds/{build_id}/...` 的路徑在那個 Build 第一次回報狀態之前都是 `404`。路徑參數要 URL 編碼（SDK 用 `quote(..., safe="")`，`/` 也編碼）。cursor、位置、revision ID、`resource_id`、產物的 `reference` 都是不透明字串，不要解析。每個呼叫的錯誤除了列出的，還可能有 `401`（憑證沒登記）、`429`、`5xx`（§6）。

### 7.1 讀取（`/read/v1/`）

#### `feed()` — 讀 Change Feed

| | |
|---|---|
| HTTP | `GET /read/v1/feed?cursor={cursor}&limit={limit}` |
| SDK | `await sdk.feed(cursor: str \| None, limit: int = 100) -> dict` |
| 參數 | `cursor`：上次的 `next_cursor`；不帶就回傳空的 `events` 與目前的 feed 頭（新 projection 的起點）。`limit`：1–1000 |
| 回應 | `200 {"events": [{"position", "kind", "document_uid"?, "source_id", "priority", "occurred_at"}], "next_cursor"}` |
| 錯誤 | `410 CURSOR_EXPIRED`：bootstrap；`400`：cursor 格式不對。比 feed 還新的 cursor 不會報錯，回空的 `events` 與同一個 cursor（§3.9） |
| 機制 | §3.1、§3.2 |
| 重送 | 安全 |

#### `report_cursor()` — 回報 cursor

| | |
|---|---|
| HTTP | `PUT /read/v1/consumers/{projection}/cursor`，body `{"cursor"}` |
| SDK | `await sdk.report_cursor(cursor: str) -> None`（`{projection}` 用建立 client 時的名稱） |
| 回應 | `204` |
| 錯誤 | `409 CURSOR_BACKWARDS`（`metadata.cursor`，平台的位置；你繼續用自己的）；`403`：別的 projection；`400`：格式不對，或比 feed 還新（§3.9） |
| 機制 | §3.1 |
| 重送 | 安全 |

#### `document_state()` — 文件現況

| | |
|---|---|
| HTTP | `GET /read/v1/documents/{document_uid}/state?at_least={position}` |
| SDK | `await sdk.document_state(uid: str, at_least: str \| None = None) -> dict \| None` |
| 回應 | `200 {"resource_id", "current": {"source_revision_id", "canonical_revision_id", "source_revision_created_at"} \| null, "status", "copy_of": null}` |
| 錯誤 | `404 DOCUMENT_NOT_FOUND`（SDK 回傳 `None`）；`503 STATE_BEHIND`：重試（SDK 自己重試）；`400`：`at_least` 不是位置 |
| 機制 | §3.2 |
| 重送 | 安全 |

#### `sources()` — 列出 Source

| | |
|---|---|
| HTTP | `GET /read/v1/sources` |
| SDK | `await sdk.sources() -> list[str]` |
| 回應 | `200 {"source_ids": [...]}`（SDK 回傳清單） |
| 機制 | §3.2 bootstrap |
| 重送 | 安全 |

#### `source_profile()` — Source 的 Knowledge Profile

| | |
|---|---|
| HTTP | `GET /read/v1/sources/{source_id}/profile` |
| SDK | `await sdk.source_profile(source_id: str) -> dict \| None` |
| 回應 | `200 {"source_id", "projections": [...], "profile_seq"}` |
| 錯誤 | `404 SOURCE_NOT_FOUND`：這個 Source 沒有 profile（SDK 回傳 `None`） |
| 機制 | §3.2、§3.8 |
| 重送 | 安全 |

#### `source_documents()` — 列出 Source 的文件

| | |
|---|---|
| HTTP | `GET /read/v1/sources/{source_id}/documents?after={uid}&limit={limit}`；第一頁不帶 `after` |
| SDK | `await sdk.source_documents(source_id: str, after: str \| None = None, limit: int = 100) -> dict` |
| 回應 | `200 {"document_uids": [...], "next_after"}`；`next_after` 為 `null` 是最後一頁。已刪除的文件不列 |
| 機制 | §3.2 |
| 重送 | 安全 |

#### `content()` — Canonical 內容

| | |
|---|---|
| HTTP | `GET /read/v1/documents/{document_uid}/revisions/{canonical_revision_id}` |
| SDK | `await sdk.content(uid: str, canonical_revision_id: str) -> Served`（`body`、`sha256`、`source_revision_created_at`；長度與 SHA-256 已檢查） |
| 回應 | `200`，`application/json`，header `Content-Length`、`X-Content-SHA256`、`X-Source-Revision-Created-At` |
| 錯誤 | `404 REVISION_NOT_FOUND`、`410 DOCUMENT_DELETED`、`410 CONTENT_NOT_RETAINED`、`503 CONTENT_MISSING`、`503 STORAGE_UNAVAILABLE`、`503 UNAVAILABLE` |
| 機制 | §3.11 |
| 重送 | 安全；`CONTENT_MISSING` 不要迴圈重試 |

#### `artifact()` — 產物

| | |
|---|---|
| HTTP | `GET /read/v1/documents/{document_uid}/revisions/{canonical_revision_id}/artifacts/{reference}` |
| SDK | `await sdk.artifact(uid: str, canonical_revision_id: str, reference: str) -> Served`（同 `content()`） |
| 回應 | `200`，`Content-Type` 是 manifest 的 `media_type`，header 同 `content()` |
| 錯誤 | 同 `content()`，加上 `404 ARTIFACT_NOT_FOUND` |
| 機制 | §3.11 |
| 重送 | 安全 |

### 7.2 授權（`/authz/v1/`）

#### `readable()` — 使用者能讀的 Resource

| | |
|---|---|
| HTTP | `POST /authz/v1/list_resources`，body `{"subject": {"type": "user", "id"}, "action": "read", "actor"?: {"type": "client", "id"}, "cursor"?}`，逐頁讀到沒有 `next_cursor` |
| SDK | `await sdk.readable(user: str, actor: str \| None = None, headers: dict \| None = None) -> list[str]`；`headers` 帶呼叫方的 `traceparent`、`x-request-id` |
| 回應 | 每頁 `200 {"decision_id", "resource_ids", "next_cursor"?}`；SDK 回傳所有頁的 `resource_ids` |
| 錯誤 | `200` 以外都是沒有判定：不給內容 |
| 機制 | §3.12 |
| 重送 | 從第一頁重來一次 |

### 7.3 回報（`/report/v1/`）

#### `builds()` — 讀回 Build

| | |
|---|---|
| HTTP | `GET /report/v1/builds` |
| SDK | `await sdk.builds() -> dict[str, dict]`，以 `build_id` 為 key |
| 回應 | `200 {"builds": [{"build_id", "state", "switch_seq", "fact_version"}]}` |
| 機制 | §3.7、§3.10 |
| 重送 | 安全 |

#### `report_build()` — Build 的狀態

| | |
|---|---|
| HTTP | `PUT /report/v1/builds/{build_id}`，body `{"state", "switch_seq"?, "replaces"?, "feed_position"?, "approval_ref"?, "evidence_ref"?}`；`serving` 必須帶 `switch_seq` 與 `feed_position` |
| SDK | `await sdk.report_build(build_id: str, report: dict) -> dict` |
| 回應 | `200 {"state", "repair_requested"}` |
| 錯誤 | `409 GATE_FAILED`（`metadata.gate`）、`409 BUILD_STATE`（`metadata.state`）、`400` |
| 機制 | §3.7 |
| 重送 | 安全；切換與退役 serving 的 Build 要長逾時，SDK 用 `long_timeout`（§6.3） |

#### `register()` — 登記

| | |
|---|---|
| HTTP | `POST /report/v1/builds/{build_id}/registrations`，body `{"facts": [{"document_uid", "resource_id", "source_revision_id", "canonical_revision_id", "fact_version", "issued_at"}]}`，1–1000 筆 |
| SDK | `await sdk.register(build_id: str, facts: list[dict]) -> dict` |
| 回應 | `200 {"repair_requested"}` |
| 錯誤 | `409 SUPERSEDED`（`metadata.document_uid`）、`409 FENCED`（`metadata.document_uid`）、`409 BUILD_STATE`、`404`、`400` |
| 機制 | §3.3 |
| 重送 | 安全；重送後收到 `SUPERSEDED`，當成放棄的寫入處理 |

#### `report_facts()` — 回報事實

| | |
|---|---|
| HTTP | `POST /report/v1/builds/{build_id}/facts`，body `{"facts": [{...同登記, "state": "included" \| "removed"}]}`，1–1000 筆 |
| SDK | `await sdk.report_facts(build_id: str, facts: list[dict]) -> dict` |
| 回應 | `200 {"fenced": [{"document_uid", "resource_id"}], "repair_requested"}` |
| 錯誤 | `409 BUILD_STATE`、`404`、`400` |
| 機制 | §3.4 |
| 重送 | 安全；`fenced` 裡的不要再送；24 小時後改送 view |

#### `heartbeat()` — heartbeat

| | |
|---|---|
| HTTP | `POST /report/v1/builds/{build_id}/heartbeats`，body `{"count", "digest"}` |
| SDK | `await sdk.heartbeat(build_id: str, count: int, digest: str) -> dict` |
| 回應 | `200 {"repair_requested"}` |
| 錯誤 | `409 BUILD_STATE`、`404`、`400` |
| 機制 | §3.5 |
| 重送 | 安全 |

#### `repair_page()` — repair view 的一頁

| | |
|---|---|
| HTTP | `PUT /report/v1/builds/{build_id}/repair-views/{view_id}/pages/{page}`，body `{"captured_at", "watermark", "pages", "entries": [{"document_uid", "resource_id", "state", "source_revision_id", "canonical_revision_id", "fact_version"}]}` |
| SDK | `await sdk.repair_page(build_id: str, view_id: str, page: int, body: dict) -> dict` |
| 回應 | `200 {"view": "incomplete" \| "installed", "repair_requested"}` |
| 錯誤 | `409 VIEW_DISCARDED`（`metadata.reason`）、`409 BUILD_STATE`、`404`、`400` |
| 機制 | §3.6 |
| 重送 | 安全；最後一頁要長逾時，SDK 用 `long_timeout`（§6.3） |

#### `report_attempt()` — attempt 回報

| | |
|---|---|
| HTTP | `POST /report/v1/builds/{build_id}/status-reports`，body 的欄位表在 §3.13 |
| SDK | `await sdk.report_attempt(build_id: str, report: dict) -> dict \| None`：接受或重送回傳 `None`，順序不對回傳平台的位置 |
| 回應 | `202` 接受、`200` 重送、`409 {"attempt_no", "seq"}` |
| 錯誤 | `409 BUILD_STATE`、`404`、`400`（含沒登記的 `stage`） |
| 機制 | §3.13 |
| 重送 | 安全 |

#### `report_backfill()` — backfill 完成

| | |
|---|---|
| HTTP | `PUT /report/v1/sources/{source_id}/backfill`，body `{"profile_seq"}` |
| SDK | `await sdk.report_backfill(source_id: str, profile_seq: str) -> None` |
| 回應 | `204` |
| 錯誤 | `404`：Source 沒有 profile；`400`：`profile_seq` 比 Source 的新 |
| 機制 | §3.8 |
| 重送 | 安全 |

### 7.4 其他

#### `aclose()` — 關閉 client

| | |
|---|---|
| HTTP | 無 |
| SDK | `await sdk.aclose()`：關閉底下的連線池 |

`tests/test_projection_owner_guide.py` 比對本節列出的呼叫與 `ProjectionClient` 實際的公開呼叫，少列或多列都會失敗。

## 8. 範例

### 8.1 最小的 projection

[`src/kp_sdk/minimal_projection.py`](../../src/kp_sdk/minimal_projection.py) 是一個檔案讀得完的 projection：一個 Build、一個程序、SQLite 檔案當儲存與狀態。它做的事：

| 步驟 | 方法 | 機制 |
|---|---|---|
| 啟動：讀回 Build、和資料庫比對、補送待送的事實、放棄未完成的登記 | `start()` | §3.10、§3.4、§3.3 |
| 第一次：記下 feed 頭、列舉文件並 reconcile、送 view、切換 | `bootstrap()`、`switch()` | §3.2、§3.6、§3.7 |
| 讀一頁 feed，逐一 reconcile，存下並回報 cursor | `step()` | §3.1 |
| 一份文件：讀現況與 profile、移除不該有的、登記、讀內容（`CONTENT_MISSING` 時放棄這次寫入，等下一個 `current_revision_changed`）、寫入、確認 | `reconcile()` | §3.2、§3.3、§3.4、§3.11 |
| Source 的 profile 變了 | `reconcile_source()` | §3.2、§3.8 |
| heartbeat，要求 repair 就送 view | `heartbeat()`、`send_view()` | §3.5、§3.6 |

它要存的狀態在 SQLite 的四張表：`meta`（cursor、分配過的最大 `fact_version`、送出的切換）、`entry`（儲存的項目、各自的 Source 與最後回報的版本）、`registration`（未完成的登記）、`outbox`（還沒被平台接受的事實）。分配版本與記下它的用途在同一個 SQLite 交易裡。

它刻意省略的，正式的 projection 要補上：narrowing 優先處理（它按 feed 順序）、多個 worker 與多個 Build、attempt 回報、24 小時重送期限、平台遺失寫入後的恢復順序（§3.9）、Build 的保留與退役、cursor 倒回（它在 cursor 回報 `400` 時結束）、§3.10 的完整比對（它只比對自己那個 Build 的 `fact_version` 與 `switch_seq`）、bootstrap 期間的 heartbeat（Source 多時，bootstrap 可能比 `update_interval_s` 長）。它啟動時把自己設定的 Build 切成 `serving`；那個 Build 若是 `retained`，這就是 rollback。內容的長度與 SHA-256 由 SDK 檢查（§3.11）。

它在 CI 裡對真的 `api`（真的 admission 資料庫、真的內容讀取）跑：`tests/admission/test_minimal_projection.py` 驗證一份文件從被接受到 `ready`（經 bootstrap，以及經 feed 事件）、刪除後從儲存消失並判定刪除完成；重啟後從資料庫接著讀；儲存靜默掉了一筆時，heartbeat 不一致、送 view 後修回；profile 沒開這個 projection 的 Source 的文件不會被寫入。

### 8.2 reference projection：較完整的對照

reference projection（`src/kp_reference_projection/`）是驗證整套機制做得通的 toy example。TEST 環境有它，PROD 沒有。它的寫法可以參考，但它的資料表、環境變數、exit code 都是它自己的做法，**不是義務**。

| 機制 | reference projection 的位置 |
|---|---|
| 讀 feed、cursor、bootstrap、cursor 倒回（§3.1、§3.2、§3.9） | `projection.py` `Projection.read_once`、`enqueue`、`start` |
| 每份文件的 reconcile、序列化、narrowing 優先（§3.2） | `Projection.work_once`、`reconcile_doc`；工作表在 `schema.sql` |
| 登記、寫入、確認、放棄（§3.3、§3.4） | `Projection.reconcile_doc` |
| heartbeat、repair view（§3.5、§3.6） | `Projection.heartbeat`、`repair` |
| Build：新 Build、切換、保留、退役、rollback（§3.7） | `Projection.start`、`retire_expired` |
| backfill（§3.8） | `Projection.report_backfills` |
| attempt 回報（§3.13） | `Projection.reconcile_doc` 裡的 attempt 物件 |
| 平台遺失寫入、自己的資料庫遺失（§3.9、§3.10） | `Projection.start`、`heartbeat` |
| 查詢端與授權（§3.12） | `query.py` |
| 程序、設定、metrics | `cli.py` |

## 9. 上線與維運（owner 這一側）

### 9.1 上線前

- 平台維運者完成 §5.2 的登記，和你確認 `update_interval_s` 與 `start_deadline_s`。
- 在 TEST 環境驗過這些情境（每個都對照 TEST 環境的 reference projection 的結果）：
  - 一份文件從接受到 `ready`；更新時是 `ready_stale`、寫完回到 `ready`。
  - 刪除：在清理時限內從查詢結果消失，平台判定刪除完成。
  - 改綁：舊 Resource 查不到、新 Resource 查得到。
  - 程序在寫入途中被殺掉，重啟後 readiness 回來、heartbeat 不要求 repair。
  - 手動弄壞儲存的一筆，heartbeat 要求 repair、view 修回。
  - 新 Build 從頭讀、切換、rollback。
  - 平台回 `503` 一段時間後恢復。

### 9.2 建議的 metrics 與 log

公司的告警只能用 metrics，不能從 log 計數。以下是建議，名稱自己定：

| 訊號 | 型別 | 代表什麼 | 建議告警 |
|---|---|---|---|
| feed 落後時間（最舊未處理事件的年齡） | gauge | reader 跟不上 | 接近 300 秒時，切換的 `caught_up` gate 會擋 |
| narrowing 事件的處理時間 | histogram | 刪除、改綁的清理速度 | 接近 10 分鐘的清理時限 |
| 待處理的工作數 | gauge | backlog | 持續上升 |
| 寫入時間（登記到確認） | histogram | 是否接近 `PENDING_MAX` | 接近 30 分鐘 |
| 最舊未完成寫入的年齡（還沒回報 `succeeded` 的 attempt） | gauge | 卡住的寫入；卡在已提供版本上的重寫，平台不顯示 `progress_stalled`（§3.13） | 接近 `start_deadline_s` 或 `update_interval_s` |
| 回報失敗次數，依呼叫與 `reason` | counter | `SUPERSEDED` 多是正常的；`BUILD_STATE`、`401`、`5xx` 不是 | `BUILD_STATE`、`401`、`403` 出現就告警 |
| 最後一次成功 heartbeat 的時間，依 Build | gauge | 存活 | 超過 `update_interval_s` 的一半 |
| repair 要求的年齡，依 Build | gauge | 要求一直沒被 view 回應 | 超過數分鐘 |
| reader 停止（等 cursor 倒回） | gauge 0/1 | 平台還原後需要人處理 | 等於 1 |

**做法：** reference projection 的對應 metrics：`kp_projection_backlog`、`kp_projection_write_seconds`、`kp_projection_removal_seconds`、`kp_projection_repair_request_age_seconds`、`kp_projection_repair_view_seconds`、`kp_projection_reader_caught_up`、`kp_projection_reader_halted`、`kp_projection_failures_total`。

log 每行建議帶：`projection`、`build_id`、`document_uid`、`resource_id`、`fact_version`、呼叫名稱、HTTP 狀態、`reason`、`trace_id`（平台回應的 `X-Trace-Id`）。不要寫內容。

平台那一側也看得到你：`kp_serving_builds_without_liveness`（失聯的 Build 數）、`kp_serving_repairs_requested_total`（依 `reason`）、`kp_serving_facts_total`（依 `result`）、`kp_serving_late_landings_total`（刪除後才到的 `included`）。和平台維運者約好怎麼看。

### 9.3 常見現象與處理

| 現象 | 可能原因 | 處理 |
|---|---|---|
| readiness 一直 `not_ready` | 沒有 `serving` 的 Build；或 `included` 沒送到；或 Source 的 profile 是後來加的、backfill 沒回報 | `GET /report/v1/builds` 看 Build 狀態；看待送事實有沒有積著；回報 backfill |
| readiness 一直 `ready_stale` | 新版本登記了但沒確認 | 看那份文件的 reconcile 是否失敗或卡住 |
| heartbeat 每次都要求 repair（`heartbeat_mismatch`） | digest 算法錯；或算的時候有回報在途中；或 view 一直裝不上 | 對照 §3.5 的算法；確認 view 有送完 |
| `pending_expired` | 寫入超過 30 分鐘，或登記後當機沒處理 | 縮短寫入；啟動時處理未完成的登記 |
| 切換回 `GATE_FAILED` | 見 §3.7 的 gate 表 | 照 gate 等待後重送 |
| `410 CURSOR_EXPIRED` | 停機超過 90 天 | bootstrap |
| feed 或 cursor 回報 `400` | 平台資料庫還原，cursor 比 feed 新 | 停止讀，找平台維運者要倒回的位置 |
| 一直收到 `503` | 平台或它的儲存暫時不可用；pilot 的 `CONTENT_MISSING` 不會自己好 | 依 `Retry-After` 重試；`CONTENT_MISSING` 放棄這次寫入，等下一個 `current_revision_changed` |
| `409 BUILD_STATE` | Build 已退役 | 確認設定的 `build_id`；開新 Build |
| `401` | 憑證沒登記，或登記錯了清單 | 找平台維運者（§5.2） |

### 9.4 找平台維運者時

帶上：projection 名稱、`build_id`、出錯的呼叫與時間、HTTP 狀態與 `reason`、`trace_id`（回應的 `X-Trace-Id`）、相關的 `document_uid`。

## 10. 常見問題

**heartbeat 怎麼做？** 每個沒退役的 Build，間隔小於登記的 `update_interval_s`，送 `count` 與 `digest`：儲存項目加上未完成的登記，每項的 `document_uid`、`resource_id`、`canonical_revision_id` 用 `0x1F` 接起來取 SHA-256，全部 XOR。算的時候不能有回報在途中。回應的 `repair_requested` 不是 `null` 就送 repair view。見 §3.5。

**有沒有 ack？** 有。每個回報的成功回應就是平台已經記下的確認：登記的 `200` 表示平台持有 `pending`、可以寫入；事實的 `200` 表示 `fenced` 以外都已處理；Build 狀態與 heartbeat 的 `200`；cursor 與 backfill 的 `204`；view 最後一頁的 `installed`；attempt 的 `202`（`200` 是重送）。沒收到回應就當成沒有 ack，原樣重送。見 §3 各節的「平台怎麼回」與 §6.1。

**怎麼 retry？** 連線錯誤、逾時、`429`、`5xx` 原樣重送，照 `Retry-After` 等；`503 CONTENT_MISSING` 除外。`4xx` 不重試，照意思處理。一筆事實從 `issued_at` 起 24 小時內送不成功就放棄，改送 repair view。SDK 自己重試，預設 5 次。見 §6。

**當機重啟後從哪裡接？** 從自己存的 cursor 讀 feed。啟動時先 `GET /report/v1/builds` 和資料庫比對；把還沒被接受的事實重送；未完成的登記要不做完、要不當放棄的寫入回報。見 §3.1、§3.3、§3.10。

**同一個事件收到兩次怎麼辦？** 照常處理。reconcile 讀的是文件現況，儲存已經是那個版本就什麼都不做；回報重送也安全。見 §3.2、§6.1。

**事件的順序能不能依賴？** 不能。同一份文件的事件可能亂序。每個事件只代表「去讀現況」，用事件的 `position` 當 `at_least` 讀文件狀態。見 §3.1、§3.2。

**可不可以多個 process 同時讀？** feed 只能有一個 reader：平台替每個 projection 只存一個 cursor。reader 把每個事件交給每個沒退役的 Build。處理可以分給多個 worker，但同一份文件同一時間只能有一個 reconcile；算 heartbeat 時那個 Build 不能有回報在途中，拍 view 要從一致的快照取。見 §3.1、§3.2、§3.5、§3.6（DR A7、A9）。

**平台會不會在查詢時幫我過濾刪除的文件？** 不會。刪除與改綁要你在清理時限（10 分鐘）內從儲存移除；權限要你在查詢時呼叫 `readable`。見 §3.1、§3.12。

**新 Build 什麼時候可以切換？** 讀完所有文件、追上 feed（最舊未讀事件不超過 300 秒）、送完 repair view 之後。平台會再檢查四個 gate。見 §3.7。

## 11. 已知缺口與交接

寫本文時發現、不在本票修的缺口：

| 缺口 | 去處 |
|---|---|
| SDK 沒有自己的發布單位與版本號 | #78 C58 |
| feed、cursor、文件狀態、Source 列舉這幾個讀取，規格沒有條文，只有 DR §3 的示意路徑與程式；本文 §7.1 依程式與測試寫 | 本文即為這幾個讀取的契約 |
| 跨多次切換的遺失寫入恢復 | #294 |

## 12. 合成產物、mini-batch 與義務檢查表

由 [#296](https://github.com/davidlinnnn/data-ingestion/issues/296) 寫入。
