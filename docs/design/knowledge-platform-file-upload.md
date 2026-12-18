# Knowledge Platform 文件交付指南：設計、決策與部署

**狀態：** Contract companion：說明契約，不另立契約；和規格不一致時以規格為準。2026-11-07 定案方向與契約；最近一次對齊在 2026-12-10（第 7.2 節）。實作票與進度在第 7.3 節。

本文寫「Source 如何把文件交給平台」的設計、做過的決定與理由，以及部署要準備什麼。呼叫端怎麼用 API 在另一份英文的 [Source API 文件](../api/source-api.md)：新的 Source 只靠它與 OpenAPI 就能送件與查狀態，不必讀本文（2026-12-09 的裁決，取代 2026-11-07「這個主題最多兩份文件」）。每條規則的完整條文仍在規格。四份的用途不同：

| 文件 | 給誰 | 內容 |
|---|---|---|
| [Source API 文件](../api/source-api.md)（英文）與 [`openapi-v1.json`](../api/openapi-v1.json) | Source 的後端開發者 | 呼叫端看得到的一切：quick start、每個呼叫、狀態、錯誤與重試、限制、穩定度 |
| 本文 | DevOps、想了解設計的人 | 設計、決策、架構與流程、部署需求 |
| [admission 規格](knowledge-platform-admission-spec.md) | 平台實作者 | 完整契約：每條受理規則、狀態、派送與耐久、保留期 |
| [admission 設計筆記](knowledge-platform-admission.md) | 查歷史的人 | 逐輪的決定與理由（Q4、Q5 等編號），只記現行有效的決定 |

Resource 登記的契約在[授權指南](knowledge-platform-authorization-guide.md) §4.7。術語依 `CONTEXT.md`。

「部署文件」是 `knowledge-platform-chart` 的 `docs/operations/knowledge-platform-deployment.md`，給把平台部署起來的人；本文原本的第 6.8 到 6.10 節在 2026-12-12 搬到它的第 1 到 3 節（#573），標題留在原處指向它。

| 讀者 | 先讀 | 再讀 |
|---|---|---|
| 想了解設計的人 | 摘要；第 2 節：選項與決定 | 第 3、4 節 |
| Source 開發者 | [Source API 文件](../api/source-api.md) | 想知道為什麼這樣設計時，本文的摘要與第 2 節 |
| DevOps | 第 3 節：架構；第 6 節：部署與維運（設定的格式在部署文件第 1 節，部署順序與驗收在部署文件第 2 節） | 第 4.2 節的失敗表、第 4.3 節的狀態、第 7.3 節的實作狀態 |
| 平台實作者 | 規格 §5、§6（契約） | 第 2 節的決定、第 4 節 |

## 摘要

Source 是把文件交給平台的系統，例如 KM。它用平台核發的 credential 呼叫 API。交一份文件是三個呼叫；處理在背景進行，結果用查詢取得。

