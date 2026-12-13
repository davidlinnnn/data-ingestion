# #510 設計筆記：端到端驗證流程

狀態：**使用者 2026-12-09 確認**（「Yes. Confirmed.」：§7 的三題都照建議 (a)、(a)、可以）。
實作時和本文不同的地方列在 §8；怎麼跑與結果在 [README](README.md)。
依據：`dev` `af7d2a6f`；admission 規格 §5.5、§5.6、§7.1、§7.4、§8。

## 1. 組成

```
                 ┌────────────── 啟動腳本（只在本機）──────────────┐
 驅動程式         │ PostgreSQL ×2   RustFS   Temporal dev server   │
 ├ Source ───────▶│ api   dispatcher                               │
 │  (kp_sdk)      │ 排程迴圈：enforce  declare  scan  reconcile     │
 ├ owner A ──────▶│ canonical worker：paper-pdf-1 ×5 佇列           │
 ├ owner B ──────▶│                   markdown-1 ×4 佇列            │
 └ 查詢 ─────────▶│ reference projection（puller + 查詢端點）       │
                  │ 假模型端點（VLM、摘要、d3 同一個 port）          │
                  └────────────────────────────────────────────────┘
```

- **啟動腳本** `tools/e2e/up.py`：啟動上面框內的全部，印出驅動程式要的位址與憑證（一個 JSON 檔）。
  參數 `--port-base`（預設 18500，整套用 base+0 到 base+19）與 run id。啟動前逐一檢查 port，被占用就拒絕；
  結束時只停自己記下的 PID 與自己命名的容器（`kp-e2e-<run id>-*`）。不用 8080、9100、7233。
- **驅動程式** `tools/e2e/run.py`：讀那個 JSON 檔（或公司環境手寫的同格式檔），跑情境、判定、印時間表。
- **一個指令** `tools/e2e/local`：`up` → `run` → 收掉。PDF 會跑 docling，所以整個指令包在 `scripts/heavy-lock e2e --` 裡。
- 證據與說明放 `docs/validation/510/`（README、每次跑的 `evidence-*.json`）。

### 讀取端由誰跑（要你裁決，見 §7 Q1）

建議：**owner A（逐篇）與 owner B（mini-batch）由驅動程式自己跑**，reference projection 是部署的一部分。

- 兩個範例 owner 沒有 `main`，本來就要有人寫 runner。驅動程式在自己的行程裡把 `examples/per_document.py`、
  `examples/per_resource.py` 原封不動掛上 Temporal worker（和 `tests/test_handoff_examples.py` 同一種掛法），
  只換掉它們的 store：一個可以「讓某個 Resource 的第一次寫入失敗」，一個可以「在產生時停住 N 秒」。
  情境 4、8 因此是確定的，不靠碰運氣。
- 代價：驅動程式要一個 Temporal 位址跑這兩個 workflow。本機用啟動腳本那一個（另一個 namespace）；
  到公司時可以在跑驅動程式的機器上起一個 dev server，或給它公司 Temporal 的一個 namespace。
- reference projection 要自己的 PostgreSQL 與查詢端點，公司環境本來就會部署它（#83 用它驗），所以驅動程式只需要它的查詢位址。

### 驅動程式的輸入

| 輸入 | 用途 |
|---|---|
| 平台位址 | Source 與 handoff 的呼叫 |
| Source 憑證（`submit`、`manage_relations`） | 宣告、上傳、finalize、查狀態、刪除 |
| owner A、owner B 的憑證與 projection 名稱 | handoff 與 `/read/v1/` |
| 查詢端點位址與一個查詢使用者的 token | `POST /v1/entries:search` |
| Temporal 位址與 namespace | 只給 owner A、B 的 workflow |
| 對照組的 Source 憑證（可省略，省略就不跑對照組並在輸出寫明） | §4 |

**不是驅動程式做的前置條件**（本機由啟動腳本做，公司由部署設定做）：兩種 media type 的 adoption；
`KP_PIPELINES` 與 `KP_AUTHZ_PEP_CREDENTIALS` 登記三個讀取端加一個「從不 take」的 projection；
主 Source 的 Knowledge Profile 要求三個讀取端；對照組 Source 的 Knowledge Profile 只要求那個從不 take 的 projection。

### 四個已查證、會影響做法的事實

1. **排程角色。** `deleted` 只有 `kp-admission enforce` 判定後才出現（§8，部署是每分鐘的 CronJob）。
   本機啟動腳本用迴圈跑 `enforce`、`declare`（各 5 秒）與 `scan`、`reconcile`（各 30 秒），間隔寫進輸出。
   刪除的時間因此含 `enforce` 的間隔；公司的數字會多出最多 60 秒。
2. **失敗後重新交付不是立刻。** 第 k 次連續失敗後至少等 30 秒 × 2^(k−1)（§7.4 Reports）。情境 8 最少 30 秒，這是協定，不是流程慢。
3. **本機的 https。** `api` 只接受 https 的 `KP_ADMISSION_PUBLIC_URL`，SDK 的 `Client.submit` 又拒絕不同 origin 的上傳網址，
   所以 SDK 打不到純 http 的本機 `api`。做法：驅動程式一律用 `kp_sdk.Client.submit`（owner 團隊真的會用的那條路），
   本機另給它一個 httpx transport，把那個 https origin 轉到 `127.0.0.1`（約 6 行，只在設定檔有 `local_http` 時啟用）。
   公司環境不帶這個選項，走真的 ingress。不改 `api`。
