# #510：端到端驗證流程

一份 PDF 與一份 Markdown 從送件走到三個讀取端回報完成，涵蓋 projection owner 的八個使用情境。
判定條件、對照組與做法的理由在[設計筆記](DESIGN.md)（使用者 2026-12-09 確認）。

**結果（2026-12-09，本機，`dev` 的 commit `b6303542`，假模型端點）：情境 1 到 8 全部通過，PDF 與 Markdown 都有；
三個對照組都如預期。** 證據：[`evidence-fake.json`](evidence-fake.json)。
同一支驅動程式對第二個實例（另一組 port，分開啟動，同一個 commit）跑情境 1、對照組，以及 `--files`
（一份 PDF 與一份 Markdown 同一批送出，5.01 秒後兩份的 reference projection 那一列都是 `served`）也通過：
[`evidence-second-instance.json`](evidence-second-instance.json)（它記 `uncommitted_changes: true`，
因為那時同一輪剛寫出的 `evidence-fake.json` 還沒提交；程式沒有差異）。

`b6303542` 含 #516（PR #521、#523）與 #517 的兩個 PR（#522、#525）。較早的兩次（`d14d09e1`、`8f99c3c0`）
不含 #525，已由這一次取代。

這是流程本身的驗證。公司環境的數字與 pass 的判定在 #83；用假模型量到的處理時間不代表公司環境。

## 本機怎麼跑

需要 Docker、PATH 上的 `temporal`，以及 docling 的權重（`uv run scripts/fetch-models`）。

```sh
scripts/heavy-lock e2e -- .venv/bin/python -m tools.e2e.up --run --evidence OUT.json
```

一個指令：啟動整套、跑全部情境、收掉。約 4 分鐘。結束碼 0 表示每個情境通過、每個對照組如預期。
結束時只停它自己啟動的行程與它命名的容器（`kp-e2e-<run>-*`）；每次執行後我用 `docker ps` 與 `lsof` 看過，沒有留下容器或占著的 port。

- `--port-base N`（預設 18500）：整套用 N 到 N+9，有一個被占用就拒絕啟動。
- `--formats markdown`：只啟動一種格式的 worker。
- `--run` 後面的參數交給驅動程式，例如 `--run --scenarios 1,control`。
- 不加 `--run`：啟動後等 Ctrl-C，設定檔在它印出的 `config.json`。
- `--out DIR`：每個行程的 log、Temporal 的資料庫與 `config.json` 放這裡（預設是暫存目錄）。
- `--models real`：不用假端點，把呼叫端環境裡的 `KP_VLM_*`、`KP_SUMMARY_*`、`KP_D3_*` 交給 worker。
- worker 用 image 內建的正式預設值（#516 之後逾時與上限不在 profile 檔裡）。呼叫端環境的 `KP_CANONICALIZATION_SETTINGS` 會被拿掉：
  那個值每個 family 一份，兩種 worker 共用一份環境的話另一種會以 2 結束。

啟動的東西：PostgreSQL、S3 stand-in（RustFS）、Temporal dev server、`api`、dispatcher、PDF（`paper-pdf@1`，五個佇列）
與 Markdown（`tests/profiles/markdown-dev.yaml`，四個佇列）的 canonical worker、reference projection 的 puller 與查詢端點、
假模型端點（VLM、摘要、d3），以及四個排程角色的迴圈：`enforce`、`declare` 每 5 秒，`scan`、`reconcile` 每 30 秒
（部署時是 CronJob，1 分鐘與 5 分鐘）。

## 對已部署的實例怎麼跑

```sh
.venv/bin/python -m tools.e2e.run CONFIG.json --evidence OUT.json
```

驅動程式只讀設定檔，不碰平台的資料庫或排程。它自己扮演 Source，並自己跑兩個範例 owner
（`examples/per_document.py`、`examples/per_resource.py`，原封不動掛在 Temporal worker 上）；
reference projection 是部署的一部分。

`CONFIG.json`：

