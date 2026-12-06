# Knowledge Platform projection owner 指南：handoff 機制與 consumer SDK

**狀態：** 2026-12-01 起是讀取端（projection）與平台之間 handoff 的現行契約（[#301](https://github.com/davidlinnnn/data-ingestion/issues/301)），決策改變時更新本文。本文只寫現在的結果；決策的經過與理由在 [canonical consumption 設計紀錄](knowledge-platform-canonical-consumption.md)（下稱 DR）與 [admission 規格](knowledge-platform-admission-spec.md)（下稱規格）。兩者和本文不一致時，以規格為準，並回報為本文的錯誤。

**2026-12-03（[ADR-0017](../adr/0017-source-visible-status-states-confirmed-facts.md)，尚未實作）：** Source 看到的狀態重新定義了，本文有三處會跟著改，各處有同一天的註記：backfill 的回報不再影響 readiness（§3.8）；你不處理某份文件時必須回報 `skipped`，否則 Source 的 request 不會結束；`attention` 拿掉，本文提到的 `processing_failed`、`skipped`、`progress_stalled`、`status_unverified` 改成 request 上的錯誤或只給平台看。另外有四件事要先知道（規格 §5.5、§7.2）：(1) 你的 owner 會處理的失敗回報 `failed`，你決定不寫這份文件才回報 `skipped`；(2) `skipped` 屬於一個 Build 與一個 Canonical Revision，換了其中一個要照常再回報；(3) 你回報的 `stage` 名稱、`progress`，以及錯誤的 `domain`、`reason`，Source 之後看得到，不要放別份文件的資訊；(4) projection 登記好、有 serving 的 Build 之後，才請 Source 把它加進 Knowledge Profile，否則那些 Source 的 request 都不會結束。你要呼叫的路由與 SDK 都不變。改寫是 #335。

**2026-12-06（[ADR-0018](../adr/0018-platform-holds-handoff-state-thin-projection-side.md)，已設計並模擬（#406），尚未寫進規格與實作（#408））：** handoff 重新裁決了（[#325](https://github.com/davidlinnnn/data-ingestion/issues/325)）：平台替每個 projection 記住每份文件最後確認到哪個版本，沒確認的會再交給你一次，你回報的狀態就是確認。projection 這一側要變薄。projection 之後不再讀 Change Feed、也不保存讀取位置，改成向平台要還欠著的文件（F3）；寫入自己的儲存之前先向平台確認一次的步驟留著（F1）。之後還會約束 owner 的幾件事（全文見 ADR-0018）：已刪除的文件不能被晚到的發布寫回去，平台看不到違反（F2）；寫入前的確認也涵蓋移除，得到許可後要在寫入時限內寫完，否則放棄（F1）；自己的 projection 的還原與「全部重做一次」由團隊自己宣告，形式是呼叫平台的 API（F7、F7a）；projection 的退場由平台維運宣告，前提是團隊已經銷毀它的儲存（F4）。會被取代的章節各有同一天的註記：§3.1、§3.2、§3.3、§3.5 到 §3.10，以及 §12.1、§12.2。下列規則散在其他章節（§3.4、§4、§10、§12.2、§12.3），同樣會被取代，以這一段為準，不逐處註記：一筆回報 24 小時送不成功就改送 repair view；`PENDING_MAX` 與被取代的 Build 的保留期；feed 只能有一個 reader；「平台不重送事件」；單獨重試用完次數之後停止、等新事件才重新開始（平台會一再交付）；heartbeat、repair view、Build、backfill 回報、查 Knowledge Profile 與遺失寫入後恢復順序的各條義務；上一段第 (2)、(4) 點裡的 Build。還沒開始寫的團隊，對著「定出 projection SDK 的 owner 介面」（[#407](https://github.com/davidlinnnn/data-ingestion/issues/407)）定出的介面與在記憶體裡運作的假平台寫；以下各節約束的是已經照現行協定運作的 projection。新協定已經設計並模擬過（#406），還沒寫進規格，也沒有實作；在它寫進規格（[#408](https://github.com/davidlinnnn/data-ingestion/issues/408)）之前，本文仍是平台現在的行為。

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
| 一頁由多份文件做成（Wiki）、依 Resource 湊批 | §12.1、§12.2 |
| 做完之後逐條對照的義務檢查表 | §12.3 |

**本文怎麼標來源。** 每一條陳述附來源：規格或 DR 的條文，以及驗過它的測試（`檔案::測試名`，都在 repo 的 `tests/` 下）。只是 reference projection 的做法、規格沒有要求的，標成**做法**。

**不在本文：** 平台的部署與維運（[#78](https://github.com/davidlinnnn/data-ingestion/issues/78)）、TypeScript SDK。合成產物、mini-batch 與義務檢查表在 §12（[#296](https://github.com/davidlinnnn/data-ingestion/issues/296)）。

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

**2026-12-06（[ADR-0018](../adr/0018-platform-holds-handoff-state-thin-projection-side.md)，尚未設計與實作）：** 同一個 projection 可以開多個 worker 同時向平台拉文件，同一份文件同一時間只交給其中一個，由平台保證。「一個 reader」的限制會被取代。本節的讀 feed 與回報 cursor 也會被取代：projection 之後不再讀 Change Feed、不保存也不回報讀取位置，改成向平台要還欠著的文件（ADR-0018 的 F3，已設計並模擬，尚未寫進規格與實作）。新協定寫進規格之前，本節仍是平台現在的行為，照本節做。

| 問題 | 回答 |
|---|---|
| 做什麼、為什麼 | 從 feed 得知哪些文件變了。平台替每個 projection 只存**一個** cursor，用它算這個 projection 落後多少；你自己存的 cursor 讓你當機重啟後從原處接著讀 |
| 什麼時候做 | 持續讀。`GET /read/v1/feed?cursor=C&limit=N`（N 為 1–1000，預設 100）。不帶 cursor 時回傳空的 `events`，`next_cursor` 就是目前的 feed 頭（新 projection 的起點，之後當 cursor 用）。處理完一頁、結果都持久化之後，`PUT /read/v1/consumers/{projection}/cursor` 回報 `next_cursor`。每讀一次就回報一次，讀到空頁也回報（§3.9 說明為什麼） |
| 平台怎麼回 | feed：`200 {"events", "next_cursor"}`。每個事件有 `position`、`kind`、`document_uid`（`source_profile_changed` 沒有）、`source_id`、`priority`、`occurred_at`。cursor：`204` 是 ack，平台已記下位置。`409 CURSOR_BACKWARDS`：送的位置比平台記的舊（例如你從還原的資料庫重讀），平台保留它自己的位置（`metadata.cursor`）。**你繼續從自己的 cursor 讀，不要改用平台的位置**，否則會跳過要重讀的事件。`403`：回報了別的 projection 的 cursor。`400`：格式不對，或比 feed 還新（平台的資料庫還原了，§3.9） |
| 失敗怎麼辦 | 讀不到（連線錯誤、`5xx`）就重試，下次從自己存的 cursor 重讀。`410 CURSOR_EXPIRED`：cursor 超過 feed 的保留期（90 天），做一次 bootstrap（§3.2）。cursor 回報的連線錯誤、`5xx` 只是重送；`400` 則停止讀 feed（§3.9） |
| 要自己持久化什麼 | 自己讀到的 cursor。只有在這一頁每個事件的結果都已持久化（寫進儲存，或交給會自己重試的持久執行）之後，才把 cursor 往前存 |
| 做錯會怎樣 | cursor 先存、事件沒做完就當機：那些事件永遠不會再被讀到，文件停在舊版本，刪除的內容留在索引裡。cursor 不回報：平台的落後指標一直上升 |

**一個 projection 一個 reader。** 平台只有一個 cursor，所以 feed 由一個 reader 讀。同時有幾個沒退役的 Build（`serving`、`retained`、`building` 的候選）時，reader 把每個事件交給**每一個**沒退役的 Build 各自 reconcile；cursor 要等每個 Build 都處理完那一頁才往前。新 Build 的起點是 reader 當下的位置：從那裡開始，事件也交給新 Build，同時新 Build 列舉所有文件（§3.2 bootstrap）。切換時的 `feed_position` 就是 reader 已經讀到並處理完的位置（DR A7、D2；**做法：** reference projection 的 `Projection.enqueue`）。

**位置不是事件的識別。** 平台的資料庫還原後，同一個位置可能指向另一個事件。不要用位置來去重。

**事件種類。** `current_revision_changed`（文件的目前版本變了，可能變成沒有可用版本）、`document_deleted`、`inclusion_changed`（改綁）、`source_profile_changed`（只帶 `source_id`）。不認得的種類：有 `document_uid` 的照樣 reconcile，沒有的記 log 後跳過（DR A2，2026-11-22 修訂）。

**優先序。** `priority` 是 `narrowing`（刪除、改綁出原 Resource）、`normal`（一般更新）、`background`（方法重算、profile 變更）。narrowing 先處理，background 不能擋住另外兩種（DR §3、A3）。narrowing 的清理時限是 10 分鐘：被刪除或改綁出去的內容，要在這段時間內從查詢結果消失（[ADR-0014](../adr/0014-removal-by-projection-cleanup.md)，目標值，尚未量測）。**做法：** reference projection 有專門處理 narrowing 的 worker（`KP_PROJECTION_NARROWING_WORKERS`）；最小範例按 feed 順序逐一處理，不分優先序，只適合事件量小的時候。

**順序不可依賴。** 同一份文件的事件可能亂序到達。每個事件的意思都是「去讀這份文件現在的狀態」，處理方式是 level-triggered（DR A3）。

來源：DR A2–A5、§3；不帶 cursor 時的 `next_cursor` 是 feed 頭：`kp_admission/api.py` 的 feed 路由（`feed.head`），沒有測試斷言它等於 feed 頭（**未驗證**）；`test_feed_api.py::test_a_feed_page_carries_identities_only_and_each_read_is_counted`、`::test_a_cursor_report_that_steps_back_gets_409_with_the_platform_position`、`::test_a_projection_paused_beyond_retention_is_consistent_again_after_bootstrap`。

### 3.2 從事件到一次 reconcile；bootstrap

**2026-12-06（[ADR-0018](../adr/0018-platform-holds-handoff-state-thin-projection-side.md)，尚未設計與實作）：** 文件該不該出現在你的產品裡，改由平台判斷：平台只把這個 projection 該有的文件交給你，Source 不再要這個 projection 時交付移除，你不必自己查 Knowledge Profile。本節的事件與 bootstrap 也會被取代：projection 不再讀 Change Feed（ADR-0018 的 F3），沒有 cursor 會過期；#406 的模擬裡 bootstrap 與逐 Source 的掃描不再有用途（模擬的結果，不是使用者的裁決）。新協定寫進規格之前，本節仍是平台現在的行為，照本節做。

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

**啟動流程。** 上面各節的步驟，在一個 Build 第一次啟動時照這個順序做（單一 Build；多個 Build 見 §3.7）：

1. `GET /report/v1/builds`，和自己的資料庫比對（§3.10）。每次啟動都先做。重啟時，平台沒列出這個 Build 就先做第 2 步（第一次的 `building` 沒送到；平台遺失寫入時照 §3.9），再做第 3 步，然後看還差什麼：還沒存 cursor（bootstrap 沒做完）就從第 4 步起；有 cursor、但平台列的這個 Build 不是 `serving`（切換沒送到，或當機在第 5 步之後）就做第 6–8 步；都不是，就是一般重啟：補送已存、還沒回報的 backfill（第 8 步），然後從存下的 cursor 讀 feed。
2. 平台沒列出這個 Build：報 `building`（`PUT /report/v1/builds/{build_id}` `{"state": "building"}`，§3.7）。**在這之前，這個 Build 的登記、事實、heartbeat、view、attempt 回報都回 `404`。** Build 從這時起存在，heartbeat 也從這時起要在 `update_interval_s` 內送（§3.5），bootstrap 期間也一樣。
3. 補送還沒被平台接受的事實（§3.4），處理當機留下的未完成登記（§3.3）。
4. 還沒有存過 cursor：bootstrap。`GET /read/v1/feed` 不帶 cursor，回應的 `next_cursor` 就是 feed 頭，先記在記憶體。
5. 列舉每個開了這個 projection 的 Source 的文件並逐一 reconcile，再 reconcile 儲存裡有、列舉沒列出的（上段）。全部做完才把第 4 步的 feed 頭存成你的 cursor：中途當機時，重啟會因為沒有 cursor 而重做整個 bootstrap。
6. 送一份 repair view（§3.6）。
7. 切換：報 `serving`，`feed_position` 是你存的 cursor，`replaces` 是目前 serving 的 Build（沒有就 `null`），`switch_seq` 先存再送（§3.7）。bootstrap 花太久、`feed_position` 之後的事件已經等了 300 秒以上，平台回 `GATE_FAILED` `caught_up`：先讀 feed 讀到空頁，再用新的 cursor 重送。`caught_up`、`coverage`、`removed_documents` 擋下的切換平台沒有記下，重送可以沿用同一個 `switch_seq`。`replaces` 擋下時，另一個切換已經成功，可能用掉了這個號：重讀 `GET /report/v1/builds`，取比列出的每一個都高的號（先存再送）。號不夠高的 `serving` 報告被當成遲到，回 `200` 卻不切換，所以 `serving` 報告回 `200` 時要確認回應的 `state` 是 `serving`（規格 §7.4 Builds；`kp_admission/serving.py` 只對高於上一次切換的號檢查 gate）。
8. 切換之後回報 bootstrap 讀過的 Source 的 backfill（§3.8）。這些 `(source_id, profile_seq)` 在第 5 步和 cursor 一起存下，回報之後才清掉，當機重啟時補送。然後持續讀 feed（§3.1）、送 heartbeat。

來源：DR A4；規格 §7.4 Identity（「A Build exists once the projection reported its state; its other routes are `404` before」），`kp_admission/serving.py` 各回報路徑共用的 Build 檢查；測試只涵蓋事實與 heartbeat 兩條路徑：`test_serving.py::test_reports_come_from_a_registered_projection_about_a_build_it_reported`、`test_repair.py::test_an_owner_puts_erased_builds_back_in_order`。被擋下的切換不改任何東西：`test_serving.py::test_a_switch_that_fails_a_gate_changes_nothing`。**做法：** 最小範例的 `start()`、`bootstrap()`、`switch()` 照第 1–6 步做，第 7 步不處理 `GATE_FAILED`、第 8 步提早在第 5 步裡做（§8.1）；`test_minimal_projection.py::test_a_document_goes_to_ready_and_a_deletion_removes_it`、`::test_a_restart_resumes_from_its_database_without_reading_everything_again`。

**`source_profile_changed`**：重讀這個 Source 的 profile。開了這個 projection：reconcile 它的每份文件；關了：移除它的每份文件。完成後回報 backfill（§3.8）。這是低優先的工作（DR A9）。

來源：DR A3、A4、A6、A9；`test_feed_api.py::test_document_state_answers_its_fields_404_for_an_unknown_uid_and_503_when_behind`、`test_reference_builds.py::test_a_source_that_stops_listing_the_projection_has_its_documents_removed`。

### 3.3 先登記再寫入

**2026-12-06（[ADR-0018](../adr/0018-platform-holds-handoff-state-thin-projection-side.md)，尚未設計與實作）：** 先登記再寫入保留。`PENDING_MAX` 這個全平台單一的 30 分鐘、以及超過之後整個 Build 的 repair 會被取代：每個 projection 自己登記平台等多久才把文件再交一次，處理中回報「還在做」就繼續等。新協定寫進規格之前，本節仍是平台現在的行為，照本節做。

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

**放棄時對哪個 key 回報。** 對**登記的那個 key**（Build、`document_uid`、登記的 `resource_id`）回報儲存在**那個 key** 下有什麼，不看同一份文件在別的 Resource 下的項目。例子是改綁：D 原本在 `R-old` 下 `included`，改綁到 `R-new` 後，你登記了 `(D, R-new)`，然後放棄這次寫入（例如讀內容被拒）。儲存裡 D 在 `R-new` 下什麼都沒有（`R-old` 的項目照 §2.2 已經先移除，或還沒移除，都不影響這個 key），所以對 `(D, R-new)` 報 `removed`，revision 填登記的那一版（§3.4）。`(D, R-old)` 是另一個 key，照改綁的 narrowing 移除並報它自己的 `removed`（§2.2）。來源：規格 §7.4 Facts（「what its store holds for the key」）；**做法：** 最小範例的 `_abandon(uid, resource_id)` 以登記的 `resource_id` 查儲存。改綁時的放棄**未驗證**：沒有測試。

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

**2026-12-06（[ADR-0018](../adr/0018-platform-holds-handoff-state-thin-projection-side.md)，尚未設計與實作）：** 不再做定期比對：筆數與 digest 的比對拿掉，你回報的狀態就代表儲存的內容。存活的範圍也改了：一個 projection 沒有來拉的時候，只有它還存著的文件停在 `deleting`（ADR-0017 的 `deleting`，尚未實作），它沒存過的文件照常判定。新協定寫進規格之前，本節仍是平台現在的行為，照本節做。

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

**2026-12-06（[ADR-0018](../adr/0018-platform-holds-handoff-state-thin-projection-side.md)，已設計並模擬（#406），尚未寫進規格與實作（#408））：** 平台的紀錄不再用 view 修正；repair view 不再有任何用途：#406 的模擬沒有 repair view 也通過（這是模擬的結果，不是使用者的裁決）。回報錯了（程式錯誤）的處理方式是修好程式再宣告：結果要重做時宣告「全部重做一次」，平台把該有的每份文件再交一次；確認本身不實時（例如已刪除的文件還留在儲存裡），宣告「確認作廢、全部重交」，平台連移除也再交一次（ADR-0018 的 F8；「全部重做」不會把移除再交一次）。一筆回報 24 小時送不成功就改送 view 的規則也隨之取代：沒確認的文件由平台再交。新協定寫進規格之前，本節仍是平台現在的行為，照本節做。

| 問題 | 回答 |
|---|---|
| 做什麼、為什麼 | 把一個 Build 在某一刻的完整內容送給平台，平台用它一次替換整個鏡像，讓**平台的鏡像符合你的儲存現況**。它修的是鏡像的漂移：漏送的事實、放棄送出的事實、平台遺失的寫入。它**不修你的儲存**：儲存掉了一份文件，view 裝上之後平台把那份文件記成 `removed`，它變成 `not_ready`，直到你把它寫回去（本節最後） |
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

**儲存壞了：補回是你的事。** heartbeat 不一致（`heartbeat_mismatch`）的原因可能在你這一側：儲存掉了項目、項目被改壞。view 只讓平台照實記下儲存現在的樣子（規格 §7.4 A projection's own database lost or restored：view「puts the Build's mirror back to its store」），掉的文件在平台上是 `removed`、`not_ready`，要到它下一個事件來、reconcile 把它寫回才回到 `ready`；沒有事件的文件會一直這樣。digest 是 XOR，看不出是哪一份文件。

**建議**（**未驗證**，規格沒有要求）：收到 repair 要求時（任何 `reason`，不只 `heartbeat_mismatch`：`reason` 只顯示第一個原因，掛著別的要求時儲存的漂移不會顯示成 `heartbeat_mismatch`，而 view 一裝上，不一致的訊號就消失了），送 view 之外，對儲存裡有的文件、與列舉列得出的文件（§3.2 bootstrap 的列舉，不動 cursor，不回報 backfill）各重跑一次 reconcile。

- 條件是 reconcile 判斷「已經有這一版」時看的是儲存本身，不是另外記的狀態；否則掉的項目會被當成已經有，不會寫回。
- 先送 view 還是先重跑都可以，不必等 view `installed`：寫回的文件取新的 `fact_version`，比 view 的 `watermark` 高，view 裝上時不會被蓋掉（上段的替換規則）。view 被 `VIEW_DISCARDED` 時照上表處理，不影響這一輪。
- 這是低優先的工作，和事件走同一個序列化（同一份文件同一時間一個 reconcile，§3.2），同一個 Build 同一時間只跑一輪。
- 一個要求跑一輪。例外：一輪跑完、view 也裝上之後，heartbeat 又不一致，鏡像剛照儲存換過，問題就不在儲存，而在 digest 的算法或在途的回報（§9.3）：從此只送 view 回應要求、不再跑一輪，直到儲存或程式有變動（例如重啟）。
- 成本：一輪是整個儲存與所有列舉的 reconcile。`writes_lost` 時平台要求每個 Build 送 view（§3.9），每個 Build 都會跑一輪。reference projection 與最小範例都**不做**這一步：它們只送 view，`test_minimal_projection.py::test_a_heartbeat_that_does_not_match_is_answered_by_a_repair_view` 驗證的是 view 之後掉的那份在鏡像裡是 `removed`，`test_reference_composite.py::test_a_tampered_product_is_repaired_by_the_next_heartbeat_with_a_row_per_document` 驗證的是改壞的 revision 照樣進了鏡像。

來源：DR §5.4；規格 §7.4 Repair views；`test_repair.py::test_a_complete_view_replaces_the_mirror_and_ends_the_request`、`::test_pages_out_of_order_or_repeated_install_the_same_mirror`、`::test_a_view_past_its_lifetime_is_discarded_and_a_fresh_one_asked`、`::test_a_view_the_expiry_fence_stops_is_discarded_whole`、`::test_a_key_stored_and_registered_is_pending_and_keeps_serving`、`test_reference_repair.py::test_a_superseded_view_sends_no_more_pages_and_the_next_heartbeat_answers_the_request`、`::test_a_view_is_sent_once_before_a_switch_and_not_again_when_the_switch_is_retried`。

### 3.7 Build 生命週期

**2026-12-06（[ADR-0018](../adr/0018-platform-holds-handoff-state-thin-projection-side.md)，尚未設計與實作）：** 平台不再知道 Build：呼叫上沒有 Build，沒有切換、保留、退役的回報，也沒有 `approval_ref`、`evidence_ref`。舊資料照常服務、新資料建好再切換仍然可以做，但切換與退回是你自己的事；保留的舊資料要嘛持續清除已刪除的文件，要嘛丟掉，這是你的義務。相容的變更與補齊新的一份資料，都用宣告「全部重做一次」。新協定寫進規格之前，本節仍是平台現在的行為，照本節做。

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
- `feed_position`：這個 Build 已經讀到並處理完的 feed 位置，也就是你存下的 cursor（§3.1；剛 bootstrap 完是記下的 feed 頭）。平台用它檢查 `caught_up` gate。來源：`kp_admission/serving.py` 用 feed 的位置解讀它（`feed.lag_s`）；`test_serving.py::test_a_switch_that_fails_a_gate_changes_nothing` 拿不帶 cursor 讀到的 `next_cursor` 當 `feed_position`。**做法：** 最小範例的 `switch()` 送它存的 cursor。
- `approval_ref`、`evidence_ref`：owner 的核准與驗證證據的參照，字串或 `null`。正式環境裡方法或儲存的改變要 Published View Owner 核准；repair 重建與非正式環境的切換可以自動；正式環境的切換在 gate 失敗後重送，要重新取得核准（DR D2）。平台只記下，不檢查內容。

`switch_seq` 是從 1 起的整數。`build_id` 是 owner 取的任意字串，最多 128 字元，projection 內唯一。

| gate | 沒過的意思 | 要做的事 |
|---|---|---|
| `replaces` | `replaces` 不是目前 serving 的 Build（例如兩個切換同時送，後到的那個） | 重讀 `GET /report/v1/builds`，用正確的 `replaces` 與比列出的都高的 `switch_seq` 重送（§3.2 啟動流程第 7 步） |
| `caught_up` | `feed_position` 之後最舊的 feed 事件已經等了 300 秒以上 | 繼續讀 feed，讀到空頁（已追上）後用新的 `feed_position` 重送 |
| `coverage` | 這個 Build serve 的文件數比它要取代的少 | 等它寫完更多文件再重送 |
| `removed_documents` | 它有 `included` 或 `pending` 事實指向已刪除、不存在、或已改綁到別處的文件 | 處理完那些文件的 narrowing 事件再重送 |

`switch_seq` 不高於上一次切換的 `serving` 報告，是遲到的報告：平台回 `200` 和 Build 目前的狀態，不改任何東西。

**保留與退役。** 被取代的 Build 變成 `retained`，繼續讀 feed、送 heartbeat。DR D2 預設保留 7 天，到期後 owner 清掉資料、報 `retired`。一個候選 Build（`building`）被放棄時，也要清掉資料後報 `retired`。退役一個 serving 的 Build 會讓它的文件重算 readiness，逾時要照切換的建議設（§6.3）。**做法：** reference projection 的保留期由 `KP_PROJECTION_RETENTION_S` 設定。

**讀回 Build。** `GET /report/v1/builds` 回傳這個 projection 的每個 Build（含已退役的）：`build_id`、`state`、`switch_seq`（它最後一次切換的編號，沒有就 0）、`fact_version`（平台持有它的最高版本，沒有就 0）。它不改任何東西。

來源：DR §4、D1、D2；規格 §7.4 Builds；`test_serving.py::test_only_a_serving_build_counts_and_a_switch_moves_readiness`、`::test_a_switch_that_fails_a_gate_changes_nothing`、`::test_a_build_moves_only_forward_and_its_owner_retires_it`、`::test_two_switches_racing_leave_one_serving_build`、`::test_a_retired_build_takes_no_more_reports`、`::test_the_builds_read_back_with_their_last_switch_and_highest_fact_version`、`test_reference_builds.py::test_a_new_build_reads_everything_from_a_fixed_start_switches_and_readiness_follows_it`、`::test_a_retained_build_follows_the_feed_and_a_rollback_serves_what_changed_meanwhile`、`::test_a_switch_refused_as_behind_the_feed_is_tried_again_once_caught_up`。

### 3.8 backfill 的回報

**2026-12-06（[ADR-0018](../adr/0018-platform-holds-handoff-state-thin-projection-side.md)，尚未設計與實作）：** 這個回報會被拿掉：Source 新加入這個 projection 時，既有文件補齊了沒有，平台從你回報的狀態自己得知。新協定寫進規格之前，本節仍是平台現在的行為，照本節做。

**2026-12-03（[ADR-0017](../adr/0017-source-visible-status-states-confirmed-facts.md)，尚未實作，#333）：** 這個回報之後不再影響 readiness：Source 加進 Knowledge Profile 的 projection 立刻計入。路由與 SDK 的呼叫保留，回應不變。平台實作完成之前照本節做；之後送不送都可以。本節的改寫是 #335。

| 問題 | 回答 |
|---|---|
| 做什麼、為什麼 | Source 的 Knowledge Profile 後來才加上這個 projection 時，平台要等 owner 說「這個 Source 的文件我都讀過了」，才把這個 projection 算進這些文件的 readiness；在那之前文件維持原本的 readiness |
| 什麼時候做 | 一個 Source 的 reconcile 跑完之後（規格）。**建議：** 以 serving 的 Build 為準（下段）。Build 已經在 serve：它處理完 `source_profile_changed` 之後。候選 Build（`building`）在 bootstrap 裡讀完的 Source：等它切換成 `serving` 之後（§3.2 啟動流程第 8 步）。`PUT /report/v1/sources/{source_id}/backfill` `{"profile_seq"}`，`profile_seq` 是那一輪 reconcile 讀到的 profile 的值 |
| 平台怎麼回 | `204` 是 ack。`404`：這個 Source 沒有 Knowledge Profile。`400`：`profile_seq` 比 Source 目前的還新。比平台記的舊：`204`，不改任何東西 |
| 失敗怎麼辦 | 連線錯誤、`5xx`：重送。重送是安全的 |
| 要自己持久化什麼 | 讀完、還沒回報的 `(source_id, profile_seq)`，回報之後才清掉；啟動時補送 serving 的 Build 的。等切換才回報時這是必要的：切換之後、回報之前當機，重啟不會再 bootstrap，不補送就永遠沒報。backfill 是每個 projection 一份，不分 Build；重送一次已回報的 backfill 沒有副作用，所以從讀取 API 看不出這個 projection 是不是在 Source 的第一個 profile 裡時，一律回報即可。**做法：** reference projection 用 `backfilled` 表記下每個 Build 讀完的 Source 與是否已回報，每次讀到空頁時補送 |
| 做錯會怎樣 | 不回報：這個 projection 在這個 Source 永遠不算進 readiness。Source 的第一個 profile 就有的 projection 不需要回報。太早回報（serving 的 Build 還沒讀完、只有候選讀完）：這些文件從原本的 readiness 掉成 `not_ready`，直到 serving 的 Build 寫完（由規格 §7.1 推得，**未驗證**） |

**為什麼建議以 serving 的 Build 為準。** 規格只說 owner 在「讀完這個 Source」時回報，沒有說是哪個 Build，這一條是**建議**，不是規格的條文。理由：readiness 只算 `serving` 的 Build（規格 §7.1），回報之後這個 projection 立刻算進這些文件的 readiness；serving 的 Build 還沒寫完時，文件會掉成 `not_ready`。已經在 serve 的 Build 處理 `source_profile_changed` 後回報，有測試（下面的來源）；候選 Build 等切換之後才回報，**未驗證**。**做法：** reference projection 記下每個 Build 讀完的 Source，只回報 serving 那個 Build 的（`Projection.report_backfills`）。

來源：DR B1；規格 §7.4 Backfill、§7.1；`test_serving.py::test_an_added_projection_counts_once_its_backfill_is_reported`、`test_reference_builds.py::test_a_projection_added_to_a_profile_later_backfills_and_counts_only_after_its_report`、`::test_a_backfill_report_that_fails_is_sent_again`。

### 3.9 平台遺失寫入之後的恢復

**2026-12-06（[ADR-0018](../adr/0018-platform-holds-handoff-state-thin-projection-side.md)，已設計並模擬（#406），尚未寫進規格與實作（#408））：** 仍由平台維運者宣告；之後改成你的每一筆確認都視為遺失，平台把每份文件再交一次，你不必照本節的順序恢復。之後的刪除判定是逐份等待（那一份重新確認之前），不是整個平台暫停（F5）。本節末提到的 [#294](https://github.com/davidlinnnn/data-ingestion/issues/294) 不再需要，已關閉。新協定寫進規格之前，本節仍是平台現在的行為，照本節做。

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

**2026-12-06（[ADR-0018](../adr/0018-platform-holds-handoff-state-thin-projection-side.md)，尚未設計與實作）：** 改成由你的團隊對自己的 projection 宣告還原（ADR-0018 的 F7；形式是呼叫平台的 API，F7a）：這個 projection 的每一筆確認都視為遺失，平台把每份文件再交一次，完成之前你的查詢端保持關閉。啟動時的比對被取代。新協定寫進規格之前，本節仍是平台現在的行為，照本節做。

| 問題 | 回答 |
|---|---|
| 做什麼、為什麼 | 你的資料庫被重建或從備份還原後，可能遺失平台已經接受的寫入。繼續用同一個 Build，會用重複的 `fact_version` 或漏掉的切換造成錯誤。所以每次啟動都先比對 |
| 什麼時候做 | **每次啟動、送任何回報之前**：`GET /report/v1/builds`，和自己的資料庫比對 |
| 平台怎麼回 | 每個 Build 的 `state`、`switch_seq`、`fact_version`（§3.7） |
| 失敗怎麼辦 | 判斷規則如下 |
| 要自己持久化什麼 | 每次切換**送出前**先記下；分配過的最大 `fact_version`（也就是 view 的 `watermark`） |
| 做錯會怎樣 | 繼續用遺失過寫入的 Build：新事實的版本不高於平台持有的，被當成舊的忽略，readiness 回不來、刪除判定不了 |

**最常見的路徑：一個 Build、一般重啟。** 平台列出你的 Build，`switch_seq` 不高於資料庫記的切換，`fact_version` 不高於資料庫分配過的最大值：沒有不一致，照 §3.2 啟動流程第 1 步的重啟規則繼續（它不是 `serving` 時，補做切換）。平台沒列出它、資料庫也沒有它：這是一個新 Build，從啟動流程第 2 步開始。**做法：** 最小範例的 `start()` 只比對自己那個 Build：平台列它 `retired`，或列出的 `fact_version`、`switch_seq` 比資料庫記的高，就結束，不處理下面的例外（§8.1）；`test_minimal_projection.py::test_a_restart_resumes_from_its_database_without_reading_everything_again`。

**例外：資料庫遺失了寫入。** 當平台列出：一個資料庫沒有的 Build；一個比資料庫記錄的都高的切換；或某個 Build 的 `fact_version` 比資料庫分配過的都高。

- **被要求 serve 的那個 Build**（你的部署設定指定的 `build_id`）在這四種情況下不再繼續用，改開一個新 Build 重建（DR D2、B4 的 repair 重建）：
  1. 平台列它 `retired`；
  2. 平台有、資料庫沒有它；
  3. 資料庫遺失了它的切換或事實；
  4. 它有比資料庫記錄的都高的切換（除非它還是 `building` 的候選）。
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
- 產品要守的內容義務（DR E1）：由 enrichment 產生的內容要帶它的狀態與指回原圖或原表的位置；表格的狀態要到達結果；文件的已知限制要到達引用；原文與生成的內容要分得開。細節在內容規格 §3.3、§3.5。
- 文件摘要（`method_ref.id` 是 `document-summary` 的 enrichment，內容規格 §3.3）：大部分讀取端讀它的 `overview`。依序讀就是一段依文件類型寫成的摘要，每句都查核過，各自用 `evidence` 指回它依據的 section（`section_id` 是該節標題區塊的 `ref`，沒有標題的開頭是 `#/body`）；`overview_text` 是同一段文字的現成字串（接法在內容規格 §3.3），要顯示整段或建索引時直接用它，不必自己接句子。要某一節的摘要時讀 `sections`。`overview` 可能是空的（每句都沒通過查核），這時 `overview_text` 是 `""`，`sections` 仍可能有句子。`content` 是 `""` 時，文件沒有夠長的段落可以摘要。摘要是生成的內容，照上一條的義務與原文分開。
- 圖片類型（Picture Interpretation 的 `figure_type` entry，內容規格 §3.3）：`chart`、`map`、`diagram`、`photo`、`screenshot`、`table`、`other` 之一，PDF 的圖與 Markdown 的圖用同一組定義（定義與邊界規則在內容規格 §3.3）。它是開放集合：之後可能加新的值，遇到不認得的值當作 `other`，不要報錯。繪圖的數值只在 `figure_type` 是 `chart` 時從 `chart_values` 讀；`map`（例如 wafer map）的 `chart_values` 一定是 `[]`，其他類型平台只要求模型給 `[]`、不檢查。`chart_values` 每個點的欄位（`series`、`category`、`x`、`value`、`value_status`）定義在內容規格 §3.3：位置軸的刻度不是純數字時（名稱、時間、日期、前導零的 `05`、帶單位的 `10 nm`），用 `category` 比對，值照印出的樣子，落在兩個刻度之間的點也用同樣的寫法；刻度是純數字時用 `x`。實際讀的時候只看點本身：`x` 不是 null 就用 `x`，這時旁邊的 `category` 是子圖（panel）標題，不同子圖的點不要合併；`x` 是 null 就用 `category`；可能遇到兩者都是 null 的點（例如管制界線）：它沒有位置，只有 `series` 認得出它。堆疊長條每段的 `value` 是該段頂端的累計值，不是該段本身的大小。圖的內容和每張圖一樣寫在 `description`。
- 讀表規則（內容規格 §3.3 Reading a table，#295）：`disputed` 的表格不顯示它的數值，也不顯示從數值推出的東西（包括拿它們當上下文讓模型生成的答案），但可以拿來比對與排序（搜尋索引、embedding），也可以說有這張表並用 `ref` 與 locators 指向它；`unverified` 的表格只能連同狀態與表格的 `ref` 一起引用，讀到引用的人（查詢結果、引文、Wiki 的句子）要拿得到兩者；兩種狀態都不能從表格數值推出比較或結論（哪個方法比較好、趨勢、排名），這要等 `verified`，開放條件在 #83。帶 `grid` 的表格不受這些規則約束，當來源的文字用。reference projection 的做法：片段遮掉 `disputed` 的區塊，每筆結果用 `tables` 列出該文件每張 PDF 表格的 `{ref, status}`，所以片段引用到哪張表，它的狀態都在結果裡（合成產物放在 `documents[]` 的每份文件裡）。這是 reference 的限制：片段不指明引用的是哪一張表，你的產品要把每段引用和那張表的 `ref` 綁在一起。
- 區塊帶 `grid` 的表格（Markdown 原生的表格、PPTX 圖表的數值）沒有狀態，也沒有 `table-status` enrichment：格子就是來源自己的。圖片區塊 `markdown` 裡的目標，只有在 `image` 有值時才是產物參照（用 `artifact()` 讀）；`image` 是 `null` 時，目標是來源自己的網址，不在 `artifacts`，平台沒有那張圖。`markdown` 是來源作者寫的內容，原始 HTML 與連結照原樣進來：當成不可信的輸入呈現（不呈現原始 HTML、不自動載入遠端圖片）；換掉一個帶 `parent` 的區塊的 `markdown` 時保留它的縮排，否則清單的巢狀會斷。`locators` 裡不認得的 `kind` 略過；`omitted` 裡不認得的 `reason` 照樣保留，當成說不出原因的省略。細節在內容規格 §3.2、§3.3、§7。
- PPTX 的內容（locator 的 `kind` 是 `pptx`）要另外知道幾件事。PPTX 的 Processing Profile 還沒接上平台（#338）；範例在 `tests/fixtures/pptx-content/`。來源：內容規格 §3.1、§3.2、§3.4。
  - **講者備註**是 `kind` 為 `notes` 的區塊，排在那張投影片的其他區塊之後，字在 `text`，`markdown` 是 `""`，所以整份 Markdown 裡沒有備註。備註是講者要說的話，不是投影片上的內容：不要把它當投影片的內容引用。
  - **模型讀的區塊**：接地的文字區塊，`text` 是來源自己的字，沒有 enrichment 指向它。若有一筆 `origin` 為 `reconstruction` 的 enrichment 指向某個文字區塊，它的 `text` 是模型的讀取，狀態在那筆 enrichment：框內沒有文字層（截圖、貼上的圖片）時是 `unverified`，文字層的字和來源的字對不上時是 `disputed`。圖片的 `native_text` entry 也一樣，由指向 entry `ref` 的 enrichment 認出。PDF 的公式與程式碼區塊也有 `reconstruction` enrichment，但它們的 `text` 仍是原文，所以這條只用在 PPTX 的內容。讀取端可以怎麼用模型讀的字（例如截圖裡的字要不要比照表格的 `unverified` 規則），PPTX profile 上線前再決定（#338）；在那之前表格規則只約束表格。PPTX 模型讀出的表格（沒有 `grid`、帶 `table-status`）照上面的讀表規則。清單的層級只靠 `markdown` 的縮排，沒有 `parent`：換掉 `markdown` 時保留縮排。**做法：** reference projection 的片段遮掉 `disputed` 的區塊，PPTX 的區塊也一樣。
  - **`pages` 的號碼是投影片編號**：隱藏的投影片也算號，但沒有 entry，所以號碼可以跳（例如 1、2、4）。隱藏的投影片列在 `omitted`，`reason` 是 `HIDDEN_SLIDE`。不要用 entry 在 `pages` 裡的位置當頁碼。

`X-Source-Revision-Created-At` 是這份內容的 Source Revision 建立的時間，你的查詢結果要帶的「新鮮度」就是它（DR B6、E4）；文件狀態的 `current.source_revision_created_at` 是同一個值。內容物件的格式在 [Canonical 內容規格](knowledge-platform-canonical-content-spec.md)。

**SDK 做的部分：** `content()` 與 `artifact()` 回傳 `Served`：`body`（bytes）、`sha256`（`X-Content-SHA256`）、`source_revision_created_at`（`X-Source-Revision-Created-At`，字串）。SDK 替你檢查長度與 SHA-256：body 比 `Content-Length` 短就重讀（算在 `attempts` 裡，用完丟 `UNREACHABLE`）；SHA-256 不符丟 `PlatformError(503, "CONTENT_MISSING")`。`503 CONTENT_MISSING` 只送一次就丟出，不照 `Retry-After: 3600` 等。剩下的是你的事：接到 `CONTENT_MISSING` 時放棄這次寫入（§3.3），等下一個 `current_revision_changed` 再讀。

回應少了 `X-Content-SHA256` 或 `X-Source-Revision-Created-At` 時無從檢查，同樣丟 `CONTENT_MISSING`（`message` 是 `headers missing`）。回應帶 `Content-Encoding`（中間的 proxy 壓縮過）時 `Content-Length` 不是解開後的長度，SDK 不比長度，只比 SHA-256。

SHA-256 不符或缺 header 的 `CONTENT_MISSING` 是 SDK 自己丟的：HTTP 的回應是 `200`，`message` 是 `SHA-256 differs` 或 `headers missing`。平台把這次讀取算成 `served`，它的遺失資料指標看不到，所以找平台維運者時帶上 `trace_id`。

來源：規格 §5.9；`tests/test_projection_sdk.py::test_content_missing_is_raised_after_one_request_and_other_503s_are_still_repeated`、`::test_a_short_content_is_read_again_and_a_wrong_sha256_is_content_missing`；兩個範例的 `CONTENT_MISSING`：`tests/admission/test_minimal_projection.py::test_content_storage_lost_abandons_the_write_without_waiting_out_retry_after`、`tests/admission/test_reference_projection.py::test_content_storage_lost_is_reported_failed_and_not_read_again_until_an_event`、`tests/admission/test_reference_composite.py::test_a_document_whose_content_storage_lost_is_given_up_at_once`；`test_content_read.py::test_the_content_read_returns_the_recorded_bytes_with_sha256_size_and_time`、`::test_a_deleted_document_is_refused_and_a_purged_one_is_no_longer_retained`、`::test_a_recorded_object_storage_says_is_absent_is_503_content_missing_and_counted`、`::test_storage_that_cannot_answer_is_503_storage_unavailable_and_not_counted_as_missing`、`::test_the_sdk_reads_both_through_the_real_routes`。

### 3.12 查詢時的授權

| 問題 | 回答 |
|---|---|
| 做什麼、為什麼 | 平台不在查詢時替你過濾。查詢端自己問 authz API「這個使用者能讀哪些 Resource」，只在那些 Resource 裡找。2026-12-03 的方向：之後前面會有 serving gateway 把清單交給你（[授權指南](knowledge-platform-authorization-guide.md) §1）；它建好之前照本節做，不接受呼叫方傳入的清單 |
| 什麼時候做 | 每一次查詢。`POST /authz/v1/list_resources`，讀完所有頁 |
| 平台怎麼回 | `200 {"decision_id", "resource_ids", "next_cursor"}`；`next_cursor` 不在就是最後一頁，空頁不代表結束。`503`：無法判定 |
| 失敗怎麼辦 | `200` 以外（含 `503`、連線錯誤、逾時）一律不給內容。可以從第一頁重來一次 |
| 要自己持久化什麼 | 不要快取判定結果跨使用者使用。記下每次的 `decision_id` 與 `trace_id` |
| 做錯會怎樣 | 只讀第一頁：漏掉使用者能讀的內容。出錯時照樣給內容：洩漏 |

單一文件（搜尋命中、引用的段落）與 Wiki 頁面，改用 `POST /authz/v1/check` 對它所屬的 Resource 判定，`allow` 才給；SDK 沒有包這個呼叫。完整規則（`actor`、逾時、記錄、快取）在[授權指南 §5](knowledge-platform-authorization-guide.md#5-讀取端接入指南)，本文不重寫。SDK 的 `readable()` 照那裡的規則實作（§7）。

### 3.13 attempt 回報

| 問題 | 回答 |
|---|---|
| 做什麼、為什麼 | 2026-12-03（ADR-0017，尚未實作）：Source 的 request 之後會等到每個必要的 projection 都有定論才結束（規格 §5.5）。你提供了那個版本就算定論，不必另外回報；你不處理某份文件時，要回報 `skipped`，否則那張 request 不會結束。原文：回報一份文件在這個 Build 的處理進度與結果。平台用它顯示 `processing_failed`、`skipped`、`progress_stalled`，讓 Source 與平台維運者知道誰要處理。它不影響 readiness 與刪除判定 |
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

**2026-12-06（[ADR-0018](../adr/0018-platform-holds-handoff-state-thin-projection-side.md)，尚未設計與實作）：** 本表有幾列會被取代（`PENDING_MAX`、被取代的 Build 的保留期、回報重送的 24 小時），見文首 2026-12-06 的註記。新協定寫進規格之前，本表仍是平台現在的值。

| 項目 | 值 | 誰定、來源 |
|---|---|---|
| feed 保留期；cursor 過期 | 90 天 | DR A4 |
| feed 一頁的事件數 `limit` | 1–1000，預設 100 | 程式 `kp_admission/api.py` `_Limit` |
| 列舉文件一頁 `limit` | 1–1000，預設 100 | 同上 |
| narrowing 的清理時限 | 10 分鐘，**暫定**（目標值，尚未量測） | ADR-0014；#56 定、#98 量 |
| 一次登記或事實回報的筆數 | 1–1000 | 規格 §7.4 Facts |
| 一個合成產物（一頁）的來源數 | 最多 1000，不改 | 規格 §7.4 Facts；使用者 2026-12-02 的裁決（§12.1） |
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
| mini-batch 的 N（份數）與 T（最早一份的等待） | 兩者都要有，T 小於 `start_deadline_s`；**做法：** reference projection N = 10、T = 300 秒 | 規格 §7.2；§12.2 |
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
| 參數 | `cursor`：上次的 `next_cursor`；不帶就回傳空的 `events`，`next_cursor` 是目前的 feed 頭（新 projection 的起點）。`limit`：1–1000 |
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

它刻意省略的，正式的 projection 要補上：narrowing 優先處理（它按 feed 順序）、多個 worker 與多個 Build、attempt 回報、24 小時重送期限、平台遺失寫入後的恢復順序（§3.9）、Build 的保留與退役、cursor 倒回（它在 cursor 回報 `400` 時結束）、§3.10 的完整比對（它只比對自己那個 Build 的 `fact_version` 與 `switch_seq`）、bootstrap 期間的 heartbeat（Source 多時，bootstrap 可能比 `update_interval_s` 長）、heartbeat 不一致時把儲存掉的文件寫回（它只送 view，§3.6 的建議）、backfill 等到切換之後才回報（它在 bootstrap 裡就回報；同一個 Source 有別的 projection 讓文件 `ready` 時，文件會掉成 `not_ready` 直到它切換，§3.8）、切換被 `GATE_FAILED` 擋下後的重試（它直接結束；bootstrap 超過 300 秒、期間又有新事件時，它每次重啟都用同一個 cursor 被 `caught_up` 擋下，§3.2 啟動流程第 7 步）。它啟動時把自己設定的 Build 切成 `serving`；那個 Build 若是 `retained`，這就是 rollback。內容的長度與 SHA-256 由 SDK 檢查（§3.11）。

它在 CI 裡對真的 `api`（真的 admission 資料庫、真的內容讀取）跑：`tests/admission/test_minimal_projection.py` 驗證一份文件從被接受到 `ready`（經 bootstrap，以及經 feed 事件）、刪除後從儲存消失並判定刪除完成；重啟後從資料庫接著讀；儲存靜默掉了一筆時，heartbeat 不一致、送 view 後鏡像照實把那筆記成 `removed`、heartbeat 不再要求 repair（掉的那份**沒有**寫回，§3.6）；profile 沒開這個 projection 的 Source 的文件不會被寫入。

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
  - 手動刪掉儲存的一筆：heartbeat 要求 repair；view 裝上後 heartbeat 不再要求，那份文件在平台上變成 `not_ready`（鏡像照實反映儲存）。採用 §3.6 的建議時，重跑 reconcile 之後它寫回儲存、回到 `ready`，不必等它的下一個事件；reference projection 不採用，它停在 `not_ready`，直到那份文件的下一個事件。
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
| readiness 一直 `not_ready` | 沒有 `serving` 的 Build；或 `included` 沒送到；或 Source 的 profile 是後來加的、backfill 沒回報；或儲存掉了它，view 照實把它記成 `removed` | `GET /report/v1/builds` 看 Build 狀態；看待送事實有沒有積著；回報 backfill；重跑 reconcile 寫回（§3.6 最後） |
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

**2026-12-06（[ADR-0018](../adr/0018-platform-holds-handoff-state-thin-projection-side.md)，尚未設計與實作）：** 本節有幾題的答案會被取代（heartbeat、24 小時後改送 repair view、只能有一個 reader），見文首 2026-12-06 的註記。新協定寫進規格之前，本節仍是平台現在的行為。

**heartbeat 怎麼做？** 每個沒退役的 Build，間隔小於登記的 `update_interval_s`，送 `count` 與 `digest`：儲存項目加上未完成的登記，每項的 `document_uid`、`resource_id`、`canonical_revision_id` 用 `0x1F` 接起來取 SHA-256，全部 XOR。算的時候不能有回報在途中。回應的 `repair_requested` 不是 `null` 就送 repair view。見 §3.5。

**有沒有 ack？** 有。每個回報的成功回應就是平台已經記下的確認：登記的 `200` 表示平台持有 `pending`、可以寫入；事實的 `200` 表示 `fenced` 以外都已處理；Build 狀態與 heartbeat 的 `200`；cursor 與 backfill 的 `204`；view 最後一頁的 `installed`；attempt 的 `202`（`200` 是重送）。沒收到回應就當成沒有 ack，原樣重送。見 §3 各節的「平台怎麼回」與 §6.1。

**怎麼 retry？** 連線錯誤、逾時、`429`、`5xx` 原樣重送，照 `Retry-After` 等；`503 CONTENT_MISSING` 除外。`4xx` 不重試，照意思處理。一筆事實從 `issued_at` 起 24 小時內送不成功就放棄，改送 repair view。SDK 自己重試，預設 5 次。見 §6。

**當機重啟後從哪裡接？** 從自己存的 cursor 讀 feed。啟動時先 `GET /report/v1/builds` 和資料庫比對；平台沒列出你的 Build 就先報 `building`；把還沒被接受的事實重送；未完成的登記要不做完、要不當放棄的寫入回報；還沒存 cursor 就重做 bootstrap；該 serve 的 Build 還不是 `serving` 就補做 view 與切換；補送還沒回報的 backfill（§3.2 啟動流程）。見 §3.1、§3.3、§3.10。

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

本節寫三件事：一個產品由多份文件做成時要守的義務（§12.1）、依 Resource 湊批處理的做法（§12.2），以及整份指南的義務檢查表（§12.3）。來源：[#296](https://github.com/davidlinnnn/data-ingestion/issues/296)，輸入是「實作合成產物與 mini-batch」（[#282](https://github.com/davidlinnnn/data-ingestion/issues/282)）與「修正 `progress_stalled` 誤報與合成產物的四個問題」（[#302](https://github.com/davidlinnnn/data-ingestion/issues/302)）驗過的結果。

每一條標一個類別：

| 類別 | 意思 |
|---|---|
| **義務** | 契約要求，做錯會讓平台的判定出錯。附規格、DR、ADR 或使用者裁決的條文 |
| **建議** | 契約沒有要求，但不做會守不住某個目標（例如清理時限）；附理由 |
| **事實** | 平台現在的行為，你要依它設計 |
| **做法** | reference projection 的選擇，不是要求 |
| **限制** | 已知做不到或沒處理的情況 |
| **未決** | 使用者還沒有裁決 |

**未驗證**的意思：有條文或推論，但沒有測試跑過它。其餘每一條都附驗過它的測試，測試檔都在 `tests/admission/`。

### 12.1 合成產物

合成產物是由多份文件做成的一個產品，例如 Wiki 的一頁綜合一個 Resource 裡的幾份文件。平台不知道「頁」：它的事實、heartbeat、repair view 與刪除判定都以文件為單位（§3.3–§3.6），所以一頁要拆成它的每個來源各自回報。

| 問題 | 回答 |
|---|---|
| 做什麼、為什麼 | 一頁的每個來源各回報一筆事實，key 是（Build、來源的 `document_uid`、`resource_id`）。平台靠這些事實判斷每份文件是否還在某個產品裡：刪除判定、readiness、heartbeat 的比對都照 §3 的規則，不用另外的機制 |
| 什麼時候做 | 一頁要重寫時：一個來源更新、被刪除或改綁出去，或它的 mini-batch 到了（§12.2）。重寫前讀**每一個**來源的現況，不只觸發重寫的那份 |
| 平台怎麼回 | 一頁的所有來源放在**一次**登記裡（§3.3）：`200` 是 ack，每個來源都記下了 `pending`；`409 SUPERSEDED` 時一筆都沒記，`metadata.document_uid` 是第一個沒過檢查的來源 |
| 失敗怎麼辦 | `SUPERSEDED`：整頁這次不寫，重讀每個來源的現況再試；登記裡的每個 key 照 §3.3 當放棄的寫入回報。一個來源的內容讀不到：見 §12.2 的失敗與重試 |
| 要自己持久化什麼 | 每頁的來源清單：每個來源的 `document_uid`、`resource_id`、revision、它屬於哪個 Source（R-a 要用，§3.2）。來源清單由你的 pipeline 記錄，不從模型的輸出取（DR B5）。登記照 §3.3，每個來源一筆 |
| 做錯會怎樣 | 只登記觸發重寫的那份：其他來源已被刪除或改綁時檢查看不到，刪除可能在內容還在頁上時判定完成（DR B5 R-b）。沒存來源清單：一份文件被刪除時，找不到要重寫的頁 |

**義務**

- **每個來源一筆事實。** 一頁的來源各自 `included`、`removed`；heartbeat 的集合與 repair view 的 entry 也是每個來源一筆（§3.5、§3.6）。產品的儲存若是一頁一列，算 digest 與拍 view 時要把一列展開成每個來源一筆。來源：規格 §7.4 Facts、Repair views；`test_reference_composite.py::test_two_documents_of_a_resource_register_at_once_and_are_both_included_and_ready`、`::test_a_tampered_product_is_repaired_by_the_next_heartbeat_with_a_row_per_document`。
- **一頁的所有來源一次登記，全收或全拒。** 來源：DR §5.2、B5 R-b；`test_reference_composite.py::test_sc18_a_rebuild_registered_with_a_deleted_document_writes_nothing_then_drops_it`、`::test_a_document_revised_after_its_mini_batch_began_refuses_the_whole_registration_once`。
- **依頁上每一個來源序列化。** 一份文件同一時間只能有一個寫入在跑，包括「含它的頁」的重寫：一頁的重寫期間，它的每個來源都不能有另一個寫入（DR A9：「for a Wiki page, per uid of every source on the page」）。重寫期間來的事件，在這次結束後再跑一次（§3.2）。**做法：** reference projection 一個 Resource 一頁，依（Build、Resource）序列化，所以一份文件平常只在一頁的重寫裡。例外是改綁：舊頁的移除與新頁的寫入可能同時跑。它仍然安全，因為兩邊的事實 key 不同（`resource_id` 不同），`fact_version` 由同一個計數器在交易裡分配，不會交錯；這是 reference projection 對 A9 的偏離；你照 A9 做：新頁的寫入等舊頁的移除完成。`test_reference_composite.py::test_a_document_arriving_during_its_products_run_waits_for_it_and_then_runs_once`。
- **`removed` 在頁面不再含那份文件的內容之後才回報**（未驗證）。生成出來的頁面在重新生成之前仍含被刪文件的內容；先報 `removed` 再重寫，平台會在內容還在頁上時判定刪除完成。來源：DR B5（內容還在時不判定 enforced）、[ADR-0014](../adr/0014-removal-by-projection-cleanup.md)（Wiki 頁在清理時限內重新生成或刪除）。**做法：** reference projection 先報 `removed` 再重寫，因為它一份文件一列，刪掉那一列內容就不在了；這個順序對生成的頁面不對。
- **查詢結果對每個來源給出版本與新鮮度。** 每筆結果帶它的每個來源的 `document_uid`、提供中的 Source Revision 與它的時間，以及 stale 標記，並支援 `latest_only` 的預先過濾（DR E4、B6）；每個來源的內容狀態（例如 enrichment 的狀態）要到達結果（DR E1，§3.11）。欄位名稱與呈現屬於 #76，不是要求。不顯示 `disputed` 表格的數值、`unverified` 表格只連同狀態與表格的 `ref` 引用、`verified` 開放前不從表格推出比較或結論，是義務（內容規格 §3.3）。**做法：** `disputed` 的區塊（公式也算）不進片段（[ADR-0011](../adr/0011-model-judged-strong-signals-d3-quality-check.md) 沒有規定 consumer 怎麼處理 `disputed` 的公式）；reference projection 一頁一筆結果：`resource_id`、`documents[]`（每份的 `document_uid`、revision 與時間、`tables`）、`stale`、`snippet`；有任何來源還有沒處理的事件就是 `stale`。`test_reference_composite.py::test_a_product_is_one_result_matched_across_its_documents_quoting_no_disputed_block`。
- **一頁的來源都在同一個 Resource，頁屬於那個 Resource。** v1 不跨 Resource 合成：一個 Resource 的文件只用來產生這個 Resource 的頁（[ADR-0007](../adr/0007-derived-product-readers-within-input-intersection.md)、[授權指南 §3.4](knowledge-platform-authorization-guide.md#34-llm-wiki建頁面與讀頁面)）。平台的登記逐筆比對每個事實自己的 `resource_id`，擋不住跨 Resource 的頁；讀頁時只對頁所屬的 Resource 呼叫 `check`（§3.12），另一個 Resource 的內容就外洩。所以這條由你守。
- **版面屬於 Build。** 從一份文件一筆換成合成產物（或換回來）是版面的改變，要開一個新的 Build，切換後生效（DR B4，§3.7）。`test_reference_composite.py::test_a_composite_build_over_documents_already_served_backfills_by_product_and_switches`。

#### 多頁共用來源

（義務，未驗證：由 §3.4 事實的意思、§3.5 的集合規則與 DR B5 推出；reference projection 一個 Resource 只有一頁，沒有測試）

Wiki 裡一份文件常出現在好幾頁（主題頁、`overview`、`index`）。事實的 key 不含頁，所以這些頁共用文件 D 的**一個** key，平台對它只記一個 revision。

- **只要還有任何一頁含 D 的內容，D 的 key 不報 `removed`。** 最後一頁不再含它之後才報。
- **heartbeat 與 view 每個 key 一筆。** 不論幾頁引用它；heartbeat 裡同一個 key 算兩次時，兩個 SHA-256 會 XOR 抵消，每次都要求 repair（§3.5）。
- **來源清單和頁面一起更新，view 從頁面實際存的內容算。** 生成到一半就用「新的來源清單」拍 view，會讓平台在頁面還含 D 時把 D 變成 `removed`。
- `overview`、`index` 這類綜合所有來源的頁一樣回報每個來源，一樣受清理時限約束（ADR-0014），也受 1000 個來源的上限約束。

#### 刪除遇上進行中的生成

（建議，判斷）一頁生成要幾分鐘時，它的來源 D 被刪除，照序列化要等這次生成跑完（它照舊寫進 D），再跑刪除的重寫；刪除的重寫若因平台故障整次重試，D 的內容一直留在頁上。平台的判定不會出錯（`pending`、`included` 擋住判定），但內容留著的時間沒有上限。建議：narrowing 可以中止進行中的生成；重新生成在清理時限內完成不了時，先刪掉頁面、對每個來源報 `removed`，之後再生成（ADR-0014 允許重新生成或刪除）。

**限制**

- **一頁最多 1000 個來源。** 一次登記收 1–1000 筆事實（規格 §7.4 Facts），而一頁的來源要一次登記。使用者 2026-12-02 裁決：PROD 一個 Resource 不超過 1000 份文件，這個上限不改，也沒有分次登記（[裁決](https://github.com/davidlinnnn/data-ingestion/issues/296#issuecomment-7328301701)）。超過時**明確失敗**，不能只登記一部分的來源（DR B5 R-b）。綜合一大群文件的頁（例如整個 Resource 的 overview）受這個上限。**做法：** reference projection 在送出登記之前失敗（`TooManyDocuments`），移除照常進行；`test_reference_composite.py::test_a_product_above_the_registration_limit_fails_before_registering_and_still_removes`。
- **2026-12-06（[ADR-0018](../adr/0018-platform-holds-handoff-state-thin-projection-side.md)，尚未設計與實作）：** 下一點有答案了：不逐頁回報，Wiki 在那個 Resource 的一次生成全部完成後才確認。只有現行版本已經在發布出去的頁裡的文件才確認；沒做進去的那一篇回報 `failed`，不能一起確認。新協定寫進規格之前，下一點仍是現在的情況。
- **共用 key 回報哪個 revision。** 平台對一個 key 只記一個 revision，而 D 更新後，含 D 的幾頁不會同時重新生成：有一段時間各頁持有 D 的不同版本。契約沒有說這段時間 key 該報哪一版、什麼時候確認新版（每一頁都寫完？第一頁寫完？），也沒有說 heartbeat 與 view 的那一筆取哪一版；它要等於最後回報給平台的事實，否則每次 heartbeat 都要求 repair。交給 [#313](https://github.com/davidlinnnn/data-ingestion/issues/313)。

### 12.2 mini-batch：依 Resource 湊批

**2026-12-06（[ADR-0018](../adr/0018-platform-holds-handoff-state-thin-projection-side.md)，已設計並模擬（#406），尚未寫進規格與實作（#408））：** 平台不需要知道你是否湊批。文件在你自己的佇列裡等待時，Source 看到 `waiting`，你不必為此回報；你登記的等待時限要涵蓋湊批的時間，否則回報「還在做」；移除不排在湊批後面等。Wiki 以 Resource 的一次生成為單位確認：那一次生成全部完成後才確認。只有現行版本已經在發布出去的頁裡的文件才確認；沒做進去的那一篇回報 `failed`，不能一起確認。本節的 `PENDING_MAX`（從登記到確認的 30 分鐘）會被取代；湊批前等待的 T 現在受 `start_deadline_s` 限制，這個限制是否保留還沒有裁決（#408）。「平台不重送事件」與單獨重試用完次數之後停止的規則也會被取代：沒確認的文件由平台再交。新協定寫進規格之前，本節仍是平台現在的行為，照本節做。

正式的 LLM-Wiki 以 Resource 為單位建頁，一次生成要幾分鐘，所以不在每個事件都重寫一頁，而是等同一個 Resource 湊到一批再生成（使用者 2026-12-01 的需求）。現有的 feed、cursor 與回報做得到，不需要新的呼叫：DR A3 允許事件交給可持久的佇列之後就回報 cursor，DR B4 把 mini-batch 列為一個 Build 裡的 commit 單位。

| 問題 | 回答 |
|---|---|
| 做什麼、為什麼 | reader 讀到事件後，把文件放進自己可持久的佇列；同一個 Resource 湊到 N 份，或最早的一份等滿 T，才一起重寫那一頁。一次生成吸收多份文件的變化 |
| 什麼時候做 | 每個事件：讀文件現況得到它的 Resource（事件不帶 `resource_id`），進佇列，回報一筆 `pending` 的 attempt。批次開始時：重讀每份文件的現況，照 §12.1 重寫。刪除與改綁出去不進批次，立刻處理 |
| 平台怎麼回 | 平台不知道有批次。cursor 照常回報，平台的落後指標是 0；等待中的文件 readiness 是 `not_ready`（新文件）或 `ready_stale`（更新）；`pending` 的 attempt 回 `202` |
| 失敗怎麼辦 | 批次途中當機：重啟後佇列裡的文件都還在，重做這一批。一份文件的內容有問題：其餘照常寫，那一份單獨重試。平台故障（連線錯誤、`5xx`）：整批重試 |
| 要自己持久化什麼 | 佇列：至少每份文件的 `document_uid`，在 cursor 往前存與回報**之前**持久化；之後讀現況得到的 Resource 與開始等的時間也存進佇列。每份文件的重試次數與下次重試的時間。每個 attempt 單位的 `attempt_no`（§3.13） |
| 做錯會怎樣 | cursor 先存、佇列沒存就當機：事件永遠不會再被讀到（§3.1）。只有 N 沒有 T：湊不滿的 Resource 永遠不處理。T 大於 `start_deadline_s`：等待中的文件被標成 `progress_stalled`。刪除也排進批次：超過清理時限 |

**佇列與 cursor**

| 類別 | 內容 | 來源與驗證 |
|---|---|---|
| 義務 | 事件的 `document_uid` 進了可持久的佇列之後，才把 cursor 往前存與回報；cursor 不等批次處理完。佇列可以在另一個儲存（例如訊息佇列），不必和 cursor 同一個交易，只要順序是先佇列、後 cursor。**做法：** reference projection 把 `document_uid` 與 cursor 在同一個交易寫進資料庫，讀現況、得到 Resource 之後才進等待 | DR A3（handed to durable execution）；`test_reference_composite.py::test_a_mini_batch_starts_at_n_documents_or_once_the_oldest_waited_t`（等待期間 lag 是 0）、`::test_documents_waiting_across_a_crash_in_their_mini_batch_are_all_written_after_it` |
| 事實 | 事件沒有 `resource_id`，平台也沒有「列出一個 Resource 的文件」的讀取。每個事件讀一次文件現況才知道 Resource；bootstrap 時列舉只回 `document_uid`，分組要每份讀一次現況 | §3.1、§3.2、§7.1；`test_reference_composite.py::test_a_composite_build_over_documents_already_served_backfills_by_product_and_switches` |
| 義務 | 佇列存 `document_uid`，不存內容或 revision 當成寫入的依據：批次開始時，以及每次 `SUPERSEDED` 之後，重讀每份文件的現況（等待期間它可能已經更新、刪除或改綁） | DR A3、B5；`test_reference_composite.py::test_a_waiting_document_deleted_leaves_its_mini_batch_and_one_rebound_waits_anew`、`::test_a_document_revised_after_its_mini_batch_began_refuses_the_whole_registration_once` |
| 事實 | 平台不重送事件。重試靠你自己的佇列：重啟後沒做完的還在 | DR A3；`test_reference_composite.py::test_documents_waiting_across_a_crash_in_their_mini_batch_are_all_written_after_it`、`::test_documents_waiting_below_n_across_a_restart_start_their_mini_batch_at_n` |

**門檻**

| 類別 | 內容 | 來源與驗證 |
|---|---|---|
| 義務 | N 與 T 都要有，為了文件終究會被提供、平台不誤報 `progress_stalled`。只有 N 時，湊不滿 N 的 Resource 永遠不處理，它的文件一直 `not_ready`，`pending` 超過 `start_deadline_s` 後顯示 `progress_stalled` | 規格 §7.2；`test_reference_composite.py::test_a_mini_batch_starts_at_n_documents_or_once_the_oldest_waited_t` |
| 義務 | T 小於 pipeline 的 `start_deadline_s`（§5.2，平台維運者登記），並留餘裕給批次本身的排隊；否則等待中的文件被誤報 `progress_stalled` | 規格 §7.2；`test_reference_composite.py::test_a_document_waiting_past_the_start_deadline_is_progress_stalled_on_the_projection` |
| 義務 | 刪除與改綁出去不等 N 與 T：含那份文件的頁立刻重寫或刪除 | DR A3、ADR-0014；`test_reference_composite.py::test_a_document_deleted_from_a_product_is_removed_without_waiting_for_a_mini_batch`、`::test_a_document_rebound_out_of_a_product_is_removed_without_waiting_for_a_mini_batch` |
| 建議 | `narrowing` 用獨立的佇列與 worker 名額。一頁要生成幾分鐘時，刪除排在一般更新的積壓後面就守不住 10 分鐘的清理時限；pod 數固定（不能靠擴容）時更是如此 | ADR-0014；[#252 的交接](https://github.com/davidlinnnn/data-ingestion/issues/127#issuecomment-7075713519)第 3 點。**做法：** reference projection 的 `KP_PROJECTION_NARROWING_WORKERS`；`test_reference_projection.py::test_a_deletion_is_handled_while_an_update_holds_the_only_general_worker` |
| 建議（未驗證） | 因刪除或改綁而重寫的頁，只用剩下的來源重新生成；當下在等的文件留給下一個 mini-batch。順帶寫進來會把它們的內容讀取與生成放進移除的路徑：其中一份讀取遇到平台故障，整次重試，移除跟著延後，也一直佔著 `narrowing` 的名額。要順帶寫的話，自己保證新文件的失敗或等待不會拖住移除 | ADR-0014；DR B5。**做法：** reference projection 順帶寫（產物只生成一次），它不違反這個條件，因為它在讀新文件的內容之前就完成了移除；`test_reference_composite.py::test_a_removal_rewrites_its_product_with_the_documents_then_waiting` |

**登記與生成**

| 類別 | 內容 | 來源與驗證 |
|---|---|---|
| 義務 | 一頁登記一次，照 §12.1 | 見 §12.1 |
| 事實 | 登記只收文件現行的 revision。一份在重試中的文件不登記：用舊版本登記會被 `SUPERSEDED`；用現行版本登記，沒有內容可寫，只能當放棄的寫入回報（§3.3）。重新生成的頁要不要保留它的舊內容是未決（本節最後），它的移除每次重寫仍要檢查 | 規格 §7.4 Facts、DR B5。**做法：** reference projection 重寫時不登記重試中的文件，它那一列不動；`test_reference_composite.py::test_a_document_whose_content_is_always_refused_is_given_up_and_the_others_are_written` |
| 事實（未驗證） | `PENDING_MAX`（30 分鐘）從登記算到確認。規格只要求登記在寫入儲存之前，所以生成可以放在登記之前，代價是登記被拒時那次生成作廢；放在登記之後，整個生成（含重試）要在 30 分鐘內確認，否則平台要求 `pending_expired` 的 repair | 規格 §7.4 Facts、Repairs and heartbeats；§3.3。reference projection 不呼叫 LLM，讀內容排在登記之後 |

**讓平台看得到**

| 類別 | 內容 | 來源與驗證 |
|---|---|---|
| 義務 | 文件開始等待時回報一筆 `pending` 的 attempt。projection 沒有 dispatch，第一筆回報才開始計時；不回報的話平台沒有時限，文件只會停在 `not_ready` | 規格 §7.2；`test_reference_composite.py::test_a_document_waiting_past_the_start_deadline_is_progress_stalled_on_the_projection`、`::test_a_pending_the_platform_did_not_take_is_sent_again_by_the_retried_route` |
| 事實 | 你已經提供那個 attempt 的 Source Revision 時，留在 `pending` 或 `running` 的 attempt 不產生 attention：兩個回報者（佇列與執行）交錯留下的 `pending` 不必補報。只在提供期間成立（§3.13） | 規格 §7.2；`test_reference_composite.py::test_a_document_routed_again_during_its_products_run_is_not_left_pending`、`::test_a_document_routed_before_and_after_its_products_store_is_not_stalled` |
| 義務（未驗證） | attempt 回報的 `source_revision_id` 是那個 attempt 真正的 Source Revision。平台不檢查它和 `canonical_revision_id` 是否相符；報成一個已提供的版本，會蓋掉真正卡住的 attempt | 推論自規格 §7.2（比的是 attempt 自己的 Source Revision），規格沒有明文；程式 `kp_admission/serving.py` `take_attempt` 照收不比對 |
| 義務（未驗證） | 生成期間，每份文件每個 `update_interval_s` 之內要有一筆回報（`running`），一份文件一次呼叫。`update_interval_s` 同時是 Build 的存活時限：調長可以少補報，也會延後發現 Build 停止回報，兩者要和平台維運者一起取捨 | 規格 §7.2、§7.4 Liveness |
| 建議 | 自己的 metric：等待中的文件數，以及最久的一份等了多久。平台看不到等待：cursor 已經前進，落後指標是 0 | `test_reference_composite.py::test_a_mini_batch_starts_at_n_documents_or_once_the_oldest_waited_t`。**做法：** `kp_projection_mini_batch_waiting`、`kp_projection_mini_batch_wait_seconds` |
| 事實 | 一份文件要每個必要的 projection 都提供最新版才是 `ready`。等待期間整份文件是 `not_ready` 或 `ready_stale`，即使其他 projection 已經提供；各 projection 的狀態在 `serving[]`。另一個 Build 在等時，readiness 跟著 serving 的 Build | 規格 §7.1；`test_reference_composite.py::test_a_mini_batch_starts_at_n_documents_or_once_the_oldest_waited_t`、`test_serving.py::test_only_a_serving_build_counts_and_a_switch_moves_readiness`（平台端） |

**失敗與重試**

| 類別 | 內容 | 來源與驗證 |
|---|---|---|
| 建議 | 一份文件的內容有問題（讀取被拒、內容壞掉）時不重做整批：其餘照常寫，那一份單獨重試（它在頁上的舊內容怎麼處理，見本節最後的未決）。整批一起失敗的話，一份壞文件會讓同一頁的其他文件永遠不被提供 | `test_reference_composite.py::test_a_document_whose_content_is_always_refused_is_given_up_and_the_others_are_written` |
| 建議 | 平台的問題（連線錯誤、`5xx`、憑證或權限的拒絕）不算那份文件的錯：整批重試，不計入它的次數。`503 CONTENT_MISSING` 除外：它是那份文件的內容遺失，照下一列 | §6.1、§3.11；`test_reference_composite.py::test_a_content_read_refused_with_403_fails_the_run_without_counting_against_the_document`。**做法：** reference projection 只有內容讀取的 `404`、`410`、`CONTENT_MISSING` 算那份文件的 |
| 義務 | 單獨重試要有次數上限（退避是建議）；用完之後回報 `failed` 並停止，那份文件有新事件時重新開始。平台在 attempt 是最新的 Source Revision、而 serving 的 Build 沒提供它時顯示 `processing_failed`（§3.13）。`CONTENT_MISSING` 不重試（§3.11） | 規格 §7.2、§5.9；DR C4；`test_reference_composite.py::test_a_refused_document_is_tried_again_after_a_backoff_that_doubles`、`::test_a_document_whose_content_storage_lost_is_given_up_at_once`。**做法：** 退避 `retry_s × 2^次數`，最多 5 次；`kp_projection_given_up_total{reason}` |
| 事實（未驗證） | 平台沒有「叫某個 projection 重做某一份文件」的操作 | 依 `kp_admission/api.py` 的路由與 `kp-admission` 的指令確認；沒有測試 |
| 事實 | 你沒救回來時，平台的保險是整個 Build 的修復，不針對單一文件：`PENDING_MAX`（§3.3）、heartbeat 的 digest（§3.5、§3.6）、cursor 過期後的 bootstrap（§3.2）。digest 與 view 只讓平台的鏡像符合你的儲存，不把頁寫回；頁壞了要你自己重新生成（§3.6 最後） | `test_reference_composite.py::test_a_tampered_product_is_repaired_by_the_next_heartbeat_with_a_row_per_document`、`::test_an_expired_cursor_bootstraps_again_and_removes_a_member_deleted_meanwhile` |

**限制**

- **`latest_only` 與 mini-batch。** 一頁有任何來源在等時，它是 `stale`（照你對 `stale` 的定義），`latest_only` 會把整頁排除：每份文件進來後最久 T 秒，重試期間也是。放棄一份文件之後頁面不再是 `stale`，但那份文件停在舊版本。這是你定義 `stale` 時要選的。`test_reference_composite.py::test_a_product_is_one_result_matched_across_its_documents_quoting_no_disputed_block`。
- **一個 Build 涵蓋整個 projection。** 重建一個 Resource 的頁是在 serving 的 Build 裡逐頁 commit，沒有以 Resource 為單位的切換（DR §4、B4）。
- **reference projection 的做法的限制**（你的實作可能不同）：有文件在等時，候選 Build 的切換與一次 Source 的 reconcile 都不會結束，文件不停進來、從不停滿 T 的話，候選 Build 不會切換；到期的批次要等 route 的積壓清完才跑；批次重讀現況時不帶 `at_least`，靠的是 route 那次讀取已經越過事件。
- **模擬驗不到的：** 真的 LLM 生成時間與成本；一份文件被多頁引用（§12.1）。

**未決**

- **2026-12-06（[ADR-0018](../adr/0018-platform-holds-handoff-state-thin-projection-side.md)，尚未設計與實作）：** 以下兩點都有裁決了。一個 Resource 的所有頁要不要一次換新，是 Wiki 團隊自己的產品選擇，契約不規定。重試中的文件採 (b)：重新生成的頁保留它的舊內容（用你自己存的那一份），它的那一列維持 `failed` 或 `waiting`，直到新版本寫成功；已刪除的文件不適用，不能回到頁上。
- **正式的 LLM-Wiki 需不需要整個 bundle（一個 Resource 的所有頁）一次換新。** 現在的契約沒有以 Resource 為單位的切換（規格 §7.4：每個 projection 同時只有一個 serving 的 Build），本節照它寫；使用者還沒有裁決。DR D1 的「deleting an empty Resource retires its Wiki Build」暗示每個 Resource 一個 Build；本文以規格為準（見開頭的狀態），規格只有整個 projection 的 Build。
- **重試中的文件，舊內容留不留在重新生成的頁上**（[#313](https://github.com/davidlinnnn/data-ingestion/issues/313)）。(a) 不留：重新生成的頁不含它；沒有其他頁含它時才對它報 `removed`（§12.1 多頁共用來源）；守住 DR B5 的字面（寫入的 revision 等於現行版本），代價是它在重試期間 `not_ready`，而且一次暫時的讀取失敗就讓它從頁上消失。(b) 留：它原本的 `included` 事實不動（這次若已經登記它，照 §3.3 當放棄的寫入回報）；頁面照常，但重新生成等於再寫一次不是現行、沒登記的 revision，要裁決這算不算 B5 的寫入。reference projection 一份文件一列、重寫時不動那一列，所以不必選。

### 12.3 義務檢查表

**2026-12-06（[ADR-0018](../adr/0018-platform-holds-handoff-state-thin-projection-side.md)，已設計並模擬（#406），尚未寫進規格與實作（#408））：** 本表有幾條會被取代，見文首 2026-12-06 的註記：第 1、8、10、16、48 條，以及「heartbeat 與 repair view」、「Build」、「平台遺失寫入、cursor 倒回」三組（第 19 到 37 條）裡關於 heartbeat、repair view、Build 與恢復順序的義務；讀 feed、cursor 與 bootstrap 的義務（第 2、3、4、6、9、23、30 條）也會被取代：projection 不再讀 Change Feed、不保存讀取位置，改成向平台要還欠著的文件（F3）。新協定寫進規格之前，本表仍是平台現在的義務，照本表做。

做完一個 projection 之後逐條對照。每條連到說明它的那一節，那一節有完整的「什麼時候做、平台怎麼回、失敗怎麼辦」；本表只列義務本身、要持久化的狀態與回報時機。「驗證」欄的測試都在 `tests/admission/`，沒有測試的標**未驗證**。

**讀 feed 與 reconcile**

| # | 義務 | 要持久化的狀態 | 回報時機 | 說明 | 來源 | 驗證 |
|---|---|---|---|---|---|---|
| 1 | 一個 projection 一個 reader；每個事件交給每個沒退役的 Build（含 `retained` 與候選） | — | — | §3.1 | DR A7、D2 | `test_reference_builds.py::test_a_retained_build_follows_the_feed_and_a_rollback_serves_what_changed_meanwhile` |
| 2 | 事件的結果持久化之後，cursor 才往前存與回報；每次讀都回報，空頁也是 | cursor | 每讀一頁之後 | §3.1 | DR A3 | `test_reference_projection.py::test_the_cursor_is_reported_without_new_events_and_lag_is_measured`、`::test_a_restarted_reader_continues_from_its_saved_position` |
| 3 | `409 CURSOR_BACKWARDS` 時從自己的 cursor 繼續讀 | — | — | §3.1 | DR A3 | `test_feed_api.py::test_a_cursor_report_that_steps_back_gets_409_with_the_platform_position` |
| 4 | 不用 feed 位置當事件的識別或去重 | — | — | §3.1 | [canonical persistence 設計 §7.2](knowledge-platform-canonical-persistence.md#72-還原之後的語意) | 未驗證 |
| 5 | `narrowing` 先處理，在清理時限（10 分鐘）內從查詢結果消失；`background` 不擋另外兩種 | — | — | §3.1、§12.2 | DR A3、ADR-0014 | `test_reference_projection.py::test_a_general_worker_takes_a_deletion_before_the_updates_queued_ahead_of_it`、`::test_a_deletion_is_handled_while_an_update_holds_the_only_general_worker` |
| 6 | 每個帶 `document_uid` 的事件（認不認得 kind 都一樣）收斂成一次 reconcile，用事件的位置當 `at_least` 讀現況；`404 DOCUMENT_NOT_FOUND` 當成刪除 | — | — | §3.2 | DR A2、A3、A6；404 的規則是 §3.2（讀取的契約即本文，§11） | `test_feed_api.py::test_document_state_answers_its_fields_404_for_an_unknown_uid_and_503_when_behind`（平台端）、`test_reference_projection.py::test_an_unknown_kind_with_a_document_is_reconciled_and_one_without_is_skipped`、`::test_a_backlog_of_one_document_runs_once_whatever_the_order_of_its_events` |
| 7 | 同一份文件同一時間只有一個寫入（含含它的頁的重寫）；期間來的事件在之後再跑一次，不丟 | — | — | §3.2、§12.1 | DR A9 | `test_reference_projection.py::test_coalescing_never_loses_a_deletion_and_an_event_during_a_run_runs_again`、`test_reference_composite.py::test_a_document_arriving_during_its_products_run_waits_for_it_and_then_runs_once` |
| 8 | 文件只在 `active`、有 `current`、而且它的 Source 的 profile 開了這個 projection 時留在儲存；profile 沒開的 Source 什麼都不留 | 每個儲存項目的 Source | — | §3.2 | DR B1、D1；[#280 的裁決 A1](https://github.com/davidlinnnn/data-ingestion/issues/280#issuecomment-7135959272) | `test_reference_builds.py::test_a_source_that_stops_listing_the_projection_has_its_documents_removed`、`test_minimal_projection.py::test_a_document_of_a_source_whose_profile_lacks_the_projection_is_not_stored` |
| 9 | bootstrap（新 Build、`410 CURSOR_EXPIRED`）：先記 feed 頭，再列舉每個開了這個 projection 的 Source，最後 reconcile 儲存裡有、列舉沒列出的（R-a） | 每個儲存項目的 Source | — | §3.2 | DR A4 | `test_feed_api.py::test_a_projection_paused_beyond_retention_is_consistent_again_after_bootstrap`、`test_reference_composite.py::test_an_expired_cursor_bootstraps_again_and_removes_a_member_deleted_meanwhile` |
| 10 | 一個 Source 的 reconcile 跑完之後，回報 backfill（**建議：** 以 serving 的 Build 為準，候選 Build 讀完的 Source 等它切換之後才回報） | 讀完、還沒回報的 `(source_id, profile_seq)`，回報後才清掉 | serving 的 Build 讀完每個 Source 之後；啟動時補送 | §3.8 | 規格 §7.4 Backfill、§7.1；DR B1 | `test_reference_builds.py::test_a_projection_added_to_a_profile_later_backfills_and_counts_only_after_its_report`、`::test_a_backfill_report_that_fails_is_sent_again` |

**登記、寫入與事實**

| # | 義務 | 要持久化的狀態 | 回報時機 | 說明 | 來源 | 驗證 |
|---|---|---|---|---|---|---|
| 11 | 寫入儲存之前先登記；一次登記只放一次寫入的事實（一頁的每個來源） | 登記（key、revision、`fact_version`），送出**之前**存 | 每次寫入之前 | §3.3、§12.1 | DR §5.2、B5 | `test_serving.py::test_a_registration_passes_the_check_or_records_nothing`、`test_reference_composite.py::test_sc18_a_rebuild_registered_with_a_deleted_document_writes_nothing_then_drops_it` |
| 12 | `SUPERSEDED`、`FENCED`：不寫，登記裡的每個 key 用新的 `fact_version` 回報儲存實際有的 | — | 收到拒絕之後 | §3.3 | 規格 §7.4 Facts | `test_serving.py::test_an_abandoned_write_over_a_served_revision_reports_what_the_store_holds`、`test_reference_projection.py::test_a_registration_recorded_before_a_deletion_is_reported_removed_after_superseded` |
| 13 | 重啟後，每筆還在的登記要不做完寫入，要不當放棄的寫入回報；一次寫入（登記到確認）遠小於 `PENDING_MAX` | 登記 | 啟動時 | §3.3 | 規格 §7.4 Facts、Repairs and heartbeats | `test_reference_composite.py::test_documents_waiting_across_a_crash_in_their_mini_batch_are_all_written_after_it` |
| 14 | 寫入後回報 `included`、移除後回報 `removed`，各用**新的** `fact_version` | 待送的事實（含 `issued_at`），被接受前不刪 | 每次寫入或移除之後 | §3.4 | DR C2；規格 §7.4 Facts | `test_serving.py::test_the_highest_fact_version_wins_and_a_removed_fact_ends_serving` |
| 15 | `fact_version` 在 Build 內只增不減、永不重用；分配與記下「給了誰」同一個交易 | 分配過的最大 `fact_version`；每個儲存項目最後回報的版本 | — | §3.4 | DR C2 | `test_serving.py::test_a_registration_naming_a_key_twice_keeps_its_highest_version` |
| 16 | 一筆回報從 `issued_at` 起 24 小時送不成功就不再送，改送 repair view；`fenced` 列出的 key 不再送 | — | — | §3.4、§3.6 | 規格 §7.4 Repair views | `test_reference_repair.py::test_a_fact_unsent_for_24_hours_is_not_sent_again_and_a_view_restates_it`、`test_serving.py::test_an_old_report_after_a_tombstone_expired_is_fenced` |
| 17 | 合成產物：每個來源一筆事實；一頁最多 1000 個來源，超過就明確失敗，不只登記一部分 | 每頁的來源清單 | — | §12.1 | 規格 §7.4 Facts；DR B5 R-b；使用者 2026-12-02 的裁決 | `test_reference_composite.py::test_two_documents_of_a_resource_register_at_once_and_are_both_included_and_ready`、`::test_a_product_above_the_registration_limit_fails_before_registering_and_still_removes` |
| 18 | 合成產物：`removed` 在頁面不再含那份文件的內容之後才回報；多頁共用一個來源時，最後一頁不再含它才報；heartbeat 與 view 每個 key 一筆 | — | 頁面重新生成或刪除之後 | §12.1 | DR B5；ADR-0014；§3.4、§3.5 | 未驗證 |

**heartbeat 與 repair view**

| # | 義務 | 要持久化的狀態 | 回報時機 | 說明 | 來源 | 驗證 |
|---|---|---|---|---|---|---|
| 19 | 每個沒退役的 Build 送 heartbeat，間隔小於 `update_interval_s`；計算時這個 Build 沒有回報在途中 | — | 定期 | §3.5 | 規格 §7.4 Liveness、Repairs and heartbeats | `test_reference_builds.py::test_every_build_not_retired_sends_a_heartbeat_while_building_and_retained`、`test_reference_projection.py::test_a_heartbeat_waits_for_a_report_in_flight` |
| 20 | 任何回應的 `repair_requested` 不是 `null`，就送 repair view | — | 收到要求之後 | §3.5、§3.6 | 規格 §7.4 Repair views | `test_minimal_projection.py::test_a_heartbeat_that_does_not_match_is_answered_by_a_repair_view`、`test_reference_repair.py::test_a_tampered_store_is_repaired_by_the_next_heartbeat` |
| 21 | view 從一致的快照取（拍的時候沒有 `fact_version` 在分配途中）；每個 Build 同一時間最多一份 view 在傳送；`VIEW_DISCARDED` 是 `expired`、`fenced`、`writes_lost` 時重拍，用新的 `view_id` | — | — | §3.6 | DR §5.4 | `test_reference_repair.py::test_a_capture_waits_for_every_report_window_open_so_no_version_is_in_flight`、`::test_a_superseded_view_sends_no_more_pages_and_the_next_heartbeat_answers_the_request` |
| 22 | 切換成 `serving` 之前送一份 view | — | 每次切換之前 | §3.6 | DR §5.4（平台不檢查） | `test_reference_repair.py::test_a_view_is_sent_once_before_a_switch_and_not_again_when_the_switch_is_retried` |

**Build**

| # | 義務 | 要持久化的狀態 | 回報時機 | 說明 | 來源 | 驗證 |
|---|---|---|---|---|---|---|
| 23 | 新 Build 先定下 feed 起點再列舉，從 canonical 讀，不從舊 Build 複製 | 起點 | 第一次 `building` | §3.7、§3.2 | DR D2、A4 | `test_reference_builds.py::test_a_new_build_reads_everything_from_a_fixed_start_switches_and_readiness_follows_it` |
| 24 | 切換前自己檢查 gate，寫明 `replaces`；`GATE_FAILED` 後依 gate 等待再送 | — | 追上 feed、送完 view 之後 | §3.7 | DR D2；規格 §7.4 Builds | `test_reference_builds.py::test_a_switch_refused_as_behind_the_feed_is_tried_again_once_caught_up`、`::test_a_switch_refused_for_a_document_deleted_meanwhile_is_tried_again_and_succeeds` |
| 25 | 每次切換**送出之前**記下：`switch_seq`、`replaces`、證據與切換時的 feed 位置、`approval_ref`、`evidence_ref` | 切換紀錄 | 切換之前 | §3.7、§3.10 | DR D2；規格 §7.4 | `test_reference_projection.py::test_a_switch_sent_but_not_recorded_before_a_crash_is_sent_again_with_its_number` |
| 26 | 被取代的 Build（`retained`）繼續讀 feed、送 heartbeat | — | — | §3.7 | DR D2 | `test_reference_builds.py::test_a_retained_build_follows_the_feed_and_a_rollback_serves_what_changed_meanwhile` |
| 27 | Build 的資料清掉、查詢再也找不到之後才報 `retired`；之後不再送它的任何回報 | 每個 Build 的狀態 | 清掉資料之後 | §3.7 | DR §4 | `test_reference_builds.py::test_a_retained_build_is_retired_when_its_retention_ends_and_is_never_reported_again`、`::test_a_second_candidate_replaces_the_first_whose_data_is_cleared_and_retired` |
| 28 | 版面（例如換成合成產物）改變時開新 Build | — | — | §12.1 | DR B4 | `test_reference_composite.py::test_a_composite_build_over_documents_already_served_backfills_by_product_and_switches` |

**平台遺失寫入、cursor 倒回**

| # | 義務 | 要持久化的狀態 | 回報時機 | 說明 | 來源 | 驗證 |
|---|---|---|---|---|---|---|
| 29 | `writes_lost` 或回報得到 `404` 時，照順序恢復：報 `building` → 送新拍的 view → 依序重送切換 → 才報 `retired` → 重送 backfill | 每個 Build 的狀態與切換紀錄 | 收到之後 | §3.9 | 規格 §7.4 Lost writes | `test_reference_repair.py::test_after_lost_writes_the_builds_are_put_back_in_order_and_readiness_returns`、`::test_retiring_before_the_switch_is_sent_again_fails_the_replaces_gate` |
| 30 | cursor 回報得到 `400`（比 feed 新）就停止讀 feed，重啟也不自己恢復；照平台維運者的指示倒回，指示只套用一次 | 停止的狀態；已套用的倒回 | — | §3.9 | [canonical persistence 設計 §7.2](knowledge-platform-canonical-persistence.md#72-還原之後的語意) | `test_reference_repair.py::test_a_refused_old_cursor_stops_the_reader_until_a_reset_even_across_a_restart`、`::test_a_cursor_reset_from_the_settings_rewinds_once_and_a_replay_changes_nothing` |

**自己的資料庫遺失或還原**（規格 §7.4 A projection's own database lost or restored）

| # | 義務 | 要持久化的狀態 | 回報時機 | 說明 | 來源 | 驗證 |
|---|---|---|---|---|---|---|
| 31 | 每次啟動、送任何回報之前，讀回 Build（`GET /report/v1/builds`）和資料庫比對 | — | 啟動時 | §3.10 | 規格 §7.4 | `test_reference_rebuild.py::test_a_recreated_database_asked_for_the_build_the_platform_holds_sends_nothing` |
| 32 | 被要求 serve 的 Build 在四種情況下不再用，改開新 Build：平台列它 `retired`；平台有、資料庫沒有；資料庫遺失了它的切換或事實；它有比資料庫記錄的都高的切換（除非它還是候選） | — | 啟動時 | §3.10 | 規格 §7.4；DR B4 | `test_reference_rebuild.py::test_a_database_asked_for_a_build_the_platform_retired_sends_nothing`、`::test_a_restored_database_rebuilds_in_a_new_build` |
| 33 | 新的切換與事實的編號高於平台列出的每一個 `switch_seq` 與 `fact_version`；和平台比的是你的計數器，不是存著的事實 | 從不重複發號的計數器 | — | §3.10 | 規格 §7.4 | `test_reference_rebuild.py::test_a_restore_that_lost_only_facts_numbered_below_its_sequence_goes_on_safely` |
| 34 | repair view 的 `watermark` 不低於平台列出的那個 Build 的 `fact_version` | — | — | §3.10 | 規格 §7.4 | 未驗證 |
| 35 | 平台有、資料庫沒有、沒退役的 Build（serving 的也算），在它留在資料庫外的資料清掉之後報 `retired`；在啟動時，或進行中的遺失寫入恢復結束時 | — | 啟動時 | §3.10 | 規格 §7.4；[#293 的裁決](https://github.com/davidlinnnn/data-ingestion/issues/293#issuecomment-7309294668) | `test_reference_rebuild.py::test_a_recreated_database_rebuilds_in_a_new_build_once_the_lost_ones_are_retired` |
| 36 | 資料存在資料庫之外時，heartbeat 與 view 從那份資料算 | — | — | §3.10 | 規格 §7.4 | 未驗證（reference projection 的資料都在資料庫裡） |
| 37 | 重建或還原資料庫之前先停掉 projection（含查詢端）；還原之後讀到 feed 頭、除了候選 Build 的工作之外都做完時，讓平台維運者知道（例如一個 metric）；在那之前查詢端不開 | — | — | §3.10 | 規格 §7.4 | `test_reference_rebuild.py::test_content_deleted_after_the_restore_point_is_removed_once_the_reader_caught_up` |

**內容、查詢與 attempt**

| # | 義務 | 要持久化的狀態 | 回報時機 | 說明 | 來源 | 驗證 |
|---|---|---|---|---|---|---|
| 38 | 檢查內容的長度與 `X-Content-SHA256`；`CONTENT_MISSING` 放棄這次寫入，不迴圈重試 | — | — | §3.11 | 規格 §5.9 | `test_minimal_projection.py::test_content_storage_lost_abandons_the_write_without_waiting_out_retry_after`、`test_reference_projection.py::test_content_storage_lost_is_reported_failed_and_not_read_again_until_an_event` |
| 39 | 產品守內容義務：enrichment 帶狀態與來源位置、表格狀態到達結果、已知限制到達引用、原文與生成內容分得開；讀表規則：`disputed` 表格不顯示數值，`unverified` 表格只連同狀態與表格的 `ref` 引用，`verified` 開放前不從表格推出比較或結論；`markdown` 當不可信的輸入呈現，換掉帶 `parent` 的區塊時保留縮排，略過不認得的 locator `kind` | — | — | §3.11 | DR E1；內容規格 §3.2、§3.3（Reading a table）、§3.5、§7 | `test_reference_query.py::test_a_snippet_withholds_disputed_formulas_and_tables_but_the_search_matches_them`、`::test_a_result_carries_the_status_of_each_table_it_may_quote`（#298 的兩種錯表型態）；不推出比較、`markdown`、縮排與 `kind` 四項**未驗證** |
| 40 | 每次查詢呼叫 `list_resources` 讀完所有頁；讀單一文件或 Wiki 頁時對它所屬的 Resource 呼叫 `check`，`allow` 才給；`200` 以外一律不給內容；拒絕和不存在對使用者長得一樣；判定不跨使用者快取；其餘見授權指南 §5 | — | — | §3.12 | 授權指南 §5 | `test_reference_query.py::test_every_page_of_the_list_is_read_including_after_an_empty_page`、`::test_no_decision_gives_no_content` |
| 41 | 一頁的來源都在同一個 Resource，不跨 Resource 合成 | 每頁的來源清單與它所屬的 Resource | — | §12.1 | ADR-0007；授權指南 §3.4 | 未驗證 |
| 42 | 查詢結果帶 `document_uid`、提供中的 Source Revision 與它的時間、stale 標記；支援 `latest_only`。合成產物對每個來源都給 | — | — | §12.1 | DR E4、B6 | `test_reference_query.py::test_a_result_names_its_served_revision_and_latest_only_leaves_out_a_stale_one`、`test_reference_composite.py::test_a_product_is_one_result_matched_across_its_documents_quoting_no_disputed_block` |
| 43 | attempt 回報：每個單位的 `attempt_no` 持久分配、只增不減；登記被拒、結果丟掉時報 `failed`（例如 `SUPERSEDED`） | 每個單位的 `attempt_no` | 每次嘗試的開始與結束 | §3.13 | 規格 §7.4 Attempts；DR C4 | `test_serving.py::test_a_unit_takes_the_reports_of_its_highest_attempt_in_seq_order` |
| 44 | attempt 回報的 `source_revision_id` 是那個 attempt 真正的 Source Revision | — | — | §12.2 | 推論自規格 §7.2 | 未驗證 |

**mini-batch**（只在湊批時）

| # | 義務 | 要持久化的狀態 | 回報時機 | 說明 | 來源 | 驗證 |
|---|---|---|---|---|---|---|
| 45 | 事件進了可持久的佇列之後，cursor 才往前；批次開始時重讀每份文件的現況 | 佇列 | cursor 在佇列持久化之後 | §12.2 | DR A3、B5 | `test_reference_composite.py::test_documents_waiting_across_a_crash_in_their_mini_batch_are_all_written_after_it` |
| 46 | N 與 T 都要有，T 小於 `start_deadline_s`；刪除與改綁出去不等 | 每份文件開始等的時間 | — | §12.2 | 規格 §7.2；DR A3；ADR-0014 | `test_reference_composite.py::test_a_mini_batch_starts_at_n_documents_or_once_the_oldest_waited_t`、`::test_a_document_deleted_from_a_product_is_removed_without_waiting_for_a_mini_batch` |
| 47 | 文件開始等待時回報 `pending` 的 attempt；生成期間每個 `update_interval_s` 內有一筆回報（後者未驗證） | `attempt_no` | 進佇列時；生成期間 | §12.2 | 規格 §7.2 | `test_reference_composite.py::test_a_document_waiting_past_the_start_deadline_is_progress_stalled_on_the_projection` |
| 48 | 單獨重試有次數上限（退避是建議），用完報 `failed` | 每份文件的重試次數 | 放棄時 | §12.2 | 規格 §7.2；DR C4 | `test_reference_composite.py::test_a_refused_document_is_tried_again_after_a_backoff_that_doubles` |

**平台端的測試。** `test_serving.py`、`test_feed_api.py` 的測試證明平台怎麼回，不證明 owner 做到了；其他測試跑的是 reference projection 或最小範例。

**退場。** projection 要停用時，每個 Build 都報 `retired` 之後才請平台維運者移除它的登記（§5.2）。

**為什麼有些交接的項目不在表裡，或類別和交接不同。** mini-batch 草稿裡「自己的等待指標」「平台不重送」「一份失敗不重做整批」，交接寫成義務，本節寫成建議或事實：契約沒有對應的條文。 reference projection 在 heartbeat 裡送 view、只在程序內知道「有 view 在傳送」、以及它的表格與環境變數，都是**做法**，契約不要求；跨多次切換的遺失寫入恢復還不完整，見 §3.9 與 [#294](https://github.com/davidlinnnn/data-ingestion/issues/294)。