4. **d3。** repo 沒有 d3 的 HTTP 假端點，而 `paper-pdf@1` 少了 d3 的判定整個 request 會失敗。
   做法：沿用 `docs/validation/350/run.py` 的 `StandIn`（VLM 與摘要），加一條 `/v1/systemone` 路由包住 `tests/d3.system_one`。
   這樣 PDF 跑的是 repo 內建的 `paper-pdf@1`，不是拿掉 d3 的副本。Markdown 在 #355 的 profile 檔進 `dev` 之前用
   `tests/profiles/markdown-dev.yaml`（草稿），之後用內建的 `markdown@1`；輸出記下兩個 profile 檔的 sha256。

本機的 `KP_PIPELINES`：`wait_s` 60、`removal_wait_s` 60、`write_window_s` 60、`max_failed_reports` 不設（8）。
owner B 的 `Batching(size=4, window=10 秒)`：不滿 4 份的 Resource 會等 10 秒才開跑，這 10 秒算在 B 的時間裡，輸出會標明。

## 2. 一次執行送什麼

每次執行的 Resource 與 `document_id` 都帶 run id，重跑不會撞到上一次留下的資料（刪除不能復原，部署的實例會留著驅動程式送過的東西）。

| 送件 | Resource | 內容 | 用在情境 |
|---|---|---|---|
| D1-pdf、D1-md | `<run>-s1` | 各一份 | 1、2、5，之後 6（送新版）、7（刪除） |
| D3：2 份 PDF + 2 份 Markdown，一個 batch | `<run>-s3` | B 在這個 Resource 產生時每份停 5 秒 | 3、4 |
| D8-pdf、D8-md | `<run>-s8` | A 對這個 Resource 的第一次寫入失敗 | 8 |
| C1-md（對照組的 Source） | `<run>-ctl` | | 對照組 |

檔案：`src/kp_admission/check.pdf`、`check.md` + `check.png`。新版需要內容不同的第二份：Markdown 改一行字；
PDF 要再放一份小檔（約 8 KB，和 `check.pdf` 同樣方式產生，內含一個第一版沒有的詞）。共 6 次 PDF 處理。

## 3. 每個情境的判定

輪詢間隔 0.5 秒。「查」都是驅動程式用自己的輸入就讀得到的：
R = `GET /v1/requests/{id}`，S = `GET /v1/documents/{id}/status`，Q = `POST /v1/entries:search`（結果用 `document_uid` 過濾）。
每個「等到」都有期限（預設 600 秒；情境 8 另計），過期就是該情境失敗，並印出最後看到的 R 與 S。

| # | 動作 | 判定（全部成立才算過） | 什麼時候查 |
|---|---|---|---|
| 1 | `Client.submit` D1 | finalize 回 `202`，每個 item 有 `request_id`；R.`state`=`succeeded`、`terminal_at` 非空、`projections` 三列都是 `served`；S.`readiness`=`ready`、`canonical.state`=`ready`、`serving` 三列 `ready` 且 `source_version`="1"；Q 用文件裡的詞查到這個 `document_uid`，`stale`=false | 等到 R 結束後各查一次；Q 輪詢到出現 |
| 2 | （同 D1）| owner A 對 D1 的每次 `confirm` 與 `done` 都只帶 1 份（驅動程式包住 A 的 `HandoffClient` 計數）；A 的 store 有這份、`canonical_revision_id` 等於 S.`canonical.canonical_revision_id`；R 裡 A 那一列 `served` | 情境 1 結束時 |
| 3 | 一個 batch 送 D3 的 4 份 | owner B 對 `<run>-s3` 恰好 1 次 `confirm` 帶 4 份、1 次 `done` 帶 4 份（同樣由計數得到）；4 個 R 都 `succeeded`、B 那一列 `served`；4 個 S 都 `ready` | 4 個 R 都結束時 |
| 4 | （同 D3，B 停住的那段）| 在 B 回報 `done` 之前，至少一次輪詢看到：R.`state`=`processing`、`phase`=`projections`；B 那一列 `state`=`waiting`、`taken_at` 非空、`details.stage`=`generate`、`details.progress.total`=4 且 `unit`=`documents`；同一時刻 S.`canonical.state`=`ready`、`readiness` 不是 `ready` | D3 送出後一路輪詢 |
| 5 | （同 D1，從宣告到結束每 0.5 秒查 R 與 S）| 每一次看到的 (R.`state`, R.`phase`) 都在 §5.5 的表裡；順序只往前：`queued` → `processing/canonical` → `processing/projections` → `succeeded`；S.`readiness` 只往前：`not_ready` → `canonical_ready` → `partially_ready` → `ready`；S.`latest.state`、`latest.phase` 與同一輪的 R 不矛盾（只能相同或更前面一步）。**必須看到**：finalize 後第一次查 R 就是 `200`；`processing/projections`；最後 `succeeded` + `ready`。`queued`、`canonical`、`canonical_ready`、`partially_ready` 允許出現、不要求出現（假模型下可能快到看不見）| 全程 |
| 6 | D1 送 `source_version`="2" 與新內容 | 新 R `succeeded`；S.`canonical.source_version`="2"、`serving` 三列 `ready` 且 "2"；Q 查新版才有的詞：查到，`source_revision_id` 等於新 R 的、`stale`=false；Q 查只有舊版有的詞：這個 `document_uid` 沒有結果；A 的 store 是新的 `canonical_revision_id` | 新 R 結束後；Q 輪詢到換版 |
| 7 | `DELETE /v1/documents/{id}`（D1）| 回 `202`、`kind`=`delete`；刪除的 R 最後 `succeeded`、三列 `removed`；S.`readiness`=`deleted`、`deletion.state`=`succeeded`、`deletion.held_by`=[]、`canonical`=null；Q 查不到這個 `document_uid`；A 與 B 的 store 沒有這份。中途若有看到 S，只能是 `deleting` | 刪除後輪詢到 `deleted` |
| 8 | `Client.submit` D8 | **中間**：至少一次看到 R.`processing/projections`、A 那一列 `state`=`failed` 且 `error.reason` 非空、R.`state` 不是 `failed`、S.`readiness` 不是 `ready`。**之後**：A 第二次寫入成功，那一列 `served`，R `succeeded`，S `ready`；A 對這份恰好拿到 2 次 offer；從 `failed` 到第二次 `take` 的間隔 ≥ 30 秒 | 送出後一路輪詢；期限 300 秒 |