| 欄位 | 內容 |
|---|---|
| `platform_url` | Source 呼叫的平台位址（ingress 的 https origin） |
| `source_credential` | 主 Source 的憑證，scope `submit`、`manage_relations` |
| `reference` | reference projection 的名稱，例如 `retrieval` |
| `per_document`、`per_resource` | 各一個 `{"projection": 名稱, "credential": 憑證}` |
| `query_url`、`query_token` | reference projection 的查詢端點，與 `KP_QUERY_USERS` 裡一個使用者的 token |
| `temporal` | `{"address", "namespace"}`：只給兩個範例 owner 的 workflow 用，不必是平台的那一個 |
| `formats` | `["pdf", "markdown"]` |
| `control` | `{"source_credential", "projection"}`：對照組的 Source 與那個沒有人跑的 projection。沒有的話 `--scenarios` 不要列 `control`，否則那一項判失敗 |
| `about`（建議填） | 任意 JSON，原樣印在輸出第一行並寫進證據檔：部署的 commit、`"models": "real"`、profile 版本。驅動程式查不到部署的 commit，要靠這一欄 |
| `local_http`（只在本機） | 本機 `api` 的 http 位址；部署的實例不要給 |

部署端要先備好的（驅動程式不做）：

- `application/pdf` 與 `text/markdown` 都有 adopted 的 Processing Profile 版本。
- `KP_PIPELINES` 與 `KP_AUTHZ_PEP_CREDENTIALS` 登記三個讀取端；主 Source 的 Knowledge Profile 要求這三個，不多不少。
  逐篇 owner 的 `max_failed_reports` 至少 2（不設是 8）：設成 1 的話情境 8 第一次失敗就停止交付，request 會是 `failed`。
- 對照組：另一個 Source，它的 Knowledge Profile 只要求一個登記了但沒有人跑的 projection。
- 跑驅動程式的機器連得到平台、查詢端點與 `temporal.address`。本機沒有 Temporal 時起一個：
  `temporal server start-dev --namespace e2e-owners`。

每次執行的 Resource 與 `document_id` 都帶新的 run id，不會撞到上一次的資料；送過的文件會留在那個實例上（情境 7 只刪情境 1 的那兩份）。

**對照組會在部署的實例上留下一筆永遠沒人拿的工作**：那個沒有人跑的 projection 欠著對照組的文件，
15 分鐘後平台的「有工作卻沒有 `take`」告警會響（規格 §7.4 Silence），刪除那份文件也會停在 `deleting`。
跑完後把那個 projection 退役，或在有告警的環境不要列 `control`。本機的整套跑完就收掉，沒有這個問題。

**最初 20 篇**（#83 範圍 1 的 1 小時目標，使用者 2026-12-09：本票不量）：加 `--files a.pdf b.pdf …`，
這些檔案會在一個 batch 送出，量到每一份的 reference projection 那一列 `served` 為止，和 3600 秒並列。只送主檔（Markdown 的附件不會帶上），每 5 秒查一次。

## 情境與結果

| # | 情境 | PDF | Markdown |
|---|---|---|---|
| 1 | 送件到查得到：三個讀取端 `served`，request `succeeded`，文件 `ready`，查詢查到這一版才有的詞 | 過 | 過 |
| 2 | 逐篇處理的 owner：每次 `confirm`、`done` 只帶一份 | 過 | 過 |
| 3 | mini-batch 的 owner：同一個 Resource 的 2 份 PDF + 2 份 Markdown，一次 `confirm`、一次 `done` 帶 4 份 | 過（混合） | |
| 4 | 處理中的進度：Source 看到那一列 `waiting`、有 `taken_at`、`details` 是 `generate` 與 n/4 | 過（混合） | |
| 5 | Source 全程查狀態：每一步都在規格 §5.5、§5.6 的表裡，只往前不倒退 | 過 | 過 |
| 6 | 送新版：讀取端與查詢都換成新版，舊版的詞查不到 | 過 | 過 |
| 7 | 刪除：三列 `removed`，文件 `deleted`，查詢與兩個 owner 的 store 都沒有 | 過 | 過 |
| 8 | 失敗後重試：owner 回報 `failed`，那一列顯示 `failed` 而 request 仍在 `processing`；30 秒後重新交付，第二次成功 | 過 | 過 |

對照組（應該失敗的）：