| 步驟 | 呼叫 | 平台做什麼 |
|---|---|---|
| 準備（每個 Resource 一次） | `PUT /v1/resources/{key}` | 記下這個 Resource；Resource 決定誰讀得到文件 |
| 1. 宣告 | `POST /v1/batches` | 還沒收檔就檢查規則，回覆哪些檔案要上傳 |
| 2. 上傳 | 每個檔案一個 `PUT` | 邊收邊驗大小與 SHA-256，通過才存下來 |
| 3. finalize | `POST /v1/batches/{batch_id}/finalize` | 一次受理整批，回 `202` 與每份文件的 `request_id` |
| 之後 | `GET /v1/requests/{request_id}`、`GET /v1/documents/{document_id}/status` | 回報這一次提交做完了沒，以及文件現在查不查得到 |
| 讀內容 | `GET /v1/documents/{document_id}/canonical` 等六條 | 回 Canonical 內容與它列出的圖（[Source API 文件](../api/source-api.md#9-reading-canonical-content) §9） |

三個主要的決定：

- **檔案經平台 API 上傳。** 不用 presigned URL，也不讓 client 直接寫 storage：公司政策禁止前者，後者要多發一套 storage 憑證（第 2.3、2.4 節）。
- **先宣告、再上傳、最後 finalize。** 沒變的文件在宣告就結束，只改一個附件就只傳那個附件；finalize 把整批在一個 transaction 受理，`202` 之後不會遺失也不會重複（第 2.5 節）。唯一的例外是資料庫的磁碟區毀損後從備份還原：最後大約一分鐘內受理的 request 可能遺失，要請 Source 重送（規格 §9）。
- **Resource 用 Source 自己的 key，先登記再使用。** 打錯的 key 會被擋下，不會默默建出一個新的 Resource（[ADR-0013](../adr/0013-resource-identified-by-source-key.md)）。

最短的用法是 [Source API 文件](../api/source-api.md#3-quick-start)的 quick start。

## 1. 背景與限制

### 1.1 誰上傳、上傳什麼

- 上傳者是 Data Owner 的系統（`CONTEXT.md` 的 **Source**），用平台核發的 Source credential 呼叫 API；人只是觸發者，平台不以人的身分授權這個操作（設計筆記 2026-10-18 的 client 釐清）。
- 一次提交是一個 **Batch**，最多 50 個 item；每個 item 是一份 Document 的一個版本，含一個 `main` 檔與零到多個附件，每個檔案宣告 `sha256`、`size`、`media_type`。
- 主檔格式要有採用中的 Processing Profile 版本才收（admission 規格 §3、§6.1 第 2 條）；pilot 有 PDF（`paper-pdf`）與 Markdown（`markdown`）。

### 1.2 不變的邊界

這些在政策變更前後都成立，是本文所有選項的共同前提（「上傳直接就位」一列在 2026-11-11 取代了原本的「staging 與 custody 分開」）：

| 邊界 | 內容 | 出處 |
|---|---|---|
| 三步驟提交 | 宣告 → 上傳 → 明確 finalize；finalize 才做耐久受理並回 `202` | 規格 §5、設計筆記 Q4 |
| 固定輸入先於受理 | 檔案內容在受理前固定，SHA-256 由平台驗證；任何後續寫入都不能改變已 finalize 的輸入 | [ADR-0004](../adr/0004-fixed-capture-custody-before-admission.md) |
| 上傳直接就位 | 檔案驗證通過後，直接寫到它在 custody bucket 的 key；finalize 不寫 storage；沒被受理的檔案由 admission 清除 | 規格 §5.2、§6.2、§10；[ADR-0012](../adr/0012-uploads-written-at-custody-key.md) |
| 受理即派送 | finalize 的同一個 transaction 寫入 request 與 outbox，dispatcher 再啟動 Temporal workflow | 規格 §9 |
| 處理端不碰 client | processing 用平台憑證依 `custody_ref` 讀檔，不對 client 發任何 URL | [#129](https://github.com/davidlinnnn/data-ingestion/issues/129) |

### 1.3 公司政策（2026-10-30）

主管確認：公司政策禁止 client 以 presigned URL 上傳檔案。SAS 是同類的、由 storage 簽發的 bearer URL，轉達時一併視為排除。這條政策讓 2026-10-20 定下的上傳 grant 形式（storage 原生 presigned URL 或 SAS，設計筆記 Q5）失效。紀錄：[#95 的轉達](https://github.com/davidlinnnn/data-ingestion/issues/95#issuecomment-6518076869)、[#96 的轉達](https://github.com/davidlinnnn/data-ingestion/issues/96#issuecomment-6658212404)、[資料安全文件](knowledge-platform-data-security.md) §2。

**政策範圍（使用者 2026-11-07 確認）**：政策只排除 presigned URL 這種 bearer URL 機制，不限定傳輸管道；經 admission API 上傳可行。這是本文決定的唯一前提，已成立。

### 1.4 規模

PROD 負載規格（[#88](https://github.com/davidlinnnn/data-ingestion/issues/88#issuecomment-6633160435)，2026-11-04）：

| 項目 | 數值 |
|---|---|
| 尖峰 | 每分鐘 50 份 PDF，持續 10 分鐘；一次 burst 500 份 |
| 檔案大小 | 平均 20 MB，硬上限 50 MB |
| 換算 | 約 1 GB／分鐘，即 17 MB/s；一次 burst 約 10 GB |
| 同時上傳數 | 每條連線 100 Mbps 時，一份 20 MB 約 1.6 秒傳完，平均同時 1 到 2 個上傳 |

換算與同時上傳數是估算，不是量測。

## 2. 選項與決定

### 2.1 最初的五個方案（#53 Q9，2026-10-02 至 10-03）

| # | 方案 | 誰搬檔案 | 當時的結論 | 政策下的狀態 |
|---|---|---|---|---|
| 1 | 平台發上傳授權，client 直接 PUT 到 storage（presigned URL） | client | 選為通用入口 | 被排除 |
| 2 | Source 發 signed GET，平台去抓檔 | 平台 | 保留為選用的匯入路徑 | 也是 presigned URL，只是方向相反；不採用 |
| 3 | 長期委派的 connector（暫時憑證、聯邦身分） | 平台 | 只給需要持續同步的來源 | 不受影響，但建置成本最高 |
| 4 | 預先註冊 Source 的 storage，平台用自己的身分去讀，client 只送檔案位置 | 平台 | 最早的 pilot 提案；每個 Source 都要設定 endpoint 與 token，改為方案 1 | 不受影響 |
| 5 | 檔案內容直接放在 ingestion API 的 request 裡 | client → API | 影像、影片不該經過 API；pilot 不提供 | 不受影響 |

出處：[Q9 最終建議](https://github.com/davidlinnnn/data-ingestion/issues/53#issuecomment-5966660481)、[Q9 確認](https://github.com/davidlinnnn/data-ingestion/issues/53#issuecomment-5966721936)、[雲端實務研究](../research/attachment-handoff-cloud-practices-2026-10-02.md)。

### 2.2 push 對 pull

push：client 把檔案送進平台。pull：平台去 Source 的 storage 讀檔。

| 面向 | Push | Pull |
|---|---|---|
| client 要做的事 | 實作上傳與失敗重傳 | 只送檔案位置與 sha256 |
| 平台要做的事 | 收檔、驗證 | 多一個抓檔元件，負責重試、限速、逾時 |
| 每個來源的上線成本 | 發一組 credential | 逐一談定 storage 位置、讀取權限、防火牆 |
| 網路方向 | client 連平台，平台不必對外連線 | 平台要能連到每個來源的 storage |
| 憑證風險 | 平台不持有來源的憑證 | 平台持有所有來源的讀取權限，被入侵時影響面大 |
| 檔案固定性 | 檔案一到就算 SHA-256、立即固定 | 宣告到抓檔之間檔案可能被改或刪，要綁版本並處理失敗 |
| 回應時機 | finalize 當下就知道檔案齊不齊 | 多一個非同步的「抓檔中」階段與對應的錯誤狀態 |
| 流量控制 | client 決定何時送，burst 直接打到平台，靠限流擋 | 平台自己排隊抓，可以把 burst 攤平 |
| 適用的來源 | 任何能呼叫 HTTP 的系統 | 只有檔案已放在相容 storage 的系統；其他系統要各寫 connector |
| 越權風險 | 小：只能寫自己被指定的位置 | 要防 A 來源藉平台的身分讀到 B 來源的檔案 |
| 對規格的改動 | 小：三步驟流程與規則不變 | 大：上傳步驟換成抓檔階段，狀態與錯誤碼要重定 |
| 公司政策 | 經平台端點多半合規 | 沒有 client 上傳；但平台讀其他團隊的 storage 需要另外核准 |

兩種方式搬的資料量一樣（burst 時約 1 GB／分鐘），檔案最後都要在 custody 存一份，所以 pull 不省儲存空間。pull 的價值只在「檔案本來就放在公司核准的 storage」的來源，這也是 Q9 當時「已在核准 custody 的檔案不必再傳一次」的結論；pilot 目前沒有這種來源。

### 2.3 經平台 API 對 client 直接寫 storage

presigned URL 本來就是「讓 client 不拿 storage 憑證也能直接寫」的機制。它被禁之後，client 要直接寫 storage 就必須持有 storage 的憑證，等於在 Source credential 之外再多一套身分系統。

| 面向 | 經 API 上傳 | client 直接寫 storage |
|---|---|---|
| 資料路徑 | client → API pod → storage，多一跳 | client → storage |
| client 持有的憑證 | 只有 Source credential | 另外一組 storage 憑證：長期金鑰，或 STS 暫時憑證（MinIO：15 分鐘至 365 天，預設 1 小時） |
| 每個 Source 上線 | 發 credential 即可 | 還要在 storage 建身分、綁定只能寫自己 prefix 的 policy |
| 網路 | storage 留在內部，只有平台連得到 | storage 要開放給所有 client 的網段 |
| 檔案落地前的檢查 | 傳輸中就能擋下大小、型別、未知 batch、超出配額，並同時算 SHA-256 | policy 能限制 prefix，但文件裡沒有可限制上傳大小的條件；只能等 finalize 才發現並清掉 |
| client 的開發 | 一般的 HTTP PUT | S3 SDK 與 endpoint 設定 |
| 與 storage 產品的耦合 | client 看不到 storage；pilot 用 MinIO，PROD 用公司的託管儲存服務（#57），換產品不影響 client | client 綁定 S3 API 與該產品的憑證機制 |
| 稽核 | 上傳紀錄集中在平台 | 分散在 storage 與平台兩邊 |
| 公司政策 | 多半合規 | 風險最高：發給 client 的暫時憑證比 presigned URL 權限更大，很可能遇到同樣的反對 |

多一跳 API 的代價以目前的規模很小：17 MB/s、平均同時 1 到 2 個上傳，而 admission 的 `api` 本來就是水平擴充的角色。檔案到 GB 等級，或流量高一到兩個數量級時，直接寫 storage 才划算。

### 2.4 決定（2026-11-07）

- **方向：push，經平台上傳端點。** client 以 Source credential 把每個檔案 `PUT` 到 admission 的上傳端點，admission 串流寫入 storage（2026-11-11 起直接寫到 custody 的 key，見第 3 節）。
- **契約採最小形式**（規格 §5.2）：上傳端點直接以 Source credential 驗證，不另發 grant token；每個檔案一個 `PUT`；宣告回應的 `uploads[]` 列出平台端點；原本的 grant 重發端點與一小時效期刪除。理由：少一套 token 的簽發、過期與重發；上傳的授權本來就在 finalize 再檢查一次；Source credential 是每次呼叫都要帶的東西。
- **不做的事**：分段或續傳（50 MB 以下整個重傳即可）、inline 內容、pull 路徑（等有具體來源再開）。
- **對 Valet Key 原則的影響**：client 不再持有任何對 storage 的委派權限。平台先驗證提交者的授權、再接受資料傳輸，這個順序沒有變（設計筆記的原則也是這樣寫）。

### 2.5 為什麼是這幾個呼叫（2026-11-19 的審查）

2026-11-19 對 Source 這一側的 API 做了一次獨立審查，問題是流程能不能更簡單。結論是呼叫不變，使用者同日確認照審查的建議處理；紀錄在[設計筆記](knowledge-platform-admission.md#api-review-on-2026-11-19)。每一步的理由：

| 步驟 | 換到什麼 | 併掉或拿掉會失去什麼 |
|---|---|---|
| 登記 Resource | 平台只收它認得的 key，打錯的 key 在宣告時被擋。登記要 `manage_relations`、交文件要 `submit`，兩種權限分開 | 併進宣告（沒見過的 key 自動建立）：打錯字會默默建出一個 Resource，只有 `submit` 的 credential 也能建 |
| 宣告 | 檔案還沒傳就逐 item 檢查規則；只傳有變動的檔案；內容沒變的文件在這一步就結束 | 併進上傳：被拒的 item 也已經把檔案傳完，沒變的檔案每次都要重傳 |
| 每檔一個 `PUT` | 可並行；失敗只重傳那一檔；平台收到就驗證 | 併進宣告：50 個 item、每個 20 MB 是一個 1 GB 的 request，任何一檔失敗都整批重來 |
| finalize | 整批在一個 transaction 受理；受理當下重查刪除、Resource 與版本順序；重複呼叫回同一個 batch 與同樣的 request | 改成「最後一個檔案到就自動受理」：並行上傳時由哪一個 `PUT` 帶回受理結果不固定，那個回應遺失時 client 要另外查詢 |
| 查詢 | 處理是非同步的，結果用查詢取得 | 沒有替代品，除非做 callback；callback 列為之後的事（規格 §1） |

出處：規格 §5、§6.1、§6.2、§9；設計筆記 Q4、Q4a、Q10.1d；[ADR-0012](../adr/0012-uploads-written-at-custody-key.md)、[ADR-0013](../adr/0013-resource-identified-by-source-key.md)。

和公開的 API 比較。數的是「把一個檔案交出去，到對方承認收到」的呼叫數，不含查詢：

| API | 一個檔案 | 完成的方式 |
|---|---|---|
| 本平台 | 3 | 明確的 finalize，一次涵蓋整批 |
| [Slack 外部上傳](https://docs.slack.dev/messaging/working-with-files/) | 3 | 明確的 complete |
| [S3 multipart upload](https://docs.aws.amazon.com/AmazonS3/latest/userguide/mpuoverview.html) | 3（只有一段時） | 明確的 complete |
| [OpenAI Uploads](https://developers.openai.com/api/docs/api-reference/uploads) | 3（只有一段時） | 明確的 complete |
| [GCS resumable upload](https://docs.cloud.google.com/storage/docs/resumable-uploads)、[tus](https://tus.io/protocols/resumable-upload)（核心協定） | 2 | 最後一個 byte 到就完成 |
| [OpenAI Files](https://developers.openai.com/api/docs/api-reference/files/create) | 1 | 沒有事前檢查，也沒有「只傳有變動的檔案」 |

有明確 complete 的三個，都是把多個獨立的上傳組成一個單位；本平台的單位是多份文件乘多個檔案，屬於同一類。兩個呼叫的那兩個處理的是一條依序送的 byte stream；本平台允許檔案並行上傳，沒有「最後一個 byte」可看。

審查之後的處置：

- **做**：SDK 把三個呼叫包成一個（[#194](https://github.com/davidlinnnn/data-ingestion/issues/194)）；第 5 節加 quick start 與欄位表（2026-12-09 搬到 [Source API 文件](../api/source-api.md)，欄位以 OpenAPI 為準）；規格 §5.1 寫明哪些欄位必填，以及 client 照 `uploads[]` 給的 `url` 上傳。
- **不做：單一 request 的便利端點。** 它是第二條進件路徑，和「單筆與批次共用一個契約」（設計筆記 2026-10-18）不一致。重新考慮的條件已經定了：pilot 的 client 無法使用 SDK（設計筆記 Q4a）。
- **現在不做：自動 finalize。** 設計筆記 Q4a 把它列為之後的最佳化；有 SDK 之後，省下的那一個呼叫開發者看不到。

對「一份文件、一個檔案」的情境，宣告與 finalize 分開給 client 的好處很少。這個情境的簡化交給 SDK，不改契約。

## 3. 系統架構

```mermaid
flowchart LR
  subgraph source["Source：Data Owner 的系統"]
    C["client 或 SDK"]
  end
  subgraph platform["Knowledge Platform"]
    I["Ingress"]
    A["Admission API（api 角色，固定副本數）"]
    DB[("Admission DB（pilot：PostgreSQL）")]
    CU[("Custody bucket（#57）")]
    D["Dispatcher"]
    T["Temporal"]
    W["Processing worker"]
    J["CronJob：reconciler、過期與清理、採用、刪除判定、掃描、交接宣告"]
  end
  C -- "登記 Resource、宣告、finalize、查詢、刪除（JSON）" --> I
  C -- "PUT 檔案 bytes" --> I
  I --> A
  A -- "PUT：串流寫入，驗證通過物件才出現" --> CU
  A -- "resource、batch、document、source_revision、request、outbox" --> DB
  A -- "finalize：確認檔案已就位" --> CU
  D -- "取 outbox" --> DB
  D -- "start workflow，ID = request_id" --> T
  T --> W
  W -- "依 custody_ref 讀檔" --> CU
  J -- "核對沒有結果的 request" --> T
  J --> DB
  J -- "清除沒被受理的檔案" --> CU
```

Admission DB 在 pilot 是 PostgreSQL。PROD release 之前，admission 要移到公司代管的 MongoDB（[#239](https://github.com/davidlinnnn/data-ingestion/issues/239)，[2026-11-17 的裁決](https://github.com/davidlinnnn/data-ingestion/issues/78#issuecomment-6949497546)）。移植改寫的是資料存取與 dispatcher 取件的做法；Temporal 自己的資料庫兩個階段都是 PostgreSQL。pilot 累積的資料在切換時搬移，或請 Source 重送，#239 開始時決定。

### 3.1 元件職責

| 元件 | 職責 | 出處 |
|---|---|---|
| client 或 SDK | 算 SHA-256、宣告、上傳、finalize、查詢；失敗時重送 | 規格 §5、設計筆記 Q4 |
| Ingress | TLS 終止、轉送；上傳路徑要放寬 body 上限與 timeout | 第 6 節，#78 |
| Admission API | 平台 API 的 `api` 角色：驗證 Source credential、Resource 登記、套用 §6 規則、串流收檔並驗證、finalize、狀態查詢、刪除 | 規格 §5、§6；[授權指南](knowledge-platform-authorization-guide.md) §4.7 |
| Admission DB | resource、batch、document、source_revision、request、outbox 等紀錄 | 規格 §3；resource 見授權指南 §4.6 |
| Custody bucket | 上傳的檔案；受理後成為固定輸入，processing 依 `custody_ref` 讀取；沒被受理的由 admission 清除 | 規格 §6.2、§10，#57 |
| Dispatcher、Temporal | 受理後的派送與處理，與上傳方式無關 | 規格 §9、§10 |
| CronJob | reconciler 每 5 分鐘核對已派送但沒有結果的 request；每小時把逾期的 batch 標為過期，並清除沒被受理的檔案（batch 等紀錄的保留期還沒實作，#250） | 規格 §9、§13 |

### 3.2 憑證與信任邊界

| 誰 | 持有什麼 | 能做什麼 |
|---|---|---|
| client | Source credential，權限是 `submit`、`manage_relations`、`read` 其中之一或多個 | 對自己的 Source 登記 Resource、宣告、上傳、finalize、查詢、刪除，讀自己文件的 Canonical 內容；寫不到 storage |
| Admission（`api` 與清理的 CronJob） | custody bucket 的憑證（查物件是否存在、寫入、刪除）、DB 連線。兩個角色可以共用一組憑證，也可以照第 6 節各給最小的權限 | `api` 代 client 把檔案寫進 custody bucket；清理的 CronJob 刪除沒被受理的檔案、中止未完成的上傳 |
| Processing worker | 同一個 bucket 的讀寫憑證 | 依 `custody_ref` 讀固定輸入，寫處理結果（規格 §10） |

storage 的憑證只存在平台內；client 的網段只需要連到 Ingress。平台的設定只放 Source credential 的 SHA-256，不放 credential 本身（部署文件第 4.1 節）。worker 的憑證讀得到已上傳但還沒受理的檔案，到 admission 清除它們為止（[ADR-0012](../adr/0012-uploads-written-at-custody-key.md) 的後果）。

## 4. 流程

### 4.1 正常流程

```mermaid
sequenceDiagram
  autonumber
  participant C as Source client
  participant A as Admission API
  participant DB as Admission DB
  participant CU as Custody
  participant D as Dispatcher
  participant T as Temporal
  C->>A: PUT /v1/resources/{key}（每個 Resource 一次，可重複）
  A->>DB: 記下這個 Source 登記了 key
  A-->>C: 第一次 201，重複 200
  C->>A: POST /v1/batches（items：document_id、source_version、resources 的 key、files 的 sha256 與 size）
  A->>DB: 規則檢查（規格 §6.1，含 key 是否已登記），建立 batch 與 items
  A-->>C: 201：batch_id、每個 item 的 uploads[]（只列有變動的檔案）
  loop 每個 uploads[] 的檔案，可並行
    C->>A: PUT /v1/batches/{batch_id}/items/{index}/files/{path}（Content-Length、bytes）
    A->>CU: 分段串流寫入，每段 8 MiB，同時算 SHA-256 與 bytes
    A->>A: 比對 size、sha256，偵測 media type
    A->>CU: 相符才完成上傳，物件這時才出現；不符則中止
    A-->>C: 204；不符則 400 或 422，不留檔
  end
  C->>A: POST /v1/batches/{batch_id}/finalize
  A->>CU: 確認 uploads[] 的每個檔案都已就位
  A->>DB: 同一 transaction：規則檢查（規格 §6.2）、document、source_revision（每個檔案的 custody_ref）、request、outbox
  A-->>C: 202：每個 item 的 request_id
  D->>DB: 取 outbox
  D->>T: start workflow，workflow ID = request_id，REJECT_DUPLICATE
  C->>A: GET /v1/requests/{request_id} 或 GET /v1/documents/{document_id}/status
  A-->>C: 狀態
```

### 4.2 失敗與重試

| 情境 | 結果 | client 該做的事 |
|---|---|---|
| 宣告的 `resources` 填了沒登記的 key | 該 item `RESOURCE_NOT_FOUND` 被拒，其他 item 照常 | 先 `PUT /v1/resources/{key}`，該 item 重新宣告 |
| 上傳中斷線 | 該檔沒有 `204`，不留檔 | 重送整個 `PUT` |
| `Content-Length` 或實際 bytes 不等於宣告的 `size` | `400 SIZE_MISMATCH` | 檢查檔案與宣告；檔案真的變了就重新宣告 |
| SHA-256 不等於宣告 | `422 DIGEST_MISMATCH` | 同上 |
| 偵測到的 media type 不等於宣告 | `422 MEDIA_TYPE_MISMATCH` | 修正宣告或檔案，重新宣告 |
| `PUT` 到 `carried_over` 或未宣告的 path | `404` | 該檔不需要上傳 |
| 同一個檔案 `PUT` 兩次 | 沒有變化：已就位的檔案就是宣告的內容 | 無 |
| 檔案沒上傳完就 finalize | 該 item `FILES_MISSING` 被拒，其他 item 照常受理 | 該 item 重新宣告 |
| batch 開啟 24 小時未 finalize | `409 BATCH_EXPIRED`；已上傳的檔案由清理刪除 | 重新宣告 |
| 上傳中 storage 或資料庫無法回應 | `503 UNAVAILABLE`；檔案可能已就位，也可能沒有 | 依 `Retry-After` 重送整個 `PUT`；兩種情況重送都安全 |
| finalize 時 storage 無法回應 | `503 UNAVAILABLE`；batch 維持 open，什麼都不變 | 依 `Retry-After` 重試 finalize |
| finalize 在 commit 之前中斷（pod 被終止、資料庫重啟） | 連線中斷或 `503`；batch 維持 open，檔案都在 | 重試 finalize |
| finalize 已 commit，但 `202` 沒送到 | 已受理 | 重試 finalize，拿到同一個 batch 與同樣的 request |
| 文件在宣告之後被另一個 batch 建立 | 該 item `STALE_DECLARATION` 被拒，其他 item 照常受理 | 該 item 重新宣告 |
| finalize 之後再 `PUT` | `409 BATCH_FINALIZED` | 新版本要重新宣告 |
| finalize 重複呼叫 | 回同一個 batch 現在的樣子：同樣的 item 與 request，受理的 item 的 `status` 是它的 request 現在的 `state` | 可安全重試 |
| `429` 或 `503` | 帶 `Retry-After` | 依 `Retry-After` 重試；`ADMISSION_PAUSED` 只擋宣告，不擋上傳與 finalize |
| API pod 在上傳中被終止 | 連線中斷，物件不會出現；未完成的分段由清理中止 | 重送整個 `PUT` |

表中的「重新宣告」是一次新的宣告，要換一個 `Idempotency-Key`，body 相同也一樣：同一個 key 配同一個 body，24 小時內拿回的是原本的結果（設計筆記 Q6）。

### 4.3 一份文件經過的狀態

一次提交在三個地方留下狀態。三者回答不同的問題，不要混用（規格 §5.4 到 §5.8、§7.1、§8）：

| 看哪裡 | 回答什麼 | 值 | 誰讓它改變 |
|---|---|---|---|
| batch 裡 item 的 `status` | 這個 item 有沒有被受理 | 宣告時是 `declared`、`unchanged`、`queued` 或 `rejected`；沒 finalize 就過期的 `declared` 變成 `expired`。受理的 item 之後跟著它的 request 顯示 `queued`、`processing`、`succeeded`、`failed` 或 `cancelled` | 宣告與 finalize 時的規則（規格 §6）；受理之後是它的 request |
| request 的 `state` | 這一次提交，平台做完了沒 | `queued` → `processing`（`phase` 先是 `canonical`，再是 `projections`）→ `succeeded`、`failed` 或 `cancelled` | canonical processing 的回報，以及每個讀取端對這一版的回答 |
| 文件的 `readiness` | 這份文件現在查不查得到 | `not_ready`、`canonical_ready`、`partially_ready`、`ready_stale`、`ready`、`deleting`、`deleted` | 文件有沒有 Canonical 內容，以及每個讀取端在 handoff 紀錄上 ack 的版本（規格 §7.4）；刪除與刪除的判定 |

受理（`202`）之後，平台在背景依序做這些事：

1. finalize 的 transaction 寫入 request 與一筆 outbox。這時 request 是 `queued`。
2. dispatcher 每秒取一次 outbox，用 `request_id` 當 workflow ID 啟動 Temporal workflow。Temporal 停機時 outbox 留著，dispatcher 不會結束，恢復後繼續。同時在處理中的 request 有上限（全部 1000、每個 Source 500，暫定值）；超過的留在 outbox 等，這時 request 也是 `queued`。
3. processing worker 依序跑四個階段：`prepare`、`parse`、`enrich`、`finalize`，並向 `api` 回報進度。第一筆回報讓 request 變成 `processing`，`phase` 是 `canonical`。
4. 最後一個階段回報成功、交出 Canonical 內容時，request 仍是 `processing`，`phase` 變成 `projections`：Canonical 內容從這時起讀得到；還沒有任何讀取端提供這份文件時，文件是 `canonical_ready`。任何階段回報失敗，request 是 `failed`，帶一個 error block；處理成功卻沒有形成 Canonical Revision 時也是 `failed`（`NO_CANONICAL_REVISION`）。
5. 平台把這一版交給 Source 要求的每個讀取端（projection，例如 Retrieval、LLM-Wiki），每個讀取端在 request 上有一列。讀取端寫入並 ack 之後，那一列是 `served`；它決定不寫這份文件時是 `skipped`。每一列都是這兩者之一時，request 結清，顯示 `succeeded`。讀取端回報 `failed` 時那一列是 `failed`，不算最後的答案：讀取端的團隊處理，平台之後再交。讀取端對同一版一直回報 `failed` 或一直不回答，平台停止交付時（預設第 8 次交付），那一列算最後的答案，request 結清時是 `failed`。這個階段沒有時限。Source 沒有要求任何讀取端時，canonical processing 一成功，request 就是 `succeeded`。
6. 回報沒送到時，reconciler（每 5 分鐘）向 Temporal 查 workflow 的結果，補記 canonical processing 的結束。所以 request 可能不經過 `phase: canonical`，直接從 `queued` 進入 `projections` 或結束。
7. 文件在 request 顯示 `succeeded` 或 `failed` 之前被刪除時，request 顯示 `cancelled`，沒有錯誤。已經開始的處理照樣跑完，結果丟掉。

`succeeded`、`failed` 與 `cancelled` 一旦顯示就不再改變。batch 是那一次提交的紀錄；文件的現況看文件的狀態。

刪除另外經過兩個狀態：`DELETE` 返回時，文件已經是 `deleting`，刪除的 request 是 `processing`；平台判定沒有任何讀取端還查得到這份文件時，兩者一起變成 `deleted` 與 `succeeded`（規格 §8）。

## 5. 呼叫端的使用說明：已搬到 Source API 文件

給呼叫端（Source 的後端）的使用說明在 2026-12-09 搬到 [Source API 文件](../api/source-api.md)（英文，#526）：誰呼叫、quick start、每個呼叫、request 與文件的狀態、錯誤與重試、限制，以及每條 `/v1/` 路由的穩定度；欄位的定義在同一個目錄的 [`openapi-v1.json`](../api/openapi-v1.json)，由程式產生。它的 JSON 範例由測試對真正的路由核對（[驗證紀錄](../validation/335/README.md)）。本文只留設計與部署需求；部署的步驟在部署文件。

## 6. 部署與維運需求

DevOps 要準備的東西。數值與設定名稱多數還是暫定的，由 [#78](https://github.com/davidlinnnn/data-ingestion/issues/78) 定案。admission 用自己的 image，不帶 PDF 解析與推論的套件（[2026-11-11 的裁決](https://github.com/davidlinnnn/data-ingestion/issues/78#issuecomment-6792552979)）；兩個 image 的 Dockerfile 與拆分在 #540；Helm chart 是 [`deploy/knowledge-platform`](../../deploy/knowledge-platform)，pilot 的範例值是 [`deploy/pilot-values.example.yaml`](../../deploy/pilot-values.example.yaml)，第一次部署照部署文件第 2 節（#541）。

| 項目 | 需求 | 細節在哪 |
|---|---|---|
| 角色 | 一個 image，三種角色：`api`（固定 2 個副本，不用 HPA）、`dispatcher`（至少 2 個副本）、CronJob（reconciler 每 5 分鐘；套用採用宣告每分鐘，`concurrencyPolicy: Forbid`；刪除判定每分鐘、掃描每 5 分鐘、交接宣告 `declare` 每分鐘，都是 `concurrencyPolicy: Forbid`；batch 過期與上傳清理每小時） | 規格 §13；第 6.1、6.3 節 |
| 指令 | 已有：`kp-admission api`、`dispatcher`、`reconcile`（跑一次就結束，CronJob 每 5 分鐘）、`expire`（把逾期的 batch 標為過期，再清理結束滿一小時的 batch 的上傳，跑一次就結束，CronJob 每小時；要物件儲存的設定）、`set-profile`（設定 Source 要求的 projection，印出 `profile_seq`：有改變時是新的，沒改變時不變；要 `KP_PIPELINES`，有名稱不是它登記的讀取端時以 exit code 2 結束、什麼都不改，部署文件第 1 節）、`apply-adoption`（CronJob 每分鐘：套用部署設定裡的採用宣告，見部署文件第 2 節第 6 步與規格 §3；要 Temporal 與物件儲存的設定）。`enforce`（刪除判定，CronJob 每分鐘：沒有任何 handoff 紀錄可能持有的已刪除文件判定完成：刪除的 request 變成 `succeeded`、文件變成 `deleted`；要 `KP_HANDOFF_DECLARATIONS`，宣告的還原還沒套用時不判定；規格 §8）、`scan`（掃描，CronJob 每 5 分鐘：重跑沒有結果的內容、重刷與重做 Canonical Revision；規格 §9）。兩者印出各類的數量（JSON）。`declare`（交接的 CronJob，每分鐘，`concurrencyPolicy: Forbid`；規格 §7.4 Declarations）：套用 `KP_HANDOFF_DECLARATIONS`（`{"restore": N, "retire": {"<projection>": N}}`，沒有宣告時是 `{}`），推進 Knowledge Profile 的變更與宣告的 Redo，每次最多 50 秒，下一次接著做，再寫入交接的 gauge；每個套用或拒絕的宣告印一行 JSON，拒絕任何一個（`DECLARATION_STALE`、`PROFILE_NAMES_PROJECTION`、`PROJECTION_UNKNOWN`）或 Knowledge Profile 列了已退役的讀取端時以 exit code 1 結束，其餘照樣套用；`PROFILE_NAMES_PROJECTION` 的 log 行帶 `tenant_ids` 與 `source_ids`，兩個清單一樣長、第 i 項合起來是一個還指名那個讀取端的 Source（tenant 與 `source_id`）。`api`、`enforce` 與 `declare` 都讀 `KP_HANDOFF_DECLARATIONS`，沒有它時以 exit code 2 結束；它的 `restore` 大於已套用的值時，`/handoff/v1/` 回 `503`、`enforce` 不判定。`adopt` 與 `cancel-adoption` 只給本機開發與測試。`check-config`（設定檢查：不需要 `KP_ADMISSION_DATABASE_URL`，不連資料庫與物件儲存；用 `api` 啟動時的同一套檢查驗 `KP_AUTHZ_PEP_CREDENTIALS`、`KP_CREDENTIALS`、`KP_PIPELINES`、`KP_SOURCES` 與 `KP_HANDOFF_DECLARATIONS`，每個不合法的設定印出 `api` 會印的那一行，每個錯誤都帶位置與原因（部署文件第 1 節），有任何一個不合法時以 exit code 2 結束，都合法時以 0 結束、不印任何東西；前四個沒設時和 `api` 一樣當成 `{}`，`KP_HANDOFF_DECLARATIONS` 沒設算不合法；`api` 的其他設定不檢查。較早的 image 沒有這個指令，所以 CD 的 pipeline 在 Argo CD 同步之前用要上線的 image 跑它：[`deploy/check-config`](../../deploy/check-config)，部署文件第 2 節第 2 步）。一次性的動作各是 chart 的一個 Job，再跑一次不改任何東西（#541）：`apply-schema`（空的資料庫整份套用 `schema.sql`，印出 `applied`；資料表都在時什麼都不做，印出 `present`；只有一部分時 exit code 1，列出缺的；`--migration <檔名>` 改成套用 `migrations/` 裡的那一個檔，名稱不對時 exit code 2 並列出有哪些；角色要是 database 的擁有者）、`prepare-bucket`（不需要資料庫：bucket 不在就建，並設 `worker-probes/` 的 1 天生命週期規則，保留其他規則；它的憑證要能建 bucket、設生命週期）、`register-search-attributes`（不需要資料庫：把三個 Keyword search attribute 加到 `TEMPORAL_NAMESPACE`，已註冊成別的型別時 exit code 1）。三者都把結果印成一行 JSON。第一次宣告之前，部署設定要採用每個要收的格式的版本（PDF；也收 Markdown 時加上 Markdown）、CronJob 已套用，否則那個格式的每個 item 都是 `UNSUPPORTED_FORMAT`（規格 §3）。還沒有：規格 §11 的紀錄保留期（#250） | [`kp_admission/cli.py`](../../src/kp_admission/cli.py) |
| Admission DB | pilot：一個 PostgreSQL instance，放在網路磁碟的 persistent volume，不用 operator；WAL 連續歸檔，加上排程的 base backup，放到 PostgreSQL 磁碟區之外的儲存（pilot 放哪裡：#78，部署文件第 3 節）。版本要 17 以上。空的資料庫由 chart 的 schema Job（`kp-admission apply-schema`）整份套用 [`schema.sql`](../../src/kp_admission/schema.sql)：它含 0008 為止每個 migration 的結果、全部 11 個 index 與 `authz` schema，所以第一次部署不跑 migration，也不手動建 index 或 extension（部署文件第 2 節）。用哪個 migration 工具由 #78 決定。已在跑的資料庫升級時，它還沒套用的每個 migration 都要套用，順序照下面的總結：每個都用一次性的 Job 套用一次（PROD 不在 pod 裡下指令；chart 的值 `admission.jobs.migration` 寫檔名，Job 跑 `kp-admission apply-schema --migration <檔名>`，`PGOPTIONS` 帶 `lock_timeout`，逾時失敗由 Job 的 backoff 重跑。migration 檔在 image 裡，在新 image **之前**的 migration 只有新 image 帶著：同一次同步把 `admission.jobs.migrationTag` 設成新的 tag、`image.admission.tag` 不動，Job 完成後下一次同步才把 `image.admission.tag` 改成新的；在 image **之後**的（0001）等舊 pod 都停了才設。套用完就清掉 `migration`，否則每換一次 image 就再跑一次、再拿一次表鎖），執行的資料庫角色要是它改動的資料表的擁有者；每個都只短暫拿鎖，拿什麼鎖寫在它那一項，再跑一次不改任何東西。每個 migration 與新的 image（每個 `api`、`dispatcher` pod 與每個 CronJob）的先後：(a) [`0001-remove-protocol-as-built.sql`](../../src/kp_admission/migrations/0001-remove-protocol-as-built.sql)（只給 #415 之前的資料庫）在新的 image **之後**：新程式在 #415 之前的 schema 上就能跑，不讀也不寫要刪的物件；先刪掉 `feed-retention` CronJob 與 `writes-lost` Job（它們的指令已經不存在），前一版的 pod 一個都不剩之後才套用。**套用 0001 之後前一版的 image 不能再部署**：它在受理與刪除的交易裡寫 `change_feed`、在 `set-profile` 寫 `source.added`，每一筆受理與刪除都會失敗。讀取端在 `KP_PIPELINES` 裡的 `stages`、`start_deadline_s`、`update_interval_s` 等升級完成才拿掉，前一版的 `api` 少了它們不啟動。(b) [`0002-handoff-redo-seq.sql`](../../src/kp_admission/migrations/0002-handoff-redo-seq.sql)（#433）在新的 image **之前**：新的 image 會寫它加的欄位。(c) [`0003-request-a-source-sees.sql`](../../src/kp_admission/migrations/0003-request-a-source-sees.sql)（#332）在新的 image **之前**：新的 image 讀寫它加的東西：`request` 的 `final_state`、`final_at`、`projections` 與索引 `request_unsettled`、`request_by_revision`；`canonical_revision` 的索引 `canonical_revision_by_request`；`handoff_record` 的 `last_end_at`、`acknowledged_at`、`acknowledged_error`（確定是 skip 自己的錯誤時，從 `last_error` 複製過來）；`handoff_projection` 的 `ended_generations`。在 200,000 筆 request、156,334 個 Canonical Revision、100,000 筆 record 上量（PostgreSQL 17），每個語句拿鎖的時間：`ALTER TABLE request` ACCESS EXCLUSIVE 14 ms（它的 CHECK 會讀整張表）；`request` 的兩個索引 SHARE（寫入要等）14 ms 與 92 ms；`canonical_revision` 的索引 SHARE 77 ms；`handoff_projection` 與 `handoff_record` 的 `ALTER TABLE` 只改 catalog，各不到 1 ms；複製錯誤的 row lock 44 ms（5,000 筆）。整個檔案當一個字串送出就是一個交易，所有鎖拿到結束，在那裡 257 ms，時間隨資料表變大。每個 `ALTER TABLE` 先等那張表上開著的交易，之後對那張表的語句都排在它後面，所以 Job 要設 `lock_timeout`，逾時就重跑。套用 0003 之後，任何前一版 image 每條開著的連線最多失敗一次呼叫，回 `500`，由呼叫端重送，跟 0002 之後一樣（見下）：每個前一版都用 `SELECT *` 讀 `handoff_projection`，#433 之前的還用 `SELECT *` 讀 `handoff_record`；套用 0003 之後立刻換 image。0003 之後可以退回 #433 的 image 或 #433 之前的 image（0001 之後不行）：它們 handoff、request、batch、狀態、刪除、掃描與範例的測試，在用這一版 schema 建的空資料庫上都通過，這份 schema 等於 0003 之後的 schema（`test_migrations`）：#433 的 c98ef6e5，406 個通過、2 個略過；#433 之前的 e47ed298，349 個通過；都沒有失敗。這些測試不涵蓋這一版寫過的資料列。前一版不會顯示這一版只記在新欄位的東西（request 的最終狀態、skip 自己的錯誤）。退回之後再升回來：退回時在等 projection 的 request，前一版顯示 `succeeded`，升回來之後又顯示 `processing`，直到它 settle；在前一版結束的 request，顯示得跟 #332 之前結束的一樣；前一版刪掉的 Document，它的 request 不是在刪除時，而是在升回來之後第一次 settle（下一次 recompute 或 scan）時被記成 `cancelled`，時間記刪除的時間。這一版開始跑之前就刪掉的 Document 也一樣：它那時還在進行的 request，canonical 處理成功時被記成 `cancelled`；只有刪除之後才失敗的 request 顯示 `failed`，帶它存的錯誤（刪除時結束的 queued request 顯示 `failed`，帶 `DOCUMENT_DELETED`，跟 #332 之前一樣）。這樣被記成 `cancelled` 的 request 沒有 row：刪除當下的 row 讀不回來，因為刪除之後被確認的移除會清掉原本服務的內容。(d) [`0004-document-by-id.sql`](../../src/kp_admission/migrations/0004-document-by-id.sql)（#333）在新的 image 之前或之後都可以：它在 `document` 加索引 `document_by_id`（`tenant_id`、`source_id`、`document_id`、`document_uid`，含已刪除的世代），文件的紀錄與狀態、清單的每一頁都靠它讀。新的 image 沒有它也能跑，只是這些讀取每次都掃整張 `document`、清單還要排序，資料表越大越慢；有它時都是依序的 index scan（105,000 份文件、5,000 個已刪除的世代、兩個 Source：一份文件 8.2 ms 降到 0.17 ms，1,001 份的第一頁 28.9 ms 降到 6.7 ms，中間的一頁 19.6 ms 降到 5.7 ms）。前一版 image 在它上面讀的東西不變。`CREATE INDEX` 建索引期間拿 `document` 的 SHARE 鎖（讀照常；宣告、finalize、受理、刪除與 readiness 的重算要等）：50,000 份文件（13 MB）40 ms，105,000 份 79 ms，505,000 份（85 MB）420 ms（PostgreSQL 17），時間隨資料表變大。它先等寫 `document` 的開著的交易，之後的寫入都排在它後面。已經鎖住自己那份文件那一列的寫入（`FOR UPDATE` 拿 ROW SHARE，SHARE 擋不住它）會帶著那個 row lock 在它的寫入等，寫同一列的其他寫入又等它，所以 Job 的 `lock_timeout` 要遠小於一秒（比 `deadlock_timeout` 的預設 1 秒短），逾時就重跑。不用 `CONCURRENTLY`：並行建索引失敗會留下無效的索引，`IF NOT EXISTS` 之後會留著它。0004 之後可以退回前一版 image：它 handoff、request、batch、狀態、刪除、掃描與範例的測試，在用這一版 schema 建的空資料庫上都通過，2026-12-08 用 `dev` 的 4a31d7da（#458）量：976 個通過、15 個略過（比對它自己 schema 的 `test_migrations` 不算），都沒有失敗。(e) [`0005-handoff-offered-revision.sql`](../../src/kp_admission/migrations/0005-handoff-offered-revision.sql) 在新的 image **之前**：新的 image 會寫它加的欄位 `handoff_record.offered_canonical_revision_id`（讀取端最後一次拿走文件時的目標版本，request 的列靠它顯示 `taken_at`）。`ALTER TABLE` 只改 catalog，拿 `handoff_record` 的 ACCESS EXCLUSIVE 鎖：100,000 筆 record（39 MB）上 0.5 ms（五次的中位數，0.49 到 4.66 ms，PostgreSQL 17）；它先等這張表上開著的交易，之後的語句都排在它後面，所以 Job 的 `lock_timeout` 要遠小於一秒（比 `deadlock_timeout` 的預設 1 秒短），逾時就重跑。不複製任何資料：套用前最後一次被拿走的 record，要等這一版 image 的 pod 下一次拿走它，才顯示時間。前一版 image 讀 `handoff_record` 時列出欄位，在它上面不會有呼叫失敗，也可以退回：它 handoff、request、batch、狀態、刪除、掃描與範例的測試，在用這一版 schema 建的空資料庫上都通過，2026-12-08 用 `dev` 的 6e23ba03 量：1,186 個通過、15 個略過（比對它自己 schema 的 `test_migrations` 不算），都沒有失敗。兩版並存時 Source 看到什麼見規格 §13。[`0006-handoff-failed-reports.sql`](../../src/kp_admission/migrations/0006-handoff-failed-reports.sql) 也在新的 image **之前**：新的 image 會寫它在 `handoff_record` 加的四個欄位（`failed_reports`、`failed_generation`、`failed_seq`、`stopped_at`，讀取端的 `failed` 回報次數（#507 起是交付次數）與平台停止交付的時刻）。每個欄位的預設值是常數或沒有，PostgreSQL 把預設值記在 catalog，不複製任何資料；Job 照 0005 的做法設 `lock_timeout`、逾時就重跑。前一版 image 列出它讀寫的欄位，在 0006 之後的 schema 上照樣能跑，也可以退回。讀取端在 `KP_PIPELINES` 登記 `max_failed_reports` 的話，要在每個角色都換上新的 image 之後才加，退回 image 之前先拿掉：前一版的 `api` 登記裡有不認得的欄位就拒絕啟動。兩版並存或退回之後，前一版的 pod 把新版因停止交付而結清成 `failed` 的 request 顯示成 `NO_CANONICAL_REVISION`（列照記下的樣子），也會再交付已經停止的紀錄；兩版都不回 `500`（規格 §13）。[`0007-handoff-stopping-offer.sql`](../../src/kp_admission/migrations/0007-handoff-stopping-offer.sql) 也在新的 image **之前**：新的 image 會寫它在 `handoff_record` 加的一個欄位（`stopping_offer`，讀取端的最後一次交付是哪一份），沒有預設值，只改 catalog；Job 照 0005 的做法設 `lock_timeout`、逾時就重跑。前一版 image 在 0007 之後的 schema 上照樣能跑，也可以退回。升級時沒有紀錄一下子停止：交付次數從前一版記下的 `failed` 回報次數接著算。兩版並存或退回之後，前一版的 pod 照新版記下的停止，但看不到還沒記下的、沉默造成的停止：那一列可能暫時回到 `waiting`；下一次新版的 `take` 再交出這份文件並標記為最後一次，它沒有成功結束時停止；兩版都不回 `500`（規格 §13）。[`0008-handoff-kept-offer.sql`](../../src/kp_admission/migrations/0008-handoff-kept-offer.sql)（#520）也在新的 image **之前**：新的 image 讀寫它在 `handoff_record` 加的四個欄位（`kept_offer`、`kept_seq`、`kept_at`、`kept_working`，保留的交付，規格 §7.4 Kept offers）。都可以是空值或有常數預設值，只改 catalog，不複製任何資料；Job 照 0005 的做法設 `lock_timeout`、逾時就重跑。前一版 image 列出它讀的每個欄位、不寫這四個，在 0008 之後的 schema 上照樣能跑（規格 §13）。#333 沒有資料遷移：新的 image 一上線，回應裡就是 §7.1 的新值；存下的值與 `since` 由那份文件下一次重算或上線後第一次 scan 記下，`since` 是記下的時刻。在那之前，路由顯示新的 readiness 配上舊存值的 `since`；之後 `since` 變一次，readiness 不變。上線後第一次 scan 只改寫有 Canonical Revision、存的是 `not_ready` 的文件，每份各自一個交易，約 2.2 ms（強制的最壞情況：50,000 份文件先全部改成不同的存值，這一版 106 秒改寫 48,500 份，前一版 111 秒改寫 50,000 份）；比 scan 的週期長只會跳過下一次（`concurrencyPolicy: Forbid`）。退回之後反過來，前一版記回 `not_ready`。兩版並存時 scan 是一個 CronJob、跑其中一版，另一版的重算（讀取端回報、`set-profile` 之後，以及 finalize 時：前一版 finalize 時記 `not_ready`）寫它自己的值，所以這種文件存下的值與 `since` 會在 scan 與那些重算之間來回，直到只剩一版。兩版並存或退回之後，前一版的 pod 對 `GET /v1/documents/{document_id}/status` 回 `404`，對 `GET /v1/documents/{document_id}` 回紀錄與狀態合在一起的一個回應（欄位見規格 §13），清單拒絕新的 readiness 值與逗號分隔的多個值（`400`）、忽略 `needs_source_action`（回所有文件）；兩版在對方寫的資料上都不回 `500`。#334 沒有 migration，也不改 schema，退回前一版不用任何步驟：刪除的狀態在回應時從存下的 `state` 與 `terminal_at` 算出。前一版的 30 天從刪除記下算起，這一版從判定完成算起，所以記下超過 30 天、一直沒判定完成的刪除，在前一版回 `404`，換上這一版後重新出現，文件是 `deleting`、它的 request 是 `processing` 並帶 `DELETION_STALLED`；這種刪除在兩版的 `kp_admission_deletions_unenforced{reason}` 裡都已經算在內（記下 10 分鐘後的每次 `enforce`），上線前用 `SELECT count(*) FROM document d JOIN request r ON r.request_id = d.delete_request_id WHERE r.state = 'applied' AND d.deleted_at < now() - interval '30 days'` 數得出來。記下超過 30 天、判定完成還不到 30 天的刪除也會重新出現，文件是 `deleted`、它的 request 是 `succeeded`：前一版回 `404`，這一版在判定完成滿 30 天之前都查得到，用 `SELECT count(*) FROM document d JOIN request r ON r.request_id = d.delete_request_id WHERE r.state = 'enforced' AND d.deleted_at < now() - interval '30 days' AND r.terminal_at > now() - interval '30 days'` 數得出來。兩版並存時前一版的 pod 照舊回：刪除一記下就是 `deleted`；request 顯示存的名稱 `applied`、`enforced`，沒有列；`deletion` 是 `null`。兩版的 `enforce` 用同一條規則判定對方記下的刪除，兩個方向都量過，都不回 `500`（規格 §13）。所以 #433 或之後的資料庫是 0003、image；#415 或之後、#433 之前的是 0002、0003、image；#415 之前的是 0002、0003、image、0001。0004 在 image 之前或之後都可以；0005、0006、0007 與 0008 在 image 之前。#433 之前的 image 只寫它列名的欄位，在 0002 之後的 schema 上照樣能跑，所以 0002 之後可以退回 image（0001 之後不行）。但它用 `SELECT *` 讀 `handoff_record`，psycopg 一個 statement 跑過五次就 prepare：套用 0002 之後、新的 image 換完之前，前一版每條開著的連線最多失敗一次呼叫（`cached plan must not change result type`），因為那個讀取在交易裡，失敗會 rollback 並清掉那條連線 prepare 過的 statement。那次呼叫回 `500`，SDK 的 transport 會重送；失敗的 `declare` 由下一次執行接著做。套用 0002 之後立刻換 image。#433 的 image 讀 `handoff_record` 時列出欄位，讀 `handoff_projection` 時沒有（見 (c)）；這一版兩個都列出欄位，之後的 migration 在任一張加欄位都不會這樣影響它。Redo 從宣告起到團隊切換為止都算進行中。#433 之前的 image 不設也不清 `redo_seq`，在它上面宣告的 Redo 永遠不算進 `redo_pending`：升級、退回或兩版並存時有 Redo 在進行的團隊，要等 `api` 跑的是這一版才宣告一個新的 Redo：升級換版完成之後；退回之後要等 `api` 再升回這一版。平台團隊會公告 `api` 的每次升級與退回；`api` 還是前一版時，SDK 的 `get_summary` 因為回答裡沒有 `redo_pending` 而丟 `RuntimeError`。宣告之後等 `raising`、`redo_pending` 與 `reset_pending` 都歸零。`api` 要先升級，owner 才換到會讀 `redo_pending` 的 SDK（規格 §13）。PROD release 之前移到公司代管的 MongoDB | 規格 §9、§13；[#137 的交接](https://github.com/davidlinnnn/data-ingestion/issues/137#issuecomment-6983041476)；第 3 節；#239 |
| 物件儲存 | S3 相容，一個 bucket，原始檔與處理結果共用。`api` 現在要 `s3:GetObject`（finalize 用 HeadObject 確認檔案已就位）與 `s3:ListBucket` 的權限：少了 `s3:ListBucket`，storage 對不存在的物件回 `403` 而不是 `404`（[AWS HeadObject](https://docs.aws.amazon.com/AmazonS3/latest/API/API_HeadObject.html)），finalize 會一直回 `503`。上傳另外要 `s3:PutObject` 與 `s3:AbortMultipartUpload`；`expire` 的 CronJob 要 `s3:DeleteObject`、`s3:AbortMultipartUpload` 與 `s3:ListBucketMultipartUploads`。`apply-adoption` 的 CronJob 要 `s3:GetObject`、`s3:ListBucket` 與 `s3:PutObject`：它把測試頁寫到 `checks/` 底下。少了任何一項，上傳會一直回 `503`，清理則每次都把 batch 留給下一次，並以 exit code 1 結束。processing worker 要讀寫。必要的行為用 `storage_probe.py` 驗證 | 規格 §10；第 6.3、6.7 節；產品由 #57 決定 |
| Temporal | `dispatcher`、`reconcile`、`apply-adoption`、processing worker、promoter 與 `search-attributes` Job 要連得到：`TEMPORAL_ADDRESS`、`TEMPORAL_NAMESPACE`。namespace 只放這個平台的 Worker Deployment（promoter 退役不在 `profiles` 上的）；三個 search attribute 由 chart 的 Job 註冊，沒註冊時每個 workflow 都啟動不了（部署文件第 2 節「Temporal」）。`api` 不連 Temporal，所以 Temporal 停機時照常受理，outbox 裡的 request 等它恢復 | 規格 §9 |
| 路由 | Source 連得到 `/v1/`，以及 API 頁面 `/docs`、`/redoc` 和它們讀的 `/openapi.json`（2026-12-13 的裁決，取代「只開放 `/v1/`、`/openapi.json` 不對外」）。SIT 的 ingress 可以全開：全開時 `/authz/`、`/read/`、`/report/`（處理端回報狀態）、`/handoff/`（讀取端的交接，規格 §7.4）與 `/healthz` 也連得到，前四個只靠各自的 credential 擋，`/healthz` 不用 credential。PROD 關哪些路徑在 PROD 之前決定（#78）。metrics 在另一個 port，不經 ingress。上傳路徑要另外放寬 | 授權指南 §6.1；第 6.2 節 |
| Mesh sidecar | CronJob 的 pod 可能因為 sidecar 不會自己退出而無法結束：確認是否啟用 native sidecar，沒有的話關閉注入，或在結束時停止 proxy。應用程式可能比 proxy 先啟動：`api` 會自行重連資料庫；`dispatcher` 啟動時連不上資料庫，或執行中斷了資料庫連線，會結束，由 Kubernetes 重啟。`dispatcher` 連不上 Temporal 不會結束，outbox 的 request 等它恢復。`api` 收到 SIGTERM 會先處理完進行中的 request，結束碼是 143 | [#78 的交接](https://github.com/davidlinnnn/data-ingestion/issues/78#issuecomment-6854292201)；第 6.2 節 |
| 設定 | 環境變數。每個角色都要 `KP_ADMISSION_DATABASE_URL`，缺了就以 exit code 2 結束；`check-config`、`prepare-bucket` 與 `register-search-attributes` 例外，它們不需要也不連資料庫。`api` 另外必填：`KP_AUTHZ_PROVIDER=allow-all`、`KP_DEPLOYMENT=pilot`、`KP_ADMISSION_PUBLIC_URL`（Source 經 ingress 呼叫的 https origin，例如 `https://kp.example`；`uploads[].url` 用它組成，不依賴 ingress 轉送的 header。只接受 `https`、不帶路徑，DEV 也一樣），以及物件儲存的 `KP_S3_ENDPOINT`、`KP_S3_BUCKET`、`AWS_ACCESS_KEY_ID`、`AWS_SECRET_ACCESS_KEY`，以及 `KP_HANDOFF_DECLARATIONS`（還原與退役的宣告；沒宣告過填 `{}`）；缺一個就不啟動。`enforce` 與 `declare` 也必填 `KP_HANDOFF_DECLARATIONS`。`api` 的其他設定：`KP_CREDENTIALS`（每個 Source credential 的 SHA-256 與權限）、`KP_AUTHZ_PEP_CREDENTIALS`（讀取端的憑證）、`KP_PIPELINES`（回報者憑證的 SHA-256 與它登記的 pipeline；沒設時 `api` 照常啟動，但每筆回報都是 `401`，規格 §7.3）、`KP_SOURCES`（每個 Source 的排序方式與預設 Resource）、`KP_MAX_FILE_SIZE`（bytes；預設是規格 §11 的 50 MB 上限，程式用 50 × 2²⁰ bytes）、`KP_PAUSE_BACKLOG`、`KP_ADMISSION_API_PORT`（預設 8080）、`AWS_REGION`（預設 `us-east-1`）。`expire` 也要物件儲存的四個設定。canonical processing 的 orchestration worker 另外要 `KP_ADMISSION_URL`（`api` 的叢集內位址）與 `KP_ADMISSION_TOKEN`（回報用的憑證，從 Secret 掛載）；worker 的其他設定與 reference projection 的設定在部署文件第 2 節「平台的設定」。chart 從部署設定產生這些環境變數（[`values.yaml`](../../deploy/knowledge-platform/values.yaml) 每個值有一行說明）。改了要重啟 pod；chart 在 ConfigMap 變了時替 `api` 與 `dispatcher` 換 pod | 部署文件第 4.1 節；[`kp_admission/cli.py`](../../src/kp_admission/cli.py) |
| 健康檢查、metrics、log | `api` 的 `GET /healthz` 用 HTTP probe，並用 `--metrics-port` 開 metrics；`dispatcher` 沒有健康檢查端點，用 `--metrics-port` 開自己的 metrics（#189）。#189 之前的 image 遇到 `dispatcher --metrics-port` 以 exit code 2 結束：先換 image 再加參數，回滾到較早的 image 之前先拿掉。log 是 JSON、寫到 stderr，`api` 的每一行帶 `trace_id` | 部署文件第 4.2、4.5 節；第 6.4 節 |
| 上線前的驗證 | pilot 前跑叢集層驗證：資料庫故障三案、終止 pod、Temporal 停機、容量 | 第 6.6 節；規格 §13；#99 |

### 6.1 Admission API

- 上傳端點串流處理：每收到一段（8 MiB）就以分段上傳寫入 storage，同時累計 SHA-256 與 bytes；超過宣告大小立即中斷。每個上傳佔用的記憶體是一段的大小，與檔案大小無關；同時 20 個上傳約 160 MiB。
- 上傳與控制 API 同一個 `api` 角色、同一個 image。固定 2 個副本，不用 HPA（2026-11-13 起，依公司慣例，見規格 §13）；server 用 async 框架（FastAPI），每個副本一個 uvicorn worker，慢連線不阻塞其他 request。寫入 storage 的 boto3 是同步呼叫，要放到執行緒執行，否則會卡住同一個副本的所有 request。之後若要隔離上傳流量，把上傳路徑拆成獨立 Deployment，契約不變。

### 6.2 Ingress

ingress-nginx 的預設值是為小 request 設的，上傳路徑要另外設定；公司的 ingress 不一定是 nginx，但同類設定都有，由 #78 定值。

| 設定 | ingress-nginx 預設 | 上傳路徑需要 |
|---|---|---|
| `proxy-body-size` | 1m | 不小於單檔上限，或對上傳路徑不設限。上限預設是 50 × 2²⁰ = 52,428,800 bytes；設成 50,000,000 會擋掉平台已經接受宣告的檔案 |
| `proxy-request-buffering` | on | off：直接轉送，不先把整個 body 收在 ingress |
| `proxy-read-timeout`、`proxy-send-timeout` | 60 秒 | 放寬到幾分鐘；50 MB 在 10 Mbps 約需 40 秒 |

pod 帶 mesh sidecar 時，body 上限、不先緩衝與 timeout 在 sidecar 那一層也要成立，同樣由 #78 定值。

另外兩件事在 ingress 與 sidecar 都要成立：

- 上傳的 `Content-Length` 要原樣送到 `api`。中間的 proxy 把 body 改成 chunked 的話，每個上傳都會得到 `411`。
- 不要改寫路徑。檔案的 `path` 會帶 `%2F`、空白與非 ASCII 字元的編碼（Resource 的 key 只有英文字母、數字、`-` 與 `_`，不用編碼）；平台的路由接受解碼後的 `/`，所以 proxy 解不解碼都可以，但不能合併重複的斜線或刪掉路徑的段落。

### 6.3 未受理的檔案與清理

- 每小時的 CronJob 清除兩種殘留（規格 §6.2、§13）：沒建立 Source Revision 的 item 所上傳的物件（被拒、過期，或 finalize 時內容和最新版相同），以及沒完成的分段上傳。已受理 item 的物件不刪。
- 只處理 finalize 或過期已滿 1 小時的 batch，讓當時還在傳的上傳先結束；目標是 batch 結束後 2 小時內清完（規格 §11，未量測）。
- 清理用資料庫紀錄算出完整的 key，逐一刪除與中止，不靠 storage 的 lifecycle 規則，也不靠列出前綴：AIStor 不支援中止未完成上傳的 lifecycle 動作，列出未完成的上傳時要給完整的物件名稱（[AIStor S3 API compatibility](https://docs.min.io/aistor/developers/s3-api-compatibility/)）。
- 容量估算：未受理的檔案和已受理的在同一個 bucket，最多保存到過期後 2 小時，一次 burst 約 10 GB。這是正常情況的估算，不是上限：上限取決於每個 Source 能同時開啟的 batch 數，這個值還沒定（規格 §11）。

### 6.4 指標與告警

- 上傳 request 數與結果分布（`204`、`400`、`422`、`409`、中斷）、bytes、上傳時長分布、同時上傳數。
- 等待清理的 batch 數與清理數；上傳失敗率與等待清理的 batch 數設告警。
- 採用宣告（#261）：`apply-adoption` 每次執行把結果寫進資料庫，`api` 每 15 秒量成 `kp_admission_adoption_runs`（依 media type、結果、原因累計的執行次數）、`kp_admission_adoption_status`（每個 media type 最近一次的結果與原因為 1）與 `kp_admission_adoption_status_seconds`（這個結果持續了多久，原因換了不重算）。被拒絕與等確認點太久的告警用這些（#78）。
- 派送與 reconciler（#189）：見部署文件第 2 節「維運上要知道的幾件事」與規格 §9。
- 這些併入 #78 的可觀測性清單；量測在 #99。

### 6.5 安全

- 只走 TLS；credential 與上傳 body 不進 log（資料安全文件 D3）。
- 檔案型別不看副檔名，也不看 `Content-Type`，看檔案的 bytes。平台偵測得到的六種型別（`application/pdf`、`image/png`、`image/jpeg`、`image/gif`、`image/webp`、`image/tiff`）必須和宣告相同；偵測不到的型別（例如 `text/markdown`）以宣告為準，除非檔案開頭是偵測得到的型別（規格 §5.2，2026-11-19 使用者裁決）。所以宣告 `image/jpg` 的 JPEG 會被拒，要宣告 `image/jpeg`；開頭是 `%PDF-` 的純文字檔也會被拒。主檔的 media type 決定走哪個 Processing Profile，沒有特徵的格式就照 Source 的宣告走。
- 文件內容的惡意 payload 與有害內容篩檢屬 #107、#108 的範圍，在受理後的 workflow 裡做，不在上傳端點。

### 6.6 驗證

#99 的叢集層驗證加上：PROD burst 經上傳路徑；上傳進行中殺掉 API pod，client 重送後無殘留、無重複；ingress 設定在單檔上限與慢線路下成立。

### 6.7 Storage 行為的依據（#184，2026-11-11）

設計依賴的行為都列在「必要」；公司的 storage 用 [`storage_probe.py`](../validation/184/storage_probe.py) 重跑，缺一項就不能用（#137）。本機實測的三套是 RustFS 1.0.4、MinIO 社群版 RELEASE.2025-09-07、SeaweedFS 4.50。

| | 行為 | 官方文件 | RustFS | MinIO | SeaweedFS |
|---|---|---|---|---|---|
| 必要 | 分段上傳在完成之前，物件查不到也列不出來 | — | 是 | 是 | 是 |
| 必要 | 未完成的上傳用完整的 key 列得出來 | [ListMultipartUploads](https://docs.aws.amazon.com/AmazonS3/latest/API/API_ListMultipartUploads.html) | 是 | 是 | 是 |
| 必要 | 中止的上傳不能再完成，也不留物件 | — | 是 | 是 | 是 |
| 必要 | 刪除不存在的 key 回成功 | — | 是 | 是 | 是 |
| 不依賴 | 未完成的上傳用資料夾前綴列得出來 | [AIStor](https://docs.min.io/aistor/developers/s3-api-compatibility/)：要給完整的物件名稱 | 是 | 否 | 是 |
| 不依賴 | 完成分段上傳時帶 `If-None-Match: *`，key 已存在就回 `412` | [AWS conditional writes](https://docs.aws.amazon.com/AmazonS3/latest/userguide/conditional-writes.html) | 是 | 是 | 是 |
| 不依賴 | `CopyObject` 帶 `If-None-Match: *`，目的 key 已存在就回 `412` | [CopyObject](https://docs.aws.amazon.com/AmazonS3/latest/API/API_CopyObject.html)（AWS 自 [2025-10-29](https://aws.amazon.com/about-aws/whats-new/2025/10/amazon-s3-conditional-write-functionality-copy-operations/) 起）；AIStor 列為支援 | 是 | 否：回 `200` 並覆蓋 | 是 |

- 儲存端複製和「不覆蓋既有物件」能不能同時成立，要看產品和版本；不支援的實作不報錯，直接覆蓋。這是上傳改成直接就位、finalize 不複製的原因之一（[ADR-0012](../adr/0012-uploads-written-at-custody-key.md)）。
- 一般 bucket 沒有原子的搬移，搬移就是先複製再刪除（[AWS：複製、搬移、改名物件](https://docs.aws.amazon.com/AmazonS3/latest/userguide/copy-object.html)）。
- 未完成的分段會一直佔空間，到期規則刪不掉，AWS 建議用 lifecycle 規則中止（[AWS](https://docs.aws.amazon.com/AmazonS3/latest/userguide/mpu-abort-incomplete-mpu-lifecycle-config.html)）；AIStor 不支援這個 lifecycle 動作，所以由第 6.3 節的 CronJob 中止。
- 上表是上傳路徑的行為。處理端另外依賴單一物件的 `PutObject` 帶 `If-None-Match: *`，key 已存在回 `412`（[`object_store.py`](../../src/kp_canonicalization/ports/object_store.py)），不支援的話 worker 不啟動；`storage_probe.py` 不驗這一項（它只把分段上傳的版本當選用項目探測），所以由 `tests/ports/test_object_store_contract.py` 驗證（部署文件第 3 節）。

### 6.8 設定值的格式

搬到部署文件第 1 節：`knowledge-platform-chart` 的 `docs/operations/knowledge-platform-deployment.md`（#573）。

### 6.9 第一次部署的順序與驗收

搬到部署文件第 2 節：`knowledge-platform-chart` 的 `docs/operations/knowledge-platform-deployment.md`（#573）。

### 6.10 pilot 自建的 PostgreSQL 與 MinIO

搬到部署文件第 3 節：`knowledge-platform-chart` 的 `docs/operations/knowledge-platform-deployment.md`（#573）。

## 7. 未決事項與變更紀錄

### 7.1 未決

| 事項 | 影響 | 負責 |
|---|---|---|
| pull 路徑 | 等有「檔案已在公司核准 storage」的具體來源再開 | #96 之後另開票 |
| Temporal 連線的 TLS 與驗證 | `dispatcher`、`reconcile`、`apply-adoption`、worker、promoter 與 `search-attributes` Job 目前只讀 `TEMPORAL_ADDRESS` 與 `TEMPORAL_NAMESPACE`，連線不加密也不帶憑證。部署的 Temporal 要求其中之一時，要先加設定與程式 | #78 |
| PostgreSQL 的備份工具、排程與還原程序 | 規格 §9 只定了目標：WAL 連續歸檔，磁碟區毀損時最多遺失約一分鐘內受理的 request。做法與演練還沒定。還原與遺失已回應寫入的 failover 都宣告為平台資料庫的還原：`KP_HANDOFF_DECLARATIONS` 的 `restore`（規格 §7.4，已實作），#78 的 runbook 在 `api` 於還原後的資料庫啟動之前提高這個數字。宣告的還原套用之前刪除判定不進行，這是還原之後唯一讓刪除判定停下的條件 | #78、#99 |
| 大檔案的續傳 | 5 GB 以上才需要；可以用新增的端點加上，不破壞既有 client（第 7.4 節） | 不在第一版 |
| 公司的 ingress 產品與設定值 | 第 6.2 節的數值 | #78 |
| Source 讀 Canonical 內容的負載 | 每個圖的讀取在 `api` 上約 90 到 110 MiB，和受理、交接共用同樣的 pod；沒有併發上限，也不回 `429`。資料安全文件 E3 的限速依使用者計，pilot 的讀取沒有使用者身分（規格 §5.9） | #78 |
| `KP_ADMISSION_PUBLIC_URL` 的值 | `api` 用它組 `uploads[].url`（規格 §5.1），必填，不依賴 ingress 轉送的 header；值是 ingress 的對外 origin。驗收：經 ingress 宣告，回應的 `url` 是對外網址 | #78 |
| pilot 的物件儲存沒有冗餘 | 使用者 2026-11-23 裁決接受這個風險：MinIO 遺失已受理的內容時，平台沒有第二份，也沒有自動的修復。Source 要刪除文件後重交，`document_id` 不變，`document_uid` 會換掉，全部重新處理；同樣內容直接重交沒有用（回 `unchanged`）。PROD 用公司的託管儲存服務，不適用（[設計結果](knowledge-platform-canonical-persistence.md)第 7 節） | pilot 的 MinIO 怎麼部署：部署文件第 3 節，未定的部分：#78；不用 Source 動手的修復：#269，PROD 上線前 |
| 資料庫還原之後 | 資料庫從備份還原後，遺失區間的請求（包含刪除）要請 Source 重送；`/read/v1/` 與 `/v1/` 都照常回應（使用者 2026-12-07 裁決）。在 Source 重送之前，遺失區間裡被刪除的文件又存在：宣告的還原套用之後它會再交給讀取端、又查得到，直到重送的刪除被套用。宣告的還原套用之前，交接的路由 `/handoff/v1/` 回 `503`（規格 §7.4，已實作）。通知 Source 與讀取端團隊的步驟還沒定（[設計結果](knowledge-platform-canonical-persistence.md)第 7.2 節） | #78 |

### 7.2 變更紀錄

| 日期 | 事件 |
|---|---|
| 2026-10-03 | #53 Q9：通用入口為平台發授權的直接上傳；signed GET 與 connector 為選用 |
| 2026-10-20 | #31 Q5：上傳 grant 為 storage 原生 presigned URL 或 SAS，一小時效期 |
| 2026-10-30 | 主管確認公司政策禁止 client 以 presigned URL 上傳；轉達 #95 |
| 2026-11-05 | 規格與設計筆記加上 superseded 註記；轉達補到 #96 |
| 2026-11-07 | 決定 push、經平台上傳端點；契約寫入規格 §5.2；本文建立 |
| 2026-11-07 | 使用者確認政策只排除 presigned URL，不限定傳輸管道；本決定的前提成立，未決事項移除 |
| 2026-11-11 | #184：上傳直接寫到 custody 的 key，不設 staging，finalize 不寫 storage（[ADR-0012](../adr/0012-uploads-written-at-custody-key.md)）；第 1.2、3、4、6.3、6.4 節改寫，新增第 6.7 節 |
| 2026-11-18 | 對齊之後的決定：Resource 由 Source 自己的 key 識別、先登記再宣告（ADR-0013，#114）；上傳與 SDK 拆到 #194；每個回應帶 `X-Trace-Id`（#204）；pilot 用 PostgreSQL，PROD release 前移到 MongoDB（#239）。新增讀者表、刪除的呼叫、第 6 節的總表與第 7.3 節。`document_id` 的例子改成符合規格 §11 的字元 |
| 2026-11-19 | 本文成為「Source 交付文件」的單一入口，標題改為文件交付指南：新增摘要、第 2.5 節（API 的獨立審查，契約不改）、quick start、欄位表、`readiness` 的說明、第 7.4 節（大檔案的評估）。#96 已合併，第 5、6、7.3 節跟著更新。規格 §5.1 寫明必填欄位與 `uploaded_by`，並要求 client 照 `uploads[]` 的 `url` 上傳。`metadata` 讀者可見（2026-10-31 的裁決）補進規格 §6.5、設計筆記與 `CONTEXT.md` |
| 2026-11-19 | #194：上傳端點、上傳清理與最小 SDK 實作完成。上傳中 storage 無法回應定為 `503 UNAVAILABLE`（規格 §5.2 補上一列）；`uploads[].url` 改用 `KP_ADMISSION_PUBLIC_URL` 組成；media type 的偵測規則補進規格 §5.2 與第 6.5 節。第 7.1 節移除 storage 那一列，對外網址那一列改成 #78 要給的設定值；第 5.5、6 節跟著更新。獨立審查之後：規格 §5.1 寫明 `url` 用平台的對外 origin（部署設定），§5.2 列出偵測的六種型別、`503` 那一列涵蓋資料庫並註明檔案可能已就位，§3 的 `batch` 加上 `cleaned_at`，§13 改為引用 §6.2；本文第 6 節的 S3 權限按角色列出 |
| 2026-11-20 | #97：canonical processing 的回報接收與狀態查詢實作完成（PR #253）。#97 在開工前拆開：Canonical Acceptance 的記錄（#251）另外實作。第 5 節寫明平台原因失敗的訊息是固定句子；第 6 節補上 `/report/`、`KP_PIPELINES` 與 worker 的兩個設定；第 7.3 節更新，保留期的票是 #250 |
| 2026-11-20 | 補上讓 Source 開發者與 DevOps 只讀本文就能串接的內容：第 4.3 節（三種狀態與受理後平台做的事）、第 5.2 節的查詢改寫（用 request 的 `state` 判斷結果，各種結果該怎麼處理）、第 5.3 節 item 被拒的原因表、第 5.6 節（每個呼叫的 request 與回應欄位）、第 6.8 節（四個 JSON 設定的格式）、第 6.9 節（部署順序、驗收與常見現象）。回應的欄位對 `dev` 上的 `api` 實際跑過一次核對。另外請兩個只讀本文的獨立讀者試做：一個照本文寫出 client，對真的 `api`、資料庫與物件儲存跑過 8 個情境；一個照本文寫出部署計畫。兩者回報的缺口已補上。契約不變 |
| 2026-11-20 | #258：版本較大、檔案都相同的重送不再處理一次，和版本相同、內容相同一樣走規格 §6.4（`unchanged`、`queued` 或平台失敗後的重試），並把新的版本記成最新版的 `source_version`。原本回 `declared`、`uploads: []`，finalize 後重新處理整份文件；這是規格 §6.3 漏掉的組合（設計筆記的裁決同日補上）。第 5.2 節的 `source_version`、`declared`、`unchanged`，第 5.3 節的 `STALE_SOURCE_VERSION`，與第 5.6 節的 `latest`、`serving`、`attention` 跟著改；規格 §3、§6.3、§6.4 與 `CONTEXT.md` 的 Source Revision 條目一起更新 |
| 2026-11-22 | 第 7.3 節跟上 2026-11-22 的票：#251 可以開始（#57 定了受理點），新增宣告式採用（#261），#98 改等 #251、#260、#261。第 6.9 節寫明 PROD 不能由人進 pod 下指令 |
| 2026-11-22 | #251：Canonical Acceptance 的記錄實作完成：成功的 request 帶 candidate 時記下 Canonical Revision、Source Revision 改成 `accepted`，較新的成為目前版本（規格 §3）；文件已刪除、沒有 candidate、版本已作廢時不形成接受（規格 §5.5）。第 5 節的現況改成等 #81 與 #127，第 5.6 節補上 `details`，第 6.9 節補上部署順序，第 7.3 節更新 |
| 2026-11-23 | #57 結案（Canonical 的保存與處理產物的歸屬）：第 7.1 節新增兩項，pilot 的物件儲存沒有冗餘、資料庫還原之後的放行；第 7.3 節新增 Canonical 內容的讀取（#268）與清除已刪除文件的物件（#267） |
| 2026-11-23 | #261：宣告式採用實作完成：採用寫在部署設定，由 `apply-adoption` 的 CronJob 在確認點（五條 queue、測試 workflow 的結果）之後套用（規格 §3）。第 6 節的角色、指令與設定，第 6.9 節第 7 步與常見現象，第 7.3 節更新 |
| 2026-11-24 | #81：處理端交出 Canonical 內容與 candidate，成功的 request 形成 Canonical Acceptance。新的 Contract 文件「Canonical 內容規格」；驗證沒過的兩個原因碼；採用的確認點要求 candidate。第 5 節開頭、第 6.9 節第 3 步與第 7.3 節更新 |
| 2026-11-24 | #98：刪除、重送與掃描實作完成。`DELETE /v1/documents/{document_id}` 在呼叫的 transaction 裡套用刪除，回 `applied`（規格 §5.8 原本寫 `received`；ADR-0014 之後兩者之間沒有事要做），還沒開始的 request 以 `DOCUMENT_DELETED` 結束；CronJob `enforce` 判定 `enforced`（規格 §8）。不可重試的失敗用相同內容重送回 `unchanged`，被拒絕與不可重試的失敗之後的相同內容重送不扣配額（規格 §6.4）。CronJob `scan` 取代 redrive 與 refresh 的指令：重跑沒有結果的內容、重刷範圍內與作廢版本做的 Canonical Revision（規格 §9）；作廢版本的 request 以 `VERSION_WITHDRAWN` 結束。交件暫停只算 Source 交的 request。第 5 節開頭、第 5.2、5.6、6 節與第 7.1、7.3 節更新 |
| 2026-11-24 | #127：consumer SDK（`kp_sdk.projection`）與 reference projection（`kp-reference-projection`）實作完成。部署單位由 #78 定。第 5 節開頭、第 5.2、6.9 與 7.3 節更新 |
| 2026-11-24 | #268：Canonical 內容的讀取實作完成：讀取端依確切的 revision 讀內容物件與它清單列出的產物（規格 §5.9），回應帶紀錄的 SHA-256、大小與 Source Revision 建立的時間。reference projection 現在等的只剩部署單位（#78）。第 5 節開頭與 Quick start、第 5.2、6.9 與 7.3 節更新 |
| 2026-11-24 | #279：reference projection 的查詢端點實作完成：第二個 process `kp-reference-projection-query`，做關鍵字搜尋，先用 `list_resources` 的所有頁限定範圍，沒有判定就不給內容；結果帶 `document_uid`、served Source Revision 與它的時間、stale 旗標，支援 `latest_only`；`disputed` 的公式與表格不進片段。從刪除寫入到查不到約 1 秒（規格 §8）。第 7.3 節更新 |
| 2026-12-03 | ADR-0017：Source 看到的 request 與文件狀態重新定義（第 4.3 節開頭的摘要）。規格已改寫，尚未實作；本文的改寫是 #335 |
| 2026-12-05 | #343：第二個 profile family 的 admission 這一側：workflow type 是採用版本的 family（`markdown@1` 啟動 `markdown`）；`adoption` 項目可寫 `queues`，確認點等這些 queue，沒寫時是五條；Markdown 的測試檔是一份 `.md` 加一張 PNG 附件（規格 §3、§10）。第 6.9 節第 7 步更新 |
| 2026-12-05 | 使用者：pilot 的 MinIO 與 PostgreSQL 一樣由平台團隊自己部署，不用公司中央託管的服務。新增第 6.10 節，列出部署前的清單；MinIO 社群版只發原始碼，image 待決定 |
| 2026-12-06 | #389：處理時間隨文件大小成長，大文件不適用「大約 25 分鐘」；摘要的 chunk 持續完成時 canonical processing 回報進度，兩個 overdue 指標改看 request 自己的預算（`due_at`，規格 §7.3、§9） |
| 2026-12-06 | #396：摘要的 overview 執行時也回報進度；摘要預算改成請求輪數的上限、每個請求 4.3 秒（由 #375 實測的延遲推得），20 MB 的純文字 Markdown 預算 4.1 到 11.1 小時，輪詢留 15 小時（規格 §7.3、§9） |
| 2026-12-06 | #402：使用者把 Markdown `main` 的上限從 20 MB 改成 5 MB（5 × 2²⁰ bytes）；處理時間的例子改成 5 MB：摘要預算常見形狀 1.1 到 2.9 小時、找到的最壞 6.4 小時，`due_at` 在摘要開始後 1.4 到 3.8 小時、最壞 8.4 小時，輪詢留 10 小時（規格 §7.3、§9） |
| 2026-12-06 | #401：摘要的 overview 在最後的 reduce 前多一個 guide 請求，第一句被刪時再要一句主題句；5 MB 的例子重算：摘要預算常見形狀 1.1 到 3.0 小時、找到的最壞 6.5 小時，`due_at` 在摘要開始後 1.4 到 4.0 小時、最壞 8.6 小時，輪詢仍留 10 小時（規格 §7.3、§9） |
| 2026-12-07 | #414：`readiness` 與 `serving` 讀讀取端的 handoff 紀錄，新加入的讀取端立刻計入；`attention` 只列 canonical 的項目；reference projection 改用 handoff；還原的宣告已實作，是還原後唯一讓刪除判定停下的條件。第 4.3 節的狀態表、第 5 節開頭與 Quick start 的表、第 5.2 節、第 5.6 節的 `serving` 與 `attention` 兩列、第 6 節的角色表（「指令」一列）、第 6.8、6.9 節、第 7.1 節的兩列與第 7.3 節（標題的日期與兩列）更新 |
| 2026-12-07 | #415：讀取端只經 `/handoff/v1/` 與平台交接，`/read/v1/` 只有 Canonical 內容的讀取；已有的資料庫照第 6.9 節第 1 步升級（第 6、6.9、7.3 節） |
| 2026-12-07 | 使用者裁決：資料庫還原之後 `/read/v1/` 不關，遺失區間的刪除由 Source 重送（第 7.1 節；規格 §5.9；設計結果第 7.2 節） |
| 2026-12-07 | #355：第 5.2 節寫明 Markdown 用真模型驗證到的大小（1.0 MB，#421）；更大到 5 MB 只用替身的摘要服務跑過 |
| 2026-12-07 | #450：使用者裁決 `title` 最多 1024 個字元、`source_url` 最多 2048 個字元，超過的 item 在宣告時以 `INVALID_ARGUMENT` 被拒，相同內容的重送也一樣；之前存下的值維持原樣，上限生效時還開著的 batch 裡宣告的值照樣寫入（第 5.2 節的欄位表、第 5.3 節 item 被拒的原因表、第 5.4 節；規格 §5.1、§6.1、§6.5、§11、§12） |
| 2026-12-07 | #451：使用者裁決一個 item 最多 1,000 個檔案（`main` 與附件合計）；超過的 item 在宣告時以新的原因 `TOO_MANY_FILES` 被拒；使用者另裁決一個 item 的檔案清單（`files`）有大小上限（1,000,000 bytes，量法見第 5.4 節），超過的以新的原因 `FILE_LIST_TOO_LARGE` 被拒。兩者都只拒那一個 item，同一個宣告的其他 item 不受影響，相同內容的重送也檢查。第 5.2 節的 `files`、`path`、`media_type`，第 5.3 節的原因表與第 5.4 節更新（規格 §5.1、§6.1、§11、§12） |
| 2026-12-07 | #455：使用者裁決 `metadata` 的值可以是任何 JSON 值，巢狀的 object 也可以，取代「字串 map」與每個值 512 個字元的上限；最多 8 層陣列與 object；整數在 64 位元有號整數的範圍內，更長的數字以字串送。主線另外定下：數字必須是有限值；字串與 key 不能含 U+0000 或單獨的 surrogate；8 KB 以存下的形式計算（數字寫成完整的位數）。之前送得過的 `metadata` 都還送得過，Source 不用改。item 任何一個欄位裡的字串或 key 含 U+0000 或單獨的 surrogate，item 以 `INVALID_ARGUMENT` 被拒，不再讓整個 request 得到 `500`；檔案的 `path` 或 `media_type` 含單獨的 surrogate 仍是整個 request 得到 `400`；`document_id` 含它們的 item 回空字串的 `document_id`。部署前送過、`metadata` 含非有限數字（`NaN`、`Infinity`、`-Infinity`、`1e400`）或超過 8 層的 body，部署後以同一個 `Idempotency-Key` 重送，算作另一個 body，得到 `422 IDEMPOTENCY_KEY_REUSED`。改動在第 5.2 節的欄位表、第 5.3 節 item 被拒的原因表、第 5.4 節、第 5.6 節；規格 §3、§5.1、§6.1、§6.5、§11、§12 |
| 2026-12-08 | #333：文件的兩個路由已實作：`GET /v1/documents/{document_id}` 回紀錄，`GET /v1/documents/{document_id}/status` 回狀態（`canonical`、`serving`、`latest`）；`readiness` 的新值 `canonical_ready` 與 `partially_ready`；紀錄路由不再回 `since`、`latest`、`serving`、`details`（移到 `/status`），`attention`、`deleted_at`、`latest.source_revision_id`、`serving[].source_revision_id` 拿掉；清單的 `readiness` 可帶多個值，多了 `needs_source_action`。migration 0004 加一個索引，在 image 之前或之後套用（第 4.3 節開頭、第 5 節開頭與快速開始、第 5.2 節的例子與 readiness 表、第 5.6 節查文件的註記、第 6.9 節第 1 與第 8 步與它在第 6 節、第 6.10 節的副本、第 6.9 節驗收與排錯的表、第 7.3 節；規格 §5.6、§5.7、§7.1、§13） |
| 2026-12-08 | #334：刪除的狀態已實作：`DELETE` 回 `processing`，刪除的 request 是 `processing` → `succeeded`（取代 `applied` 與 `enforced`），每個讀取端一列（`waiting` 或 `removed`），記下刪除 10 分鐘後還沒 `succeeded` 時帶 `DELETION_STALLED`；文件是 `deleting` 直到判定完成，之後是 `deleted`，`since` 是判定的時刻；文件狀態的 `deletion` 摘要 delete request；刪除的文件與它的 request 都是判定完成滿 30 天後才回 `404`，還沒判定的不會過期。沒有 migration（第 4.3、5.2、5.6、6、6.9、7.3 節，第 4.3 與 5.2 節的 readiness 表加上 `deleting`；規格 §5.5、§5.6、§5.8、§8、§11、§13） |
| 2026-12-08 | #335：本文依 ADR-0017 改寫 Source 看到的狀態：第 4.3 節的三種狀態與背景流程（`phase`、讀取端的列、`cancelled`）；第 5 節開頭與快速開始；第 5.2 節 finalize 的判斷改看 `status`（受理是 `status` 不是 `unchanged` 也不是 `rejected`：第一次 finalize 就可能是 `processing`；`unchanged` 帶 `source_revision_id`，有那一版最新的 request 時也帶 `request_id`）、誰要處理一個錯誤的規則（`error` 表由上往下）、request 的狀態與錯誤表、讀取端的列、文件的紀錄與狀態、「出問題時看哪裡」、刪除與 `DELETION_STALLED`；第 5.3 節 `409 BATCH_EXPIRED` 的 body 改成路由真正回的（沒有 `metadata`）；第 5.6 節 request、文件、清單與刪除的欄位表；第 6 節的 `enforce`、退回時的說明（加上第二種重新出現的刪除與它的計數查詢）、驗收與排錯；`purge_at` 與查得到的 30 天是兩個不同的時間；重複的 finalize 回 batch 當下的狀態。第 5 節的 JSON 範例改成真正的路由回的，由 `tests/admission/test_guide_examples.py` 核對（[驗證紀錄](../validation/335/README.md)）；規格 §4 的範例與 §5.3 的 `unchanged` 一句跟著改 |
| 2026-12-08 | #460：以 `INVALID_ARGUMENT` 被拒的 item，`error` 多一個 `metadata`：`field` 是違反規則的欄位在 item 裡的路徑，`rule` 是規格 §12 的規則代碼。`message` 改成指出欄位與規則的句子，不再是 "The item is malformed."；本文之前寫它固定不變，比對它的 client 要改成看 `reason` 與 `rule`。`field` 與 `message` 都不含 Source 送來的值。一個 item 違反好幾條時回規格 §6.1 順序上的第一條；被拒的 item 與它的 `reason` 都和之前相同。`source_version` 的種類和上一版不同（宣告與 finalize）的規則是 `SOURCE_VERSION_KIND`。規格的 `resources` 補上「非空」，平台原本就這樣檢查。在這之前被拒的 item 讀回來仍是原本的 body。第 5.3 節的原因表與新的例子、第 5.6 節的 `error` 更新（規格 §4、§5.1、§6.1、§6.2、§12、§13） |
| 2026-12-08 | #469：`process` request 的列多一個 `taken_at`：讀取端最後一次拿走這份文件（這一版或更新的一版）的時間，平台在讀取端拿走文件時記下，只給顯示用，沒有記下時是 `null`，不改變列、request 或文件的任何狀態；request 結束時跟著列定下來（第 5.2 節的列與新的例子、第 5.6 節的欄位表；規格 §5.5、§7.4）。升級要先套用 migration 0005（第 6 節的 Admission DB；規格 §13） |
| 2026-12-08 | #472：Source 讀自己文件的 Canonical 內容與產物：credential 的新權限 `read`，`/v1/` 之下六條路由（用 `document_id` 或 `document_uid`，讀目前或確切的版本），回應和讀取端的讀取相同，另外帶 `X-Canonical-Revision-Id`、`X-Document-Uid` 與產物的 `nosniff`；新的原因 `CANONICAL_NOT_READY`（第 3.2、5.1、5.2、5.3、5.6、6.8、7.3 節；規格 §2、§5.9、§12） |
| 2026-12-08 | #473：第 5.5 節寫明 SDK 從 wheel `kp-sdk` 安裝（`uv build --wheel sdk`），以及版本寫在哪裡、它呼叫的 API 版本 |
| 2026-12-08 | #473：SDK 需要 Python 3.12 以上（同一天稍早寫的是 3.11）；它的版本在 pilot release 之前不變，更新已經裝過的 wheel 要加 `--force-reinstall` |
| 2026-12-08 | #492：只有 `read` 的 credential 也能讀單一文件的紀錄與狀態（`GET /v1/documents/{document_id}` 與 `/status`），每次先對文件的 Resource 問授權，`deny` 回和不存在相同的 `404`，已刪除的文件也是；有 `submit` 的 credential 照舊，不問授權。應用先看狀態的 `canonical.state` 再讀內容，不必反覆讀到不再回 `CANONICAL_NOT_READY`（第 5.1、5.2、5.3、5.6、6.8 節；規格 §5.6、§5.9）。文件清單、request 與其他路由仍然回 `403`。`KP_CREDENTIALS` 沒有新的值，沒有升級順序；回滾到 #492 之前的 image 時，只有 `read` 的應用查紀錄與狀態會回 `403` |
| 2026-12-09 | #479：讀取端對同一版一直回報 `failed`，平台在讀取端登記的次數（預設 8）之後停止交付：那一列是 `failed` 而且是最後的答案（`retryable` 是 `false`），request 結清時是 `failed`，`error.reason` 是新的 `PROJECTION_RETRIES_EXHAUSTED`。這種 `failed` 已經有 Canonical 內容，同樣的內容再送是 `unchanged`、扣配額、不重跑（第 4.3、5.2、5.3、5.6 節；規格 §5.5、§6.4、§7.2、§12）。升級要先套用 migration 0006（第 6 節的 Admission DB；規格 §13） |
| 2026-12-09 | #475：`deleted` 的意思寫成「沒有任何讀取端還查得到它」，不是每一份副本都已實體刪除。讀取端可以先標記、最晚在回報移除後 30 天內從線上儲存實體刪除（暫定，不含備份）；資安事件的立即清除只涵蓋平台保存的部分（第 4.3、5.2 節；規格 §7.4、§8）。沒有 migration |
| 2026-12-09 | #507：讀取端拿了文件卻一直不回答（沉默），也算進讀取端登記的次數（預設 8）：同一版的第 8 次交付沒有成功結束（回報 `failed` 或沉默）時平台停止交付。最後一次是沉默的，那一列的 `error` 是平台的 `PROGRESS_STALLED`（`cause` 是 `platform`，`occurred_at` 是那次等待到期的時間）；request 一樣結清成 `failed`、`PROJECTION_RETRIES_EXHAUSTED`，最晚在下一次掃描（第 4.3、5.2 節；規格 §5.5、§7.2、§7.4）。升級要先套用 migration 0007（第 6 節的 Admission DB；規格 §13） |
| 2026-12-09 | #526：第 5 節（給 Source 開發者的使用說明）搬到英文的 [Source API 文件](../api/source-api.md)，欄位表改以程式產生的 [`openapi-v1.json`](../api/openapi-v1.json) 為準；第 5 節的 JSON 範例跟著搬過去，`tests/admission/test_guide_examples.py` 改核對那份文件。本文只留設計與部署；開頭的文件表、讀者表與摘要改指向新文件。四條路由從這天起只新增：`PUT /v1/resources/{key}`、`POST /v1/batches`、上傳的 `PUT`、finalize（規格 §4） |
| 2026-12-09 | #519：讀取端處理一版期間同一份文件又來了新版時，手上那一版照樣寫得進去（2026-12-09 的裁決，#485）：舊版先查得到、它的 request 先結清，文件是 `ready_stale`；新版的 request 繼續 `processing`，最多晚一輪；舊版那一輪逾期時新舊兩個 request 的列都帶 `PROGRESS_STALLED`（[Source API 文件](../api/source-api.md)第 6.3 節；規格 §5.5、§7.2、§7.4 Kept offers）。沒有新的狀態或欄位。實作是 #520（下一列） |
| 2026-12-10 | #520：上一列的行為已實作，部署這一版之後生效：讀取端手上那一版照樣寫入並先查得到，新版接著交付；到了讀取端登記的等待時限、由平台結束舊版那一輪時，兩個 request 的列都不帶錯誤（規格 §7.4 Kept offers、§13） |
| 2026-12-10 | #355：第 6.9 節第 7 步補上 `text/markdown` 的採用項目（帶 `queues`，`markdown@1` 沒有 d3），第 3 步寫明每個版本的 worker 是它的 profile 宣告的 queue：`paper-pdf@1` 五種、`markdown@1` 四種，每個版本要列在 `profiles`，promoter 的 image 要含它的 profile 檔。第 6 節「指令」一列與疑難排解表的 `UNSUPPORTED_FORMAT` 改成按格式。`markdown@1` 的 profile 檔隨這一列進 `dev`、還沒發布，部署已經可以採用它；發布是 #186 合併的那一次 |
| 2026-12-10 | #355：pilot 收的主檔格式是 PDF 與 Markdown（使用者 2026-12-10）。第 1.1 節與第 7.4 節原本寫「pilot 只有 PDF」的兩句跟著改；規格 §6.1 第 2 條的括號同步 |
| 2026-12-12 | #561：照盲測與 #562 預演找到的缺口補第 6.8 到 6.10 節：第 6.8 節是五個 JSON 設定，補上 `KP_HANDOFF_DECLARATIONS` 的格式；第 6.9 節第 1 步寫明探測程式對哪個 bucket、用哪組憑證跑、誰建 bucket；第 2 步與範例值的註解和「順序」一致；「Temporal」加上每個 task queue 一個 partition 與理由；第 6 步寫明確認摘要服務的文件由哪個 Source 送、怎麼收；第 9 步的表加上讀取端在跑的情況，「結果不如預期時」加上摘要服務那一列；第 6.10 節的驗收寫明 `-m s3 -rs` 與預期的結果、兩個檔留下物件的前綴 |
| 2026-12-13 | #597：對外路由的規則改了（使用者 2026-12-13 的裁決）：Source 連得到 `/v1/`、`/docs`、`/redoc` 與 `/openapi.json`；SIT 的 ingress 可以全開，全開時內部路徑只靠各自的 credential 擋；PROD 關哪些路徑在 PROD 之前決定（#78）。取代「對外只開放 `/v1/`、`/openapi.json` 不對外」（第 6 節的表）。程式沒有改 |

### 7.3 實作狀態（2026-12-10）

進度以各票為準；這張表在票結案時更新。

| 步驟 | 端點或元件 | 票 | 狀態 |
|---|---|---|---|
| 受理核心 | 受理紀錄、outbox、dispatcher、reconciler | #95 | 已完成，在 `dev` |
| 共用處理 | `trace_id`、`/healthz`、metrics、log | #204 | 已完成，在 `dev` |
| 登記 Resource | `PUT`、`GET`、`DELETE /v1/resources/{key}`，`GET /v1/resources` | #114 | 已完成，在 `dev` |
| 宣告、finalize | `POST /v1/batches`、`POST /v1/batches/{batch_id}/finalize`、`GET /v1/batches/{batch_id}`、batch 過期、採用紀錄 | #96 | 已完成，在 `dev` |
| 上傳 | `PUT /v1/batches/{batch_id}/items/{index}/files/{path}`、上傳清理、最小 SDK | #194 | 已完成，在 `dev` |
| 版本較大、檔案相同不重新處理 | 宣告與 finalize 的排序規則（規格 §6.3、§6.4） | #258 | 已完成，在 `dev` |
| 狀態查詢 | `GET /v1/requests/{request_id}`、`GET /v1/documents/{document_id}`、`GET /v1/documents`；canonical processing 的回報接收（`/report/v1/`，給叢集內的處理端） | #97 | 已完成，在 `dev` |
| Source 看到的 request | 顯示的 `state` 與 `phase`、每個讀取端的列、結清、`cancelled`、`retried_by`、掃描的結清、`PROGRESS_STALLED` 與 `NO_CANONICAL_REVISION`、batch 的 item 跟著 request、`unchanged` 的 `request_id`（ADR-0017；規格 §5.4、§5.5、§6.4、§7.2） | #332 | 已完成，在 `dev`（2026-12-07） |
| Source 看到的文件 | 文件的紀錄與 `/status` 路由、readiness 的新值 `canonical_ready` 與 `partially_ready`、清單的多值 `readiness` 與 `needs_source_action`（ADR-0017；規格 §5.6、§5.7、§7.1） | #333 | 已完成，在 `dev`（2026-12-08） |
| Source 看到的刪除 | 刪除的 request 的 `processing` 與 `succeeded`、每個讀取端的列、`DELETION_STALLED`；文件的 `deleting` 與 `deleted`、狀態的 `deletion`；30 天從判定完成算起（ADR-0017；規格 §5.5、§5.6、§5.8、§8、§11） | #334 | 已完成，在 `dev`（2026-12-08） |
| consumer SDK 與 reference projection | `kp_sdk.projection`（Canonical 內容的讀取，與查詢端的 `readable`）；`kp-reference-projection`：從 handoff 拿文件、讀內容、確認、在期限內寫入或移除、回報（#414）；查詢端點 `kp-reference-projection-query`（#279） | #127、#414、#415 | 已完成，在 `dev`；由 chart 部署（部署文件第 2 節，#541） |
| 交接紀錄的保留 | 清掉已移除文件的交接紀錄，以每個讀取端可能還原的最舊備份為界（規格 §7.4） | #264 | 未實作，pilot 之後 |
| 讀取端處理期間來了新版 | 還沒寫入的舊版交付保留到讀取端登記的等待時限為止，舊版照樣寫得進去，新版接著交付（規格 §7.4 Kept offers；[Source API 文件](../api/source-api.md)第 6.3 節） | #520 | 已完成，在 `dev`（2026-12-10） |
| Canonical Acceptance 的記錄 | `accepted`、目前的 Canonical Revision、作廢的版本、`details` 的方法版本落後 | #251 | 已完成，在 `dev` |
| Canonical 內容與 candidate | 處理端把 Processing Result 對應成 Canonical 內容、驗證、寫成每個 revision 一個的物件，在最後一筆成功回報與 workflow 結果交出 candidate（[Canonical 內容規格](knowledge-platform-canonical-content-spec.md)）；驗證沒過是 request `failed`，原因 `CANONICAL_INVALID` 或 `ARTIFACT_MISMATCH`；採用的確認點要求結果帶 candidate | #81 | 已完成，在 `dev` |
| 宣告式採用 | 採用的版本、重刷範圍與作廢的版本寫在部署設定，由 CronJob `apply-adoption` 在確認點之後套用；取代手動的 `kp-admission adopt` | #261 | 已完成，在 `dev` |
| 刪除、重送、掃描 | `DELETE /v1/documents/{document_id}` 與 CronJob `enforce`；相同內容的重送；CronJob `scan`（重跑、重刷、作廢版本的重做） | #98 | 已完成，在 `dev`；改綁 Resource 不存在，所以沒有移出的判定 |
| 保留期 | batch 與 `Idempotency-Key` 到期回 `404` 並移除紀錄 | #250 | 未實作 |
| Canonical 內容的讀取 | 讀取端依確切的 revision 讀內容與它列出的圖（`/read/v1/`，給叢集內的讀取端） | #268 | 已完成，在 `dev`（規格 §5.9）；`api` 的讀取權限由 #78 設定 |
| Source 讀 Canonical 內容 | 帶 `read` 的 credential 用 `document_id` 或 `document_uid` 讀自己文件目前或確切版本的內容與產物（`/v1/` 的六條路由，對外）；讀取前對文件的 Resource 問授權（pilot 全放行） | #472 | 已完成，在 `dev`（2026-12-08，規格 §5.9）；憑證怎麼發與 sizing 交給 #78 |
| 只有 `read` 的應用查紀錄與狀態 | 只有 `read` 的 credential 讀單一文件的紀錄與狀態，每次先對文件的 Resource 問授權 | #492 | 已完成，在 `dev`（2026-12-08，規格 §5.6） |
| 清除已刪除文件的物件 | 刪除記下 30 天後（`purge_at`），CronJob 清掉這份文件在物件儲存的全部物件；資安事件的立即清除寫在部署設定 | #267 | 未實作，可以開始；PROD 上線前要完成 |
| dispatcher 與 reconciler 的 metrics | dispatcher 的事件計數；`api` 量的派送積壓與 in-flight；`reconcile` 與 `expire` 的 gauge 與最後執行時間（規格 §9） | #189 | 已完成，在 `dev`（2026-12-09） |
| 驗證 | CI 層與叢集層 | #99 | 未實作；叢集層等 #78 |
| admission 的 image、依賴拆分 | | #207 | 未實作 |
| 部署形態、ingress 數值、告警 | pilot 的部署形態是 Helm chart（部署文件第 2 節）；ingress 的數值與告警的門檻還沒定 | #78、#541 | pilot 的部署形態已完成；其餘設計中 |
| 移到 MongoDB | | #239 | pilot 之後，PROD release 之前 |


### 7.4 大檔案（1 GB 以上）的評估（2026-11-19）

問題：之後要收 1 GB 以上的影片時，現在的契約夠不夠。結論：之後可以用新增的方式支援，現在不用改契約。下表的連線速度是假設，時間是換算，都不是量測。

| 檔案 | 100 Mbps 下傳一次 | 現在的契約 |
|---|---|---|
| 50 MB 以下 | 4 秒以內 | 可用；50 MB 是部署設定的上限（規格 §11） |
| 1 GB | 80 秒 | 調高上限，調整第 6.2 節的 ingress 與 sidecar 設定，並把 pod 的終止寬限與 sidecar 的 drain 時間拉到比上傳時間長，就可用 |
| 5 GB | 6.7 分鐘 | 勉強：斷線要整檔重傳（規格 §5.2） |
| 20 GB | 27 分鐘 | 不可用：斷在 90% 就損失 24 分鐘，而且撐不過一次部署 |

- **最先遇到的限制是「單一 request、不能續傳」**，不是 storage，也不是記憶體。依設計（#194 實作），平台寫入 storage 是分段的，每段 8 MiB，一個上傳佔的記憶體和檔案大小無關（第 6.1 節）；20 GB 是 2,385 段，低於 S3 的 10,000 段上限（[AWS](https://docs.aws.amazon.com/AmazonS3/latest/userguide/qfacts.html)）。
- **部署會切斷長時間的上傳。** pod 的終止寬限預設 30 秒（[Kubernetes](https://kubernetes.io/docs/concepts/workloads/pods/pod-lifecycle/)），Istio sidecar 的 `terminationDrainDuration` 預設 5 秒（[Istio](https://istio.io/latest/docs/reference/config/istio.mesh.v1alpha1/)）。上傳時間超過寬限的，每次部署都會被切斷重來。慢的連線現在就會遇到：50 MB 在 10 Mbps 要 40 秒；client 重送整個 `PUT` 即可（第 4.2 節），寬限的數值由 #78 定。
- **續傳可以新增。** 保留現在的 `PUT`，在宣告與 finalize 之間加分段上傳的端點，形狀和 OpenAI Uploads 的 create、add parts、complete 相同。`uploads[]` 的每一項已經有 `method` 與 `url`，整檔的 `sha256` 照舊；規格 §5.1 因此要求 client 照回應的 `url` 上傳。
- **影片當主檔還需要一個 Processing Profile**（pilot 有 PDF 與 Markdown）；這也是新增。
- **20 GB 級的檔案另有一條路**：平台去公司核准的 storage 讀檔（第 7.1 節的 pull 路徑），檔案不經過 API pod。
- 做續傳時，清理的假設要跟著改：現在假設上傳在一小時內結束（第 6.3 節）。

## 來源

- [admission 規格](knowledge-platform-admission-spec.md)、[admission 設計筆記](knowledge-platform-admission.md)、[授權指南](knowledge-platform-authorization-guide.md)、[Source handoff 設計](knowledge-platform-source-handoff.md)、[資料安全文件](knowledge-platform-data-security.md)
- [雲端實務研究](../research/attachment-handoff-cloud-practices-2026-10-02.md)、[inline 與 reference ingestion 研究](../research/document-inline-reference-ingestion-2026-10-18.md)、[CSP admission 實務研究](../research/admission-authorization-csp-practices-2026-10-20.md) §7、§8
- MinIO 官方文件：[STS](https://docs.min.io/enterprise/aistor-object-store/developers/security-token-service/)、[存取控制](https://docs.min.io/enterprise/aistor-object-store/administration/iam/access/)（頁面描述的是企業版 AIStor，公司使用的版本可能有差異）
- [ingress-nginx ConfigMap](https://kubernetes.github.io/ingress-nginx/user-guide/nginx-configuration/configmap/)、[boto3 S3 transfer](https://docs.aws.amazon.com/boto3/latest/reference/customizations/s3.html)、[OpenAI Uploads API](https://developers.openai.com/api/docs/api-reference/uploads)