情境 1、2、5 是同一次送件的三種看法；3、4 是同一批。PDF 與 Markdown 各自判定、各自一行結果（情境 3 是混合的一行）。

### 第一次跑要確認的兩點

- 情境 8 的 `error.reason`：A 的寫入失敗會由 Temporal 重試 3 次後回報 `STEP_FAILED`，我預期是這個值，試跑時對一次再寫死。
- 情境 4 的 `details.stage`：範例回報的是 `generate`，同上。

## 4. 對照組（應該失敗的）

| 對照 | 做法 | 預期 |
|---|---|---|
| **從不 take 的讀取端** | 對照組 Source 的 Knowledge Profile 只要求一個登記了但沒有人跑的 projection；送 C1-md | canonical 完成後觀察 60 秒：R 一直是 `processing/projections`、那一列 `waiting`、`taken_at`=null；S.`readiness`=`canonical_ready`。把情境 1 的判定套在它身上必須**不過** |
| **查不到的詞** | Q 查一個不在任何文件裡的隨機字串 | 0 筆。證明情境 1、6 的「查到」不是端點什麼都回 |
| **判定本身** | 判定函式是純函式（輸入是記下來的 R、S 序列）。單元測試餵它壞的序列：`succeeded` 之後又變 `processing`、`readiness` 倒退、少了 `projections` 階段 | 每個都判不過。這個測試進 CI |

從不 take 的 projection 放在另一個 Source，是因為放在主 Source 會讓情境 7 的刪除一直停在 `deleting`。
觀察窗 60 秒遠小於它被判 `failed` 的時間（8 次 × `wait_s` 60 秒加上退避），所以窗內只會看到 `waiting`。

## 5. 時間

每個情境輸出一行，目標並列；只有三個有裁決的目標會判過或不過，檢查都是 0 ≤ t ≤ 上限。

| 段 | 從 | 到 | 來源 | 目標 |
|---|---|---|---|---|
| 受理 | `submit` 開始 | finalize 回 `202` | 驅動程式的時鐘 | 無 |
| 排隊 + 處理 | R.`created_at` | 第一次看到 `phase`=`projections` | 平台時間 → 輪詢（±0.5 秒）| 無 |
| 各讀取端回報完成 | 同上的終點 | A、B：`done` 呼叫返回（驅動程式時鐘）；reference projection：那一列第一次 `served`（輪詢）| 各一個數字 | 無 |
| 結束 | R.`created_at` | R.`terminal_at` | 兩個都是平台時間 | 無 |
| **可搜尋** | finalize 回 `202` | Q 第一次查到 | 驅動程式時鐘（±0.5 秒）| **≤ 600 秒**（#83 範圍 1，一般更新）|
| **刪除** | 刪除的 R.`created_at` | 它的 `terminal_at` | 平台時間 | **≤ 600 秒**（§8）|
| 刪除到查不到 | `DELETE` 回 `202` | Q 第一次查不到 | 驅動程式時鐘 | 無 |

- 「排隊」與「處理」從 Source 的路由分不開（`queued` → `processing` 沒有平台時間戳，只能靠輪詢看到），所以合成一段；
  `queued` 有被看到時另外印「看到 `queued` 的最後一刻」當參考。Canonical Acceptance 的時刻就是第一次看到 `projections` 階段。
- 各段不相加：「可搜尋」與「結束」是各自量的，不是上面幾段的和。
- 輸出第一行寫明：commit、模型端點是 `fake` 還是 `real`、兩個 profile 檔的 sha256、排程迴圈的間隔、B 的 batching window。
  `fake` 時在處理時間旁標「不代表公司環境」。
