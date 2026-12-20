# Knowledge Platform projection owner 指南

**類型：Contract companion。日期：2026-12-10。狀態：協定已寫進規格；平台的紀錄、呼叫與宣告、SDK 的 client、讀紀錄的 readiness 與刪除判定都已實作，projection 的呼叫只有這套協定；Source 看到的 `process` request 的列與結清（#332）、文件的 readiness 新值與路由（#333）、刪除的狀態與 `delete` request 的列（#334）已實作（第三部分〈現況〉）。保留的交付（kept offer，2026-12-09 的裁決，#485）已實作（#520），真的 api 與 `FakePlatform` 都是。**
本文是新的 projection owner 指南（#416）。它解釋
[admission 規格](knowledge-platform-admission-spec.md) §7.4 的 handoff 協定，以及 SDK
`kp_sdk.handoff` 怎麼用。本文不另立契約：**本文與規格不同的地方，以規格為準。** 實作分在幾張票：
#412 建平台的紀錄、四個呼叫與宣告，#413 建 SDK 對真的 api 的 client，#414 讓 readiness（每個 projection serve 哪一版）
與刪除判定讀紀錄、reference projection 用 SDK，#415 讓 projection 的呼叫只有這套協定（四張都在 2026-12-07
完成）；Source 看到的新狀態裡，`process` request 的列與結清由 #332 在 2026-12-07 建好，文件的 readiness 新值
與路由由 #333 在 2026-12-08 建好，刪除的狀態與 `delete` request 的列由 #334 在同一天建好；rebind 的兩筆紀錄是 #205 的事；規格 §7.4 原本未定的
四點由 #433 在 2026-12-07 定下，它也放寬了 G2 的規則（讀內容失敗回報的原因）；本文把每一點寫在它所屬的地方。

本文講 handoff。handoff 以外 owner 還要讀的：讀到的內容怎麼解讀，在
[Canonical content 規格](knowledge-platform-canonical-content-spec.md)（第三部分〈讀到的內容〉列出要注意的地方）；查詢端對讀者的授權，在[授權指南](knowledge-platform-authorization-guide.md)的 `check` 與 `list_resources`（SDK 的 `ProjectionClient.readable` 包裝後者；SDK 沒有 `check`，要用時直接呼叫授權指南的路由）；警示送給誰、restore 演練這些部署與維運的事，是 #78 的。

