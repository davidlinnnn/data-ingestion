# Knowledge Platform 授權指南：架構、情境流程與 authz API

**狀態：** 2026-11-14 起是 authz API 的現行契約，決策改變時更新本文。決策的經過與理由在[授權設計](knowledge-platform-authorization.md)，本文只寫現在的結果。實作票：[#204](https://github.com/davidlinnnn/data-ingestion/issues/204)（平台 API 補強）、[#114](https://github.com/davidlinnnn/data-ingestion/issues/114)（Resource 登記）、[#205](https://github.com/davidlinnnn/data-ingestion/issues/205)（改綁）、[#127](https://github.com/davidlinnnn/data-ingestion/issues/127)（讀取端 SDK）、[#86](https://github.com/davidlinnnn/data-ingestion/issues/86)（GAM）、[#115](https://github.com/davidlinnnn/data-ingestion/issues/115)（平台內建授權）。

本文說明三件事：平台怎麼決定「誰能放文件、誰能讀文件」；交文件、問答、看 Wiki 頁面時，各方各自要做什麼；authz API 的規格。

| 你是 | 先讀 |
|---|---|
| 主管 | §1、§2 |
| Source 的開發者（把文件交給平台的系統，例如 KM） | §2、§3.1、§3.2、§4.7 |
| 讀取端的開發與維運（Retrieval、LLM-Wiki、MCP） | §2、§3.3 到 §3.7、§4、§5、§6 |
| 平台維運 | §6、§7 |

本文用到的名詞（完整定義在 `CONTEXT.md`）：

| 名詞 | 意思 |
|---|---|
| Source | 把文件交給平台的系統，例如 KM（知識管理系統）。每個 Source 有自己的憑證 |
| Resource | 權限的單位。每份文件屬於一個 Resource，例如 KM 的一個 space |
| 讀取端 | 把內容給使用者的服務：Retrieval、LLM-Wiki、MCP。它負責照判定結果給或不給 |
| agent 應用 | 代替使用者向讀取端發出請求的程式。在授權介面裡它的型別是 `client` |
| authz API | 讀取端經 HTTP 取得授權判定的 API |
| 授權來源（provider） | authz API 後面實際算出答案的地方，可以更換 |
| GAM | 公司集中管理授權的服務 |
| tSSO | 公司的單一登入。使用者的身分來自它發的 token |
| admission | 平台收文件的入口。交文件分三步：宣告（列出要交的文件）、上傳檔案、finalize（確認交付） |
| Canonical | 文件經平台處理後的標準內容。讀取端用它建立索引與頁面 |
| 交接（handoff） | 平台把讀取端該有的文件交給它：讀取端向平台拿文件（寫入一個版本，或移除），寫進自己的儲存之前先問平台這次還能不能寫，寫完回報。平台為每個讀取端記下每份文件該有什麼、已確認什麼，讀取端不保存讀取位置（admission 規格 §7.4） |
| pilot | 第一個試行的部署。授權全部放行，不能當成正式環境 |

## 1. 摘要

**平台的授權只回答三個問題。**

| 動作 | 問題 | 誰是主體 | 誰來問 |
|---|---|---|---|
| `place` | 這個 Source 能不能把文件放進這個 Resource？ | Source | admission，在宣告與 finalize 時 |
| `manage` | 這個 Source 能不能管理這個 Resource？ | Source | 平台的 Resource API |
| `read` | 這個使用者能不能讀這個 Resource 的內容？ | 使用者 | 讀取端，在每次查詢或開頁面時 |

**權限的單位是 Resource，不是單份文件。** 能讀一個 Resource 的人，就能讀裡面所有文件，以及由這些文件產生的內容（搜尋片段、Wiki 頁面）。第一版沒有單份文件的權限（[ADR-0008](../adr/0008-resource-level-authorization-relations.md)、[ADR-0007](../adr/0007-derived-product-readers-within-input-intersection.md)）。所以 Source 要把讀者相同的文件放在同一個 Resource，讀者比較少的文件另外登記一個 Resource（§3.2）。

跨 Source 的文件複本會是例外：讀複本的人還必須能讀原件所在的 Resource（ADR-0007）。這個功能還沒有設計，今天不會發生。

**Resource 用 Source 自己的 key 命名。** KM 的 space `hr-all` 在平台上就叫 `hr-all`，平台不另外產生 id（[ADR-0013](../adr/0013-resource-identified-by-source-key.md)）。

**判定集中在一處，執行分散在各讀取端。** 所有讀取端都問同一支 authz API，自己不保存權限。更換授權來源時，讀取端與 Source 都不用改。

**之後的方向（使用者 2026-12-03 裁決；由 [#76](https://github.com/davidlinnnn/data-ingestion/issues/76) 範圍 1 記錄並設計，還沒有實作）：** Canonical 內容的讀取路由（[admission 規格](knowledge-platform-admission-spec.md) §5.9）與 Retrieval、LLM-Wiki 的搜尋 API 前面，預計加一層共用的 serving gateway，在那一層驗證身分並授權讀取。

- 依 ID 讀一份文件的 Canonical 內容：serving gateway 可以完整決定。
- 搜尋：serving gateway 取得這個使用者可讀的 Resource 清單，交給讀取端；讀取端只在這份清單的範圍內搜尋、排名、計數。讀取端的這項義務不會消失，只是從自己問 authz API，變成照 serving gateway 給的清單過濾。
- 讀取端只接受來自 serving gateway 服務身分的清單。其他呼叫方給的清單不能當成授權依據；沒有清單的請求不給內容。
- serving gateway 建好之前，本文的做法不變：各讀取端自己驗證使用者、自己問 authz API，也不接受呼叫方傳入的 Resource 清單。authz API 的路由不因這個方向而改變。
- **pilot 現況（使用者 2026-12-08，#76）：** 沒有 serving gateway。Source 讀自己文件的 Canonical 內容與圖，走 `/v1/` 之下的路由（[admission 規格](knowledge-platform-admission-spec.md) §5.9，#472），這組路由自己是 PEP：credential 要帶 `read`，平台確認文件屬於這個 Source 之後，以這個 Source（不是使用者）為主體，對文件的 Resource 問 `read`，`deny` 回和文件不存在相同的 `404`，無法判定回 `503`。每次判定記一行 log（`decision_id`、結果、`deny` 的 `reason`），不計入判定次數的 metrics。只有 `read`、沒有 `submit` 的 credential 查單一文件的紀錄與狀態（`GET /v1/documents/{document_id}` 與 `/status`，規格 §5.6，#492）時，也照這樣問一次；有 `submit` 的 credential 查這兩條不問。Source 以外的應用拿它要讀的那個 Source 的 credential。授權模型（`authz.zed`）沒有給 Source `read`，讀者只有使用者與 client，所以照模型判定的授權來源會拒絕這個判定。**授權那一版取代全放行時，判定的主體改成呼叫的應用所代表的使用者**：對文件的 Resource 問這個使用者能不能 `read`（使用者 2026-12-08 裁決，#76）。Source 的 credential 仍決定查得到哪些文件，所以經由這組路由的讀取不會跨 Source；授權模型不改。沒有帶使用者身分的讀取，那時拿不到內容。留給授權那一版決定的：應用怎麼帶使用者的身分、平台怎麼驗證它（參考 §5 第 1 點：不接受呼叫方自稱的使用者 id；資料安全設計 F6：token 限定 audience、不轉送）、應用算不算委派規則裡的 `actor`（授權設計 E1），以及沒有使用者的讀取回什麼。在那之前主體是 Source。
- 留給 #76 的：serving gateway 從哪裡取得判定與文件所屬的 Resource、清單怎麼傳與大小上限、要不要把驗證過的使用者往下傳、讀取端自己記錄所屬 Resource 的單一項目（Wiki 頁、命中的段落）怎麼處理、怎麼確保讀取端不能被繞過 serving gateway 直接呼叫、判定由誰記錄、拿不到判定時回什麼。

**pilot 現況：全部放行。** pilot 不做存取控制，後果是每個通過身分驗證的使用者都讀得到這套部署裡的所有文件。這是 2026-11-13 接受的後果。部署設定不是 `pilot` 時，全放行會拒絕啟動；這個防護只和設定一樣可靠。

**移除不是立即的。** 文件被刪除、撤回或改綁之後，內容在清理時限內從各讀取端變成查不到，目標是 10 分鐘；讀取端可以先標記、30 天內（暫定）再從線上儲存實體刪除，不含備份（[規格](knowledge-platform-admission-spec.md#74-projection-reports) §7.4 The owner's obligations）。讀取端在查詢當下不向平台確認文件現況（[ADR-0014](../adr/0014-removal-by-projection-cleanup.md)）。

**正式環境之前要換成真正的授權來源。** 預定的路線是公司的 GAM，目前在等 GAM 的 API 資訊（#86）。全部的選項見 §2.4。

各項目做到哪裡，見 §7。

## 2. 系統架構

### 2.1 系統圖

粗線是今天已經在 `dev` 上的部分。實線是已經開票、還沒實作的部分。虛線是還沒實作的授權來源，其中 (2) 只是方向。一套部署只選一種授權來源。

```mermaid
flowchart LR
  S["Source 的系統<br/>（例：KM）"]
  U["使用者與<br/>agent 應用"]
  AUTH["身分驗證元件<br/>（驗 tSSO token）"]
  subgraph kp["Knowledge Platform"]
    direction TB
    subgraph api["平台 API"]
      ADM["Resource 登記<br/>Batch API 與 admission"]
      AZ["authz API<br/>授權判定"]
    end
    DB[("Admission DB（PostgreSQL）<br/>Resource 紀錄、文件綁定")]
    PROC["處理流程"]
    PEP["讀取端<br/>Retrieval、LLM-Wiki、MCP"]
  end
  subgraph prov["授權來源"]
    P3["(3) 平台內建授權<br/>（pilot 之後）"]
    GA["GAM 介面的 adapter"]
    P1["(1) 公司的 GAM<br/>正式環境的預定路線"]
    P2["(2) Source 自己的<br/>GAM 相容端點（方向）"]
    P0["pilot：全部放行<br/>沒有權限資料"]
  end
  S -- "登記 Resource、交文件<br/>（Source 憑證）" --> ADM
  ADM -- "check(source, place)<br/>同一個 process" --> AZ
  ADM --> DB
  ADM --> PROC
  PEP == "交接：拿該有的文件、寫入前確認、回報<br/>讀 Canonical 內容" ==> ADM
  U -- "問答、看頁面<br/>（使用者的 tSSO token）" --> PEP
  PEP -- "驗證 token<br/>取得帳號 id" --> AUTH
  PEP -- "check、list_resources<br/>（HTTP，讀取端憑證）" --> AZ
  AZ ==> DB
  AZ -.-> P3
  AZ -.-> GA
  GA -.-> P1
  GA -.-> P2
  AZ ==> P0
```

圖上要注意四件事：

- **各部分做到哪裡，見 §7。** 讀取端和平台之間的交接（[規格 §7.4](knowledge-platform-admission-spec.md#74-projection-reports)）已實作。
- **Source 與使用者都不呼叫 authz API。** Source 只呼叫平台 API 登記 Resource、交文件和讀自己文件的內容（§1）；使用者只接觸讀取端。authz API 不對外開放（§6.1），只接受登錄過的讀取端。
- **讀取端不知道後面接的是哪一種授權來源。** request 與 response 的格式不因授權來源而變。
- **走 GAM 路線時，誰能讀由 Source 自己在 GAM 設定，不經過平台。** 圖上沒有畫這條線；流程見 §3.2。

### 2.2 元件與職責

| 元件 | 職責 | 在授權裡的角色 |
|---|---|---|
| Source 的系統 | 登記 Resource、交文件。走 GAM 路線時，在 GAM 設定誰能讀 | 不呼叫 authz API |
| Resource 登記 | 記下每個 Source 登記過哪些 key | 「Resource 存不存在、是誰登記的」的來源 |
| admission | 宣告與 finalize 時檢查 Source 能不能放進該 Resource | 執行點，在同一個 process 內呼叫授權介面 |
| authz API | 回答 `check` 與 `list_resources` | 讀取端取得判定的唯一入口。它是授權介面的 HTTP 包裝（§4.8） |
| 授權來源 | 算出答案 | 在授權介面後面，可以更換 |
| 讀取端 | 驗證使用者身分，問 authz API，照結果給或不給內容 | 執行點，經 HTTP 呼叫 |
| 身分驗證元件 | 驗證 tSSO token，解出使用者的帳號 id | 授權的主體從這裡來 |
| Admission DB | Resource 紀錄、文件屬於哪個 Resource | authz API 的依賴 |

### 2.3 誰呼叫誰

| 呼叫方 | 呼叫什麼 | 用什麼憑證 | 目的 |
|---|---|---|---|
| Source | `PUT`、`GET`、`DELETE /v1/resources/{key}` | Source 憑證 | 登記、查詢、刪除自己的 Resource |
| Source | `/v1/batches` 的宣告、上傳、finalize | Source 憑證 | 交文件 |
| admission | process 內的授權介面 | 不需要 | 放置檢查 |
| 讀取端 | `POST /authz/v1/check`、`POST /authz/v1/list_resources` | 讀取端憑證 | 讀取判定 |
| 使用者、agent 應用 | 讀取端自己的 API | 使用者的 tSSO token | 問答、看頁面 |

### 2.4 授權來源的選項

本節的 Source 指擁有文件的應用系統，不是 agent 應用。

| 選項 | 權限資料放在哪裡 | 誰設定「誰能讀」 | 平台怎麼判定 `read` | 適合誰 | 狀態 |
|---|---|---|---|---|---|
| pilot：全部放行 | 沒有權限資料。PostgreSQL 只記登記過哪些 Resource | 沒有人 | Resource 有登記就放行 | 只限 pilot | 已完成（#113） |
| (1) 公司的 GAM | GAM | Source 自己，用它自己的 key | 問 GAM：這個使用者對這個 Source 的這個物件有沒有讀取權限 | 已經用 GAM 管權限的系統，例如 KM | 正式環境的預定路線。等 GAM 的 API 資訊（#86） |
| (2) Source 自己的 GAM 相容端點 | Source 自己的權限表 | Source 自己 | 和 (1) 用同一個 adapter，位址指到 Source 的端點 | 覺得接 GAM 太重的小型系統 | 方向，未採用（2026-11-14） |
| (3) 平台內建授權 | 平台（SpiceDB，開源的授權引擎） | Source 呼叫平台 API 設定 | 平台自己判定 | 不接 GAM、也不想自己維護端點的系統 | 已開票（#115），pilot 之後 |

`place` 與 `manage` 在 (1) 與 (2) 都不問外部：平台看自己的 Resource 紀錄，登記這個 key 的 Source 才有權限。所以交文件的流程不依賴 GAM 的可用性。

選項 (3) 就是 `CONTEXT.md` 與早期文件所稱的「GAM-compatible Authorization」：平台內建、語意和 GAM 一致的機制。它和選項 (2) 的「GAM 相容端點」是兩件事。

**選項 (2) 只記為方向，沒有採用。** 授權設計的 Q8（2026-10-26）決定不開放「由 Source 自己的端點做判定」，理由是平台要為揭露負責，卻算不出衍生內容的讀者、解釋不了判定、也保證不了撤權的時限。這個決定沒有改變。2026-11-14 提出的是它較窄的一種做法：端點和 GAM 的介面相同，平台沿用 GAM 的 adapter。授權設計的編號和本文不同：它的 mode (2) 是平台內建，mode (3) 才是 Source 自己的端點。

要採用選項 (2)，至少要滿足：

- **相容的範圍是平台會呼叫的讀取操作**：「這個使用者能不能讀這個物件」與「這個使用者能讀哪些物件」。Source 不需要實作 GAM 的寫入與 schema 管理。
- **介面細節要等 #86**：GAM 實際的 API 確認後，才寫得出相容的規格。
- **行為也要一樣，不只是格式**：出錯不能被當成拒絕；列表必須等於逐一檢查會放行的全部；使用者 id 用同一個帳號 id。啟用前由平台對這個端點跑一致性測試，通過才接。
- **端點只回答自己的 Resource**：它只決定這個 Source 登記的 Resource 由誰讀。
- **Q8 的三個理由要有解法**：衍生內容的讀者、判定的解釋、撤權的時限。
- **可用性由 Source 負責**：端點無法回應時，這套部署的文件讀不到。
- **一套部署只有這一個 Source 時才簡單**：和走 GAM 的 Source 共用一套部署時，`list_resources` 要跨來源合併結果，這部分還沒有設計。
- **先確認自行維護的權限表符合組織對授權機制的要求。**

## 3. 情境流程

以下情境用同一組例子：

- Source 是 KM，在平台登錄的 id 是 `km`。
- KM 有一個 space，它自己的 key 是 `hr-all`。
- 使用者 Alice，帳號 id 是 `alice`。
- agent 應用在平台登錄的 id 是 `research-agent`。

每個情境先畫流程，再列出各方要做的事。Retrieval 與 LLM-Wiki 的產品還沒實作，§3.3 與 §3.4 畫的是設計規定讀取端必須做到的事。

### 3.1 一次性的準備

| 誰 | 做什麼 | 備註 |
|---|---|---|
| 平台維運 | 登錄 Source（`km`）與它的憑證，交給 KM 的開發者 | 憑證的權限有三種：`submit`（交文件）、`manage_relations`（登記與刪除 Resource）與 `read`（讀自己文件的 Canonical 內容，#472，以及單一文件的紀錄與狀態，#492）。設定格式由 #78 定 |
| 平台維運 | 登錄每個讀取端的憑證與名稱，交給讀取端的維運 | 設定裡只放憑證的 SHA-256，不放憑證本身 |
| 平台維運 | 登錄 agent 應用（`research-agent`） | 供稽核紀錄使用 |
| 平台維運（GAM 路線） | 在 Source 的設定寫明：它在 GAM 用的物件型別，以及代表「讀」的權限名稱 | #86 確認 |
| KM 的開發者 | 保管 Source 憑證，在呼叫平台 API 時帶上 | |
| 讀取端的維運 | 保管讀取端憑證，設定 authz API 的位址 | |

### 3.2 交文件：KM 開一個新 space，把文件交給平台

```mermaid
sequenceDiagram
  autonumber
  participant K as KM（Source）
  participant G as GAM（GAM 路線才有）
  participant P as 平台 API
  participant Z as 授權判定（同一個 process）
  participant DB as Admission DB
  participant W as 處理流程
  opt GAM 路線：KM 原本就在做的事，不經過平台
    K->>G: 設定誰能讀 space hr-all
  end
  K->>P: PUT /v1/resources/hr-all（Source 憑證）
  P->>DB: 記下 km 登記了 hr-all，已經登記過就不變
  P-->>K: 第一次回 201，重複回 200
  K->>P: POST /v1/batches，文件的 resources 填 hr-all
  P->>Z: check（source km，place，km 的 hr-all）
  Z->>DB: 這個 Resource 有沒有登記
  Z-->>P: allow
  P-->>K: 201：batch_id 與要上傳的檔案清單
  K->>P: PUT 每個檔案
  K->>P: POST /v1/batches/{batch_id}/finalize
  P->>Z: 同一個 check 再做一次
  Z-->>P: allow
  P->>DB: 文件綁定到 km 的 hr-all，建立處理請求
  P-->>K: 202：每份文件的 request_id
  P->>W: 啟動處理
  W-->>P: Canonical 完成
  Note over P,W: 平台把文件交給 Retrieval 與 LLM-Wiki（交接），索引與頁面都帶著 Resource 的識別碼
```

| 步驟 | KM（Source）要做的 | 平台做的 |
|---|---|---|
| 設定讀者（GAM 路線） | 照原本的做法，在 GAM 設定誰能讀這個 space | 不參與。pilot 沒有這一步 |
| 登記 Resource | 呼叫 `PUT /v1/resources/hr-all`，憑證要有 `manage_relations`。可以重複呼叫，不用記自己登記過什麼 | 記下這個 key 屬於 `km`。重複登記不產生變更紀錄；帶不同的 `name` 時更新顯示名稱 |
| 宣告 | 憑證要有 `submit`。每份文件的 `resources` 填一個 key（`hr-all`），只能填一個。沒填時用 Source 登錄的預設 Resource | 把憑證的 Source 與 key 組成完整識別碼，做放置檢查。錯誤見下表 |
| 上傳 | 逐檔 `PUT` | 驗證大小與 SHA-256 |
| finalize | 呼叫 finalize，記下回傳的 `request_id` | 再做一次放置檢查，受理後啟動處理 |
| 查進度 | 用 `request_id` 或 `document_id` 查詢 | 回報處理狀態，以及各讀取端是否已經可以提供這份文件 |

和 Resource 有關的錯誤：

| 錯誤 | 原因 | Source 要做的 |
|---|---|---|
| `403` | 憑證沒有這個操作需要的權限 | 請平台維運確認憑證的權限 |
| `RESOURCE_NOT_FOUND` | key 沒有登記 | 先登記，再宣告 |
| `RESOURCE_REQUIRED` | 新文件沒填 `resources`，Source 也沒有預設 Resource | 填上 key |
| `BINDING_CONFLICT` | 既有的文件填了和現在不同的 key | 文件要換 Resource 時用改綁（#205），不是重新宣告。不換的話不用填，平台沿用原本的綁定 |
| `503 AUTHZ_UNAVAILABLE` | 授權判定無法完成 | 依 `Retry-After` 稍後重試整個 request |

要點：

- **Source 只碰得到自己的 key。** request 裡只寫 key，Source 由憑證決定。兩個 Source 可以有相同的 key，平台視為兩個不同的 Resource。
- **誰按下上傳不影響權限。** 交文件用的是 Source 憑證，不是使用者的身分。
- **同一個 Resource 裡的文件，讀者必須相同。** 平台以 Resource 為單位判定，分不出 space 裡個別頁面的權限。讀者比較少的頁面要放進另一個 Resource，也就是另一個 key，並在授權來源為它設定讀者。
- **key 不可以換一批讀者重用。** 平台上的文件一直綁在登記時的 key。Source 刪掉一個 space、之後用同一個 key 建新的 space，舊文件就會被新 space 的讀者讀到。刪除或改名 space 之前，先刪除或改綁平台上的文件，再刪除 Resource。
- 上傳本身的細節在[文件交付指南](knowledge-platform-file-upload.md)，規則在 [admission 規格](knowledge-platform-admission-spec.md) §5、§6。

### 3.3 RAG：使用者透過 agent 應用問問題（Retrieval）

```mermaid
sequenceDiagram
  autonumber
  actor U as 使用者 Alice
  participant A as agent 應用
  participant R as Retrieval（讀取端）
  participant I as 身分驗證元件
  participant Z as authz API
  participant X as Retrieval 的索引
  U->>A: 請假規定是什麼
  A->>R: 查詢，帶 Alice 的 tSSO token
  R->>I: 驗證 token
  I-->>R: 帳號 id 是 alice
  R->>Z: POST /authz/v1/list_resources<br/>subject 是 user alice，action 是 read<br/>actor 是 client research-agent
  Z-->>R: 200：Alice 能讀的 Resource 清單，有 next_cursor 就再問下一頁
  R->>X: 搜尋，只在這些 Resource 裡找
  X-->>R: 命中的段落
  R-->>A: 段落與出處
  A-->>U: 用這些段落產生的回答
  Note over R,X: 索引由平台交來的移除與寫入維持：刪除、撤回、改綁在清理時限內套用
```

| 步驟 | agent 應用要做的 | Retrieval（讀取端）要做的 | 平台做的 |
|---|---|---|---|
| 發出查詢 | 帶上使用者自己的 tSSO token，不要用一個共用帳號替所有人查 | | |
| 確認身分 | | 把 token 交給身分驗證元件，用解出的帳號 id 當主體。不接受呼叫方自己宣稱的使用者 id | |
| 取得可讀範圍 | | 呼叫 `list_resources`，帶上 `actor`，跟著 `next_cursor` 讀到最後一頁 | authz API 回傳這個使用者能讀的 Resource。pilot 回傳所有登記過的 Resource |
| 搜尋 | | 只在清單內的 Resource 裡搜尋。清單是空的就直接回「沒有結果」 | |
| 回傳 | 只用拿到的段落產生回答 | 回傳段落與出處。結果不跨使用者快取 | |
| 維持索引（背景工作） | | 向平台拿該有的文件，移除排在最前面；寫進自己的儲存之前先確認，寫完回報。文件被刪除或撤回就移除；改綁時，舊 Resource 之下移除，新 Resource 之下寫入。在清理時限內完成 | 交出移除與寫入，並依讀取端的回報判斷每個讀取端是否已經清理完成 |

要點：

- **authz API 回 `200` 以外的任何結果，Retrieval 都不給內容**，見 §3.5。
- **`actor` 目前只記錄，不影響結果。** 它讓稽核紀錄看得出這次查詢是經由哪個 agent 應用。
- **回答由 agent 應用產生時**，權限已經在取得段落的那一步把關：使用者讀不到的文件不會進入 LLM 的輸入。
- **查詢當下不向平台確認文件現況（2026-11-15 裁決，ADR-0014）。** 文件被刪除、撤回或改綁之後，在 Retrieval 清理完成之前還查得到。上限是清理時限，見 §3.6。
- **交接的規則在[規格 §7.4](knowledge-platform-admission-spec.md#74-projection-reports)（[ADR-0018](../adr/0018-platform-holds-handoff-state-thin-projection-side.md)，#412–#415 已實作）。** 本節、§3.4、§3.6 與 §5 寫的交接都是這個協定。清理的義務與清理時限不變。
- **判定不能重用。** 同一個使用者的快取結果，再次送出前也要重新判定。
- **MCP 的流程和本節相同。** 它是另一種入口，規則一樣。

### 3.4 LLM-Wiki：建頁面與讀頁面

```mermaid
sequenceDiagram
  autonumber
  participant P as 平台
  participant W as LLM-Wiki（讀取端）
  actor U as 使用者 Alice
  participant I as 身分驗證元件
  participant Z as authz API
  Note over P,W: 建頁面：背景工作，不問授權
  W->>P: 拿該有的文件
  P-->>W: km 的 hr-all 有文件新增或更新
  W->>W: 只用同一個 Resource 的文件產生頁面，頁面記下所屬的 Resource
  W->>P: 寫入前確認
  P-->>W: write
  W->>W: 寫入頁面
  W->>P: 回報 done
  Note over W,Z: 讀頁面：每次都問
  U->>W: 開啟頁面「請假規定」
  W->>I: 驗證 token
  I-->>W: 帳號 id 是 alice
  W->>Z: POST /authz/v1/check<br/>subject 是 user alice，action 是 read<br/>resource 是 km 的 hr-all
  alt outcome 是 allow
    Z-->>W: 200 allow
    W-->>U: 頁面內容
  else outcome 是 deny
    Z-->>W: 200 deny
    W-->>U: 404，和頁面不存在時相同
  else 無法判定
    Z-->>W: 503
    W-->>U: 錯誤訊息，不含內容
  end
  Note over P,W: 文件被刪除、撤回或改綁：背景清理，有時限
  W->>P: 拿該有的文件，移除排在最前面
  P-->>W: km 的 hr-all 有文件要移除
  W->>W: 重新產生用到這份文件的頁面
  W->>P: 寫入前確認
  P-->>W: write
  W->>W: 在清理時限內，換掉或移除這些頁面
  W->>P: 回報 done
```

| 階段 | LLM-Wiki 要做的 | 平台做的 |
|---|---|---|
| 建頁面 | 一個 Resource 的文件只用來產生這個 Resource 的頁面，不跨 Resource 合成。每個頁面記下它所屬 Resource 的識別碼，以及它用了哪些文件 | 交出文件與它所屬的 Resource（交接，規格 §7.4） |
| 讀單一頁面 | 驗證使用者身分，對頁面所屬的 Resource 呼叫 `check`，`allow` 才給內容 | 回傳判定 |
| 列出或搜尋頁面 | 做法和 §3.3 相同：先呼叫 `list_resources`，只列出清單內 Resource 的頁面 | 回傳可讀範圍 |
| 文件被刪除、撤回或改綁 | 平台交來移除後，在清理時限內重建或移除用到這份文件的頁面，寫入前先確認，寫完回報。清理完成前，頁面可以照常提供；讀頁面時不用逐一檢查來源文件 | 交出移除，並依讀取端的回報判斷每個讀取端是否已經清理完成 |

要點：

- **為什麼不跨 Resource 合成**：一個頁面如果用了兩個 Resource 的文件，只能讀其中一個的人就會透過頁面看到另一個的內容（ADR-0007）。需要跨讀者群的主題時，由 Source 建一個涵蓋目標讀者的 Resource。
- **不必立即下架頁面（2026-11-14 與 2026-11-15 裁決，ADR-0014）。** 文件被刪除、撤回或改綁之後，用到它的頁面由 LLM-Wiki 的流程在清理時限內變成查不到。時限的目標是 10 分鐘，還沒量測，由 #56 定案。這取代了 [consumption 設計](https://github.com/davidlinnnn/data-ingestion/blob/3c264f06c0ee40b0e96de4be2de38cdef91a8a2f/docs/design/knowledge-platform-canonical-consumption.md) B5 原本「查詢當下就隱藏頁面」的要求。
- **拒絕與不存在要長得一樣。** 回 `404`，不要讓使用者從回應分辨「沒有這一頁」和「你沒有權限」。
- **無法判定時，回應會透露頁面存在。** 頁面不存在回 `404`，頁面存在但無法判定回錯誤，兩者分得出來。這是接受的殘餘：要消除它，讀取端得對不存在的頁面也呼叫 authz API。
- **建頁面時不問授權**，因為頁面的讀者就是它所屬 Resource 的讀者，在讀取時才判定。

### 3.5 無法判定時

```mermaid
sequenceDiagram
  autonumber
  participant R as 讀取端
  participant Z as authz API
  participant D as Admission DB 或授權來源
  R->>Z: check 或 list_resources
  Z->>D: 查詢
  Note over Z,D: 失敗，或超過 500 ms
  Z-->>R: 503 UNAVAILABLE，帶 trace_id
  R->>Z: 重試一次
  Z-->>R: 503 UNAVAILABLE
  R->>R: 不給內容，回錯誤給呼叫方，記下 trace_id
```

| 情況 | authz API 的回應 | 讀取端要做的 | 使用者看到的 |
|---|---|---|---|
| 主體有權限 | `200`，`outcome` 是 `allow` | 給內容 | 內容 |
| 主體沒有權限 | `200`，`outcome` 是 `deny` | 不給 | 和「不存在」相同 |
| Resource 沒有登記 | `200`，`outcome` 是 `deny` | 不給 | 和「不存在」相同 |
| 授權來源或資料庫失敗、逾時 | `503` | 可以重試一次，仍失敗就不給。記下 `trace_id`；`503` 沒有 `decision_id` | 錯誤訊息，不含內容 |
| 連不上 authz API，例如部署替換中 | 沒有回應 | 和 `503` 相同 | 錯誤訊息，不含內容 |
| 讀取端憑證沒登錄 | `401` | 不給，這是設定問題，要告警 | 錯誤訊息，不含內容 |

規則只有一條，規範在 §5 第 6 點：**只有 `200` 而且 `outcome` 是 `allow` 才給內容**；列表則是只有 `200` 才使用清單。其他一律不給。

### 3.6 權限與文件變動之後

| 事件 | 誰做什麼 | 讀取端要做的 | 多久生效 |
|---|---|---|---|
| 使用者被移出 space（GAM 路線） | KM 在 GAM 移除，不用通知平台 | 不用做事 | GAM 的延遲上限過後，判定就會反映。數值待 #86 確認、#56 接受 |
| 文件被刪除或撤回 | Source 呼叫刪除（規格 §8）；撤回的做法由 #56 定 | 平台交來移除後，移除索引裡的內容，重建或移除用到它的頁面 | 清理時限以內。清理完成前，內容還查得到 |
| 文件改綁到另一個 Resource | Source 呼叫改綁（#205） | 平台交來舊 Resource 之下的移除與新 Resource 之下的寫入後，更新索引裡它所屬的 Resource，重建受影響的頁面 | 清理時限以內。清理完成前，舊 Resource 的讀者還看得到 |
| 刪除 Resource | Source 先刪除或搬走裡面的文件，再呼叫 `DELETE /v1/resources/{key}`。還有文件時回 `409` | 無 | 立即 |

pilot 沒有權限資料，所以第一列不適用。

**清理時限**的目標是 10 分鐘，還沒量測，由 #56 定案。平台依讀取端的回報，判斷每份文件是否已經在所有讀取端都查不到。被很多頁面引用的文件，重建頁面可能超過這個時間；超過時限時怎麼處理，由 #56 定。

**沒有立即生效的途徑（ADR-0014）。** v1 沒有查詢當下的封鎖檢查。所以：

- 處理資安事件時，刪除文件之後，內容最慢要等到清理時限才從各讀取端消失。
- 文件改綁到讀者比較少的 Resource 時，失去權限的人在清理完成之前還看得到。

之後真的需要更快的手段時，再加上封鎖檢查；讀取端 SDK 可以把它包起來。

### 3.7 換成 GAM 之後

讀取端與 Source 的流程都不變，只有 authz API 後面多一段。以 §3.4 的 `check` 為例：

```mermaid
sequenceDiagram
  autonumber
  participant R as 讀取端
  participant Z as authz API
  participant DB as Admission DB
  participant G as GAM
  R->>Z: POST /authz/v1/check（和 pilot 完全相同的 request）
  Z->>DB: km 的 hr-all 有沒有登記
  alt 沒有登記
    Z-->>R: 200 deny
  else 有登記
    Note over Z: 物件型別與讀取權限的名稱，來自 km 的 Source 設定
    Z->>G: alice 對 km 的物件 hr-all 有沒有讀取權限
    alt 有
      G-->>Z: 有權限
      Z-->>R: 200 allow
    else 沒有
      G-->>Z: 沒有權限
      Z-->>R: 200 deny
    else 只在特定條件下才有
      G-->>Z: 有條件的結果
      Z-->>R: 200 deny（平台無法評估條件）
    else 錯誤或逾時
      Z-->>R: 503 UNAVAILABLE
    end
  end
```

| 對象 | 換成 GAM 之後的差別 |
|---|---|
| Source | 沒有差別。讀者關係本來就由它寫在 GAM，平台不複製 |
| admission | 沒有差別。放置檢查看平台自己的 Resource 紀錄，不問 GAM |
| 讀取端 | 程式不用改。結果從「一律放行」變成依 GAM 的權限 |
| 時效 | 權限變更在 GAM 的延遲上限過後才保證反映，不再是下一次判定就反映 |
| 可用性 | 讀取多依賴一個服務：GAM 無法回應時，讀取端拿到 `503` |

## 4. API 規格

本節是 authz API 的契約，機器可讀的版本在服務的 `/openapi.json`。

### 4.1 通則

| 項目 | 規定 |
|---|---|
| 路徑 | `/authz/v1`，不對外開放（§6.1） |
| 驗證 | `Authorization: Bearer` 加讀取端憑證。沒帶或沒登錄回 `401`，在讀取 body 之前就判斷 |
| 格式 | `Content-Type: application/json`，欄位用 snake_case，時間用 RFC 3339 UTC |
| 追蹤 | request 可以帶 `traceparent`（W3C Trace Context），不強制。每個回應都帶 `X-Trace-Id` |
| 錯誤 | AIP-193 格式，見 §4.4 |
| 不認得的欄位 | 忽略。回應會原樣帶回主體、動作等欄位，可以用來確認欄位沒有拼錯 |
| 安全重試 | 兩個操作都不改變任何狀態，可以重複呼叫 |

### 4.2 `POST /authz/v1/check`

問一個主體能不能對一個 Resource 做一個動作。

Request：

| 欄位 | 必填 | 值 | 說明 |
|---|---|---|---|
| `subject.type` | 是 | `user`、`client`、`source` | 誰要做這個動作。讀取端替使用者查詢時用 `user` |
| `subject.id` | 是 | 字串 | `user`：身分驗證元件從 tSSO token 解出的帳號 id。`client`、`source`：平台登錄的 id |
| `actor` | 請求經由 agent 應用時必填 | `{"type": "client", "id": …}` | 代替使用者發出請求的 agent 應用。目前只記錄，不影響結果，id 由 agent 應用自己提供、沒有經過驗證。之後的委派規則會用到它，所以現在就要帶 |
| `action` | 是 | `read`、`place`、`manage` | 讀取端用 `read` |
| `resource.type` | 是 | `resource` | 固定值 |
| `resource.id` | 是 | 字串 | Resource 的完整識別碼，見 §4.6 |

Response `200`：

| 欄位 | 說明 | 讀取端怎麼用 |
|---|---|---|
| `outcome` | `allow` 或 `deny` | 唯一用來決定給不給的欄位：等於 `allow` 才給 |
| `decision_id` | 這次判定的編號，`dec_…` | 記進自己的紀錄，回報問題時引用 |
| `evaluated_at`、`valid_until` | 判定的時間與有效期限。目前兩者相等 | 相等代表不能重用，每次都要重新問 |
| `decided_by` | 做出判定的授權來源與版本 | 只記錄，不解析內容 |
| `subject`、`actor`、`action`、`resource` | 原樣帶回 request | 確認送出的欄位都被認得 |
| `actor_verified` | `actor` 的身分有沒有經過驗證。目前一律是 `false` | 只記錄 |
| `trace_id` | 和 `X-Trace-Id` 相同 | 寫進 log |
| `reason` | 只在 `deny` 時出現：`resource_not_found` 或 `no_relation` | 只給維運看，絕對不要回給使用者 |

不適用的欄位不會出現，不會是 `null`。

```http
POST /authz/v1/check
Authorization: Bearer <讀取端憑證>
Content-Type: application/json
traceparent: 00-4bf92f3577b34da6a3ce929d0e0e4736-00f067aa0ba902b7-01

{ "subject":  {"type": "user", "id": "alice"},
  "actor":    {"type": "client", "id": "research-agent"},
  "action":   "read",
  "resource": {"type": "resource", "id": "km/hr-all"} }
```

```http
HTTP/1.1 200 OK
X-Trace-Id: 4bf92f3577b34da6a3ce929d0e0e4736

{ "decision_id": "dec_7f3a…", "outcome": "allow",
  "evaluated_at": "2026-11-14T10:02:00.120Z",
  "valid_until":  "2026-11-14T10:02:00.120Z",
  "decided_by": "allow-all/model-1",
  "subject":  {"type": "user", "id": "alice"},
  "actor":    {"type": "client", "id": "research-agent"},
  "actor_verified": false,
  "action":   "read",
  "resource": {"type": "resource", "id": "km/hr-all"},
  "trace_id": "4bf92f3577b34da6a3ce929d0e0e4736" }
```

### 4.3 `POST /authz/v1/list_resources`

問一個主體能對哪些 Resource 做一個動作。搜尋與列表用它來限定範圍。

Request：`subject`、`actor`、`action` 和 `check` 相同，另有：

| 欄位 | 必填 | 說明 |
|---|---|---|
| `cursor` | 否 | 上一頁回應的 `next_cursor`。第一頁不帶 |

Response `200`：

| 欄位 | 說明 |
|---|---|
| `resource_ids` | 這一頁的 Resource 完整識別碼。一頁可以是空的。所有頁都是空的，代表一個都不能讀，這是正常結果 |
| `next_cursor` | 還有下一頁時才出現 |
| `decision_id`、`evaluated_at`、`valid_until`、`decided_by`、`subject`、`actor`、`actor_verified`、`action`、`trace_id` | 意義和 `check` 相同 |

回應沒有 `outcome`：清單本身就是答案。

分頁規則：

- **一頁可以少於上限，甚至是空的。** 只有回應裡沒有 `next_cursor` 才代表結束。
- **cursor 不透明。** 不要自己組，不要解析。它只在主體、動作、`actor` 都和上一次相同時有效，而且可能過期。
- **授權來源無法使用某個 cursor 時回 `400`**，呼叫方從第一頁重新開始。`400` 不分原因，所以帶著 cursor 的呼叫收到 `400` 時，先從第一頁重來一次，仍然是 `400` 才當成 request 有錯。
- **全放行不檢查 cursor**：任何字串它都接受。所以對 pilot 做測試，證明不了讀取端有遵守上面兩條。
- **所有頁合起來，就是 `check` 會放行的全部 Resource**，包含經由授權來源內部的群組或階層得到的權限。
- **各頁之間不保證是同一個時間點的結果。** 分頁期間新增或移除的權限，可能出現也可能不出現。

```http
POST /authz/v1/list_resources
Authorization: Bearer <讀取端憑證>
Content-Type: application/json

{ "subject": {"type": "user", "id": "alice"},
  "actor":   {"type": "client", "id": "research-agent"},
  "action":  "read" }
```

```http
HTTP/1.1 200 OK
X-Trace-Id: 7d3c1e0a9b2f4c5d8e6f7a1b2c3d4e5f

{ "resource_ids": ["km/hr-all", "km/eng-handbook"],
  "decision_id": "dec_81c0…",
  "evaluated_at": "2026-11-14T10:02:00.130Z",
  "valid_until":  "2026-11-14T10:02:00.130Z",
  "decided_by": "allow-all/model-1",
  "subject": {"type": "user", "id": "alice"},
  "actor":   {"type": "client", "id": "research-agent"},
  "actor_verified": false,
  "action":  "read",
  "trace_id": "7d3c1e0a9b2f4c5d8e6f7a1b2c3d4e5f" }
```

### 4.4 狀態碼與錯誤

| 狀態碼 | 意思 | 呼叫方要做的 |
|---|---|---|
| `200` | 有判定結果 | `check` 看 `outcome`；`list_resources` 使用清單 |
| `400 INVALID_ARGUMENT` | body 不是這個操作的 JSON、cursor 無法使用，或查詢參數含 U+0000 | 帶著 cursor 的呼叫先從第一頁重來一次；其他情況修正 request |
| `401 UNAUTHENTICATED` | 沒帶讀取端憑證，或憑證沒登錄 | 檢查設定 |
| `503 UNAVAILABLE` | 無法做出判定：授權來源或資料庫失敗、逾時 | 不給內容。可以重試一次 |

錯誤的格式：

```json
{
  "error": {
    "code": 503,
    "status": "UNAVAILABLE",
    "message": "No decision could be made.",
    "details": [
      { "@type": "type.googleapis.com/google.rpc.ErrorInfo",
        "reason": "UNAVAILABLE", "domain": "authz.knowledge-platform" }
    ]
  },
  "trace_id": "4bf92f3577b34da6a3ce929d0e0e4736"
}
```

`503` 的回應沒有 `decision_id`，因為沒有做出判定；讀取端記下 `trace_id`。

`404`、`405`、`500` 目前不是這個格式。呼叫方不需要分辨：`200` 以外一律當成沒有判定。

### 4.5 判定的語意

| 情況 | 結果 |
|---|---|
| Resource 有登記，主體有權限（pilot：任何主體） | `allow` |
| Resource 有登記，主體沒有權限 | `deny`，`reason` 是 `no_relation` |
| Resource 沒有登記 | `deny`，`reason` 是 `resource_not_found` |
| 授權來源回報「只在某個條件下才有權限」，而平台無法評估該條件 | `check` 是 `deny`；`list_resources` 不列入 |
| 查詢失敗，或超過 500 ms | 無法判定，`503` |

| 項目 | 數值或規則 |
|---|---|
| 判定的時間上限 | 500 ms，超過就是無法判定 |
| `list_resources` 每頁上限 | 1000 筆 |
| 判定的重用 | 不可重用（`valid_until` 等於 `evaluated_at`） |
| 時效，pilot 與平台內建 | 判定反映呼叫之前已經完成的所有權限變更 |
| 時效，GAM | 判定反映「延遲上限」之前完成的權限變更。上限待 #86 確認、#56 接受 |
| tenant | 一套部署就是一個 tenant，判定不看 tenant |

### 4.6 Resource 的識別碼

- Source 在自己的呼叫裡只寫 key（`hr-all`），因為 Source 由憑證決定。
- 其他地方用完整識別碼，它同時帶 Source 與 key：authz API 的 `resource.id`、`list_resources` 的結果、文件的綁定、讀取端索引裡的副本。
- 完整識別碼的編碼（#114）：Source 的 id 做百分比編碼（所以不含 `/`），接 `/`，再接原樣的 key。`km` 與 `hr-all` 得到 `km/hr-all`；key 本身可以含 `/`，從第一個 `/` 拆開就能拆回 Source 與 key。組成與拆解的函式是 [`kp_admission.resources`](../../src/kp_admission/resources.py) 的 `resource_id()` 與 `source_and_key()`，平台內的程式（#96、#205）用它們，不要自己拼字串。
- 完整識別碼不帶 tenant：一套部署就是一個 tenant（§4.5）。長度上限是 key 的 200 個字元，加上編碼後的 Source id 與一個 `/`。
- 寫入文件綁定的交易（#96 的 finalize、#205 的改綁）要先鎖住那筆 Resource 紀錄，找不到就是 `RESOURCE_NOT_FOUND`。刪除 Resource 時也鎖同一筆紀錄再檢查文件，所以兩者不會交錯：綁定不會留在已刪除的 Resource 上，`409 RESOURCE_NOT_EMPTY` 也不會漏掉並行的綁定。
- 讀取端一律把完整識別碼當成不透明字串：原樣保存、原樣比對，不要拆解。

### 4.7 Source 這一側的 API（#114）

這一節是 Resource 登記 API 的現行契約；[授權設計](knowledge-platform-authorization.md) §6.1 只保留決策的經過。

| 操作 | 端點 | 結果 |
|---|---|---|
| 登記 | `PUT /v1/resources/{key}`，body 可省略，或帶顯示用的 `name`（最多 200 字元） | 第一次 `201 {key, name, created_at, change_id}`，重複 `200 {key, name, created_at}`，兩次是同一筆。重複登記不產生變更紀錄；帶 `name` 時更新顯示名稱，不帶時保留原本的 |
| 列出 | `GET /v1/resources?page_size=&page_token=` | `200 {resources: [...], next_page_token}`：呼叫方 Source 登記過的 key。分頁照 AIP-158：`page_size` 省略、`0` 或超過 1000 時是 1000；`next_page_token` 是空字串就是最後一頁 |
| 取得 | `GET /v1/resources/{key}` | `200 {key, name, created_at}`；沒登記回 `404 RESOURCE_NOT_FOUND` |
| 刪除 | `DELETE /v1/resources/{key}` | `204`；還有沒套用 Source Deletion 的文件時回 `409 RESOURCE_NOT_EMPTY`，沒有 force |
| 交文件時指定 | 宣告的 `resources` 填 key | 見 admission 規格 §5.1 |

- 登記與刪除需要憑證有 `manage_relations`；列出與取得需要 `submit` 或 `manage_relations`。權限不足回 `403 PERMISSION_DENIED`，client 憑證兩種都沒有。沒帶或沒登錄的憑證回 `401`，在讀取 body 之前就判斷。含 U+0000 的 key 或查詢參數在權限之前判斷，回 `400`（admission 規格 §4）。
- 刪除會向授權介面問 `manage`：被拒回 `403`，無法判定回 `503 AUTHZ_UNAVAILABLE`。路徑只寫 key、Source 由憑證決定，所以只刪得到自己登記的 key；pilot 的 `manage` 全放行。
- 重試刪除（例如前一次的 `204` 沒收到）得到 `404 RESOURCE_NOT_FOUND`，當成已經刪除。登記可以直接重試。
- `400 INVALID_ARGUMENT`：key 或 `name` 超過 200 字元、key 或查詢參數含 U+0000、`page_size` 是負數、body 不是 JSON。
- 資料庫連不上時回 `503 UNAVAILABLE`（取得連線最多等 2 秒）。每個 `503` 都帶 `Retry-After`（秒），照它稍後重試。
- 錯誤照 AIP-193，`ErrorInfo.domain` 是 `admission.knowledge-platform`，body 帶 `trace_id`。例外：路徑不存在的 `404`、method 不對的 `405`，以及未預期的 `500`，body 不是 AIP-193 格式，但同樣帶 `X-Trace-Id` header。
- 時間是 UTC 的 RFC 3339。
- 回應只寫 key，不寫完整識別碼。`name` 沒設定時不出現。
- key 是 1 到 200 個字元（不是位元組），放在路徑時做 URL 編碼：key 裡的 `/` 寫成 `%2F`。平台不解析 key 的內容，比對時逐字相符，不轉大小寫。

```sh
# 登記（可以重複呼叫）
curl -X PUT "$KP/v1/resources/hr-all" -H "Authorization: Bearer $KM_TOKEN" \
  -H 'Content-Type: application/json' -d '{"name": "HR, everyone"}'
# 201 {"key": "hr-all", "name": "HR, everyone", "created_at": "…", "change_id": "chg_…"}
# 再呼叫一次：200 {"key": "hr-all", "name": "HR, everyone", "created_at": "…"}

# 列出
curl "$KP/v1/resources?page_size=100" -H "Authorization: Bearer $KM_TOKEN"
# 200 {"resources": [{"key": "hr-all", "name": "HR, everyone", "created_at": "…"}]}

# key 含 / 時做 URL 編碼：登記並刪除 hr/policies
curl -X PUT "$KP/v1/resources/hr%2Fpolicies" -H "Authorization: Bearer $KM_TOKEN"
# 201 {"key": "hr/policies", "created_at": "…", "change_id": "chg_…"}
curl -X DELETE "$KP/v1/resources/hr%2Fpolicies" -H "Authorization: Bearer $KM_TOKEN"
# 204；還有文件時 409 RESOURCE_NOT_EMPTY
```

### 4.8 process 內的介面

admission 和 authz API 在同一個 process，直接呼叫[授權介面](../../src/kp_admission/authz.py)，不經 HTTP。介面回傳三種結果：`allow`、`deny`、`unavailable`，不丟例外。admission 把 `unavailable` 轉成 `503 AUTHZ_UNAVAILABLE`。authz API 是同一個介面的 HTTP 包裝，把 `unavailable` 轉成 `503`。

## 5. 讀取端接入指南

讀取端必須做到下列各項。SDK（#127）會把它們包起來；不用 SDK 的讀取端照 HTTP 契約自己實作。

2026-12-03：之後預計在讀取端前面加一層 serving gateway，方向見 §1。它建好之前，本節不變。

1. **驗證使用者。** 把 tSSO token 交給身分驗證元件，用解出的帳號 id 當 `subject.id`。不接受呼叫方在參數裡宣稱的使用者 id。
2. **單一文件（搜尋命中、引用的段落）。** 對這份文件所屬的 Resource 呼叫 `check`，`outcome` 等於 `allow` 才給。所屬的 Resource 用讀取端自己記錄的值，由第 5 點維持。
3. **Wiki 頁面。** 對頁面所屬的 Resource 呼叫 `check`，`allow` 才給。
4. **搜尋與列表。** 呼叫 `list_resources` 讀完所有頁，只在清單內搜尋。
5. **照平台交來的移除與寫入清理（規格 §7.4）。** 文件被刪除或撤回：移除索引裡的內容，重建或移除用到它的頁面。文件改綁：舊 Resource 之下移除，新 Resource 之下寫入，重建受影響的頁面。寫進自己的儲存之前先向平台確認，寫完回報（SDK 的 client 是 #413）。在清理時限內完成（§3.6）。查詢當下不用向平台確認文件現況。
6. **`200` 以外一律不給內容。** 包含 `503`、其他狀態碼、連線錯誤、逾時。可以重試一次；列表的重試從第一頁重來。
7. **拒絕和不存在要長得一樣。** `reason` 只寫進自己的 log，不回給使用者。無法判定時的錯誤會透露內容存在，這是接受的殘餘（§3.4）。
8. **不重用判定。** 結果不跨使用者快取。同一個使用者的快取結果，再次送出前也要重新判定；快取和索引一樣要照第 5 點清理。
9. **請求經由 agent 應用時，帶上 `actor`。**
10. **留下紀錄。** `200` 的回應記下 `decision_id` 與 `trace_id`；`503` 沒有 `decision_id`，記下 `trace_id`。平台不保存 `allow` 與 `deny` 的逐筆紀錄，查問題時靠讀取端自己的紀錄，用 `trace_id` 和平台的 log 對照。
11. **轉發追蹤用的 header。** 把收到的 `traceparent` 與 `x-request-id` 帶到對 authz API 的呼叫上。
12. **逾時設定。** 建議讀取端對 authz API 的逾時設為 1 秒左右，比平台的 500 ms 長，這樣收到的會是平台的 `503`，而不是自己先逾時。這是建議值，不是契約。
13. **測試。** 至少涵蓋：`deny`、`503`、空清單、後面還有下一頁的空頁、多頁清單。測試用的 fake 能分頁（#204），用它證明只讀第一頁會漏資料。

讀完所有頁的寫法：

```python
ids, cursor = [], None
while True:
    body = {"subject": user, "actor": client, "action": "read"}
    if cursor:
        body["cursor"] = cursor
    response = post("/authz/v1/list_resources", json=body)
    if response.status_code != 200:
        raise NoDecision  # 不給內容；要重試的話，整個迴圈從第一頁重來
    page = response.json()
    ids += page["resource_ids"]
    cursor = page.get("next_cursor")
    if not cursor:
        break
```

## 6. 部署與維運

### 6.1 部署形態與依賴

- authz API 在平台 API 的 `api` 角色裡，和 Resource 登記、Batch API 同一個 process、同一個 port。固定 2 個 pod，每個 pod 一個 uvicorn worker。
- **對外的路由只開放 `/v1/`。** `/authz/`、`/read/`（Canonical 內容的讀取）、`/handoff/`（交接，規格 §7.4、§13）、`/openapi.json`、`/healthz` 與 metrics 不對外。authz API「不對外開放」靠的是這條路由規則，由 #78 落實。
- 依賴 Admission DB。所以讀取的可用性不會高於平台 API 與 Admission DB 的可用性；走 GAM 路線時再加上 GAM。
- 資料庫連不上時 `api` 仍然能啟動，判定一律回無法判定，資料庫恢復後自動回復。

### 6.2 設定

名稱是暫定的，由 #78 定案。

| 設定 | 內容 |
|---|---|
| `KP_ADMISSION_DATABASE_URL` | Admission DB 的連線字串。沒有設定時，程式直接結束（exit code 2） |
| `KP_AUTHZ_PROVIDER` | 授權來源。目前只有 `allow-all` |
| `KP_DEPLOYMENT` | 必須是 `pilot`，`allow-all` 才能啟動 |
| `KP_AUTHZ_PEP_CREDENTIALS` | JSON 物件：key 是讀取端憑證的 SHA-256，value 是讀取端的名稱。只放 digest，不放憑證本身。一個讀取端放兩筆就能重疊輪替。改了之後要重啟 pod |
| `KP_CREDENTIALS` | JSON 物件：key 是憑證的 SHA-256，value 是 Source 憑證 `{"credential_id", "tenant_id", "source_id", "scopes"}`（`scopes` 至少一個：`submit`、`manage_relations`、`read`；`read` 讀這個 Source 自己文件的 Canonical 內容與單一文件的紀錄、狀態，pilot 由 `/v1/` 的這些路由自己當 PEP，#472、#492），或 client 憑證 `{"credential_id", "client_id", "delegate"}`。`delegate` 預設 `false`，在 v1 沒有作用。`tenant_id` 是這套部署唯一的 tenant，所有 Source 憑證都要相同；`credential_id` 不能重複，變更紀錄與 log 用它識別憑證。同一個 Source 放多筆就能重疊輪替，拿掉一筆就撤銷。格式不對、tenant 不只一個或 `credential_id` 重複時程式直接結束（exit code 2）。改了之後要重啟 pod（#114） |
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

- digest 是 64 個小寫的十六進位字元，計算時憑證不含結尾的換行：`printf '%s' "$TOKEN" | sha256sum`。
- 預設值是 `{}`，也就是沒有任何呼叫方能呼叫。
- 程式不檢查 digest 的格式。寫錯時 `api` 照常啟動，用那個憑證的每個呼叫都得到 `401`。

### 6.3 健康檢查、metrics 與 log（#204）

| 項目 | 內容 |
|---|---|
| 健康檢查 | `GET /healthz`，不需憑證、不碰資料庫。liveness 與 readiness 都用 HTTP probe 打它。pod 帶 sidecar 時，TCP probe 只要 sidecar 活著就會通過，不能用。路徑是暫定的，#78 可以調整 |
| metrics | 判定次數，依操作、結果（`allow`、`deny`、`unavailable`）、讀取端區分；判定耗時的 histogram。`/v1/` 與 `/read/v1/` 的呼叫次數 `kp_api_calls_total`，依操作（route 的名稱，例如 `register_resource`、`list_resources_of_source`、`get_resource`、`delete_resource`）與狀態碼區分。用 `--metrics-port` 開啟。`401` 不算判定，也不算進 `/v1/` 的次數 |
| log | JSON，寫到 stderr。每一行帶 `trace_id`；`/v1/` 的呼叫再帶 `source_id`（或 `client_id`）與 `credential_id`。無法判定時另外記 `decision_id`、操作、讀取端名稱、例外的型別。`allow` 與 `deny` 沒有逐筆的 log，Source 讀 Canonical 內容的判定，與只有 `read` 的 credential 查單一文件紀錄、狀態的判定除外（§1，#472、#492）；判定次數也不含那些判定。每個 HTTP 呼叫有一行 uvicorn 的 access log，帶 method、路徑（含 key）與狀態碼。log 不含憑證，也不含使用者帳號 |

### 6.4 要看什麼

| 訊號 | 代表什麼 |
|---|---|
| `503` 或 `unavailable` 的比例上升 | 資料庫或授權來源有問題。這時所有讀取端都不給內容 |
| `401` 出現 | 某個讀取端的憑證設定錯誤。從 service mesh 的狀態碼統計或 `api` 的 warning log 看 |
| `deny` 的比例突然改變 | 權限被大量調整，或 Resource 沒有登記 |
| 判定耗時接近 500 ms | 快要開始出現無法判定。量測值：全放行在單機、32 個同時呼叫下，最慢的 p99 是 22 ms（[量測紀錄](../validation/113/README.md)） |

### 6.5 部署替換

部署替換期間，讀取端可能短暫收到無法判定。要把這段時間縮到最短，需要 `preStop` 延遲、逐一替換，以及 service mesh 對 `503` 的重試設定。這些要求已經交給 #78（[交接](https://github.com/davidlinnnn/data-ingestion/issues/78#issuecomment-6875922904)）。

### 6.6 追查一次請求

兩邊對得上的鍵是 `trace_id`。

1. 使用者或讀取端回報問題時，取得那次回應的 `X-Trace-Id`，或讀取端紀錄裡的 `trace_id`。
2. 用它在平台的 log 找到那次呼叫。無法判定的呼叫有一行紀錄，帶讀取端名稱與例外的型別。`allow` 與 `deny` 在平台沒有逐筆紀錄，只有 metrics；Source 讀 Canonical 內容的判定例外，每次一行 log（§1）。
3. 用同一個 `trace_id` 在讀取端自己的紀錄找到對應的使用者與內容。`200` 的回應還可以用 `decision_id` 對照。

`trace_id` 和 `request_id`（`req_…`）不同：前者識別一次呼叫鏈，後者是平台受理的一件文件處理工作。定義在 admission 規格 §4。

## 7. 實作狀態（2026-11-18）

| 項目 | 狀態 | 票 |
|---|---|---|
| `check`、`list_resources`、全放行、authz API | 已完成，在 `dev` | #113 |
| serving gateway（§1） | 方向，未設計 | #76 |
| `503`、列表回應、`trace_id` 取自 header、`X-Trace-Id`、健康檢查、metrics、log、能分頁的 fake | 已完成，在 `dev` | #204 |
| Resource 登記（Source 的 key）、完整識別碼、憑證登錄 | 已完成 | #114 |
| 宣告與 finalize 的放置檢查 | 未實作，在 #114 之後 | #96 |
| 改綁 | 未實作 | #205 |
| 交接：平台的紀錄與呼叫、SDK 的 client、讀取狀態與刪除判定讀紀錄、移除舊協定（規格 §7.4） | 已完成，在 `dev` | #412、#413、#414、#415 |
| 清理時限的數值、判定可重用的上限 | 設計中 | #56 |
| 查詢當下的封鎖檢查 | v1 不做（ADR-0014）。需要立即生效的手段時再加 | 無 |
| 讀取端 SDK 與第一個示範用的讀取端 | 已完成，在 `dev`：SDK 的 `readable` 讀完 `list_resources` 的所有頁，沒有判定時從第一頁重來一次；reference projection 的查詢端點照 §5 第 4、6、8～12 點做。只在 pilot，使用者身分用固定的 token 清單，沒有接身分驗證元件（§5 第 1 點，正式入口是 #76、#125） | #127、#279 |
| Retrieval 與 LLM-Wiki 對外的契約 | 設計中 | #76 |
| (1) GAM adapter | 等 GAM 的 API 資訊 | #86 |
| (2) Source 自己的 GAM 相容端點 | 方向，未採用；介面等 #86 | 無 |
| (3) 平台內建授權 | pilot 之後 | #115 |
| 部署設定、路由規則、probe、告警 | 設計中 | #78 |
| 跨 Source 的文件複本 | 未設計 | 無 |
| 限制每個 agent 應用能讀的 Resource | 方向，未採納（[授權設計 §12](knowledge-platform-authorization.md#12-application-scope-a-direction-not-adopted)） | 無 |

## 8. 還沒確定的事

| 問題 | 影響 | 在哪裡處理 |
|---|---|---|
| GAM 實際的 API：查詢方式、分頁、一致性、使用者的物件型別 | §2.4 的 (1) 與 (2)、§3.7、時效 | #86 |
| GAM 的延遲上限是多少 | §3.6 第一列 | #86、#56 |
| Source 重用 key 時，GAM 那一側會發生什麼 | §3.2 的 key 義務 | #86 |
| 清理時限的數值，以及超過時限時怎麼處理 | §3.3、§3.4、§3.6 | #56 |
| 第一個 Source 的 space 裡有沒有單頁的權限 | 有的話，Source 要把受限的頁面放進另一個 Resource（§3.2） | 接入第一個 Source 時確認 |
| 第一個 Source 的 key 格式 | §4.7 的長度上限（目前 200 字元） | 接入第一個 Source 時確認 |
| 入口的 gateway 是否保留 `traceparent` 與 `x-request-id` | §6.6 能不能從使用者一路對到平台 | #78 |

## 參考

- [授權設計](knowledge-platform-authorization.md)：決策、理由與 GAM 需求清單。
- [ADR-0007](../adr/0007-derived-product-readers-within-input-intersection.md)、[ADR-0008](../adr/0008-resource-level-authorization-relations.md)、[ADR-0013](../adr/0013-resource-identified-by-source-key.md)、[ADR-0014](../adr/0014-removal-by-projection-cleanup.md)。
- [admission 規格](knowledge-platform-admission-spec.md)：交文件的 API、`trace_id` 慣例。
- [文件交付指南](knowledge-platform-file-upload.md)：上傳的設計與部署；給 Source 開發者的使用說明在 [Source API 文件](../api/source-api.md)。
- [authz API review](../research/knowledge-platform-authz-api-review-2026-11-14.md)：獨立 review 與它引用的官方文件。
- [授權範圍的外部做法](../research/knowledge-platform-application-scope-csp-practices-2026-11-14.md)：agent 應用可讀範圍的調查。