- **最初 20 篇 1 小時**：見 §7 Q2。

## 6. 最小試跑、放哪裡、CI

**最小試跑**（確認後的第一步，先證明骨架通再鋪開）：只啟動 Markdown 的 worker；跑 Markdown 的情境 1，加「從不 take」對照組。
要看到：情境 1 過、對照組如預期不過、結束後 `docker ps` 與 `lsof` 沒有本次的容器與 port。然後才加 PDF 與其餘情境。

**放哪裡**

| 路徑 | 內容 |
|---|---|
| `tools/e2e/up.py` | 啟動整套 |
| `tools/e2e/run.py` | 驅動程式：情境與輸出 |
| `tools/e2e/verdict.py` | 判定的純函式 |
| `tools/e2e/local` | 一個指令 |
| `tests/test_e2e_verdict.py` | 判定函式的測試（§4 第三列）|
| `docs/validation/510/README.md` | 一頁說明：本機怎麼跑、對已部署的實例怎麼跑、要哪些位址與憑證；結果與證據 |

**CI：建議不把整套放進 PR 的 CI，只放判定函式的測試。** 理由：整套要 Docker、Temporal、docling 權重與 9 個 worker 行程；
PDF 在 CI 的 CPU 上一份要以分鐘計（現有 shard 已因 docling 拆成 8 份）；情境 8 固定至少 30 秒；
而且它驗的是「一個 commit 的整條路」，適合在帶進公司前與合併主線前手動跑一次、把 commit 記進證據，不適合每個 PR 跑。

**真模型的一次**（PDF、Markdown 各一份，情境 1）：`up.py --models real`，端點與 key 從 `~/.config/kp-dev/` 讀。
跑之前我會先給估價，你同意才跑；或你決定留到公司做。

**第二個實例的示範**（驗收第 6 項）：用另一個 `--port-base` 再起一套，同一支驅動程式只換設定檔去跑情境 1。

## 7. 要你決定的

**Q1. 兩個範例 owner 由誰跑？**
- 意思：驅動程式對公司部署的實例跑時，owner A、B 是驅動程式自己帶著跑，還是先部署成服務。
- 影響誰：到公司跑端到端的人（你）要準備什麼。
- 現在的值：票寫「驅動程式只需要平台的位址與憑證（Source 的、三個讀取端的）」，沒有說誰跑。
- (a) **建議**：驅動程式自己跑 A、B（多一個 Temporal 位址）；reference projection 是部署的。情境 4、8 可以確定地觸發。
- (b) 三個都部署。驅動程式變單純，但情境 4（停住）與 8（失敗一次）要在範例 owner 上另做從外面觸發的開關，那是只為測試存在的程式。

**Q2. 「最初 20 篇、整批受理後 1 小時內全部可搜尋」在哪裡量？**
- 意思：這個目標要不要在本票的本機流程裡跑一次。
- 現在的值：#83 範圍 1 的目標；20 篇語料在 git 外面；你說公司的量測「我一次到公司做」。
- (a) **建議**：本票不量。驅動程式的情境 1 接受一個檔案清單（`--files`），到公司時指向 20 篇就能量，輸出同一張時間表。本機用假模型量 20 篇沒有意義。
- (b) 本機也用假模型跑 20 篇一次，只當流程示範（約 20 次 docling，要占 heavy-lock 一段時間）。

**Q3. CI 的結論照 §6（只放判定函式的測試，整套手動跑）可以嗎？**

其餘（§1 的四個做法、§3 的判定、§4 的對照組、§6 的最小試跑）照建議做，除非你指出要改的地方。

## 8. 實作時改掉的地方

本文其餘部分是確認當時的文字，沒有回頭改。實作與它不同的地方：

1. **檔案是驅動程式當場產生的**，不用 `check.pdf`、`check.md`：每份文件、每一版各帶一個隨機的詞，
   「查得到」「新版取代舊版」因此查的是那一版才有的詞。PDF 是一頁、有文字層的手寫 PDF；Markdown 仍附 `check.png`。
   repo 不需要多放一份 PDF。
2. **時間都從 finalize 回 `202` 起算，用驅動程式的時鐘**（§5 原本寫從 R.`created_at`）。對部署的實例跑時，
   平台與驅動程式的時鐘可能差幾秒，混用會算出負的時間。只有「結束」與「刪除」兩段兩端都是平台時間戳，照原樣。
   「各讀取端回報完成」也改從 finalize 起算：owner A 常在輪詢看到 `projections` 階段之前就回報完了。
3. **情境 3 用「先不讓 B take」湊成一批**：驅動程式先擋住 owner B 的 `take`，等 4 個 request 都進到 `projections` 階段才放行，
   B 一次拿到 4 份。原本打算只靠 `Batching` 的 window，但 PDF 比 Markdown 慢，4 份不會同時到，批次會被拆開。
   B 的 window 因此從 10 秒降到 3 秒。
4. **情境 8 的失敗在 `confirm` 之前**：A 的 store 在讀取時失敗，Temporal 重試 3 次後範例回報 `failed`（`STEP_FAILED`）。
   沒有開過寫入視窗，所以重新交付只等協定的 30 秒，不必再等視窗結束。