| 對照 | 結果 |
|---|---|
| 一個從不 `take` 的讀取端（另一個 Source） | 觀察 60 秒：request 一直是 `processing`／`projections`，那一列 `waiting`、`taken_at` 是 null，文件 `canonical_ready`；套情境 1 的判定不過 |
| 查一個不在任何文件裡的詞（在最後查，索引裡已有這次送的文件） | 0 筆 |
| 判定函式餵壞的狀態序列（倒退、缺 `projections` 階段、規格外的狀態、沒有結束在 `ready`） | 每個都判不過：`tests/test_e2e_verdict.py`，在 CI 裡 |

## 時間

秒。除了「結束」與「刪除」（兩端都是平台的時間戳），都從 finalize 回 `202` 起算、用驅動程式的時鐘，輪詢間隔 0.5 秒。
各段是各自量的，不相加。**假模型端點：處理時間不代表公司環境。**

| 情境 | 格式 | 受理 | 排隊＋處理 | reference projection | owner A | owner B | 結束 | 可搜尋（目標 ≤ 600） |
|---|---|---|---|---|---|---|---|---|
| 1 | PDF | 0.06 | 3.09 | 3.61 | 3.12 | 6.22 | 6.22 | **3.61** |
| 1 | Markdown | 0.07 | 0.52 | 1.04 | 1.41 | 3.54 | 3.54 | **1.05** |
| 6 | PDF | 0.04 | 1.55 | 2.07 | 1.82 | 4.88 | 4.89 | **2.08** |
| 6 | Markdown | 0.04 | 1.55 | 2.07 | 1.90 | 5.00 | 5.01 | **2.07** |
| 8 | PDF | 0.06 | 1.55 | 2.06 | 35.68 | 5.11 | 35.69 | 2.07 |
| 8 | Markdown | 0.06 | 1.04 | 1.55 | 35.30 | 4.65 | 35.31 | 1.56 |

| 情境 | 格式 | 刪除判定完成（目標 ≤ 600） | 刪除到查不到 |
|---|---|---|---|
| 7 | PDF | **5.61** | 0.77 |
| 7 | Markdown | **5.22** | 0.78 |

- 兩個有裁決的目標都過：一般更新 10 分鐘內可搜尋（#83 範圍 1）、刪除 10 分鐘內判定完成（規格 §8）。每個都檢查 0 ≤ t ≤ 上限。
- owner B 的時間含它自己的 batching window（3 秒）。情境 3 的 B 是 22.83 秒：驅動程式讓它每份停 5 秒，好讓情境 4 看得到進度。
- 情境 8 的 owner A 是 35 秒：第一次失敗後，平台最少等 30 秒才重新交付（規格 §7.4 Reports）；量到 30.68 與 30.75 秒。
- 刪除的時間含 `enforce` 的間隔：本機 5 秒，部署是每分鐘的 CronJob，所以公司的數字最多會多 60 秒。
- 讀取端的時間可能比「排隊＋處理」還早零點幾秒：它在輪詢看到 `projections` 階段之前就回報完了。「可搜尋」也可能比 reference projection 那一列早，同一個原因。
- 「排隊」與「處理」從 Source 的路由分不開，合成一段；證據檔的 `seen` 有每次狀態變化的時刻。

## CI

**整套不放進 PR 的 CI；判定函式的測試放。**（使用者 2026-12-09 同意。）整套要 Docker、Temporal、docling 的權重與九個
worker 行程，情境 8 固定要 30 秒以上；它驗的是一個 commit 的整條路，在帶進公司前與合併主線前手動跑一次，
把 commit 記在證據檔裡。

## 還沒做的

- **真模型的一次**（PDF 與 Markdown 各一份）：還沒跑，等使用者決定。內建的 `paper-pdf@1` 指名的是公司的 VLM 與 d3，
  這台機器連不到，所以 PDF 用正式 profile 的那一次只能在公司做；在這台機器只能改用 DEV 的 profile
  （`tests/profiles/paper-pdf-dev.yaml`，啟動腳本目前沒有這個選項）。
  跑法：設好 `KP_VLM_*`、`KP_SUMMARY_*`、`KP_D3_*` 後加 `--models real --run --scenarios 1`。
- Markdown 用的是草稿 profile（`tests/profiles/markdown-dev.yaml`，sha256 記在證據檔）；這次的結果已含 #516 的精簡（worker 用正式的預設值，沒有設 `KP_CANONICALIZATION_SETTINGS`）；#355 發布 `markdown@1` 時還會改它，改完要重跑。
- 驗證只對它跑的那個 commit 成立。
