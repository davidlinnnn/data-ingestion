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

## 10. #625：owner 重啟（情境 19 到 22）

狀態：**使用者 2026-12-15 確認**（「OK, 照建議」：§10.9 第 1 到 4 點都照 (a)；§10.10 A 照 (a)，`write_window_s` 改 75；
B 做；C 照 (a)，用現有登記的 60 秒）。2026-12-14 寫，依據：`dev` `e676a279`。
「規格」「Source API」同 §9；「指南」是[投影 owner 指南](../../design/knowledge-platform-projection-owner-guide.md)。
平台該怎麼做的預期值都從規格來。Temporal 自己的行為與兩個範例 owner 的行為規格沒有寫：標「推論」，這個情境就是要量它。
編號：17、18 留給 #609，所以是 19（逐篇，`confirm` 之前）、20（逐篇，`confirm` 回 `write` 之後）、21（湊批，產生途中）、
22（湊批，`confirm` 回 `write` 之後）。

### 10.1 先核對的五點

| # | 票上的說法 | 核對 |
|---|---|---|
| 1 | 情境 15 的 worker 沒有停 | 成立：`Counting.hide` 只是不把第一次拿到的交給 owner，同一個 worker 繼續跑 |
| 2 | 湊批 owner 產生頁面的 activity 沒有 heartbeat，逾時是 `step`（預設 1800 秒）| 成立：`GenerateWiki._step` 只給 `start_to_close_timeout=self.step` 與 `RetryPolicy(maximum_attempts=3)`。逐篇的 `IndexDocuments._step` 一樣，`step` 預設 300 秒 |
| 3 | worker 死掉時 Temporal 要到逾時才重跑 | 成立。Temporal 文件 [Detecting Activity failures](https://docs.temporal.io/encyclopedia/detecting-activity-failures) 的 Start-To-Close Timeout：「The Temporal Server doesn't detect failures when a Worker loses communication with the Server or crashes. Therefore, the Temporal Server relies on the Start-To-Close Timeout to force Activity retries.」重試前再等 [Retry Policy](https://docs.temporal.io/encyclopedia/retry-policies) 的 Initial Interval（預設 1 秒）。2026-12-14 只對 Temporal dev server 試了一次（不經平台；腳本沒有進 repo）：逾時 8 秒、沒有 heartbeat 的 activity，worker 行程在裡面被 `SIGKILL`；`describe()` 顯示它 `STARTED`、attempt 1；attempt 2 在第一次開始後 9.01 秒由新行程執行，activity id 與輸入都相同；workflow 自己的 timer 到砍掉後約 12 秒才被新行程處理（舊行程的 sticky queue 要等 10 秒，`temporalio` 1.34.0 的預設）|
| 4 | 平台在最後一次 `working` 加 `wait_s` 之後結束那次交付、算一次失敗、重新交付 | 前兩項成立（Q1、Q13）。重新交付不是立刻：要再等 30 秒（Q3），而且要有人 `take` 才交得出去 |
| 5 | 延遲與逾時由 driver 注入，不改 `examples/` | 做得到：`step` 本來就是兩個 workflow 的輸入（`IndexRun.step`、`WikiRun.step`），`until_idle` 也是 |

出處的句子（下面用編號引用）。規格 §7.4：

- **Q1** Silence：「An offer whose due time passes with no report ends and counts as a failure in a row for the interval above (#406). Its row shows `PROGRESS_STALLED` until the next "still working" or report taken on the record (§7.2).」
- **Q2** Silence：「A write window that ends with no report ends the offer the same way; the record stays possibly held and is offered again while it is owed and not stopped」
- **Q3** Reports：「With k failures in a row of this `seq`, the next offer comes no sooner than 30 seconds × 2^(k−1), at most 1 hour」
- **Q4** Offers：「An offer whose due time has passed is offered again, maybe to another worker; the earlier holder's token stays valid for a confirmation while the `seq` and the generation are unchanged」
- **Q5** Confirmations：「A token that asks again after its window has ended is judged as any token is: `write`, with a new window, when the conditions of the table hold.」
- **Q6** Reports：「An earlier token's `confirm` that opens a window takes over the open offer」
- **Q7** Still working：「Anything else is `ignored` and changes nothing: a write window is not extended (F1), and an earlier holder does not extend the current holder's offer.」
- **Q8** Confirmations 的表，`done`：「its `seq` is still the record's, and the record is acknowledged at that `seq` in that generation」
- **Q9** Reports：「each `take` that offers the write is one, however often a token confirms again」
- **Q10** Reports：「A new `seq`, or a `done` or `skipped` taken, starts k again from 0.」
- **Q11** Confirmations：「While a record's write window is open, the platform offers it to no one, its removal included」
- **Q12** When the platform is down or a call is lost：「A worker that crashes comes back with no state and takes new offers; a costly result lost before its store write is done once more (A2).」
- **Q13** Still working：「For the current offer of the token's record, not in a write window, it moves the due time to now plus `wait_s`」
- **Q14** Reports：「A `done` is taken only when the last write let through has the token's generation and `seq`」

規格 §5.5 與 §7.2：

- **Q15** §5.5：「The offer's end, silence, a Reset and a raise leave it. So after a silent offer is taken again, the row shows the second take beside `PROGRESS_STALLED` until the next "still working" or report clears the stall」
- **Q16** §5.5：「A take starts the offer with no `details`」；`details` 是最後一次 "still working" 的，「kept after that offer ends」
- **Q17** §7.2：「A stall's block has the domain `admission.knowledge-platform`, `retryable` `false`, `cause` `platform`, and as `occurred_at` the deadline that passed」
- **Q18** §5.5：「A request waiting for projections stays `processing` until it settles or its Document is deleted. It has no time limit that ends it; a row past its deadline shows `PROGRESS_STALLED`」

指南：

- **G1**〈上線須知〉第 2 點：「跑在 Temporal 上的 owner，worker 當掉時先由 Temporal 重試那個 activity，平台的再交是後備」
- **G2**〈上線須知〉第 2 點：「`confirm` 之後的 worker 當掉時，紀錄要等 window 結束、再加一個重試間隔才再交」
- **G3**〈失敗的上限〉：「算的是交付：每次 `take` 交出這個寫入算一次，不管它的 token `confirm` 幾次」

### 10.2 怎麼停、怎麼接手

**停。** 要重啟的 owner 跑在 driver 啟動的**子行程**裡，driver 對它送 `SIGKILL`，等它結束。被砍的行程什麼都來不及做：
不向 Temporal 回報 activity 的結果、不再 poll，對平台也不再有任何呼叫。離開 `async with Worker` 或呼叫 `Worker.shutdown()`
是正常關閉（SDK 取消 activity、向 Temporal 回報失敗，Temporal 馬上重試），所以不用 driver 自己行程裡那兩個 worker。

**接手。** 舊行程結束之後，driver 啟動同一支程式的第二個行程，同一個 task queue，沒有停點。workflow execution 是同一個
（driver 在啟動舊行程之前開的），由新行程從 history 重播後接著跑。

子行程是一支新的 driver 程式 `tools/e2e/owner.py`：一個 Temporal `Worker`，掛 `examples/` 的 workflow 與 activity，原封不動。
設定（平台位址、憑證、projection、Temporal 位址、task queue、store 檔、停在哪裡）從 stdin 讀一個 JSON：憑證不上命令列。
跨行程的三樣東西：

1. **到了停點。** 子行程的 handoff client 包裝（和 `Counting` 同一種）在每個呼叫送出前印一行 JSON（操作、文件、
   `activity.info()` 的 activity id 與 attempt），回來後再印一行（`confirm` 的每個答案與 `write_within_s`、被拒絕的回報）。
   到停點時印一行 `gate`，然後一直等到被砍。driver 讀 stdout，每一行記下自己時鐘的時刻。
2. **呼叫紀錄。** 就是上面那些行，新舊兩個行程都印；這四個情境用它取代 `Counting.calls`。
3. **store。** `Index` 與 `Wiki` 各一個存成檔案的子類別（driver 的程式）：每個方法先讀檔、改完整份換掉（`os.replace`），
   並記下每次寫入是哪個行程、哪些文件。舊行程被砍掉後檔案還在，新行程用同一個檔。「每份恰好一份、沒有半成品」判的是這個檔。

**隔離。** `take` 不能選 Resource，同一個 projection 的第二個 owner 會拿走別的情境的交付。所以：

- 四個情境一個接一個跑，排在其他情境全部結束之後（背景的 13、15 與對照組也是）。
- 每個情境有自己的 workflow execution、task queue 與 Resource（`<run>-s19` 到 `<run>-s22`）。那段時間 driver 行程裡同一個
  projection 的 owner 不拿（現有的 `closed`）；另一個 owner 與 reference projection 照常，所以 request 仍是三列。
- 開始前讀那個 projection 的 summary：`owed` 有不是 0 的，判「沒有確立」。
- 主要的兩個 workflow 不動：`step` 只給這四個 execution。

workflow 的輸入都是範例本來就有的欄位：`IndexRun(until_idle=True, idle=0.5, removal_poll=2.0, step=…)`、
`WikiRun(Batching(size=4, window=3, poll=0.5), until_idle=True, removal_poll=2.0, step=…)`。`until_idle` 讓 workflow
在沒有欠的工作時自己結束：driver 等到**同一個 run id** 的結果，就是「同一個 execution 由新 worker 跑完」的證明。
它也表示第一次 `take` 拿不到東西 workflow 就結束，所以**四個情境都一樣**：送件後等 request 進 `projections`
（那時紀錄已經欠著），才開 workflow 與舊行程。

| # | owner | 送什麼 | 停點 |
|---|---|---|---|
| 19 | 逐篇 | 一份 Markdown | `confirm` 送出之前（現有的 `confirm` 停點）|
| 20 | 逐篇 | 一份 Markdown | `confirm` 回 `write` 之後、store 寫入之前（現有的 `written` 停點；§10.9 第 3 點）|
| 21 | 湊批 | 一個 Resource 的 4 份 Markdown，一個 batch。4 個 request 都進 `projections` 才開始，所以第一次 `take` 就拿到 4 份 | `generate` 裡 `progress.done` = 2 的那次 `working` 回來之後（新的停點）|
| 22 | 湊批 | 同上 | `confirm` 對 4 份都回 `write` 之後、`publish` 之前（`written`）|

### 10.3 停的那一刻怎麼夾住

下面任何一項不成立，那個情境判「沒有確立」而失敗，不會算過。

**砍之前**

- `gate` 那一行到了（120 秒內），它之前**提到這個情境的文件的行**恰好是：19：這份的 `take` 一次，沒有 `confirm`。
  20：再加一次 `confirm`，答案 `write`。21：一次 `take` 帶 4 份，三次 `working`（0/4、1/4、2/4），沒有 `confirm`。
  22：`take` 與四次 `working` 之後一次 `confirm` 帶 4 份，4 個 `write`。
  空的 `take` 不算在內，它本來就一直有：停住的只是那一個 activity，湊批的主迴圈每 0.5 秒照樣 `take` 一次，
  逐篇的每 2 秒拿一次 removal。
- 讀一次 R 與 S：R 是 `processing/projections`；那個 owner 的列 `waiting`、`taken_at` 非空、`error` 是 null；
  21 另外要 `details.stage`=`generate`、`progress` 是 2/4 `documents`；S.`readiness` 不是 `ready`。
- 從最後一個會移動期限的呼叫（19：`take`；21：最後一次 `working`；20、22：`confirm`）到送出 `SIGKILL`，不到登記的
  `wait_s`（20、22 是 `write_window_s`）減 10 秒：砍的時候交付或時間窗還開著，否則那是情境 15 的沉默，不是這個區間。

**砍之後**

- 行程的結束碼是 −9（被 `SIGKILL`），stdout 在 `gate` 之後沒有任何一行提到這個情境的文件：沒有 `confirm`（19、21）、
  沒有 `done`（20、22）、沒有非空的 `take`。空的 `take` 照上面說的會有。
- 再讀一次 R 與 S：和砍之前同樣的值（那一列還不是 `served`、沒有 `error`；21 的進度仍是 2/4）。
- Temporal 的 `describe()`：那個 activity（`write` 或 `generate`）是 `STARTED`、attempt 1。湊批的 `take` activity 若也是
  `STARTED`（砍的時候正好有一次 `take` 在跑，它要等 `step` 才重試，主迴圈會被擋住），判「沒有確立」。
  為了少碰到：21、22 的 `SIGKILL` 在一行空的 `take` 回來之後約 0.2 秒送，下一次 `take` 還在約 0.3 秒之後。
  逐篇那個拿 removal 的 `take` 被砍到沒有關係：它的逾時是 2 秒、只試一次，範例當成沒拿到。

20、22 的「`confirm` 回了 `write`」：證據是平台自己的回答（子行程照印的答案與 `write_within_s`），設定檔有 `metrics_url` 時
再加 `kp_handoff_answers_total{answer="write"}` 在砍之前已經加了 1（22 是 4）。Source 的路由看不到時間窗；它結束時 stall 的
`occurred_at` 看得到，但只有 `wait_s` 與 `write_window_s` 不同時才分得出是哪個時限到了（§10.10 A）。

### 10.4 activity 的逾時與 `wait_s` 怎麼接

記號：T 是 `take` 回來、L 是最後一次 `working` 回來、C 是 `confirm` 回 `write`、A₀ 是那個 activity 第一次開始的時刻。

| 步 | 發生什麼 | 依據 |
|---|---|---|
| 1 | 舊行程死。Temporal 與平台都不知道 | Temporal 文件（§10.1 第 3 點）；規格沒有任何呼叫可以知道 |
| 2 | 平台的期限到：19 在 T + `wait_s`，21 在 L + `wait_s`，20、22 在 C + `write_window_s`。交付結束，算一次連續失敗，列顯示 `PROGRESS_STALLED`。時間窗開著的那段不交給任何人 | **規格**：Q1、Q13、Q2、Q11 |
| 3 | 紀錄可以再交：不早於第 2 步加 30 秒。要有一次完整的 `take` 才交得出去 | **規格**：Q3 |
| 4 | Temporal 在 A₀ + `step` 判那次 attempt 逾時，1 秒後排 attempt 2：同一個 activity id、同一份輸入，也就是**舊的 token**，交給在 poll 的 worker（新行程）| **推論**：Temporal 文件與 §10.1 的試跑；沒有對這兩個 workflow 跑過 |
| 5a | 逐篇：`IndexDocuments.run` 等這一輪（`_removals_meanwhile(this_round)`）結束才做下一次完整的 `take`，而這一輪在等那個 `write`。所以第 3 步的再交**沒有人拿**，那個 projection 其他要寫的文件也都不拿，只拿 removal | **推論**：讀 `examples/per_document.py` |
| 5b | 湊批：`GenerateWiki.run` 的主迴圈在 `room() > 0` 時每 `poll` 秒 `take` 一次，所以第 3 步的再交被新行程拿走（新的 token，這份寫入的交付次數加一，Q9）。但 `change()` 把同一個 Resource 的新一批排在 `latest[resource_id]`（還沒結束的那個 `generate`）後面；排著的寫入不送 `working`（`_keep_queued_working` 只管 removal），所以第二次交付也在倒數 `wait_s` | **推論**：讀 `examples/per_resource.py`；次數怎麼算是**規格** |
| 6 | attempt 2 拿舊 token 做事。`working`（只有湊批）：舊交付已經結束或已被重新拿走，`ignored`，什麼都不改。`confirm`：`write`，開新的時間窗，接管開著的那次交付。寫 store。`done`：`taken`，列 `served`，stall 清掉，連續失敗歸零 | **規格**：Q7、Q4、Q5、Q6、Q14、Q10。平台的測試（`tests/admission/test_handoff.py`）裡，21 的 `confirm` 與回報是 `test_offer_silent_past_wait_is_offered_again_and_first_holder_gets_write`；20 的「時間窗結束後再問得到新的時間窗」是 `test_confirm_discards_during_another_window_and_repeats_write_without_extending` 的最後一項。19（交付到期、還沒有人再拿，舊 token 就來 `confirm`）與 22（時間窗結束、已經被再拿走，舊 token 再問）我讀過的測試沒有照這個順序跑的，只有規格的句子。`working` 的結果 SDK 不回傳，driver 從列上看：stall 沒有被清掉、`details` 沒有變 |
| 7 | 湊批：排在後面的第二批（新 token）開始。store 已經有這一版，不重算；`confirm` 得到 `done`；範例什麼都不回報 | 不重算是**推論**（範例的 `held_already`）；`done` 是**規格**：Q8 |
| 8 | 所以四種的恢復時間都大約是 `step`（從 A₀ 起算），不是 `wait_s` 加 30 秒：逐篇沒有人拿再交的那份，湊批拿了也排在死掉的那一輪後面 | **推論**，本票要量的就是這個。量到的：成立，見 §10.13 |

第 4 步若比第 2 步早（Temporal 先到）：舊 token 的 `working` 是 `taken`、期限往後移（Q13），`confirm` 照常是 `write`，
沒有 stall、不算失敗，只是重算一次（Q12）。20、22 不會這樣：範例檔頭要求 `step` 大於 `confirm` 之前的工作加上 `write_window_s`，
時間窗一定先結束。

**哪個先到，各自發生什麼**（都是推論；「本機」是 launcher 現在登記的 `wait_s` 60、`write_window_s` 60）：

| # | 平台結束交付 | 再交被拿走 | 舊 token 的 `confirm` | 本機 | 規格的建議值（1800、60；`step` 300、1800）|
|---|---|---|---|---|---|
| 19 | T + `wait_s` | 沒有人拿 | A₀ + `step` + 1 | `step` 80：60 秒起 stall，約 81 秒完成 | `step` 300 小於 1800：Temporal 先到，沒有 stall，約 300 秒 |
| 20 | C + `write_window_s` | 沒有人拿 | 同上 | `step` 80：60 秒起 stall，約 81 秒完成 | C + 60 起 stall 約 240 秒，約 300 秒完成 |
| 21 | L + `wait_s` | L + `wait_s` + 30 | 同上 | `step` 110：60 秒起 stall，90 秒第二次 `take`，約 111 秒完成 | L + 1800 與 A₀ + 1801 只差 (L − A₀) − 1 秒：生成跑超過 1 秒 Temporal 就先到，不算失敗，整輪重算；約 1800 秒再加一輪 |
| 22 | C + `write_window_s` | C + `write_window_s` + 30 | 同上 | `step` 110：60 秒起 stall，90 秒第二次 `take`，約 111 秒完成 | C + 60 起 stall 約 29 分鐘；C + 90 第二次 `take`；約 1800 秒後才輪到舊 token，再加重算一輪。重算比第一次多花約 90 秒以上，第二次交付才會也到期、再算一次 |

**`step` 怎麼選**（driver 開始時從 summary 讀登記值來算，不寫死）：

- 19、20：`write_window_s` + 20。attempt 2 的 `confirm` 要落在舊時間窗結束之後：落在窗內最後一秒，store 會拒寫，
  範例回報 `WINDOW_PASSED`，列變成 `failed`。19 的預期跟著登記值走：`step` + 1 比 `wait_s` 晚 10 秒以上，預期看到 stall；
  早 10 秒以上，預期從頭到尾沒有 stall；落在中間，driver 改用 `wait_s` + 20。
- 21：`wait_s` + 50；22：`write_window_s` + 50。這是「再交先被拿走」的順序，也就是票的背景問的那個：舊 token 的 `confirm`
  要落在第二次 `take` 之後至少 20 秒、第二次交付到期之前至少 20 秒，所以 `wait_s` 至少要 45 秒左右（現有的門檻 55 已經夠），
  21 還要 `write_window_s` 小於 `wait_s` + 30（範例檔頭對 `step` 的要求）。登記值不符合時不跑，判「沒有確立」。
- 觀察到的順序和設定的不同（舊 token 的 `confirm` 早於第二次 `take`，或晚於第二次交付到期）：判「沒有確立」，
  不算過，也不算平台錯。
- 砍掉之後 workflow 自己的下一步（timer、下一次 `take`）最多晚約 10 秒（§10.1 第 3 點），離 90 秒的第二次 `take` 很遠。

### 10.5 每個情境的預期值與出處

R、S 同 §3。「列」是被重啟的那個 owner 在 R 上的那一列。每個情境都判這些：

- **Source 這一側。** 情境 5 的 `verdict.path`：每一次的 R 都在規格 §5.5 的表裡、只往前，S.`readiness` 只往前，最後 `succeeded` 與
  `ready`；每一次的 S 都符合 §9.2 的不變量。R 從沒有 `failed`，R.`error` 一直是 null（Q18）。列只有三種樣子，照這個順序：
  `waiting` 沒有 `error` → `waiting` 帶 `PROGRESS_STALLED`（情境 15 那五個固定的值，Q17）→ `served` 沒有 `error`。
  列從沒有 `failed` 或 `skipped`：這四種沒有人回報 `failed`。還沒 final 的 `failed` 列規格允許，但出現就表示時間沒有照設定走
  （例如 `WINDOW_PASSED`），連原因印出來，不算過。另外兩列最後 `served`。
- **owner 這一側。** store 檔裡每份文件一筆，`canonical_revision_id` 等於 S.`canonical.canonical_revision_id`；寫入紀錄每份恰好
  一次，是新行程寫的，舊行程沒有寫入。砍掉之後沒有 `failed` 回報，沒有被拒絕的 `done`。workflow 以同一個 run id 正常結束。
- **次數**照 §10.6，**時間**照 §10.7。

| # | 預期（加上面共同的，全部成立才算過） | 出處 |
|---|---|---|
| 19 | 本機（`wait_s` 先到）：T 之後 `wait_s` 秒內列沒有 `error`；之後帶 stall，`occurred_at` 減 `taken_at` 等於 `wait_s`（±1 秒）；`taken_at` 從頭到尾是同一個值。這份全程恰好一次 `take`。砍掉之後第一個 `confirm` 來自同一個 activity id 的 attempt 2，答 `write`；接著一次 `done`。登記值讓 Temporal 先到時：列從沒有 `error`，其餘相同 | Q1、Q17、Q15（`taken_at` 不因交付結束而變）、Q4、Q14、Q10 |
| 20 | C 之後 `write_window_s` 秒內列沒有 `error`；之後帶 stall，`occurred_at` 減 `taken_at` 在 `write_window_s` 到 `write_window_s` + (C − T) + 2 秒之間；`taken_at` 不變。恰好一次 `take`。attempt 2 的 `confirm` 晚於 C + `write_window_s`（否則「沒有確立」），答 `write`；接著一次 `done` | Q2、Q11、Q17、Q5、Q14、G2 |
| 21 | 4 個 request 各自照共同項，4 列同一個樣子。L 之後 `wait_s` 秒內沒有 `error`、`details` 是 2/4；之後帶 stall，`occurred_at` 減 `taken_at` 等於 `wait_s` + (L − T)（±2 秒）。每份恰好兩次 `take`；第二次在 L 之後 `wait_s` + 30 秒（−1 秒）到再多 10 秒之間。第二次 `take` 之後到 `served` 之前：列的 `taken_at` 是較晚的那個（晚於 `occurred_at`），stall 還在，`details` 是 null。舊 activity 的 attempt 2 的 `confirm` 帶 4 份、4 個 `write`，一次 `done` 帶 4 份；之後另一個 `generate` 的 `confirm` 得到 4 個 `done`，沒有回報。store：一次 `publish`，entries 恰好這 4 份，`full` 頁上 4 份的詞各出現一次，`overview` 4 行 | Q13、Q1、Q17、Q3、Q9、Q15、Q16、Q7、Q4、Q6、Q14、Q8 |
| 22 | 同 21，差在：C 之後 `write_window_s` 秒內沒有 `error`；stall 的 `occurred_at` 減 `taken_at` 在 `write_window_s` 到 `write_window_s` + (C − T) + 2 秒之間；第二次 `take` 在 C 之後 `write_window_s` + 30 秒（−1 秒）到再多 10 秒之間。`details` 只判第二次 `take` 之後是 null | Q2、Q11、Q17、Q3、Q9、Q15、Q16、Q5、Q6、Q14、Q8 |

driver 的判定和平台可能不一致的地方（出現時照票停下來回報，不改平台）：

- 時間窗結束的 stall，`occurred_at` 是哪個時刻（§10.9 第 1 點）。
- 19 與 22 裡舊 token 的 `confirm` 答什麼：預期 `write` 只靠規格的句子（Q4、Q5、Q6），沒有對到平台的測試（§10.4 第 6 步）。
- `confirm` 答 `write` 到 `done` 之間那零點幾秒 stall 還在不在：規格說只有被接受的 `working` 或回報才清掉，driver 照這樣判，
  那一刻很少被輪詢到。

### 10.6 一次重啟算幾次

規格數的是**交付**，不是失敗：`max_failed_reports` 比的是同一個寫入被 `take` 交出幾次（Q9、G3），最後那一次沒有成功結束才停止。
所以兩個數字都寫進預期值、都報：

| # | 交付次數（每份，計入 `max_failed_reports`）| 沒有成功結束的交付（每份）|
|---|---|---|
| 19 | 1 | 1（Temporal 先到的登記值：0）|
| 20 | 1 | 1 |
| 21 | 2 | 1：第一次沉默；第二次被舊 token 接管後以 `done` 結束（Q6）|
| 22 | 2 | 1 |

怎麼對：

1. **driver 記的 `take`**（兩個行程印的行）：每份文件被 `take` 幾次，就是規格定義的交付次數。這是判定用的數字。
2. **Source 的列**：stall 的 `occurred_at` 從頭到尾只有一個值（只沉默一次）。
3. **summary**：情境前後 `stopped` 不變，結束時 `owed` 四個都是 0。summary 沒有每筆紀錄的次數，只對得到這兩項。
4. **指標**（設定檔有 `metrics_url` 才對，本機的 launcher 會給）：情境前後的差，那個 projection 的 `kp_handoff_offers_total` 是
   1、1、8、8，`kp_handoff_offers_expired_total` 是 1、1、4、4（19 在 Temporal 先到時是 0），`kp_handoff_stops_total` 是 0。
   沒有 `metrics_url`，或 `api` 不只一個 pod（各算各的）時不對，印一條 `note:`，不判失敗。

前提：兩個 owner 的 `max_failed_reports` 至少 2（summary 的 `registration`）。是 1 的話第一次沉默就停止交付、request `failed`
（規格 §7.4 Reports），這四個情境不跑，判「沒有確立」。

一般情形（推論，不在這次的預期值裡）：湊批 owner 在舊 token 的 `confirm` 到來之前，每一次再交都會被拿走、排隊、再沉默。
第 j 次交付在 E_j 到期，E_1 是第 2 步的時刻，E_(j+1) = E_j + 30 × 2^(j−1) + `wait_s`；到期早於 A₀ + `step` + 1 的每一次都算一次
沒有成功。例：`wait_s` 60、`step` 1800 時是 6 次（第五次連續失敗就告警）；預設的上限 8 在 `step` 不超過 1800 秒時到不了
（光是七個重試間隔就 3810 秒），登記較小的 `max_failed_reports` 就到得了（3 次、`wait_s` 60：270 秒）。

### 10.7 量什麼、報什麼

每個情境的結果列帶這些（秒，driver 的時鐘；每個都檢查下限與上限，量壞了會失敗）：

| 名稱 | 從 | 到 |
|---|---|---|
| `stop_to_served_s` | 送出 `SIGKILL` | 第一次看到那一列 `served`（21、22 是 4 份裡最晚的；輪詢 ±0.5 秒）|
| `stop_to_done_s` | 同上 | 新行程印出 `done` 的回答。預期在 `step` − (砍掉 − A₀) 到再多 16 秒之間 |
| `stall_shown_s` | 同上 | 第一次看到 stall（沒有預期 stall 時是 null）|
| `offered_again_s`（21、22）| L 或 C | 第二次 `take` |
| `retry_after_start_s` | A₀（舊行程印的 `started_time`）| attempt 2 的第一個呼叫。預期 `step` 到 `step` + 6 秒 |
| `takeover_s` | 送出 `SIGKILL` | 新行程印出第一行 |

連同當時的設定：summary 讀到的 `wait_s`、`write_window_s`、`max_failed_reports`，driver 給的 `step`，湊批的 window 與 size。
21、22 另外寫明先後：第二次 `take` 與 attempt 2 第一個呼叫各在砍掉後幾秒，誰先。實作後一頁說明的時間表加這四列，
並用量到的數字回答 §10.4 的第 8 步。

### 10.8 讓情境短的設定

- **activity 的逾時**：workflow 的輸入 `step`，driver 開這四個 execution 時給（§10.4）。
- **`wait_s`、`write_window_s`**：用 launcher 已經登記的值（60、60，建議值是 1800、60），不另外登記 projection 或 Source。
  這兩個 projection 的值不能比 56 短：情境 9、11、14、15 的停住要它們大於 55。更短要另外登記，是 §10.10 C 的選項。
  重試間隔 30 秒是協定，縮不了。
- **「產生途中」**用停點做，不加延遲。
- **結論：`examples/` 不用改，也不加只為測試存在的選項。** 用到的 `step`、`until_idle`、`Batching` 都是範例現有的輸入；
  store 換成存檔案的子類別，和現在換成 `Failing` 是同一種做法。

### 10.9 規格沒寫的，與票上寫法不同的

平台對 Source 顯示什麼、對每個呼叫答什麼，規格都有規則（§10.5 的出處）。沒有寫、要你決定的：

1. **時間窗沒有回報就結束時，stall 的 `occurred_at` 是哪個時刻。** 規格只說「the deadline that passed」（Q17）；我讀成時間窗
   結束的時刻。(a) 照這個讀法判（建議）；(b) 只判 stall 的五個固定值與「C + `write_window_s` 之前不出現」，不判 `occurred_at`。
2. **一次重啟最多用掉幾次交付。** 規格定了怎麼數與上限，沒有說一次重啟的上限：它由 owner 的 `step` 與登記值決定（§10.6 的
   推論）。(a) 只對這次設定下的預期值：19、20 是 1，21、22 是 2（建議），公式實測後照票的範圍 6 進指南；
   (b) 再加一次 `step` 較長的 21，量到第二次沉默（多約 2 分鐘）。
3. **票的「`confirm` 回 `write` 之後、`done` 之前」沒有說 store 寫了沒有。** (a) 停在 store 寫入之前（建議）：現有的停點，
   寫入遺失，新行程要重算、重寫；(b) 停在 store 寫完之後：新行程走「store 已經有這一版」的路（`confirm` 之後直接 `done`，
   不重寫），`done` 遺失協定的測試驗過；(c) 兩種都跑，多兩項、約多 4 分鐘。
4. **湊批的兩種只跑「再交先被拿走」這個順序。** 規格沒有說哪個該先到，兩種都合規；背景問的是這一種。
   (a) 只跑這一種（建議）；(b) 21 再跑一次 Temporal 先到的（`step` 80，約多 90 秒）。
5. **範例 owner 與 Temporal 的行為**（§10.4 第 4、5、8 步）沒有任何文件寫，指南只有 G1 那一句，沒有說要等多久、
   再交的那份會排在後面、逐篇的 owner 那段時間其他文件也不拿。實測之後照票的範圍 6 處理（指南；要不要動範例是那時的事），
   不在這份筆記決定。

和票上寫法不同、以規格與程式為準的：

- **「算一次失敗、重新交付」**：再交要再等 30 秒（Q3），而且要有人 `take`。
- **「最多算幾次沒有成功的交付」**：上限數的是交付（Q9），所以報兩個數字（§10.6）。
- **「用 summary 或指標對」**：summary 沒有每筆紀錄的次數；判定用 driver 記的 `take`，summary 與指標是旁證。
- **「重新交付的那份由誰拿」**：逐篇的 owner 沒有人拿（§10.4 第 5a 步）。
- **「短的 `wait_s`」**：登記值不是 driver 給得了的；建議用現有的 60 秒，四個情境一個接一個，合計約 7 分鐘（§10.10 C、§10.12）。

### 10.10 要你確認的做法

**A. 本機 launcher 把 `write_window_s` 登記成和 `wait_s` 不同的值（60 改 75）。**
- 意思：`tools/e2e/up.py` 的 `HANDOFF` 一個值；三個 e2e projection 共用它。
- 影響誰：只有本機的端到端流程。預設那 23 項的執行時間不變（沒有一項等滿時間窗；情境 14 的上限從 summary 讀）。
- 現在的值：`wait_s` 60、`write_window_s` 60。兩個一樣時，20、22 的 stall 在 T 之後約 60 秒出現，和「平台用 `wait_s` 計時」
  分不出來：平台把時間窗算錯，driver 也看不出來。
- (a) 改成 75（建議）：20、22 的 `occurred_at` 減 `taken_at` 是 75，19、21 是 60，從 Source 的路由就分得出哪個時限到了。
  19、20 的 `step` 變 95，22 變 125，合計多約 45 秒。
- (b) 不改：20、22 靠子行程印的 `write` 答案與指標；部署的實例兩個值本來就相同時，印一條 `note:`。

**B. 四個情境各自可以指定**（`--scenarios 19,20,21,22`，可以只給其中幾個），結果各一項，都只跑 Markdown。

**C. `wait_s` 要不要比 60 更短。**
- 意思：票的範圍 5 寫「用短的 `wait_s`」。登記值是平台的設定，不是 driver 給得了的。
- 現在的值：兩個 owner 共用 60、60，而且不能低於 56（§10.8）。
- (a) 用現有的登記（建議）：本機與部署的實例都不必多登記任何東西，四個情境合計約 7 分鐘。
- (b) 另外登記兩個只給這四個情境用的 projection 與一個只要求它們的 Source（和情境 16 一樣要先登記才能跑）。
  例如 `wait_s` 45、`write_window_s` 20，合計約 5 分鐘；兩個 projection 各配一個 Source 的話可以兩兩同時跑，約 3 分鐘。
  代價：launcher 多兩到四筆登記與憑證，部署的實例要跑就得同樣登記並跑 `set-profile`；那些 request 只有一列，
  沒有 reference projection 那一列，也查不到詞；30 秒的重試間隔不變，所以省不到一半。

其餘做法（兩個子行程、存檔案的 store、一個接一個跑）照上面寫的做，除非你指出要改的地方。

### 10.11 測試清單

判定是純函式（輸入是記下來的行、R 與 S 的序列、store 檔的內容、指標的差），放 `tools/e2e/verdict.py`；測試放
`tests/test_e2e_verdict.py`，每個條件一個只壞那一項的例子，並照 #588 的做法一次拿掉一個條件，確認都被測試抓到。
子行程的包裝、存檔案的 store 與情境的集合放 `tests/test_e2e_run.py`。都進 CI。

| 驗收 | 反例（判定必須失敗）|
|---|---|
| 四種由 driver 自己判定 | 每種一組會通過的紀錄當基準；下面每個反例從基準只改一項 |
| 停的那一刻有證明，夾不住是「沒有確立」| 沒有 `gate` 行；結束碼是 0 或 −15；`gate` 之後還有一行提到這個情境的文件（只多一行空的 `take` 要照樣通過）；19、21 在砍之前有 `confirm`；20、22 的 `confirm` 答案不是 `write`；砍之前或之後讀到的列已經 `served`、或已經帶 `error`；21 的進度不是 2/4；砍的時刻晚於期限減 10 秒；pending 的 activity 是 attempt 2；湊批有一個 `STARTED` 的 `take`；開始前 `owed` 不是 0；順序和設定的不同。每個都要得到「not established」開頭的訊息 |
| Source 這一側：允許的值、只往前、從沒 `failed` | R 出現 `failed`；列出現 `failed`；stall 的五個值各錯一個；stall 早於期限出現；該有 stall 而沒有、不該有而有；`occurred_at` 減 `taken_at` 對調成另一個登記值；19、20 的 `taken_at` 變了、21、22 沒變；21、22 第二次 `take` 之後 `details` 不是 null；`served` 之後又變回 `waiting`；`readiness` 倒退；沒有結束在 `succeeded` 與 `ready` |
| owner 這一側：最新的版本、恰好一份、沒有半成品、那一批含 4 份 | store 的版本不是 S 的；一份文件兩次寫入；有舊行程的寫入；entries 少一份或多一份；`full` 頁少一份的詞或同一個詞兩次；砍掉之後有 `failed` 回報；有被拒絕的 `done`；答 `write` 的 `confirm` 不是舊 activity 的 attempt 2；21、22 第二個 `generate` 的 `confirm` 不是 4 個 `done`；workflow 的 run id 不同或沒有結束 |
| 次數 | 19、20 兩次 `take`；21、22 一次或三次；第二次 `take` 早於 `wait_s` + 30 − 1 秒、晚於再多 10 秒；stall 有兩個 `occurred_at`；`stopped` 變了；結束時 `owed` 不是 0；指標的差各錯一個；`max_failed_reports` 是 1 |
| 恢復時間與設定值 | 每個時間是 null、負的、低於下限、高於上限 |
| 預設的集合與時間不變 | `DEFAULT` 不含 19 到 22，`expected()` 對預設仍是 23 項；加上 19 到 22 多 4 項；沒有 Markdown 時這四個列在 `left out:` |
| 包裝與 store（`tests/test_e2e_run.py`）| 包裝在呼叫送出之前就印那一行；停住的那個呼叫不再往下送，同時別的呼叫（空的 `take`）照常；`progress.done` 是 1 時不停；store 由另一個物件讀得到上一個寫的，並記下是誰寫的 |

沒有單元測試的驗收項：筆記的確認（是一筆紀錄）；「四種都通過」與時間表（是那一次執行與它的證據檔）；指南的修改與缺陷的票
（照量到的結果處理）；`scripts/check --all`（本身就是檢查）。

### 10.12 跑法、前置條件、時間

- **要指定才跑**，和情境 16 一樣：`--scenarios` 加 `19,20,21,22`。預設的集合、23 項與執行時間不變。
- **本機**：Docker 與 PATH 上的 `temporal`。四個都是 Markdown，`tools.e2e.up --formats markdown --run --scenarios 19,20,21,22`
  就夠，不啟動 PDF 的 worker、不跑 docling；和預設的情境一起跑時照一頁說明的指令包在 `scripts/heavy-lock e2e --` 裡。
  不需要新的登記、憑證或 port（launcher 的設定檔多一個 `metrics_url`，是它本來就開的 api metrics port）。
- **時間**：本機 19、20 各約 85 秒，21、22 各約 2 分鐘，一個接一個，合計約 7 分鐘（§10.10 A 選 (a) 時約 8 分鐘），加上啟動。
- **對部署的實例**：同一支 driver，不需要新登記；兩個 owner 的 `max_failed_reports` 至少 2。時間照登記值走：`wait_s` 1800 的
  實例，21 要 `wait_s` + 50 秒，約 31 分鐘。每個情境在那個實例上留下一筆（21、22 是四筆）沉默的交付，列顯示
  `PROGRESS_STALLED` 幾十秒，`kp_handoff_offers_expired_total` 加上同樣的數；連續第五次才告警，不會響。
  **更正（2026-12-15，實作後）：**「`wait_s` 1800 的實例，21 約 31 分鐘」不成立。21、22 的 `step` 超過 300 秒時 driver 不跑那一項，
  判「沒有確立」：21 是 `wait_s` 超過 250 秒，22 是 `write_window_s` 超過 250 秒。理由與數字在 §10.13。
- 實作後一頁說明加上這四個情境、怎麼指定、要多久與量到的時間；假模型的證據檔照現有規則重跑。

### 10.13 實作時改掉的地方與量到的結果

§10.1 到 §10.12 是確認當時的文字，沒有回頭改（§10.4 那張「哪個先到」的表寫在 §10.10 A 確認之前，「本機」欄的 `step` 80、110
是 `write_window_s` 60 時的值；登記改成 75 之後是 95、95、110、125）。實作與它不同的地方：

1. **子行程印的是 `time_left_s`，不是 `write_within_s`**（§10.2 第 1 點、§10.3）：範例拿到的是 SDK 的 `Confirmation`，它只給
   `time_left()`，線上的欄位不留。兩者差在呼叫來回的時間（量到的 `write` 都是 74.99 秒，登記 75）。
2. **`max_failed_reports` 只看被重啟的那個 owner 的登記**（§10.6 寫兩個 owner）：另一個 owner 在這個情境裡沒有被停過。
3. **`full` 頁「4 份的詞各出現一次」改成「和那份文件自己的 entry 裡一樣多次，至少一次」**（§10.5 的 21、22）：範例存的是
   Canonical content 的全文，驅動程式產生的 Markdown 在裡面帶這個詞兩次。少一份、或同一份被放進兩次，照樣判得出來。
4. **§10.7 沒有給範圍的時間，範圍是實作定的**：`stall_shown_s` 是期限前 1 秒到後 5 秒（輪詢 0.5 秒），而且每一份文件第一次
   顯示 stall 都要在這個範圍裡（§10.5：四列看起來一樣；原本只有最早的一份有上限，覆核後補上）；`takeover_s` 是 0 到 30 秒。
   `stop_to_served_s` 只報、不判範圍，改判 `served_after_done_s`：每一份文件的列第一次顯示 `served`，相對於新行程收到 `done`
   回答的時刻，要在前 1 秒到後 1.5 秒之間（輪詢 0.5 秒加 1 秒）。規格 §5.5 的列是每次回應當下算的，`done` 被收下之後列不該落後；
   原本的範圍會讓落後 18 秒的列通過。`stop_to_done_s` 上限的 16 秒（§10.7）是三樣加起來的餘裕：Temporal 重試前的間隔、
   貴的那段工作重做一次、留在死掉的 worker 的 sticky queue 上的 workflow task 要等的時間（§10.1 第 3 點）。
5. **21 的「`details` 是 2/4」只判 L 之後 1 秒到期限前 1 秒之間的樣本**：L 是子行程印出回答的時刻，同一刻的那次輪詢可能還讀到
   1/4；期限那一刻前後的樣本由 stall 的那幾項判。
6. **結果列多三個值**（§10.7 的「寫明先後」）：`second_take_after_stop_s`、`retry_after_stop_s`、`first`。
7. **子行程在 stdin 關閉時自己結束**：驅動程式被 `SIGKILL` 時來不及砍它，管線關了它就走（§10.2 沒有寫這一項）。
8. **等 workflow 結果的上限是 `step` + 120 秒**；舊行程 120 秒內沒有到停點、或 21、22 之後等不到一行空的 `take`，
   判「沒有確立」。
9. **一次拿掉一個條件**（§10.11）：`verdict.py` 從 `restart_step` 起每個 `if` 的條件換成 False、條件裡 `or` 的每一項換成 False、
   `and` 的每一項換成 True，共 121 個變體（含第 10 點與覆核後加的條件），都被 `tests/test_e2e_verdict.py` 抓到。第一次有 21 個沒被抓到：
   3 個是到不了的條件（刪掉），其餘補了測試。其中 `test_a_per_document_take_running_at_the_kill_is_not_established_either` 進 repo
   時沒有附它的變體，事後補記：把「有一個 `take` 在跑」前面的 `n > 1 and` 放回去，只有這個測試失敗
   （`assert [] == ['not established: a take was running when the process was killed: …']`，1 failed、324 passed）。
10. **湊批的兩種在 `step` 超過 300 秒時不跑，判「沒有確立」**（`verdict.MOST_BATCH_STEP_S`；§10.12 原本寫 `wait_s` 1800 的實例可以跑 21）。
    理由在本節最後一段。driver 在送件與開 workflow 之前就回報，不留下任何東西。
11. **`api` 不只一個 pod 時驅動程式不印 `note:`**（§10.6 第 4 點寫會印）：它只讀設定檔給的一個位址，看不出後面有幾個 pod。
    一頁說明改成請部署的人在那種情形不要填 `metrics_url`。
12. **request 的 `error` 是在 `projections` 階段判 null**，出處是規格 §7.2 的表，不是 §10.5 寫的 Q18。
13. **「砍的那一刻有一個 `take` 在跑」對逐篇的 owner 也檢查**（§10.3 只為湊批寫）：逐篇的 owner 等那個 activity 時跑的是
    `take_removals`，型別不同，這項檢查在那裡不會判錯。
14. **計數器的 family 不在 metrics 文字裡時，那一項失敗**（原本讀成 0，`stops: 0`、`expired: 0` 會對著一份沒有這些計數器的文字通過）。
    family 在、這個 projection 還沒有 series 仍然讀成 0：在本機啟動後讀過一次 `api` 的 metrics，還沒有任何交付時
    `kp_handoff_offers_total`、`kp_handoff_answers_total`、`kp_handoff_offers_expired_total` 都已經有 `# HELP` 與 `# TYPE` 兩行，
    `kp_handoff_stops_total` 每個 projection 是 0。
15. **`retry_after_start_s` 只用 Temporal 的時鐘**：attempt 2 的 `started_time` 減 attempt 1 的（SDK 對這個欄位的說明：
    「When this attempt was started」；sdk-core 的 `start_from_poll_resp` 把 server 回的 `started_time` 原樣帶上來），
    不再經過驅動程式與子行程的時鐘。**其他從 A₀ 起算的判定仍然假設驅動程式的主機與
    Temporal server 的時間差不到 1 秒**：`stop_to_done_s` 的下限 `step` − (砍掉 − A₀) 要把 A₀ 從 Temporal 的時鐘經過子行程的時鐘
    換到驅動程式的時鐘。server 快超過約 1 秒，`stop_to_done_s` 會低於下限；慢超過約 15 秒，會高於上限。本機是同一台機器。
16. **舊行程還沒到停點就結束時，馬上回報並帶它的結束碼**（第 8 點原本要等滿 120 秒）。在本機用一個啟動就以 3 結束的 owner
    跑過一次情境 19：2.0 秒後判「沒有確立」，訊息帶 `exited with code 3`。
17. **子行程的 store 檔沒有鎖**：讀檔到換檔之間，兩個同時的寫入會掉一個。這四個情境一次只寫一份文件或一批，碰不到；
    要同時寫之前先加鎖（`owner.py` 的 `shortcut:`）。

**量到的結果**（2026-12-15，本機，假模型端點；`wait_s` 60、`write_window_s` 75、`max_failed_reports` 8，湊批的 window 3 秒、
size 4）。這一節裡沒有對應證據檔的數字（下面三次執行的表與它們改算的 `step` + 1.01、更早的一次、history 的筆數、實作前錄的 75.06 與
60.00 秒、兩份證據檔的執行時間 667 與 658 秒、`served_after_done_s` 的最大值 0.47、第 14 點啟動時讀的 metrics、第 16 點的 2.0 秒）
來自 log 沒有留在 repo 的執行；repo 裡留的只有證據檔那一次。只跑這四個情境的三次是在 `2f88394d` 的 `tools/` 上，12 項都通過。
那之後 `tools/` 還改過：`e36368be` 的事前拒絕（第 10 點），覆核後的 `c7076054` 與 `4996759a`（第 4、14、15、16 點；判定變嚴或換了算法，沒有放寬）。
在交付的程式上跑的是證據檔那一次（`2c81b327`，和情境 1 到 16 一起跑，29 項都通過，667 秒），值在一頁說明的「時間」。
下面是那三次的值：秒，驅動程式的時鐘，「/」分開三次。`retry_after_start_s` 那一列是當時經過驅動程式時鐘的算法；
改用 Temporal 的時鐘後（第 15 點），這三次與兩次證據檔都是 `step` + 1.01 秒：

| 名稱 | 19 | 20 | 21 | 22 |
|---|---|---|---|---|
| `step`（驅動程式給的）| 95 | 95 | 110 | 125 |
| `stall_shown_s` | 60.17 / 60.16 / 60.11 | 75.05 / 75.48 / 75.49 | 59.19 / 59.22 / 59.13 | 74.23 / 74.28 / 74.24 |
| `offered_again_s`（從 L 或 C） |  |  | 90.23 / 90.17 / 90.06 | 105.61 / 105.67 / 105.33 |
| 第二次 `take`（從砍掉） |  |  | 89.02 / 88.95 / 88.84 | 104.41 / 104.47 / 104.11 |
| attempt 2 的第一個呼叫（從砍掉） | 96.00 / 96.00 / 95.99 | 95.99 / 95.99 / 95.98 | 109.78 / 109.77 / 109.76 | 124.77 / 124.77 / 124.76 |
| `stop_to_done_s` | 96.03 / 96.03 / 96.01 | 96.02 / 96.01 / 96.01 | 109.84 / 109.83 / 109.87 | 124.85 / 124.86 / 124.85 |
| `stop_to_served_s` | 96.41 / 96.36 / 96.34 | 96.29 / 96.12 / 96.15 | 110.27 / 110.27 / 110.07 | 125.30 / 125.29 / 125.26 |
| `retry_after_start_s` | 96.03 / 96.03 / 96.02 | 96.03 / 96.03 / 96.03 | 111.01 / 111.01 / 111.01 | 126.01 / 126.01 / 126.01 |
| `takeover_s` | 0.22 / 0.21 / 0.21 | 0.20 / 0.20 / 0.20 | 0.26 / 0.26 / 0.28 | 0.28 / 0.28 / 0.28 |

更早的一次（驅動程式是 `bd754ae5`，判定還沒有拿掉三個到不了的條件、列的三項檢查還沒有合成一項，而且那次執行當中
`verdict.py` 正在改）也是 4 項都通過，值和上面差不到 0.5 秒；它不算在這三次裡。

21、22 砍在 `gate` 之後約 1.2 秒（等到一行空的 `take` 再加 0.2 秒），19、20 是 0.02 秒左右。
證據檔的那一次與它的前一份（`2f88394d`，29 項都通過，658 秒，在 git 歷史裡）的值，和這三次差不到 0.5 秒。
離判定的範圍最近的：證據檔這一次 19 的 `done` 在砍掉後 95.90 秒（下限約 94.97；其他幾次是 96.0）；20 的 stall 在 C 之後 75.01 秒
被看到（下限 74）；22 最晚的一列在驅動程式讀到 `done` 的回答時已經是 `served`（`served_after_done_s` −0.00，下限 −1）；
前一份證據檔 21 的第二次 `take` 在 L 之後 90.02 秒（下限 89）。`served_after_done_s` 最大是 0.47（上限 1.5），其他的上限都還有 4 秒以上。

**§10.4 第 8 步的答案：成立。** 四種的恢復時間都是 A₀ 起算的 `step` 加 Temporal 重試前的約 1 秒（`retry_after_start_s`），
不是 `wait_s` 或 `write_window_s` 加 30 秒：

- **逐篇（19、20）。** 那份文件全程只被 `take` 一次。平台在 T + 60、C + 75 秒結束交付（那一列帶 stall），再 30 秒後可以再交
  （砍掉後約 90、105 秒），但沒有人拿：`done` 在砍掉後 96 秒，來自同一個 activity 的 attempt 2 與舊 token。20 的 105 秒
  比 `step` 晚，這次設定下看不出「沒有人拿」；19 的 90 秒看得出來（90 到 96 秒之間沒有第二次 `take`）。
- **湊批（21、22）。** 再交在 L 之後 90.1 到 90.2 秒、C 之後 105.3 到 105.7 秒被新行程拿走（`wait_s` + 30、`write_window_s` + 30），
  但排在死掉的那一輪後面，什麼都沒做；attempt 2 的第一個呼叫在第二次 `take` 之後 20.8 到 20.9 秒（21）、20.3 到 20.7 秒（22），`done` 緊接著。
  那份寫入因此用掉兩次交付，其中一次算沒有成功。
- **§10.5 列的三個可能和平台不一致的地方**都沒有出現：時間窗結束的 stall，`occurred_at` 減 `taken_at` 落在
  `write_window_s` 到 `write_window_s` + (C − T) + 2 秒之間（判定通過；實作前錄的一次 22 是 75.06 秒，19 是 60.00 秒）；
  19 與 22 裡舊 token 的 `confirm` 都答 `write`，`time_left_s` 74.99；`write` 到 `done` 只隔 0.01 到 0.03 秒：
  輪詢落在裡面時看到的必須是 stall 還在（不然判不過），每一次都沒有判不過；有沒有哪一次真的落在裡面，沒有記下來。
- **次數與指標**照 §10.6：每份文件 `take` 1、1、2、2 次；`kp_handoff_offers_total` 加 1、1、8、8，
  `kp_handoff_offers_expired_total` 加 1、1、4、4，`kp_handoff_stops_total` 不變；20、22 砍之前 `write` 的回答已經加了 1、4。
- Temporal 的 `describe()` 每次都顯示被砍的 activity `STARTED`、attempt 1，湊批沒有 `STARTED` 的 `take`；
  workflow 以同一個 run id `COMPLETED`；store 只有新行程的一次寫入。

**沒有量的**：Temporal 先到的順序（19 在 `wait_s` 比 `step` 長時、§10.9 第 4 點的 (b)）；`step` 遠大於 `wait_s` 時湊批 owner 的
多次沉默（§10.6 的一般情形）；部署的實例。

**history 的長度：21、22 的 `step` 最多 300 秒，逐篇的不受限。** 湊批的 workflow 在等待的那段每 0.5 秒（driver 給的 `poll`）
`take` 一次；`examples/per_resource.py` 在 history 到 `events`（4000）筆之後不再做完整的 `take`、只拿 removal，等進行中的 generation
結束就 continue-as-new：第二次 `take` 不會發生，run id 也會換，這兩項就判不了。這一段是讀範例得到的，沒有跑過超過上限的情形。

- **量到的速度**（四次執行各自的 Temporal 資料庫，四次的值幾乎相同）：21 是 1126 筆、子行程的行前後 111 秒；22 是 1280 筆（一次 1291）、
  126 秒；每秒 10.1 到 10.2 筆，每次空的 `take` 約 11.2 筆。4000 筆大約在 390 秒。
- **上限 300 秒**：300 秒約 3070 筆，是 4000 的 77%，留四分之一。21 的 `step` 是 `wait_s` + 50，所以 `wait_s` 超過 250 秒的實例不跑 21；
  22 的 `step` 是 `write_window_s` + 50，`write_window_s` 超過 250 秒不跑 22：登記得到的最大值 300 秒（`step` 350，約 3580 筆，90%）
  落在不跑的那一邊。本機的 60、75 不受影響。
- **逐篇的 19、20 不設上限**：19、20 的 history 四次都是 489 筆、96 秒，每秒 5.1 筆（等那個 activity 時每 2 秒拿一次 removal，
  每次約 11.4 筆）。`step` 最長的情形是 `write_window_s` 300：20 是 320 秒，約 1630 筆；19 在 `wait_s` 312 到 330 之間時改用
  `wait_s` + 20，最多 350 秒，約 1780 筆。都不到 `IndexRun.events`（4000）的一半。
- 這個上限只對 driver 現在的 `poll` 成立。要在 `wait_s` 長的實例上跑 21，做法是讓 `poll` 跟著 `step` 放大，另外決定。

## 11. #630：範例 owner 的 heartbeat，與 worker 的幾種停法

狀態：**使用者 2026-12-16 確認**（「都接受建議」：§11.10 的 A 到 M 都照建議的那一項，I 的三點也是；I 第 3 點最後的連帶問題
「有 heartbeat 的 21 要不要進發布預演」沒有附建議，仍然待答，屬於 #609 的範圍）。2026-12-16 寫，依據：`dev` `a3ef082c`；
`temporalio` 1.34.0，它帶的 sdk-core 是 `e163abd6`。§11.1 到 §11.11 是確認當時的文字：寫的時候 `examples/`、driver 都還沒有改，
也沒有跑端到端；實作與它不同的地方記在 §11.12。§10 是 #625 確認當時的文字，不回頭改。
「規格」「指南」同 §10。Temporal 的行為都先給出處（§11.2 的 T1 到 T12）；只讀了程式、沒有跑過的標「讀到」，
從出處推出來的標「推論」。要你決定的集中在 §11.9 與 §11.10。

### 11.1 先核對的：票的背景裡的五個說法

| # | 票上的說法 | 核對 |
|---|---|---|
| 1 | `temporalio` 不裝 signal handler | 成立（讀到）：py 的原始碼裡沒有 `add_signal_handler` 或 `signal.signal`。Python 3.12 自己對 `SIGTERM` 的處置是 `SIG_DFL`（跑過 `signal.getsignal`，沒有載入 `temporalio`）：沒有接的行程收到 `SIGTERM` 直接結束。載入 SDK 之後是不是仍然這樣，S1 會量到 |
| 2 | `graceful_shutdown_timeout` 預設 0：關閉一開始就 cancel，然後等 activity 全部結束才返回 | 成立：T7、T8 |
| 3 | thread 不會被 cancel 打斷，所以關閉可能等得比 pod 的寬限時間久 | **前半成立，後半要改。** cancel 之後 thread 確實繼續跑；但範例的 `run_in_thread` 是 `asyncio.to_thread`，activity 的 coroutine 在 cancel 的當下就結束（T10），`Worker.shutdown()` 不必等 thread。行程之後還留著，是因為 Python 結束前等 thread 做完（T11），不是因為 worker 還沒關完 |
| 4 | 關閉時被 cancel 的 activity，Temporal 是馬上重試還是等逾時，沒有讀到答案 | **讀到了：馬上重試。** sdk-core 把這種 cancel 當成一次可重試的失敗回報，不等逾時（T9）。所以把 `SIGTERM` 接到 `Worker.shutdown()` 會讓恢復變快，thread 裡的工作再長也一樣；#625 結案時我對你說「可能不會變快」是錯的。沒有跑過，範圍 4 要量的就是這個 |
| 5 | worker 只從 heartbeat 的回應得知 activity 已經逾時或被 cancel（`CODING_STANDARDS.md`）| **對 cancel 成立，對逾時在這一版不成立。** 1.34.0 的 sdk-core 自己在 worker 上計時，逾時後約 5 秒 cancel，不需要 heartbeat（T5）。指南寫只拿移除的 `take`「量到的是時限後約 5 秒」就是它。`CODING_STANDARDS.md` 那一句在實作的 PR 裡改 |

### 11.2 用到的 Temporal 行為與出處

官方文件的引文 2026-12-16 逐句對過原頁（Temporal 的兩頁與 man7.org 抓下來比對字串；Kubernetes 的是 `kubernetes/website` 裡那一頁的原始檔）。
「core」是 `temporalio/sdk-core` 的 `e163abd6`（`temporalio` 1.34.0 的 submodule），「py」是裝在 `.venv` 的 `temporalio` 1.34.0。

- **T1 heartbeat timeout 到了就重試。** Temporal 文件 [Detecting Activity failures](https://docs.temporal.io/encyclopedia/detecting-activity-failures)
  的 Heartbeat Timeout：「A Heartbeat Timeout is the maximum time between Activity Heartbeats.」「If this timeout is reached, the
  Activity Task fails and a retry occurs if a Retry Policy dictates it.」
- **T2 Temporal 不會停下還在跑的程式。** 同一節：「The Temporal Service doesn't stop the Activity code that's running on the Worker.」
- **T3 送到 server 的 heartbeat 被節流到 heartbeat timeout 的 0.8 倍，最多 60 秒。** 同一頁 Throttling：「If `heartbeatTimeout` is
  provided, `heartbeatTimeout * 0.8`; otherwise, `defaultHeartbeatThrottleInterval`」「`defaultHeartbeatThrottleInterval` is 30 seconds
  by default, and `maxHeartbeatThrottleInterval` is 60 seconds by default.」程式：core `worker/activities.rs` 的 `record_heartbeat`
  （`heartbeat_timeout.mul_f64(0.8)`，再和 `max_heartbeat_throttle_interval` 取小）；py 的 `Worker` 預設 60 與 30 秒。
  第一次呼叫立刻送，節流期間只記最後一次，期滿送出（core `activity_heartbeat_manager.rs` 的 `record`、`handle_throttle_completed`）。
- **T4 heartbeat timeout 不會比 start-to-close 長。** 同一頁：「The Heartbeat Timeout is also capped at the Start-To-Close Timeout.」
- **T5 逾時之後，worker 自己在約 5 秒後 cancel 那個 activity。** 同一頁 What happens to an attempt that times out（講 TypeScript、Python、
  .NET、Ruby 的 SDK）：「About 5 seconds after either one expires, they cancel the Activity even if it doesn't Heartbeat.」程式：core
  `ActivityLocalTimers`（`local_timeout_buffer_for_activities` 預設 5 秒）。heartbeat 的那個計時器在每次 heartbeat 的 RPC **結束**時重設，
  成功或失敗都重設（`handle_report_completed` 在 RPC 的每一種結果之後都會被呼叫）。
- **T6 server 要 cancel 一個 activity，只能經由 heartbeat 的回應。** 同一頁 Activity Heartbeat：「Activity Cancellations are delivered to
  Activities from the Temporal Service when they Heartbeat.」已經逾時的 activity 再送 heartbeat，server 回 NotFound，core 把它轉成 cancel
  （`activity_heartbeat_manager.rs`）。
- **T7 `Worker.shutdown()` 等所有 activity 結束才返回。** py 的 README（Worker Shutdown）：「The `shutdown()` invocation will wait on all
  activities to complete, so if a long-running activity does not at least respect cancellation, the shutdown may never complete.」
  Temporal 文件 [Worker Shutdown Behavior](https://docs.temporal.io/encyclopedia/workers/worker-shutdown)：「In all cases, the Activity
  context is canceled」「Core - The Worker shutdown will not complete while the Activity completes.」
- **T8 `graceful_shutdown_timeout` 預設 0，過了這段時間才 cancel。** py `Worker.__init__`：`graceful_shutdown_timeout: timedelta = timedelta()`，
  說明是「Amount of time after shutdown is called that activities are given to complete before their tasks are cancelled.」
  bridge 一律把它傳給 core（0 也傳）；core 在關閉開始後睡這段時間，再對所有還沒結束的 activity 發 cancel，理由 `WorkerShutdown`
  （`ActivityTaskStream::streamify`）。
- **T9 因 worker 關閉而 cancel 的 activity，回報成一次可重試的失敗。** core `WorkerActivityTasks::complete` 的註解：「We report cancels for
  graceful shutdown as failures, so we don't wait for the whole timeout to elapse, which is what would happen anyway.」回報的是
  `ApplicationFailureInfo`，type `WorkerShutdown`、`non_retryable: false`（`worker_shutdown_failure()`）。所以它照 Retry Policy 重試，
  **也算一次 attempt**。
- **T10 cancel 一個 async activity 是 cancel 它的 asyncio task。** py `_RunningActivity.cancel`：`self.task.cancel("Activity cancelled")`。
  `CancelledError` 在 coroutine 目前的 `await` 丟出；範例的 `run_in_thread` 只包 `Exception`，`CancelledError` 原樣往外，thread 繼續跑到完
  （Python 停不了一個 thread）。cancel 之後那個 coroutine 不會再送任何 handoff 呼叫。
- **T11 Python 行程要等 thread 裡的工作做完才結束。** CPython 3.12：`asyncio.run` 結束時等預設 executor 的 thread
  （`asyncio/runners.py`：`loop.shutdown_default_executor(constants.THREAD_JOIN_TIMEOUT)`，300 秒後放棄等待）；之後直譯器結束時
  `concurrent/futures/thread.py` 的 `_python_exit` 還會 `join` 每一條 executor 的 thread，沒有時限。`kp_canonicalization` 的 worker
  進入點因此在關閉後呼叫 `os._exit(0)`（`src/kp_canonicalization/cli.py`）。
- **T12 容器裡的 PID 1 收不到沒有 handler 的 `SIGTERM`。** `pid_namespaces(7)`（man-pages 6.20）：「Only signals for which the "init"
  process has established a signal handler can be sent to the "init" process by other members of the PID namespace.」從上層 namespace
  送的也一樣，只有「SIGKILL or SIGSTOP are treated exceptionally: these signals are forcibly delivered when sent from an ancestor PID
  namespace.」Kubernetes 文件 [Pod termination](https://kubernetes.io/docs/concepts/workloads/pods/pod-termination/)：「The kubelet
  triggers the container runtime to send a TERM signal to process 1 inside each container.」「The default
  `terminationGracePeriodSeconds` setting is 30 seconds.」「The container runtime sends `SIGKILL` to any processes still running in any
  container in the Pod.」

沒有讀到的：worker 連不到 Temporal 時 heartbeat 的 RPC 多久才回錯誤（決定 T5 的計時器會不會到期）；正常關閉之後 workflow task
是不是馬上改由別的 worker 接（§10.1 第 3 點量到 `SIGKILL` 之後要等 sticky queue 的 10 秒）。後者範圍 4 會量到。

### 11.3 heartbeat 由誰送、多久一次、timeout 多長

**由誰送：activity 自己開一個旁邊的 task 定時送，不帶任何 details。**

- 範例的貴工作在 thread 裡，而 thread 裡不能直接呼叫 `activity.heartbeat()`：py 的 `_heartbeat` 用 `asyncio.create_task`，
  要在 event loop 的那條 thread 上（讀到）。所以「工作每完成一項送一次」只能由 coroutine 在兩個 `await` 之間送。
- `per_document.py` 的寫入只有一項（一次 `embed`），沒有「每一項」可言；`per_resource.py` 的生成有，它現在每份文件前已經對平台送
  `working`。只靠「每一項送一次」的話，heartbeat timeout 要長過最慢的一項（一次模型呼叫可能幾分鐘），恢復就快不起來。
- 旁邊的 task 定時送，恢復時間才能短。它只證明行程與 event loop 活著；一旦有它，再加「每一項也送一次」不會多偵測到任何東西。
  卡住不動的 thread 仍由 `step`（start-to-close）與 owner 自己對每個外部呼叫設的期限處理，和 canonical 這一側的三層一樣
  （`knowledge-platform-processing-inference-capacity.md` 的 Q4）。進度已經由 `working` 報給平台，那是 Source 看得到的。
- 不帶 details：T1 只需要 heartbeat 本身；details 會跟著逾時的失敗回到 workflow（指南〈workflow 只傳識別，資料在 activity 裡讀〉），
  不帶就沒有東西可以漏。驗收的「details 不含文件內容或識別值」用一個測試判：每一次 heartbeat 的 details 都是空的。
- 照抄的人要守一個條件，寫進檔頭：會擋住 event loop 的工作一律放 thread（範例已經這樣做）。旁邊的 task 跑在 event loop 上，
  event loop 被擋住的時間接近一個 heartbeat timeout 時，Temporal 會把一個還活著的 attempt 判成逾時（推論，從 T3：節流期滿時
  core 用自己的計時器送出期間記到的最後一次，期間一次都沒有記到就不送）。

**多久一次：heartbeat timeout 的四分之一**，由 activity 從 `activity.info().heartbeat_timeout` 算，不多加輸入。
實際送到 server 的間隔由 SDK 節流決定（T3），是 timeout 的 0.8 倍；呼叫得比這個密不會多送。timeout 60 秒時是每 15 秒呼叫一次，
和 canonical 這一側的「至少每 15 秒」相同。沒有設 heartbeat timeout 時不送。

**timeout 多長：workflow 的輸入，和 `step` 並列（暫名 `beat`），預設值要你定（§11.10 A）。** 規格與 Temporal 文件都沒有給數字，
文件只說「For _long-running_ Activities, we recommend using a relatively short Heartbeat Timeout and a frequent Heartbeat.」
數字的意思（推論，從 T1、T3）：

| `beat` | 送到 server 的間隔 | 一次送出的 heartbeat 可以晚到多久 | worker 被 `SIGKILL` 到 Temporal 判定逾時 |
|---|---|---|---|
| 30 秒 | 24 秒 | 6 秒 | 6 到 30 秒 |
| 60 秒 | 48 秒 | 12 秒 | 12 到 60 秒 |
| 120 秒 | 60 秒（上限）| 60 秒 | 60 到 120 秒 |

「可以晚到多久」是 `beat` 的 0.2 倍：送出的間隔是 0.8 倍，期限是 1 倍。這一欄太小的代價：對 Temporal 的連線慢一下
（一次 heartbeat 的 RPC 連同它的重送超過這個時間），一個還活著的 attempt 被判逾時，貴的工作重做一次、用掉三次 attempt 的一次，
而且新舊兩次同時跑（§11.5）。對照：現在沒有 heartbeat 時是 `step`，300 與 1800 秒。

### 11.4 哪些 activity 加

兩個範例的 `execute_activity_method` 一共 9 處，分三類：

| activity | 現在的逾時與重試 | 加不加 | 理由 |
|---|---|---|---|
| `per_document.py` 的 `write`、`remove`；`per_resource.py` 的 `generate`、`remove`（都經過 `_step`）| `step`，3 次 | **加** | 票要的兩個（寫入、生成）之外，兩個 `remove` 走同一個 `_step`：在那裡加 `heartbeat_timeout` 就都有了。`per_resource.py` 的 `remove` 要重新產生頁，也是長的；它停一個 `step`，Source 在刪除後 10 分鐘起看到 `DELETION_STALLED` |
| 兩個範例主迴圈的 `take`；兩個 `give_up` | `step`；`take` 是預設的重試（不限次數）、`give_up` 3 次 | **加（建議；§11.10 F）** | 它們很短，但逾時也是 `step`。worker 在 `take` 裡被砍，主迴圈停一個 `step`，那段時間整個 projection 都不拿新的工作（§10.3 為了避開這個情形才在空的 `take` 之後 0.2 秒砍）。規則因此只有一句：逾時是 `step` 的 activity 都送 heartbeat |
| 兩個 `take_removals`；`still_removing` | `removal_poll`，1 次 | **不加** | 逾時本來就短、只試一次，下一次輪詢補上。檔頭與指南〈歷史長度與同時進行的變更〉寫的「不需要 heartbeat」講的是它們被掛住時由 worker 自己 cancel（T5），仍然成立，不動 |

### 11.5 `step` 的下限，與「舊的那一次還活著、重試已經開始」

**檔頭那一條現在保證什麼。** 危險的順序是：第一個 attempt 的寫入還在 thread 裡（它的 window 還開著），重試來 `confirm`，
平台照規格答 `write` 與剩下的時間（§7.4 Confirmations：「A token already let through answers `write` again while its window is open,
its `seq` is still the record's, that `seq` is not acknowledged and the target stands, with the time left and without extending the
window」），重試寫入並回報 `done`，window 提早結束，同一筆紀錄的下一個變更（移除、或新一版的寫入）被放行並寫完，
然後第一個 attempt 的寫入才落地：它仍在自己的期限內，儲存的期限檢查會放行。結果是移除之後舊內容回來，或新版被舊版蓋掉。
現在的規則（`step` 大於最後一次 `confirm` 之前的工作加 `write_window_s`）擋的是「重試因為 start-to-close 才開始」這一條路：
到 `step` 時第一個 attempt 的 window 一定已經結束。

**重試會在舊的那一次還活著時開始的四條路**（推論，從 T1、T5、T9、T10；`重試間隔` 現在是預設的 1 秒）：

| # | 怎麼發生 | 重試何時開始 | 舊的那一次何時不再送 `confirm` | `step` 的下限擋得住嗎 |
|---|---|---|---|---|
| 1 | start-to-close 到了，worker 活著 | A₀ + `step` + 重試間隔 | 約 `step` + 5 秒被自己的 worker cancel（T5）| 擋得住（現在的規則）|
| 2 | worker 正常關閉（`SIGTERM` 有接）| cancel 的當下 + 重試間隔 | cancel 的當下（T10）；thread 跑到行程結束 | **擋不住。今天就有，和 heartbeat 無關** |
| 3 | 加了 heartbeat 之後：worker 活著，但 heartbeat 超過 `beat` 沒有送到（連不到 Temporal、event loop 被擋住、行程被暫停）| 最後送到的 heartbeat + `beat` + 重試間隔 | 沒有確立（§11.2 最後一段）：連不到的期間可能一直不停 | **擋不住** |
| 4 | worker 被 `SIGKILL` | 同上 | 被砍的當下；已經送到儲存伺服器的寫入仍可能落地 | 擋不住；但舊的一方只剩已經送出的那一筆寫入 |

**所以兩個答案：**

- **`step` 的下限改不成另一條 `step` 或 `beat` 的規則。** 第 2 到 4 條路的重試不等 `step`，而 `beat` 是從最後一次 heartbeat 算的，
  和 attempt 做到哪裡無關。
- **儲存自己的期限檢查不夠。** 它保證舊的寫入不會晚於它自己的期限落地，不保證它落在重試的 `done` 之前。
  暴露的時間有上限：舊的那一次 `confirm` 之後的一個 `write_window_s` 之內（建議 60 秒，最多 300 秒），而且要同時成立三件事：
  舊的寫入卡在儲存裡還沒落地、重試在這段時間裡重做完並寫入回報、同一筆紀錄的下一個變更也在這段時間裡被放行並寫完。

這是規格沒有寫的：規格用 write window 保證「window 開著時不交給任何人」，沒有說同一個 token 被兩個還活著的 attempt 同時拿著時
owner 該怎麼辦。三個做法，要你定（§11.10 B）：

- **(a) 重試不早於上一個 attempt 結束後的一個 write window。** `_step` 的 `RetryPolicy` 加 `initial_interval`，值是 workflow 的新輸入
  （登記的 `write_window_s` 加 10 秒，預設 70 秒；和今天 `step` 要大於登記值是同一種對應。餘裕要大於 T5 的 5 秒：第 1 條路裡
  舊的那一次到被自己的 worker cancel 之前還能送 `confirm`），並把 `backoff_coefficient` 設成 1：py 的預設是 2.0，
  不改的話第二次重試要等兩個 window。重試開始時，上一個 attempt 開過的 window
  一定已經結束，所以重試的 `confirm` 得到的是新的 window（§7.4：「A token that asks again after its window has ended is judged as any
  token is: `write`, with a new window」）。第 1、2、4 條路都擋住；`step` 的下限簡化成「長過整個 activity」。
  第 3 條路裡 worker 連不到 Temporal 卻一直做下去的情形擋不住，寫明。代價：每一次重試都晚一個 window（模型呼叫失敗的重試也是）；
  worker 停掉後的恢復是 `beat` 加一個 window（預設 60 + 70 秒，對照現在的 1800 秒）；停在 `confirm` 之後的，window 一定先到期，
  列顯示 `PROGRESS_STALLED` 幾秒到十幾秒、算一次沒有成功的交付（今天也是這樣）。
- **(b) 不加規則，檔頭把這一條改成陳述暴露的範圍**（上面那一段）。恢復最快（`beat` 加 1 秒），程式最少。
  代價：範例少了一條它現在有的保證；照抄的 owner 在每一次重新部署（第 2 條路）都有這個機會，雖然要三件事同時成立。
- **(c) 由儲存擋：** 寫入帶版本條件，移除留下墓碑。唯一完整的做法，但它是每個 owner 的儲存都要做的新義務，屬於規格與指南，
  不是這張票的範圍；選它就另開一張票，這張票先照 (b) 寫。

### 11.6 worker 的進入點，與指南怎麼寫

**進入點（§11.10 C）。** 範例沒有附進入點，owner 最常遇到的停法（重新部署的 `SIGTERM`）因此沒有可以照抄的寫法。建議在 `examples/`
放一個十幾行的函式：把 `SIGTERM`、`SIGINT` 接到一個事件，事件一來就離開 `async with worker`（就是 `Worker.shutdown()`），
和 `kp_canonicalization` 的 worker 進入點同一個寫法。放 `examples/` 的理由：driver 的 `tools/e2e/owner.py` 直接用它，
範圍 4 量到的就是 owner 會照抄的那一段；指南引用它，由現有的比對測試守著。

- `graceful_shutdown_timeout` 不設（SDK 的預設 0，T8；§11.10 K）：關閉一開始就 cancel。設成 G 秒的意思是「再給 G 秒做完，做不完才 cancel」，
  只對剩下不到 G 秒的 activity 有用，而且 G 要小於 pod 的寬限時間（預設 30 秒，T12）。這一段寫進指南當說明，範例不替 owner 選一個值。
- 關閉之後不呼叫 `os._exit`（§11.10 K）：留在 thread 裡的工作讓行程多活到它做完或 pod 的寬限時間到（T11）。這不影響恢復時間（T9 的回報在
  cancel 的當下就送了），只影響舊 pod 多久消失；指南寫明，範例不加。

**指南〈上線須知〉第 2 點（§11.10 D）。** 改成每種停法一列的實測表：等多久、哪個設定決定它（`beat`、重試間隔、`step`、pod 的寬限時間），
拿掉「沒有量」。另外兩件事建議標成「本文的建議」（指南原本就把規格的義務和本文的建議分開寫）：長的 activity 送 heartbeat；
進入點把 `SIGTERM` 接到 `Worker.shutdown()`。理由是實測的差距（幾十秒對一個 `step`）與每次重新部署都走這條路。
這一點改到一項義務的說法時照 `docs/agents/doc-review.md` 過 review。

### 11.7 幾種停法：預期與怎麼量

都在有 heartbeat 的範例上跑，逐篇與湊批各一次，判定照 §10.3 的做法（停的那一刻前後夾住，夾不住判「沒有確立」；每項判定有反例測試）。
「重試間隔」在 §11.10 B 選 (a) 時是那個 window，選 (b) 時是 1 秒。預期都是推論，量了才算數。

| # | 停法 | 預期 | 出處 |
|---|---|---|---|
| S1 | `SIGTERM`，進入點沒有接（子行程不是 PID 1）| 行程立刻結束，結束碼 −15；其餘和 `SIGKILL` 相同：重試在最後一次 heartbeat 之後 `beat` + 重試間隔 | §11.1 第 1 點、T1 |
| S2 | `SIGTERM` 有接，activity 停在 `await` 上（`confirm` 之前）| 行程自己結束，結束碼 0；舊的 attempt 以 `WorkerShutdown` 失敗結束；重試在 `SIGTERM` 之後一個重試間隔開始，和 `beat`、`step` 都無關；那份文件全程一次 `take` | T7 到 T10 |
| S3 | `SIGTERM` 有接，`confirm` 之前 thread 裡的工作比寬限時間長；driver 在寬限時間到時送 `SIGKILL` | 重試開始的時刻和 S2 相同（回報在 cancel 的當下就送了）；舊行程不會自己結束，結束碼 −9；`SIGTERM` 之後舊行程沒有任何 handoff 呼叫、沒有寫入。和 S2 的差別在舊行程怎麼結束，不在恢復時間 | T9、T10、T11 |

- **怎麼做。** S2 用現有的 `confirm` 停點。S3 要一段卡在 thread 裡的工作：範例的貴工作（`embed`、`summarize`）是模組裡的函式，
  driver 換不掉；換得掉的是儲存（本來就是 driver 的子類別），所以讓 activity 的第一個 thread 呼叫（`FileIndex.get`、`FileWiki.held`）
  在那裡等，`examples/` 不動（§11.10 L）。driver 的「寬限時間」是它自己等的秒數（建議 10 秒），不是登記值。
- **判什麼。** 每一種報「從停掉到那一列 `served`」的秒數與那份文件的 `take` 次數，連同平台指標的差（§10.6 第 4 點）。
  重試開始的時刻不對著「停掉的那一刻」判：`SIGKILL` 與 S1 之後，Temporal 從**最後一次送到的 heartbeat** 起算（T1、T3），
  所以判「attempt 2 的 `started_time` 減掉被停的 activity 最後一次 heartbeat 的時間」落在 `beat` + 重試間隔到再多幾秒之間。
  最後一次 heartbeat 的時間從 Temporal 的 `describe()` 讀（pending activity 的 `last_heartbeat_time`，欄位在 SDK 的 proto 裡；
  沒有跑過），兩端都是 Temporal 的時鐘。另外判一項：attempt 2 開始得比 A₀ + `step` 早，差距至少是 `step` 的一半
  （driver 給的 `step` 遠大於 `beat` 加重試間隔）。「由 heartbeat timeout 決定，不是 `step`」靠的是這一項。
  S2、S3 對著 `SIGTERM` 送出的時刻判。
- **PID 1 量不到，只寫推論。** 容器裡的 worker 通常是 PID 1，沒有接的 `SIGTERM` 根本送不到它（T12）：它照常做到 pod 的寬限時間結束，
  才被 `SIGKILL`。所以「沒有接」在容器裡不是「和 `SIGKILL` 相同」，而是「晚一個寬限時間的 `SIGKILL`」，那段時間裡做得完的 activity
  會做完。driver 的子行程不是 PID 1，本機是 macOS，量不到。建議不另外模擬（讓子行程忽略 `SIGTERM` 量到的只是兩段已知時間相加），
  指南照 T12 寫成推論並標明沒有量（§11.10 G）。
- **沒有 heartbeat 的對照跑哪幾種：只跑 S2，兩個範例各一次。** 它回答 LLM-Wiki 現在的 worker 最需要的一題：不加 heartbeat、
  只把 `SIGTERM` 接上，重新部署就不必等一個 `step`（T9 和 heartbeat 無關）。S1 在沒有 heartbeat 時就是 #625 量過的 `SIGKILL`；
  S3 的恢復和 S2 是同一個回報，不重跑。
- **「沒有 heartbeat」怎麼給，不在 `examples/` 加選項。** driver 把 `beat` 給成不小於 `step` 的值：heartbeat timeout 不會比
  start-to-close 長（T4），決定恢復時間的又是 `step`。驗收的負向對照用同一個做法：同一個情境、`beat` 等於 `step`，
  上面「比 A₀ + `step` 早」那一項必須不通過（「最後一次 heartbeat 之後 `beat` + 重試間隔」那一項在對照裡仍然成立：
  最後一次 heartbeat 就是 activity 開始時立刻送的那一次，所以它分不出兩者）。
- **第 3 條路（舊的還活著、heartbeat 沒送到）不在票的三種停法裡。** 做得到：`tools/e2e/owner.py` 掛一個 SDK 的 activity interceptor，
  到停點之後把 heartbeat 吞掉，行程照常活著。要不要多量這一種由你定（§11.10 H）。

### 11.8 情境 19 到 22 怎麼變（票的範圍 3 的三點）

停點不變（§10.2 的表）；變的是誰先到。驗收要的是「恢復時間由 heartbeat timeout 決定，不是 `step`」，所以 driver 給這四個
execution 一個短的 `beat`（建議 10 秒：每 2.5 秒呼叫一次，送到 server 的間隔 8 秒）與一個**和登記值無關**的 `step`。

**第一點：只跑「平台再交先到」這個確認要重新看。** 加了 heartbeat 之後，只要 `beat` 加重試間隔比 `wait_s` 短，先到的就是 Temporal
的重試，四個情境都一樣；「平台再交先到」只會出現在沒有 heartbeat（或 `beat` 很長）的 owner 身上。四個情境的新預期（推論）：

| | §11.10 B 選 (a)：重試間隔是一個 window | 選 (b)：重試間隔 1 秒 |
|---|---|---|
| 19、21（停在 `confirm` 之前）| `beat` + window 比 `wait_s` 短時：沒有 stall，每份一次 `take`，沒有到期的交付 | 同左，約 `beat` + 1 秒 |
| 20、22（停在 `confirm` 答 `write` 之後）| window 先到期：stall 從 window 結束顯示到重試的 `done`；每份一次 `take`、一次沒有成功的交付；重試的 `confirm` 在 window 結束之後，得到新的 window | 重試的 `confirm` 落在還開著的 window 裡，得到 `write` 與剩下的時間；沒有 stall、沒有到期的交付 |
| 平台指標的差（§10.6 第 4 點）| `offers` 1、1、4、4；`expired` 0、1、0、4 | `offers` 1、1、4、4；`expired` 都是 0 |
| 每個情境多久 | `beat` + window + 10 秒，本機現在的登記（75 秒）約 95 秒起 | 約 `beat` + 2 秒 |

選 (a) 時本機的順序要另外安排（§11.10 E）：登記是 `wait_s` 60、`write_window_s` 75，重試間隔 85 秒，`beat` 10 秒時 21 的重試
（約 L + 94 秒）和平台再交（L + 90 秒）撞在一起，判不出先後；上表「`beat` + window 比 `wait_s` 短」在本機也不成立。

**第二點：沒有 heartbeat 的 owner 的實測要不要留成情境。** 做法是 §11.7 的「`beat` 不小於 `step`」，`examples/` 不必留舊的寫法。
§10 的判定（stall、30 秒後再交、舊 token 接手、每份 2 次 `take`）原封可用，只是重試的時刻多一個重試間隔。選項在 §11.10 I。
注意 #609 的裁示把 19、20、22 放進每次發布預演的通過條件：這三個號碼的內容會變，預演跑哪一組要一起定。

**第三點：情境 21 在 `wait_s` 超過 250 秒時不跑，這個限制還在不在。** 那個限制來自 21 的 `step` 是 `wait_s` + 50 秒，而湊批範例等待時
每秒約 10 筆 history（§10.13）。有 heartbeat 的 21 不再讓 `step` 跟著 `wait_s`：情境的長度是 `beat` 加重試間隔，和 `wait_s`、`step` 都無關，
所以**在 `wait_s` 1800 的實例上也跑得了，限制消失**，不需要讓輪詢間隔跟著 `step` 放大。還綁著的只有兩處：

- 選 (a) 時情境長度含一個 window：登記 `write_window_s` 超過約 250 秒的實例，21、22 仍然不跑（同一個 history 的理由）。選 (b) 時沒有上限。
- 沒有 heartbeat 的那一組（第二點留下來的話）照舊受限：它的 `step` 仍然跟著 `wait_s`。建議不為它做輪詢間隔的放大：
  預演要的 21 已經可以用有 heartbeat 的版本在長的 `wait_s` 上跑。

#609 的裁示「21 等到能在長的 `wait_s` 上跑才進預演」因此可以重新看（§11.10 I）。

### 11.9 規格與文件沒有寫的（不自己定，列給你）

1. **同一個 token 被兩個還活著的 attempt 拿著時，owner 怎麼保證舊的寫入不落在新的 `done` 之後。** §11.5；§11.10 B。
2. **heartbeat timeout 的預設值。** 規格沒有，Temporal 文件只說「relatively short」。§11.10 A。
3. **一次 worker 停掉用掉三次 attempt 的一次。** 正常關閉的 cancel（T9）與 heartbeat 逾時都算一次 attempt；範例的 `maximum_attempts=3`
   表示同一個 activity 連續遇到三次（例如生成要 20 分鐘、期間重新部署三次），`give_up` 就回報 `STEP_FAILED`，平台照失敗的間隔再交。
   今天 `SIGKILL` 也是這樣算，只是每次要等一個 `step`，很難連續三次；恢復變快之後比較容易碰到。規格沒有說 owner 自己的重試該幾次。
   §11.10 J。
4. **容器裡 PID 1 的 worker 沒有接 `SIGTERM` 時的恢復時間**：只有 T12 的推論，沒有量。§11.10 G。
5. **worker 連不到 Temporal 但還連得到平台與儲存時，舊的 attempt 多久停下來**：沒有確立（§11.2 最後一段、§11.5 第 3 條路）。

### 11.10 要你確認的

**A. 範例裡 heartbeat timeout 的預設值。**
- 意思：`IndexRun`、`WikiRun` 的新輸入（暫名 `beat`）；Temporal 超過這麼久沒收到 heartbeat 就重試那個 activity。
- 影響誰：照抄範例的 owner（LLM-Wiki、RAG）；他們可以自己給別的值。
- 現在的值：沒有 heartbeat，等的是 `step`（300、1800 秒）。
- (a) 60 秒（建議）：容得下一次 heartbeat 晚 12 秒；和 canonical 這一側的 60 到 150 秒同一級，呼叫間隔同為 15 秒。
- (b) 30 秒：恢復快一倍，只容得下晚 6 秒，誤判的代價是整輪生成重做。

**B. 舊的 attempt 還活著時的寫入（§11.5）。**
- 意思：重新部署或逾時之後，重試可能在舊的寫入還沒落地時就寫完並回報，接著的移除或新版被舊的寫入蓋掉。
- 影響誰：照抄範例的 owner 的儲存正確性（刪掉的內容回來）；也決定恢復多快、情境 19 到 22 的預期。
- 現在的值：靠 `step` 大於工作加 window 擋住逾時那一條路；正常關閉那一條路今天就沒有擋。
- (a) 重試不早於一個 write window（建議）：`RetryPolicy` 一個參數與一個輸入；恢復多一個 window。
- (b) 不加規則，檔頭寫明暴露的範圍：恢復最快。
- (c) 由儲存用版本擋：另開票，這張票先照 (b)。

**C. worker 進入點的寫法放哪裡。**
- 意思：把 `SIGTERM` 接到 `Worker.shutdown()` 的那十幾行（§11.6）。
- 影響誰：owner 團隊照抄的起點；範圍 4 量的是不是他們會抄的那一段。
- 現在的值：範例沒有進入點；指南只有一句話。
- (a) 放 `examples/`，driver 與指南都用它，測試比對（建議）。
- (b) 只放指南：driver 量的是它自己的寫法。

**D. 指南寫成建議，還是只陳述。**
- 意思：〈上線須知〉第 2 點除了實測表，要不要叫 owner 做兩件事（長的 activity 送 heartbeat、進入點接 `SIGTERM`）。
- 影響誰：讀指南的 owner 團隊；改到義務的說法時要過 doc review。
- 現在的值：那一點只陳述事實與 #625 的數字，並有一句「這種停法沒有量」。
- (a) 兩件事標成「本文的建議」（建議）。
- (b) 只陳述事實與數字。

**E.（只在 B 選 (a) 時）本機的 19 到 22 怎麼排開重試與平台的再交。**
- 意思：B(a) 之下重試在最後一次 heartbeat 之後 `beat` + 85 秒；本機登記 `wait_s` 60、`write_window_s` 75，平台再交在 90 與 105 秒，會撞在一起。
- 影響誰：只有本機的端到端流程。`tools/e2e/up.py` 的 `HANDOFF` 三個 e2e projection 共用。
- 現在的值與限制：兩個值都要大於 55 秒（`run.py`：`HOLD_CAP_S` + `GATE_MARGIN_S`，情境 9、11、14、15 的停住靠它），所以 `write_window_s` 不能改短。
- (a) 本機的 `wait_s` 從 60 改成 120（建議）：19、21 的重試（約 95 秒）比 `wait_s` 早 25 秒，先到的是 Temporal；20、22 是 window（75 秒）先到期、
  重試在它之後約 20 秒、再交（105 秒）之前約 10 秒。代價：情境 15 與沒有 heartbeat 的那一組各多等約 60 秒，預設集合的總時間實作時量。
- (b) 不改登記，driver 的 `beat` 用 40 秒：重試約在 125 秒，落在第二次 `take` 之後、它到期之前，四個情境的順序和 §10 相同（平台再交先到），
  每個約 2 分鐘；Temporal 先到的順序只剩單元測試與 `wait_s` 長的實例看得到。

**F. 主迴圈的 `take` 與 `give_up` 也送 heartbeat（§11.4 第二列）。**
- 意思：票只點名兩個長 activity；這兩個很短，但逾時同樣是 `step`。
- 影響誰：照抄範例的 owner：worker 正好在 `take` 裡被砍時，整個 projection 停多久。
- 現在的值：停一個 `step`（300、1800 秒）；#625 的 driver 特意避開這個時刻。
- (a) 加（建議）：規則是「逾時是 `step` 的 activity 都送」。
- (b) 不加，只加經過 `_step` 的四個；`take` 那個情形在指南寫成還在的限制。

**G. PID 1 的情形只寫推論、不模擬（§11.7）。**
- 意思：容器裡沒有接 `SIGTERM` 的 worker 要等 pod 的寬限時間才被 `SIGKILL`；本機量不到。
- 影響誰：指南〈上線須知〉第 2 點會留一句標明沒有量的推論。
- (a) 照這樣（建議）。
- (b) 加一個讓子行程忽略 `SIGTERM` 的模擬情境：量到的是寬限時間加上已經量過的 `SIGKILL`。

**H. 要不要多量「舊的還活著、heartbeat 沒送到」（§11.7 最後一點）。**
- 意思：票的三種停法之外的第四種：行程沒有停，Temporal 卻判它逾時並開始重試。
- 影響誰：B 的答案有沒有實測支持；多一個情境與它的判定。
- 現在的值：沒有量過；§11.5 第 3 條路全是推論。
- (a) 量一次，逐篇、舊的那一次停在 `confirm` 答 `write` 之後的儲存寫入裡（建議）：B 選 (a) 時預期重試的 `confirm` 在舊 window 結束之後、
  拿到新的 window；選 (b) 時預期重試的 `confirm` 落在舊 window 裡、拿到剩下的時間。
- (b) 不量，維持票寫的三種停法。

**I. 範圍 3 的三點。**
1. **只跑「平台再交先到」的確認**：(a) 19 到 22 改成有 heartbeat 的版本，預期照 §11.8 的表，先到的是 Temporal（建議）；
   (b) 另外再跑一次讓平台先到的 21（`beat` 比 `wait_s` 長）。
2. **沒有 heartbeat 的實測**：(a) 四個都留成要指定才跑的情境，給新的號碼，判定沿用 §10，約 7.5 分鐘（建議：
   LLM-Wiki 現在的 worker 就是這個樣子，而且「舊 token 接手再交出去的交付」只有這一組看得到）；
   (b) 只留一個當負向對照；(c) 只留在文件當紀錄，刪掉這部分的判定。
   連帶：發布預演的通過條件（#609 的裁示：19、20、22）改成跑有 heartbeat 的這三個、沒有 heartbeat 的那三個，或都跑。
   建議跑有 heartbeat 的（就是範例現在的樣子），沒有 heartbeat 的不進預演。
3. **21 的 250 秒限制**：(a) 有 heartbeat 的 21 不再受 `wait_s` 限制，不做輪詢間隔的放大；沒有 heartbeat 的那一組維持不跑（建議）；
   (b) 仍然替沒有 heartbeat 的那一組做放大。連帶：有 heartbeat 的 21 要不要進發布預演（#609 當時排除它的理由消失了）。

**J. 範例的 `maximum_attempts` 維持 3（§11.9 第 3 點）。**
- 意思：同一個 activity 失敗幾次之後 `give_up` 回報 `STEP_FAILED`、交還平台；worker 每停一次用掉一次。
- 影響誰：照抄範例的 owner；長的生成期間連續重新部署三次時，那一批回報 `failed`，平台照失敗的間隔再交。
- 現在的值：3。
- (a) 不改，在指南〈上線須知〉寫明（建議）。
- (b) 調大：告訴我要幾次。

**K. 進入點不設 `graceful_shutdown_timeout`、關閉後不呼叫 `os._exit`（§11.6）。**
- 意思：前者是關閉後再給 activity 幾秒做完；後者是關閉後不等 thread 就結束行程。
- 影響誰：照抄進入點的 owner：重新部署時剩幾秒就做完的 activity 會不會被重做；舊 pod 多久消失。
- 現在的值：沒有進入點。SDK 的預設是 0 秒；`kp_canonicalization` 的 worker 兩個都有（一個命令列選項，預設 0；`os._exit(0)`）。
- (a) 兩個都不放進範例，指南說明各自的作用（建議）。
- (b) 範例給一個值（例如 20 秒，小於 pod 預設的 30 秒寬限）並在關閉後 `os._exit(0)`。

**L. S3 的「thread 裡的工作」用儲存的第一次讀取代替貴的工作（§11.7）。**
- 意思：票寫的是 thread 裡的（貴的）工作比寬限時間長；範例的 `embed`、`summarize` 是模組函式，不改 `examples/` 就換不掉。
- (a) 卡在儲存的第一次讀取（`get`、`held`）：同樣是 `confirm` 之前、thread 裡、cancel 打不斷（建議）。
- (b) driver 在子行程裡把 `per_document.embed`、`per_resource.summarize` 換成會等的函式（執行時改模組屬性）。

**M. `CODING_STANDARDS.md` Temporal workers 的那一句照 §11.1 第 5 點改。**
- 意思：「A worker hears of an Activity timeout or cancel only through a heartbeat response」對逾時在 1.34.0 不成立（T5）。
- 影響誰：之後照這一句寫測試的人；票把這一句列在「本票要守」。
- (a) 在實作的 PR 裡改成：cancel 只經由 heartbeat 的回應；逾時由 worker 自己在約 5 秒後 cancel（建議）。
- (b) 不在這張票改，另外處理。

### 11.11 實作時才定的，與實作時一併做的

- 新輸入的名字、進入點函式放哪個檔、情境的號碼（17、18 留給 #609）、各個判定的餘裕秒數：開工時定，量到不穩再調，結果記在 §11 的實作小節。
- 檔頭的說明照 §11.10 B 的答案重寫；「只拿移除的 `take` 不需要 heartbeat」那幾句不動。
- 行為和規格不同時照票的範圍 6：開成自己的票，連結記在 #630；driver 的判定若和平台不一致，先停下來回報。

### 11.12 實作時改掉的地方、測試清單與量到的結果

§11.1 到 §11.11 是確認當時的文字，沒有回頭改。情境的號碼（17、18 留給 #609）：

| # | owner | 停在哪裡 | 怎麼停 | heartbeat |
|---|---|---|---|---|
| 19、20、21、22 | 同 §10.2 | 同 §10.2 | `SIGKILL` | 有（`beat` 10 秒）|
| 23、24、25、26 | 同 19 到 22 | 同 19 到 22 | `SIGKILL` | 沒有：#625 的四個，`beat` 等於 `step`、重試間隔 1 秒 |
| 27、28 | 逐篇、湊批 | `confirm` 之前、產生到 2/4 | `SIGTERM`，進入點沒有接（S1）| 有 |
| 29、30 | 逐篇、湊批 | 同上 | `SIGTERM`，`examples/worker.py` 的 `serve` 接（S2）| 有 |
| 31、32 | 逐篇、湊批 | activity 的第一次儲存讀取，在 thread 裡 | 同上，10 秒後 `SIGKILL`（S3）| 有 |
| 33、34 | 逐篇、湊批 | 同 29、30 | 同 29、30 | 沒有（`beat` 等於 `step`）|
| 35 | 逐篇 | `confirm` 答 `write` 之後的儲存寫入，在 thread 裡，30 秒後落地 | 不停：從停點起它的 heartbeat 不再送出（§11.10 H）| 有 |

實作與筆記不同、或筆記沒有寫到的：

1. **沒有 heartbeat、被砍的那一組（23 到 26）重試間隔給 1 秒，不是 window 加 10 秒。** 你確認的是「判定沿用 §10」：§10 的 `step`
   公式與 300 秒的上限算的是「逾時後 1 秒重試」，間隔換成一個 window 就不成立。所以這一組等於 #630 之前的範例：`beat` 等於 `step`
   （T4：heartbeat timeout 不會比它長），`retry_after` 1 秒，判定與 §10 的測試原封不動，只改了號碼。
2. **本機的 23 走的是「Temporal 先到」。** launcher 的 `wait_s` 改成 120 之後，`restart_step` 給 23 的 `step` 仍是 95 秒，96 秒比 120 秒早，
   所以預期沒有 stall（§10.4 的表裡「規格的建議值」那一欄的順序，#625 沒有跑過）。24、25、26 仍是平台先到：25 的 `step` 是 170 秒，
   26 是 125 秒。
3. **有 heartbeat 的情境一律預期每份文件一次 `take`。** 登記值讓平台的再交先被拿走（重試預定的時刻晚於期限加 30 秒減 8 秒）時，
   driver 事前判「沒有確立」，不另外實作那個順序的判定：那個順序由 25、26 看。本機的 22 離這條線 10 秒（重試約在 `confirm` 後 95 秒，
   再交在 105 秒）。
4. **重試預定的時刻和期限差不到 10 秒時也判「沒有確立」**（`RACE_S`，沿用 §10 的值），例如 `wait_s` 100 的實例上的 19。
5. **driver 的兩個主要 workflow（預設情境用的）`retry_after` 給 1 秒**，`beat` 用範例的預設 60 秒。預設的情境不停任何 worker，
   沒有 attempt 會在失敗之後還活著；照範例的規則給 85 秒的話，情境 8（儲存的讀取連續失敗三次）要多等 170 秒。`run.py` 的 `SOON_AGAIN_S`。
6. **`take` 這種很快就回來的 activity 可能一次 heartbeat 都沒送。** 旁邊的 task 要等 activity 第一次讓出 event loop 才跑；對著記憶體裡的
   平台，`take` 不讓出就結束了。對真的平台它是一次 HTTP 呼叫，會讓出。量到的 19 到 22，被砍的 `write`、`generate` 都在開始時送了一次。
7. **`serve` 結束時把 `SIGTERM`、`SIGINT` 的 handler 拿掉**（筆記沒有寫）：它在別人的行程裡被呼叫時不留下東西。
8. **S3 的停點是儲存的第一次讀取**（§11.10 L 的 (a)）；35 的停點是儲存的寫入：driver 的 `FileIndex.put` 等 30 秒再寫（`LAND_S`）。
9. **35 裡舊行程在它的寫入落地之後、重試預定的時刻之前被砍掉。** 不砍的話重試會被同一個行程拿走（它還在 poll），而它的 heartbeat
   仍然被吞掉。判定看三件事：Temporal 顯示 attempt 2 已經排定、失敗的原因是 heartbeat 逾時的那一刻，store 檔還沒有任何寫入；舊的寫入
   落在它自己的 window 裡；重試的 `confirm` 晚於舊的寫入落地、也晚於 window 結束。新行程發現儲存已經有那一版，`confirm` 之後直接 `done`，
   所以 store 的唯一一次寫入是舊行程的。
10. **判定重試的時刻用三個量。** 被砍與沒接 `SIGTERM` 的：attempt 2 的開始減 attempt 1 的開始（都是 Temporal 的時鐘），要落在
    「最後一次 heartbeat（`describe()` 的 `last_heartbeat_time`）減 attempt 1 的開始，加 `beat`，加重試間隔」減 1 秒到再多 6 秒；
    另外要早於 `step` 的一半（負向對照不通過的是這一項）。正常關閉的：attempt 2 的開始減 `SIGTERM` 送出的時刻，要在重試間隔減 0.5 秒
    到加 6 秒之間（driver 的時鐘）。
11. **停法用兩樣東西分開**：行程的結束碼（−9、−15、0），與停掉之後 Temporal 顯示那個 activity 的樣子：被砍或沒接 `SIGTERM` 的是
    `STARTED`、attempt 1；正常關閉的是 `SCHEDULED`、attempt 2、上一次失敗的 type 是 `WorkerShutdown`；35 是 `SCHEDULED`、attempt 2、
    上一次失敗是 heartbeat 逾時。
12. **照抄過範例的團隊不必換 execution。** 範例的測試讓 `IndexDocuments` 與 `GenerateWiki` 各照 #630 之前的排法跑一次、錄下 history
    （經 `_step` 排的那一步，`write` 或 `generate`，沒有 heartbeat timeout、用預設的重試；`take` 是繼承來的迴圈排的，已經是新的排法；
    兩段都沒有 `give_up`），在新的 workflow 上重播一致（`test_a_run_recorded_before_the_heartbeat_replays_on_the_run_with_it`、
    `test_a_resource_run_recorded_before_the_heartbeat_replays_on_the_run_with_it`；負向對照是
    `test_a_changed_loop_fails_the_replay_of_a_run_the_old_one_recorded`）。指南〈歷史長度與同時進行的變更〉記了這一點。
13. **`beating` 放在 `@activity.defn` 上面也會跑**（跑過，一次性的檢查，不在 repo 裡）：`temporalio` 1.34 的 `_Definition.from_callable`
    把定義的 `fn` 換成 worker 拿到的那個 callable，`functools.wraps` 又把定義帶到外層，所以兩種順序都送 heartbeat（各 3 次，`beat` 2 秒、
    activity 1.2 秒）。範例維持 `@activity.defn` 在上、`@beating` 在下的寫法，檔頭不寫「一定要在下面」。
14. **負向對照和 §11.7 寫的不同。** §11.7 要「同一個情境、`beat` 等於 `step`，『比 A₀ + `step` 早』那一項必須不通過」。driver 對
    23 到 26 用的是 §10 的判定（第 1 點），不是有 heartbeat 的那一套，所以端到端流程裡沒有一次是這一項判不過。這一項判得出一個到
    `step` 才重試的 owner，只在單元測試裡看過：19、21、27 各一筆這樣的紀錄，都判不過
    （`test_a_retry_that_waited_for_the_activity_timeout_fails_the_scenarios_with_a_heartbeat`）。23 到 26 在端到端給的是同一個量在
    沒有 heartbeat 的 owner 上的值（重試在 `step` + 1 秒）。
15. **35 的 stall 照 write window 判日期**（覆核後改）：`_row_shown` 原本只對 `stop` 是 `written` 的用「`write_window_s` 到
    `write_window_s` + (C − T) + 2 秒」的範圍，35（`writing`）拿到的是 `wait_s` 那一種的範圍。現在跟著 `limit` 走，和 `_spec`、`_bracket` 一樣。
16. **覆核時加的兩點推論，沒有量。**（a）滾動部署時新舊兩版的 worker 同時在跑：新程式的 workflow task 排出帶 heartbeat timeout 的
    activity，可能被沒有 `@beating` 的舊 worker 拿到，它不送 heartbeat，比 `beat` 長的 activity 就逾時、用掉三次嘗試的一次；所以
    `@beating` 先部署，或和設 heartbeat timeout 的 workflow 程式同時部署。（b）範例的預設值（window 60、`beat` 60、`retry_after` 70）
    下的順序和本機量到的不同：停在 `confirm` 之後的，window 一定先結束（`retry_after` 比 window 長），一定有一次 stall 與一次沒有
    成功的交付；平台的再交（window 結束後 30 秒，停掉之後約 90 秒）可能比重試（停掉之後 82 到 130 秒）早，那時 `per_resource.py` 拿它，每份文件被
    `take` 兩次，和 25、26 一樣。兩點都寫進了指南。

**測試清單**（seam 和 §10.11 相同：範例在真的 Temporal dev server 上對記憶體裡的平台，`tests/test_handoff_examples.py`；判定是純函式，
`tests/test_e2e_verdict.py`；子行程的包裝與 store，`tests/test_e2e_run.py`）：

| 驗收 | 測試或反例（判定必須失敗）|
|---|---|
| 長 activity 有 heartbeat，恢復由 heartbeat timeout 決定 | 範例：heartbeat 被擋下的 `write`、`generate` 在 `beat`（1 秒）重試，上一次的失敗是 heartbeat 逾時，`step` 是 60 秒；兩個範例的 `take`、寫入或生成、`give_up`、`remove` 排出去時都帶 heartbeat timeout，也都真的送了 heartbeat。判定：重試比「最後一次 heartbeat 加 `beat` 加間隔」早 2 秒、晚 6 秒；Temporal 沒有收到 heartbeat；heartbeat 晚 4 秒時預期跟著晚 |
| 負向對照 | 範例：heartbeat 不擋時，比 `beat` 長的 `write` 在第一次 attempt 做完。判定：重試等到 `step` 加間隔才來（等同 `beat` 等於 `step`）時，19、21、27 都判不過（只在單元測試裡；第 14 點） |
| heartbeat 的 details 不含內容或識別值 | 範例：一次比 `beat` 長的 `write` 送出的每一次 heartbeat，details 都是空的 |
| 重試間隔 | 範例：失敗的 `write`、`generate` 第二次與第三次都在 `retry_after`（2 秒）之後，不是加倍。判定：20、22、35 的重試在舊 window 裡 `confirm` 判「沒有確立」；該有 stall 而沒有、不該有而有 |
| 進入點 | 範例：`SIGTERM` 經 `serve` 關閉 worker，thread 還卡著時 `serve` 在 15 秒內返回，那個 `write` 以 `WorkerShutdown` 失敗、由另一個 worker 重試，`beat` 與 `step` 都是 60 秒；`serve` 返回後 `SIGTERM` 的處置是 asyncio 拿掉 handler 後留下的預設；測試先裝一個無害的 handler，`serve` 沒裝 handler 時只有這個測試失敗，pytest 不會被 `SIGTERM` 結束 |
| 每種停法由 driver 判定 | 每種一組會通過的紀錄（17 個情境）；結束碼換成另一種停法的；Temporal 顯示的樣子換成另一種停法的；正常關閉的重試早 1 秒、晚 6 秒；沒有 thread 卡著卻 6 秒才結束；31、32 在停點之前已經 `confirm` |
| 情境 19 到 22 的新預期 | `plan` 對本機與建議的登記值給的輸入與預期；重試預定的時刻貼著期限、貼著平台的再交、超過 300 秒；`max_failed_reports` 是 1；湊批被拿兩次；重試之後又有第二輪的 `confirm`；21 的進度在重試之前變了（重試之後變是對的）|
| 35 | stall 的日期照 write window 判（第 15 點）；舊的寫入在 Temporal 重試之前就落地（或沒有讀到 store）；舊的寫入落在 window 之外；重試的 `confirm` 早於舊的寫入；寫入的是新行程 |
| 包裝與 store | `read` 停點印 `gate` 行並留在 thread 裡；`writing` 停點先擋掉 heartbeat、等到時間才寫入，並記下落地的時刻 |

**量到的結果**（2026-12-16，本機，commit `f16892ca`，假模型端點；證據 [`evidence-fake.json`](evidence-fake.json)，42 項全部通過，
三個對照組都如預期；登記 `wait_s` 120、`removal_wait_s` 60、`write_window_s` 75、`max_failed_reports` 8，湊批的 window 3 秒、size 4）。
秒，驅動程式的時鐘，從停掉的那一刻起算（35 是 heartbeat 開始不送到的那一刻）；「attempt 2 在 attempt 1 開始後」兩端都是 Temporal 記的；
`done` 是新行程收到 `done` 回答的時刻；「交付、到期、停止」是平台計數器在情境前後的差；「行程結束」是舊行程結束的時刻：

| # | 停法 | heartbeat | `step`、`beat`、`retry_after` | attempt 2 在 attempt 1 開始後 | 在 `SIGTERM` 之後 | 看到 stall | `done` | 每份 `take` | 交付、到期、停止 | 結束碼 | 行程結束 | 新行程起來 |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 19 | `SIGKILL` | 有 | 300、10、85 | 95.01 | — | — | 95.03 | 1 | 1、0、0 | -9 | 0.00 | 0.21 |
| 20 | `SIGKILL` | 有 | 300、10、85 | 95.01 | — | 75.01 | 95.03 | 1 | 1、1、0 | -9 | 0.00 | 0.23 |
| 21 | `SIGKILL` | 有 | 300、10、85 | 95.01 | — | — | 93.83 | 1 | 4、0、0 | -9 | 0.01 | 0.28 |
| 22 | `SIGKILL` | 有 | 300、10、85 | 95.00 | — | 74.11 | 93.82 | 1 | 4、4、0 | -9 | 0.01 | 0.28 |
| 23 | `SIGKILL` | 沒有 | 95、95、1 | 96.01 | — | — | 96.02 | 1 | 1、0、0 | -9 | 0.00 | 0.21 |
| 24 | `SIGKILL` | 沒有 | 95、95、1 | 96.01 | — | 75.41 | 96.02 | 1 | 1、1、0 | -9 | 0.00 | 0.20 |
| 25 | `SIGKILL` | 沒有 | 170、170、1 | 171.01 | — | 118.91 | 169.87 | 2 | 8、4、0 | -9 | 0.00 | 0.29 |
| 26 | `SIGKILL` | 沒有 | 125、125、1 | 126.01 | — | 74.12 | 124.88 | 2 | 8、4、0 | -9 | 0.00 | 0.27 |
| 27 | `SIGTERM` 沒接 | 有 | 300、10、85 | 95.01 | — | — | 95.03 | 1 | 1、0、0 | -15 | 0.00 | 0.22 |
| 28 | `SIGTERM` 沒接 | 有 | 300、10、85 | 95.01 | — | — | 93.88 | 1 | 4、0、0 | -15 | 0.01 | 0.29 |
| 29 | `SIGTERM` 接到關閉 | 有 | 300、10、85 | 85.04 | 85.01 | — | 85.05 | 1 | 1、0、0 | 0 | 0.03 | 0.25 |
| 30 | `SIGTERM` 接到關閉 | 有 | 300、10、85 | 86.25 | 85.01 | — | 85.11 | 1 | 4、0、0 | 0 | 0.04 | 0.29 |
| 31 | 同上，thread 卡住，10 秒後 `SIGKILL` | 有 | 300、10、85 | 85.02 | 85.00 | — | 85.03 | 1 | 1、0、0 | -9 | 10.01 | 10.24 |
| 32 | 同上，thread 卡住，10 秒後 `SIGKILL` | 有 | 300、10、85 | 86.24 | 85.01 | — | 85.12 | 1 | 4、0、0 | -9 | 10.01 | 10.30 |
| 33 | `SIGTERM` 接到關閉 | 沒有 | 300、300、85 | 85.04 | 85.01 | — | 85.03 | 1 | 1、0、0 | 0 | 0.04 | 0.25 |
| 34 | `SIGTERM` 接到關閉 | 沒有 | 300、300、85 | 86.25 | 85.01 | — | 85.11 | 1 | 4、0、0 | 0 | 0.07 | 0.31 |
| 35 | 不停，heartbeat 不送到 | 有 | 300、10、85 | 95.01 | — | 75.02 | 95.02 | 1 | 1、1、0 | -9 | 30.09 | 30.36 |

- 被砍與 `SIGTERM` 沒接的（19 到 22、27、28）：停的時候那個 activity 從它的第一個呼叫起跑了 0.02 到 1.26 秒，Temporal 收到的最後一次 heartbeat 都是開始時那一次
  （`last_heartbeat_after_start_s` 都是 0.00），所以重試在開始後 `beat` + `retry_after` = 95 秒（量到 95.00 到 95.01）。heartbeat 節流的那一段
  （最後一次送到的 heartbeat 最多早停掉 0.8 個 `beat`）沒有量到。
- 有 heartbeat 的 11 個（19 到 22、27 到 32、35）裡只有 20、22、35 看到 stall（從 `write_window_s` 結束起），每份文件都只被 `take` 一次：先到的都是 Temporal 的重試，
  和 §11.8 表的 (a) 欄相同（`offers` 1、1、4、4；`expired` 0、1、0、4）。

**§11 的推論，跑過之後：**

- **T9（關閉時被 cancel 的 activity 回報成可重試的失敗，Temporal 不等逾時就重試）：成立。** 29 到 34 停掉之後 Temporal 顯示那個 activity
  `SCHEDULED`、attempt 2、上一次的失敗 type `WorkerShutdown`；attempt 2 在 `SIGTERM` 之後 85.00 到 85.01 秒開始，就是 `retry_after`，
  和 `beat`、`step` 無關，沒有 heartbeat 的 33、34 也一樣。
- **`Worker.shutdown()` 不等 thread：成立，在範例的測試裡量到**（`test_a_worker_told_to_stop_hands_its_running_write_to_another_worker_at_once`：
  thread 卡著時 `serve` 在 15 秒內返回）。端到端看得到的是它的結果：31、32 的重試和 29、30 同一個時刻。
- **thread 還在跑時行程不會自己結束（T11）：成立。** 31、32 的行程到驅動程式 10 秒後送 `SIGKILL` 才結束（都是 10.01 秒，結束碼 −9）；
  沒有 thread 卡著的 29、30、33、34 在 0.03 到 0.07 秒內自己結束（結束碼 0）。
- **§11.1 第 1 點（載入 SDK 之後，沒接的 `SIGTERM` 仍讓行程直接結束）：成立。** 27、28 結束碼 −15，0.00 秒；其餘和 `SIGKILL` 相同。
- **35 的舊行程由自己的 worker cancel（T5）：讀到 log，時刻沒有量。** 舊行程的 log 有 `Completing activity as failed`（activity 2、attempt 1）
  與 `asyncio.exceptions.CancelledError: Activity cancelled`，停在 `run_in_thread` 的 `await`；thread 裡的寫入照樣在停點之後 30.0 秒、
  它自己的時間窗裡落地；重試的 `confirm` 在停點之後 95.01 秒，時間窗已經結束，得到新的時間窗。cancel 在哪一秒發生，log 沒有時間戳。

**沒有量的：** 容器裡的 PID 1（只有 §11.7 的推論，T12）；worker 被網路隔開、連不到 Temporal 卻連得到平台與儲存（§11.5 第 3 條路；35 的舊行程是
驅動程式砍掉的，不是自己停下來的）；部署的實例；範例的預設值 `beat` 60、`retry_after` 70（驅動程式給 10 與 85）；heartbeat 節流的那一段（上面）。

**一次拿掉一個條件**（§10.11 的做法，腳本不在 repo 裡）：`verdict.py` 從 `restart_step` 起每個 `if`、條件式與 comprehension 的條件換成 False，
`or` 的每一項換成 False、`and` 的每一項換成 True。第一次 208 個變體、10 個沒被 `tests/test_e2e_verdict.py` 抓到：2 個是改不了任何判定的條件，
刪掉（`plan` 裡 `due > limit + RETRY_S - AGAIN_MARGIN_S` 前面的 `stall and`，前者已經蘊含它；`_recovery` 裡的 `m["began"] is not None`：
`began` 與被停的 activity 的 id 出自同一行 `gate`，沒有 `began` 時沒有一個 pending activity 是那個 id，`beats` 是空的）；其餘 8 個各補了反例
（`max_failed_reports` 沒寫時的 `plan`；不是 35 的情境在 `write_window_s` 40 時不判「舊的寫入」；`served` 卻還帶 stall 的列；缺了停點前的
`confirm` 回答、缺了重試的 `confirm`、缺了 attempt 2 的紀錄都照判、不丟例外；`served_after_done_s` 的值；正常關閉的情境不拿「早於 `step`
的一半」判）。之後 206 個變體都被抓到（commit `ac2d3456`）。覆核後（第 15 點的改動；`plan` 與 `restart_step` 共用一個
`max_failed_reports` 的檢查，兩份各 3 個變體併成一份）再跑一次：203 個變體都被抓到（commit `8e8332d2`）。
範例的 #630 測試與包裝的兩個測試，每個都在被測的程式裡做一個改動、看它失敗過，清單在 commit `189e1e02` 的訊息裡。這一步找到一個漏洞：
拿掉 `generate`（或 `take`、`give_up`、`remove`）的 `@beating`，#630 的測試都還會過，因為兩個「Temporal 收不到」的測試在 interceptor 裡把
heartbeat 擋掉，有沒有 heartbeat 都一樣。補的測試對兩個範例各跑一次被放棄的步驟與一次移除，對著一個每次呼叫都讓 event loop 跑一輪的 fake
（第 6 點），判「送了 heartbeat 的 activity」等於「排出去時帶 heartbeat timeout 的 activity」，四個都在。

## 12. #638：canonical 階段失敗（情境 36 到 47）

依據：`dev` `878fc305`。「規格」是 [admission 規格](../../design/knowledge-platform-admission-spec.md)，「Source API」是
[Source API 文件](../../api/source-api.md)。本節的預期值寫在第一次跑之前（這一節單獨一個 commit）；跑出來和這裡不同的，寫在 §12.8 與 PR，
不改這裡的預期值。來源除了票上的範圍 1 到 6，還收了「從上傳到兩個 projection 都回報完成，每一種狀態組合是否合理」（#637）在
[留言 7846669340](https://github.com/davidlinnnn/data-ingestion/issues/638#issuecomment-7846669340) 交接的 S1 到 S12、P1 到 P9 裡的一部分（§12.7）。

### 12.1 失敗怎麼造

不改 `src/`、`examples/`，不加只為測試存在的設定（票的範圍 7）：

- **壞檔由驅動程式產生。** 截斷的 PDF（開頭是 `%PDF-`，上傳的型別檢查只看開頭）、加密的 PDF（`tools.e2e.failures.encrypt`，和 `tests/pdfs.encrypt` 同樣的做法；那個模組不在 `kp-admission` 的樹裡，#672）、65 頁的 PDF、
  超過 5 MiB 的 Markdown、Latin-1 的 Markdown、巢狀 101 層的引用、圖片目標對不到附件的 Markdown。
- **模型服務的錯由 launcher 的模型替身照文件裡的記號回應。** 記號是 `kpfault`、服務（`vlm`、`summary`、`d3`）、動作與 6 個十六進位字元連成的一個字。
  模型替身只在**那個服務**的請求裡找到記號才照做，所以一份 PDF 的表格裡放 d3 的記號，它的摘要照常回答。找的地方：摘要與 d3 的請求本文
  （文件的文字、d3 的 `state.reconstruction`）；VLM 的請求只帶圖片（Markdown 的 PNG 原樣送出，`standalone-picture-interpretation` 的
  `request`），所以記號放在 PNG 的一個 `tEXt` chunk 裡，模型替身解開請求裡的 data URL 找它。動作：`503`、`401`、`400`（那個 HTTP 狀態）、
  `invalid`（`200`，內容不是 JSON）、`hold`（扣住回應，直到驅動程式放行）。驅動程式可以對一個記號「放行」或「治好」（之後照常回答），
  並讀每個記號被套用了幾次。這幾個控制路徑只在 launcher 的模型替身裡；部署的實例沒有，用到它的情境在那裡判「沒有確立」。
- **custody 的物件由驅動程式動手。** launcher 把本機物件儲存的端點、bucket 與帳密寫進 `config.json`（只有本機的 launcher 寫；
  證據檔不抄它）。要在「平台已經開始處理、還沒讀主檔第二次」的那一刻動手，靠上面的 `hold`：Markdown 的 finalize 會再讀一次主檔
  （`stages/markdown.py` 的 `read_source`），所以扣住 VLM 的那段時間裡刪掉或覆寫主檔，finalize 就看得到。這樣不必和 dispatcher 搶時間。
- **沒有分類的 Activity 失敗（P7）：** 同樣在扣住時刪掉這份文件的 inventory 物件（`documents/{document_uid}/items/{key}/inventory.json`）。
  Markdown 的 finalize 一開始就讀它，`ObjectNotFound` 不是 `ProcessingFailure`，所以是 workflow 的兜底 `PLATFORM_ERROR`
  （`workflow.py` 的 `_failure_details`；測試 `test_an_unclassified_activity_failure_is_a_retryable_platform_error`）。

**模型的錯用 503，不用逾時。** 兩者在送出端是同一類（`ServiceUnavailable` → 項目的 `SERVICE_UNAVAILABLE`），逾時要等 30、60、120 秒乘三次，
一分鐘內做不完，又不能為了測試改 worker 的設定。逾時沒有跑。

### 12.2 每個失敗都判的（F1 到 F5）

R、S、Q 同 §3；B = `GET /v1/batches/{batch_id}`。「第一版」是這份文件第一次送就失敗；「已有舊版」是第一版已經 `ready`、新的一版失敗。

| # | 判定 | 出處 |
|---|---|---|
| F1 | R：`state`=`failed`、`phase`=null、`terminal_at` 非空、`projections`=[]。從 finalize 起每一次讀到的 R 只在 `queued` → `processing`/`canonical` → `failed` 裡往前走，沒有 `projections` 階段 | 規格 §5.5（「`projections` … stays empty for a request whose canonical processing failed」、狀態表）；Source API §6.1 |
| F2 | R.`error`：`reason` 是預期的；`domain`=`kp-canonicalization`；`metadata.cause` 是預期的（`source` 或 `platform`）；`retryable` 是預期的；`message`：`cause` 是 `source` 時非空、不是平台的固定句子；不是 `source` 時**恰好**是 "Processing failed for a platform reason; the platform owner is alerted."。不論哪一種，`message` 不含 `://`、`s3:`、`127.0.0.1`、`documents/`、`requests/`、`Traceback`、這份文件 custody 的 object key。各情境列的 `metadata` 鍵都在 | 規格 §5.5 Errors、§7.2（`source` 時是回報者的訊息，其他是固定句子）；Source API §6.2、§7 的例子（`domain`）；CODING_STANDARDS「Platform API」 |
| F3 | B：這個 item 的 `status`=`failed`，`request_id` 是 R 的 | 規格 §5.4（「Item statuses follow the item's own request」） |
| F4 | S.`latest`：`request_id` 是 R 的，`source_version` 是這一版，`state`=`failed`、`phase`=null，`error` 和 R.`error` 相同。第一版：`readiness`=`not_ready`，`canonical` 是 `not_ready` 而另外兩欄 null，`serving` 每一列 `not_ready`、`source_version` null。已有舊版：`readiness`=`ready_stale`，`canonical` 是 `stale`、舊版的 `source_version`、`canonical_revision_id` 和失敗前讀到的相同，`serving` 每一列 `stale`、舊版的 `source_version` | 規格 §5.6（`latest`、`canonical` 的 `stale`、`serving` 的 `stale`）、§7.1（「A Document whose newest Source Revision was rejected stays `ready_stale` while the projections serve the one before it」）；Source API §7 的例子（`PASSWORD_REQUIRED` 之後的 status） |
| F5 | 看到 `failed` 之後再等 5 秒（owner 每 0.5 秒、reference projection 每 1 秒拉一次）：A、B 在這一版 finalize 之後沒有任何一次 `take` 帶這份文件；Q：第一版時這份文件沒有任何結果；已有舊版時，這份文件的每一筆結果都是舊版的 `source_revision_id`，用舊版的詞查得到；A 的 store 是舊版的 `canonical_revision_id`（第一版時沒有這份） | 規格 §5.5（失敗的 request 沒有列，沒有交付）、§7.4（交付的是被接受的 Canonical Revision）；「沒有發生」的對照是情境 1 到 8：同一支驅動程式在那裡看得到 `take` 與查詢結果 |

**票的範圍 2 與規格不同的一點：** 票寫「readiness 與 `serving` 不變」。規格 §7.1 與 §5.6 寫的是新版失敗後 `readiness` 從 `ready` 變成
`ready_stale`、`canonical` 與 `serving` 從 `ready` 變成 `stale`（仍是舊版的 `source_version`），Source API §7 的例子也是這樣。
照規格判；三個 projection 提供的內容不變（F5）。

### 12.3 每個情境的預期值與出處

| # | 動作 | 預期（F1 到 F5 之外） | 出處 |
|---|---|---|---|
| 36 | 一個 batch，一個檔一份文件，第一版：PDF 的截斷檔（S1）、加密檔（S3）、65 頁（S4）；Markdown 的 5 MiB + 1 byte（S6）、Latin-1（S7）、巢狀 101 層（S8）、圖片目標對不到附件（S9）。每個 `reason` 一行結果 | `cause`=`source`、`retryable`=false；`reason` 依序 `CORRUPT_PDF`、`PASSWORD_REQUIRED`、`PAGE_LIMIT_EXCEEDED`、`SIZE_LIMIT_EXCEEDED`、`ENCODING_UNSUPPORTED`、`NESTING_LIMIT_EXCEEDED`、`ATTACHMENT_MISSING`；`metadata`：S4、S6 有 `limit` 與 `actual`（S4 `limit` 64、`actual` 65；S6 `limit` 5242880、`actual` 5242881），S8 有 `limit` 100 與 `line`，S9 有 `line` 與 `target`（驅動程式寫的目標） | Source API §5.5 的 `reason` 表與 `metadata` 段（Markdown 的五個）；§6.2（`cause` `source`：修好再送）；PDF 的三個：Source API 只在 §7 的例子出現 `PASSWORD_REQUIRED`，`CORRUPT_PDF`、`PAGE_LIMIT_EXCEEDED` 文件沒寫（§12.6），預期值照 `stages/prepare.py` 的契約與 `tests/stages/test_prepare.py` |
| 37 | 接 36 的 S1 與 S9：同一個 `source_version` "1"、修好的檔再送一次（每種格式一行） | 宣告與 finalize 收下（item 帶新的 `request_id`，和失敗的那個不同）；新的 R 照情境 1 的判定（`succeeded`、`ready`、三列 `served`、"1"）；Q 查得到新檔的詞 | Source API §6.2（「the rejected version's `source_version` may be reused」）、§10.3 `VERSION_CONFLICT`（「and that version was not rejected」） |
| 38 | PDF：第一版好的、等它 `ready`；第二版是截斷檔 | 第一版照情境 1 判；第二版 `CORRUPT_PDF`，F 的「已有舊版」 | 同 36；規格 §7.1 |
| 39 | Markdown 第一版，圖片帶 `vlm` `503` 的記號 | request **失敗，不是只讓那一張圖降級**：`ENRICHMENT_INCOMPLETE`、`cause` `platform`、`retryable` true、`metadata.item_id` 非空。記號至少被套用一次，否則「沒有確立」 | 規格 §7.2（「Canonical processing failed (any other cause), its own retries exhausted」：`failed`、固定句子）；每個項目都要有結果，沒有結果整份失敗，只有 `SERVICE_UNAVAILABLE` 時可重試（#57 B7、B9；`canonical_mapping.incomplete`；`tests/test_workflow.py` 的 `test_a_summary_past_its_budget_fails_the_request_retryably`）；Source API §6.2 最後一列 |
| 40 | Markdown 第一版，文字帶 `summary` `503` 的記號 | 同 39，`metadata.item_id` 是 `document-summary:#` | 同 39；`tests/stages/test_enrich_summary.py` |
| 41 | PDF 第一版，一頁帶表格，表格的一格是 `d3` `503` 的記號 | `QUALITY_CHECK_INCOMPLETE`、`platform`、`retryable` true；記號至少被套用一次，否則「沒有確立」（docling 沒有認出表格就沒有 d3 的請求） | `methods/d3_check` 的說明（「finalize fails the request with QUALITY_CHECK_INCOMPLETE, retryable when the service gave no answer」）；`tests/stages/test_check.py` |
| 42 | Markdown 第一版，圖片帶 `vlm` `invalid` 的記號（P4） | `ENRICHMENT_INCOMPLETE`、`platform`、`retryable` **false**、`metadata.category`=`method`；記號至少被套用兩次（格式錯的答案重送一次） | `canonical_mapping.incomplete`（不是 `SERVICE_UNAVAILABLE` 的結果被登錄、重跑會沿用）；`enrich_vlm.Sends.send` 的說明（「sent again at once the first time only」） |
| 43 | Markdown 第一版兩份，圖片各帶 `vlm` `401` 與 `vlm` `400` 的記號（P5）；各一行 | `INFERENCE_REQUEST_REJECTED`、`platform`；401 的 `retryable` true、400 的 false；`metadata.status` 是 "401"、"400" | `enrich_vlm.Sends.send` 的說明（「R for 401, 403, 404 and 3xx」）；`tests/stages/test_enrich_vlm.py` 的 `test_a_rejected_request_fails_the_document` |
| 44 | Markdown：第一版好的、`ready`；第二版的圖片帶 `vlm` `hold`，扣住時刪掉第二版主檔的 custody 物件，放行（P1） | `SOURCE_NOT_FOUND`、`platform`、`retryable` false；F 的「已有舊版」。扣住沒有發生（等 120 秒）就「沒有確立」。判完再宣告一次同樣的檔（#637 的「請一併判」，review 後加、在它第一次跑之前）：item 是 `unchanged`、帶失敗的那個 `request_id`，不要上傳，batch 已 `finalized`，`latest.request_id` 不變（情境 10 的 `verdict.resent`） | 規格 §7.2；`stages/markdown.py` 的 `read_source`；Source API §6.2 最後一列（不可重試：採用新的 method 版本後才重跑一次；「a non-retryable one is `unchanged`」）；規格 §6.4 |
| 45 | 同 44，扣住時把主檔覆寫成別的 bytes（P2） | `SOURCE_DIGEST_MISMATCH`、`platform`、`retryable` false；其餘同 44，再送也是 `unchanged` | 同 44 |
| 46 | 同 44，扣住時刪掉這份文件的 inventory 物件（P7） | `PLATFORM_ERROR`、`platform`、`retryable` true、`metadata.activity` 非空（原文記在證據檔）；`message` 是固定句子，不是 exception 的文字（exception 的文字含 object key）；其餘同 44 | `workflow._failure_details`；`tests/test_workflow.py` 的 `test_an_unclassified_activity_failure_is_a_retryable_platform_error`；規格 §5.5 Errors（「a platform failure's own message can be an exception's text」） |
| 47（指定才跑） | 接 39 的 503 那一份（#637 的 P9「接 P3 或 P7」；46 刪掉的 inventory「治」不回來，所以接 P3；第一版是接 43 的 401，review 後改）：看到 `failed` 之後驅動程式「治好」記號，等平台自己重跑 | 舊的 R 帶 `retried_by`；S.`latest.request_id` 換成那個新的 request；新的 R 的 `initiator` 不是 `source`；新的 R 的 `created_at` 減舊的 R 的 `terminal_at` 在 600 秒到 600 + scan 的週期 + 30 秒之間；新的 R 照情境 1 判（`succeeded`、`ready`、"1"）；舊的 R 仍是 `failed` | Source API §6.2 最後一列（「the platform re-runs it in a new request; follow `retried_by`, or the document status's `latest.request_id`」、「at intervals growing from 10 minutes」）、§6.1（`retried_by`、`initiator`）；規格 §5.6（`latest`）、§9（scan）；`scan.RETRY_FIRST` |

可重試的失敗（39、40、41、43 的 401、46）判完就刪掉那份文件（47 要用的 39 那份除外）：否則 10 分鐘後 scan 重跑它，又失敗一次，
落在後面情境的時間裡（情境 19 到 35 比對平台計數器的前後差）。

### 12.4 不判的

- 36 的 `CORRUPT_PDF`：截斷檔沒有文字，F5 的查詢沒有詞可查，這一項對它是空的（其餘六個檔都帶詞）。
- 37 的舊 request 的 `retried_by` 與新 request 的 `retry_of`：兩個都是 null，照設計，不判。Source API §6.1 說 `retry_of` 是「after a retryable failure」
  重送**同樣內容**時才有，修好的檔不是同樣的內容。`retried_by` 只認同一個 Source Revision：規格 §5.5（「the next `process` request of the same
  Source Revision that is not a platform refresh」）、`kp_admission/status.py` 的查詢（`n.source_revision_id = r.source_revision_id`）與
  `tests/admission/test_request_shown.py::test_retried_by_names_the_next_request_of_the_revision_and_source_version`；修好的檔內容不同，是新的
  Source Revision（#637 的報告 `docs/validation/637/README.md`：「不同的內容、同一個 `source_version` 再送，是新的 Source Revision」；Source API §1 的
  Version 是「One submitted state of a document」）。Source 不會因此跟丟：batch 的 item 給了新的 `request_id`，文件狀態的 `latest.request_id` 也是它
  （37 照情境 1 判的就是新的 request）。第一版這裡寫的是「文件沒有說，列給你」；2026-12-20 查證後改寫。兩個值仍記在證據檔。
- `support_ref`、`occurred_at` 的值：記在證據檔，不判。

### 12.5 預設與選項

36 到 46 進預設（每個一分鐘內，46 約 40 秒：finalize 的 Activity 重試 5 次）；47 要等 10 分鐘以上，`--scenarios` 加 `47` 才跑，且需要 39。
預設的集合從 23 項變成 42 項（36 的 7 項、37 的 2 項、43 的 2 項，其餘各 1 項）；加 `16` 是 44 項。發布預演的通過條數跟著改。
只啟動一種格式時，另一種格式的結果不跑也不列。對部署的實例：36、37、38 照跑；39 到 47 用到模型替身或物件儲存的控制，
設定檔沒有 `models_url` 與 `object_store` 時不跑也不列，印一行 `left out:`（和只啟動一種格式時一樣），證據檔記在 `left_out`。
第一版寫的是判「沒有確立」；review 指出那會讓對部署實例的預設指令一定失敗，改成這樣。所以部署實例上的預設是 33 項。
這條路實際跑過（2026-12-20，§12.8）。36 的兩個上限檔與釘住的 `limit` 值照預設的上限（`preflight.max_pages` 64、Markdown 的 `max_bytes` 5242880）；
上限是每個部署的設定，調高過的實例上這兩項判不過（一頁說明「對已部署的實例怎麼跑」）。驅動程式讀不到部署的上限，所以沒有做成跟著變。

### 12.6 規格與文件沒寫的（列給你，不自己定）

- **文件沒列的 `reason`**：`ENRICHMENT_INCOMPLETE`、`QUALITY_CHECK_INCOMPLETE`、`INFERENCE_REQUEST_REJECTED`、`SOURCE_DIGEST_MISMATCH`、`PLATFORM_ERROR`（平台的錯；
  Source API §6.2 說 `reason` 會增加、不要當成封閉的清單，Source 照 `cause` 決定要不要做事，所以這幾個不影響 Source 的動作）。
  第一版還列了 PDF 的來源錯 `CORRUPT_PDF`、`PAGE_LIMIT_EXCEEDED`：#645 在 Source API §5.6 列了 PDF 的 `reason` 表，已解決。
- 已解決：Source API §7 例子裡 `PASSWORD_REQUIRED` 的 `message` 是 "PDF needs a password"，程式當時回的是 "PDF cannot be opened or read"
  （和截斷檔同一句）。#643 改了程式，合併 `dev` 之後重跑的證據檔是新的句子（情境 36 不判這一句的原文，預期值沒有改）。
- 已查證，照設計：37 修好的檔用同一個 `source_version` 再送，舊 request 的 `retried_by` 是 null（§12.4：它只認同一個 Source Revision）。
- 非可重試的平台錯（44、45）：平台只在採用新的 method 版本後才重跑，而物件不回來的話那次也會失敗；Source 重送同樣的檔是 `unchanged`。
  #645 在 Source API §6.2 最後一列補了等不了時的兩條路（送新的內容，或刪掉文件再送）。本票只判重送是 `unchanged`，那兩條路沒有判。

### 12.7 #637 交接的，收了哪些

收：S1、S3、S4、S6、S7、S8、S9（36）；P1（44，造法不同：在 finalize 前不見，不是 prepare 前，見 §12.1）、P2（45，同）、P3（39、40）、
P4（42，只有 VLM）、P5（43）、P6（41）、P7（46）、P9（47）。
沒收：S2（零頁，可能和 S1 相同）、S5（PDF 的像素上限）、S10（附件的 bytes 壞掉：型別不符在上傳就被擋，要做一個型別對但解不開的檔）、
S11（101 張圖）、S12（Markdown 附件的像素上限）、P4 的摘要與 d3、P8（canonical 的 `PROGRESS_STALLED`：要停掉 canonical worker 或把
`KP_PIPELINES` 的期限調短，都要動 launcher 的登記，留給之後）。

### 12.8 跑出來的結果，與實作時改掉的地方

**和 §12.3 先寫的預期全部相同**（2026-12-20，本機，commit `4256fbc2`，合進 `dev` 的 #643、#644、#645、#650 與下面兩個驅動程式的修正之後，假模型；
證據檔 `evidence-fake.json`，62 項全部通過。同一天在 `15753ff5` 上的那一次也是 62 項全過，每一項的 `error` 和這一次相同；
2026-12-19 在 `e6158a4b` 上的那一次也是 62 項全過，只差 `PASSWORD_REQUIRED` 的 `message`）。
範圍 4 的問題「失敗還是降級」：三個模型服務都是 request `failed`，沒有一個是只讓項目降級而 request 成功。Source 讀到的
（`metadata` 原文在證據檔每一項的 `failure.error`）：

| # | `reason` | `retryable` | `metadata`（`cause` 以外） | 模型替身套用了幾次 |
|---|---|---|---|---|
| 36 | `CORRUPT_PDF`（"PDF cannot be opened or read"）、`PASSWORD_REQUIRED`（"PDF needs a password"，#643 之後；`e6158a4b` 的那一次和 `CORRUPT_PDF` 同一句）、`PAGE_LIMIT_EXCEEDED`（`limit` 64、`actual` 65）、`SIZE_LIMIT_EXCEEDED`（5242880、5242881）、`ENCODING_UNSUPPORTED`、`NESTING_LIMIT_EXCEEDED`（`limit` 100、`line` 3）、`ATTACHMENT_MISSING`（`line` 5、`target` `gone.png`） | 都是 false | 另有 `category` `source` | — |
| 38 | `CORRUPT_PDF` | false | `category` `source` | — |
| 39 | `ENRICHMENT_INCOMPLETE` | true | `category` `platform`、`failed` 4（一張圖的四個欄位）、`not_run` 0、`item_id` | 3（送出端的三次） |
| 40 | `ENRICHMENT_INCOMPLETE` | true | `category` `platform`、`failed` 1、`item_id` `document-summary:#` | 9 |
| 41 | `QUALITY_CHECK_INCOMPLETE` | true | `category` `platform`、`failed` 0、`not_run` 1、`item_id` `d3-check:table-status:#/tables/0` | 3 |
| 42 | `ENRICHMENT_INCOMPLETE` | false | `category` `method`、`failed` 4 | 2 |
| 43 | `INFERENCE_REQUEST_REJECTED` | 401 true、400 false | `category` `configuration`、`status`、`item_id` | 各 1 |
| 44 | `SOURCE_NOT_FOUND` | false | `category` `integrity` | — |
| 45 | `SOURCE_DIGEST_MISMATCH` | false | `category` `integrity` | — |
| 46 | `PLATFORM_ERROR` | true | `category` `platform`、`activity` `finalize` | — |

平台的錯（39 到 46）的 `message` 都恰好是固定句子；沒有一個 `message` 含內部文字。`support_ref`（`temporal:<request_id>/<Temporal 的 run id>`）照留：規格 §5.5 寫 canonical 失敗的 `reason`、`domain`、`support_ref`「stay, for the platform owner」，`metadata` 也照報告者送的給。
47：重跑的 request 在舊的 `terminal_at` 之後 605.8 秒建立（`15753ff5` 那一次 630.4，`e6158a4b` 那一次 628.4），`initiator` `operator`，`retry_of` null，舊的 `retried_by` 指向它（另一次單獨跑、接 43 的是 605.8 秒）。
37：舊 request 的 `retried_by` 與新 request 的 `retry_of` 都是 null（§12.4，不判，列給你）。

**實作時改掉的地方：**

- 40 第一次跑「沒有確立」：記號一次都沒被套用。摘要不處理短於 500 字元的段落（`document_summary.MIN_SECTION_SIZE`），驅動程式的短文件沒有任何摘要請求。
  改的是驅動程式的檔（那一段加長到 500 字元以上），預期值沒有改。這一次也是判定的天然反例：request 成功時 F1 到 F5 的每一項都判不過。
- 47 第一版接 43 的 401；review 指出 #637 的 P9 寫的是「接 P3 或 P7」，改接 39 的 503（46 刪掉的 inventory 治不回來）。兩種接法都跑過、都通過。
- review 後加的判定（都在它們第一次跑之前）：44、45 再送同樣的檔是 `unchanged`（#637 的「請一併判」）；39 到 41 的 `metadata.category` 是 `platform`；
  `serving` 少了任何一個 projection 的列就判不過（CODING_STANDARDS「Validation evidence」：沒出現的鍵要判失敗）；
  F5 的 take 用時間過濾（finalize 之前的不算），搬進 `verdict` 才有反例。
- 39 到 47 在設定檔沒有 `models_url` 與 `object_store` 時第一版判「沒有確立」，改成不跑也不列（§12.5）。

**照部署實例的路徑跑（2026-12-20）找到的兩件事**，都修在驅動程式：

- 設定檔沒有 `models_url`、`object_store` 的路徑之前沒有實際跑過。第一次跑（`abef2c4f`）：33 項通過、結束碼 0、`left_out` 有記，
  但多印一行錯的 `left out:`（把 39 到 46 說成格式沒啟動）。`7ee307d3` 修掉，`without_controls` 有測試。
- 第二次跑（`7ee307d3`）情境 15 判不過：「offered again after 164.8 s, expected at most 160 s」。原因在 api 的 log：情境 14 把逐篇 owner 停住 15 秒，
  停住的 owner 只拿 removal（`removals_only`）；這一次 14 的 `take` 落在 15 的再交付到期（第一次 `take` + `wait_s` 120 + 30 秒）之前 0.3 秒，
  15 的第二次 `take` 等到 14 放行，晚了 14.8 秒，超過它 10 秒的上限。有 log 的另外四次，14 都在到期的前後 3 秒內開始（+2.2、+2.9 秒…），
  只是剛好在後面：`wait_s` 是 120（#630 起）時，主線跑到 14 的時間恰好是 150 秒上下。這不是 #638 的情境造成的，但部署實例與叢集預演走的是這條路。
  修法（`fd5d385b`）：情境 11、14 停住逐篇 owner 之前先問 `owner_free`：15 的再交付會在這段停住裡到期（或到期前 5 秒內）時，先等 15 的第二次 `take`，
  最多等到到期後 10 秒（之後由 15 自己的判定處理）。平常多等的是幾秒。修完照同一條路跑兩次：33 項通過，15 是 150.93 與 150.84 秒。
  `tests/test_e2e_run.py -k hold` 有這條規則的四個測試（會蓋住到期時刻的要等；到期還遠、15 沒有跑、15 已經拿到第二次的不等）。

**測試：** `tests/test_e2e_failures.py`：F1 到 F5、47 的 `rerun`、`faulted`、`sent_anew` 的每一項判定各有一個只壞那一項的反例，
以及情境 36 到 38 的每個檔在 `kp-admission` 的樹裡產生得出來（#672）。`tests/test_e2e_stand_in.py`（只在這個 repo，#672 從前一個檔分出來）：
模型替身的記號只對自己的服務、治好之後照常回答、扣住到放行（本機 socket，`network`）。`tests/test_e2e_run.py`：預設與選項的項數。
沒有做 §11.12 那種一次拿掉一個條件的變體測試。