5. **一個指令是 `tools.e2e.up --run`**，沒有另外的 `tools/e2e/local`。
6. **`--files` 的「可搜尋」用 reference projection 那一列 `served` 判定**：外來檔案的內容驅動程式不知道，沒有詞可查。
7. **情境 8 的間隔門檻是 29 秒，不是 30**：間隔用驅動程式的時鐘量（`failed` 呼叫返回到下一次 `take` 返回），
   平台記下失敗的時刻比呼叫返回早一點，所以量到的值可能比平台算的短幾毫秒到幾十毫秒。量到的是 30.6 秒上下。
8. **情境 5 的輪詢從 finalize 返回後開始**（之前沒有 `request_id` 可查）；`latest` 只檢查「不落後於同一輪的 request、且是規格裡的狀態」，
   沒有檢查「最多領先一步」。情境 1 的「finalize 回 `202`」由 SDK 保證（不是 2xx 會丟例外），沒有另外斷言。
9. **輸出的前兩行**是平台的 `about`（commit、模型端點、profile 的 sha256、排程間隔）與驅動程式的設定（等待上限、輪詢間隔、B 的 window 與停頓）。
   對部署的實例跑時，`about` 由設定檔提供。「看到 `queued` 的最後一刻」在每列的 `queued_last_seen_s`。
10. **port 用 base+0 到 base+9**（不是到 +19）。
11. **`--models real` 讀呼叫端的環境變數**，不是直接讀 `~/.config/kp-dev/`：要用哪個端點由跑的人決定。
12. **情境 4 的停頓放在 owner B 的 handoff client 包裝裡**（「still working」之後停），不在 store：範例是在 store 之外回報進度的。
13. **假模型端點是照 `docs/validation/350/run.py` 的 `StandIn` 另寫的**（加上 d3 的路由）：那個檔案一匯入就會設定自己的 port 與環境，不能直接拿來用。
14. **對照組的「查不到的詞」放在最後查**，那時索引裡已經有這次送的文件；放在最前面的話，空的索引什麼都查不到，對照不出東西。
15. **沒有跑到的情境判失敗**：`--scenarios` 選了卻沒有結果的每一項，輸出一列 `did not run`。
16. **真模型的一次不走 `up.py --models real --scenarios 1`**，改由 `docs/validation/510/real.py` 跑：它送一篇真的論文與一份真的操作手冊（使用者 2026-12-09 指定），用 `--scenarios none --files`，產生的測試檔不會送到付費端點；PDF 用 DEV 的 profile，d3 在本機。
17. **`--files` 接受目錄**：裡面一份 `.md`，其他檔案當附件照原路徑送出，手冊的圖片才會到 VLM。

## 9. #588：時間線與過程中的情境

依據：`dev` `a5bbe6eb`。「規格」是 [admission 規格](../../design/knowledge-platform-admission-spec.md)，
「Source API」是 [Source API 文件](../../api/source-api.md)。本節的預期值都從這兩份來，寫在動手之前。

### 9.1 先核對的五點

§1 到 §8 沒有一處說過程中的情境是刻意不做的：§3 第 5 列只說 `queued`、`canonical` 這幾個快的狀態「允許出現、不要求出現」，
理由是假模型下可能快到看不見，不是排除過程中的 CRUD。所以照票做。對 `tools.e2e.run`、`tools.e2e.verdict` 核對的結果：

| # | 票上的說法 | 核對 |
|---|---|---|
| 1 | 過程中的 CRUD 沒有情境 | 成立：情境 6 等情境 1 的 request 結束、查到詞之後才送；情境 7 等情境 6 結束、舊詞查不到之後才刪；沒有重送的情境 |
| 2 | 中間狀態不一定被看到 | 成立：`verdict.path` 只在最後要求看過 `processing/projections`；其餘只檢查合法、不倒退。舊的證據檔裡 `canonical_ready` 七次看到四次 |
| 3 | 「檢索先好、wiki 還在跑」沒有明確判定 | 成立：情境 4 看 owner B 那一列 `waiting` 與進度、`canonical` 是 `ready`、`readiness` 不是 `ready`；不看檢索那一列 `served`、不要求 `partially_ready`、不看查詢 |
| 4 | owner 拿了不回報、逾時重新交付沒走過 | 成立：情境 8 的 owner 是明確回報 `failed`（在 `confirm` 之前），不是沉默 |
| 5 | Source 讀 Canonical content 不在驅動程式裡 | 成立：驅動程式的 Source 憑證只有 `submit`、`manage_relations`；owner A 讀內容走的是 projection 的 `/read/v1/`，不是 Source 的 §9 |

### 9.2 時間點怎麼控制

全部由驅動程式控制，不加產品設定、chart 的值，也不改 `examples/` 或 `src/`：

- **大的 PDF。** 情境 9、12、13 送一份 20 頁的 PDF，讓 canonical 處理持續好幾秒，驅動程式在這段時間內重送、送新版或刪除。
  時間點靠不住的地方一律前後夾住：動作前後各讀一次 request，兩次都還在 canonical（`queued` 或 `processing/canonical`）才算這個情境有發生；情境 13 更嚴，刪除前要讀到 `processing/canonical`（下表第 13 列）；
  沒夾住就判失敗（「沒有在 canonical 處理中做到」），不會因為沒發生而算過。
