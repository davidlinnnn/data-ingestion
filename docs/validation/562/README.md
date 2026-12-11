# #562：只用公司拿到的三個 repo，在本機叢集照第 6.9 節部署，模型名稱先錯後修

這次預演模擬公司的情況：公司只拿到三個產物 repo（`kp-admission`、`kp-canonicalization`、`knowledge-platform-chart`，[`release-units/README.md`](../../../release-units/README.md)），自己建兩個 image，再把 chart 部署到自己的叢集；模型端點用公司自己的名稱提供模型。所以這次只照產物 repo 裡的文件做，部署上去的東西全部來自三份 clone，不拿這個 repo 的任何東西。做法和 [#541 的預演](../541/README.md)相同：從空的 kind 叢集照[指南第 6.9 節](../../design/knowledge-platform-file-upload.md)第 1 到 9 步，再跑 #510 的端到端驅動程式。

和 #541 不同的地方有三個：

- 模型替身只接受公司那一側的名稱，名稱不對就回 `404`。
- 第一次同步不寫 `profiles.<版本>.models`，照操作的人會遇到的樣子看採用失敗；第二次同步加上這個值，看它恢復。
- 補驗 #553：附件宣告的 media type 改用相符的形式存下（`752dc81c`）。

| 產物 repo 的 clone | HEAD | `SOURCE.md` 記的來源 commit |
|---|---|---|
| `kp-admission` | `a8e52589edbb118742c6de1a7bbe9a723daa4734` | `7afcafb74e6892a5edd072850d06913ea7afaa14` |
| `kp-canonicalization` | `6cc0ef7ed46683cfb3dbb629d747a6db106bfead` | 同上 |
| `knowledge-platform-chart` | `2199ec6bb73b3d49b6d3cda873be568668d25fde` | 同上 |

三份 clone 都是準備發布、還沒推上去的 commit，乾淨（沒有未提交的檔），預演只讀不寫。`7afcafb7` 是 `dev` 合併 #563 之後的 commit。

## 結果

**正式的一次（2026-12-11 14:50–15:12 UTC，[`rehearse.sh`](rehearse.sh)，以 0 結束）：除了摘要服務，每一項都通過。** 摘要服務的部分見下面的「摘要服務的補充」。

這一次跑的 `rehearse.sh` 比現在 commit 的版本少兩個改動：

- 收集 `apply-adoption` log 的迴圈少了 `|| true`。15:01 某一次 `kubectl logs` 遇到還在啟動的 pod 而失敗，`set -e` 讓這個迴圈結束了。15:08 我照同一個指令手動補收一次，才讓等待 `applied` 的那一步看到結果。15:02 到 15:06 那五次執行的 log 因此沒有收到（CronJob 只留最近一次成功的）；那段時間兩個測試 workflow 的開始時間由資料庫的 `adoption_check` 表補上（[`adoption-check-table.txt`](evidence/adoption-check-table.txt)）。
- 沒有摘要的那一份文件與 [`models-summary.txt`](evidence/models-summary.txt) 這一步；`models-summary.txt` 是之後對同一份 `models.log` 用同一段程式算出來的。[`quickstart.py`](quickstart.py) 之後也加了那份文件，並把「看到 `processing`」拆成另一個檢查；這一次跑的是之前的版本，17 個檢查都通過。

第二次（run2）在等 `applied` 時，這台機器闔上蓋子睡著了（本地時間 23:22 到 00:43），叢集跟著停住，等待逾時而失敗。這是機器的問題，不是 release 的問題，所以 run2 不列為結果。

每一步的時間在 [`steps.log`](evidence/steps.log)（UTC）。

| 第 6.9 節 | 結果 | 時間 |
|---|---|---|
| 模型替身自我檢查 | 三個服務對 Processing Profile 的名稱（`Qwen3.8-27B`、`vllm-sr/d3-mini`）與其他名稱都回 `404`；`GET /vlm/v1/models`、`/summary/v1/models` 列出 `site-vlm-a`、`site-summary-a`（[`standin-check.txt`](evidence/standin-check.txt)） | 叢集建立之前 |
| 第 2 步 render 的拒絕（chart clone，Helm 4.3.3） | 三種都失敗並說明原因：`models.vision` 是「not a model service」、`markdown-1.models.d3` 是「does not declare」、`models.vlm: 123` 是「not a string」。`deploy/check-config` 帶第一個值時以 helm 的 1 結束，訊息相同（[`refusals.txt`](evidence/refusals.txt)） | 1 秒 |
| 第 0 步 空的 kind 叢集（1.34.3），`kind load` 兩個 image | 通過 | 34 秒 |
| 第 1 步 叢集外要先有的 | PostgreSQL、物件儲存與 Temporal ready；`temporal operator namespace describe --namespace kp` 找得到；clone 裡的 `storage_probe.py` 經 port-forward 對 RustFS 跑，以 0 結束（[`step1-probe.txt`](evidence/step1-probe.txt)；用的是另開的測試 bucket `probe-562`，見「文件的問題」第 5 點） | 拉 image 242 秒 |
| 第 2 步 `check-config`（沒有 `models`） | 以 0 結束，什麼都不印 | 1 秒 |
| 第 3 步 第一次同步；一次性的 Job | `{"bucket": "created", "lifecycle": "set"}`、`{"schema": "applied"}`、三個 search attribute `registered`、兩個 `set-profile` 各一個 `profile_seq`（[`jobs-first.txt`](evidence/jobs-first.txt)） | 同步後 18 秒內 |
| 第 4 步 每個 Deployment available | 通過。五個模型 worker 的啟動 log 都是 Processing Profile 的名稱、`model_source: profile`（[`model-names-1.txt`](evidence/model-names-1.txt)） | 同步後 17 秒 |
| 第 5 步 promoter | `promoter ok`；兩個版本的 `CurrentVersionBuildID` 都是 `20261211224356`（[`step5-paper-pdf-1.txt`](evidence/step5-paper-pdf-1.txt)） | 同步後 38 秒 |
| **第 6 步，失敗** | 兩個 media type 都是 `waiting`、`check_failed`。測試 workflow 在 Temporal 是 `COMPLETED`，結果是 `outcome: failed`，`error.reason` 是 `INFERENCE_REQUEST_REJECTED`，`status: "404"`，`retryable: true`；PDF 的 item 是 `picture-interpretation:#/pictures/0`，Markdown 的是 `standalone-picture-interpretation:#/pictures/0`（[`check-failed-results.txt`](evidence/check-failed-results.txt)）。兩個 vlm worker 各記一行 `INFERENCE_REQUEST_REJECTED` 的 warning（[`worker-rejections-1.txt`](evidence/worker-rejections-1.txt)）。`kp_admission_adoption_status{reason="check_failed",result="waiting"} 1`（[`adoption-status-1.txt`](evidence/adoption-status-1.txt)）。這時 Source 宣告一份 PDF 拿到 `UNSUPPORTED_FORMAT`（[`declare-before-adoption.json`](evidence/declare-before-adoption.json)） | 測試 14:56:02 開始，14:57:01 看到 `check_failed`：同步後 85 秒 |
| 第 2、3 步 加上 `models` 再同步 | `check-config` 以 0 結束；render 只多了五行環境變數（[`rendered.diff`](evidence/rendered.diff)） | 14:57:17 |
| 第二次同步換掉了什麼 | **只有五個模型 worker 的 Deployment**（兩個版本的 vlm、summary 與 `paper-pdf-1` 的 d3），`generation` 1 變成 2，各換一個新的 pod；其餘 13 個 Deployment 的 generation 與 pod 都沒有變，沒有新的 Job（[`replaced.diff`](evidence/replaced.diff)）。新的啟動 log 是 `site-vlm-a`、`site-summary-a`、`site-d3-a`，`model_source: deployment`（[`model-names-2.txt`](evidence/model-names-2.txt)） | rollout 12 秒 |
| **第 6 步，恢復** | 兩個都 `applied`，沒有任何手動動作。第二個測試在 15:07:01 開始，距離第一個 10 分 59 秒（`CHECK_RETRY` 是 10 分鐘，CronJob 以分鐘為單位，所以等到下一分鐘）；15:08:01 那次執行套用 | 從第二次同步算起 10 分 44 秒 |
| 第 7 步 每個 CronJob 至少成功一次 | 通過（`expire` 用 `kubectl create job --from`） | 套用之後立即 |
| 一次性的 Job 再跑一次 | 都以 0 結束：`present`、`registered: []`，`set-profile` 印出同一個 `profile_seq`；[`state.sh`](../541/state.sh) 前後完全相同（[`jobs-again.txt`](evidence/jobs-again.txt)、[`state.diff`](evidence/state.diff) 是空的） | 7 秒 |
| 第 8、9 步 quick start，經 ingress 替身 | 照 Source API 文件 §3、對第 9 步的表：登記 Resource `201` 再 `200`；宣告 `201`、`uploads[].url` 在對外 origin；上傳 `204`；finalize `202`；request `queued` → `processing`/`canonical` → `succeeded`、`projections` 空的；document status `canonical_ready`、`canonical.state` `ready`、`serving` 空的、`latest` 是它（[`quickstart.log`](evidence/quickstart.log)） | 5 秒 |
| #553 | Markdown 的附件宣告成 `IMAGE/PNG; x=1`：兩個上傳都 `204`，request `succeeded`，Source Revision 存成 `image/png`。附件宣告成 `image/png; x=1` 而內容不是 PNG：上傳 `422 MEDIA_TYPE_MISMATCH`（[`quickstart.log`](evidence/quickstart.log)） | 同上 |
| 端到端，經 `kubectl port-forward` | 情境 1 到 8 與對照組，PDF 與 Markdown，16 項全部通過（`ALL PASS`；[`evidence.json`](evidence/evidence.json)、[`driver.log`](evidence/driver.log)） | 3 分 20 秒 |

### 每個服務收到的名稱

替身的每個請求記在 [`models.log`](evidence/models.log)。下表依階段整理，自我檢查的六個請求不算在內：

| 階段 | vlm | summary | d3 |
|---|---|---|---|
| 第一次同步（沒有 `models`） | `Qwen3.8-27B` → `404` ×2 | 沒有請求 | 沒有請求 |
| 第二次同步到 `applied` | `site-vlm-a` → `200` ×2 | 沒有請求 | `site-d3-a` → `200` ×2 |
| quick start 與 #553 | `site-vlm-a` → `200` ×2 | 沒有請求 | `site-d3-a` → `200` ×2 |
| 驅動程式的 16 項 | `site-vlm-a` → `200` ×5 | 沒有請求 | 沒有請求 |

- **失敗的那一次只有 vlm 被拒。** 兩個測試 workflow 都在 vlm 的第一個請求被拒時結束，所以 d3 與摘要服務都沒有收到 Processing Profile 的名稱：d3 被拒這件事，這次沒有實際發生。d3 的部分能看到的是：替身對 `vllm-sr/d3-mini` 回 `404`（自我檢查）；第一次同步時 d3 worker 的啟動 log 是 `vllm-sr/d3-mini`、`model_source: profile`；修好之後 PDF 的測試送出 `site-d3-a` 並得到 `200`。
- **正式的那一次，摘要服務沒有收到任何請求。** 原因見下一節。

### 摘要服務的補充

**為什麼沒有摘要請求。** `document-summary@3` 只為 500 個字元以上的段落寫句子：`kp-canonicalization` 的 `src/kp_canonicalization/methods/document_summary/__init__.py` 第 66 行 `MIN_SECTION_SIZE = 500`、第 129 行。沒有段落達到時，結果是 `no_text`，而且不送任何請求（同一個檔第 1187 行的說明、第 1258 行的 `return`）。下面三種文件都短於這個長度：採用的測試頁（`kp_admission` 的 `check.pdf` 與 246 bytes 的 `check.md`）、驅動程式產生的文件（`tools/e2e/run.py` 的 `file()`：一個標題加一句話）、quick start 的檔案。#541 用的也是同樣的文件，它的替身沒有留下請求紀錄，證據檔也沒有任何摘要的欄位；照這條規則，#541 也不會送出摘要請求。

所以**採用前的測試不會呼叫摘要服務**：摘要服務的名稱寫錯或連不到，採用照樣會通過，要等到第一份有 500 字元以上段落的文件才會失敗。這是下面「文件的問題」的第 1 點。

**補充的一次。** 用 [`summary-run.sh`](summary-run.sh) 另外跑一次，只驗正式那一次沒驗到的：一開始就寫好 `models`，等兩個 media type 都 `applied`，經 ingress 替身送一份有兩個約 1,200 字元段落的 Markdown，再收掉叢集。結果在 [`evidence/summary/`](evidence/summary/)：

| 項目 | 結果（2026-12-11 16:52–16:59 UTC，以 0 結束） | 時間 |
|---|---|---|
| 一開始就有 `models` 的同步 | 兩個 summary worker 的啟動 log 是 `model name sent to summary: site-summary-a`（[`model-names.txt`](evidence/summary/model-names.txt)） | 同步後 17 秒 available |
| 採用 | 兩個 media type 都 `applied`；測試只呼叫 vlm 與 d3 | 同步後 98 秒 |
| 那份 Markdown 經 ingress 替身 | 宣告 `201`、上傳 `204`、finalize `202`；request `queued` → `processing`/`canonical` → `succeeded`；document status `canonical_ready`（[`quickstart.log`](evidence/summary/quickstart.log)） | 1 秒 |
| 摘要服務收到的 | 7 個請求，都是 `/summary/v1/chat/completions`、`model: site-summary-a`，都是 `200`（[`summary-requests.log`](evidence/summary/summary-requests.log)；全部的請求在 [`models.log`](evidence/summary/models.log)） | |
| 這份 Document 的摘要 | `document-summary` 版本 3 的 outcome 是 `success`，帶 `overview` 與兩個段落的 `sections`（[`outcomes.txt`](evidence/summary/outcomes.txt)） | |

這一次沒有驗摘要服務**拒絕** Processing Profile 名稱的情形：要先採用，才能送那份長文件。所以摘要服務只有兩件事是實際看到的：第一次同步時 summary worker 的啟動 log 是 `Qwen3.8-27B`、`model_source: profile`；修好之後，摘要服務收到 `site-summary-a` 並得到 `200`。

[`summary-run.sh`](summary-run.sh) 的第一次嘗試（16:45）也送出了 7 個 `site-summary-a` 的請求，都是 `200`，request 也 `succeeded`。它失敗在 [`quickstart.py`](quickstart.py) 太嚴格的一個檢查：這份 Markdown 在兩次輪詢之間就處理完，沒有被看到 `processing`。現在這份文件不檢查是否看到 `processing`，其他文件照舊檢查。

### image

兩個 image 照各自 README 的寫法，在各自 clone 的根目錄 `docker build --platform linux/arm64`。這台機器的 kind 是 arm64；README 寫的是公司用的 `linux/amd64`，Dockerfile 相同。worker 的 image 在 `scripts/heavy-lock` 底下建；兩個大部分的 layer 都用到了快取。

| image | 本機 Docker 的 ID | 叢集裡 pod 的 `imageID` | 大小 |
|---|---|---|---|
| `kp-admission:20261211224356` | `sha256:256002a1…a8e44f2` | `sha256:564ab650…87623a4fe` | 409,851,132 bytes |
| `kp-canonicalization:20261211224356` | `sha256:6146d4e4…f7097c2b` | `sha256:0f8c18f0…458e53d78` | 3,654,992,812 bytes |

本機 ID 與 pod 的 `imageID` 不同的原因和 #541 一樣：`kind load` 把 image 匯入 node 的 containerd。tag 照公司的 `<timestamp>` 格式，在 values 裡加引號；它也是 `TEMPORAL_WORKER_BUILD_ID`。

## 文件的問題（照產物 repo 的文件做時，錯的、少的、要猜的）

行號是 clone 裡的行號，和來源 repo `7afcafb7` 的相同。

1. **採用前的測試不會呼叫摘要服務，文件卻說會。**
   - `kp-admission` 的 `docs/design/knowledge-platform-file-upload.md` 第 507 行（第 6.9 節第 6 步）：「VLM、摘要與 d3 服務（只有 PDF 要 d3）要連得到」。
   - `kp-canonicalization` 的 `README.md` 第 106–109 行：「`text/markdown` 要 VLM 與摘要」。
   - `kp-admission` 的 `README.md` 第 171 行：「名稱不對或端點缺了的話那個格式不會被採用」。
   - 對摘要服務來說，這三處都不對：測試頁太短，`document-summary@3` 不送請求（上一節）。摘要服務的名稱寫錯時，採用照樣通過，第一份有 500 字元以上段落的文件才以 `INFERENCE_REQUEST_REJECTED` 失敗。部署前唯一看得到摘要名稱的是第 4 步的啟動 log。
   - 要讓採用擋住摘要服務的錯誤，測試頁要有一個夠長的段落；但 `check.pdf` 與 `check.md` 由兩個 release unit 的測試釘住 hash，改它們就是改 release。在那之前文件要照實寫。
2. **失敗只指出第一個被拒的服務。** 第 507 行說測試 workflow 以 `INFERENCE_REQUEST_REJECTED` 失敗，但沒有說它在第一個被拒的請求就結束。這次三個名稱都錯，結果只出現 vlm 的 item（`picture-interpretation`）；摘要與 d3 沒收到請求。只照錯誤訊息修 vlm 的人，每修一個服務就要再等一輪 10 分鐘以上。文件應該叫人照第 4 步（第 505 行）把每個模型 worker 的啟動 log 都對過，一次修好所有名稱。
3. **「失敗」在 Temporal 看起來是 `COMPLETED`。** 第 507 行要人「在 Temporal 查它為什麼失敗」，但沒有給指令。測試 workflow 的狀態是 `COMPLETED`，原因在結果的 `error.reason` 裡，所以找 `Failed` 的 workflow 找不到它。這次能用的指令是 `temporal workflow result --namespace <ns> --workflow-id <check_id>`。
4. **「可重試」對操作的人沒有意義。** 第 507 行寫「端點回 401、403、404 或 3xx 時這個失敗可重試」。實際上結果帶 `retryable: true`，但沒有任何東西重試這個測試 workflow：activity 不重試 `ProcessingFailure`，gate 在 `CHECK_RETRY`（`kp-admission` 的 `src/kp_admission/gate.py` 第 46 行，10 分鐘）之後才開新的測試，這次實際是 10 分 59 秒。文件應該直接說「修好之後最多約 11 分鐘自動恢復，不用手動做任何事」。
5. **第 1 步的物件儲存確認要先有一個 bucket，文件沒說是哪一個。** 第 502 行說 bucket「可以還不存在」，又要用 `storage_probe.py` 確認。但探測程式不建 bucket（`kp-admission` 的 `README.md` 第 149 行），正式的 bucket 這時又必須還不存在，好讓 `bucket` Job 走第一次的路徑。我另開了一個測試 bucket `probe-562`。第 502 行的連結 `../validation/184/storage_probe.py` 在 `kp-admission` 裡不存在，要從 `README.md` 第 92 行的對照表才知道它在 `kp-canonicalization`；「在 repo 的開發環境」指的也是那一個 repo。
6. **chart 的 `values.yaml` 沒說 VLM 與摘要的 `baseUrl` 是什麼形式。** `knowledge-platform-chart` 的 `deploy/knowledge-platform/values.yaml` 第 239 與 244 行只寫「OpenAI-compatible」。它是 `/chat/completions` 前面那一段（例如結尾是 `/v1`），這只寫在 `kp-canonicalization` 的 `README.md` 第 77 行。
7. **第 6.9 節引用的理由不在任何產物 repo 裡。** 「服務端的模型名稱」那一點引用 ADR-0010 的 #562 amendment 與 ADR-0011（指南第 540、543 行），這兩份 ADR 不在任何一個產物 repo（`kp-admission` 的 `README.md` 第 97 行）。內容大致在 `kp-canonicalization` 的 README 裡，所以只是不方便。

照文件做、和文件寫的一致的：第 4 步啟動 log 的那一行與 `model_source`；`GET {baseUrl}/models` 列出可用的名稱（第 542 行）；第 2 步 render 失敗的三個原因；新增 `models` 只換掉那個版本那一種 worker；`UNSUPPORTED_FORMAT`（「結果不如預期時」那張表）；第 9 步那張表，在 Source 沒有要求讀取端時的每一列。

## 預演中找到、和 release 無關的事

- `kubectl apply` 第二次同步時，有 12 個 render 結果沒有變的物件被列為 `configured`（[`apply-2.log`](evidence/apply-2.log)），但它們的 `generation` 都沒有變，pod 也沒有換（[`replaced.diff`](evidence/replaced.diff)），是 client-side apply 送出的空 patch。Argo CD 用它自己的 diff，這裡沒有驗。
- #541 的 README 把「quick start 從叢集外」記成只打了 `/healthz`；這次照第 9 步的表完整跑了一次。
- #541 的 `jobs-first.txt` 中 `set-profile` 那兩行是 `^`：那是第一次失敗的 pod 的 log。這次改成讀成功的那個 pod。

## 和公司環境不同的地方

除了 #541 列的那些（`helm template | kubectl apply` 而不是 Argo CD、`kind load`、ingress 替身、SIT 的 PostgreSQL 與 RustFS、Temporal dev server、沒有 Istio、inference 的資源調低），另外還有：

| 這裡 | 公司 |
|---|---|
| image 是 `linux/arm64`，在開發機上建，大部分 layer 用快取 | 公司的 CI 建 `linux/amd64`，可能從零建 |
| 模型替身：三個服務在同一個 port 的不同前綴，名稱 `site-vlm-a`、`site-summary-a`、`site-d3-a`，回答照 #510 的固定答案；回答裡的 `model` 不是服務端的名稱 | 公司的三個端點與它們實際的名稱、header 與 key |
| Temporal dev server，**每個 task queue 一個 partition**（`matching.numTaskqueueReadPartitions=1`、`matching.numTaskqueueWritePartitions=1`，[`deps.yaml`](deps.yaml)），這是公司 Temporal 的設定（repository owner 2026-12-11 同意） | 公司的 Temporal |
| 驅動程式經 `kubectl port-forward` 連到 `api` 與查詢端點，和 [510 頁](../510/README.md)寫的部署實例做法相同 | 測試環境可以；PROD 不行 |
| quick start 經 ingress 替身走純 http，`Host` 與上傳網址保留對外的 origin | https，由 infra team 的 ingress 終止 |
| `storage_probe.py` 用這個 repo 的開發環境執行（同一個來源 commit） | `kp-canonicalization` 的開發環境 |

## 沒有跑的

- Helm 3 的 render（這台只有 Helm 4.3.3；#541 比過兩者 render 出的物件相同）。
- 名稱前後有空白或含控制字元時 worker 以 2 結束（#562 的單元測試涵蓋）。
- 只有 d3 錯的那種失敗。
- Argo CD 的同步與 prune、Istio、amd64 的 image。
- 現在 commit 的 [`rehearse.sh`](rehearse.sh) 與 [`quickstart.py`](quickstart.py) 沒有從頭到尾跑完過一次：正式的那一次跑的是加上摘要文件之前的版本，run2 因機器睡著而中斷。摘要文件那一項只在 [`summary-run.sh`](summary-run.sh) 跑過。
- 摘要服務拒絕 Processing Profile 名稱的情形（見「摘要服務的補充」）。

## 怎麼跑

需要 Docker、kind、helm、PATH 上的 `temporal`、這個 repo 的 `.venv`（模型替身、quick start 與驅動程式用），以及三份產物 repo 的 clone 放在同一個目錄底下。

```sh
# in each clone's root, as its README says (arm64 for this machine's kind)
docker build --platform linux/arm64 -t kp-admission:$TAG .
scripts/heavy-lock build -- docker build --platform linux/arm64 -t kp-canonicalization:$TAG <kp-canonicalization clone>
# from this repository's root
scripts/heavy-lock rehearsal-562 -- bash docs/validation/562/rehearse.sh $TAG <clones> <scratch>/kp-562.kubeconfig <out>
scripts/heavy-lock rehearsal-562 -- bash docs/validation/562/summary-run.sh $TAG <clones> <scratch>/kp-562.kubeconfig <out2>
```

這一頁用到的檔：

- 原樣引用 #541 的：[`secrets.sh`](../541/secrets.sh)、[`ingress-standin.yaml`](../541/ingress-standin.yaml)、[`state.sh`](../541/state.sh)、[`values-rehearsal.yaml`](../541/values-rehearsal.yaml)。
- 這裡新增或改過的：
  - [`deps.yaml`](deps.yaml)：#541 的加上一個 partition。
  - [`kind.yaml`](kind.yaml)：host port 改成 18780、18781。
  - [`values-562.yaml`](values-562.yaml)：三個 `baseUrl` 與 quick start 的 Source。
  - [`models-values.yaml`](models-values.yaml)：修正那一步加的值。
  - [`models.py`](models.py)：嚴格的替身。
  - [`quickstart.py`](quickstart.py)。
  - [`driver_config.py`](driver_config.py)：記下三份 clone 的 commit。
  - [`rehearse.sh`](rehearse.sh)、[`summary-run.sh`](summary-run.sh)。

整段在 `scripts/heavy-lock` 底下跑，因為 worker 會跑 docling。跑的期間機器不能睡：run2 就是因為闔上蓋子而失敗。
