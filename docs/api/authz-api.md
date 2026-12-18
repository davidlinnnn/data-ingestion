# Knowledge Platform authz API

**狀態：** Contract。2026-11-14 起是 authz API 的現行契約，決策改變時更新本文。2026-12-12 從[授權指南](../design/knowledge-platform-authorization-guide.md)的 §4、§5 搬出來，內容不變（#570）；平台怎麼決定授權、為什麼這樣設計、怎麼部署，在授權指南。實作票：[#204](https://github.com/davidlinnnn/data-ingestion/issues/204)（平台 API 補強）、[#127](https://github.com/davidlinnnn/data-ingestion/issues/127)（讀取端 SDK）。

本文給讀取端的開發與維運（Retrieval、LLM-Wiki、MCP）：怎麼呼叫 `POST /authz/v1/check` 與 `POST /authz/v1/list_resources`，以及讀取端必須做到的事。不需要平台的背景。

文中的 #N 是來源 repo 的票號，在產物 repo 裡打不開；寫「待 #N」的數值定案時會更新本文。

1. [名詞](#1-名詞)
2. [誰呼叫、用什麼憑證](#2-誰呼叫用什麼憑證)
3. [第一次呼叫](#3-第一次呼叫)
4. [API 規格](#4-api-規格)：通則、`check`、`list_resources`、狀態碼與錯誤、判定的語意、Resource 的識別碼
5. [讀取端接入指南](#5-讀取端接入指南)

## 1. 名詞

| 名詞 | 意思 |
|---|---|
| Source | 把文件交給平台的系統，例如 KM（知識管理系統）。每個 Source 有自己的憑證 |
| Resource | 權限的單位。每份文件屬於一個 Resource，例如 KM 的一個 space。能讀一個 Resource 的人，就能讀裡面所有文件，以及由這些文件產生的內容（搜尋片段、Wiki 頁面） |
| key | Resource 用 Source 自己的 key 命名。KM 的 space `hr-all` 在平台上就叫 `hr-all`，平台不另外產生 id |
| 動作（`action`） | 平台的授權只回答三個問題。`read`：這個使用者能不能讀這個 Resource 的內容？由讀取端在每次查詢或開頁面時問。`place`：這個 Source 能不能把文件放進這個 Resource？由 admission 在宣告與 finalize 時問。`manage`：這個 Source 能不能管理這個 Resource？由平台的 Resource API 問 |
| 讀取端 | 把內容給使用者的服務：Retrieval、LLM-Wiki、MCP。它負責照判定結果給或不給 |
| 文件所屬的 Resource | 平台交出文件時，一併交出它所屬的 Resource（交接） |
| Wiki 頁面所屬的 Resource | 一個 Resource 的文件只用來產生這個 Resource 的頁面，不跨 Resource 合成。每個頁面記下它所屬 Resource 的識別碼，以及它用了哪些文件 |
| agent 應用 | 代替使用者向讀取端發出請求的程式。在授權介面裡它的型別是 `client` |
| authz API | 讀取端經 HTTP 取得授權判定的 API |
| 授權來源（provider） | authz API 後面實際算出答案的地方，可以更換 |
| 全放行（`allow-all`） | pilot 的授權來源：沒有權限資料，Resource 有登記就放行 |
| GAM | 公司集中管理授權的服務 |
| 平台內建授權 | 權限資料放在平台（SpiceDB，開源的授權引擎），由 Source 呼叫平台 API 設定，平台自己判定。pilot 之後 |
| tSSO | 公司的單一登入。使用者的身分來自它發的 token |
| 身分驗證元件 | 驗證 tSSO token，解出使用者的帳號 id。授權的主體從這裡來 |
| admission | 平台收文件的入口。交文件分三步：宣告（列出要交的文件）、上傳檔案、finalize（確認交付） |
| 交接（handoff） | 平台把讀取端該有的文件交給它：讀取端向平台拿文件（寫入一個版本，或移除），寫進自己的儲存之前先問平台這次還能不能寫，寫完回報。平台為每個讀取端記下每份文件該有什麼、已確認什麼，讀取端不保存讀取位置（[admission 規格](../design/knowledge-platform-admission-spec.md#74-projection-reports) §7.4） |
| 清理時限 | 文件被刪除、撤回或改綁之後，內容在清理時限內從各讀取端變成查不到。目標是 10 分鐘，還沒量測，由 #56 定案 |
| Canonical | 文件經平台處理後的標準內容。讀取端用它建立索引與頁面 |
| serving gateway | 之後的方向：Canonical 內容的讀取路由與 Retrieval、LLM-Wiki 的搜尋 API 前面，預計加一層共用的 serving gateway，在那一層驗證身分並授權讀取。還沒有實作 |
| pilot | 第一個試行的部署。授權全部放行，不能當成正式環境 |

## 2. 誰呼叫、用什麼憑證

| 呼叫方 | 呼叫什麼 | 用什麼憑證 | 目的 |
|---|---|---|---|
| 讀取端 | `POST /authz/v1/check`、`POST /authz/v1/list_resources` | 讀取端憑證 | 讀取判定 |
| 使用者、agent 應用 | 讀取端自己的 API | 使用者的 tSSO token | 問答、看頁面 |

- **Source 與使用者都不呼叫 authz API。** Source 只呼叫平台 API 登記 Resource、交文件和讀自己文件的內容；使用者只接觸讀取端。authz API 只接受登錄過的讀取端。
- **`/authz/` 對不對外，看部署。** 「不對外開放」靠的是 ingress 的路由規則，不是 authz API 自己。SIT 的 ingress 可以全開（2026-12-13 的裁決）：全開時，從叢集外也連得到 `/authz/`，只靠讀取端憑證擋，沒有登錄的呼叫者得到 `401`。PROD 關哪些路徑在 PROD 之前決定（#78）。
- **讀取端憑證：** 平台維運登錄每個讀取端的憑證與名稱，交給讀取端的維運；設定裡只放憑證的 SHA-256，不放憑證本身。讀取端的維運保管讀取端憑證，設定 authz API 的位址。
- **讀取端不知道後面接的是哪一種授權來源。** request 與 response 的格式不因授權來源而變。

**讀取端的維運要知道的**（平台這一側的部署形態在[授權指南](../design/knowledge-platform-authorization-guide.md#61-部署形態與依賴) §6.1，設定與維運在部署文件第 4 節：`knowledge-platform-chart` 的 `docs/operations/knowledge-platform-deployment.md`）：

- **位址：** authz API 在平台 API 的 `api` 角色裡，和 Resource 登記、Batch API 同一個 process、同一個 port；`/authz/` 從叢集內一定連得到；從叢集外連不連得到看部署（上面）。位址向平台維運要。
- **換憑證：** 平台的設定裡，一個讀取端可以同時登錄兩筆憑證，所以新舊可以重疊：先請平台維運登錄新的，讀取端換過去之後再移除舊的。
- **`401` 是設定問題，要告警：** 憑證沒登錄，或登錄的 digest 寫錯時，用那個憑證的每個呼叫都得到 `401`。
- **平台部署替換期間，**讀取端可能短暫收到無法判定（`503`，或連不上）；照 §5 第 6 點處理，不給內容。
- **可用性：** authz API 依賴 Admission DB，所以讀取的可用性不會高於平台 API 與 Admission DB 的可用性；走 GAM 路線時再加上 GAM。

## 3. 第一次呼叫

使用者 Alice（帳號 id `alice`）經由 agent 應用 `research-agent`，要讀 KM（Source id `km`）的 space `hr-all`。讀取端驗證 Alice 的 tSSO token 之後問：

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

規則只有一條，規範在 §5 第 6 點：**只有 `200` 而且 `outcome` 是 `allow` 才給內容**；列表則是只有 `200` 才使用清單。其他一律不給。

## 4. API 規格

本節是 authz API 的契約，機器可讀的版本在服務的 `/openapi.json`。

### 4.1 通則

| 項目 | 規定 |
|---|---|
| 路徑 | `/authz/v1`；對不對外看部署（§2） |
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
- 完整識別碼的編碼（#114）：Source 的 id 做百分比編碼（所以不含 `/`），接 `/`，再接原樣的 key。`km` 與 `hr-all` 得到 `km/hr-all`。照字元規則登記的 key 與 Source id 只含英文字母、數字、`-` 與 `_`（暫定，等 #86；[使用者 2026-12-16 裁決](https://github.com/davidlinnnn/data-ingestion/issues/115#issuecomment-7768952713)），這樣的完整識別碼只有一個 `/`。在這條規則之前登記的 key 可以含其他字元，包括 `/`，所以平台內的程式一律從第一個 `/` 拆開。組成與拆解的函式是 [`kp_admission.resources`](../../src/kp_admission/resources.py) 的 `resource_id()` 與 `source_and_key()`，平台內的程式（#96、#205）用它們，不要自己拼字串。
- 完整識別碼不帶 tenant：一套部署就是一個 tenant（§4.5）。長度上限是 key 的 200 個字元，加上編碼後的 Source id 與一個 `/`。
- 寫入文件綁定的交易（#96 的 finalize、#205 的改綁）要先鎖住那筆 Resource 紀錄，找不到就是 `RESOURCE_NOT_FOUND`。刪除 Resource 時也鎖同一筆紀錄再檢查文件，所以兩者不會交錯：綁定不會留在已刪除的 Resource 上，`409 RESOURCE_NOT_EMPTY` 也不會漏掉並行的綁定。
- 讀取端一律把完整識別碼當成不透明字串：原樣保存、原樣比對，不要拆解。

### 4.7 Source 這一側的 API

Source 登記 Resource 的 API 不在本文：呼叫方式見 [Source API 文件 §5.1](source-api.md#51-register-a-resource-put-v1resourceskey)，現行契約在[授權指南 §4.7](../design/knowledge-platform-authorization-guide.md#47-source-這一側的-api114)。

## 5. 讀取端接入指南

讀取端必須做到下列各項。用 SDK（`kp_sdk` 的 `ProjectionClient.readable`，#127）時，它讀完 `list_resources` 的所有頁，沒有判定時從第一頁重來一次；其餘各點由讀取端自己做。不用 SDK 的讀取端照 HTTP 契約自己實作。

2026-12-03：之後預計在讀取端前面加一層 serving gateway，名詞見本文 §1，方向見[授權指南](../design/knowledge-platform-authorization-guide.md#1-摘要) §1。它建好之前，本節不變。

1. **驗證使用者。** 把 tSSO token 交給身分驗證元件，用解出的帳號 id 當 `subject.id`。不接受呼叫方在參數裡宣稱的使用者 id。
2. **單一文件（搜尋命中、引用的段落）。** 對這份文件所屬的 Resource 呼叫 `check`，`outcome` 等於 `allow` 才給。所屬的 Resource 用讀取端自己記錄的值，由第 5 點維持。
3. **Wiki 頁面。** 對頁面所屬的 Resource 呼叫 `check`，`allow` 才給。
4. **搜尋與列表。** 呼叫 `list_resources` 讀完所有頁，只在清單內搜尋。
5. **照平台交來的移除與寫入清理（[admission 規格](../design/knowledge-platform-admission-spec.md#74-projection-reports) §7.4）。** 文件被刪除或撤回：移除索引裡的內容，重建或移除用到它的頁面。文件改綁：舊 Resource 之下移除，新 Resource 之下寫入，重建受影響的頁面。寫進自己的儲存之前先向平台確認，寫完回報（SDK 的 client 是 #413）。在清理時限內完成（清理時限見 §1）。查詢當下不用向平台確認文件現況。
6. **`200` 以外一律不給內容。** 包含 `503`、其他狀態碼、連線錯誤、逾時。可以重試一次；列表的重試從第一頁重來。
7. **拒絕和不存在要長得一樣。** `reason` 只寫進自己的 log，不回給使用者。無法判定時的錯誤會透露內容存在，這是接受的殘餘：要消除它，讀取端得對不存在的頁面也呼叫 authz API（[授權指南](../design/knowledge-platform-authorization-guide.md#34-llm-wiki建頁面與讀頁面) §3.4）。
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