- **owner 包裝的三個開關**，都只對該情境自己的 Resource 生效，現有八個情境不受影響：
  - `confirm` 之前停住（情境 9、11）：owner 已經 `take`、讀完內容，還沒問 `confirm`；
  - `confirm` 回 `write` 之後停住（情境 14）：寫入時間窗開著，還沒寫；
  - 第一次 `take` 到的那份藏起來（情境 15）：向平台拿了，不交給 owner，所以沒有 `confirm`、沒有回報。
  - 停住都有上限 45 秒，小於登記的 `wait_s` 與 `write_window_s`（例子都是 60），驅動程式放行或到上限就繼續。
    **到上限才繼續的，那個情境判「沒有確立」而失敗**：owner 已經照一般的順序做下去，之後看到的樣子不能算是那個時間點的。
  - 開始時驅動程式從兩個 owner 的 `GET /handoff/v1/summary` 讀登記的 `wait_s` 與 `write_window_s`；任一個不大於 45 + 10 秒，
    用到停住的情境（9、11、14、15）不跑，各判「沒有確立」而失敗，訊息寫出那些值。
- **擋住下一次 `take`**（現有的 `closed`）：情境 11 要看到舊版先結束、新版那一列還沒被拿的那一刻，只有零點幾秒，所以那段時間先不讓 owner A 拿。

**做不到的之二：看到被刪除切斷的 canonical 處理結束。** 情境 13 刪除後，平台不取消那個 workflow，只在它結束時不接受結果
（規格 §3 Canonical Acceptance 第 3 步；本機與部署都記一次 `kp_admission_not_accepted_total{reason="document_deleted"}`）。
Source 的路由看不到它何時結束，驅動程式自己的 owner 也看不到。所以最後一次檢查等一個**上限，不是證明**：從刪除起算，
這次執行裡同一份 20 頁 PDF（情境 9 或 12）canonical 時間最長的 3 倍，至少 60 秒。這次執行沒有 9 也沒有 12（例如只跑 13）時，
這一項判「沒有確立」而失敗。

**做不到的之三：在部署的實例上看「時間窗開著時刪除不會判定完成」。** 判定完成是 `enforce` 做的，本機每 5 秒，部署是每分鐘的 CronJob；
停住不能超過 45 秒的上限。設定檔的 `about.loops_s.enforce` 有值且小於 15 秒（停住的時間）才判這一項；否則結果與證據檔記一條
「在這個實例上沒有確立」的 note，不判失敗。`held_by` 與 removal 的先後不靠 `enforce`，照判。

**做不到的：讓 `canonical_ready` 一定被抽樣到。** 它從 Canonical Acceptance 持續到第一個讀取端回報 `done`；
reference projection 是部署的一部分，每 1 秒拉一次，驅動程式管不到。改判一個不變量：**每一次讀到的 status，
`readiness` 都和同一個回應裡的 `canonical`、`serving[]` 相符**（規格 §7.1 的表：沒有 Canonical Revision 是 `not_ready`；
有，而沒有一列 `ready` 或 `stale` 是 `canonical_ready`；有些有、有些沒有是 `partially_ready`；全部有而有一列 `stale` 是 `ready_stale`；
全部 `ready` 是 `ready`）。有看到 `canonical_ready` 時照樣記在證據檔的 `seen`。

### 9.3 每個情境的預期值與出處

R、S、Q 同 §3。A 是逐篇的 owner，B 是 mini-batch 的 owner，「檢索」是 reference projection。