舊的 owner 指南描述被 [ADR-0018](../adr/0018-platform-holds-handoff-state-thin-projection-side.md)
取代的協定，已撤回：[2026-12-06 撤回前的最後一版](https://github.com/davidlinnnn/data-ingestion/blob/15cbfb73df25484e26f1f03273a03db898c6726e/docs/design/knowledge-platform-projection-owner-guide.md)。

本文分三部分。第一部分講設計，給第一次看到它的人。第二部分是狀態機：每個機器先有表格，每一列附規格的
句子，圖只照表格畫。第三部分是 SDK：介面、義務、兩個範例、記憶體裡的平台、名稱對照與現況，最後一節〈上線須知〉講接上真的平台實例要做的事。

引用的寫法：「§7.4 Offers」指規格 §7.4 裡粗體標題 **Offers.** 那一段；「」裡是規格或 ADR 的原文；
A1、B2、F8、G1 這類代號是 ADR-0018 的裁決。規格沒有定的地方，本文一律寫 **規格未定**，不自己補規則；
平台今天有一種做法時另外寫出來，標明它不是契約。

## 第一部分：handoff 設計

### 一段話說完

平台記住每個 projection 該持有什麼、已經 ack 了什麼。projection 向平台要欠它的文件，做自己的工作，
在每次寫入自己的儲存之前問平台一次這個寫入還能不能落地，寫入，然後回報。回報就是 ack。沒有 ack 的
文件，平台會再交。projection 不存讀取位置、不存帳本、不存計數器（§7.4 開頭，A1、F3）。

如果你熟 Temporal：平台的角色像一個 task queue 加上它的 ack，只是狀態存在平台自己的資料庫，沒有
broker（A3）。你的 workflow 用 activity 呼叫平台的四個呼叫；Temporal 的重試是第一層，平台的再交是
Temporal 也救不回來時的後備（B4）。

### 誰保存什麼

| 平台保存 | projection 保存 |
|---|---|
| 每個（projection、Document、Resource）一筆 handoff 紀錄：target、`seq`、generation、最後放行的寫入、最後的 ack、Served、目前的交付（§7.4 The record） | 自己的儲存（搜尋索引、Wiki 頁），以及它為切換或退回保留的資料副本 |
| 每個 projection 的目前 generation、已套用的宣告、最後一次 `take` 的時間 | 沒有讀取位置、沒有 handoff 的帳本或計數器 |
| 每份文件的 readiness 與它上次變化的時刻 `since`（§7.4 Readiness changes） | 自己的工作佇列、湊批、平行度（D3；ADR-0018「The unit and the parallelism are the projection's」） |

平台不知道 projection 有幾份資料副本：沒有呼叫指名一份副本，也沒有切換、保留或退役副本的呼叫（C0）。

### 用到的詞

平台的詞（CONTEXT.md）：

- **Source**：送文件進平台的一方，通常是一個知識管理應用；它也管理自己的 Resource。
- **Document**：Source 送來的一份邏輯文件，內容會隨時間改變；Source 用自己的 `document_id` 識別它，平台
  給它 `document_uid`。刪除後同一個 `document_id` 再送，是一份新的 Document。
- **Resource**：授權的範圍；每份文件綁在一個 Resource 上，讀者能不能看由 Resource 決定。**rebind** 是把
  文件移到另一個 Resource；pilot 沒有 rebind（§8）。
- **Source Revision**：Source 送來的一份文件內容的一次觀察（主檔與依賴）。
- **Canonical Revision**：平台從一個 Source Revision 處理出來、被接受後不再改變的內容版本；projection
  讀的就是它（§5.9）。
- **canonical processing**：把 Source Revision 處理成 Canonical Revision 的平台 pipeline。它用 §7.3 的路由
  回報，和 projection 的 handoff 是兩套。
- **Canonical Acceptance**：一個候選結果被接受、成為文件目前 Canonical Revision 的那一刻，在平台資料庫的
  一個交易裡發生。
- **撤回的版本**：平台撤回的一個 Processing Profile 版本（Processing Profile 是處理一種格式的方法組合，
  有版本）。用它做出的修訂，平台重新處理（§3、§9）。
- **pilot、v1、TEST**：規格的範圍詞。pilot 是規格現在涵蓋的第一次上線，「pilot 沒有 rebind」表示規格把它
  排在 pilot 之後；v1 是這一版契約，「v1 不清除」表示這一版沒有那個功能；TEST 是測試環境。
- **Knowledge Profile**：Source 層級的設定，列出這個 Source 的文件要進哪些 projection。平台依它決定交給
  哪些 projection（E5），owner 不需要讀它。
- **`enforce`**：平台每分鐘跑一次的 CronJob `kp-admission enforce`，判定刪除是否完成（§8）。
- **summary**：`GET /handoff/v1/summary`，團隊查自己 projection 的狀況：各類欠著的筆數（`owed`，分
  `removal`、`update`、`redo`、`bulk`）、`raising`（一個已記下的 Knowledge Profile 變更或 Redo 還沒走到的
  文件數；走到之前，紀錄不會變的文件也算在內，例如一個 Source 為別的 projection 改了 Knowledge Profile）、
  `reset_pending`（上次 Reset 時已經存在、之後還沒 ack 的紀錄數）、`redo_pending`（上次 Redo 走到、之後
  還沒 ack 的紀錄數，不論以哪種 `kind` 交付）、`redo_count`（現在宣告 Redo 會影響的筆數）、`stopped`（平台已經停止交付的紀錄數，見下面的〈失敗的上限〉）、已套用的宣告編號、登記的值（`max_failed_reports` 是生效的值，沒登記時是 8）（§7.4 Declarations）。
- **查詢端**：projection 對讀者提供搜尋或頁面的那一側。關閉與開放查詢端是團隊自己的動作（§7.4
  Declarations）。

handoff 的詞（§7.4）：

- **target**：projection 現在該持有什麼，由平台從目前狀態算出：文件沒被刪除、綁在這筆紀錄的
  Resource、有目前的 Canonical Revision、而且 Source 的 Knowledge Profile 指名這個 projection 時，是那個
  Canonical Revision；否則是 nothing（§7.4 The record，E5）。target 是 nothing 而 projection 可能還持有
  時，欠的是一個移除。
- **raise**：平台在 target 改變、或團隊宣告 Redo 時，把紀錄的 `seq` 加一，並存下對應的 target。
- **`seq`**：ack 用它排序，不用版本排序：target 從 A 變 B 再變回 A 會有三個號碼，第一個 A 晚到的 ack
  會被拒（#406 ABA）。
- **generation**：每次 Reset 產生一個新的隨機值。比目前 generation 舊的紀錄算作被 reset。注意：規格
  §5.6 另有一個「generation」，指同一個 `document_id` 刪除後重送產生的新文件；兩者無關。
- **offer（交付）與 token**：`take` 交出的一份工作；token 是不透明字串，owner 原樣交回。
- **due time**：一份交付等回報的期限。`take` 時是現在加上 `wait_s`（移除是 `removal_wait_s`），被接受的
  `working` 把它移到現在加上同一個值；過了 due time 沒有回報，交付結束（§7.4 Still working、Silence）。
- **kept offer（保留的交付）與 keep end（保留期限）**：一份還沒 `confirm` 的交付，在同一份文件
  出了更新的 Source Revision 時不結束，叫保留的交付。登記的 `wait_s` 在保留期間沒有改時，它最晚到 keep end 為止：第一次保留的時刻（新版的
  Canonical 被接受、成為 target 的時刻）加上 `wait_s`；`working` 延不過它（§7.4 Kept offers 的 The keep end；下面〈處理期間
  出了新版：保留的交付〉）。
- **confirm 與 write window**：寫入前的確認；答 `write` 時打開這筆紀錄的 write window，寫入要在裡面
  落地，否則放棄。`write` 帶 `write_within_s`：window 剩下的整數秒，無條件捨去；`0` 表示不到 1 秒，
  owner 放棄寫入（§7.4 Confirmations）。
- **ack（acknowledgement）**：一個被接受的 `done`（或 `skipped`）。
- **owed（欠著）**與 **possibly held（可能持有）**：由紀錄算出的兩個值，定義在第二部分 a 節。刪除判定
  只看 possibly held。
- **Served**：最後一個寫入 `done` 的版本；Source 看到的「serve」讀它。
- **儲存**：團隊自己的資料（搜尋索引、Wiki 頁與它們的資料庫）。本文單說「資料庫」或「平台資料庫」時，
  指平台自己的資料庫。

### 總覽

```mermaid
flowchart LR
  S[Source] -->|submit and delete| API
  subgraph PLATFORM[platform]
    API[api] --- DB[(handoff records)]
  end
  subgraph OWNER[owner team]
    W[worker, Temporal activities] --> ST[(owner store)]
  end
  W -->|1 take| API
  W -->|2 read content| API
  W -->|3 confirm| API
  W -->|4 write| ST
  W -->|5 report| API
  API -->|rows, readiness, deleted| S
```

平台保存紀錄並回答四個呼叫；owner 的 worker 拉工作、讀內容、確認、寫自己的儲存、回報；Source 看到的
狀態從紀錄算出。

### 一份文件從 acceptance 到 acknowledged

1. Source 送出文件，canonical processing 產生一個 Canonical Revision 並被接受（Canonical Acceptance）。
2. 平台在同一個交易裡 raise 這份文件的紀錄：每個被指名的 projection 各一筆，target 是新的 Canonical
   Revision（§7.4 The record「A change of a single Document (Canonical Acceptance, a deletion, a rebind)
   raises its records in its own transaction」）。Knowledge Profile 的變更與 Redo 會影響很多文件，由
   CronJob `kp-admission declare` 一份文件一個交易地走過去。
3. 你的 worker 呼叫 `take`，拿到一個 offer：`token`、`document_uid`、`resource_id`、`action`（`write`）、
   `kind`（`update`）、`source_revision_id`、`canonical_revision_id`。移除先交，然後日常更新，最後是大量
   工作（C5）；同一類裡欠最久的先交（§7.4 Offers「within each, the record owed longest first」）。還欠著的
   紀錄再被 raise，並不是「變成欠著」，所以仍從它第一次變成欠著的時刻算（§7.4 The record 的 Marks
   「when it became owed」）。從這時開始算 `wait_s`。
4. worker 用 §5.9 的路由讀那一版的內容，做自己的工作。送 `working` 時平台多等一個 `wait_s`（處理期間出了
   新版時延不過 keep end，〈處理期間出了新版：保留的交付〉）；`stage` 與 `progress` 會出現在 Source 看到的列的 `details`（§5.5），`working` 沒帶的那一個清掉
   上一次的值（§7.4 Still working）。
5. 寫入之前，worker 呼叫 `confirm`。答 `write` 時帶 `write_within_s`：寫入的期限是**送出** `confirm` 的
   時刻加上它，所以回答慢只會讓期限變短；`0` 表示不到 1 秒，放棄寫入。
6. worker 在期限內寫入自己的儲存，或放棄寫入。
7. worker 回報 `done`。這是 ack：紀錄不再欠；Served 變成這一版；Source 看到的 `process` request 的列變成 `served`（#332，§5.5）；文件的
   readiness 重算。

刪除走同一條路：刪除被記下時，每筆紀錄的 `seq` 被 raise，target 變成 nothing；移除排在最前面交出；
worker 先 `confirm`（移除也要），在 write window 裡讓這份文件在那個 Resource 底下查不到：刪掉，或先標記、
30 天內再實體刪除（〈團隊自己要做的〉）。然後回報 `done`。當沒有任何 projection 的
任何紀錄 possibly held，平台判定刪除完成，文件顯示 `deleted`（§8）。在那之前文件是 `deleting`，
`delete` request 是 `processing`；判定把它改成 `succeeded`（§8「The two columns move together」；#334，2026-12-08）。

第二部分 a 節是這條路的完整狀態表；b 節是一份交付從拿到到結束的每種結果。

### 「再交一次」是什麼意思

一筆還欠著的紀錄，在這些情況下會再交出（每次是新的 offer、新的 token，可能交給另一個 worker）：

| 情況 | 什麼時候再交 | 規格 |
|---|---|---|
| due time 到了沒有回報 | 算一次連續失敗，重試間隔過後 | §7.4 Silence |
| 回報 `failed` | k 次連續失敗後，不早於 30 秒 × 2^(k−1)，最多 1 小時（移除 5 分鐘）。同一個寫入的 target 第 `max_failed_reports` 次（預設 8）交付沒有成功（回報 `failed` 或沉默）時，平台停止交付它並發警示；移除沒有上限 | §7.4 Reports，B6 |
| write window 結束沒有回報 | 同 due time 到了；紀錄仍 possibly held | §7.4 Silence |
| 還沒 `confirm` 時，同一份文件出了更新的 Source Revision | 那份交付保留，紀錄不再交；它結束時（回報、沉默或到了 keep end）立刻交新版，不等重試間隔 | §7.4 Kept offers |
| 還沒 `confirm` 時 target 因為別的事變了：刪除、平台重跑、Knowledge Profile 變更，或 Redo；交付還沒被保留、被取代的修訂是撤回的版本做的時候，新版也算 | 立刻，帶最新的 target；舊 token 之後得到 `discard` | §7.4 Confirmations、Kept offers |
| 寫入已放行、window 還開著時 target 變了 | 那份交付結束；window 結束時再交，帶最新的 target，寫入的人沒回報也一樣 | §7.4 Confirmations |
| worker 停機期間 target 變了好幾次 | 只交一次，帶最新的 target | §7.4 Offers（F3） |
| 回報被 `refused` | 紀錄仍欠，照常再交 | §7.4 Reports |
| Reset | 全部，包含移除 | §7.4 Declarations |
| Redo | target 是版本的全部，以 `redo`（已經欠日常更新的也是；還剩的合併見〈兩個宣告〉）；不含移除 | §7.4 Declarations |

再交的意義：

- **一次只有一個寫入**，不是一次只有一個計算。等待時限到了而第一個 worker 還在做時，兩個 worker 可能
  計算同一份文件，只有一個被允許寫入（§7.4 When the platform is down or a call is lost，A2）。
- **舊的 token 不一定作廢。** 等待時限過了，舊持有者的 token 在 `seq` 與 generation 不變時仍可
  `confirm`；誰先問到 `write`，誰寫（第二部分 b7、c6）。`seq` 變了之後，只有保留的交付的 token 還能
  `confirm`。
- **再交的成本是一次讀自己的儲存。** 同一版再交而 `kind` 不是 `redo` 時，owner 讀到儲存已經有那一版，
  就不重做昂貴的工作，但**仍然先 `confirm` 再 `done`**（§7.4 Reports「A store that already holds the
  target still asks first, then reports」）。
- **`redo` 不跳過。** `redo` 來自宣告的 Redo，owner 不因為儲存已經有那一版就跳過（§7.4 Offers 的 `kind`）。

### 處理期間出了新版：保留的交付

這是 2026-12-09 的裁決（#485），規則在規格 §7.4 Kept offers，由 #520 實作；在那之前，任何讓 target 改變的事都讓
還沒 `confirm` 的交付結束，舊 token 得到 `discard`。證據分三種，規格逐條標明：
安全性來自 #478 的模型，Source 看到的來自 #514 在平台程式的試做上跑的情境，其餘由 #520 的測試驗證。

**規則。** 你拿走一份交付、還沒 `confirm`，這時同一份文件（同一個 Resource）出了更新的 Source Revision：

- 你手上的交付不結束，token 照樣有效。照常做完、`confirm`、寫入、回報 `done`；寫進去的是你拿到的那一版。
- 新版等著。這筆紀錄不交給任何人，直到你這一輪結束：`done`、`skipped`、`failed`、沉默，或到了 keep end。
  結束後立刻交新版，不等重試間隔。期間再來更新的版本只換 target，交出的永遠是最新的一版。
- 你這一輪沒有成功（`failed`、沉默、到了 keep end）不算新版的失敗：不加連續失敗次數，不算進新版的
  `max_failed_reports`，這一輪也不會讓紀錄停止。
- 保護從 `take` 起算。協定沒有「開工」的訊號：拿走就算開工（#485 的裁決）。
- 只有「同一份文件更新的 Source Revision」保留交付。刪除、平台重跑、Redo、rebind、Knowledge Profile 變更、
  Reset、平台資料庫的 restore，照舊讓交付結束，保留中的也一樣。第一次保留時，被取代的那個修訂是撤回的版本做的，
  新版就不保留；已經保留的交付不看這一條，再來的新版照樣只換 target。已經 `confirm` 回過 `write` 的交付，遇到任何 raise 都結束，write window 照開（第二部分 a14、b19）。

**`wait_s` 是保護的條件，不只是建議。** keep end 是第一次保留的時刻加上你登記的 `wait_s`。第一次保留的時刻是
新版的 Canonical 被接受、成為 target 的時刻（Canonical Acceptance），不是新版的 request 被受理的時刻，也不是你
`take` 的時刻。之後再來的新版不延長它，`working` 也延不過它：保留期間的 `working` 照樣回 `taken`，但 due time
最多移到 keep end。交付在 due time 結束，結束之後才 `confirm` 的得到 `discard`，這一輪白做。所以 `wait_s` 要登記成不短於
「排隊加最長的一輪」，也就是從 `take` 到最後一次 `confirm` 最長多久（§7.4 Kept offers「So a projection's
`wait_s` covers the time from a `take` to the `confirm`: the wait in the owner's own queue plus its longest
round.」）。登記得比這短、靠 `working` 撐著的 owner，新版一來，手上的工作在 keep end 就被結束，常被編輯的文件
又寫不進去。#478 的模型量到的（一輪 30 分鐘、一頁 4 份文件、每份每小時改一次、空了才拿的 owner）：keep end 是
一輪加 5 分鐘時，被丟掉的輪次是 0%；一輪時 3.6%；半輪時 42.7%（每個數字是 20 個 seed、各 100 小時的一格，不是 1,000 個 seed 的那幾組）。

**「昂貴的階段之前先送 `working`，回 `ignored` 就停手」這個做法要更正。** 出了新版時 `working` 回
的是 `taken`，工作照做、照寫。這個做法只在其他改變時還有用：文件被刪除、平台重跑、Redo 或 Reset 讓交付結束
之後，`working` 回 `ignored`，那時停手可以省掉後面的工作。SDK 的 `working` 不回結果（第三部分〈名稱對照：SDK 與規格〉），
要看結果得直接讀 `POST /handoff/v1/progress` 的回答。

**另外兩條建議**（#485）：

- 只拿很快開得了工的量。排隊越短，寫進去的內容落後一版的輪次越少。
- 一批失敗之後，把那一批的文件拆開一份一份重跑，找出壞的那一份。每一次沒有成功的交付都算次數，健康的文件
  連續 `max_failed_reports` 次被同一批連累時一樣會停止，恢復靠那份文件的新版或 Reset（〈失敗的上限〉）。

**代價。**

- 新版最多晚一輪：它在你這一輪結束之後才交。最壞的情況是 worker 在 `confirm` 之後當掉：登記的 `wait_s` 在保留期間
  沒有改時，新版要等到 keep end 加一個 write window 才交出（建議值下是第一次保留之後 1,860 秒），再加你處理它的一輪。
- 每一輪都會落地。常被編輯的文件，你拿走的每一版各花一輪；一輪期間來的好幾版只交最新的一版。
- Source 先看到舊版：舊版寫入後查得到，文件的 readiness 是 `ready_stale`，舊版的 request 先結清，新版的
  request 還是 `processing`（第二部分 e1 之後的說明）。
- 刪除不等還沒 `confirm` 的保留交付，移除立刻交。已經放行的舊版寫入，移除最多多等一個 write window；在 #520
  之前那次寫入會得到 `discard`。

### 團隊自己要做的

**上線前登記。** 要交給平台團隊什麼、會拿到的憑證與它開的路由、怎麼選登記值（三個一定要寫，第四個可以不寫）、projection 什麼時候加進
Source 的 Knowledge Profile、第一次 `take` 之前要檢查的，都在第三部分〈上線須知〉。

**owner 的義務。** 平台看不到這些被違反；每一條都是團隊的（§7.4 The owner's obligations）：

| 義務 | 規格 |
|---|---|
| 得到 `write` 之後，寫入在期限前落地，否則放棄 | 「After a `write` answer, the write lands before its deadline or is abandoned (F1).」 |
| 一份文件的新內容，只在那份文件自己的交付被 `confirm` 之後才進儲存；晚到的發布不把被移除的文件寫回去 | 「a late publish does not write a removed Document back (F2)」 |
| `done` 對那份文件為真：projection 從它提供的一切都反映那一版。一次處理多份文件的 run，在整個 run 完成時才 ack | 「A run of several Documents acknowledges them when it is wholly complete (D1).」 |
| 為了別份文件的變更重新生成的頁，保留失敗那份文件的舊內容（從團隊自己的儲存拿）；被移除的文件除外 | 「never a removed Document's (D2)」 |
| 移除回報 `done` 那一刻起，這份文件在移除所指的 Resource 底下的資料，任何查詢、搜尋、連結、重新生成的頁都找不到、也不引用，為退回保留的副本也一樣；同一份文件在別的 Resource 下的留著。這是 `done` 斷言的事 | 「A removal's `done` means that from that moment no query, search, link or regenerated page of the projection finds the Document's data under the removal's Resource or cites it, a copy kept for going back included」 |
| 標記而沒刪的資料，在標記它的那次 `done` 之後 30 天內實體刪除（暫定）；只管線上儲存，不管備份。實體刪除不用交付、不用 `confirm`。過了期限沒刪不算不實的 ack，Reset 也修不了，團隊自己刪 | 「Data the team keeps after it, marked as removed instead of deleted, is deleted for good no later than 30 days after it」；「The limit binds the team's online store, not its backups.」 |
| 標記的資料只有在平台再交這份文件、那次 `confirm` 回 `write` 之後才能再用，而且只用來寫那次交付的 target；舊版本的標記資料當作不存在。團隊不能自己復原 | 「Marked data is used again only after the platform offers that Document again and the confirmation of that offer answers `write`」 |
| 儲存從備份還原之後宣告 Reset；程式錯誤造成不實的 ack，修好程式後宣告 Reset。備份裡沒標記的已移除文件，由 Reset 再交的移除標記，期限從那次 `done` 算；備份裡已標記的照樣是標記的 | 「A store restored from a backup is followed by a Reset」 |
| 一次一個處理，結果等於處理一次：平台給一筆紀錄一次一個交付、一個 write window；結果是 owner 的 | 「One processing at a time with a result equal to one processing (A2)」 |
| 文件的 `title`、`source_url` 與 Source Metadata 只給可以讀那份文件內容的讀者看，移除時和內容一樣適用上面三條（可以先標記），不進 workflow history、log、metric 與 trace | 「A Document's catalog fields and Source Metadata, read through §5.9, are shown only to a reader who may read the Document's content, are removed with it on a removal under the same three conditions, and stay out of workflow history, logs, metrics and traces」 |

規格在別處另外要求 owner 做的：

- §5.9 的讀取失敗時，自己的重試用完之後回報 `failed`，原因是那次失敗自己的原因：「A read of §5.9
  (content, an artifact, or a Document's catalog fields and Source Metadata) that fails, once the reader's
  retries are spent, is reported `failed` with that failure's own reason as the error block's `reason`: the
  reason of the platform's answer (§12 lists those of the §5.9 reads), or the reader's own reason for a read
  that got no answer (the SDK's `UNREACHABLE`)」（§7.4 Reports，2026-12-07 #433、#443；G2）。用 SDK 時，
  `content()`、`artifact()` 或 `document_fields()` 丟出的每個 `PlatformError` 都算，包括沒有得到回答的
  `UNREACHABLE`。
- 等待時限要涵蓋排隊加最長的一輪：湊批的時間、等空位、接續前的等待與生成的時間都算（ADR-0018 D3「The
  registered wait covers the batch window, or the team reports "still working".」與它 2026-12-09 的註記）。
  `working` 顯示進度，也讓一份交付不過期，但它不能代替夠長的 `wait_s`：處理期間出了新版時，它延不過 keep end
  （〈處理期間出了新版：保留的交付〉）。限制同時進行的變更、在接續前等變更結束的 workflow（例如
  `per_resource.py`），等空位與那段等待也要算進去（第三部分〈歷史長度與同時進行的變更〉）。
- **`failed` 還是 `skipped`。** 規格：「A projection reports `failed` for a failure its owner will resolve,
  retryable or not, and `skipped` when it decides not to write the Document.」（§5.5）。這是一個選擇：
  - `failed`：原因你會修，例如一個上限或你自己程式的錯誤。修好之後，平台的下一次交付自然用上新程式；在那之前
    每次交付都重跑你的工作，間隔從 30 秒加倍到 1 小時（移除到 5 分鐘）。所以在昂貴的階段之前就失敗。
  - **失敗的上限**（#479、#507）：同一個寫入的 target 交付到第 `max_failed_reports` 次（預設 8，登記時可以改成
    1 到 50），而那一次沒有成功結束，平台就停止交付它，`kp_handoff_stops_total` 加一，發停止的告警。算的是交付：
    每次 `take` 交出這個寫入算一次，不管它的 token `confirm` 幾次；沒有成功是你回報 `failed`，或沉默（拿了不回，
    等待時限或 write window 到了都沒有回報）。所以 worker 當掉、一直沒回報的文件也會打到上限（2026-12-09 的裁決，
    #507）；移除不算。最後那次交付期間你送 `working`，它的時限照樣延長；最後那次回報 `done` 或 `skipped`，就不會
    停止。停止之後那一列是 `failed` 而且 final，`retryable` 是 `false`，request 結清成 `failed`，reason 是
    `PROJECTION_RETRIES_EXHAUSTED`（§5.5）；最後一次是回報 `failed` 的，列帶你那次回報的錯誤，最後一次是沉默的，
    列帶平台的 `PROGRESS_STALLED`（`cause` 是 `platform`）。比較的是平台做那次 `take` 時登記的值。到上限的那次 `take` 把交出的交付標記成最後一次；次數到上限後，較早的 token 再 `confirm` 開的寫入窗口也帶著這個標記，它沒有成功結束一樣停止。預設上限下，
    每次都回報 `failed` 的文件最快在第一次回報之後 63.5 分鐘（3810 秒：前七次之後的間隔相加）停止；每次都沉默
    的，最快在第一次 `take` 之後 8 × `wait_s` 再加 63.5 分鐘（`wait_s` 1800 秒時約 5 小時）；`confirm` 之後每次
    都沒回報的，8 × `write_window_s` 再加 63.5 分鐘（60 秒時約 72 分鐘）；都要再加上每一輪處理的時間。重新開始的方式：任何讓紀錄換 `seq` 或 generation 的事，計數從 0 算：那份文件有
    新版、平台重跑、Redo、改綁，或你宣告 Reset。Knowledge Profile 的變更只在改了紀錄的 target 時才算：拿掉
    這個 projection（紀錄被走成移除）之後再加回來；在同一個 `declare` 週期裡拿掉又加回來，target 沒變，紀錄
    維持停止。你的程式修好之後要讓已經停止的文件再交，就宣告 Reset（〈兩個宣告：Reset 與 Redo〉）；沒有單一文件的重試指令。
    已經結清成 `failed` 的 request 不會因此改變，文件的 readiness 會顯示你提供它。
  - `skipped`：你決定這一版不進你的 projection，例如你的模型拒絕的內容、你不支援的類型。`skipped` 結清那個
    target，在新的版本、Redo 或 Reset 之前不再交，Source 的列顯示 `skipped` 與你的錯誤（§5.5）。移除不能
    `skipped`（§7.4 Reports）。
  - `per_resource.py` 對 `summarize` 讀不出的內容回報 `failed`、原因 `UNREADABLE`：範例的 `summarize` 是要換掉的
    stand-in，讀不出是 owner 修得了的（換掉摘要的做法）。讀不出的內容每次都失敗，所以第 8 次回報之後平台停止
    交付它，Source 看到 request `failed`（所在的批湊滿時約 63.5 分鐘加 8 次生成的時間，單獨一份時約 104 分鐘）；
    修好之後要宣告 Reset 才會再交（範例維持 `failed` 是 #479 的決定，不是裁決）。決定那種內容永遠不收的團隊改回報 `skipped`。

  `skipped` 只對那一個 target：
  target 變了，新的交付要再回答一次（第二部分 e8）。一個永遠不寫某份文件、又不回報
  `skipped` 的 projection，讓那個 request 一直 `processing`（§5.5，#332）；文件的 readiness 停在
  `canonical_ready` 或 `partially_ready`（§7.1）。
- `discard` 之後不回報 `failed`：紀錄反正會再交（§7.4 Reports）。
- 宣告 Redo 之前先部署新程式（§7.4 Declarations）。
- 從備份還原時，關閉查詢端、還原儲存、宣告 Reset、確認 summary 的 `declarations.reset` 顯示這個編號，
  `reset_pending` 為 0 時再開放查詢端；關閉與開放是團隊自己的動作（§7.4 Declarations）。
- 退役之前銷毀這個 projection 的儲存；沒有任何東西檢查這一點（§7.4 Declarations，F4）。

### 平台從不檢查的

- **儲存的內容。** 平台不要求列出儲存、不比對 digest（B1′）。ack 就當作儲存的真相；`deleted` 只和
  projection 的回報一樣真（§8）。
- **資料副本與切換。** 平台不知道你保留了幾份副本，看不到一份還查得到被移除文件的副本，也看不到在新
  副本補齊之前就做的切換（ADR-0018 Consequences）。
- **標記的資料。** 有沒有在期限內實體刪除、有沒有沒經過確認的交付就被拿回來用、讓人又查得到（§7.4 The owner's obligations）。
- **寫入是否在 window 內落地**（F1）、**晚到的發布是否寫回被移除的文件**（F2；平台不收、不檢查頁上
  有哪些文件）、**退役前儲存是否已銷毀**（F4）。這三條被違反時平台看不到（ADR-0018 Consequences）。
- **`done` 對那份文件是否為真**（D1′）。
- **是否湊批、一個 Resource 的頁是否一起變**（D3、D4）。
- **方法變更的核准或驗證證據**（C4）。
- **stage 名稱與錯誤原因**：平台不解讀 owner 定義的 stage（§5.5「the platform does not interpret
  them」）與錯誤原因（CONTEXT.md 的 Projection Status Report）。

所以不實的 ack 是由人發現的，不是平台（ADR-0018 Consequences「A wrong acknowledgement is found by
people, not by the platform.」）。補救是修好程式再宣告 Reset（F8）。

### 兩個宣告：Reset 與 Redo

| | Reset | Redo |
|---|---|---|
| ack | 全部作廢 | 仍然為真 |
| 再交什麼 | 每筆紀錄，**包含移除**；寫入以 `bulk`（已經欠日常更新的保持 `update`，欠 Redo 的保持 `redo`），移除以 `removal` | target 是版本的每筆紀錄，以 `redo`（已經欠日常更新的也是）；**不含移除** |
| 儲存已經正確的 | `confirm` 再 ack，不重做 | owner 照樣重做（`redo` 不跳過） |
| 用在 | 儲存從備份還原；程式錯誤讓 ack 不實（例如被移除的文件在保留的副本裡還查得到、被晚到的發布寫回去、標記的資料沒經過確認的交付就被拿回來用、又查得到），修好程式之後 | 相容的方法變更就地重做；補齊一份新的資料副本（C6） |
| Source 看到的 | 不變（G1）；還沒判定的刪除重新等待（F5） | 不變（C6） |
| 刪除判定 | 這個 projection 的紀錄全部 possibly held；只有一個移除被放行並 ack（或退役）才讓一筆紀錄變回 false，寫入的 ack 不會（§7.4 The record）。所以還沒判定的刪除要等這個 projection 重新做完移除 | 照常 |
| 呼叫 | `POST /handoff/v1/resets` | `POST /handoff/v1/redos`；先看 summary 的 `redo_count` |

不要用 Redo 修一個不實的 ack：Redo 不再交移除，在副本裡還查得到的已移除文件不會因此查不到（F8）。標記的資料
經過 Redo 仍是標記的；Redo 補齊的新副本裡查不到被移除的文件，你把標記的資料拷進去的話，它保留標記與期限。Redo 自己的
raise 一律以 `redo` 交付，已經欠 `update` 的紀錄也是：「The redo's own raise is offered as `redo`, also for a
record owed as `update`, since the store may hold that revision already from the program before the redo」
（§7.4 Offers，#433）。所以儲存裡已經有那一版（舊程式寫的）時，新程式照樣重做。還剩兩種合併，每一種都是新的
target，儲存還不可能有：「A record with a pending redo that then gets a new revision is offered once, as that
raise makes it (`update` for a Source's new revision, `bulk` for a platform refresh), and one processing settles
both (#406)」；「a record whose target is a revision and that a new revision raises after a redo is declared,
before the redo's walk reaches it, is offered as that raise makes it, and the walk passes it」（§7.4 Offers）。
這兩種不算在 `owed.redo`，都算在 `redo_pending`。

換到 Redo 補齊的新副本時，先確認 summary 的 `declarations.redo` 是你的編號：rewind 可能弄丟了 Redo，不是的話
用同一個編號再宣告一次。再等 `raising`、`redo_pending` 與 `reset_pending` 都是 0，不是等 `owed.redo`：「a team
that changes over to the copy a redo fills first checks that `declarations.redo` shows its number, since a
rewind may have lost the redo, then waits for `raising`, `redo_pending` and `reset_pending` to be 0, since a
reset voids every acknowledgement given before it, the redo's among them」（§7.4 Declarations，#433）。沒有 Reset 在等時
`reset_pending` 本來就是 0。`redo_pending` 怎麼算：「a record is reached by the first raise that brings it to
the projection's last redo while its target is a revision before and after the raise (the walk's, or an earlier
raise of a new revision), and leaves the count once a `done` or `skipped` of that raise's `seq` or a later one
is taken, or once its target becomes nothing」。所以舊程式在宣告之後才完成的 `done`（較早的 `seq`）不讓紀錄
離開這個數，`failed` 也不會；Redo 期間被刪除的文件離開，之後再有 target 時是一般的寫入，Knowledge Profile
拿掉又加回這個 projection 的文件也是：「A record whose target was nothing when the redo's raise came to it (a
projection dropped from the Knowledge Profile and added back, whenever the drop happened) is not counted」。
`owed.redo` 的意思不變，只算以 `redo` 交付的紀錄。

一直失敗的紀錄讓 `redo_pending` 一直大於 0，直到它被 ack，或它的文件被移除。內容遺失（`CONTENT_MISSING`）時，
「it lasts until the Source deletes the Document and sends it again」（§5.9）。是哪幾筆：你自己回報的 `failed`
點名的那幾份文件；數量看 gauge `kp_handoff_records_failing{projection}`（連續失敗五次以上、還沒停止的紀錄）。
停止的紀錄（〈失敗的上限〉）也讓 `redo_pending` 大於 0，數量看 summary 的 `stopped` 或 gauge
`kp_handoff_records_stopped{projection}`。還有這種
紀錄時要不要切換，由團隊決定：切換的話，新副本在它們解決之前沒有那幾份文件。

平台升級或退回 `api` 的時候有 Redo 在進行，要再宣告一個新的 Redo。進行中的意思是：「A redo is under way from
its declaration until its team has changed over.」在前一版 image 上宣告的 Redo 永遠不算進 `redo_pending`，所以
「a team with a redo under way at the upgrade, at a rollback, or while both images ran declares a new redo once
the `api` runs this build: after the upgrade's rollout, and after a rollback only when the `api` is on this build
again」（§13，#433）。怎麼知道：平台團隊會公告 `api` 的每次升級與退回；`api` 還是前一版時，`get_summary()`
因為回答裡沒有 `redo_pending` 而丟 `RuntimeError`。

兩個宣告都帶一個團隊自己往上加的整數，重複送同一個號碼不會套用兩次。
上一個 Redo 還在 raise 時宣告一個更高的 Redo，新的取代舊的：紀錄從第一份重新 raise（§7.4 Declarations）。

### 平台的 restore 與退役

**平台資料庫的 restore**（平台維運宣告：值 `KP_HANDOFF_DECLARATIONS` 的 `restore`，由 CronJob
`kp-admission declare` 每分鐘套用）：

- 等於對每個 projection 做一次 Reset（§7.4 Declarations）。
- 從資料庫還原到 CronJob 套用之間，還原的資料庫看不出遺失，所以 `/handoff/v1/` 對登記的 projection 回
  `503` `UNAVAILABLE`，`enforce` 不判定任何刪除。
- 每次套用產生新的 generation，rewind 之前發出的 token 不會再被接受。
- 套用之後 300 秒內（登記能寫的最長 write window），`take` 什麼都不交，讓 rewind 弄丟的 write window
  在同一份文件的移除交出之前結束；這段時間的 `take` 仍算一次拉取。
- `KP_HANDOFF_DECLARATIONS` 一定要有：沒有它，`api`、`enforce`、`declare` 都不啟動；沒有任何宣告時它是
  `{}`。宣告過的號碼留在值裡：`restore` 低於已套用的編號（包括套用過之後把 `restore` 拿掉），什麼都不
  套用，那次執行記 log 並以 1 結束。
- `declare` 對每個套用或拒絕的項目印一行 `{"kind", "projection", "number", "applied", "records"}`，被拒時
  另帶 `reason`（`DECLARATION_STALE`、`PROFILE_NAMES_PROJECTION` 或 `PROJECTION_UNKNOWN`）；restore 那一行
  沒有 `projection`。先套用 restore，再依名稱順序套用退役；一個被拒的項目不擋其他項目。
- 套用之後，每個團隊比對 summary 的 `declarations` 與自己最後的編號，把 rewind 弄丟的 Redo 再宣告一次。
- 一次 failover 遺失了已回答的寫入，就是一次 rewind，要宣告為 restore（§7.4 When the platform is down
  or a call is lost）。
- 備份時間點之後被刪除的文件，在還原的資料庫裡又存在：restore 套用之後它像其他文件一樣交給你寫入，
  內容也讀得到（規格 §5.9「A Document whose deletion fell in the lost interval exists again in the
  restored database」）。照常寫入；它的移除在 Source 重送刪除之後交給你。
- 已知的限制：在備份時間點之後建立的文件或 rebind，還原的資料庫不知道，它們的紀錄跟著遺失，沒有東西會
  交出它們的移除，projection 可能留著一份副本。restore 怎麼找出這種副本還沒決定，交給 restore 演練
  （#78）。

**token 的簽章金鑰**：「The key that signs the tokens is made once, when the platform's database is
created, and is backed up and restored with it; v1 does not rotate it」（§7.4 Offers，#433）。金鑰外洩時由
平台維運用一次性的 Job 換掉，pod 不重啟，因為每次呼叫都讀金鑰；之前發出的每個 token 從此整個呼叫 `400`，和
簽章不符的 token 一樣。owner 丟掉那些工作再 `take`：它持有交付的紀錄，在那份交付的 due time 或 write window
過去、再加上那次失敗的重試間隔之後再交，「since that expiry counts as a failure in a row」。還原到換金鑰之前的備份會帶回舊金鑰，平台維運
再換一次。兩個範例就是這樣做：token 呼叫得到 `400` 時 activity 失敗，Temporal 最多試三次之後 `give_up` 回報
`failed`；`give_up` 只是盡力而為，它也最多試三次，還是失敗（`failed` 同樣得到 `400`）時 workflow 放掉那份工作、
接著拉下一批。沒有回報送到平台，那份交付到 due time 以沉默結束，之後再交（§7.4 Silence）；不用手動結束
任何 workflow。任何一次失敗的 `failed` 呼叫（例如 `400`）都照這樣處理。

**退役**（平台維運宣告：值 `KP_HANDOFF_DECLARATIONS` 的 `retire`）：

- 不拉的 projection 不會自動退役（F4）。它有欠的工作而 15 分鐘沒有 `take` 時，平台發警示；它持有的
  文件的刪除一直 `deleting`（§7.4 Silence），`delete` request 停在 `processing`，記下 10 分鐘後帶
  `DELETION_STALLED`，判定一直等它。
- 團隊先銷毀這個 projection 的儲存，再由平台維運宣告退役；沒有東西檢查儲存是否已銷毀。
- 還有 Knowledge Profile 指名它時，退役不套用；平台不認得的名稱（從沒呼叫、沒宣告，也從沒 raise 過
  紀錄）也不套用。兩種情況下那次執行都記 log 並以 1 結束。
- 套用時，它的紀錄被移除，它擋住的刪除在下一次判定時判。紀錄（包括被移除文件的）一直保留到退役；v1
  不清除任何紀錄（§7.4 Retention）。
- 退役的 projection 不會再活過來：它不再有紀錄，它的呼叫照紀錄已經不在回答：`take` 什麼都不交、
  `confirm` 得到 `discard`、回報與 `working` 是 `ignored`、它宣告的 Reset 或 Redo 不影響任何紀錄、它的
  summary 什麼都不算。之後再有 Knowledge Profile 指名它，它什麼都拿不到，`declare` 每次執行記 log 並以
  1 結束，直到那個 Knowledge Profile 拿掉這個名稱（§7.4 Declarations）。

### 平台停機或呼叫遺失時

依 §7.4 When the platform is down or a call is lost：

- api 停機時，projection 拿不到交付、也拿不到 `write`：不會寫錯，只是工作延遲。
- `take` 的答案遺失：那些交付等滿等待時限後再交；那次交付算一次沒有成功的交付（#507）。
- `confirm` 的答案遺失：用同一個 token 再問。
- 回報遺失：再送一次；每種回報都可以安全重送。
- 重送幾次由你決定。`confirm` 或回報重送用完仍然失敗時，有兩種放棄，兩種都安全：紀錄仍欠，平台照常再交。
  差別在 Source 看到什麼，以及什麼時候再交：

  | 放棄的方式 | Source 在那一列看到 | 什麼時候再交 |
  |---|---|---|
  | 回報 `failed` | `failed`，`reason` 是你回報的；你回報的錯誤 `cause` 不是 `source` 時，`message` 是平台固定的 "Processing failed for a platform reason; the platform owner is alerted."（§5.5、§7.2）。到 `max_failed_reports` 次時那一列 final，`retryable` 是 `false`，`message` 換成 "Processing failed for a platform reason; the platform stopped retrying and the platform owner is alerted." | 回報之後，過了失敗的重試間隔：30 秒起，每次加倍，最多 1 小時（§7.4 Reports，§11）；這份交付已經放行的 write window 還開著時，再等它結束（§7.4 Reports「a write window opened for it stays open until it ends」）。到 `max_failed_reports` 次之後不再交，直到新版、Redo 或 Reset |
  | 什麼都不送 | `waiting`；交付結束之後帶 `PROGRESS_STALLED`，直到平台接受（`taken`）這筆紀錄的下一個 `working` 或回報（§7.2 Stalled；拿逾期交付的 token 送的 `working` 是 `ignored`，SDK 的 `working` 不回傳結果，你看不到）。到 `max_failed_reports` 次交付時一樣停止：那一列 final，`retryable` 是 `false`，`reason` 是平台的 `PROGRESS_STALLED`，`message` 是上一列停止時那句（#507） | 交付結束之後，過了同樣的重試間隔。沒有回報的交付在 due time 結束（§7.4 Silence「An offer whose due time passes with no report ends and counts as a failure in a row for the interval above」）；已經放行的寫入在 window 結束時「ends the offer the same way」。到 `max_failed_reports` 次之後不再交，直到新版、Redo 或 Reset |

  上表是寫入的交付。移除的交付不同：`delete` request 的列只有 `waiting` 與 `removed`，所以兩種放棄在 Source
  看來一樣，那一列一直是 `waiting`，刪除記下 10 分鐘後 request 帶 `DELETION_STALLED`；重試間隔 30 秒起，每次
  加倍，最多 5 分鐘（§7.4 Reports，見〈數值〉）。

  兩個範例先回報 `failed`：步驟失敗時 Temporal 最多試三次，之後 `give_up` 回報 `failed`；`give_up` 也最多試
  三次，還是失敗時什麼都不送，交付以沉默結束。
- worker 當掉：回來時沒有狀態，拿新的交付就好；寫入儲存之前遺失的昂貴結果會再做一次。

### Source 看到什麼

Source 看到的狀態由紀錄算出，owner 不用自己算；完整的表在第二部分 e 節。readiness 讀的「每個 projection serve 哪一版」與
刪除判定已經讀紀錄（#414）。Source 在 `process` request 上看得到每個被要求的 projection 一列，包括它的失敗、
`skipped` 與 stall（#332，2026-12-07；§5.5「Built on 2026-12-07 for a `process` request (#332), and on
2026-12-08 for a `delete` request (#334) and for a row's `taken_at` (#469).」）。文件的
readiness 新值與路由也已建好（#333，2026-12-08；§7.1「built on 2026-12-08 (#333), `deleting` and `deleted` the same day (#334).」），
`delete` request 的狀態與列也是（#334，2026-12-08）。要點：

- `process` request 的每個 projection 一列：`served`、`skipped`、`failed`、`waiting`；`waiting` 被判定
  stalled 時帶 `PROGRESS_STALLED`。每一列都 final 時 request 結清：有一列是平台停止交付的 `failed`（〈失敗的上限〉）
  時是 `failed`，否則是 `succeeded`；其他的 `failed` 不是 final。
- 文件的 readiness 依序是 `not_ready`、`canonical_ready`、`partially_ready`、`ready_stale`、`ready`，
  刪除時 `deleting`，判定完成後 `deleted`。
- **Reset 不改變 Source 看到的列與 readiness**（G1），已顯示 `deleted` 的維持 `deleted`（F5）；但**還沒
  判定的刪除**會重新等待，它的 `delete` request 的列顯示這一點（§5.5，§7.4 What a Source sees）。
- 列的 `details` 是你最後一次 `working` 送的 `stage` 與 `progress`（沒送的那一個是空的）；錯誤區塊裡 Source 看得到
  `domain`、`reason`、`message`、`retryable`、`metadata.cause`、`occurred_at`，`message` 只有在 `cause` 是
  `source` 時才是你寫的（§5.5）。
- 這些列、readiness 與刪除狀態走 Source 的路由 `/v1/`，要 Source 的 credential（§4），projection 的身分讀
  不到。owner 看自己的是 summary：`owed` 是各類欠著的筆數，`owed.removal` 不是 0 時，可能有刪除在等你。
  刪除記下超過 10 分鐘還沒判完成時，`enforce` 的 log 用 `held_by` 寫出擋住它的 projection，給平台維運看（第三部分
  〈現況〉的 gauge）。

### 數值

| 值 | 數值 | 狀態 | 規格 |
|---|---|---|---|
| `wait_s`：寫入的交付等回報多久；也是保留的交付的 keep end：第一次保留的時刻加上它 | 建議 1800 秒；projection 一定要登記，程式沒有預設；要涵蓋排隊加最長的一輪 | 暫定，到 #99 為止；keep end 用 `wait_s` 是 2026-12-09 的裁決（#485） | §7.4 Identity and registration、Kept offers，§11 |
| `removal_wait_s`：移除的交付等回報多久 | 建議 120 秒；projection 一定要登記；要短到能達成 §8 的清理目標 | 暫定，到 #99 為止 | 同上 |
| `write_window_s`：`write` 之後寫入要落地的時間 | 建議 60 秒，最多 300 秒；projection 一定要登記 | 暫定，到 #99 為止；上限 300 由 `api` 啟動時檢查 | 同上 |
| 失敗後的重試間隔 | 30 秒 × 2^(k−1)，寫入最多 1 小時、移除最多 5 分鐘 | 暫定（§11「provisional until #99」） | §7.4 Reports，§11 |
| `max_failed_reports`：同一個寫入的 target 交付幾次、每次都沒有成功（回報 `failed` 或沉默）後停止交付 | 預設 8，可以登記 1 到 50；移除沒有上限 | 上限與預設 8 是 2026-12-08 的裁決（#479），8 暫定，到 #99 為止；沉默也算是 2026-12-09 的裁決（#507）；可登記、1 到 50 與按交付計算是規格的決定 | §7.4 Identity and registration、Reports，§11 |
| `working` 能延長的總時間 | 沒有上限；保留的交付例外，延不過 keep end；一份交付超過 24 小時時發警示 | 沒有上限是裁決（B5）；keep end 是 2026-12-09 的裁決（#485）；24 小時暫定 | §7.4 Still working、Kept offers，§11 |
| 連續失敗的警示 | 一筆還沒停止的紀錄連續第 5 次失敗（`kp_handoff_records_failing`；沉默也算一次失敗）。停止的紀錄不算，所以同一筆不會兩個告警都發；對移除，這是唯一的失敗告警。以沉默結束的寫入，`max_failed_reports` 大於 5 時先發這個，停止時再發停止的告警（#507） | 暫定 | §7.4 Reports、Logs and metrics，§11 |
| 停止的警示 | 到 `max_failed_reports` 次時（`kp_handoff_stops_total`），自己一個告警。沉默造成的停止，在下一次 `take`（或這筆紀錄的下一個呼叫）記下時才計數；projection 不再 `take` 時要等到它再拉 | 規格的決定（#479、#507） | §7.4 Reports、Logs and metrics，§11 |
| 不拉的警示 | 有欠的工作而 15 分鐘沒有 `take` | 暫定 | §7.4 Silence，§7.2，§11 |
| 每次呼叫的數量 | `limit`、token、項目各 1 到 1000；token 最多 512 字元 | 沒有標為暫定 | §7.4，§11 |
| `kp-admission declare` 與 `enforce` | 每分鐘一次 | 沒有標為暫定 | §7.4 Declarations，§8 |
| 平台資料庫的 restore 套用後 `take` 不交的時間 | 300 秒（登記能寫的最長 write window） | 沒有標為暫定 | §7.4 Declarations |
| 刪除判定完成的目標 | 從刪除被記下算 10 分鐘 | *unmeasured*；10 分鐘後 `delete` request 帶 `DELETION_STALLED`（#334） | §8，§5.5，§11 |
| 標記的資料實體刪除 | 標記它的那次移除 `done` 之後 30 天內；只管線上儲存 | 允許標記與 30 天是 2026-12-08 的裁決（#475），30 天暫定；從哪一次 `done` 算是規格的決定 | §7.4 The owner's obligations |
| projections 階段的時間上限 | 沒有設定；在設定之前，那個 stall 條件永遠不成立 | 未設定（ADR-0017 Open） | §7.2 |
| handoff 紀錄保留 | 到 projection 退役為止；v1 不清除 | 清除是 #264 的事，在 pilot 之後 | §7.4 Retention，§11 |

## 第二部分：狀態機

每個機器先有表格，再有圖。表格每一列有編號（a1、b3……），圖上每一條邊只標列號，圖不帶表格以外的
內容。狀態名是規格用的詞時照寫；規格沒有用的詞標「本文的標籤」。「規格」欄寫規格的段落與一句原文，
引自 ADR 的寫明 ADR。a 到 d 節裡說到 Source 看到的列的地方（列顯示 `PROGRESS_STALLED` 或 `skipped`、
`stage` 與 `progress` 進列的 `details`、紀錄留下錯誤給列看），`process` request 的列已經建好（#332），
`delete` request 的列也是（#334）。

### a. 一筆 handoff 紀錄

平台為每個（projection、Document、Resource）存一筆紀錄（§7.4 The record）。紀錄裡有 target（現在該
持有什麼：一個 Canonical Revision，或 nothing）、`seq`、generation、最後放行的寫入（Confirmed）、最後
的 ack（Acknowledged）、Served、目前的交付（Offer）。由它算出兩個值，下面每條規則都讀它們：

- **Owed**：「the acknowledged `seq` is below the record's `seq`, an acknowledgement of an earlier
  generation counting as none, and the target is a revision or the record is possibly held」。
- **Possibly held**：「a write was let through, and the last one let through is not a removal that was
  then acknowledged; or the record counts as reset」。只有兩件事讓它變回 false：一個移除被放行並 ack，
  或 projection 退役。

Owed 與 possibly held 是兩個獨立的值：寫入 ack 之後，紀錄不欠（not owed）但 possibly held 為 true，
這是正常狀態。所以下表把 possibly held 放在自己的一欄，不當成一個狀態。

| 狀態 | 意思 | 名稱 |
|---|---|---|
| `no record` | 還沒建立，或退役時被移除 | 本文的標籤 |
| `owed` | Owed 為真，沒有目前的交付；重試間隔過了才會交出 | 規格的 Owed |
| `offered` | 有目前的交付，還沒有寫入被放行 | 本文的標籤（規格：Offer） |
| `kept` | 目前的交付被保留：紀錄的 `seq` 已經是新版的，交付是較舊一版的，還沒有寫入被放行 | 規格的 kept offer |
| `write window open` | `confirm` 放行了一個寫入，write window 還沒結束 | 本文的標籤（規格：Confirmed 與它的 write window） |
| `not owed` | Owed 為假：本 generation 的 ack 已經到紀錄的 `seq`，或從沒持有、也不欠什麼 | 本文的標籤 |

| # | 從 | 事件 | 到 | possibly held | 平台回答或顯示 | 規格 |
|---|---|---|---|---|---|---|
| a1 | `no record` | 第一次 raise，target 是一個版本：Canonical Acceptance、Knowledge Profile 開始指名這個 projection（rebind 也會，但 pilot 沒有 rebind，§8） | `owed` | false | `take` 開始交出它；Canonical Acceptance 的 `kind` 是 `update`，Knowledge Profile 開始指名這個 projection（新加入的 projection 的補齊）與平台自己開的 request 產生的新版本是 `bulk`；取代一個撤回版本的修訂例外（§7.4 Offers 的 `kind`「one that replaces a withdrawn version's revision is an `update`」） | §7.4 The record「A record is created at its first raise.」 |
| a2 | `owed` | `take`，紀錄沒有目前的交付、重試間隔已過（帶 `removals_only` 時只有移除） | `offered` | 不變 | 一個 offer 與它的 token；寫入等 `wait_s`、移除等 `removal_wait_s` | §7.4 Offers「the owed records that have no current offer, whose retry interval has passed and that are not stopped」 |
| a3 | `offered` | 目前交付的 token 送 `working` | `offered` | 不變 | `taken`；due time 移到現在加上等待時限 | §7.4 Still working「it moves the due time to now plus `wait_s`」 |
| a4 | `offered` | due time 到了，沒有回報 | `owed` | 不變 | 交付結束，算一次連續失敗；projection 不 serve R 或更新的 Source Revision 時，列顯示 `PROGRESS_STALLED`（§7.2） | §7.4 Silence「An offer whose due time passes with no report ends and counts as a failure in a row」 |
| a5 | `offered` | 目前交付的 token 送 `failed` | `owed` | 不變 | `taken`；下一次交付不早於 30 秒 × 2^(k−1) | §7.4 Reports「The offer ends and the record keeps the error for its row」 |
| a6 | `offered` | `confirm` 回 `write`（目前或較早持有者的 token，見 c 節） | `write window open` | true | `write` 與 `write_within_s` | §7.4 Confirmations「A `write` answer records the write as confirmed, opens the record's write window, and makes the record possibly held.」 |
| a7 | `offered` | raise（target 變了，或 Redo），新的 target 是版本，或紀錄 possibly held；a26 那種 raise 除外 | `owed` | 不變 | 交付結束；舊 token 得到 `discard`；紀錄立刻再交 | §7.4 Confirmations「a raise of the record's `seq` ends it, its token gets `discard`, and the record is offered again at once, a removal included (D3; #406's model ends such an offer the same way), unless the raise keeps the offer」 |
| a8 | `offered` 或 `owed` | raise，target 變成 nothing，紀錄不是 possibly held | `not owed` | false | 不交移除 | §7.4 The record「A record offered but never let through to write is not held」 |
| a9 | `offered` 或 `owed` | `skipped` 被接受（不是移除；`seq` 規則同 `done`，不需要 `confirm`） | `not owed`（token 的 `seq` 等於紀錄的時候） | 不變 | `taken`；列顯示 `skipped` | §7.4 Reports「it leaves possibly held as it was」 |
| a10 | `write window open` | `done` 被接受，token 的 `seq` 等於紀錄的 `seq` | `not owed` | 寫入：true；移除：false | `taken`；write window 結束；寫入時 Served 變成這一版，移除時 Served 清掉 | §7.4 The record「It turns false only by a removal confirmed and acknowledged」 |
| a11 | `write window open` | `done` 被接受，但 window 期間紀錄又被 raise，或這是保留的交付的 `done`（它的 `seq` 本來就低於紀錄的） | `owed` | 寫入：true；移除：false | `taken`；紀錄仍欠（較低的 `seq` 的 ack 記下的是較舊的真實狀態）；window 結束，紀錄立刻再交，欠的移除也一樣 | §7.4 Reports「A `done` taken from the write the window was opened for ends that window, so a removal owed behind it is offered at once」 |
| a12 | `write window open` | window 結束，沒有任何回報 | `owed` | true | 交付結束，算一次連續失敗；還欠就再交。保留的交付的 window 這樣結束時不算連續失敗，紀錄立刻再交；它是沉默，列顯示 `PROGRESS_STALLED`，`confirm` 之前送過 `working` 也一樣 | §7.4 Silence「the record stays possibly held and is offered again while it is owed」 |
| a13 | `write window open` | 目前交付的 token 送 `failed` | `write window open` | true | `taken`；交付結束，window 開到時間到、或那次寫入的 `done` 被接受為止 | §7.4 Reports「a write window opened for it stays open until it ends」 |
| a14 | `write window open` | raise | `write window open` | true | 目前的交付結束，window 照開；不交給任何人，移除也不交，直到 window 結束，寫入的人沒回報也一樣 | §7.4 Confirmations「While a record's write window is open, the platform offers it to no one, its removal included」 |
| a15 | `write window open` | 已放行的 token 再 `confirm`（`seq` 仍是紀錄的、沒有 ack、target 沒變；否則見 c 節 c1 到 c3；保留的交付的 token 見 c1c） | `write window open` | true | `write`，剩下的秒數，不延長 | §7.4 Confirmations「A token already let through answers `write` again while its window is open, its `seq` is still the record's, that `seq` is not acknowledged and the target stands」 |
| a16 | `not owed` | raise：target 變了（新版、刪除、rebind、Knowledge Profile 不再指名或重新指名），或 Redo；新的 target 是版本，或紀錄 possibly held | `owed` | 不變 | 再交，`kind` 為 `update`、`removal` 或 `redo`；Knowledge Profile 重新指名與平台自己開的 request 產生的新版本是 `bulk`（取代撤回版本的修訂是 `update`，§7.4 Offers「one that replaces a withdrawn version's revision is an `update`」） | §7.4 The record「the platform raises `seq` each time the target changes and at each declared redo」 |
| a17 | `owed`、`offered`、`kept` 或 `not owed` | Reset（或平台資料庫的 restore，d 節） | `owed` | true | 目前的交付結束；舊 token 得到 `discard`；寫入以 `bulk`（已經欠日常更新的保持 `update`，欠 Redo 的保持 `redo`）、移除以 `removal` 再交。紀錄被改寫到新 generation 之後仍 possibly held，直到一個移除被放行並 ack（a10），寫入的 ack 或 `skipped` 不改變它 | §7.4 Declarations「every record is possibly held, owed and offered again」 |
| a18 | `write window open` | Reset（或平台資料庫的 restore） | `write window open` | true | window 保留；那個寫入的回報 `ignored`；window 結束前不交 | §7.4 Declarations「A write let through before the reset keeps its window」 |
| a19 | 任何 | projection 退役 | `no record` | 不適用 | 紀錄移除；它擋住的刪除在下一次判定時判 | §7.4 Declarations「The projection's records are removed」 |
| a20 | `owed` | 一個 due time 已過的較早持有者的 token `confirm`，回 `write`（`seq` 與 generation 不變、這個 `seq` 沒有 ack、target 沒變、沒有別的寫入在 window 裡，見 b7） | `write window open` | true | `write` 與 `write_within_s` | §7.4 Offers「the earlier holder's token stays valid for a confirmation while the `seq` and the generation are unchanged」 |
| a21 | `write window open` | a13 的 `failed` 之後，window 結束 | `owed` | true | 交付已在 a13 結束並算過一次失敗，window 結束不再算一次；還欠就在重試間隔後再交 | §7.4 Silence「A write window that ends with no report ends the offer the same way」 |
| a22 | 任何 | 只改 `title`、`source_url` 或 Source Metadata 的變更 | 不變 | 不變 | 不 raise，不交給任何 projection；owner 下次寫入那份文件時讀到新的值（`document_fields`），那次寫入可能永遠不來 | §7.4 The record「raises nothing and is offered to no projection」；「Nothing offers a change of only these, so its store has the new values at its next write offer of that Document, which may never come (#443, a known limit).」 |
| a23 | `owed`（等著 `redo`，或等著 `update`） | 等著 `redo` 時有了新的版本；或欠著 `update` 時被 Redo 走到 | `owed` | 不變 | 前者只交一次，`kind` 照那次 raise（Source 的新版本是 `update`，平台重刷是 `bulk`），一次處理同時結清兩者；後者以 `redo` 交 | §7.4 Offers「A record with a pending redo that then gets a new revision is offered once, as that raise makes it (`update` for a Source's new revision, `bulk` for a platform refresh), and one processing settles both (#406)」；「The redo's own raise is offered as `redo`, also for a record owed as `update`」 |
| a24 | `write window open` | `skipped` 被接受（不需要 `confirm`） | `not owed`（token 的 `seq` 等於紀錄的時候）；window 仍開到時間到 | 不變 | `taken`；列顯示 `skipped` | §7.4 Reports「Taken by the same `seq` rule as `done`, with no confirmation」 |
| a25 | `owed` 或 `offered` | b21 那種晚到的 `done` 被接受：最後放行的寫入就是這個 token 的 generation 與 `seq`，而且 `seq` 等於紀錄的 | `not owed` | 寫入：true；移除：false | `taken` | §7.4 Reports「A `done` is taken only when the last write let through has the token's generation and `seq`」 |
| a26 | `offered` | raise：新的 target 是同一份文件更新的 Source Revision 的 Canonical Revision；交付還沒 `confirm`、due time 還沒到、紀錄沒有開著的 write window；被取代的修訂不是撤回的版本做的（只在第一次保留時看） | `kept` | 不變 | 交付保留，token 照樣有效；紀錄不交給任何人；keep end 定在這一刻加上 `wait_s`，due time 不動 | §7.4 Kept offers「A raise of a record's `seq` **keeps** the record's current offer, which is then a **kept offer**, when all three conditions hold.」 |
| a27 | `kept` | 再來一個更新的 Source Revision，被取代的修訂是不是撤回的版本做的都一樣 | `kept` | 不變 | target 換成最新的；keep end 不動 | §7.4 Kept offers「Stays kept: the target moves, the keep end does not」；「A kept offer stays kept at a further raise that meets conditions 1 and 2, whatever version made the revision being replaced: its keep end was fixed at the first keep, so a further raise extends nothing」 |
| a28 | `kept` | 保留的交付的 token 送 `working` | `kept` | 不變 | `taken`；due time 移到「現在加上 `wait_s`」與 keep end 兩者較早的那個；不記 `stage` 與 `progress` | §7.4 Kept offers「It moves the due time to the earlier of now plus `wait_s` and the first keep's time plus `wait_s`」 |
| a29 | `kept` | 保留的交付的 token `confirm` 回 `write`（c1c） | `write window open` | true | `write` 與 `write_within_s`；這個 token 的 `done` 被接受或 window 結束之前，紀錄不交給任何人，移除也不交 | §7.4 Kept offers「The answer records the write as confirmed at the token's `seq`, opens the write window and makes the record possibly held」 |
| a30 | `kept` | 保留的交付結束，沒有寫入被放行：它的 `failed` 或 `skipped` 被接受；due time 到了（之後沒送過 `working` 是沉默，送過就是到了 keep end）；`confirm` 回 `done`（c1a），或它的 `done`、`skipped` 回報是重送（b33） | `owed` | 不變 | 紀錄立刻再交，帶最新的 target；不算連續失敗、不等重試間隔、不算進新版的 `max_failed_reports` 次數；沉默時列顯示 `PROGRESS_STALLED`，到了 keep end 不顯示錯誤 | §7.4 Kept offers「After each, the record, when owed, is offered at once, or when a write window still open on it ends; no retry interval follows」 |
| a31 | `kept` | 不保留的 raise：a7 那幾種（同一個 Source Revision 的新修訂、Redo、刪除、rebind、Knowledge Profile 變更） | `owed`；target 變成 nothing 而紀錄不是 possibly held 時是 `not owed`（同 a8） | 不變 | 交付結束；token 得到 `discard`；紀錄還欠就立刻再交 | §7.4 Kept offers「Any other raise ends the offer.」 |

```mermaid
stateDiagram-v2
  state "no record" as none
  state "owed" as owed
  state "offered" as offered
  state "kept" as kept
  state "write window open" as window
  state "not owed" as settled
  [*] --> none
  none --> owed : a1
  owed --> offered : a2
  offered --> offered : a3
  offered --> owed : a4 a5 a7 a17
  offered --> window : a6
  offered --> kept : a26
  kept --> kept : a27 a28
  kept --> window : a29
  kept --> owed : a17 a30 a31
  kept --> settled : a31
  offered --> settled : a8 a9 a25
  owed --> settled : a8 a9 a25
  owed --> owed : a17 a23
  owed --> window : a20
  window --> settled : a10 a24
  window --> owed : a11 a12 a21
  window --> window : a13 a14 a15 a18
  settled --> owed : a16 a17
  owed --> none : a19
  offered --> none : a19
  kept --> none : a19
  window --> none : a19
  settled --> none : a19
```

a22 是每個狀態上的自迴圈，圖裡沒有畫。

### b. 一份交付的一生

從一個 token 持有者看。一筆紀錄同一時間只有一份目前的交付，但等待時限過了以後，舊的 token 在
`seq` 與 generation 不變時仍然可以 `confirm`，所以「交付結束」不等於「token 沒用了」。`seq` 變了
而交付被保留時（`kept`），那份交付的 token 也仍然可以 `confirm`；較早持有者的 token 不行。

| 狀態 | 意思 | 名稱 |
|---|---|---|
| `taken` | 目前的交付，due time 還沒到 | 本文的標籤 |
| `kept` | 目前的交付，被保留：紀錄的 `seq` 已經前進，token 照樣有效，登記的 `wait_s` 在保留期間沒有改時最晚到 keep end（§7.4 Kept offers 的 The keep end） | 規格的 kept offer |
| `expired` | due time 到了沒有回報，交付已結束；紀錄可能已經交給別的 worker | 本文的標籤 |
| `confirmed` | `confirm` 回了 `write`，write window 開著 | 規格的 Confirmed |
| `done`、`skipped`、`failed` | 回報被接受（`taken`） | 規格的 `outcome` |
| `dropped` | `confirm` 回了 `discard` 或 `done`，owner 丟掉工作 | 本文的標籤 |
| `ended by raise` | `confirm` 之前 `seq` 被 raise，或 Reset 換了 generation；也包括保留的交付沉默結束、到了 keep end，或它的 `done`、`skipped` 回報是重送（b33） | 本文的標籤 |
| `window ended` | write window 結束，沒有回報 | 本文的標籤 |

| # | 從 | 事件 | 到 | 平台回答或顯示 | 規格 |
|---|---|---|---|---|---|
| b1 | 開始 | `take` 交出這份 | `taken` | offer 與 token；寫入的話，這個 `seq` 的交付次數加一，到 `max_failed_reports` 時這份交付是最後一次（〈失敗的上限〉，#507） | §7.4 Offers「Taking an offer is one atomic update per record, so two workers that pull at once never get the same record」 |
| b2 | `taken` | `working` | `taken` | `taken`；due time 延後；`stage`、`progress` 進列的 `details`，沒帶的那一個清掉上一次的值 | §7.4 Still working「keeps the item's `stage` and `progress` for the row's `details`」 |
| b3 | `taken` | due time 到了，沒有回報 | `expired` | 算一次連續失敗；這份是第 `max_failed_reports` 次交付時紀錄停止（e16）；projection 不 serve R 或更新的 Source Revision 時，列顯示 `PROGRESS_STALLED`，直到這筆紀錄下一個被接受的 `working` 或回報（§7.2） | §7.4 Silence「Its row shows `PROGRESS_STALLED` until the next "still working" or report taken on the record」 |
| b4 | `expired` | `working` | `expired` | `ignored`，什麼都不變 | §7.4 Still working「an earlier holder does not extend the current holder's offer」 |
| b5 | `expired` | `failed` | `expired` | `ignored` | §7.4 Reports「taken only from the current offer's token; an earlier holder's is `ignored`」 |
| b6 | `taken` | `confirm` 回 `write` | `confirmed` | `write` 與 `write_within_s` | §7.4 Confirmations「whole seconds left in the record's write window when the platform answered, rounded down」 |
| b7 | `expired` | `confirm` 回 `write`（`seq` 與 generation 不變、這個 `seq` 沒有 ack、target 沒變、沒有別的寫入在 window 裡，同 c6） | `confirmed` | 同 b6；次數到上限後，較早的 token 再 `confirm` 開的寫入窗口也帶著最後一次交付的標記，它沒有成功結束一樣停止（〈失敗的上限〉，#507） | §7.4 Offers「the earlier holder's token stays valid for a confirmation while the `seq` and the generation are unchanged」 |
| b8 | `taken` 或 `expired` | `confirm` 回 `discard` | `dropped` | owner 丟掉工作，不回報；還欠的話紀錄會再交 | §7.4 Reports「A `failed` of a dropped result, for example after `discard`, is not sent」 |
| b9 | `taken` 或 `expired` | `confirm` 回 `done` | `dropped` | owner 丟掉工作，不回報 | §7.4 Confirmations「Drops its work; nothing is owed for it」 |
| b10 | `taken` | `failed` | `failed` | `taken`；交付結束；k 次連續失敗後，下一次交付不早於 30 秒 × 2^(k−1)，最多 1 小時（移除 5 分鐘）；這份交付是寫入的第 `max_failed_reports` 次交付時，紀錄停止，不再交付（〈失敗的上限〉，#507） | §7.4 Reports「the next offer comes no sooner than 30 seconds × 2^(k−1), at most 1 hour, or 5 minutes for a removal」 |
| b11 | `taken` 或 `expired` | `skipped`（不是移除） | `skipped` | `taken`（`seq` 規則同 `done`） | §7.4 Reports「Taken by the same `seq` rule as `done`, with no confirmation」 |
| b12 | `taken` 或 `expired` | `seq` 被 raise（target 變了，或 Redo）；`taken` 遇到 b25 那種 raise 除外 | `ended by raise` | 之後的 `confirm` 得到 `discard`；紀錄立刻再交 | §7.4 Confirmations「An offer not yet confirmed holds nothing back」 |
| b13 | `taken` 或 `expired` | Reset | `ended by raise` | token 得到 `discard`；它的回報與 `working` 是 `ignored` | §7.4 Declarations「A token of an earlier generation gets `discard`, and its reports and "still working" are `ignored`.」 |
| b14 | `confirmed` | 同一個 token 再 `confirm`（這個 `seq` 已經 ack 時得到 `done`，c2；target 變了而還沒 raise 時得到 `discard`，c3；b19 的 raise 之後得到 `discard`，c1） | `confirmed` | `write`，剩下的秒數，不延長 | §7.4 Confirmations「with the time left and without extending the window」 |
| b15 | `confirmed` | `working` | `confirmed` | `ignored`；window 不延長；保留的交付在它的 write window 裡也一樣 | §7.4 Still working「a write window is not extended (F1)」；§7.4 Kept offers「in its write window it is `ignored`, as for any offer」 |
| b16 | `confirmed` | `done` | `done` | `taken`；記下 ack；若 window 期間 `seq` 被 raise，紀錄仍欠 | §7.4 Reports「records the token's generation, `seq`, action and revision as acknowledged」 |
| b17 | `confirmed` | window 結束，沒有回報 | `window ended` | 交付結束，算一次連續失敗（保留的交付不算，紀錄立刻再交，列照樣顯示 `PROGRESS_STALLED`）；紀錄 possibly held，還欠就再交；這份是第 `max_failed_reports` 次交付時紀錄停止，不再交（e16）；次數到上限後，較早的 token 再 `confirm` 開的寫入窗口也帶著這個標記，它沒有成功結束一樣停止 | §7.4 Silence「A write window that ends with no report ends the offer the same way」 |
| b18 | `confirmed` | `failed`（目前交付的 token，generation 是目前的；Reset 之後見 b20） | `confirmed` | `taken`；交付結束，window 開到時間到、或那次寫入的 `done` 被接受為止，因為放棄的寫入仍可能落地；這份是第 `max_failed_reports` 次交付時紀錄停止（b10）；次數到上限後，較早的 token 再 `confirm` 開的寫入窗口也帶著這個標記，它沒有成功結束一樣停止。保留的交付的 `failed` 不算連續失敗，也不會停止紀錄 | §7.4 Reports「since a write the owner gave up on may still land」；§7.4 Kept offers「so a kept offer stops no record」 |
| b19 | `confirmed` | `seq` 被 raise | `confirmed` | 交付結束，window 保留；之後的 `done` 記下的是較舊的 `seq`，紀錄仍欠；window 結束時紀錄再交 | §7.4 Reports「it records a true, older state」 |
| b20 | `confirmed` | Reset | `confirmed` | window 保留；這個寫入的回報 `ignored` | §7.4 Declarations「that write's report is `ignored`」 |
| b21 | `window ended` | `done` | `done` | 規格的接受條件只看最後放行的寫入的 generation 與 `seq`，沒有提到 window 是否已結束；所以沒有更新的寫入被放行時，這個 `done` 依條件是 `taken`。寫入晚於 window 是 owner 違反義務（F1），平台看不到 | §7.4 Reports「A `done` is taken only when the last write let through has the token's generation and `seq`」 |
| b22 | `window ended` | 同一個 token 再 `confirm` | `confirmed` 或 `dropped` | 保留的交付的 token 在這裡得到 `discard`：保留的交付只有一個 write window。其他 token 和任何 token 一樣由答案表決定：`write` 那一列的條件都成立時，得到 `write` 和一個新的 write window；否則得到 `done` 或 `discard` | §7.4 Confirmations「A token that asks again after its window has ended is judged as any token is: `write`, with a new window, when the conditions of the table hold.」 |
| b23 | `confirmed` | `skipped`（不是移除） | `skipped` | `taken`（`seq` 規則同 `done`，不需要 `confirm`）；window 開到時間到 | §7.4 Reports「Taken by the same `seq` rule as `done`, with no confirmation」 |
| b24 | `ended by raise`（因 `seq` 被 raise） | `skipped`，token 的 `seq` 高於已記下的 ack | `skipped` | `taken`；紀錄在較舊的 `seq` 結清，仍欠 | §7.4 Reports「An acknowledgement of a `seq` below the record's leaves the record owed」 |
| b25 | `taken` | `seq` 被 raise，而且是 a26 那種：同一份文件更新的 Source Revision，被取代的修訂不是撤回的版本做的 | `kept` | token 照樣有效；紀錄不交給任何人；keep end 是這一刻加上 `wait_s` | §7.4 Kept offers「A raise of a record's `seq` **keeps** the record's current offer, which is then a **kept offer**, when all three conditions hold.」 |
| b26 | `kept` | `working` | `kept` | `taken`；due time 延後，最多到 keep end；`stage`、`progress` 不進列的 `details` | §7.4 Kept offers「and stores no `stage` or `progress`」 |
| b27 | `kept` | `confirm` 回 `write`（c1c） | `confirmed` | 同 b6；寫進去的是這個 token 的那一版 | §7.4 Kept offers「The answer records the write as confirmed at the token's `seq`, opens the write window and makes the record possibly held」 |
| b28 | `kept` | `confirm` 回 `done`（c1a：這個 `seq` 已經被較早持有者的 `skipped` 或晚到的 `done` ack），或 `discard`（c1b：`declare` 還沒走到的 Knowledge Profile 變更） | `dropped` | owner 丟掉工作，不回報。`done` 讓保留的交付結束，新版立刻交；`discard` 不結束交付 | §7.4 Kept offers「That answer ends the kept offer」；「As for any token, that answer does not end the offer」 |
| b29 | `kept` | `failed` | `failed` | `taken`；交付結束；錯誤記在這份交付自己的那一版，不算新版的失敗；新版立刻交，不等重試間隔 | §7.4 Kept offers「A kept offer's `failed` therefore shows on the rows §5.5 gives it for that revision, and not as a failure of the later one」 |
| b30 | `kept` | `skipped` | `skipped` | `taken`；紀錄在較舊的 `seq` 結清，仍欠；新版立刻交；沒有列顯示 `skipped` | §7.4 Kept offers「The acknowledgement is of the offer's `seq`, which is below the record's, so the record stays owed.」 |
| b31 | `kept` | due time 到了：保留之後沒送過 `working` 是沉默，送過就是到了 keep end | `ended by raise` | 之後的 `confirm` 得到 `discard`，`working` 與 `failed` 是 `ignored`；新版立刻交，不算連續失敗。沉默時列顯示 `PROGRESS_STALLED`；到了 keep end 不算 stall，不顯示錯誤 | §7.4 Kept offers「That due time is silence (Silence) when no "still working" was taken on the offer since the first keep, and the keep end when one was.」 |
| b32 | `kept` | 不保留的 raise（a31），或 Reset | `ended by raise` | 同 b12、b13 | §7.4 Kept offers「Any other raise ends the offer.」 |
| b33 | `kept` | 這個 token 的回報發現它的 `seq` 已經 ack：較早持有者的 `skipped` 或晚到的 `done` 已經被接受，之後它自己再送 `done` 或 `skipped` | `ended by raise` | 回報是 `ignored`（重送）；保留的交付結束，新版立刻交。這時的 `failed` 照 b29 被接受並結束交付；`working` 照 b26 是 `taken`，不結束交付 | §7.4 Kept offers「The `confirm` answers `done` and the report is `ignored` as a resend (Reports); either ends the kept offer.」 |

```mermaid
stateDiagram-v2
  state "taken" as taken
  state "kept" as kept
  state "expired" as expired
  state "confirmed" as confirmed
  state "done" as done
  state "skipped" as skipped
  state "failed" as failed
  state "dropped" as dropped
  state "ended by raise" as raised
  state "window ended" as windowended
  [*] --> taken : b1
  taken --> taken : b2
  taken --> expired : b3
  expired --> expired : b4 b5
  taken --> confirmed : b6
  expired --> confirmed : b7
  taken --> dropped : b8 b9
  expired --> dropped : b8 b9
  taken --> failed : b10
  taken --> skipped : b11
  expired --> skipped : b11
  taken --> raised : b12 b13
  taken --> kept : b25
  kept --> kept : b26
  kept --> confirmed : b27
  kept --> dropped : b28
  kept --> failed : b29
  kept --> skipped : b30
  kept --> raised : b31 b32 b33
  expired --> raised : b12 b13
  raised --> skipped : b24
  confirmed --> confirmed : b14 b15 b18 b19 b20
  confirmed --> done : b16
  confirmed --> skipped : b23
  confirmed --> windowended : b17
  windowended --> done : b21
  windowended --> confirmed : b22
  windowended --> dropped : b22
```

### c. 答案與結果的決策表

每張表由上往下，第一個成立的那一列決定結果。`confirm` 的表照規格定的判定順序：「The platform judges in
the table's terms in this order: the token's generation and `seq`, then the acknowledgement, then the
target, then another worker's window.」其他表裡兩個條件同時成立而規格沒有說哪個優先的地方，寫在表下。

**所有 `/handoff/v1/` 呼叫共用的答案**

規格定了 `403` 先於 body 的檢查（「Canonical processing's credential is `403` whatever a JSON body holds.」）；
`503` 先於格式不合的 JSON body 的 `400`，是平台今天的順序（`src/kp_admission/api.py` 的 `/handoff/v1/`
router 先檢查呼叫者與 restore，再檢查 body）；body 不是 JSON 時，FastAPI 在這些檢查之前就回 `400`，restore
還沒套用時也一樣。

| # | 條件 | 答案 | 規格 |
|---|---|---|---|
| g1 | 沒有登記為 projection 的憑證 | `401` | §7.4 Identity and registration「A call without a registered projection credential is `401`」 |
| g2 | canonical processing 的憑證 | `403` | §7.4 Identity and registration「canonical processing's is `403`」 |
| g3 | 登記的 projection，而平台資料庫的 restore 已宣告、還沒套用 | `503` `UNAVAILABLE` | §7.4 Declarations「`api` answers `503` `UNAVAILABLE` on `/handoff/v1/` to a registered projection」 |
| g4 | JSON body 不合格式 | `400`，什麼都不變 | §7.4 Identity and registration「A body that breaks the shapes below is `400` and changes nothing.」 |
| g5 | 有任何一個 token 簽章不對，或屬於別的 projection | 整個呼叫 `400` | §7.4 Offers「A token whose signature fails, or of another projection, is `400` for the whole call」 |

**`confirm` 的答案（每個 token 一個）**

| # | 條件 | 答案 | owner 該做的 | 規格 |
|---|---|---|---|---|
| c1 | token 的 generation 不是目前的（包括資料庫 rewind 之前發出的 token，以及 Reset 之前已放行、window 還開著的 token）；或 token 的 `seq` 已經不是紀錄的（任何一次 raise：新版、刪除、Knowledge Profile 變更、Redo），即使那個 `seq` 在 raise 之前已經 ack，即使這個 token 的 window 還開著。這筆紀錄還沒結束的保留交付的 token 除外（c1a 到 c1c） | `discard` | 丟掉工作，不回報；還欠的話紀錄會再交 | §7.4 Confirmations「a token of an earlier generation, or one whose `seq` is no longer the record's (any raise: a new revision, a deletion, a profile change, a redo), even when that `seq` was acknowledged before the raise, except the token of the record's kept offer while that offer has not ended」 |
| c1a | token 的 `seq` 低於紀錄的，它是這筆紀錄的保留交付的 token，交付還沒結束；那個 `seq` 在本 generation 已經 ack（較早持有者的 `skipped`，或它晚到的 `done`） | `done`；保留的交付結束，新版立刻交 | 丟掉工作，不回報 | §7.4 Kept offers「That answer ends the kept offer」 |
| c1b | 同 c1a 的 token；現在算出的 target 不是紀錄的（`declare` 還沒走到的 Knowledge Profile 變更） | `discard`；不結束交付 | 丟掉工作，不回報 | §7.4 Kept offers「As for any token, that answer does not end the offer」 |
| c1c | 同 c1a 的 token；那個 `seq` 沒有 ack、現在算出的 target 是紀錄的而且是一個版本、沒有別的寫入在 window 裡 | `write`，帶 `write_within_s`，打開 write window；已經放行、window 還開著時是剩下的秒數，不延長 | 在期限前寫完這個 token 的那一版，或放棄；寫完送 `done` | §7.4 Kept offers「unless the token is that of the record's kept offer and the offer has not ended」 |
| c2 | 紀錄在本 generation 已經 ack 在 token 的 `seq`（`done` 或 `skipped`；包括 `done` 已被接受後再問、`skipped` 之後 window 還開著的已放行 token） | `done` | 丟掉工作，不回報 | §7.4 Confirmations「The token's generation is the projection's current one, its `seq` is still the record's, and the record is acknowledged at that `seq` in that generation (`done` or `skipped`)」 |
| c3 | 現在算出的 target 不是 token 的，而紀錄還沒被 raise（`declare` 還沒走到的 Knowledge Profile 變更；刪除、被取代與 rebind 在自己的交易裡 raise，落在 c1） | `discard` | 丟掉工作，不回報；還欠的話紀錄會再交 | §7.4 Confirmations「a target that changed and is not raised yet (a Knowledge Profile change `declare` has not reached; a deletion, a supersession and a rebind raise the record in their own transaction)」 |
| c4 | 別的 worker 的寫入在 window 裡 | `discard` | 丟掉工作，不回報；還欠的話紀錄會再交 | §7.4 Confirmations「or another worker's write of the record in its window」 |
| c5 | token 已經被放行，它的 window 還開著（上面幾列都不成立：generation 是目前的、`seq` 仍是紀錄的、沒有 ack、target 沒變） | `write`，`write_within_s` 是剩下的秒數，不延長 | 在原來的期限前寫完，或放棄 | §7.4 Confirmations「A token already let through answers `write` again while its window is open, its `seq` is still the record's, that `seq` is not acknowledged and the target stands, with the time left and without extending the window」 |
| c6 | 其他：generation 是目前的、`seq` 等於紀錄的、紀錄在本 generation 沒有 ack 在這個 `seq`、現在算出的 target 等於 token 的、沒有別的寫入在 window 裡 | `write`，帶 `write_within_s`，打開新的 write window | 在期限（送出 `confirm` 的時刻加上 `write_within_s`）前寫完，或放棄；寫完送 `done` | §7.4 Confirmations「The owner's deadline is the moment it sent the confirmation plus `write_within_s`」 |

表下：

- c1a 到 c1c 只給保留的交付自己的 token。保留之前就逾期的較早持有者，token 的 `seq` 和它相同，得到 c1 的
  `discard`；保留的交付的 window 結束之後、或 window 期間又被 raise 之後再問，也是 `discard`（§7.4 Kept offers
  「a kept offer has one write window」）。
- 一個 token 的 `done` 被接受後再問，在那之後 `seq` 沒被 raise 時得到 `done`（c2），被 raise 了就是 c1 的
  `discard`；它的 write window 也已經結束（a10）。
- c3 的 `discard` 不結束那份交付：「A `discard` for a target that changed and is not raised yet does not
  end the offer. The offer runs out at its due time and counts as a failure in a row, as any silent offer
  does」；「the record is offered again once the retry interval of that failure has passed too」，除非
  `declare` 先 raise 它，那時交付結束、紀錄還欠著的話立刻再交（§7.4 Confirmations，#433）。所以這種紀錄
  最快在 `take`（或最後一次 `working`）之後 `wait_s` 加上 30 秒再交。再交時 owner 可能又得到 `discard`，直到 `declare` 走到
  這份文件；這只在 `declare` 落後超過等待時限時發生。owner 照樣丟掉工作、不回報。

`working` 與 `report` 的每個結果是一個物件 `{"result"}`，`refused` 另帶 `reason`（§7.4 Reports）。

**`report` 的結果：`done`（每項一個）**

| # | 條件 | 結果 | owner 該做的 | 規格 |
|---|---|---|---|---|
| r1 | token 的 generation 不是目前的 | `ignored` | 什麼都不做 | §7.4 Declarations「its reports and "still working" are `ignored`」 |
| r2 | generation 與 `seq` 和已記下的 ack 相同（重送） | `ignored`；token 是保留的交付的時候，那份交付結束（b33） | 什麼都不做 | §7.4 Reports「The same generation and `seq` again is `ignored` (a resend)」 |
| r3 | `seq` 低於本 generation 已記下的 ack（較早 generation 的 ack 算沒有） | `ignored` | 什麼都不做 | §7.4 Reports「a lower `seq` is `ignored` and changes nothing」 |
| r4 | 最後放行的寫入不是這個 token 的 generation 與 `seq` | `refused`，`UNCONFIRMED` | 這是程式錯誤（沒有先 `confirm`），或被更新的寫入超過；紀錄仍欠，會再交 | §7.4 Reports「A `refused` item is a defect in the owner's program, or a report overtaken by a newer write」 |
| r5 | 其他：generation 是目前的、`seq` 高於本 generation 已記下的 ack（較早 generation 的 ack 算沒有；Reset 不 raise `seq`，所以 Reset 後的新 token 可以和舊 ack 同一個 `seq`）、最後放行的寫入就是這個 token 的 | `taken`；記下 ack；若 `seq` 低於紀錄的，紀錄仍欠 | 什麼都不做 | §7.4 Reports「It is `taken` when the token's generation is current and its `seq` is above the acknowledged one (an acknowledgement of an earlier generation counting as none)」 |

表下：一個 `done` 同時符合 r3（`seq` 較低）與 r4（從沒被放行）時回 `ignored`：「The platform judges a
`done` in this order: the token's generation, then the acknowledged `seq`, then the write let through; so a
`done` of a lower `seq` whose write was never let through is `ignored`, not `refused`.」（§7.4 Reports，
#433）。所以 SDK 的 `done` 不把它當作被拒的項目回傳。

**`report` 的結果：`skipped`**

| # | 條件 | 結果 | 規格 |
|---|---|---|---|
| s1 | token 的 generation 不是目前的（移除也一樣） | `ignored` | §7.4 Declarations「its reports and "still working" are `ignored`」 |
| s2 | 是移除 | `refused`，`REMOVAL_NOT_SKIPPABLE` | §7.4 Reports「A removal cannot be skipped」 |
| s3 | generation 與 `seq` 和已記下的 ack 相同，或 `seq` 低於本 generation 已記下的 ack（較早 generation 的 ack 算沒有） | `ignored`；`seq` 相同、token 是保留的交付的時候，那份交付結束（b33） | §7.4 Reports「Taken by the same `seq` rule as `done`」 |
| s4 | 其他 | `taken`；紀錄在這個 `seq` 結清；possibly held 不變；列顯示 `skipped`。保留的交付的 `skipped`（`seq` 低於紀錄的）讓那份交付結束，紀錄仍欠新版，沒有列顯示 `skipped` | §7.4 Reports「The record is settled at that `seq`, and the row shows `skipped`」 |

**`report` 的結果：`failed`**

| # | 條件 | 結果 | 規格 |
|---|---|---|---|
| f1 | token 的 generation 不是目前的（包括 write window 撐過 Reset 的 token） | `ignored` | §7.4 Declarations「its reports and "still working" are `ignored`」 |
| f2 | 目前交付的 token | `taken`；交付結束；紀錄留下錯誤給列看；連續失敗次數加一；這份交付是寫入在這個 `seq` 的第 `max_failed_reports` 次交付時紀錄停止（§7.4 Reports；交付次數在 `take` 時就算了，#507）；紀錄已經停止時，列留下停止時的錯誤；有 write window 的話開到時間到、或那次寫入的 `done` 被接受為止。保留的交付的 `failed`：連續失敗次數不加、不算進新版的 `max_failed_reports`、不會停止紀錄，錯誤記在那份交付自己的那一版，紀錄立刻再交 | §7.4 Reports「taken only from the current offer's token」；§7.4 Kept offers「it adds nothing to the failures in a row, and nothing to the count toward `max_failed_reports` of the later revision」 |
| f3 | 其他（較早的持有者、已結束的交付） | `ignored` | §7.4 Reports「an earlier holder's is `ignored`」 |

`failed` 與 `skipped` 都要帶 §7.3 的錯誤區塊，`done` 不帶（§7.4 Reports「present exactly for
`skipped` and `failed`」）。新的 `seq`，或一個被接受的 `done` 或 `skipped`，讓連續失敗次數從 0 重算。

**`working` 的結果**

| # | 條件 | 結果 | 規格 |
|---|---|---|---|
| w1 | token 的紀錄的目前交付，而且不在 write window 裡 | `taken`；due time 移到現在加上等待時限；記下 `stage` 與 `progress`，沒帶的那一個清掉上一次的值。保留的交付：due time 最多移到 keep end，不記 `stage` 與 `progress` | §7.4 Still working「For the current offer of the token's record, not in a write window」 |
| w2 | 其他 | `ignored`，什麼都不變 | §7.4 Still working「Anything else is `ignored` and changes nothing」 |

**宣告呼叫的結果**（`POST /handoff/v1/resets` 與 `POST /handoff/v1/redos`，body `{"number"}`）

| # | 條件 | 結果 | 規格 |
|---|---|---|---|
| n1 | `number` 高於上一次套用的 | `200` `{"applied": true, "records": <影響的筆數>}` | §7.4 Declarations「`applied` true with the number of records it affects」 |
| n2 | `number` 等於上一次套用的 | `200` `{"applied": false, "records": 0}` | §7.4 Declarations「or false with `records` 0 for the number last applied」 |
| n3 | `number` 低於上一次套用的 | `409` `DECLARATION_STALE`，什麼都不變 | §7.4 Declarations「A lower number is `409` `DECLARATION_STALE` and changes nothing.」 |

`skipped`、`failed`、`working` 的結果，owner 都不需要再做什麼：`taken` 是記下了，`ignored` 是什麼都沒變，
`refused`（s2）和 r4 一樣，是 owner 程式的錯誤，什麼都不變，紀錄仍欠。每一種回報都可以安全重送
（§7.4 Reports「Every report is safe to resend.」）。`confirm` 的答案遺失時，
用同一個 token 再問（§7.4 When the platform is down or a call is lost）。

### d. 宣告：Reset、Redo、平台的 restore、退役

**每個宣告做什麼**

| 宣告 | 誰、怎麼宣告 | 紀錄 | `seq` 與 generation | token | 交付與 write window | Source 看到的 | 規格 |
|---|---|---|---|---|---|---|---|
| Reset | 團隊：`POST /handoff/v1/resets` | 每筆都 possibly held、owed、再交：寫入以 `bulk`（已經欠日常更新的保持 `update`，欠 Redo 的保持 `redo`），移除以 `removal`；儲存已經正確的照樣 `confirm` 再 ack | 一個交易裡產生新的隨機 generation；不 raise `seq`；紀錄在下次被碰到時改寫到新 generation | 舊 generation 的 token：`confirm` 得到 `discard`，回報與 `working` 是 `ignored` | 目前的交付結束，write window 除外；window 裡的寫入保留 window，它的回報 `ignored`，window 結束前不交 | `process` request 的列與 readiness 不變（G1），停止的 `failed` 列除外：request 還沒結清時，它回到一般的 `failed`（e9、e16）；已顯示 `deleted` 的維持 `deleted`（F5）；還沒判定的刪除重新等待，`delete` request 的列顯示 `waiting`（§5.5，#334） | §7.4 Declarations「it mints a new generation for the projection in one transaction」 |
| Redo | 團隊：`POST /handoff/v1/redos` | target 是版本的每筆紀錄由 `declare` 得到新的 `seq`，以 `redo` 交付（已經欠日常更新的也是），排在移除與日常更新之後；宣告之後、`declare` 走到之前被新的版本 raise 的照那次 raise 交付，`declare` 走過它；ack 仍然為真；不再交移除 | `kp-admission declare` 逐份文件 raise `seq`；generation 不變；上一個 Redo 還在 raise 時宣告更高的 Redo，新的取代舊的，從第一份重新 raise | 舊 `seq` 的 token：`confirm` 得到 `discard`，那個 `seq` 已經 ack 或 window 還開著時也一樣（c1） | 照常 | 不變：「rows read revisions, not `seq`」 | §7.4 Declarations「is recorded at once, and `declare` raises the `seq` of the records whose target is a revision」 |
| 平台資料庫的 restore | 平台維運：`KP_HANDOFF_DECLARATIONS` 的 `restore` | 每個 projection 都做一次 Reset | 每次套用都產生新的 generation，不會是 rewind 之前發出的 token 能帶的值 | rewind 之前的 token 得到 `discard` | 宣告了、還沒套用時，`/handoff/v1/` 對登記的 projection 回 `503` `UNAVAILABLE`，`enforce` 什麼都不判；套用後 300 秒內 `take` 什麼都不交 | 同 Reset | §7.4 Declarations「A reset of every projection」 |
| 退役 | 平台維運：`KP_HANDOFF_DECLARATIONS` 的 `retire` | 這個 projection 的紀錄移除 | 不適用 | 退役後還在外面的 token：`confirm` 得到 `discard`，回報與 `working` 是 `ignored`；之後的 `take` 什麼都不交 | 不適用 | 它擋住的刪除在下一次判定時判 | §7.4 Declarations「the deletions they held back are judged at the next run (F4)」 |

兩個團隊宣告都帶一個團隊自己往上加的整數，只有高於上一次套用的才套用（c 節 n1 到 n3）。Redo 要先部署
新程式再宣告：「an update the old program finishes after the declaration settles that record's earlier
`seq` only, so the record is offered again」。平台資料庫 restore 之後，每個團隊比對 summary 裡的
`declarations` 與自己最後的編號，把 rewind 弄丟的 Redo 再宣告一次。

**一個 projection 的宣告狀態**

| 狀態 | 意思 | 名稱 |
|---|---|---|
| `steady` | 沒有進行中的宣告 | 本文的標籤 |
| `reset pending` | summary 的 `reset_pending` 大於 0：上次 Reset 時已經存在的紀錄，還有沒 ack 的 | 本文的標籤（規格：`reset_pending`） |
| `raising` | summary 的 `raising` 大於 0：Redo 或 Knowledge Profile 變更還沒走到的文件（走到之前也算紀錄不會變的文件） | 規格的 `raising` |
| `redo pending` | `raising` 為 0，`redo_pending` 大於 0：上次 Redo 走到、之後還沒 ack 的紀錄，不論以哪種 `kind` 交付 | 本文的標籤（規格：`redo_pending`） |
| `restore not applied` | `KP_HANDOFF_DECLARATIONS` 的 `restore` 高於資料庫記下已套用的編號 | 本文的標籤 |
| `retired` | 紀錄已移除 | 本文的標籤 |

| # | 從 | 事件 | 到 | 平台回答或顯示 | 規格 |
|---|---|---|---|---|---|
| d1 | `steady`、`raising` 或 `redo pending` | Reset 套用（`number` 較高） | `reset pending` | `200` `{"applied": true, "records"}`；summary 的 `declarations.reset` 是這個編號，`reset_pending` 大於 0 | §7.4 Declarations「so the whole projection counts as reset at once and no judgment sees it half done」 |
| d2 | `reset pending` | 再一次 Reset 套用 | `reset pending` | 同 d1 | §7.4 The record「a fresh random value minted by each Reset」 |
| d3 | `reset pending` | Reset 時已經存在的每筆紀錄都在新 generation 下 ack 了（`reset_pending` 為 0），`raising` 與 `redo_pending` 也是 0 | `steady` | summary 的 `reset_pending` 為 0 | §7.4 Declarations「reopens the query side when `reset_pending` (below) is 0」 |
| d4 | `steady` | Redo 套用 | `raising` | `200` `{"applied": true, "records"}`；summary 的 `raising` 大於 0 | §7.4 The record「A change that fans out, a Knowledge Profile change or a declared redo, is recorded first」 |
| d5 | `raising` | `declare` 走完每份文件 | `redo pending` | summary 的 `raising` 為 0，`redo_pending` 大於 0 | §7.4 Declarations「the Documents a recorded Knowledge Profile change or redo has not reached yet」 |
| d6 | `redo pending` | Redo 走到的每筆紀錄都 ack 了（`redo_pending` 為 0，`reset_pending` 也是 0） | `steady` | summary 的 `redo_pending` 為 0；換到新副本的團隊確認 `declarations.redo` 是自己的編號後切換 | §7.4 Declarations「then waits for `raising`, `redo_pending` and `reset_pending` to be 0, since a reset voids every acknowledgement given before it, the redo's among them」 |
| d7 | 任何 | 宣告的 `number` 等於上一次套用的，或較低 | 不變 | 等於：`200`，`applied` 為 false；較低：`409` `DECLARATION_STALE` | §7.4 Declarations「A lower number is `409` `DECLARATION_STALE` and changes nothing.」 |
| d8 | 任何（除 `retired`） | 平台維運把 `restore` 提高到資料庫已套用的編號之上（資料庫還原的 runbook） | `restore not applied` | `/handoff/v1/` 回 `503` `UNAVAILABLE`；`enforce` 不判定 | §7.4 Declarations「the runbook raises the number before any `api` pod serves on the restored database」 |
| d9 | `restore not applied` | CronJob `kp-admission declare` 套用它 | `reset pending` | CronJob 印出 `{"kind", "number", "applied", "records"}`；`restore` 不再高於已套用的編號，`503` 的條件不再成立 | §7.4 Declarations「The CronJob `kp-admission declare` applies it every minute」 |
| d10 | 任何（除 `retired`） | 平台維運宣告退役，沒有 Knowledge Profile 指名這個 projection | `retired` | CronJob 印出 `{"kind", "projection", "number", "applied", "records"}`；之後這個 projection 的呼叫照紀錄已經不在回答，它宣告的 Reset 或 Redo 不影響任何紀錄 | §7.4 Declarations「The projection's records are removed」 |
| d11 | 任何 | 宣告退役，但還有 Knowledge Profile 指名它（或平台不認得這個名稱） | 不變 | 印出的那一行帶 `reason` `PROFILE_NAMES_PROJECTION`（或 `PROJECTION_UNKNOWN`）；這次執行記 log 並以 1 結束 | §7.4 Declarations「A retirement of a projection that a Knowledge Profile still names is not applied」 |
| d12 | `steady` | 一個 Source 的 Knowledge Profile 變更被記下（加入或拿掉這個 projection） | `raising` | summary 的 `raising` 大於 0 | §7.4 Declarations「`raising`, the Documents a recorded Knowledge Profile change or redo has not reached yet」 |
| d13 | `raising`（由 d12 來） | `declare` 走完每份文件 | `steady` | summary 的 `raising` 為 0；走到的紀錄照 a16 欠著 | §7.4 The record「a run that stops is resumed there by the next, every minute, until every walk has finished」 |
| d14 | `reset pending` | `reset_pending` 為 0，`raising` 仍大於 0（Reset 期間宣告了 Redo 或有 Knowledge Profile 變更） | `raising` | summary 的 `reset_pending` 為 0，`raising` 大於 0 | §7.4 Declarations「waits for `raising`, `redo_pending` and `reset_pending` to be 0」 |
| d15 | `reset pending` | `reset_pending` 與 `raising` 為 0，`redo_pending` 仍大於 0 | `redo pending` | summary 的 `redo_pending` 大於 0 | §7.4 Declarations「waits for `raising`, `redo_pending` and `reset_pending` to be 0」 |

d1 到 d6 的狀態可以同時存在（例如 Reset 期間又宣告 Redo）；圖照還沒歸零的數決定狀態，`reset_pending` 優先，
再來 `raising`，再來 `redo_pending`（d14、d15）。從備份還原的團隊在 `reset_pending` 歸零時重新開放查詢端，
不論接著走 d3、d14 或 d15（§7.4 Declarations「reopens the query side when `reset_pending` (below) is 0」）。
`reset_pending` 只算 Reset 時已經存在的紀錄，Reset 之後才建立的不算（§7.4 Declarations「the records that existed at the last reset and
are not acknowledged since」）。

d8 與 d9 讀的 `KP_HANDOFF_DECLARATIONS` 一定要有（沒有宣告時是 `{}`），否則 `api`、`enforce`、`declare`
都不啟動。`restore` 或某個 `retire` 低於已套用的編號（包括套用過之後把 `restore` 拿掉）時什麼都不套用，
印出的那一行帶 `reason` `DECLARATION_STALE`，這次執行以 1 結束（§7.4 Declarations「A number once declared
stays in the value」）。

```mermaid
stateDiagram-v2
  state "steady" as steady
  state "reset pending" as resetpending
  state "raising" as raising
  state "redo pending" as redopending
  state "restore not applied" as restore
  state "retired" as retired
  [*] --> steady
  steady --> resetpending : d1
  raising --> resetpending : d1
  redopending --> resetpending : d1
  resetpending --> resetpending : d2
  resetpending --> steady : d3
  resetpending --> raising : d14
  resetpending --> redopending : d15
  steady --> raising : d4
  raising --> redopending : d5
  redopending --> steady : d6
  steady --> steady : d7 d11
  steady --> restore : d8
  resetpending --> restore : d8
  restore --> resetpending : d9
  steady --> retired : d10
  resetpending --> retired : d10
  steady --> raising : d12
  raising --> steady : d13
```

圖省略的邊：d7 與 d11 是每個狀態上的自迴圈，只畫在 `steady`；d8 與 d10 可以從 `retired` 以外的每個
狀態出發，只畫從 `steady` 與 `reset pending` 出發的。

### e. Source 看到的（判定、`process` request 的列、readiness 的新值與 `delete` request 都已實作）

**實作狀態。** readiness 讀的「每個 projection serve 哪一版」與刪除判定讀 handoff 紀錄（#414，2026-12-07），y10 的停止也已建好
（#412），`process` request 的列與結清也已建好（#332，2026-12-07；§5.5「Built on 2026-12-07 for a `process`
request (#332), and on 2026-12-08 for a `delete` request (#334) and for a row's `taken_at` (#469).」），readiness 的新值與文件的路由也是（#333，2026-12-08），
`delete` request 的狀態與列也是（#334，2026-12-08；§8「and the states a Source sees of the deletion on 2026-12-08 (#334)」）。e2 與 e3 的「今天」
欄逐列標明。owner 的回報透過下面這些規則變成 Source 看到的狀態；owner 不需要自己算。

規則的根據：一個 projection 對一份文件「serve」的是它在文件目前 Resource 的紀錄裡的 Served：最後一個
寫入 `done` 的版本，寫新版期間、`skipped` 之後、Reset 之後都保留，直到一個移除的 `done` 清掉它
（§7.1、§7.4 What a Source sees）。

**e1. 一個 `process` request 的一列（一個 projection）**（#332，2026-12-07 建好）

R 是這個 request 的 Source Revision。列的狀態取第一個成立的：`served`（serve R 或更新的）、`skipped`
（紀錄以 `skipped` ack 了 R 或更新的 target）、`failed`（紀錄因 `max_failed_reports` 停止在 R 或更新的 target
上；或紀錄最後一份以回報或沉默結束的交付，target 是 R 或更新的，而且以 `failed` 回報結束，所以之後一份沉默結束
的交付讓它不再是 `failed`，停止的紀錄除外）、
`waiting`（其他）。`waiting` 在 projection 被判定 stalled 時帶 `PROGRESS_STALLED` 錯誤（§7.2）。

| 狀態 | 名稱 |
|---|---|
| `waiting` | 規格的狀態 |
| `waiting, stalled` | 規格的 `waiting` 帶 `PROGRESS_STALLED`；狀態名是本文的標籤 |
| `served`、`skipped`、`failed` | 規格的狀態 |
| `recorded` | request 結清或 `cancelled`，列不再變；本文的標籤 |

| # | 從 | 事件 | 到 | 規格 |
|---|---|---|---|---|
| e1 | 開始 | canonical processing 成功；Knowledge Profile 當時要求的每個 projection 各一列 | `waiting` | §5.5「From then on it has one row for each projection the Source's Knowledge Profile required at that moment.」 |
| e2 | `waiting`、`waiting, stalled` 或 `failed` | 一個 R 或更新版本的寫入 `done` 被接受（在文件目前的 Resource） | `served` | §5.5「The projection serves R, or a later Source Revision of the Document」 |
| e3 | `waiting` 或 `waiting, stalled` | `skipped` 被接受，target 是 R 或更新的 | `skipped` | §5.5「Its record in the Document's current Resource (§7.4) is acknowledged with `skipped`」 |
| e4 | `waiting` 或 `waiting, stalled` | 紀錄最後一份以回報或沉默結束的交付是這樣的 target，而且以 `failed` 回報結束 | `failed` | §5.5「the last offer of the record that ended by a report or by silence was for such a target and ended with a `failed` report」 |
| e5 | `waiting` 或 `failed`（停止的 `failed` 除外，見 e16） | 最後一份交付在等待時限內沒有回報就結束（那份交付是寫入的第 `max_failed_reports` 次時，見 e16） | `waiting, stalled` | §7.2「The record's last offer ended with no report within its wait (Silence, §7.4), and no "still working" or report has come since」 |
| e6 | `waiting, stalled` | 下一個 `working` 或回報被接受 | `waiting`（或 e2 到 e4 的狀態） | §7.2「the next one clears it」 |
| e7 | `served` | rebind 把文件移到一個還沒 ack 任何東西的 Resource（pilot 沒有 rebind） | `waiting` | §5.5「a rebind moves the Document to a Resource whose record has acknowledged nothing yet」 |
| e8 | `skipped` | target 變了 | `waiting` | §5.5「a `skipped` report belongs to one target, so a new target makes the row `waiting` again」 |
| e9 | 任何 | Reset（或平台資料庫的 restore） | 不變；例外是停止的 `failed`（e16）：request 還沒結清時，這一列回到一般的 `failed`（`retryable`、`message` 與 `occurred_at` 和任何 `failed` 的列一樣），request 等 projection 的下一個答案 | §5.5「A Reset does not: a Source is shown the last acknowledged revision across it (§7.4).」 |
| e10 | 任何 | Redo 的宣告與它的 raise | 不變：`served` 的列與 readiness 都不變。不是 `served` 的列，跟著 redo 的交付走，和任何交付一樣：拿走的時間、`details` 與結果（例如 `skipped` 的列在 redo 的 `done` 被接受後是 `served`） | §7.4 Declarations「It changes no `served` row and no readiness, because rows read revisions, not `seq` (C6, §5.5); a row that is not `served` follows the redo's offer as it follows any offer」 |
| e11 | 任何 | 每一列都 final（`served`、`skipped` 或停止的 `failed`），request 結清：有停止的 `failed` 時為 `failed`，否則 `succeeded` | `recorded` | §5.5「On settling it records the rows as they are, and they change no more」 |
| e12 | 任何 | request 顯示 `succeeded` 或 `failed` 之前，文件的刪除被記下；request 顯示 `cancelled` | `recorded` | §5.5「A `cancelled` request shows the rows as they stood when the deletion was recorded (one an earlier image deleted shows none, §13).」 |
| e13 | 任何 | Source 從 Knowledge Profile 拿掉這個 projection | 這一列離開 | §5.5「A projection the Source removes later leaves the set」 |
| e14 | `failed` | `skipped` 被接受，target 是 R 或更新的 | `skipped`（`skipped` 排在 `failed` 前面） | §5.5「With R the request's Source Revision, the first row that holds gives the projection's `state`」 |
| e15 | 開始 | 平台重新處理（`initiator: platform`）一個 projection 已經 serve 的 Source Revision | `served` | §5.5「so those of the projections that serve it are `served` from the start」 |
| e16 | `waiting`、`waiting, stalled` 或 `failed` | 同一個 target 的第 `max_failed_reports` 次交付沒有成功結束：它的 `failed` 回報被接受（#479），或它的等待時限或 write window 無聲過去（#507）；平台停止交付 | `failed`，final：`retryable` 是 `false`；錯誤是那次 `failed` 回報的，沉默結束的是平台的 `PROGRESS_STALLED`（`cause` 是 `platform`，`occurred_at` 是到期的時間）；之後的沉默與晚到的舊 token 的 `failed`（e5，例如晚到的舊 token 的 window 無聲結束）不改變它；讓紀錄換 `seq` 或 generation 的事（新版、平台重跑、改綁、Redo、Reset，以及讓 target 改變的 Knowledge Profile 變更）讓它回到一般的 `failed`；它的 `done` 讓它 `served`（e2） | §5.5「Yes once the platform has stopped offering the record's target (§7.4 Reports, `max_failed_reports`)」 |

一個從不 `take` 的 projection 不顯示 stalled：它的列沒有錯誤地等著，平台通知它的團隊（§7.2「A
projection that makes no `take` call shows no stall」）。projections 階段的時間上限還沒設，在設定之前
§7.2 的第二個 stall 條件永遠不成立（ADR-0017 Open）。

**保留的交付與這張表**。保留的交付不改上面任何一列的規則（§5.5「It changes no rule of this section, of §5.6 or
of §7.1.」）。R 是舊版，R′ 是保留期間成為 target 的新版，照上面的規則得到：

- 舊版寫入的 `done` 被接受時，R 的 request 的這一列是 `served`（e2），其他列也 final 時它就結清，不等 R′；文件的
  readiness 照 §7.1（每個被要求的 projection 都 serve 一個版本時是 `ready_stale`），`serving[]` 顯示 R 的版號並標
  `stale`。
- R′ 的 request 還是 `processing`，這一列是 `waiting`。R′ 自己的交付被拿走之前，列沒有 `taken_at`，也沒有 R 那一輪的
  `details`。
- 保留期間，R 的 request 的這一列是 `waiting`，帶那次 `take` 的 `taken_at`，沒有 `details`。
- 保留的那一輪回報 `failed`：顯示在 R 的 request 的列，不顯示在 R′ 的（由 #520 的測試驗證）。
- 保留的那一輪回報 `skipped`：沒有列變成 `skipped`，R 的 request 繼續等，和 R′ 的一起結清（e8 的規則）。
- 保留的那一輪沉默結束：R 與 R′ 兩個 request 的列都顯示 `PROGRESS_STALLED`（e5），下一個被接受的 `working` 或回報
  清掉它（e6）。`write` 之後 window 結束而沒有回報也是沉默，`confirm` 之前送過 `working` 也一樣（§7.4 Silence）。到了 keep end 而結束的不算 stall，不顯示錯誤（§7.2「A kept offer that ends at its keep end did not
  end in silence: it is no stall and shows no error」；由 #520 的測試驗證）。

```mermaid
stateDiagram-v2
  state "waiting" as waiting
  state "waiting, stalled" as stalled
  state "served" as served
  state "skipped" as skipped
  state "failed" as failed
  state "recorded" as recorded
  state "left the set" as left
  [*] --> waiting : e1
  [*] --> served : e15
  failed --> skipped : e14
  waiting --> served : e2
  stalled --> served : e2
  failed --> served : e2
  waiting --> skipped : e3
  stalled --> skipped : e3
  waiting --> failed : e4 e16
  stalled --> failed : e4 e16
  failed --> failed : e16
  waiting --> stalled : e5
  failed --> stalled : e5
  stalled --> waiting : e6
  served --> waiting : e7
  skipped --> waiting : e8
  waiting --> waiting : e9 e10
  served --> served : e9 e10
  waiting --> recorded : e12
  served --> recorded : e11 e12
  skipped --> recorded : e11 e12
  failed --> recorded : e11 e12
  stalled --> recorded : e12
  waiting --> left : e13
  stalled --> left : e13
  served --> left : e13
  skipped --> left : e13
  failed --> left : e13
```

e9 與 e10 是 `recorded` 以外每個狀態上的自迴圈，圖只畫在 `waiting` 與 `served`。

**e2. 一份文件的 readiness**

readiness 取第一個成立的：`deleted`、`deleting`、`withdrawn`（pilot 沒有）、`not_ready`、
`canonical_ready`、`partially_ready`、`ready_stale`、`ready`（§7.1 的表）。只算文件目前 Resource 裡的
serve；一個已 `confirm`、還沒 ack 的寫入不算。readiness 不擋任何事（§7.1「Readiness gates nothing」）。

| # | 從 | 事件 | 到 | 規格 | 今天 |
|---|---|---|---|---|---|
| x1 | `not_ready` | 文件有了目前的 Canonical Revision | `canonical_ready` | §7.1「It has one, and no required projection serves a revision of it, or the Source requires none」 | 有（#333）：記下文件第一個目前 Canonical Revision 的交易同時記下 `canonical_ready` |
| x2 | `canonical_ready`、`partially_ready`、`ready_stale` 或 `ready` | 會改變 readiness 的事件之後照 §7.1 的表重算：canonical processing 結束、Source Deletion 的判定、一個被要求的 projection 的回報被接受、finalization（最新的 Source Revision 變了）、Knowledge Profile 變更（包括拿掉一個 projection）、rebind（pilot 沒有） | 表中第一個成立的 | §7.4 Readiness changes「the end of a `process` request's canonical processing and Source Deletion's judgment (each in its own transaction, §5.5, §8), a report taken, a Knowledge Profile change (for the Source's Documents), finalization (for its Documents), and a rebind」 | 有：report 呼叫重算它 `done` 的文件，`set-profile` 重算 Source 的文件，刪除在自己的交易裡設定，`scan` 補上其他的（#414） |
| x3 | `ready` 或 `ready_stale` | Source 在 Knowledge Profile 加入一個 projection | `partially_ready` | §7.1「its Documents that were `ready` or `ready_stale` become `partially_ready` together, with a new `since`」 | 有（#333） |
| x4 | 任何 | Reset（或平台資料庫的 restore）或 Redo | 不變 | §7.4 What a Source sees「A reset voids acknowledgements for the handoff and the deletion judgment, not what a Source is shown」 | 有（Served 跨 Reset 保留，#414） |
| x5 | 任何（未刪除） | Source 刪除文件，刪除被記下 | `deleting` | §7.1「A Source Deletion is recorded and not yet judged complete」 | 有（#334） |
| x6 | `deleting` | 判定：沒有任何 projection 的任何紀錄 possibly held | `deleted` | §8「no record of it, for any projection, is possibly held (§7.4)」 | 有（判定 #414，Source 看到的值 #334） |
| x7 | `deleting` | Reset（判定之前） | `deleting`（重新等這個 projection） | §7.4 What a Source sees「The rows of a deletion not yet judged are F5's own case: its records are possibly held again, so its rows follow §5.5.」 | 有：等這個 projection 重新 ack 移除（判定 #414，Source 看到的值 #334） |
| x8 | `deleted` | Reset（判定之後） | `deleted` | §7.4 Declarations「A Document already shown `deleted` stays `deleted` to its Source while its removal is offered and confirmed again」 | 有 |

圖裡的 x2 只畫了幾條常見的重算結果；x4 只畫在 `ready` 上，其他狀態相同。

```mermaid
stateDiagram-v2
  state "not_ready" as notready
  state "canonical_ready" as canonical
  state "partially_ready" as partial
  state "ready_stale" as stale
  state "ready" as ready
  state "deleting" as deleting
  state "deleted" as deleted
  [*] --> notready
  notready --> canonical : x1
  canonical --> partial : x2
  canonical --> ready : x2
  partial --> stale : x2
  partial --> ready : x2
  ready --> stale : x2
  stale --> ready : x2
  ready --> partial : x3
  stale --> partial : x3
  ready --> ready : x4
  notready --> deleting : x5
  canonical --> deleting : x5
  partial --> deleting : x5
  stale --> deleting : x5
  ready --> deleting : x5
  deleting --> deleted : x6
  deleting --> deleting : x7
  deleted --> deleted : x8
```

**e3. 一次刪除：`delete` request 與它的列**

| # | 從 | 事件 | 到 | 規格 | 今天 |
|---|---|---|---|---|---|
| y1 | 開始 | `DELETE /v1/documents/{document_id}` | request `processing`，文件 `deleting`；每筆紀錄的 `seq` 被 raise；記下刪除時 Source 要求的每個 projection 各一列，依 y2 的規則是 `waiting` 或 `removed`；還沒顯示 `succeeded` 或 `failed` 的 `process` request 顯示 `cancelled` | §8「The deletion is recorded: the catalog fields are cleared, the content reads refuse (§5.9), and each record's `seq` is raised (§7.4)」 | 有：raise（#412）；`process` request 的 `cancelled`（#332）；`delete` request 的 `processing` 與列（#334）；列也包括當時持有這份文件、Source 沒有要求的 projection |
| y2 | 列 `waiting` | 這個 projection 對這份文件的每筆紀錄都不再 possibly held（移除 `confirm` 並 ack；或從沒放行寫入） | 列 `removed` | §5.5「A row is `waiting` while any record of the projection for the Document is possibly held (§7.4), else `removed`.」 | 有（#334） |
| y3 | 列 `removed` | 判定之前，Reset 讓紀錄又 possibly held | 列 `waiting` | §5.5「A row is `waiting` while any record of the projection for the Document is possibly held (§7.4), else `removed`.」 | 有（#334） |
| y4 | 沒有列 | 判定之前，一個原本不在列裡的 projection 有紀錄 possibly held | 新增一列 `waiting` | §5.5「and any other projection with a record possibly held then or later, until the judgment (after a reset, for example)」 | 有（#334） |
| y5 | request `processing` | 判定（`enforce` 每分鐘跑）：沒有任何紀錄 possibly held | request `succeeded`，文件 `deleted`；列與 `held_by` 記下，不再變 | §5.5「The rows, and the Document's `held_by`, are recorded at the judgment and change no more.」 | 有（判定 #414，`succeeded`、列與 `held_by` #334） |
| y6 | request `succeeded` | Reset | 不變；平台內部再交並確認移除 | §5.5「After a reset the platform offers and confirms the removal again (F5)」 | 有（移除照 handoff 再交） |
| y7 | request `succeeded` | projection 在判定之後對這份文件回報任何東西 | 不變；Source 看不到，由平台 owner 處理 | §5.5「the Source is shown nothing」 | 有 |
| y8 | request `processing` | 記下刪除 10 分鐘後還沒 `succeeded` | `processing`，帶錯誤 `DELETION_STALLED`，直到 `succeeded` | §5.5「`error` is `DELETION_STALLED` (§12) from 10 minutes after the deletion was recorded」 | 有（#334） |
| y9 | request `processing` | 擋住它的 projection 退役 | 它的紀錄被移除，不再 possibly held，它的列變成 `removed`（y2 的規則）；刪除在下一次判定時判 | §8「A retired projection holds nothing back (F4).」 | 有（判定 #414，列 #334）；記下刪除時不在列裡的 projection 退役後，它的列不再出現 |
| y10 | request `processing` | 平台資料庫的 restore 已宣告、還沒套用 | 不判定 | §8「while a declared restore of the platform's database is not yet applied, this CronJob judges nothing」 | 有（#412） |

擋住判定的永遠是個別紀錄：一個不拉的 projection、一個還沒重新 ack 的 Reset、一個開著的 write window，
各自只擋自己的紀錄（§7.4 What a Source sees「each hold back only their own records」）。唯一全平台的
停止是 y10。

圖以一個 projection 的一列為主體；y5 與 y9 要求所有列都是 `removed`。

```mermaid
stateDiagram-v2
  state "processing, row waiting" as rowwaiting
  state "processing, row removed" as rowremoved
  state "succeeded, deleted" as deleted
  [*] --> rowwaiting : y1 y4
  [*] --> rowremoved : y1
  rowwaiting --> rowremoved : y2
  rowremoved --> rowwaiting : y3
  rowwaiting --> rowwaiting : y8 y10
  rowremoved --> rowremoved : y8 y10
  rowwaiting --> rowremoved : y9
  rowremoved --> deleted : y5
  deleted --> deleted : y6 y7
```

## 第三部分：SDK

### SDK 是什麼

SDK 是 Python 套件 `kp_sdk`，發行成 wheel `kp-sdk`（版本寫在 `sdk/pyproject.toml`）：只含
`kp_sdk`，相依只有 `httpx`，支援 Python 3.12 以上（CI 驗 3.12 與 3.14）。在 repo 根目錄執行
`uv build --wheel sdk`，再 `pip install sdk/dist/kp_sdk-*.whl`。版本在 pilot release 之前不變，所以已經裝過的環境更新時要加
`--force-reinstall`，否則 pip 看到版本相同就不裝。kp-sdk 0.y 只呼叫 v1 的路由（`/handoff/v1/`、
`/read/v1/`、`/authz/v1/`、`/v1/`）。原始碼在 `src/kp_sdk/`。owner 寫的程式只依賴 `kp_sdk.handoff` 這個介面，它有兩個實作：
`kp_sdk.handoff_client.HandoffClient` 對真的 api 呼叫規格 §7.4 的路由，`kp_sdk.fake_platform.FakePlatform`
是記憶體裡的平台，給單元測試與範例用。換掉實作時 owner 的程式與測試不用改：
`tests/test_handoff.py` 的測試用同一個 fixture 對兩者各跑一次（只對 fake 跑的，見下面〈測試〉）。兩個範例
owner 在 `examples/`；第三個例子是 reference projection（下面〈真的儲存：reference projection〉）。SDK 是
一個 Python 函式庫，在團隊自己的 Temporal activity 裡呼叫，沒有要另外部署的程序（E2）。

`HandoffClient(base_url, credential, projection)`：`credential` 是 projection 的服務憑證，登記在
`KP_PIPELINES`（`track` 是 projection 的名稱），也登記在 `KP_AUTHZ_PEP_CREDENTIALS` 給 `/read/v1/` 的讀取用
（§7.4 Identity and registration）。每個呼叫都可以重送（§7.4 When the platform is down or a call is
lost），所以連線中斷、`429` 與 `5xx` 由 client 重送；仍被拒的丟 `kp_sdk.PlatformError`，`409` 也一樣。
超過 1000 項的清單分成幾次呼叫送出。一個 `take` 的答案遺失時，它交出的文件要等滿等待時限才再交，owner
看不到它們。client 用完要關掉：`async with HandoffClient(base_url, credential, projection) as handoff:`。

### 你寫的：每個呼叫

| 呼叫 | 用途 | 對應的規格呼叫 |
|---|---|---|
| `take(limit)` | 拿現在欠著的文件，最多 `limit` 份；移除先、日常更新次、大量工作最後（C5）。每份是一個 `Work`：`uid`、`resource_id`、`kind`、要寫的 `canonical_revision_id`（移除時是 `None`）。`kind` 是 `removal`、`update`、`redo`（宣告的 Redo）或 `bulk`（Reset 之後重交的寫入、新加入的 projection 的補齊、平台自己開的 request 產生的新版本；取代撤回版本的修訂是 `update`）。一次拿多少由你決定，1 到 1000（§7.4 Offers）；範例的做法是 `per_document.py` 一次 20 份、`per_resource.py` 最多 50 份而且不超過空位（〈歷史長度與同時進行的變更〉）。拿到的每一份都在等：`wait_s` 是「How long an offer of a revision waits for a report before the record is offered again」（§7.4 Identity and registration），移除是 `removal_wait_s`，比較短，而且排在最前面。所以一次拿的份數要在這段時間裡回報得完，或送 `working`；拿你開始得了的，不要拿了再靠 `working` 讓排著的文件不過期（〈歷史長度與同時進行的變更〉）。空的答案表示現在沒有欠的；多久再拉由你決定（§7.4 Offers「The owner pulls again when it wants more」），reference projection 空的答案之後停 1 秒；有欠的工作而 15 分鐘沒有 `take` 時，平台發警示，只拿移除的 `take` 也算一次 `take`。`take(limit, removals_only=True)` 只拿移除，順序與上限相同，讓手上的工作已經滿了的 owner 照樣拿到移除（#476）；比這個選項舊的 api 回 `400` `INVALID_ARGUMENT`，SDK 丟 `PlatformError`。兩個範例在等的時候只拿移除：`per_resource.py` 在空位全滿與接續前、`per_document.py` 在一輪進行中，每 `removal_poll` 秒一次（〈歷史長度與同時進行的變更〉） | `take`：`POST /handoff/v1/offers` |
| `content()`、`artifact()` | 讀那一版的 Canonical content 與產物，用的是規格 §5.9 的兩個讀取 | `GET /read/v1/documents/...` |
| `document_fields(uid)` | 讀文件現在的 `title`、`source_url` 與 Source Metadata，回傳 `DocumentFields`，Source 沒給的是 `None`，Source 清掉的 `metadata` 是 `{}`；`metadata` 是規格 §6.5 的儲存形式。`DocumentFields` 的 `repr`、`str` 與 f-string 不印出值，但 `dataclasses.asdict()`、`vars()` 與讀欄位都拿得到值：這個型別擋不住呼叫端把欄位寫進 log，也擋不住 Temporal 的 data converter：當作參數或回傳值傳出去，三個值照樣進 history。`Work` 不帶它們，只改它們的變更也不交付（a22），所以在寫入那份文件的 activity 裡讀（下面〈workflow 只傳識別，資料在 activity 裡讀〉）。文件已刪除時丟 `PlatformError` `410` `DOCUMENT_DELETED`，不存在時 `404` `DOCUMENT_NOT_FOUND` | `GET /read/v1/documents/{document_uid}` |
| `confirm(works)` | **每次**寫入自己的儲存之前問平台，移除也一樣，儲存已經有那一版時也一樣。逐份回一個 `Confirmation`：`answer` 是 `Answer.WRITE`（現在寫）、`Answer.DONE`（已經 ack，丟掉工作，不回報）或 `Answer.DISCARD`（丟掉工作，不回報；還欠著的話平台會再交）；`time_left()` 是寫入還剩幾秒，一律在寫入時讀，見下面〈寫入的期限〉。平台回答時已經沒有時間的 `write` 回成 `DISCARD`；`WRITE` 到寫入時仍可能沒有時間 | `confirm`：`POST /handoff/v1/confirmations` |
| `done(works)` | 寫好了（發布出去的內容已經反映它），或移除完成。這就是 ack（B4）。只在同一份 `Work` 的 `confirm` 回 `write` 之後送 | `report`，`outcome` 為 `done` |
| `skipped(works, reason, cause)` | 刻意不寫這一版；也是 ack。移除不能 `skipped`。和 `failed` 怎麼選，見第一部分〈團隊自己要做的〉的「`failed` 還是 `skipped`」 | `report`，`outcome` 為 `skipped` |
| `failed(works, reason)` | 失敗；平台之後再交，間隔一次比一次長（B6）。和 `skipped` 怎麼選，見第一部分〈團隊自己要做的〉的「`failed` 還是 `skipped`」 | `report`，`outcome` 為 `failed` |
| `working(works, stage, progress)` | 還在做；平台多等一個等待時限（B5）。Source 在列的 `details` 看得到 `stage` 與 `progress`（`served` 的列除外；交付結束後仍留著，§5.5），所以不要放別份文件的資訊；`failed` 的原因也一樣。`confirm` 回 `write` 之後的 write window 不能延長。沒帶 `stage` 或 `progress` 的呼叫會清掉 Source 看到的值（client 把兩者都送成 null），所以只為延長等待的呼叫要再帶一次 | `working`：`POST /handoff/v1/progress` |
| `declare_reset(number)`、`declare_redo(number)`、`get_summary()` | 團隊的兩個宣告與 summary，見下面〈團隊的兩個宣告〉 | `POST /handoff/v1/resets`、`POST /handoff/v1/redos`、`GET /handoff/v1/summary` |

回報與 `confirm` 都把拿到的 `Work` 原樣交回（owner 自己組出來的 `Work` 沒有 token，兩個實作都丟
`ValueError`）。一次可以帶多份，逐份得到結果：以 Resource 為單位的 owner 在一次生成結束時一起確認、
一起回報（D1、D1′）。處理的單位、平行度、湊批的大小與時機都由你的 workflow 決定，換掉它們不用改 SDK。

**回報的回傳值。** `done`、`skipped`、`failed` 回傳被平台拒絕（`refused`）的項目：一串 `Refused`，
每個帶 `work` 與 `reason`（`UNCONFIRMED`、`REMOVAL_NOT_SKIPPABLE`），沒有被拒的就是空的。SDK 同時記一行
WARNING log，帶 `reason`、`document_uid`、`resource_id`、`canonical_revision_id` 與 `kind`，不帶 token；
不丟例外。規格說被拒的項目是 owner 程式的錯誤，或被較新的寫入超過的回報：它不改任何東西，紀錄仍然欠著，
會再交（§7.4 Reports）。`taken` 與 `ignored` 不回傳，因為回報都可以重送。

**空的清單。** 用空的清單呼叫 `confirm`、回報或 `working`，SDK 不送請求，直接回空的結果；兩個實作相同。
規格的每個呼叫要 1 到 1000 項（§7.4）。所以兩個範例直接用可能是空的清單呼叫，不先檢查。

**`failed` 與 `skipped` 的錯誤區塊。** 規格的回報要帶 §7.3 的錯誤區塊，`domain`、`reason`、`message`、
`retryable` 必填。SDK 只收 owner 的 `reason`（`skipped` 另收 `cause`），`HandoffClient` 這樣填：`domain`
是 projection 的名稱，`reason` 是 owner 給的，`message` 也是同一個 `reason`，`retryable` 在 `failed` 為
真、在 `skipped` 為假；`skipped` 的 `cause` 放在 `metadata.cause`。Source 在列上看得到這個區塊的 `reason`，`cause` 是 `source` 時
也看得到 `message`（§5.5），所以 `reason` 裡不要放別份文件的資訊。

每個答案、每種回報結果下 owner 該做什麼，在第二部分的 c 節。

### 關聯欄位與 log

一份文件從 Source 送出到 projection 寫入，每一步用哪個識別、各自的意思、在哪裡出現、用哪個鍵查，寫在
[Source API 文件 §6.5](../api/source-api.md#65-one-document-end-to-end)，本節不重寫，只寫 owner 這一側（#584）。
要點：一份文件的全部用 `document_uid` 查；一個版本用 `document_uid` 加 `source_revision_id` 查，Source 從 finalize
的回應拿到這兩個；`trace_id` 代表一次呼叫（帶了同一個 `traceparent` trace id 的幾次呼叫共用一個）。

- **SDK 自己記的。** `HandoffClient.take` 對拿到的每份 offer 在 logger `kp_sdk.handoff_client` 記一行 INFO：

  ```text
  offer taken: trace_id=… document_uid=doc_… resource_id=… kind=update source_revision_id=srv_… canonical_revision_id=crv_…
  ```

  `trace_id` 是那次 `take` 呼叫回應的 `X-Trace-Id`，平台記這次 `take` 的那一行帶同一個值；移除的
  `source_revision_id` 與 `canonical_revision_id` 是 `None`。這一行不帶 token。`FakePlatform` 不記這一行。
  Python 預設只寫 WARNING 以上，所以要讓 `kp_sdk` 的 INFO 寫出來，這是 owner 唯一要做的設定；下一項用版本查時要靠
  這一行。例如 reference projection 的做法：`logging.basicConfig(level=logging.INFO)`，再
  `logging.getLogger("httpx").setLevel(logging.WARNING)`，否則 httpx 每個請求記一行
  （`src/kp_reference_projection/cli.py`）。
- **owner 自己的 log**（本文的建議，#584）。寫上 `Work.uid`（`document_uid`）與 `Work.canonical_revision_id`，
  不寫 token；reference projection 每份文件的行都這樣寫。`Work` 沒有 `source_revision_id`（〈名稱對照〉），要用版本查時，
  由上面那一行從 `canonical_revision_id` 對到它，或讀 `content()` 的 `revision.source_revision_id`。不要寫
  `document_fields()` 讀到的值（〈你的義務（用 SDK 的說法）〉第 10 條，這一條是規格的）。
- **不用 SDK、直接打 HTTP 的 owner**：每次 `take` 記下回應的 `X-Trace-Id`，每份 offer 記下 `document_uid`、
  `resource_id`、`kind`、`source_revision_id` 與 `canonical_revision_id`。任何失敗的呼叫（`confirm`、回報、
  `working`、讀取也一樣）記下它的 `X-Trace-Id`；沒有 `X-Trace-Id` 的 `502`、`503`、`504` 是平台前面的代理回的，
  是一個遺失的回答：`take`、`confirm` 與回報照〈平台停機或呼叫遺失時〉處理。可以帶 W3C `traceparent`，效果見 Source API 文件 §6.5。
- **從 Source 的 request 找 owner 的 log。** offer 不帶 request 的 `request_id`，也不帶建立它的那次呼叫的
  `trace_id`；要 `request_id` 的 owner 從 `content()` 的 `revision.request_id` 讀，它就在要寫的內容裡。用 request 的 `document_uid` 加 `source_revision_id`（request 的回應兩個都有）：找到的是那個版本的
  所有交付，一個版本可能有幾個 request，各自的 Canonical Revision 由 `canonical_revision_id` 分開。`delete` request
  沒有 `source_revision_id`：只用 `document_uid` 找，owner 那一側是 `kind=removal` 的行。

### 讀到的內容

`content()` 回傳那一版的 Canonical content。欄位與規則在
[Canonical content 規格](knowledge-platform-canonical-content-spec.md)（下面寫成「內容規格」），本文不重寫，只列
owner 讀的時候要注意的地方。標 *Markdown* 的是內容規格裡 Markdown Processing Profile `markdown@1` 的 mapper
要做到的規則。`paper-pdf@1` 與 `markdown@1` 都還沒發布：內容規格 §8 寫 `paper-pdf@1` 在 #186 合併時發布，
「until then `@1` changes in place」。

先讀哪些欄位：內容規格 §3 開頭把欄位依讀者拿它做什麼分成四組，從上往下讀。分組只是閱讀順序：「the group
changes neither whether nor when a field is present」。

| 組 | 欄位 | 什麼時候讀 |
|---|---|---|
| 本文（Body） | `schema`；區塊的 `ref`、`kind`、`markdown`；enrichment 的 `method_ref.id`、`item_id`、`target_refs`、`content`、`status` | 一定要讀。內文的 Markdown 是各區塊的 `markdown` 用空行接起來（內容規格 §3.2）。表格與圖片看 `ref` 的集合（`#/tables/…`、`#/pictures/…`）判斷，不看 `kind`。`method_ref.id` 是產生這筆 enrichment 的方法（`paper-pdf@1`：`picture-ocr`、`picture-interpretation`、`formula`、`code`、`table-status`、`document-summary`；`markdown@1`：`picture-ocr`、`document-summary`，它的 Picture Interpretation 是 `standalone-picture-interpretation`），Picture Interpretation 再看 `item_id` 的結尾分辨是哪個輸出欄位；`target_refs` 是它講的區塊；表格的 `status` 決定能不能用表格的值（內容規格 §3.3；帶 `grid` 的表格沒有狀態） |
| 引用與顯示（Citing and showing） | `revision.canonical_revision_id` 與 `revision.source_revision_id`；區塊的 `locators`；`pages`；圖片的 `image`；`artifacts` | 要從外部指名一個區塊、說明內容出自哪個 Source Revision、指回區塊在來源裡的位置，或顯示頁、圖片時（內容規格 §4） |
| 特定格式或用途（By format or use） | 區塊的 `text`、`role_uncertain`、`parent`、`grid`、`native_text`、`alt`、`title`、`source_target`；enrichment 的 `origin` 與 `method_ref.version`；`omitted`；`limitations` | 用途需要時才讀：不含 Markdown 語法的文字，以及不在任何 `markdown` 裡的來源文字（*PPTX* 的講者備註、圖片裡的文字 `native_text`）；`role_uncertain` 為 `true` 時區塊的 `kind` 不可信（PDF：解析器把文字留空，只好取來源的原始字元；*PPTX*：種類是模型給的），方法可能標錯的種類則在內容規格 §3.5；巢狀關係（*Markdown*、*PPTX*）；來源自己的表格儲存格；圖片的替代文字與標題、沒有擷取的圖片的目標（*Markdown*）；enrichment 是重建原文還是解讀，也標記模型讀出的文字（*PPTX*）；要解析某個方法的 `content` 時看它的版本（內容規格 §7）；來源有而內容沒有交付的部分（內容規格 §3.4）；這份文件的事實；Processing Profile 版本的方法可能出錯的地方不在內容裡，在內容規格 §3.5 的表 |
| 追查紀錄（Tracing） | `revision` 的其餘欄位；`source_files`；`processing`；enrichment 的 `scope`、`status_reason` | 追查內容怎麼產生時才讀：「No rule of this document asks a reader to act on them」。方法的程式 digest、runtime identity、每個 item 的 signals 與證據檔不在內容裡，平台留在 Processing Result（內容規格 §3.1、§3.3） |

每種格式都一樣的：

- **指名一個區塊**用它的 `ref` 加上 `canonical_revision_id`（內容規格 §3.2 `ref`）。
- **位置在 `locators`**，以 `kind` 區分：PDF 是頁與 `bbox`，`bbox` 是 `{l, t, r, b}`，單位是 point、原點在頁
  的左下角，所以 `t` 大於 `b`（高度為零的框兩者相等；*PPTX* 的 `bbox` 在投影片上，規則相同）。要畫在頁面圖上（像素、原點在左上）：
  `x = l × 圖的像素寬 / width`、`y = (height - t) × 圖的像素高 / height`，`width` 與 `height` 是 `pages` 裡那一頁的；*Markdown* 是 `main` 檔的行號 `line_start`、
  `line_end`，從 1 算、兩端都含。`kind` 是開放的集合：「a reader skips a locator whose kind it does not
  know」（內容規格 §3.2）。
- **`omitted`** 列出來源有、內容沒有交付的部分，每項帶原因；`reason` 是開放的集合（內容規格 §3.4）。
  *Markdown* 的原因：YAML front matter、只有註解的 HTML 區塊、link reference definition、thematic break。
- **`limitations`** 只放這份文件自己的事實，`scope` 今天只有 `document`（內容規格 §3.5；它是開放集合，遇到不認得的 `scope` 或代碼就保留那一筆，不要失敗）。方法層級的已知限制
  （某個 Processing Profile 版本的方法可能出錯的地方，例如 `paper-pdf@1` 在部分版面的閱讀順序、`markdown@1`
  不解讀 task list 與 raw HTML）不在內容裡：它對那個版本的每一份文件都成立，不代表這份文件真的有這個缺陷。
  要查就用內容的 `processing.profile` 對內容規格 §3.5 的表（2026-12-09 的裁決，#516）。*Markdown* 的代碼，
  `detail` 寫出行號（`lines 12, 40`）：`HTML_IMAGE_NOT_CAPTURED`（HTML 的 `<img>`，它不是圖片區塊）、`REMOTE_IMAGE_NOT_CAPTURED`
  （目標是網址的圖片）、`IMAGE_FORMAT_NOT_SUPPORTED`（附件的格式 Processing Profile 不讀）。
- **表格先看狀態再用值**（內容規格 §3.3 Reading a table）。表格的 `table-status` 的 `content` 只有 `grid`，
  表格的呈現是它區塊的 `markdown`（PDF 有合併儲存格時是 HTML；*PPTX* 是 Markdown 表格，合併只在 `grid`）；enrichment 不帶品質分數，品質只看 `status`
  （內容規格 §3.3）：`disputed` 的表格不顯示任何值，也不顯示從值
  推出的東西，可以拿來比對與排序；`unverified` 的值只能連同狀態與表格的 `ref` 一起引用；兩種狀態都不從值
  下比較或結論。區塊帶 `grid` 的表格（*Markdown* 的表格）沒有 `table-status`、沒有狀態：儲存格是來源自己的，
  照來源的文字使用，上面的規則不約束它（內容規格 §3.3 Tables）。
- **圖片的 supplement**（OCR、Picture Interpretation）只在 enrichment，不在任何區塊的 `markdown` 或 `text`。
  `image` 是 `null` 的圖片沒有 supplement，`source_target` 是原文寫的目標；*Markdown* 的這種圖片是網址，或
  Processing Profile 不讀的格式（內容規格 §3.2、§3.3 Supplement）。*Markdown* 的同一個附件圖片用了幾次就有幾個圖片
  區塊，`image` 都相同；它的每個 enrichment 只做一次，`target_refs` 列出每一次使用（內容規格 §3.3 Supplement）。
  *PPTX* 有一個例外：模型讀出的區塊、`native_text` 項目與表格儲存格，文字是模型的讀法，由標記它的 enrichment
  指出（內容規格 §3.2、§3.3 Supplement）。
- **`figure_type`** 是開放的集合，不認得的值當作 `other`；圖表的數值只在 `figure_type` 是 `chart` 時從
  `chart_values` 取，讀法在內容規格 §3.3 Chart values：`x` 不是 null 時位置是 `x`，否則是 `category`；
  `value_status` `estimated` 是讀自座標軸的估計。
- **摘要**：要一段文字時讀 `overview_text`。不要假設第一句是講主題的句子：「So `overview[0]` is not
  guaranteed to be a sentence on the subject.」；開頭句有時被查核改寫（內容規格 §3.3 Document Summary）。

只有 *Markdown* 的：

- **作者的原文是不可信的輸入。** 內文的 Markdown 與 raw HTML 區塊的 `text` 照作者寫的交付，raw HTML 與
  連結目標也是：「a reader renders them as untrusted input (no raw HTML, no remote image loaded on its
  own)」（內容規格 §3.2）。
- **巢狀關係看 `parent`**，不要從內文的 Markdown 重新解析：block quote 不交付、也不是 `parent`，重新解析
  也帶不回 block quote 裡與只有標記的清單項目底下原來的巢狀（內容規格 §3.2）。
- **數學式取 `markdown`，不取 `text`。** `text` 是 CommonMark 的讀法，`$$…$$` 裡的 `*`、`_` 與反斜線
  可能不在（內容規格 §3.2）。
- **raw HTML 區塊**是一個照原文的 `text` 區塊；HTML 表格不是表格區塊，沒有 `grid`（內容規格 §3.2）。
- **表格儲存格裡的圖片出現兩次**：表格的 `markdown` 照原文一次，後面它自己的圖片區塊一次（內容規格 §3.2）。
- `pages` 是 `[]`：Markdown 沒有頁。

下面兩個限制是 `markdown@1` 的驗證在 DEV 模型上量到的，讀的時候要知道。`paper-pdf@1` 用同一份 Picture
Interpretation 的 prompt（[#400 的驗證](../validation/400/README.md)第 7 項：兩個 package 的 prompt 相同），它的
摘要查核量到相近的數字（46 個裡抓到 25 個，[#352 的驗證](../validation/352/README.md)）。

- 圖片描述裡讀自座標軸的高度或位置可能讀錯，當成估計，不是資料：#352 描述失敗的 4 張圖，改過 prompt
  之後仍有 1 張把一條曲線的高度讀錯（[#400 的驗證](../validation/400/README.md)）。
- 摘要句子裡程度上的錯誤（例如把 should 寫成 must、拿掉保留的語氣）約一半通過摘要自己的查核（46 個裡
  抓到 26 個）；捏造的與意思相反的都抓到（47 個裡 47 個）（[#352 的驗證](../validation/352/README.md)
  的 L3）。

### 寫入的期限

window 是「After a `write` answer, the time within which the store write lands or is abandoned」（§7.4 Identity and
registration）。它的代價是移除要等：「While a record's write window is open, the platform offers it to no one, its
removal included, so a removal waits at most one window behind a write in progress」（§7.4 Confirmations）。所以它
短，而且有上限：
`write_window_s` 建議 60 秒、最多 300 秒（§7.4 Identity and registration）。每份文件的 window 從它自己的
`write` 答案開始；那次寫入的 `done` 被接受時結束，`failed` 不結束它（「a write window opened for it stays open
until it ends」，§7.4 Reports）。

規格：「The owner's deadline is the moment it sent the confirmation plus `write_within_s`」（§7.4
Confirmations）。`write_within_s` 是整數秒、無條件捨去：「`0` means less than a second is left, and the
owner abandons the write」。`Confirmation.time_left()` 在呼叫的當下算：拿到這個答案的那次送出（client
重送時是最後那次）的時刻加上 `write_within_s`，減掉現在，最小是 0；超過 1000 份分成幾次送時，每一次各從
自己送出的時刻算。這個期限不會晚於平台的 write window。時刻取自這個程序的單調時鐘，所以 `Confirmation`
不能傳到別的 activity 再用：pickle 或序列化它會丟 `TypeError`。

- **昂貴的工作都在 `confirm` 之前做完**；window 裡只有把那份文件的新內容放進儲存的寫入（「A Document's new
  content goes into the store only after that Document's own offer was confirmed」，§7.4 The owner's
  obligations），頁、連結、搜尋索引都算，全部要放得進登記的 `write_window_s`。每份文件各自寫入的儲存（例如
  `per_document.py`），在那份文件自己的寫入之前才 `confirm` 它。幾份文件一起寫的 run（例如 `per_resource.py`
  一次發布一個 Resource 的頁），在那次寫入之前才一起 `confirm` 它們（D1、D1′），一次寫入要放得進 window；某一份
  得到 `discard` 時，`per_resource.py` 把那一份從這次寫入拿掉，從其餘的重新生成頁、再一起 `confirm` 一次；
  第二次又有 `discard` 時不再生成，其餘的回報 `failed`（`RUN_CHANGED`），留給下一次生成。`confirm` 一次收 1 到 1000 個 token，每份的
  window 從它自己的答案算。`per_resource.py` 裡變了的 run 的第二次生成在第一次 `confirm` 開的 window 裡跑（下面
  〈以 Resource 為單位、湊批後生成多頁〉）。
- **在儲存的呼叫開始（開啟寫入交易）的那一刻讀 `time_left()`**，在任何等待（佇列、鎖、執行緒）之後，不是之前：把它當作這次
  寫入的時間上限（下一點說怎麼執行），寫入要嘛在期限內落地，要嘛不落地。範例把 `Confirmation` 交給儲存的寫入，由它在交易開始時讀。
- **期限由儲存自己執行，commit 也算在內。** 範例裡的記憶體儲存讀到不足 1 秒就不寫，否則立刻寫完；真的儲存要
  把剩下的時間當作它自己執行的上限，期限過後沒有東西落地。PostgreSQL 的 `statement_timeout` 限制的是每個
  statement，不是整個交易：**每個** statement 之前把交易範圍的 `statement_timeout`（`SET LOCAL`，或
  `set_config('statement_timeout', …, true)`）設成那時還剩的時間減掉網路的餘裕，以整數毫秒計，結果不到
  1 毫秒時改成 rollback（PostgreSQL 把 0 當作不限時）；COMMIT 之前再讀一次剩下的時間，小於一個比最慢的 commit 還長的
  餘裕就 rollback，因為文件沒說這個設定限制 COMMIT。儲存的 client 端逾時不會中止伺服器上的寫入時，門檻
  不能是 1 秒：剩下的時間小於一個比最慢的寫入還長的餘裕，就不寫。
- **重試不早於上一個 attempt 結束後的一個 write window。** attempt 結束時（逾時，或 worker 關閉時被 cancel），
  執行緒裡的寫入不會停下，Temporal 的重試可以和它同時跑。儲存自己執行的期限（上一點）只保證舊的寫入不晚於它的
  期限落地，不保證它落在重試之前：window 還開著的 token 再問一次會得到 `write` 與剩下的時間（§7.4 Confirmations
  「with the time left and without extending the window」），重試可以寫入、回報 `done`，`done` 結束 window，移除或
  下一版就能進來，而第一個 attempt 的寫入仍在它自己的期限內，之後才落地。所以兩個範例讓寫入、生成與移除的
  activity 失敗後等 `retry_after` 才重試（`RetryPolicy` 的 `initial_interval`，`backoff_coefficient` 1：第三次
  和第二次等一樣久）：預設 70 秒，是登記的 `write_window_s`（建議 60 秒）加 10 秒。到那時上一個 attempt 開過的
  window 都已經結束，`seq` 與 generation 不變時，重試的 `confirm` 得到的是新的 window（§7.4「A token that asks
  again after its window has ended is judged as any token is: `write`, with a new window」）。10 秒裡有 5 秒是 worker
  自己在 activity 逾時後才 cancel 它的延遲，那之前它還可能送出 `confirm`。登記的 window 比 60 秒長的，`retry_after`
  跟著加大（最長 300 秒的 window 是 310 秒）。它擋不住的一種：Temporal 已經放棄那個 attempt 之後，舊的那一次仍然
  `confirm`。這只發生在 worker 連不到 Temporal、卻還連得到平台與儲存而一直做下去時，多久會自己停下來沒有確立
  （[`docs/validation/510/DESIGN.md`](../validation/510/DESIGN.md) §11.5）。event loop 被擋住的 worker 不是這一種：
  它送不出 heartbeat，worker 自己的計時器在 heartbeat timeout 之後約 5 秒 cancel 那一步（設計筆記 §11.2
  T5），落在 10 秒的餘裕之內（推論；情境 35 的 log 看得到那次 cancel，沒有記下時刻）。#630 之前這一條是「`step` 要長過最後一次
  `confirm` 之前的工作加上 window」，只擋得住逾時那一條路；現在 `step`（`IndexRun.step` 300 秒、`WikiRun.step`
  1800 秒）只要長過整個 activity。
  這是 Temporal 的形式。不用 Temporal 時是同一件事：呼叫端的逾時或取消（例如 asyncio 的 timeout）不會停下
  已經送進儲存的寫入，「a write the owner gave up on may still land」（§7.4 Reports），所以期限由儲存自己
  執行（上一點），不靠呼叫端的逾時。
- 讀到不足 1 秒：什麼都不寫，回報 `failed`，原因 `WRITE_WINDOW_PASSED`。這一條來自 SDK 的介面，不是規格：
  `time_left()` 的說明寫「read it when the store's transaction opens and write nothing below a second」；規格要求寫入
  在期限前落地否則放棄（「lands before its deadline or is abandoned」），只在 `write_within_s` 為 `0` 時明說放棄，不足 1 秒這個門檻是 SDK 的。儲存自己在期限中止寫入時，SDK 的介面仍然要這一條。回報到達時 window 還開著，
  Source 的列看得到這個原因（§5.5），平台照失敗的間隔再交，一次比一次長（B6）；window 已經結束時，那份交付已經
  以逾期結束，這個 `failed` 被 `ignored`、原因不留下，紀錄照樣再交；那次逾期算一次沒有成功的交付（#507）。
- 平台回答時 `write_within_s` 就是 0 的 `write`，兩個實作都回成 `Answer.DISCARD`：那段時間裡什麼都寫
  不進去。`WRITE` 到寫入時仍可能沒有時間（重送、答案來得慢），所以時間一律在寫入時讀。`discard` 與
  `done` 的 `time_left()` 永遠是 0。
- 儲存已經有那一版、也沒有別的要寫時：得到 `write` 就送 `done`，不看 `time_left()`。`per_document.py` 的
  `refresh` 在 `title` 或 `source_url` 變了時照常寫入它們，照常在寫入時讀 `time_left()`。
- 儲存的寫入丟出例外（不是逾時）時，寫入可能落地、也可能沒有。規格對 `failed` 說：「a write window opened for
  it stays open until it ends, since a write the owner gave up on may still land」；window 結束而沒有回報時，
  「the record stays possibly held and is offered again while it is owed」（§7.4 Reports、Silence）。所以回報
  `failed` 或不回報，紀錄都在 window 結束之後再交，再交時照〈先 `confirm` 再 `done`〉讀一次儲存。reference
  projection 的做法是回報 `failed`、原因 `STEP_FAILED`。

### 平台做的

- 沒回報的文件，等待時限過後再交一次（B4、B5）；沒有回報的交付算一次失敗，所以再交還要再等一個失敗
  間隔（§7.4 Silence）。等待時限由 projection 登記，寫入與移除各一個值，移除的較短（F6）；數值都是暫定
  的（第一部分的數值表）。你不保存讀取位置（F3）。
- 多個 worker 可以同時拉，同一份文件同一時間只交給其中一個（E3）。一份還沒 `confirm` 的交付擋不住
  刪除等其他變更：那份交付結束，紀錄立刻再交（移除也一樣），舊交付之後的 `confirm` 回 `discard`（§7.4
  Confirmations，D3）。同一份文件出了新版時不是這樣：那份交付保留下來，你照常 `confirm`、
  寫入，新版在你這一輪結束後才交（第一部分〈處理期間出了新版：保留的交付〉）。
- 只交這個 projection 該有的文件；Source 不再要它時交付移除（E5）。新加入的 projection 補齊多少，
  平台從 ack 得知，團隊不另外回報補齊完成（E4）。

### 你的義務（用 SDK 的說法）

完整的義務清單與規格出處在第一部分〈團隊自己要做的〉。用 SDK 寫時是這幾條：

1. **每次寫入儲存之前先 `confirm`**，只有 `write` 的才寫（F1），而且在 `time_left()` 秒內寫完，否則
   放棄並回報 `failed`；這個期限由儲存自己執行（上面〈寫入的期限〉）。
2. **重複交付時不做昂貴的工作。** 同一版再交給你、而且 `kind` 不是 `redo` 時，讀一次自己的儲存，確認
   已經有那一版，然後**照樣先 `confirm`、得到 `write` 再 `done`**（下面〈先 `confirm` 再 `done`〉）。
   `per_document.py` 這時另外讀一次 `document_fields()`，值變了就在那次 `write` 裡只寫它們（下面〈一份文件一筆〉）；
   這一步是本文的建議，不是規格的要求。
3. **移除回報 `done` 時，這份文件已經查不到**：移除所指的 Resource 底下，任何查詢、搜尋、連結、重新生成的頁
   都找不到它、也不引用它，為切換或退回保留的副本也一樣；同一份文件在別的 Resource 下的留著。可以先標記、之後再
   刪：標記的資料在那次 `done` 之後 30 天內從線上儲存實體刪除（暫定，不管備份），只有平台再交這份文件、那次
   `confirm` 回 `write` 之後，才能拿來寫那次的 target（下面〈移除：先標記、之後再刪〉）。
4. **等待時限要涵蓋排隊加最長的一輪**：湊批的時間、等空位、接續前的等待，加上生成的時間（D3、B5；下面〈歷史
   長度與同時進行的變更〉）。`working` 顯示進度，也讓一份交付不過期；它不能代替夠長的 `wait_s`，因為處理期間
   出了新版時它延不過 keep end（第一部分〈處理期間出了新版：保留的交付〉）。不湊批、工作一定在
   `wait_s` 內做完的 owner 不用送 `working`（ADR-0018 D3「The registered wait covers the batch window, or the team
   reports "still working".」與它 2026-12-09 的註記）。
5. **只 ack 真的做進去的。** 一次生成裡失敗的那篇回報 `failed`，頁上保留它的舊內容（D2）；`confirm`
   沒放行的新內容不能進入儲存（F2）。以「儲存已經有那一版」為由回報 `done` 時，那個判斷要代表頁也有
   那一版：範例的 entries 與頁在同一個交易提交（下面〈以 Resource 為單位、湊批後生成多頁〉）。
6. **已刪除的文件不能被晚到的發布寫回去**（F2）。頁可能沿用其他文件的舊內容，平台不知道頁，不收也
   不檢查頁上有哪些文件；做法由你決定。範例的做法：同一個 Resource 的變更一次只跑一個，移除排在正在
   跑的那次生成之後，生成用的是開始時的內容。複製時要守住：同一個 Resource 同一時間最多一個變更（一次
   生成或一個移除）（下面〈以 Resource 為單位、湊批後生成多頁〉）。
7. **讀內容或 `document_fields()` 失敗，重試用完之後回報 `failed`，原因用那個 `PlatformError` 的
   `reason`**，包括沒有得到回答的 `UNREACHABLE`（§7.4 Reports，G2）。
8. **儲存從備份還原之後宣告 Reset；程式錯誤讓 ack 不實時，修好程式再宣告 Reset**（B3′、F8）。
9. **看被拒的回報。** 回報的回傳值不是空的，就是程式有錯或回報被較新的寫入超過。SDK 把每一項記成
   WARNING log，紀錄仍然欠著、會再交，所以兩個範例不讀這個回傳值；看 log 就夠了，它一再出現表示程式有錯。
10. **`document_fields()` 讀到的 `title`、`source_url` 與 Source Metadata 只給可以讀那份文件內容的讀者看**，
    移除時和那份文件的資料一樣適用第 3 條（可以先標記），不進 workflow history、log、metric 與 trace（§7.4 The owner's
    obligations）。本文另外建議：回報的 `reason` 用代碼，錯誤訊息也不引用這三個值，因為平台把回報的錯誤
    區塊存在那筆 handoff 紀錄上（`last_error`），Source 在它的 request 的列上看得到 `reason`，`cause` 是
    `source` 時也看得到訊息（§5.5），平台的 log 也記下 `reason`。
    `HandoffClient` 送出的 `message` 就是 `reason`。

### 團隊的兩個宣告

團隊對自己的 projection 有兩個宣告（F8）。什麼時候用哪一個，在第一部分〈兩個宣告〉；
它們對紀錄、token 與交付做什麼，在第二部分的 d 節。

- **Redo**（C6）：ack 仍然為真，target 是一個版本的文件以 `redo` 再做一次；**不會**把移除再交一次。
- **Reset**（B3′、F8）：每一筆 ack 都作廢，每一份文件再交一次，**包含移除**；儲存已經正確的只補 ack。

宣告的形式（F7a）是帶一個團隊自己往上加的整數，Reset 與 Redo 各算各的：

- `declare_reset(number)`、`declare_redo(number)` 回傳 `Declared`：`applied` 為真時 `records` 是受影響的
  紀錄數；`number` 等於上次套用的整數時 `applied` 為假（重送不會套用兩次）；`number` 比上次小時丟
  `PlatformError`，`status` 409、`reason` `DECLARATION_STALE`（§7.4 Declarations）；小於 1 時是 `400`
  `INVALID_ARGUMENT`。`applied` 為假表示這個整數已經套用了，可能是這次、也可能是先前送出的同一個：看
  `get_summary().declarations`。
- `get_summary()` 不改任何東西，回傳 `Summary`：`owed`（各 `kind` 欠著的紀錄數，停止的紀錄不算）、`stopped`（停止交付的紀錄數，〈失敗的上限〉）、`raising`、
  `reset_pending`、`redo_pending`（上次 Redo 走到、還沒 ack 的紀錄數）、`redo_count`（現在宣告 Redo 會影響的筆數）、`declarations`（`reset` 與 `redo` 上次
  套用的整數）與 `registration`（登記的 `wait_s`、`removal_wait_s`、`write_window_s`，以及生效的 `max_failed_reports`，沒登記時是 8）。Redo 之前先看 `redo_count`；從備份還原後，確認 `declarations.reset` 是你的整數，
  等 `reset_pending` 歸零再開放查詢端；換到 Redo 補齊的新副本時，確認 `declarations.redo` 是你的整數，等 `raising`、`redo_pending` 與 `reset_pending` 都歸零（第一部分〈兩個宣告〉）。
  api 的 summary 沒有 `redo_pending`（比這個 SDK 舊的 api）時，`HandoffClient.get_summary()` 丟
  `RuntimeError`，不把它當作 0；沒有 `stopped`（比 #479 舊的 api）時讀成 0。

### workflow 只傳識別，資料在 activity 裡讀

`Work` 只帶識別：`uid`、`resource_id`、`kind`、`canonical_revision_id`。從平台讀來的資料（內容與
`document_fields()` 的三個值）不經過 workflow。理由依重要性排列：

- **history 記下它們。** Temporal 的事件參考把它們列成事件的欄位：`ActivityTaskScheduled` 的 `input` 是
  「The Activity arguments.」，`ActivityTaskCompleted` 的 `result` 是「The serialized return value of the
  Activity Function.」，`ActivityTaskFailed` 的 `failure` 是「The serialized Activity failure.」
  （[Temporal：Events reference](https://docs.temporal.io/references/events)）。
- **而且記得比 workflow 久。** 「Retention Period is the duration for which the Temporal Service stores data
  associated with closed Workflow Executions on a Namespace in the Persistence store.」
  （[Temporal：Retention Period](https://docs.temporal.io/temporal-service/temporal-server#retention-period)）。
  所以 workflow 結束之後 history 還在，文件刪除之後也還在，你的移除流程清不到它；能讀這個 namespace 的人（Web UI、
  CLI）都讀得到它。
- **規格的義務。** 其中三個值有明文的義務：「A Document's catalog fields and Source Metadata, read through
  §5.9, are shown only to a reader who may read the Document's content, are removed with it on a removal under
  the same three conditions, and stay out of workflow history, logs, metrics and traces (#443, ruled
  2026-12-07; the three conditions, ruled 2026-12-08, #475).」（§7.4 The owner's obligations）。內容不在這一條裡；照同樣的方式處理內容，是本文的建議。
- **大小**，第二個、較弱的理由：「Pass references to the stored payloads within the Workflow instead of the
  actual data.」（[Temporal：Troubleshoot payload and gRPC message size limit errors](https://docs.temporal.io/troubleshooting/blob-size-limit-error)）。
  短的標題放得下，但上面的理由和大小無關。

所以 `content()` 與 `document_fields()` 都在寫入那份文件的 activity 裡讀，讀到的只進你的儲存。上面列的不是
全部：activity 的參數與回傳值之外，workflow 的輸入與回傳值、signal 與 update 的參數、local activity 的結果、
memo、search attribute 與 heartbeat 的 details 也都不放這些值。search attribute 有 Temporal 自己的說法：
「Search Attribute values are stored unencrypted in the Visibility store and are not processed by a custom
Payload Codec.」「Do not include sensitive data, secrets, or personally identifiable information (PII) in
Search Attribute names or values.」（[Temporal：Search Attribute](https://docs.temporal.io/search-attribute)）。
heartbeat 的 details 會跟著逾時的失敗回到 workflow：這是 SDK 的行為，`temporalio` 的 `TimeoutError` 帶著
`last_heartbeat_details`。Payload Codec 不免除這個義務：history 的 payload 裡仍有這些值，只是加密了；失敗的
訊息與 stack trace 預設不經過 codec；search attribute 連加密都沒有。

activity 的失敗也記在 history 裡，連同例外的訊息與 stack trace，temporalio 也把它寫進 log。所以 activity
丟出的例外不能帶這三個值（規格的義務），也不該帶內容（本文的建議）。在 `except` 裡丟出的例外會把正在處理的
例外當作 context 帶著：丟的是 `ApplicationError` 時，temporalio 的 failure converter 把沒有明寫的 context 當作
cause 記進 history；丟的是別的例外時（例如記 log 失敗），temporalio 那行 log 的 stack trace 印出它，連同訊息。
所以範例在 `except` 裡只留下例外，離開 `except` 之後才丟，而且丟的時候加 `from None`，因為呼叫的人自己可能正在
一個 `except` 裡。兩個範例共用
[`examples/failures.py`](../../examples/failures.py)，複製哪一個範例都把它放在旁邊一起複製，從複製後自己的
package import：`without_message` 只留類別名稱，出錯的位置只記在自己的 log 裡（經過 temporalio 的
`activity.logger`，在 activity 裡它在行尾加上 activity 的識別；這行記在 `temporalio.activity` 這個 logger，把它的
level 調到 WARNING 以上就看不到這行），`run_in_thread` 在 thread 裡呼叫，失敗時經過
`without_message`；`beating` 讓 activity 在跑的時候定時送 heartbeat（#630，〈上線須知〉第 2 點）。`per_document.py` 的儲存與 `embed` 經過 `run_in_thread`，兩個讀取經過它自己的
`read_platform`（下面〈一份文件一筆〉）；`per_resource.py` 的 `wiki.held`、`render`（生成的兩次與移除的那次）、
`summarize`、`wiki.publish` 與 `wiki.remove` 經過 `run_in_thread`，讀內容時它自己接住 `PlatformError`、照原因
回報（下面〈以 Resource 為單位、湊批後生成多頁〉），其他例外經過 `without_message`。

```python
def without_message(error: Exception) -> ApplicationError:
    """Temporal records an activity's failure in the workflow's history with its message, and
    temporalio logs it; a store's, a model's or a client's message may quote what it was given.
    So the failure leaves by its class name, and the log gets where it happened: the frames'
    files, lines, functions and source lines, no message and no locals, at WARNING as
    temporalio's own line: it fires once per attempt, and a retry may then succeed. temporalio's
    activity logger adds the activity's identifiers in an activity, nothing outside one. Call it
    after the `except` block, not in it: an exception raised while `error` is handled, a failing
    log's too, carries `error` along as its context, message and all; and raise the result
    `from None`, since the caller may itself be in an `except` block."""
    name = type(error).__name__
    trace = "".join(traceback.format_tb(error.__traceback__))
    activity.logger.warning("step failed: %s\n%s", name, trace)
    return ApplicationError(name, type=name)


async def run_in_thread[T](call: Callable[[], T]) -> T:
    """`call` in a thread, off the event loop; its failure without its message. Only an
    `Exception` is wrapped: a `BaseException` such as `asyncio.CancelledError`, which is how
    Temporal cancels the activity, passes through unchanged, so a cancelled activity ends as
    cancelled, not failed."""
    try:
        return await asyncio.to_thread(call)
    except Exception as error:
        failed = error
    raise without_message(failed) from None
```

不用 Temporal 也一樣：跑 owner 這一步的東西（Temporal，或一個單純的 asyncio 迴圈）通常會把漏出去的例外的訊息記在
某處（history、那個迴圈的 log），所以例外同樣只帶類別名稱，位置記在自己的 log。

SDK 的其他呼叫（`take`、`confirm`、`done`、`failed`、`skipped`）丟的 `PlatformError` 帶的是平台固定的訊息與
`trace_id`，不帶文件的任何值；範例只包住讀取，因為會引用值的是 owner 自己的程式與儲存的 driver。trace：
`temporalio` 1.34.0 的 `temporalio.contrib.opentelemetry` 有兩個 interceptor，`TracingInterceptor` 與
`OpenTelemetryInterceptor`（後者在 `add_temporal_spans=True` 時才開這個 span），對 activity 的做法相同：每次 activity 執行一個
span，名稱是 `RunActivity:` 加上 activity 的型別，屬性只有 workflow ID、run ID 與 activity ID，不記參數也不記
回傳值；activity 丟出例外時，它把 span 的狀態描述設成例外的類別名稱加訊息，所以上面的例外規則也讓 trace 不帶
這些值。你自己加在 span 上的屬性在義務之內。

### 歷史長度與同時進行的變更

一個 Workflow Execution 有幾種上限，照抄範例的團隊都會碰到。Event History：「the Workflow Execution's Event
History is limited to 51,200 Events or 50 MB and will warn you after 10,240 Events or 10 MB.」（[Temporal：Workflow
Execution limits](https://docs.temporal.io/workflow-execution/limits)）。同時 pending 的 Activity：「Default limit:
2,000 pending Activities」，「When a Command would exceed a limit, the Workflow Task fails and is retried.」
（[Temporal：Workflow Task errors](https://docs.temporal.io/references/workflow-task-errors)）；Temporal 另外建議
「For optimal performance, limit concurrent operations to 500 or fewer.」（[Temporal：Self-hosted
defaults](https://docs.temporal.io/self-hosted-guide/defaults)）。一個 payload（例如 continue-as-new
帶過去的輸入）：「Temporal warns at 512 KB」、「Temporal errors at 2 MB」（同一頁；Server 1.32.0 的 `limit.blobSize.warn` 是
512 KiB，`limit.blobSize.error` 是 2 MiB）。

**什麼時候 continue-as-new。** 兩個範例的迴圈都跑到 `continue_as_new_due(events)` 成立：
`workflow.info().is_continue_as_new_suggested()` 或 `get_current_history_length() >= events`，兩個值都是目前這個
workflow task 的。前一半是 Temporal 的做法：「Call `workflow.info().is_continue_as_new_suggested()` to check if
it's time.」（[Temporal：Continue-As-New，Python SDK](https://docs.temporal.io/develop/python/continue-as-new)）。
後一半是這個專案的選擇：Temporal 的範例只把 history 長度當作測試的掛鉤（「Instead, add a test hook to check
your Workflow's Continue-as-New behavior faster in automated tests.」），範例在正式執行時也用它，讓 run 在預設的
server 上有已知的長度。`events` 預設 4,000，早於 Server 1.32.0 的 `limit.historyCount.suggestContinueAsNew`
預設的 4,096 個事件（這個門檻與 `limit.historySize.suggestContinueAsNew` 的 4 MiB 只寫在 server 的原始碼
`common/dynamicconfig/constants.go`，沒有寫在文件裡）。下表 102 個接續點，都是計數成立（Temporal
的建議在同一個 task 也成立時，量測檢查它是不是為了事件數；這次沒有），那時 history 最多 2,542,297 bytes（2.4 MiB；
`in_flight` 500 時 2,716,112 bytes）；server 調成更早建議、或 history 先到 4 MiB 時，是 Temporal 的建議決定。

**`per_resource.py`：同時進行的變更，完整的 `take` 開始的最多 `in_flight`，只拿移除的最多 `removals_in_flight`。** `WikiRun.in_flight`（預設 100）是完整的 `take` 開始的
變更（一次生成或一個移除）同時進行的上限：一個變更從建立算起，排在同一個 Resource 前一個變更後面等的時間也算，
到它的 `give_up` 結束為止。完整的 `take` 只在有空位時拉，一次最多拉空位那麼多份（最多 50 份）。`take` 先交
移除，拿到的移除立刻開始（排在它的 Resource 正在跑的變更之後）。剩下的空位給湊滿或等滿 window 的批（最舊的先），
再給下一段的提早開始。到上限時不做完整的 `take`，改成每 `WikiRun.removal_poll` 秒（預設 60）只拿移除
（`take_removals` 這個 activity），同時最多 `WikiRun.removals_in_flight`（預設 10）個，不佔 `in_flight`；拿到的
移除一樣立刻開始，也把湊批中的同一份拿掉。所以欠著的移除在一個空位出來、或下一次只拿移除時就拿到，最多多等
`removal_poll`。只拿移除的 `take` 每次最多 `removal_poll` 秒，掛住的呼叫只拖住一次：到時 Temporal 在 worker 上 cancel 那個 activity（不需要 heartbeat；量到的是時限後約 5 秒），SDK 的重送也跟著停；已經送出的那一次仍可能在平台上拿到交付，沒有人拿著，每一份到 `removal_wait_s` 結束、算一次失敗，重試間隔過後再交。只拿移除的 `take` 拿到、排在
它的 Resource 正在跑的變更後面的移除，排著時也佔一個 `removals_in_flight`：全被佔住時不做只拿移除的 `take`，其他
Resource 的移除照以前等空位（範例在這裡有一個 `shortcut:` 註解）。每個變更同時只有一個 pending 的 activity，兩種
`take` 都只在各自有空位時拉，另外排著的移除共用一個送 `working` 的 activity（下一段的 `still_removing`），它還在
pending 時一個排著的移除可能已開始自己的 activity，所以連 `take` 在內，pending 的 activity 不超過
`in_flight + removals_in_flight + 1`（下表的高峰）。調高 `removals_in_flight` 每多一個就多一個可能 pending 的
activity；調低 `removal_poll`，一段停頓用掉的事件變多，兩倍 `events` 的停止來得早。
100 而不是 500：500 時接續前要等的變更多五倍，最長的 run 6,198 個事件（100 時 4,875）。Server 在一個
workflow task 進行中緩衝的事件超過 `history.maximumBufferedEventsBatch`（預設 100，Server 1.32.0 的原始碼）時，
以 `FORCE_CLOSE_COMMAND` 結束那個 task，task 重試；原型在 500 時、5,000 份等著的文件同時觸發的負載出現過
forced close，100 時的量測沒有（README 的原型清單）。代價是吞吐量：每秒最多 `in_flight` 除以一個變更的秒數
（下表 5,000 份失敗的負載，100 時 177 秒，500 時 48 秒）。

**拿你開始得了的。** 拿了一大批、再對排著的文件送 `working` 保持交付不過期，會把停滯藏起來，一份交付過 24 小時
平台就告警（§7.4 Still working）。滿載時改用只拿移除的 `take`，欠著的移除照樣交給你，不必多拿寫入。範例的做法
就是上面的上限、按空位拉、滿載時只拿移除，和下一段的 `max_waiting`。排隊越短，處理期間出了新版時寫進去的內容落後
一版的輪次也越少（第一部分〈處理期間出了新版：保留的交付〉）。

**`max_waiting`：等著湊批的文件最多 500 份。** 拿到、還在湊批的文件跟著 continue-as-new 帶到下一個 run，是
workflow 的輸入。到 `WikiRun.max_waiting`（預設 500）份時，最舊的幾個 Resource 的批不等湊滿或 window 就開始，迴圈
照樣拉。沒有這個上限時，20,000 份文件分屬 1,000 個 Resource（`size` 20、`window` 600 秒）沒有一批湊得滿，run
把每一份都留著，continue-as-new 的輸入超過 2 MiB，workflow task 一再失敗（`TMPRL1103`），run 卡住。

**`max_waiting` 的代價是湊批。** 湊批只在「有文件在等的 Resource 數 × `size`」低於 `max_waiting` 時撐得住；
超過時，最舊的批帶著手上有的幾份就開始。下表那個負載（20,000 份分屬 1,000 個 Resource，`size` 20，交付依序
輪流落在各個 Resource 上）每次生成都只有一份文件：20,000 次生成，湊滿的話是 1,000 次。到上限就停拉、等
`window` 的做法，批也只有 1 到 2 份。團隊在很多 Resource 同時有很多文件要交時碰到這個：Reset、新 projection
的第一次補齊、一次改到很多 Resource 的 profile 變更。能調的是 `max_waiting`：調高到接續的輸入還放得下的大小
（下一段）；原型在 1,000 時批的中位數是 2 份，帶過去 448,652 bytes。

**接續的輸入有多大。** 每份等著的文件，接續的輸入帶它的 token（221 個字元）、`uid`、`canonical_revision_id`、
排隊的時刻與 `resource_id`：約 400 bytes 加上 `resource_id` 寫成 JSON 的長度。`resource_id` 在 projection 這一側是
`<Source id>/<key>`；照字元規則登記的 key 與 Source id 只含英文字母、數字、`-` 與 `_`（暫定，等 #86），
這樣的 `resource_id` 只有一個 `/`；key 最長 200 個字元。下面非 ASCII 的數字與調低 `max_waiting` 的建議，
只適用於字元規則之前登記、含非 ASCII 字元的 key：temporalio 的 JSON converter 把非 ASCII
的字元寫成 `\uXXXX`，一個字 6 bytes，Basic Multilingual Plane 以外的字是一對 surrogate，12 bytes。`max_waiting`
500 時最多帶 499 份；key 200 個字元時：ASCII 300,541 bytes（293.5 KiB），中日韓文字 799,541 bytes（780.8
KiB），BMP 以外的字 1,398,341 bytes（1.33 MiB）
（[`docs/validation/465/carried_size.py`](../validation/465/carried_size.py)）。都低於 2 MiB 的上限，非 ASCII
的超過 512 KiB 的警告。照自己的 key 估：(400 + `resource_id` 的 JSON bytes) × `max_waiting`，留在 512 KiB 以下；
key 長而且不是 ASCII 的團隊把 `max_waiting` 調低。這個 400 用的是今天 221 個字元的 token；規格允許 token 最長
512 個字元（§7.4 Offers），到那麼長時每份多約 290 bytes。

**接續之前：等正在進行的變更結束。** 決定接續之後，迴圈不再開始生成，也不再做完整的 `take`，等正在進行的變更
都結束才 continue-as-new，下一個 run 只帶著湊批中的文件（識別與排隊的時刻）。這段時間看最慢的那個變更：儲存照常回應時是
幾秒（下表「兩次拉之間最長」包含這段等待）；儲存掛住時，一個變更最長是三次嘗試、每次 `step`（範例 1800 秒），
加上嘗試之間的間隔（`retry_after`，範例 70 秒，兩次），再加上 `give_up` 自己最多三次 `step`，排在同一個 Resource
前一個變更後面的還要加上前一個。
生成還在跑的時候，迴圈每 `removal_poll` 秒只拿移除、立刻開始，和空位全滿時一樣，所以這段時間到的移除最多多等
`removal_poll`。兩段停頓（空位全滿、接續之前）裡仍然要等的有五種，每一種等到刪除被記下起 10 分鐘還沒完成時，
Source 的刪除請求就顯示 `DELETION_STALLED`（§5.5），平台的 gauge 也在同一條件告警：
- 排在同一個 Resource 正在跑的變更後面的移除：等那個變更結束（F2，〈以 Resource 為單位、湊批後生成多頁〉）。
- history 到 `events` 的兩倍（8,000 個事件）之後才欠的移除：兩段停頓都一樣，只拿移除的 `take` 停，迴圈只等，
  所以不論停頓多長，history 都有上限；這份移除等停頓結束（最慢的那個變更結束，或一個空位出來）。
- 一次欠的移除比 `removals_in_flight` 多：每 `removal_poll` 秒最多拿 `removals_in_flight` 份，其餘的等下一次或
  空位（下表一次刪 200 份，最後一份 90.2 秒）。
- `removals_in_flight` 全被排著的移除佔住（上一段）：不做只拿移除的 `take`，其他 Resource 的移除等空位。
- 對著比 #476 舊的 api：只拿移除的 `take` 得到 `400`，移除照以前等空位或接續。

第一種與第二種要等最慢的那個變更。`step` 不能任意縮短：它要長過整個 activity（兩次生成與寫入）。
所以生成要 10 分鐘以上的 owner，這些移除在最慢的那個變更還要 10 分鐘以上才結束時，Source 可能會看到
`DELETION_STALLED`；調低 `in_flight` 或縮短 `step` 只縮短這段等待的尾巴。排著的移除每 `removal_poll` 秒送一次
`working`（`still_removing` 這個 activity，一次送全部排著的），讓它的交付不過期、不被再交一次而拿兩次，也不算
失敗；每次呼叫最多 `removal_poll` 秒，所以 `removal_poll` 加上一次呼叫要小於登記的 `removal_wait_s`
（〈上線須知〉第 2 點），一次呼叫超過 `removal_wait_s - removal_poll` 時交付可能過期。history 到兩倍 `events`
之後也不送：之後交付過期算一次失敗，但這個 run 仍用手上的 token 做完這份移除（`seq` 與 generation 不變時，先前
持有者的 token 仍然有效，§7.4 Offers）；這個 run 沒做完時，才由下一個 run 再拿。只拿移除的 `take` 也算
`take`：還在只拿移除時，這兩段等待不會觸發 15 分鐘沒有 `take` 的警示（上面 `take` 那一列），`silent` 也不成立；
寫入欠著多久看 `kp_handoff_oldest_owed_seconds`，它的告警規則是 #78 的。只拿移除的 `take` 不交寫入，只記下
已經到期、因沉默而停止的寫入（#507），所以只拿移除時，其他寫入的交付過期不算進 `kp_handoff_offers_expired_total`，等下一次完整的 `take`（或對那份紀錄的回報）才算。history 到
兩倍 `events` 之後不再拿，對著比 #476 舊的 api 時只拿移除的 `take` 得到 `400`、不算一次 `take`：這兩種情形，
等待超過 15 分鐘時照以前發警示。
這段等待多久來一次：一個 run 到 `events` 個事件就接續，所以看一個變更用掉多少事件。下表一個 run 做了約 300 到
1,000 個變更：全部成功時約 1,000，全部失敗時約 500（每個變更多了重試與 `give_up`）；變更結束的時刻各不相同時，
按空位拉大約每個變更一次 `take`，`removal_staggered_120` 的 300 份做了 270 次完整的 `take` 與 1 次只拿移除的，第一個 run 約 300 個變更就
接續。所以這段等待大約每 300 到 1,000 個變更來一次。

**`wait_s` 與上限。** 排在上限後面、在湊批、或在接續前的等待中的更新，`wait_s` 照樣在算：慢的 projection 登記
的 `wait_s` 要涵蓋 `window`、等空位與接續前的等待，加上生成的時間：每次逾期都算一次沒有成功的
交付，到 `max_failed_reports` 次平台就停止交付（#507）。`working` 讓交付在這段時間不過期，但處理期間出了新版時它
延不過 keep end（第一次保留的時刻加上 `wait_s`），所以不能用它代替夠長的 `wait_s`。

**`per_document.py`。** 同樣的接續規則與預設。一輪等它的寫入都結束才做下一次完整的 `take`。一輪進行中，每
`IndexRun.removal_poll` 秒（預設 60）只拿移除，同時最多 `IndexRun.removals_in_flight`（預設 20）個，立刻開始，
這一輪也等它們結束；移除不需要排序（寫入在 `confirm` 被擋下，移除等寫入的 window）。所以同時 pending 的
activity 最多 `TAKE + removals_in_flight`（40），連 `take` 在內（量到 20：fake 的移除只要幾毫秒）。只拿移除的
`take` 每次最多 `removal_poll` 秒，被切掉的呼叫和 `per_resource.py` 一樣（上面）；run 被 cancel 時，這一輪的 activity 一起 cancel。沒有接續前的等待：接續只發生在兩輪之間。

**量到的。** Temporal CLI 1.9.1 的 dev server（Server 1.32.0，預設值），temporalio 1.34.0，
[`docs/validation/476/measure.py`](../validation/476/measure.py)（#465 的量測加上 #476 的四個負載），數字在同一個
資料夾的 `evidence.json`，#476 之前的數字與每一欄的定義在同一個資料夾的 [README](../validation/476/README.md)，
原型的數字在 [#465 的 README](../validation/465/README.md)。平台是 SDK 的 `FakePlatform`，時鐘不動：交付不會過期、
不會再交，所以「中途的移除」只算 workflow 與儲存的時間，不含平台的等待時限與失敗間隔。每個 run 都用 `Replayer`
重播過，都一致；失敗的 workflow task：沒有。「中途的移除」是在 run 進行中刪掉一份之前寫好的文件，從刪除到移除
完成的秒數，箭頭前是 #476 之前（只拿移除之前）；「—」表示沒有這一項（沒有接續、或沒有刪除）。「兩次拉之間
最長」兩種 `take` 都算。

| 負載 | 時間 | run 數 | 最長的 run（事件） | 兩次拉之間最長 | 接續帶過去的最多 | pending 高峰 | 每次生成的文件數（最少/中位/最多） | 中途的移除 |
|---|---|---|---|---|---|---|---|---|
| `per_resource`，5,000 份各屬一個 Resource，全部失敗 | 177 秒 | 10 | 4,838 | 3.2 秒 | 186 bytes | 100 | 1/1/1 | — |
| 同上，10,000 份 | 354 秒 | 20 | 4,841 | 3.5 秒 | 186 bytes | 100 | 1/1/1 | — |
| 同上 5,000 份全部失敗，`in_flight` 500 | 48 秒 | 7 | 6,198 | 3.4 秒 | 186 bytes | 500 | 1/1/1 | — |
| `per_resource`，5,000 份各屬一個 Resource，`size` 100、`window` 2 秒 | 15 秒 | 5 | 4,315 | 1.1 秒 | 224,208 bytes | 81 | 1/1/1 | — |
| `per_document`，800 份全部失敗 | 122 秒 | 2 | 4,063 | 3.1 秒 | 101 bytes | 20 | — | — |
| `per_resource`，20,000 份分屬 1,000 個 Resource，`size` 20、`window` 600 秒，全部失敗 | 1,304 秒 | 41 | 4,875 | 3.4 秒 | 224,230 bytes | 100 | 1/1/1 | 2.4 → 0.6 秒 |
| 同上，全部成功 | 648 秒 | 21 | 4,384 | 1.1 秒 | 224,237 bytes | 82 | 1/1/1 | 0.4 → 0.6 秒 |
| `per_resource`，400 份各屬一個 Resource，儲存每次寫入 5 秒 | 21 秒 | 1 | 1,671 | 5.0 秒 | — | 100 | 1/1/1 | 2.2 → 2.2 秒 |
| 同上 300 份，每次 120 秒（空位全滿時刪除） | 361 秒 | 1 | 1,191 | 60.0 秒 | — | 100 | 1/1/1 | 90.1 → 30.1 秒 |
| 同上 300 份，每次 60 到 120 秒不等 | 334 秒 | 2 | 4,173 | 60.1 秒 | 186 bytes | 100 | 1/1/1 | 0.2 → 0.2 秒 |
| `per_resource`，100 份、每次 120 秒、`in_flight` 200、`events` 100（接續前的等待中刪除） | 120 秒 | 2 | 383 | 61.1 秒 | 185 bytes | 100 | 1/1/1 | 90.2 → 31.1 秒 |
| 同上、每次 300 秒、`events` 70（history 到兩倍 `events` 之後刪除） | 301 秒 | 2 | 407 | 179.0 秒 | 184 bytes | 100 | 1/1/1 | 150.3 → 150.2 秒 |
| `per_document`，40 份，`Index.put` 每次 120 秒（一輪進行中刪除） | 240 秒 | 1 | 231 | 60.0 秒 | — | 20 | — | 90.2 → 30.1 秒 |
| `per_resource`，300 份每次 120 秒，空位全滿時一次刪 200 份 | 361 秒 | 1 | 1,825 | 60.0 秒 | — | 100 | 1/1/1 | 最後一份 90.4 → 90.2 秒 |

最後兩列：history 到兩倍 `events` 之後，只拿移除的 `take` 停了 179 秒，那時刪除的移除和以前一樣等生成結束，run
照樣接續；一次刪 200 份時，只拿移除的速度是每 `removal_poll` 秒 `removals_in_flight` 份（預設每分鐘 10 份），其餘的
照以前等空位，所以最後一份沒有變快。刪除常常整批來、空位又常常全滿的團隊，調高 `removals_in_flight`。pending
高峰沒有超過 `in_flight`：fake 的儲存移除只要幾毫秒，每半秒的取樣沒碰上；`in_flight + removals_in_flight + 1` 這個上限
由範例的測試驗（README）。

**照抄過範例的團隊。** 輸入的型別變了：`rounds` 換成 `events`，`WikiRun` 多了 `in_flight` 與 `max_waiting`，
`take` 這個 activity 收空位的數量。舊的 execution 的輸入 `{"rounds": 500, …}` 在新程式上解得開，`rounds` 被無聲
丟掉；用位置參數建的 `IndexRun(False, 50)` 現在是 `events=50`。所以兩個輸入型別都改用關鍵字參數建。簡單又安全的
做法是結束舊的 execution、再啟動新的，照〈以 Resource 為單位、湊批後生成多頁〉的規則：terminate 之後，等舊 run
還在跑的 activity 結束（最多 `step`）才讓新的拉。舊 run 拿著的交付無聲結束，等待時限（`wait_s`，移除是
`removal_wait_s`）過後再交；狀態在平台，不會遺失。這樣結束的交付算一次連續失敗（「An offer whose due time passes
with no report ends and counts as a failure in a row」，§7.4 Silence），也算一次沒有成功的交付，朝
`max_failed_reports` 加一（#507），所以在等待時限之後還要再等一個失敗間隔（至少 30 秒）才再交；而新的 run 最多等 `step`（範例 1800 秒）才拉，這段時間沒有 `take`：超過 15 分鐘時平台發
`take` 的警示，超過 10 分鐘時，這段時間裡被刪除的文件可能顯示 `DELETION_STALLED`（§5.5）。另一個做法是把新迴圈放在 `workflow.patched` 後面，條件有兩個：
輸入型別保留 `rounds`，`take` 的參數有預設值，直到舊的 history 都不在了。不論哪一種，部署之前都用 `Replayer`
重播自己的 history。

#476 又改了一次：`WikiRun` 與 `IndexRun` 各多了 `removals_in_flight` 與 `removal_poll`，兩個範例多了 activity
`take_removals`，`per_resource.py` 多了 `still_removing`，worker 要登記它們（`activities()`）。新欄位都有預設值，
舊的輸入照樣解得開；但迴圈多了計時器與 activity，舊的 history 在新程式上重播不一致，所以同樣二選一：結束舊的
execution 再啟動新的，或把新的等待放在 `workflow.patched` 後面。`take_removals` 只試一次、失敗當作沒拿到，所以
新的 worker 先於平台的 #476 上線也能跑：只拿移除的 `take` 得到 `400`，移除照以前的方式等（規格 §13）。

#630 再改一次：`WikiRun` 與 `IndexRun` 各多了 `beat`（heartbeat timeout，預設 60 秒）與 `retry_after`（寫入、生成與移除
失敗後多久重試，預設 70 秒）；逾時是 `step` 的 activity 都加了 `@beating`（`failures.py`）；多了一個檔
[`examples/worker.py`](../../examples/worker.py)，是 worker 的進入點。新欄位都有預設值，舊的輸入照樣解得開。照抄過範例的
workflow 要改兩處：逾時是 `step` 的每一個 activity 呼叫加 `heartbeat_timeout=beat`（沒有它，`@beating` 什麼都不送）；
只有寫入、生成與移除的 `retry_policy` 換成 `RetryPolicy(initial_interval=retry_after, backoff_coefficient=1,
maximum_attempts=3)`，`take` 與 `give_up` 不換。這次改的是 activity 的選項，不是 workflow 排它們的順序：範例的測試讓
`IndexDocuments` 與 `GenerateWiki` 各照 #630 之前的排法跑一次、錄下 history（經 `_step` 排的那一步沒有 heartbeat timeout、
用 Temporal 預設的重試；`take` 已經是新的排法，沒有 `give_up`），在新的 workflow 上重播一致，所以不必結束舊的 execution，
也不必用 `workflow.patched`。你的 workflow 和範例不同，部署之前都用 `Replayer` 重播自己的 history。舊的 execution 已經
排出去、還在跑的 activity 照舊的選項跑完（沒有 heartbeat timeout 的 activity，`beating` 不送 heartbeat）。

滾動部署時新舊兩版的 worker 同時在跑（推論，沒有量）：新程式的 workflow task 排出一個帶 heartbeat timeout 的 activity，
可能被還是舊程式（沒有 `@beating`）的 worker 拿到；它不送 heartbeat，比 `beat` 長的 activity 就逾時，用掉三次嘗試的
一次。所以 activity 的程式（`@beating`）先部署，或和設 heartbeat timeout 的 workflow 程式同時部署。

**量自己的 run。** `fetch_history` 一個 run 一個 run 地讀：一個 run 的最後一個事件是
`workflow_execution_continued_as_new_event_attributes` 時，它的 `new_execution_run_id` 是下一個 run。pending 的
activity 在 `describe()` 的 `raw_description.pending_activities`。或改 `measure.py` 跑自己的 workflow。

已知的限制（2026-12-08）：一個沒有 `in_flight` 上限、在 Temporal 建議或 history 到 8,000 個事件時接續的版本，在
5,000 份全部失敗的負載下卡住過一次；先成立的是 Temporal 的建議（4,833 個事件，history 4,197,934 bytes），8,000
還沒到。建議成立時有 630 個 pending 的 activity，之後最多到 2,001 個（事件 8,053）；建議第一次成立的三個
workflow task 都被 forced close，第四次的 task 帶著建議成立的 started event，worker 卻照「還沒成立」排了下一次
`take`；worker 被 evict 之後從頭重播，讀到成立，從此每個 task 都 `NON_DETERMINISTIC_ERROR`。原因沒有找到。排除了：
重試的 task 與寫進 history 的值不同（server 原始碼與探針都一致）、在非確定的位置讀（範例只在迴圈開頭讀），以及
寫法和 Temporal 的範例不同。重現不出來：在建議成立的那個 task 上故意 forced close、worker 同時被拖慢，6 次、24 個
run、87 次 forced close（7 次正落在建議成立的 task 上），沒有一次不一致；同樣的負載重跑 7 次、44 次 forced close
也沒有（README 的原型清單）。還可能發生的條件：一個 workflow task 被 forced close，而它讀到的值（建議，或跨過
`events` 的長度；#476 起也有跨過兩倍 `events` 的長度，兩段停頓與排著的移除的 `working` 都讀它）在那時改變。上限
讓這個條件少見：pending 的 activity 不超過 `in_flight + removals_in_flight + 1`，下表沒有 forced
close；100 個變更在同一刻結束時（每次寫入一樣久）仍可能有一次，原型量到過一次，task 重試，沒有不一致（README
的原型清單）。
發生時看得到的是：workflow task 一再失敗，原因 `NON_DETERMINISTIC_ERROR`（`TMPRL1100`），run 不再 `take`，15 分鐘
後平台發 `take` 的警示，移除跟著停住，Source 看到 `DELETION_STALLED`。恢復：terminate 那個 execution，照上面的
規則再啟動一個。

### 一份文件一筆

[`examples/per_document.py`](../../examples/per_document.py)：一個 workflow 拉文件，每個移除與寫入各是
一個 activity；Temporal 的重試是第一層，平台的再交是後備（B4）。寫入在同一個 activity 裡讀內容與
`document_fields()`，`title` 與 `source_url` 跟著 entry 存。儲存已經有那一版時讀一次儲存與一次
`document_fields()`、不讀內容也不重做 `embed`，照樣先 `confirm`：兩個值沒變就 `done`，變了就在 window
裡只寫它們（`refresh`）。這一步是本文的建議，不是規格的要求：只改這兩個值的變更不交付（a22），再交時
（例如 Reset 之後的 `bulk`）順便讓它們跟上；不為這件事宣告 Reset 或 Redo。

```python
        revision = work.canonical_revision_id
        assert revision is not None
        held = await run_in_thread(lambda: self.index.get(work.uid))
        same = held and (held.resource_id, held.canonical_revision_id) == (
            work.resource_id,
            revision,
        )
        if held and same and work.kind != Kind.REDO:  # offered again: no costly work (A2)
            await self.refresh(work, held)
            return
        # both read here, in the activity: never in a workflow
        served = await read_platform(lambda: self.handoff.content(work.uid, revision))
        fields = await read_platform(lambda: self.handoff.document_fields(work.uid))
        vector = await run_in_thread(lambda: embed(served.body.decode()))  # off the event loop
        entry = Entry(work.resource_id, revision, vector, fields.title, fields.source_url)
        [c] = await self.handoff.confirm([work])  # everything costly is done: only the write left
        if c.answer is Answer.WRITE:  # else drop it, report nothing
            written = await run_in_thread(lambda: self.index.put(work.uid, entry, c))
            await self.report([work], written)

    async def refresh(self, work: Work, held: Entry) -> None:
        """The store holds the revision; the Source may have changed only its title or source_url,
        which raises no offer: one read of those, none of the content."""
        fields = await read_platform(lambda: self.handoff.document_fields(work.uid))
        fresh = replace(held, title=fields.title, source_url=fields.source_url)
        [c] = await self.handoff.confirm([work])  # ask first, even with nothing to write
        if c.answer is Answer.WRITE and fresh == held:
            await self.handoff.done([work])
        elif c.answer is Answer.WRITE:  # only those two changed: write them
            written = await run_in_thread(lambda: self.index.put(work.uid, fresh, c))
            await self.report([work], written)
```

`read_platform` 包住兩個讀取：`content()` 或 `document_fields()` 丟出的 `PlatformError` 換成帶著它的狀態碼與
`reason` 的 `ApplicationError` 再丟，Temporal 照樣重試，重試用完時 workflow 呼叫 `give_up`，回報 `failed`，原因是
那個 `reason`；其他例外經過 `without_message`，原因是 `STEP_FAILED`（§7.4 Reports）。

`Index.put` 代表你的儲存的寫入：它收下 `Confirmation`，在交易開始時讀 `time_left()` 當作這次寫入的時間上限（〈寫入的期限〉），
不足 1 秒就什麼都不寫、回傳 `False`，owner 這時回報 `failed`（`WRITE_WINDOW_PASSED`）。儲存的讀與寫和
`embed` 一樣經過 `run_in_thread`：在 `asyncio.to_thread` 裡呼叫，不擋住 event loop。失敗時 `without_message`
每個 attempt 記一行 WARNING log（和 temporalio 自己那行同級：重試可能接著成功），帶例外的類別名稱與出錯的位置（每一層的檔案、行號、函式與那一行的程式，不帶訊息與區域
變數），再丟只帶類別名稱的 `ApplicationError`（上面〈workflow 只傳識別，資料在 activity 裡讀〉）；
`asyncio.CancelledError` 照原樣傳出。範例裡的記憶體儲存立刻寫完。

範例的 `Index` 一份文件一筆，以 `uid` 為 key，不分 Resource；pilot 沒有 rebind。有 rebind（#205）時，文件從
r1 移到 r2，r1 已放行的寫入晚於 r2 的寫入落地，就蓋掉 r2 的 entry，之後 r1 的移除把它清掉，r2 已經 ack 卻沒有
內容；這樣的 owner 的儲存要以（Document、Resource）為一筆。

### 以 Resource 為單位、湊批後生成多頁

[`examples/per_resource.py`](../../examples/per_resource.py)：workflow 把同一個 Resource 的文件留著，滿
`Batching.size` 份或第一份等滿 `Batching.window` 秒就生成。移除不等湊批，也把排隊中的同一份拿掉，
但排在那個 Resource 正在跑的生成之後，排著時每 `removal_poll` 秒送 `working`。同時進行的變更最多 `in_flight`；
空位全滿與接續之前，每 `removal_poll` 秒只拿移除，最多 `removals_in_flight` 個，不佔 `in_flight`。湊批中的文件
最多 `max_waiting`，到時最舊的批提早開始（〈歷史長度與同時進行的變更〉）。

```python
        pages = await run_in_thread(lambda: render(before | new))  # all costly before confirm
        writing = [w for w in works if w.uid in new] + held_already  # held ones ask first too
        asked = zip(writing, await self.handoff.confirm(writing), strict=True)
        let_through = [(w, c) for w, c in asked if c.answer is Answer.WRITE]
        await self.handoff.done([w for w, _ in let_through if w.uid not in new])  # held
        fresh = [(w, c) for w, c in let_through if w.uid in new]
        if fresh and len(fresh) < len(new):  # some not let through: pages without them, ask again
            through = {w.uid: new[w.uid] for w, _ in fresh}
            pages = await run_in_thread(lambda: render(before | through))
            again = zip(fresh, await self.handoff.confirm([w for w, _ in fresh]), strict=True)
            kept = [(w, c) for (w, _), c in again if c.answer is Answer.WRITE]
            if len(kept) < len(fresh):  # changed again: no third render
                await self.handoff.failed([w for w, _ in kept], RUN_CHANGED)
                kept = []
            fresh = kept
        if fresh:  # a failed one keeps its old content on the pages (D2)
            written = {w.uid: new[w.uid] for w, _ in fresh}
            args = (resource_id, written, pages, [c for _, c in fresh])
            published = await run_in_thread(lambda: self.wiki.publish(*args))
            await self.report([w for w, _ in fresh], published)  # what the pages reflect (D1′)
        await self.handoff.failed(unreadable, "UNREADABLE")
        for reason, failed in failed_reads.items():
            await self.handoff.failed(failed, reason)
```

頁在 `confirm` 之前就生成好：昂貴的工作都在 `confirm` 之前，window 裡只有儲存的寫入，而且這次寫入要放得進
`write_window_s`。有文件沒被放行時，從被放行的那幾份重新生成頁，再為它們問一次 `confirm`，把新的答案
交給發布：window 還開著的 token 得到剩下的時間，window 已經結束的照一般 token 判定，可以再得到 `write` 與
新的 window（§7.4 Confirmations）；保留的交付的 token 例外，它只有一個 write window，window 結束後再問得到
`discard`（§7.4 Kept offers）。第二次沒得到 `write` 的丟掉；只要有丟掉的，就不再生成第三次，其餘的
這次回報 `failed`，原因 `RUN_CHANGED`，留給下一次生成。一次發布寫進好幾份文件，期限取它們最短的 `time_left()`，由儲存在交易開始時讀；不足
1 秒就整次不發布，那幾份回報 `failed`（`WRITE_WINDOW_PASSED`）。移除也一樣：頁先從去掉那份文件的內容
生成，再 `confirm`、再寫。`summarize` 讀不出的內容回傳 `None`，那一份回報 `failed`，原因 `UNREADABLE`；換成讀不出時丟例外的實作，整批就成為失敗的
步驟（`STEP_FAILED`）。範例對讀內容失敗（`PlatformError`）回報
`failed`，原因是那個錯誤的 `reason`（§7.4 Reports，G2）；內容讀取回 `410` 時 target 已經變了，那個 `failed` 會被 `ignored`（規格 §5.9 的表）。

第二次生成在第一次 `confirm` 開的 write window 裡跑：window 開著時平台不交那幾份文件的移除，它們的移除
這段時間在等。第二次生成結束時只剩不到 1 秒的話，第二次 `confirm` 沒有一份回 `write`（剩 0 秒的 `write`
回成 `DISCARD`），什麼都不發布、不回報，window 就無聲結束；平台把它算成一次失敗，之後再交。所以一次
生成要遠短於 `write_window_s`：生成的時間接近或超過 window 時，每個生成途中有變更的 run 都會這樣無聲
結束、算成失敗，也算一次沒有成功的交付，到 `max_failed_reports` 次時平台停止交付（#507）。

回報 `RUN_CHANGED` 的文件已經得到過 `write`，它的 window 還開著：「a write window opened for it stays
open until it ends, since a write the owner gave up on may still land」（§7.4 Reports）。所以它要等
window 結束、而且失敗的間隔也過了才再交；這段時間 Source 的列是 `failed`、原因 `RUN_CHANGED`（§5.5）；Source 刪除它時，
移除也要等 window 結束才交。回報 `RUN_CHANGED` 的是沒有變的那幾份，它們的 `seq` 沒變，連續失敗的次數
不歸零，變更頻繁的 Resource 可能一連好幾次生成都這樣。`RUN_CHANGED` 也是 `failed` 回報，那份交付照算一次：同一個
`seq` 的第 `max_failed_reports` 次（預設 8）交付以 `failed` 結束時，平台停止交付這份沒有變的文件，發停止的告警
（`kp_handoff_stops_total`），Source 看到 request `failed`（§7.4 Reports、Logs and metrics）。後面幾輪的間隔是
16、32 分鐘，所以要這個 Resource 至少持續變動約 63.5 分鐘才會這樣。恢復：那份文件有新版，或你宣告 Reset。
團隊要預期這個後果：它不是程式的錯誤，表示這個 Resource 在一次生成的時間裡一再變更，生成跟不上它的變更。
同一批裡別份文件出了新版不讓它的 `confirm` 回 `discard`（保留的交付；交付結束之後才 `confirm` 的
除外），這種 `RUN_CHANGED` 只在刪除等其他變更時才發生。
`STEP_FAILED` 也一樣照算：一次失敗的步驟讓整批每一份都回報它，同一批的文件失敗次數相同、再交的時間也接近，
所以一份讓步驟丟例外的文件會讓同一批的健康文件和它一起停止；範例對讀不出的內容回傳 `None`、只回報那一份，
就是在避免這種情況。範例在 write window 不足時回報的 `WRITE_WINDOW_PASSED`（〈寫入的期限〉）也是 `failed`，同樣照算。

**同一個 Resource 一次只有一個變更。** 這個範例的安全靠它：一次生成或一個移除，同一個 Resource 同一時間
最多一個。範例只有一個 execution 拉文件，在它的 workflow 裡把同一個 Resource 的變更串成一列
（`latest[resource_id]`），晚到的發布才不會把已移除的文件寫回去（F2）。兩個變更同時跑就破了：一次生成從
還有某份文件的內容生成頁，同時那份文件的移除被拿去做完並 ack，生成接著發布舊的頁。要擴充就加跑 activity
的 Temporal worker。要不只一列時，由拉文件的那個 execution 把每個 Resource 的工作只送進那個 Resource 的
一列；各自拉文件的幾個 execution 做不到，因為 `take` 不能選 Resource。跑一列的不論是什麼，它的 activity
還在跑時都不能被結束；舊的 execution 被 terminate 之後才啟動的新 execution，要等舊的那些還在跑的 activity
結束（最多 `step`）才拉。`per_document.py` 沒有這個限制：它的每次寫入都是一份文件自己經過 `confirm` 的寫入。範例的做法是
把比對 Resource 與刪除放在 `Index.delete` 的同一步，它代表儲存的一個交易；真的儲存要讓兩者在一個交易（或
一個鎖）裡，否則同一份文件在另一個 Resource 下的寫入可能夾在中間。

**entries 與頁在同一個交易提交。** 範例從 entries 判斷儲存已經有那一版，對那幾份只 `confirm` 再回報
`done`；這只在 entries 與頁一起寫入時為真。stand-in 在 `publish` 裡先寫哪一個沒有意義，它代表一個交易。
用兩個儲存時，發布先寫頁、最後寫 entries：entries 是頁已經有那一版的標記；移除先刪 entry、最後寫頁：
先寫頁之後當掉的話，串在後面的生成會從 entries 把已移除的文件的內容又生成回頁上。照這個順序，在兩次寫入
之間當掉時，頁上仍有已移除的內容，直到重試為止，而且 `done` 沒有送出。

### 真的儲存：reference projection

[`src/kp_reference_projection/projection.py`](../../src/kp_reference_projection/projection.py) 是一個用
`HandoffClient` 的 owner，儲存是真的 PostgreSQL，走的是 `per_document.py` 的做法（#414）。它照〈寫入的期限〉
的規則寫：交易開啟時讀 `time_left()`，把剩下的時間減掉一個餘裕當作 statement timeout，COMMIT 之前再讀一次
時間，不夠就 rollback 並回報 `failed`（`WRITE_WINDOW_PASSED`）。被拒的回報它計數並記 log；不是平台造成的
失敗回報 `failed`，原因 `STEP_FAILED`，平台的失敗帶平台的原因碼；被拒的回報算在
`kp_projection_failures_total{step="report", reason}`。它在每次寫入時讀 `document_fields()`（失敗時
`step="fields"`），`title`、`source_url` 與 `metadata` 和 entry 一起存，查詢結果帶著它們；儲存已經有那一版時
只讀它們、不讀內容，沒變就 `done`，變了只寫它們（#443）。這三欄由 puller 啟動時套用 schema 加上，查詢端從不
套用 schema，所以先部署 puller：在還沒有這三欄的儲存上，查詢端回 `503`，直到 puller 跑過；這之前寫入的
entry 三個值是 NULL，直到那份文件下次寫入或 Reset；還在跑的舊版 puller 寫的列沒有它們。它是平台自己的參考實作，不是給團隊部署的產品；規格
§13 寫了它在 TEST 的切換。

下面是它自己的簡化，團隊不要照抄，照第一部分與〈寫入的期限〉做：`confirm` 呼叫失敗時它不拿同一個 token 再問，
直接回報 `failed`；`done` 呼叫失敗時它不再送，交付以沉默結束（兩者的差別見〈平台停機或呼叫遺失時〉）；它在 `confirm` 之前把交出的版本記在
儲存裡（給查詢的 `stale` 用的記帳，不是內容）；0.5 秒的餘裕與單一一張表是它自己的。它的 `KP_PROJECTION_RESET`
設定留著不拿掉時，平台資料庫 rewind 到套用之前，會再套用一次。

### 先 `confirm` 再 `done`

回報 `done` 之前一定先 `confirm`、得到 `write`，儲存已經有那一版時也一樣：「A store that already holds
the target still asks first, then reports」（§7.4 Reports）。沒有放行就送的 `done`，只要最後放行的寫入
不是這個 token 的 generation 與 `seq`，就被拒（`refused`、`UNCONFIRMED`），例如 Reset 之後的 `bulk` 交付、
target 從 A 變 B 再變回 A、任何新的 `seq`。被拒的項目出現在 `done` 的回傳值與 WARNING log；紀錄仍然欠著，
會一直再交，Reset 之後 `reset_pending` 也不會歸零。

移除也一樣：儲存裡沒有這份文件在那個 Resource 底下的任何東西時，照樣先 `confirm`、得到 `write` 再 `done`，
不改儲存，也不用看 `time_left()`（範例的做法是照樣看，也可以）。移除的 target 是 nothing，儲存已經是那樣：「A store that already holds the
target still asks first, then reports」；移除也不能回報 `skipped`：「A removal cannot be skipped」（§7.4 Reports）。

### 移除：先標記、之後再刪

這是本文建議的一種做法，不是規格的要求；兩個範例都是拿到移除就立刻刪，沒有這樣做。規格允許的是三個條件
（§7.4 The owner's obligations，2026-12-08 裁決，#475）：

- `done` 那一刻起，這份文件在那個 Resource 底下查不到、不被引用；為退回保留的副本也一樣。
- 標記的資料在那次 `done` 之後 30 天內實體刪除（暫定）。這只管線上儲存，不管備份。
- 標記的資料只有在平台再交這份文件、那次 `confirm` 回 `write` 之後才能再用。

`title`、`source_url` 與 Source Metadata 也照這三條。

平台在資安事件時的立即清除只涵蓋平台保存的部分，碰不到團隊的儲存；事件怎麼通知到團隊是 #56 的事（規格 §8）。

**儲存。** 每筆（Document、Resource）的資料帶一個 `removed_at`，空的表示還在用。所有讀的路徑都只看
`removed_at` 是空的：搜尋、查詢、生成頁時讀的輸入、連結、讀者看得到的頁面歷史與舊版頁、為切換或退回保留的
副本，以及從它算出的回答快取。漏掉一條路徑，就是一個不實的 ack（F8）。

**移除。** 和立刻刪的移除走同一條路，只把刪換成標記：

1. 頁的重新生成在 `confirm` 之前做，從去掉這份文件的內容生成（上面〈以 Resource 為單位、湊批後生成多頁〉）。
2. 然後 `confirm`。
3. 得到 `write` 之後，在 `time_left()` 秒內用一個交易做完：設 `removed_at`、發布新頁、標記用到它的舊版頁、
   讓快取失效。
4. 回報 `done`。

標記就是這次移除的寫入，要放得進 `write_window_s`。它不能延後到 `done` 之後，也不能排到下一次生成：一份移除在
`confirm` 之前可能要等（上面〈歷史長度與同時進行的變更〉列的幾種情況），但 `confirm` 之後就要在 window 裡標記。
儲存裡沒有這份文件時，照樣 `confirm`、`done`。

**到期。** 團隊自己的排程工作（Temporal Schedule 或 CronJob）實體刪除標記滿期限的資料，包括標記的舊版頁與
保留的副本裡的。

- 平台不交付這個刪除，也不用 `confirm`：它不改變任何讀者查得到的東西（§7.4 The owner's obligations）。
- 期限用你自己標記時記下的時間算。這個時間早於平台記下 `done` 的時刻；平台記的時間是它資料庫的時鐘。
- 刪除的門檻要留餘裕，至少是排程的間隔加上一次執行的時間：刪掉 `removed_at` 早於「現在減（30 天減餘裕）」的
  資料。否則標記滿 30 天之後下一次執行才刪，就超過期限。
- 排程工作停了，平台看不到，告警要自己設。過了期限沒刪不算不實的 ack，Reset 也修不了（Reset 再交的移除不會
  動標記的資料），要你自己刪。

**再交一份寫入。** 例如 Knowledge Profile 拿掉這個 projection 又加回來，或平台資料庫還原到刪除之前。拿到寫入的
交付，而儲存裡有這份文件標記的資料時：

- 標記的那一筆不算 `held`：照〈一份文件一筆〉的寫法判斷「儲存已經有那一版」時（`held and same`），它算「沒有」。
  所以它不走 `refresh` 那條路，也不能不清標記就回報 `done`。
- 標記的正好是 target 那一版：可以不重做昂貴的工作。`confirm` 回 `write` 之後，在 window 裡重新讀
  `document_fields()`（規格：留著這些欄位的 owner「reads them ... when it writes the Document」），用一個交易寫入
  欄位、清掉 `removed_at`，然後 `done`。
- 清標記時找不到那一筆（到期的排程工作先刪了）：照一般的寫入做完整的寫，再 `done`。
- 標記的是舊版：當作不存在，照一般的寫入做。`done` 要反映 target（D1′）。
- 只用在那次交付的 target、那次交付的 Resource 底下。
- 改綁（試行沒有改綁，#205）：舊 Resource 底下標記的資料，正好是那次交付的 target 那一版、那次 `confirm` 回
  `write` 時，可以拿來當新 Resource 寫入的輸入。寫出來的在新 Resource 底下；舊 Resource 底下的仍是標記的，期限
  照它自己的算（規格的決定，不是裁決：§7.4 The owner's obligations）。
- 沒有 `write` 就不清標記，也不要有「復原刪除」的管理工具。
- 一份寫入因為沒有成功的交付到上限而停止交付時（〈失敗的上限〉），平台不交它，所以它標記的資料一直不能用，直到
  新的版本或 Reset 讓平台再交。

**Reset。** 平台再交每一筆，包含移除。

- 儲存裡已經標記的移除，儲存已經是那樣：`confirm`、`done`，不改儲存。期限照第一次標記的 `done` 算，不重算。
- 寫入照上一段做。

**從備份還原。**

1. 關閉查詢端，還原儲存。
2. 宣告 Reset，確認 summary 的 `declarations.reset` 是你的編號。
3. 還原回來的資料保留它在備份裡的樣子：
   - 備份之後才移除的文件，在還原的儲存裡沒有標記，查得到。所以查詢端要關著，等 Reset 再交它們的移除，重新
     標記。這些資料的期限從這次 `done` 算。
   - 備份裡已經標記的資料，照樣是標記的。期限照原本標記的 `done` 算，已經過期的在下一次排程時刪掉。
4. `reset_pending` 為 0 時再開放查詢端。

2026-12-08 的裁決是：30 天不管備份本身。備份可以留多久，這裡不決定（公司的資料規則可能有規定）。

### 測試

`kp_sdk.fake_platform.FakePlatform(wait, removal_wait, write_within, now, max_failed_reports=8)` 是記憶體裡的
平台，四個值對應登記的 `wait_s`、`removal_wait_s`、`write_window_s`、`max_failed_reports`，時間由你傳入的
`now` 控制；同一個 target 的第 `max_failed_reports` 次交付沒有成功結束（`failed` 或沉默）時，它和平台一樣停止交付那個 target。它照規格 §7.4 保存每筆
紀錄（target 與它的 `seq`、generation、放行的寫入與 write window、ack、目前的交付），宣告用介面上的
`declare_reset`、`declare_redo`、`get_summary`。`publish()`、`delete()` 扮演 Source 與平台的變更；
`publish()` 的 `title`、`source_url`、`metadata` 與 `redeclare()` 扮演 Source 宣告的這三個值，`redeclare()`
只改它們、不交付（a22）；
`status()` 近似 Source 看到的一列。它不是契約：`tests/test_handoff.py` 用同一組測試對它與對真的 api
（`HandoffClient`，api 在測試的程序裡、PostgreSQL 由 Testcontainers 啟動）各跑一次，切換只靠
`tests/handoff_sides.py` 的一個 fixture。只對 fake 跑的有：兩個執行緒同時拉、讀 fake 的時鐘或上限、檢查
介面的名稱，因為它們測的是 fake 本身；Source 看到的列（`source.expect_fake_view`）也只在 fake 檢查：fake 的列
是一筆紀錄的列，api 的列是一個 `process` request 每個 projection 一列（#332，§5.5），形狀不同（下面差異表
第 1 列）；`delete` request 的列也只在 api 上（#334）。範例在 CI 裡對它跑，兩個範例的主要測試也對真的 api 跑，要 fake 的時鐘
或故意出錯的 fake 的只對 fake 跑：[`tests/test_handoff_examples.py`](../../tests/test_handoff_examples.py)。

```python
def platform(clock: Clock) -> FakePlatform:
    return FakePlatform(wait=WAIT, now=clock)
```

### 名稱對照：SDK 與規格

左欄是 `src/kp_sdk/handoff.py`、`src/kp_sdk/handoff_client.py` 與 `src/kp_sdk/fake_platform.py` 的名稱，
中欄是規格 §7.4 的名稱與路由，右欄列出每一個不一致。

| SDK / `FakePlatform` | 規格 | 不一致 |
|---|---|---|
| `Handoff.take(limit=1, *, removals_only=False)` | `take`，`POST /handoff/v1/offers`，body `{"limit", "removals_only"}`，`limit` 1 到 1000 | SDK 有預設值 1；`limit` 超過 1000 時 client 只要 1000 份，小於 1 時回空的、不送請求；`removals_only` 只在 `True` 時送（比 #476 舊的 api 對帶這個欄位的 body 回 `400`，`false` 也一樣） |
| `Work` | 一個 offer（§7.4 Offers 的欄位表） | 無 |
| `Work.uid` | `document_uid` | 名稱不同 |
| `Work.resource_id` | `resource_id` | 無 |
| `Work.kind`：`Kind.REMOVAL`、`UPDATE`、`REDO`、`BULK` | `kind`：`removal`、`update`、`redo`、`bulk` | 值相同 |
| 無 | `action`：`write` 或 `remove` | SDK 沒有這個欄位；owner 用 `kind == Kind.REMOVAL` 判斷 |
| `Work.canonical_revision_id` | `canonical_revision_id` | 無 |
| 無 | `source_revision_id` | SDK 沒有這個欄位；`take` 記的 INFO log 行帶它（〈關聯欄位與 log〉） |
| `Work._handle`（私有） | `token`：不透明、最多 512 字元、平台簽章、帶拿走它的 projection | 名稱不同；`HandoffClient` 帶的就是規格的 token，`FakePlatform` 給自己的不透明字串 |
| `Handoff.working(works, stage, progress)`，回傳 `None` | `working`，`POST /handoff/v1/progress`，逐項回 `taken` 或 `ignored` | SDK 不回結果 |
| `Progress(done, total, unit)` | `progress`：`{"done", "total", "unit"}` | 無 |
| `Handoff.confirm(works)`，回傳 `list[Confirmation]` | `confirm`，`POST /handoff/v1/confirmations`，逐項 `{"answer"}`，`write` 另帶 `write_within_s` | 無 |
| `Confirmation.answer`：`Answer.WRITE`、`DISCARD`、`DONE`；`Confirmation.time_left()` | `write`、`discard`、`done`；`write_within_s` | `time_left()` 是拿到答案的那次送出的時刻加上 `write_within_s` 減掉現在，最小是 0，一律在寫入時讀；線上 `write_within_s` 是 0 的 `write` 回成 `DISCARD`，`WRITE` 到寫入時仍可能沒有時間；比較兩個 `Confirmation` 只看 `answer` |
| `Handoff.done(works)`、`skipped(...)`、`failed(...)`，回傳 `list[Refused]` | 一個 `report`，`POST /handoff/v1/reports`，`outcome` 為 `done`、`skipped`、`failed`；逐項回 `taken`、`ignored` 或 `refused`（帶 `reason`） | SDK 分成三個方法；只回傳 `refused` 的項目，`taken` 與 `ignored` 不分 |
| `skipped(works, reason, cause)`、`failed(works, reason)` | `error`：§7.3 的錯誤區塊，`domain`、`reason`、`message`、`retryable` 必填，`skipped` 與 `failed` 都要帶 | SDK 只收 `reason`（`skipped` 另收 `cause`），其餘由 client 填（上面〈`failed` 與 `skipped` 的錯誤區塊〉） |
| `Handoff.content()`、`artifact()` | §5.9 的兩個 `/read/v1/` 讀取 | 無 |
| `Handoff.document_fields(uid)`，回傳 `DocumentFields(title, source_url, metadata)` | `GET /read/v1/documents/{document_uid}`，回 `{"title", "source_url", "metadata"}`（§5.9） | `DocumentFields` 的 repr 不顯示三個值 |
| `Handoff.declare_reset(number)`、`declare_redo(number)`，回傳 `Declared(applied, records)` | `POST /handoff/v1/resets`、`POST /handoff/v1/redos`，body `{"number"}`，回 `{"applied", "records"}`；較小的整數是 `409` `DECLARATION_STALE` | 無 |
| `Handoff.get_summary()`，回傳 `Summary` | `GET /handoff/v1/summary` | 無 |
| `HandoffClient(base_url, credential, projection)` | projection 的服務憑證與登記（§7.4 Identity and registration） | 無 |
| `FakePlatform(wait=..., removal_wait=..., write_within=..., max_failed_reports=8)` | 登記值 `wait_s`、`removal_wait_s`、`write_window_s`、`max_failed_reports` | 前三個名稱不同；fake 的 `removal_wait` 預設等於 `wait`，`write_within` 預設 60 且沒有 300 的上限；`max_failed_reports` 同名、預設 8，不檢查 1 到 50 |
| `FakePlatform.publish(uid, resource_id, canonical_revision_id, body, artifacts, first_fill, *, title, source_url, metadata)` | 一次 raise：Canonical Acceptance 或 rebind；`first_fill=True` 對應新加入的 projection 的 `bulk`；三個關鍵字是同一次宣告的 `title`、`source_url`、`metadata`（§6.5） | 只是測試的驅動 |
| `FakePlatform.redeclare(uid, *, title, source_url, metadata)` | 只改這三個值的宣告（§6.5）：一個值取代，`None` 保留，`metadata={}` 清掉；不 raise（a22） | 只是測試的驅動；不存在或已刪除的文件丟 `KeyError` |
| `FakePlatform.delete(uid)` | target 變成「nothing」的 raise：刪除，或 Knowledge Profile 不再指名這個 projection | 只是測試的驅動；之後 `document_fields(uid)` 丟 `PlatformError(410, "DOCUMENT_DELETED")` |
| `FakePlatform.status(uid, resource_id)`，回傳 `Row` | §5.5 一個 request 的一列 | fake 是每筆紀錄一列，不分 request |
| `Row.state`：`waiting`、`processing`、`done`、`skipped`、`failed`、`removed` | `process` request 的列：`served`、`skipped`、`failed`、`waiting`；`delete` request 的列：`waiting`、`removed` | `processing` 與 `done` 不是規格的狀態；規格裡交付中的文件是 `waiting` 加 `details`，寫入 ack 之後是 `served` |
| `Row.stage`、`Row.progress` | 列的 `details`：`stage` 與 `progress` | 無 |
| `Row.reason` | 列的 `error`（錯誤區塊） | fake 只存一個字串 |
| fake 對不存在的版本丟 `PlatformError(503, "CONTENT_MISSING")` | §5.9：不存在的版本是 `404` `REVISION_NOT_FOUND` | 錯誤碼不同 |
| `FakePlatform.lose(uid, canonical_revision_id)` | storage 遺失了那一版的內容：§5.9 的 `503` `CONTENT_MISSING` | 只是測試的驅動；之後那一版的 `content()` 丟 `PlatformError(503, "CONTENT_MISSING")` |

### `FakePlatform` 的行為與規格的差異

`FakePlatform` 照規格 §7.4 的紀錄做（#413）。下面是它和規格或真的 api 仍然不一致的地方。

| # | `FakePlatform` | 規格或真的 api |
|---|---|---|
| 1 | `status(uid, resource_id)` 是一筆紀錄的列，不分 request：交付中是 `processing`（帶 `stage` 與 `progress`），寫入的 ack 之後是 `done`，有新 target 時不再是 `done`；`failed` 與 `skipped` 只帶一個原因字串；沒有 stall，也不結清 | 真的 api 在 `GET /v1/requests/{request_id}` 給 `process` request 每個被要求的 projection 一列（#332）：`waiting`（stalled 時帶 `PROGRESS_STALLED`）、`served`（serve 這個 request 的 Source Revision 或更新的，寫新版期間也是）、`skipped`、`failed`，錯誤是錯誤區塊；`waiting`、`skipped`、`failed` 的列帶最後一次 `working` 的 `details`，以及平台記下的最後一次拿取時間 `taken_at`（拿的是 R 或更新的版本時，#469）；每一列都 final 時 request 結清（§5.5）。`removed` 是 `delete` request 的列，#334 |
| 2 | Reset 之後，已經移除的文件的列在移除再被 ack 之前顯示 `waiting` | G1：「so a Reset changes no `process` request's row」；還沒判定的刪除，`delete` request 的列在移除再被 ack 之前也是 `waiting`（§5.5），和 fake 相同；已顯示 `deleted` 的文件仍是 `deleted`（F5） |
| 3 | `declare_redo` 之後 `redo` 交付立刻出現，`get_summary()` 的 `raising` 永遠是 0 | Redo 之後，`redo` 交付要等 CronJob `kp-admission declare` 逐份文件 raise 過才出現（§7.4 The record）：等 `get_summary()` 的 `raising` 歸零。`raising` 也算 Knowledge Profile 的變更還沒走到的文件，包括 Knowledge Profile 指名這個 projection 之後、第一次 `declare` 之前 Source 的每份文件 |
| 4 | 不是它交出的 token 丟 `PlatformError(400, "INVALID_ARGUMENT")` | 簽章不符或別的 projection 的 token，整個呼叫 `400`（§7.4 Offers） |
| 5 | 已刪除的版本照樣讀得到內容；不存在的版本丟 `PlatformError(503, "CONTENT_MISSING")` | 已刪除的版本 `410`，不存在的 `404`（§5.9）。內容遺失（`503` `CONTENT_MISSING`）的那條路用 `lose()` 在 fake 上跑得到；`410` 與 `404` 的跑不到 |
| 6 | `delete()` 之後 `document_fields()` 一律丟 `410` `DOCUMENT_DELETED`，`delete()` 代表的是 Knowledge Profile 不再指名這個 projection 時也一樣 | Knowledge Profile 不再指名這個 projection 時文件沒有被刪除，§5.9 的讀取照樣回 `200` |
| 7 | `title`、`source_url`、`metadata` 不做 §11 的檢查（長度、層數、整數的範圍都不看），`metadata` 照給的樣子保存：key 的順序保留，數字不改，`1e22` 與 `-0.0` 照原樣是 float | 宣告時照 §11 檢查；讀回的是 §6.5 的儲存形式：key 的順序不保留，小數讀回最接近的 double，大小在 `1e16` 以上的小數寫成整數（`1e22` 讀回 `10000000000000000000000`），`-0.0` 讀回 `0.0` |
| 8 | 空的 `uid` 或帶 `/` 的 `uid`：`document_fields()` 丟 `PlatformError(404, "DOCUMENT_NOT_FOUND")` | 多半對不上路由，api 回 `404`、沒有 reason（`UNKNOWN`）；形如 `x/revisions/y` 的會走到內容讀取 |
| 9 | `delete()` 之後對同一個 `uid` 再 `publish()`，三個值從空的開始，讀取又回 `200` | Source 刪除之後再宣告同一個 `document_id`，文件得到新的 `document_uid`；舊的 `document_uid` 一直回 `410` |
| 10 | `document_fields()` 只回 `200`、`404`、`410` | 資料庫不回答時 `503` `UNAVAILABLE`；文件已經 finalize、還沒有被接受的版本時，這個讀取回 `200`（內容讀取在這時回 `404` `REVISION_NOT_FOUND`） |
| 11 | `take(removals_only=True)` 一定照做 | 比 #476 舊的 api 對帶 `removals_only` 的 body 回 `400` `INVALID_ARGUMENT`（規格 §13）；在 fake 上驗這條路，用一個子類別在 `removals_only` 時丟 `PlatformError(400, "INVALID_ARGUMENT", ...)`，如範例測試的 `Takes(old=True)` |
| 12 | 保留的交付（§7.4 Kept offers，#520）：`publish()` 給這個 `uid` 一個沒發過的 revision ID 時，算同一份文件更新的 Source Revision，還沒 `confirm` 的交付保留；給發過的 revision ID，或帶 `first_fill=True`，算不保留的改變，交付結束。沒有「被取代的修訂是撤回的版本做的」這種情況；`wait_s` 建立之後不能改。SDK 的版本號沒有因為 #520 改變（0.1.0）：要知道手上的 wheel 有沒有保留的交付，在 `FakePlatform` 上 `publish`、`take`、再 `publish` 一個新的 revision ID，那個 token 的 `confirm` 回 `write` 就是有 | 平台比的是 Source Revision 的 `sequence`；被取代的修訂是撤回的版本做的時候，第一次不保留；登記的 `wait_s` 改了，從那份交付的下一次 `working` 起用新值。平台升級到 #520 的期間，還沒升級的 `api` pod 對保留的 token 照舊回 `discard`、對它的 `working` 不套 keep end（規格 §13「Kept offers at the rollout of #520」） |

### 現況：今天能跑什麼，什麼在等哪張票

今天（`dev`，2026-12-10）團隊能跑：兩個範例 owner 對 `FakePlatform`，也對真的 `api`（`HandoffClient`）；
兩個團隊宣告與 summary；平台的 restore 與退役宣告（CronJob `kp-admission declare`）。平台已經照紀錄判定：

- **刪除判定**（`enforce`）只在沒有任何 projection 的紀錄 possibly held 時判完成：持有過那份文件的
  projection，要它的移除被放行並 ack（§8，e3 的 y5）。
- **readiness** 跟著 ack：一個 projection serve 的是它最後一個寫入 `done` 的版本（§7.1，e2 的 x2）。值是
  §7.1 的新值（#333、#334，2026-12-08）。
- 刪除記下 10 分鐘還沒判完成時，`kp_admission_deletions_unenforced{reason}` 把它算在一個原因下，依序取第一個
  成立的：`silent`（擋住它的某個 projection 15 分鐘沒有呼叫 `take`，只拿移除的 `take` 也算呼叫，從沒拉過的也算；gauge 只有 `reason`，是哪一個看 `enforce` 的 log 裡的 `held_by`）、`reset`（擋住它的紀錄在 Reset
  之後還沒重新 ack 移除）、`held`（其他：一筆紀錄 possibly held，例如移除還在等交付、重試或 write window）
  （§8「A deletion counts once, under the first that holds: `silent`, then `reset`, then `held`.」）。

`process` request 的列與結清（#332）、文件的 readiness 新值與路由（#333）、`deleting` 與 `delete` request 的
狀態與列（#334）已經建好。

| 項目 | 今天（`dev`） | 等 |
|---|---|---|
| owner 介面 `kp_sdk.handoff` | 有（#407、#413） | 無 |
| 記憶體裡的平台 `kp_sdk.fake_platform` | 有；不是契約，差異見上表 | 無 |
| SDK 對真的 api 的 client `kp_sdk.handoff_client` | 有（#413，2026-12-07）：四個呼叫與三個宣告呼叫都對真的 api 測過 | 無 |
| 兩個範例與它們的測試 | 有；CI 對 `FakePlatform` 跑，主要的兩個測試也對真的 api 跑 | 無 |
| 平台的紀錄、`take`、`working`、`confirm`、`report` | 有（#412，2026-12-07） | 無 |
| 宣告、`get_summary`、CronJob `kp-admission declare`、handoff 的 gauge | 有（#412，2026-12-07） | 無 |
| 平台資料庫的 restore 還沒套用時 `enforce` 不判定（y10） | 有（#412） | 無 |
| readiness 讀的「每個 projection serve 哪一版」與刪除判定讀紀錄；reference projection 用 SDK 拿交付 | 有（#414，2026-12-07） | 無 |
| 文件的 `title`、`source_url` 與 Source Metadata 的讀取（`document_fields`，§5.9）；`per_document.py` 與 reference projection 寫入時讀 | 有（#443）。已知的限制：只改它們的變更要等那份文件下次寫入的交付才進 projection 的儲存，那次交付可能永遠不來 | 無 |
| rebind 的兩筆紀錄 | 沒有；pilot 沒有 rebind | #205 |
| 保留的交付（§7.4 Kept offers；2026-12-09 的裁決，#485） | 有（#520，2026-12-10），真的 api 與 `FakePlatform` 都是；兩邊的差異在〈`FakePlatform` 的行為與規格的差異〉第 12 項 | 無 |
| `process` request 的列與結清、刪除時顯示 `cancelled`（ADR-0017，§5.5） | 有（#332，2026-12-07） | 無 |
| 文件的紀錄與 `/status` 路由、readiness 的新值、清單的多值 `readiness` 與 `needs_source_action`（ADR-0017，§5.6、§5.7、§7.1） | 有（#333，2026-12-08） | 無 |
| Source 看到的刪除（ADR-0017：`deleting` 與 `deleted`、`delete` request 的狀態與列、`DELETION_STALLED`） | 有（#334，2026-12-08） | 無 |

依據：規格 §14 的票表（I7 到 I7e、I6 到 I6b）與各節開頭的實作註記，以及已合併的 #412、#413、#414、#415、#332（2026-12-07）、#333 與 #334（2026-12-08）。

### 上線須知

一個 owner 團隊要接上一個真的平台實例時，要交什麼、會拿到什麼、打哪裡、上線前驗什麼。這一節寫這個 release
的做法；每個名稱、值與錯誤碼都出自規格 §7.3、§7.4、§5.9、authz API 文件、程式或平台的 chart，標「程式」或「chart」的
是規格沒有寫、這個 release 的程式或 chart 這樣做的，不是契約。誰做哪一步是今天的分工，規格沒有寫，不是契約；只有
「之後改值由你的團隊對平台的部署 repo 發 pull request」是規格定的（§7.4）。
主機名稱、實際的憑證與各環境的流程由各環境的平台團隊提供，不寫在這裡。

**照時間的步驟。** 誰做、做什麼、怎麼確認；細節在本節的第幾點。

| # | 誰 | 做什麼 | 怎麼確認 | 細節 |
|---|---|---|---|---|
| 1 | 你的團隊 | 定 projection 的名稱，量 `wait_s`、`removal_wait_s`、`write_window_s`（要時加 `max_failed_reports`），連同要列進哪個 Source 的 Knowledge Profile，交給平台團隊 | 名稱不是 `canonical`；和平台團隊確認沒有同名或已退役的名稱；值在第 1 點的界限內 | 第 1、2 點 |
| 2 | 平台團隊 | 產生你的憑證；把它的 digest 與你的登記（`track` 是你交的名稱）寫進 `KP_PIPELINES` 與 `KP_AUTHZ_PEP_CREDENTIALS`；部署 `api` | 登記在 `KP_PIPELINES` 卻不在 `KP_AUTHZ_PEP_CREDENTIALS`、少一個值或值超出界限時，`api` 拒絕啟動；只登記在 `KP_AUTHZ_PEP_CREDENTIALS`，或 digest 算錯時，`api` 照樣啟動，到第 5 步才看得到（第 3 點） | 第 1、3 點 |
| 3 | 平台團隊 | 把憑證原文與 `api` 的叢集內位址交給你 | 你拿到兩樣 | 第 3、4 點 |
| 4 | 你的團隊 | 憑證放進自己的 secret 管理；儲存是空的；部署 worker，還不開始 `take` | 檢查表第 2 項 | 第 1、3 點 |
| 5 | 你的團隊 | 驗證登記；通過後開始 `take`，告訴平台團隊 | 檢查表第 1 項通過 | 第 6 點的檢查表與它下面的指令 |
| 6 | 平台團隊 | 和那個 Source 的 owner 說好，把你的名稱加進它的 Knowledge Profile，再部署一次（這次部署跑 `kp-admission set-profile`），加進去之後告訴你 | `set-profile` 接受這個名稱（它拒絕 `KP_PIPELINES` 沒登記的名稱）；Source 有文件時，你的 `take` 開始拿到 `bulk` 的工作 | 第 6 點 |
| 7 | 你的團隊 | 補齊現有文件 | 平台團隊告訴你已經加進去之後，summary 的 `raising` 與 `owed.bulk` 都是 0（加進去之前讀到的 0 不代表補齊結束）；`stopped` 不是 0 時，那是平台停止交付的紀錄數（〈失敗的上限〉，§7.4 Reports） | 第 6 點 |

**1. 要交給平台團隊的。** projection 的名稱與三個值，需要時加第四個值 `max_failed_reports`：

| 值 | 意思 | 規格的建議值 | 界限 |
|---|---|---|---|
| `track`：projection 的名稱 | Source 的 Knowledge Profile 用這個名稱要求你；Source 在 request 的列上看到它（§5.5）；你的失敗顯示在它底下（§7.3） | — | 兩個 projection 不能同名（§7.3 Registration）；不能是 `canonical`（下面）；不能是已經退役的名稱（下面） |
| `wait_s` | 一份寫入的交付在 `confirm` 之前等多久；過了沒有回報，交付結束，紀錄再交（§7.4 Identity and registration、Silence）。也是保留的交付的 keep end：第一次保留的時刻加上它 | 1800 秒 | 正整數秒，沒有上限（程式） |
| `removal_wait_s` | 同上，一份移除的交付；「short enough for the cleanup target of §8」 | 120 秒 | 正整數秒，沒有上限（程式） |
| `write_window_s` | `confirm` 答 `write` 之後，對儲存的工作要落地或放棄的時間，寫入與移除都是（§7.4 Confirmations） | 60 秒 | 正整數秒，最多 300 |
| `max_failed_reports`（可以不寫） | 同一個寫入的 target 交付幾次、每次都沒有成功（回報 `failed` 或沉默）後，平台停止交付它（§7.4 Reports，#479、#507） | 不寫時是 8 | 整數 1 到 50 |

一份交付的期限怎麼走：從 `take` 起等 `wait_s`（移除是 `removal_wait_s`）；每個被接受的 `working` 把期限移到
那時再加同一個值（§7.4 Still working），保留的交付最多移到 keep end；`confirm` 答 `write` 之後改由 write window 計時，`working` 在 window 裡
不延長任何東西（§7.4 Still working「a write window is not extended」）；回報結束它。期限或 window 過了沒有回報，
交付結束，算一次失敗（§7.4 Silence）。

- **三個值一定要寫。** 程式沒有預設值：projection 的登記少了任何一個，或 `write_window_s` 超過 300，`api` 拒絕
  啟動，`set-profile` 也拒絕執行；其他角色不讀它們，照常啟動（§7.4「The `api` refuses to start on a
  projection's registration without the three values, with `write_window_s` above 300, or with a
  `max_failed_reports` that is not an integer from 1 to 50; `set-profile`, which accepts only the names
  `KP_PIPELINES` registers as projections (ruled 2026-12-09, #517), refuses to run on such a registration
  too; the other roles do not read them and start.」）。建議值是
  規格表上的數字，暫定（§7.4、§11）。登記多一個不認得的欄位，例如把 `removal_wait_s` 拼錯，`api`
  一樣拒絕啟動（程式）。拒絕時 stderr 指出哪一筆（key 是憑證的 digest）、哪個欄位與原因，例如
  `KP_PIPELINES is not valid at <digest>.removal_wait (Extra inputs are not permitted)`（程式）。
  這一行出現在平台的 `api`、`set-profile` 或 `check-config` 的 stderr，由平台團隊看到。
  canonical processing 的 `stages`、`start_deadline_s`、`update_interval_s` 不適用於
  projection（§7.4）。
- **`max_failed_reports` 可以不寫**，不寫就是 8，summary 的 `registration` 顯示生效的值。改值只影響之後的 `take`：平台在每次 `take` 時用當時登記的值比，調低時，下一次交付就可能是最後一次；調高不會放過已經標記的那一次交付，也不會讓已經停止的紀錄再交（#507）。
- **名稱不能是 `canonical`。** `track` 是 `canonical` 的條目就是 canonical processing 的登記，沒有 `stages`、
  `start_deadline_s`、`update_interval_s` 時 `api` 拒絕啟動（§7.3 Registration）。**也不能是已經退役的名稱**：
  「A retired projection is not live again」，Knowledge Profile 指名它也拿不到任何東西（§7.4 Declarations），
  要求它的 request 一直 `processing`（§7.2）。名稱沒有格式規則。
- **名稱是紀錄的 key。** 平台為每個（projection、Document、Resource）保存一筆紀錄（§7.4 The record），以名稱
  區分 projection。換名稱等於一個新的 projection：新名稱的紀錄從「從沒持有」開始，由 `bulk` 補齊（下面第 6 點），
  平台不會為換名稱之前就刪除的文件對新名稱交出移除。所以新名稱從空的儲存開始（檢查表第 2 項），不沿用舊的儲存；
  舊名稱的儲存在平台把舊名稱退役之前銷毀（§7.4 Declarations「The team destroys the projection's store before
  the retirement; nothing checks that (F4).」）。退役之前，舊名稱持有的文件的刪除一直等它（〈平台的 restore 與退役〉）。
- **第一次登記由平台團隊寫**（今天的分工）。平台團隊產生你的憑證，以它的 digest 為 key，把你的登記寫進
  `KP_PIPELINES`（`track` 是你交的名稱）、把你的身分字串寫進 `KP_AUTHZ_PEP_CREDENTIALS`；`pipeline_id` 與身分字串
  也由它定。你交名稱與三個值。`KP_PIPELINES` 的一個條目長這樣（key 是憑證的 SHA-256，不是憑證本身）：

```json
{
  "<憑證的 SHA-256>": {"pipeline_id": "<平台團隊寫>", "track": "<projection 的名稱>",
                      "wait_s": 1800, "removal_wait_s": 120, "write_window_s": 60}
}
```

- **之後怎麼改值。** 由你的團隊對平台的部署 repo 發 pull request，和 `KP_PIPELINES` 的其他部分一樣（§7.4「A team
  changes its values by a pull request to the platform's deployment repository, as for the rest of
  `KP_PIPELINES`」，這一句講改值；第一次登記照上一項）。憑證不進任何 repo。部署 repo 在哪裡，平台團隊會告訴你。
  `api` 啟動時讀這兩個設定，所以改動在 `api` 重新部署之後才生效
  （程式）。已經交出的交付保留原來的期限：新的 `wait_s`、`removal_wait_s` 從下一次 `take` 或 `working` 起算，
  新的 `write_window_s` 從下一次答 `write` 的 `confirm` 起算（程式）。`kp-admission check-config` 不連資料庫，
  用 `api` 啟動時同一套檢查驗 `KP_PIPELINES` 等五個 JSON 設定，登記寫錯時以 2 結束並印出 `api` 會印的那一行
  （程式）；由平台團隊安排在部署 repo 的 CI 裡、合併之前用要上線的 image 跑它。

**2. 怎麼選這些值。** 各用你自己量得到的數字；選錯時 Source 看到什麼。一份交付結束之後，紀錄在結束的時刻再加
一個重試間隔之後再交：寫入 30 秒起每次加倍、最多 1 小時，移除 30 秒起、最多 5 分鐘（§7.4 Reports）。

- **`wait_s`**：量從 `take` 到最後一次 `confirm` 最長多久，湊批的 window、排隊與接續前的等待都算（ADR-0018
  D3「The registered wait covers the batch window, or the team reports "still working"」與它 2026-12-09 的註記；範例的情形見
  〈歷史長度與同時進行的變更〉的「`wait_s` 與上限」）。太小：處理期間沒有送 `working` 的，交付在期限結束、算一次失敗
  （§7.4 Silence），Source 的列顯示 `PROGRESS_STALLED`，直到這筆紀錄下一個被接受的 `working` 或回報（§7.2）；
  到第 `max_failed_reports` 次交付都這樣結束時，平台停止交付，健康的文件也一樣（〈失敗的上限〉，#507）；
  紀錄過了重試間隔再交，可能交給另一個 worker，兩個 worker 可能算同一份文件，只有一個能寫（§7.4 When the
  platform is down or a call is lost）。前一個持有者先 `confirm` 的話仍然能寫：它的 token 在 `seq` 與
  generation 不變時仍然有效（§7.4 Offers）。有送 `working` 的不會這樣過期，但 `wait_s` 仍然太小：處理期間出了新版時，
  交付在 keep end 結束（本項最後）。太大：一份交付遺失（worker 當掉、`take` 的答案遺失）時，要等
  `wait_s` 再加一個重試間隔才再交；這段時間那一列是 `waiting`，不顯示 stall；每次都沉默的文件，最快也要
  `max_failed_reports` × `wait_s` 再加重試間隔才停止（〈失敗的上限〉，#507）。跑在 Temporal 上的 owner，worker 當掉時先由
  Temporal 重試那個 activity，平台的再交是後備（B4，〈一段話說完〉）；要等多久、哪一個先發生，見下一項。處理本來就長的：`wait_s` 要涵蓋排隊加最長的
  一輪，因為 keep end 是第一次保留的時刻加上 `wait_s`，`working` 延不過它（〈處理期間出了新版：保留的交付〉）；`wait_s` 比這短、靠 `working` 撐著的，新版一來，手上的工作在 keep end 就結束。`working` 仍然用來
  顯示進度、讓交付不過期：沒有保留時總延長沒有上限，一份交付超過 24 小時平台告警（§7.4 Still working）。
- **worker 停掉之後，恢復要等多久：看它怎麼停，由 `beat`、`retry_after`、`step` 與 pod 的寬限時間決定，和 `wait_s` 無關。**
  Temporal 重試被停掉的那個 activity，從頭做一次；平台的再交是後備（B4）。端到端流程把範例 owner 的 worker 行程停掉、
  由另一個行程接手（[`docs/validation/510`](../validation/510/README.md) 的情境 19 到 35）。量到的（2026-12-16，本機，登記 `wait_s` 120、
  `write_window_s` 75；驅動程式給 `beat` 10 秒、`retry_after` 85 秒（75 加 10）、`step` 300 秒；停的時候那個 activity 從它的第一個
  呼叫起跑了逐篇的 0.01 到 0.03 秒、湊批的約 1.2 秒（1.23 到 1.26），範例的替身重做一次 0.01 到 0.11 秒（attempt 2 的第一個呼叫到
  `done` 的回答）；[`docs/validation/510/DESIGN.md`](../validation/510/DESIGN.md) §11.12）：

  | 停法 | Temporal 何時重試 | 決定它的 | 範例的預設值（推論） | 本機量到的 |
  |---|---|---|---|---|
  | 行程被砍：OOM、`SIGKILL`、節點消失；`SIGTERM` 沒有接、行程又不是容器的 PID 1（它直接結束，結束碼 −15） | Temporal 收到的最後一次 heartbeat 之後 `beat`，再等 `retry_after` | `beat`、`retry_after` | 停掉之後 82 到 130 秒：送到 Temporal 的 heartbeat 每 0.8 個 `beat`（48 秒）一次，最後一次最多早停掉 48 秒 | activity 開始後 95.00 到 95.01 秒（最後一次 heartbeat 是開始時那一次；`SIGKILL` 與沒接的 `SIGTERM` 相同） |
  | 同上，activity 沒有 heartbeat | activity 開始後 `step`，再等 Temporal 的重試間隔 | `step` | `step`（300 秒、1800 秒）加 `retry_after` | #630 之前的範例（Temporal 的重試間隔 1 秒）：開始後 `step` 加 1.01 秒（`step` 95、95、170、125 秒） |
  | `SIGTERM` 接到 `Worker.shutdown()`（下面的 `serve`），activity 停在 `await` 上 | `SIGTERM` 之後 `retry_after`，有沒有 heartbeat 都一樣 | `retry_after` | 70 秒 | 85.00 到 85.01 秒；行程 0.03 到 0.07 秒後自己結束 |
  | 同上，thread 裡的工作停不下來 | 同上 | `retry_after`；舊的行程留到 pod 的寬限時間結束、被 `SIGKILL` | 70 秒；舊的 pod 最多多留一個寬限時間（預設 30 秒） | 85.00 到 85.01 秒；行程不會自己結束，驅動程式 10 秒後送 `SIGKILL` |
  | 行程活著，Temporal 卻收不到它的 heartbeat（連不到 Temporal、event loop 被擋住） | 同第一列。event loop 被擋住時，worker 自己在 heartbeat timeout 之後約 5 秒 cancel 那一步（T5，推論）；連不到 Temporal 卻連得到平台與儲存時，舊的那一次可能繼續做，在 Temporal 放棄它之後還 `confirm`（〈寫入的期限〉擋不住的那一種） | `beat`、`retry_after` | 同第一列 | 開始後 95.01 秒；舊的寫入在 30.0 秒、它自己的 window 裡落地，重試在那之後、window 也結束之後才 `confirm`，得到新的 window |
  | 容器裡的 PID 1 沒有接 `SIGTERM` | 推論，**沒有量**：寬限時間結束被 `SIGKILL` 之後，同第一列 | pod 的寬限時間、`beat`、`retry_after` | 30 秒後被砍，再 82 到 130 秒 | 沒有量 |

  表裡的「再等 `retry_after`」與下面的「用掉三次嘗試的一次」只對寫入、生成與移除成立（經 `_step` 排的那一步）：`take` 用
  Temporal 預設的重試（第一次等 1 秒、之後每次加倍、次數不限），`give_up` 試三次、用預設的間隔。

  最後一列的推論：`pid_namespaces(7)`「Only signals for which the "init" process has established a signal handler can be
  sent to the "init" process by other members of the PID namespace.」講的是同一個 namespace 裡送的；容器的 runtime 在上層的
  namespace，從那裡送的也一樣，只有「SIGKILL or SIGSTOP are treated exceptionally: these signals are forcibly delivered
  when sent from an ancestor PID namespace.」Kubernetes 停 pod 時「The kubelet triggers the container runtime to send a
  TERM signal to process 1 inside each container.」，寬限時間（預設 30 秒）之後送 `SIGKILL`
  （[Pod termination](https://kubernetes.io/docs/concepts/workloads/pods/pod-termination/)）。所以沒有接 `SIGTERM` 的 PID 1
  收不到它，照常做到寬限時間結束、heartbeat 也照常送，之後才被砍：寬限時間裡做得完的 activity 會做完，做不完的再等第一列那麼久
  （設計筆記 §11.2 T12）。image 用 shell 形式的 `CMD` 時，PID 1 是 shell，worker 也收不到 `SIGTERM`（推論）。本機的子行程不是
  PID 1，量不到。

  重試等的那段時間裡 `wait_s`（`confirm` 之後是 write window）先到的話，交付結束、算一次沒有成功的交付，Source 的那一列顯示
  `PROGRESS_STALLED`，到重試的回報被接受才清掉；重試拿的是原來的 token，window 已經結束、`seq` 與 generation 不變時，它的
  `confirm` 得到新的 window（§7.4 Offers、Confirmations、Reports）。量到的（驅動程式的值）：停在 `confirm` 答 `write` 之後的
  （window 75 秒比重試早）那一列從 window 結束起顯示 stall，平台多算一次到期的交付；其他的重試都在 `wait_s` 之前，沒有 stall；
  有 heartbeat 的，每份文件只被 `take` 一次。沒有 heartbeat、被砍的那一組要等 `step`：湊批的 25、26（`per_resource.py`），
  平台的再交比重試早，`per_resource.py` 拿了（每份 `take` 兩次），但同一個 Resource 的變更一次一個，它排在停掉的那一輪後面
  （範例程式），恢復沒有變快，那份寫入多用掉一次交付（〈失敗的上限〉數的是交付）；逐篇的 23、24 在這次的值下（`step` 95 秒）
  重試比再交早，每份 `take` 一次。再交先到時 `per_document.py` 不拿它：這一輪結束前它不做完整的 `take`（範例程式）；#625 在
  2026-12-15 以 `wait_s` 60 量過一次，情境 19 的再交在砍掉後約 90 秒就可以拿，到 96 秒的重試之前沒有第二次 `take`（設計筆記
  §10.13）。

  範例的預設值下順序不一樣（推論，沒有量）。停在 `confirm` 之後的，window 一定先結束（照規則 `retry_after` 比 window 長），
  所以一定有一次 stall 與一次沒有成功的交付。預設值（window 60、`beat` 60、`retry_after` 70）下，平台的再交（window 結束後
  30 秒，停在 `confirm` 之後的就是停掉之後約 90 秒）可能比重試（停掉之後 82 到 130 秒）早，那時 `per_resource.py` 拿它，每份文件被 `take` 兩次，和 25、26 一樣。
  上面「每份一次 `take`」是驅動程式的值下量到的。真的 owner 還要加上重做那個 activity 的時間。沒有量的：部署的實例；容器裡的 PID 1；worker 被網路隔開、連不到
  Temporal 卻連得到平台與儲存（舊的那一次多久停下來沒有確立，〈寫入的期限〉）；範例的預設值 `beat` 60、`retry_after` 70
  （表裡那一欄是從量到的關係推的）。

  兩件事是本文的建議，不是規格的要求，理由是上表的差距（幾十秒對一個 `step`）與每一次重新部署都送 `SIGTERM`：

  - **長的 activity 送 heartbeat。** 範例逾時是 `step` 的 activity 都加了 `@beating`（`failures.py`），heartbeat timeout 是
    workflow 的輸入 `beat`（預設 60 秒）。heartbeat 只證明行程與 event loop 活著，不帶 details；會擋住 event loop 的工作放在
    thread 裡（`run_in_thread`），否則 heartbeat 跟著停，還活著的 activity 被重試；卡在 thread 裡不動的工作仍由 `step` 結束。
  - **worker 的進入點把 `SIGTERM` 接到 `Worker.shutdown()`。** `temporalio` 不裝 signal handler。範例的進入點是
    [`examples/worker.py`](../../examples/worker.py)：

```python
async def serve(worker: Worker) -> None:
    """Runs `worker` until the process gets SIGTERM or SIGINT, then shuts it down."""
    loop, stop = asyncio.get_running_loop(), asyncio.Event()
    for sig in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(sig, stop.set)
    try:
        async with worker:  # leaving it shuts the worker down
            await stop.wait()
    finally:
        for sig in (signal.SIGTERM, signal.SIGINT):
            loop.remove_signal_handler(sig)
```

  呼叫它的地方：在你的 `async def main()` 裡連上 Temporal、建好 `Worker` 之後 `await serve(worker)`，行程以 `asyncio.run(main())`
  開始（端到端流程的 owner `tools/e2e/owner.py` 就是這樣）。關閉時被 cancel 的 activity，worker 回報成一次可以重試的失敗（type
  `WorkerShutdown`），Temporal 照 retry policy 等 `retry_after` 重試，不等任何逾時（設計筆記 §11.2 T9）。**worker 每停一次，
  用掉那一步（寫入、生成或移除）三次嘗試的一次**：被砍、heartbeat 逾時與正常關閉都算。範例的 `maximum_attempts` 是 3，同一個 activity 連續遇到三次（例如生成要 20 分鐘、期間重新部署三次），
  `give_up` 回報 `STEP_FAILED`，平台照失敗的間隔再交。範例的進入點不設兩樣東西，這裡說明它們的作用：
  `Worker` 的 `graceful_shutdown_timeout`（SDK 的預設是 0，關閉一開始就 cancel）設成 G 秒，是「再給執行中的 activity G 秒做完，
  做不完才 cancel」，只對剩下不到 G 秒的 activity 有用，G 要小於 pod 的寬限時間。關閉之後呼叫 `os._exit` 是不等 thread 就結束
  行程：不呼叫時，Python 結束前等 thread 裡的工作做完，行程留到它做完或寬限時間結束（上表第四列）；這不影響恢復時間
  （失敗在 cancel 的當下就回報了），只影響舊的 pod 多久消失。
- **`removal_wait_s`**：移除也是先 `confirm` 再動儲存（§7.4 Confirmations「Before every write to its own store,
  a removal included」），讓文件查不到的工作（刪掉或標記）在 write window 裡做（下一項）。所以 `removal_wait_s` 量的是從 `take`
  到那份移除的 `confirm` 最長多久（排隊、和寫入一起湊批）。範例的移除排在同一個 Resource 正在跑的生成後面時，每
  `removal_poll` 秒（60）送一次 `working`、每次呼叫最多 `removal_poll` 秒，所以 `removal_poll` 加上一次呼叫要小於
`removal_wait_s`（〈歷史長度與同時進行的變更〉）。刪除的清理目標是從刪除被記下起 10 分鐘，之後
  Source 的 `delete` request 帶 `DELETION_STALLED`，平台告警（§5.5、§8）。太大：一份移除的交付在 `confirm`
  之前遺失時，要等 `removal_wait_s` 再加重試間隔（第一次 30 秒）才再交；例如 600 秒加 30 秒，單是這一段就超過
  10 分鐘（推算）。太小：還沒 `confirm` 就逾期，算一次失敗、再交；前一個持有者先 `confirm` 的話仍然能做完移除
  並被接受。Source 看不到差別（`delete` request 的列只有 `waiting` 與 `removed`，§5.5），代價是重複的交付與
  連續失敗的告警：移除的 `failed` 不算次數、不會停止，所以連續第 5 次失敗的告警是移除唯一的失敗告警。
- **`write_window_s`**：量 `confirm` 之後對儲存的一次工作最長多久：一次寫入（頁、連結、搜尋索引，含 commit），
  也包括一次移除讓文件在每一份副本裡都查不到（刪掉或標記；之後的實體刪除不算，§7.4 The owner's obligations）；規則見〈寫入的期限〉。最多 300 秒。太小：做不完
  要放棄。回報 `failed` 時 window 還開著，Source 的列顯示 `failed` 與你的原因（§5.5），紀錄過了寫入的重試間隔再交；
  window 已經結束時，那個 `failed` 被 `ignored`，交付以逾期結束，列顯示 `PROGRESS_STALLED`（§7.4 Reports、
  Silence）。每次都寫不完的文件永遠不會被 serve，到 `max_failed_reports` 次交付時平台停止交付它（#507）。太大：window 開著時，那份文件的移除也不交給任何人（§7.4「a
  removal waits at most one window behind a write in progress」），所以一個刪除最多多等一個 window，算在 10 分鐘
  裡；`confirm` 之後的 worker 當掉時，紀錄要等 window 結束、再加一個重試間隔才再交（§7.4 Silence）。Temporal
  的重試間隔（範例的 `retry_after`）至少是 `write_window_s` 加 10 秒（〈寫入的期限〉），所以 window 登記得越長，
  每一次重試等得越久。
- **`max_failed_reports`**：多少次沒有成功的交付之後你寧可讓 Source 看到 `failed`，也不要再重跑。太小：一個暫時
  的失敗（下游短暫停機、變動頻繁的 Resource 的 `RUN_CHANGED`、worker 重啟）就讓 Source 看到 request `failed`，要
  你宣告 Reset 才會再交。太大：一份永遠失敗的文件重跑更多次，花費更多；第 7 次之後每次間隔 1 小時。沉默也算
  （#507）：交付逾期之後才送的 `failed` 被 `ignored`，那份交付已經以沉默結束、算一次，所以登記的 `wait_s` 要涵蓋
  排隊與處理的時間；`working` 讓交付在處理期間不過期，但出了新版時延不過 keep end；處理時間總是超過 `wait_s`、又不送 `working` 的 projection，健康
  的文件也會在第 `max_failed_reports` 次交付之後停止（§7.4 Reports）。

**3. 會拿到的：一個服務憑證，登記在兩個設定。** 同一個憑證放在兩處（§7.4 Identity and registration），
`HandoffClient` 兩組路由都用它：

| 設定 | 內容 | 開的路由 | 少了它 |
|---|---|---|---|
| `KP_PIPELINES` | JSON 物件：憑證的 SHA-256 → 你的登記（上面的例子） | `/handoff/v1/` | `401 UNAUTHENTICATED` |
| `KP_AUTHZ_PEP_CREDENTIALS` | JSON 物件：憑證的 SHA-256 → 你的身分字串 | `/read/v1/`，也開 `/authz/v1/`（[authz API 文件](../api/authz-api.md#2-誰呼叫用什麼憑證) §2） | `api` 不啟動 |

- 少了 `KP_PIPELINES`：`take` 與其他 `/handoff/v1/` 的呼叫是 `401`，讀內容正常。少了 `KP_AUTHZ_PEP_CREDENTIALS`：
  `api` 拒絕啟動，平台部署時就被擋下（§7.4）。
  canonical processing 的憑證打 `/handoff/v1/` 是 `403 PERMISSION_DENIED`（§7.4）。
- SDK 不重送 `401`，直接丟 `PlatformError`，`status` 401、`reason` `UNAUTHENTICATED`。
- 憑證由平台團隊產生、交給你，放進你自己的 secret 管理；平台的設定只放它的 digest，`api` 只比對 digest。digest
  是 64 個小寫十六進位字元，key 不是這個格式時 `api` 拒絕啟動（§7.3 Registration）；登記在 `KP_PIPELINES` 卻不在
  `KP_AUTHZ_PEP_CREDENTIALS` 時也是（§7.4，#587）。這兩種錯在平台部署時就被擋下。擋不下的：只登記在
  `KP_AUTHZ_PEP_CREDENTIALS`（那是查詢端的登記，`/handoff/v1/` 全是 `401`），以及格式正確、算錯的 digest（例如
  算進了換行），用那個憑證的每個呼叫都是 `401`。兩種都在檢查表第 1 項看得到。
  `KP_AUTHZ_PEP_CREDENTIALS` 這個名稱暫定。
- **查詢端。** `KP_AUTHZ_PEP_CREDENTIALS` 的登記也開授權指南的 `check` 與 `list_resources`（`/authz/v1/`；SDK 的
  `ProjectionClient.readable`）。今天同一個憑證兩邊都能用；查詢端怎麼取得憑證，本文不規定，見 [authz API 文件](../api/authz-api.md#2-誰呼叫用什麼憑證) §2。

**4. endpoint。** 兩組路由，路徑帶版本 `v1`：

| 路由組 | 路由 |
|---|---|
| `/handoff/v1/` | `POST /handoff/v1/offers`（`take`）、`POST /handoff/v1/progress`（`working`）、`POST /handoff/v1/confirmations`（`confirm`）、`POST /handoff/v1/reports`（`report`）、`POST /handoff/v1/resets`、`POST /handoff/v1/redos`、`GET /handoff/v1/summary`（§7.4） |
| `/read/v1/` | `GET /read/v1/documents/{document_uid}`（`document_fields()`）、`GET /read/v1/documents/{document_uid}/revisions/{canonical_revision_id}`（`content()`）、`GET /read/v1/documents/{document_uid}/revisions/{canonical_revision_id}/artifacts/{reference}`（`artifact()`）（§5.9） |

owner 的 worker 和平台的 `api` 在同一個叢集裡，用叢集內的位址呼叫這兩組路由；ingress 不必為 `/handoff/`、
`/read/` 與 `/authz/` 開放；SIT 的 ingress 全開時，從叢集外也連得到它們，只靠各自的 credential 擋（規格 §13）。`api` 的 Service 叫 `<release>-api`（`<release>` 是平台部署時的
release 名稱），port 名稱 `http`，預設 8080（chart）；平台自己的 worker 和它在同一個 namespace，用
`http://<release>-api:8080` 呼叫它（chart），這個寫法只在那個 namespace 裡連得到，別的 namespace 不能照抄。路徑
前綴就是上表的 `/handoff/v1/` 與 `/read/v1/`，查詢端另有 `/authz/v1/`。實際的位址由平台團隊告訴你；問這兩件事：

1. 這個環境的 `api` 位址：release 名稱、它所在的 namespace，以及 port 有沒有改。
2. 你的 worker 所在的 namespace 能不能連到它：跨 namespace 的網路或 mesh 政策要不要為你開、由誰開。

這個位址就是 `HandoffClient(base_url, credential, projection)` 的 `base_url`；`projection` 填你的名稱。kp-sdk 0.y 只呼叫 v1
的路由（〈SDK 是什麼〉）。平台資料庫沒有回應，或平台宣告了資料庫的 restore、還沒套用時，`/handoff/v1/` 回
`503 UNAVAILABLE`（§7.4 Declarations；〈平台的 restore 與退役〉）。SDK 對 `503` 重送有限的次數（預設一共 5 次），
之後丟 `PlatformError`，`status` 503，你的 activity 看到它（程式）。

**5. 憑證與金鑰的更換。**

- **服務憑證**，今天的做法（pilot 之後由機器身分與 token 取代這一段：憑證由誰簽發、帶什麼、效期與撤銷；#322）：同一個 `pipeline_id` 可以
  有幾個 digest，「so a credential is rotated with an overlap」，而且每一個都要帶完全相同的登記，否則 `api` 不
  啟動（§7.3 Registration「they carry the same registration; the `api` refuses to start otherwise」）；
  `KP_AUTHZ_PEP_CREDENTIALS` 也是放兩筆就能重疊輪替（程式）。步驟：平台團隊在兩個設定各加上新憑證的
  digest，`api` 重新部署；部署完成之後（用新憑證做檢查表第 1 項）你才換用新憑證；平台團隊拿掉舊的 digest，
  再部署一次。進行中的工作不必先做完：交付 token 綁的是 projection，不是憑證，換了憑證之後舊的 token 照樣能用
  （程式）。從設定拿掉就是撤銷；憑證沒有到期（程式）。
- **交付 token 的簽章金鑰**：token 指每次 `take` 交出的那個（SDK 的 `Work` 帶著它，`confirm`、`working` 與回報
  送回去）。金鑰 v1 不輪替。外洩時平台換掉它，之前發出的每個 token 讓整個呼叫得到 `400 INVALID_ARGUMENT`。你
  丟掉那些工作，再 `take`；那些文件在原來交付的期限或 write window 過去、再加一個重試間隔之後再交給你（§7.4
  Offers；細節與範例的做法在〈平台的 restore 與退役〉的「token 的簽章金鑰」）。規格沒有寫平台會事先通知：你從
  `400` 知道。token 呼叫得到 `400` 的另外兩個原因：token 不是這個平台實例或不是這個 projection 交出的（§7.4
  Offers「A token whose signature fails, or of another projection, is `400` for the whole call」），或 body
  不合規格的形狀（§7.4 Identity and registration）。

**6. 上線前自己能驗的。** 用 `FakePlatform` 驗自己的 workflow（〈測試〉），接上真的實例再驗它驗不到的：

| `FakePlatform` 驗得到 | 只能在真的實例上驗 |
|---|---|
| 規格 §7.4 的紀錄、四個呼叫、Reset、Redo 與 summary；用登記值與你控制的時鐘算的時限，以及 `max_failed_reports` 的停止；內容、產物與 `document_fields()` 的讀取；`lose()` 造成的 `CONTENT_MISSING`；不是它發出的 token 得到 `400` | 憑證與登記（fake 沒有 `401` 與 `403`）；`api` 對登記的檢查（fake 的 `write_within` 沒有 300 的上限，`removal_wait` 預設等於 `wait`）；`503`；內容讀取的 `404` 與 `410`；Source 看到的列、stall 與結清；Knowledge Profile 變更與 Redo 的走訪（fake 的 `raising` 永遠是 0）；金鑰更換；HTTP 的重送；真的儲存的期限（〈`FakePlatform` 的行為與規格的差異〉） |

projection 什麼時候加進 Knowledge Profile：先登記並開始 `take`，再請平台把 projection 加進 Source 的 Knowledge
Profile（`kp-admission set-profile`）。`set-profile` 只接受 `KP_PIPELINES` 登記成 projection 的名稱（§7.4）：
清單裡有別的名稱時，它以 exit code 2 結束、在 stderr 列出那些名稱，Knowledge Profile 不變（程式）。登記了卻沒在
拉、之後從 `KP_PIPELINES` 拿掉登記，或在 `set-profile` 檢查名稱之前就寫進 Knowledge Profile 的 projection，
仍會讓要求它的每個 request 一直 `processing`，而且什麼都不顯示（§7.2，#332）；文件的 readiness 停在
`canonical_ready` 或 `partially_ready`（§7.1）。
Knowledge Profile 開始指名它之後，CronJob `kp-admission declare` 一份文件一個交易地走過 Source 的文件，為每份有
目前 Canonical Revision 的文件建立紀錄（§7.4 The record「A record is created at its first raise.」）；這些紀錄從沒
持有，寫入以 `bulk` 交出（新加入的 projection 的補齊）。所以第一批交付是 Source 現有的每份這種文件。加進一個
已經在用的 Source，那個 Source `ready` 與 `ready_stale` 的文件會一起變成 `partially_ready`，直到這個 projection
寫入它們（§7.1「When a Source adds a projection, its Documents that were `ready` or `ready_stale` become
`partially_ready` together, with a new `since`, until that projection writes each one.」）。所以平台團隊事先和那個
Source 的 owner 說好；readiness 會隨著 `bulk` 補齊一份一份回來；summary 的 `raising` 與 `owed.bulk` 都讀到 0 時補齊
結束。新 projection 回報 `skipped` 的文件，一直是 `partially_ready`（沒有別的 projection serve 它時是
`canonical_ready`）：Served 只由寫入的 `done` 設定（§7.4 The record「the revision of the last `done` of a
write」）。

第一次 `take` 之前的檢查：

| # | 檢查 | 為什麼 |
|---|---|---|
| 1 | 用你的憑證讀 summary（下面的 `curl`，或 `get_summary()`）：`200`，`registration` 等於你交的三個值，加上生效的 `max_failed_reports`（沒寫時是 8）；新的 projection 的 `owed` 與 `stopped` 都是 0 | summary 不改任何東西，回你登記的值（§7.4 Declarations）：同時驗證 `KP_PIPELINES` 的登記與 `api` 已經用新設定部署。`api` 在部署時就拒絕只登記在 `KP_PIPELINES` 的 projection（§7.4），所以這項通過時，`/read/v1/` 也對你的憑證開著。summary 不回 projection 的名稱：名稱到第 6 步 `set-profile` 接受它時才確認。`401`：沒登記或 digest 寫錯；`503`：平台資料庫沒有回應，或有還沒套用的 restore |
| 2 | 儲存是空的；已經有 handoff 之前的內容（包括換名稱之前的儲存）就先清空 | 紀錄從「從沒持有」開始，平台不會為那些文件交出移除，刪除也不等它們。這是平台今天的做法（reference projection 在它的切換時這樣做，規格 §13） |
| 3 | 量過第 2 點的數字：`wait_s` 涵蓋排隊加最長的一輪；送 `working` 的，送得比 `wait_s` 密；一次寫入與一次移除對儲存的工作都放得進 `write_window_s`；Temporal 的重試間隔（範例的 `retry_after`）至少是 `write_window_s` 加 10 秒（〈寫入的期限〉） | 第 2 點；〈寫入的期限〉 |
| 4 | 拉取的迴圈已經在跑，才請平台團隊把你加進 Knowledge Profile；平台團隊先和那個 Source 的 owner 說好 | 上一段；加進去之後有欠的工作而 15 分鐘沒有 `take`（只拿移除的也算），平台告警（§7.4 Silence） |
| 5 | 用 `FakePlatform` 跑過自己的 workflow；上表右欄的項目在真的實例上再驗 | 上表 |

第 1 項不寫 Python 的做法：從你的 worker 所在的 namespace 跑（例如一個一次性的 pod），這同時回答第 4 點的第二個
問題；做不到時，在 worker 裡用 `get_summary()`。`BASE_URL` 是第 4 點的位址，含 scheme 與 port，形如
`http://<主機>:<port>`；`CREDENTIAL` 是平台交給你的憑證原文，從你的 secret 管理放進這個環境變數，不要直接貼在
指令裡：

```sh
curl -sS -w '\n%{http_code}\n' -H "Authorization: Bearer $CREDENTIAL" "$BASE_URL/handoff/v1/summary"
```

最後一行是狀態碼。`200` 時，回應的 `registration` 是 `{"wait_s": …, "removal_wait_s": …, "write_window_s": …,
"max_failed_reports": …}`：前三個等於你交的值，最後一個是生效的值（沒寫時是 8）；新的 projection 的 `owed` 四個數
與 `stopped` 都是 0（§7.4 Declarations）。沒登記的憑證得到 `401`，回應是
`{"error": {"code": 401, "status": "UNAUTHENTICATED", …}}`（程式）。得到 `401` 時先確認 `CREDENTIAL` 不是空的：
空的 bearer token 不算任何憑證（§7.3 Registration「A request whose bearer token is empty presents no credential,
whatever is registered」）。

**7. SDK 的安裝。** 照〈SDK 是什麼〉：在 repo 根目錄 `uv build --wheel sdk`，再 `pip install
sdk/dist/kp_sdk-*.whl`。今天只能從這個 repo 建；不用 checkout repo 就拿到 wheel 的管道還沒有。wheel 要
Python 3.12 以上（〈SDK 是什麼〉），`examples/` 的範例 owner 也是；更新已經裝過的 wheel 要加 `--force-reinstall`。