| # | 動作 | 預期（全部成立才算過） | 出處 |
|---|---|---|---|
| 9 | 送 20 頁的 PDF；B 在 `confirm` 之前停住，直到驅動程式看到下面那一刻 | 至少一次輪詢同時：R 是 `processing/projections`；檢索那一列 `served`；B 那一列 `waiting` 且 `taken_at` 非空；S.`readiness`=`partially_ready`、`canonical.state`=`ready`；Q 在這一次輪詢之前已查到這一版的詞。至少看到一次 `processing/canonical`。每一次的 S 都符合上面的不變量。情境 5 的 `verdict.path` 也要過（只往前、最後 `succeeded` 與 `ready`） | Source API §6.1、§6.3（`taken_at`）、§7 的 `readiness` 表；規格 §5.5、§7.1 |
| 10 | 情境 9 那一份：剛 finalize、還在 canonical 時送同樣的檔案一次；結束後再送一次 | 第一次：item `status`=`queued`，`request_id` 是原本的；前後兩次讀 R 都還在 canonical。第二次（前後兩次讀 R 都不在 canonical）：item `status`=`unchanged`，`request_id` 是原本的；S.`latest.request_id` 還是原本的（沒有新的 request）。兩次都看宣告本身的回應（驅動程式自己 `POST /v1/batches`，不經 SDK：SDK 遇到 `open` 會自動 finalize）：沒有一個 item 帶 `uploads`，batch 的 `state` 是 `finalized` | Source API §5.2 的 item 表；規格 §6.4（「active」是存的狀態 `queued` 或 `processing`，§5.5：等 projection 的 request 不算 active）|
| 11 | Markdown：A 拿到第一版、`confirm` 之前停住；這時送第二版，等第二版的 R 進 `projections`（它的 Canonical Acceptance 已發生），擋住 A 的下一次 `take`，放行 | 至少一次輪詢同時：第一版的 R `succeeded`；第二版的 R `processing/projections`，A 那一列 `waiting`、`taken_at`=null、`details`=null；S.`readiness`=`ready_stale`，`serving` 裡 A 是 `stale`、`source_version`="1"。A 對第一版的 `confirm` 在驅動程式第一次看到第二版的 R 進 `projections` 之後（否則「沒有確立」）。之後放開 A：第二版 R `succeeded`、三列 `served`；S `ready`，`serving` 三列 `ready` 且 "2"；Q 查得到第二版的詞、查不到第一版的詞；A 的 store 是第二版的 `canonical_revision_id`。第一版的 R 最後 `succeeded`、A 那一列 `served` | Source API §6.3「A newer version while a projection works on an older one」；規格 §5.5 Settling 的 kept offer 各點、§7.4 Kept offers |
| 12 | 送 20 頁的 PDF 第一版；還在 canonical 時送 1 頁的第二版 | 第二版 finalize 時第一版還在 canonical（前後夾住）。兩個 R 都 `succeeded`；第一版的 R 三列 `served`；第二版的 R 照情境 1 的判定（`ready`、"2"）；S.`canonical.source_version` 一旦是 "2" 就不再回到 "1"；Q 查得到第二版的詞、查不到第一版的詞；A 的 store 是第二版的 `canonical_revision_id`。**不判**兩個 canonical 誰先完成、owner 有沒有拿到第一版：規格說完成順序不影響結果，兩種順序都合規 | 規格 §3（「每個 (`document_uid`, `source_revision_id`) 至多一個進行中的 `process` request」：兩版各跑各的；Canonical Acceptance 第 5 步：`sequence` 較高的成為目前版本，不看完成時間）；§5.5 Settling「A later Source Revision counts for an earlier request」；[canonical persistence 情境](../../design/knowledge-platform-canonical-persistence-scenarios.md) R6 |
| 13 | 送 20 頁的 PDF；還在 canonical 時 `DELETE` | 刪除前後夾住：驅動程式等到 R 離開 `queued` 才刪除；刪除前讀到的不是 `processing`/`canonical` 就判 not established（`processing` 是 workflow 第一次回報時才存的，`queued` 看不出處理有沒有在跑）。`DELETE` 回 `202`、`kind`=`delete`。之後每一次讀這個 `process` request 都是 `cancelled`、`phase`=null、`projections` 是空的（canonical 還沒成功）。之後每一次的 S 都是 `deleting` 或 `deleted`、`canonical`=null、`serving`=[]。刪除的 R 最後 `succeeded`、三列 `removed`；S `deleted`、`deletion.held_by`=[]。A、B 對這份沒有任何 `take`；Q 查不到它的詞。這幾項在其他情境跑完、且刪除後過了上面 §9.2 的上限（20 頁 canonical 時間的 3 倍，至少 60 秒）再查一次：被取消的 canonical workflow 照樣跑完，它的結果不能被接受。刪除前讀到在 canonical、而刪除後的 `cancelled` 已經有列：canonical 在刪除之前就結束了，是沒夾住（「沒有確立」），不是平台錯 | Source API §6.1（`cancelled`）、§8；規格 §5.5（第一列：刪除記下後 `cancelled`；`cancelled` 的列是刪除當時的樣子）、§3 Canonical Acceptance 第 3 步（文件已刪除就不形成接受、不提高交接紀錄）、§5.5 delete request（「從沒持有過的 projection 一開始就是 `removed`」）|
| 14 | Markdown：A 的 `confirm` 回 `write` 之後停住；這時 `DELETE`；停 15 秒後放行 | `process` request 刪除後是 `cancelled`。停住的期間：A 那一列 `waiting`，S.`deletion.held_by` 有 A，S 是 `deleting`；刪除的 R 一直是 `processing`（只在 `enforce` 週期已知且小於 15 秒時判，§9.2）。放行後 A 寫完回報 `done`；A 對這份的 removal 的 `take` 不早於那次 `done` 呼叫的開始（removal 等寫入的時間窗），也不晚於它之後 7 秒（「offered at once」：owner 每 2 秒拿一次 removal，再加 5 秒），也不晚於 `confirm` 加登記的 `write_window_s`（removal 最多晚一個時間窗）。最後三列 `removed`，S `deleted`、`held_by`=[]，A、B 的 store 都沒有它，Q 查不到。刪除判定完成 ≤ 600 秒：票上說時限照 `write_window_s` 訂，這裡落在 removal 的交付上（上面兩個上限）；判定完成還要等一次 `enforce`，週期由部署決定，所以整個刪除的時限用規格 §8 裁定的 600 秒 | 規格 §7.4 Confirmations（時間窗開著時不交給任何人，removal 也一樣；removal 最多晚一個時間窗）、Reports（`done` 結束時間窗，排在後面的 removal 立刻交付）、§5.5 delete request 的列；Source API §8；`tests/admission/test_handoff.py` 的 `test_sc23_write_landing_after_the_deletion_is_followed_by_its_removal` |
| 15 | Markdown：A 第一次 `take` 到的這份藏起來，不 `confirm`、不回報；第二次拿到的在 `confirm` 之前停住，直到驅動程式看到下面的第二次 `take` | 第一次 `take` 之後 `wait_s` 秒內，A 那一列 `waiting`、沒有 `error`。之後至少一次：A 那一列 `waiting`，`error` 的 `reason`=`PROGRESS_STALLED`、`domain`=`admission.knowledge-platform`、`metadata.cause`=`platform`、`retryable`=false、`message`=「Not finished within the time limit; the platform owner is alerted.」，`occurred_at` 減掉第一次的 `taken_at` 等於 `wait_s`（±1 秒，兩個都是平台時間）；R 是 `processing/projections`，R 的 `error` 是 null。第二次 `take` 在第一次之後至少 `wait_s` + 30 秒、至多再多 10 秒（owner 每半秒拿一次）。至少一次：A 那一列 `waiting`、`taken_at` 晚於 stall 的 `occurred_at`（第二次 `take`），`error` 仍是 `PROGRESS_STALLED`（清掉要等下一次 "still working" 或回報；範例 owner 不送 "still working"）。最後 A 那一列 `served`、沒有 `error`，R `succeeded`，S `ready`。A 這一列從頭到尾沒有 `failed`。等它結束的時限是 `wait_s` + 30 + 600 秒 | 規格 §7.4 Silence（逾時沒回報算一次連續失敗）、Reports（第 k 次之後至少等 30 秒 × 2^(k−1)）、§7.2 Stalled 第 1 條與錯誤的格式（平台原因的固定訊息）、§5.5（「after a silent offer is taken again, the row shows the second take beside `PROGRESS_STALLED` until the next "still working" or report clears the stall」；request 的 `error` 只在 `queued` 與 canonical 時是 `PROGRESS_STALLED`）；Source API §6.3、§6.4 |
| 16 | 每種格式一份：finalize 後馬上讀現行內容；結束後再讀內容與 manifest 的第一個 artifact（用 `read` scope 的憑證） | 第一次讀：`404`、`reason`=`CANONICAL_NOT_READY`，前後讀 S 都是 `canonical.state`=`not_ready`（夾住）。結束後讀內容：`200`；`X-Content-SHA256` 等於 body 的 SHA-256；`Content-Length` 等於 body 長度；`X-Canonical-Revision-Id` 等於 S.`canonical.canonical_revision_id`；`X-Document-Uid` 等於這份的 `document_uid`；內容的 `revision.canonical_revision_id` 也相同。讀 artifact：`200`，`X-Content-SHA256` 等於 body 的 SHA-256 也等於 manifest 記的 `sha256`；`X-Canonical-Revision-Id`、`X-Document-Uid` 同上；`X-Content-Type-Options`=`nosniff` | Source API §9 與 §10.2；規格 §5.9 |

### 9.4 規格沒寫的

沒有。票上要先確認的範圍 3（「舊版還在 canonical 處理時送新版」）規格有規則，見上表第 12 列的出處。
和票上寫法不同、以規格為準的兩點：

- **範圍 4 的 `queued`** 只在那一版還在 canonical 處理時（存的狀態 `queued` 或 `processing`）。
  canonical 已經成功、在等 projection 時重送，答的是 `unchanged`（帶同一個 `request_id`），不是 `queued`（規格 §5.5「active」的定義、§6.4）。
- **範圍 6 的重新交付**不是 `wait_s` 一到就交：沉默算一次連續失敗，至少再等 30 秒（規格 §7.4 Silence、Reports）。本機約 90 秒。

### 9.5 預設與選項

| # | 新登記 | 時間 | 放在 |
|---|---|---|---|
| 9、10、11、12、13、14 | 不需要 | 各十幾到幾十秒 | 預設 |
| 15 | 不需要（用例子登記的 `wait_s` 60；`max_failed_reports` 至少 2，和情境 8 同一個前提） | 約 95 秒，但和對照組一樣在背景跑，整次執行只多十幾秒 | 預設 |
| 16 | 主 Source 一把有 `read` scope 的憑證（設定檔的 `read_credential`） | 每種格式幾秒 | `--scenarios` 加 `16` |

預設那一組從 16 項變成 23 項（新增 9 到 15 各一項）；加 `16` 是 25 項。
`wait_s`、`write_window_s` 由驅動程式在開始時從兩個 owner 的 `GET /handoff/v1/summary` 的 `registration` 讀，不寫死 60：
用來檢查停住的上限（§9.2）、情境 14 的 removal 上限、情境 15 的預期時間與時限；證據檔的 `driver.registered` 記著讀到的值。

只啟動一種格式時（`--formats markdown` 或 `pdf`），只跑另一種格式的情境不跑也不列：PDF 的 9、10、12、13，Markdown 的 11、14、15；
驅動程式印一行 `left out:` 說明，證據檔記在 `left_out`。
