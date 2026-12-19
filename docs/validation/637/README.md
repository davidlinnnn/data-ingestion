# #637：從上傳到兩個 projection 都完成，每一種狀態組合與每一步失敗時 Source 讀到的訊息

**進度（2026-12-20）：第一段完成，範圍是上傳到 canonical 處理結束。第二段（兩個 projection 的接手與回報、刪除）還沒做，要做的列在[第 9 節](#9-第二段還沒做的)。**

對照的 commit：`dev` 的 `c80e798a`，含 #634、#635、#636。

## 結論（第一段）

- **狀態機沒有找到不合理的組合。** request 的 `state` 與 `phase`、batch 的 item、文件的 `readiness` 與 `latest`，在這一段可達的組合都和規格 §5.5、§5.6、§7.1、§7.2 一致，三條查詢路由說的不互相矛盾。
- **型別允許而不該出現的組合，都找得到擋住它的程式**（[第 4 節](#4-型別允許但到不了的組合第一段)）。
- **平台原因的 `message` 一律是固定句子。** exception 的文字不會給 Source 看到：admission 的測試與端到端情境 46 都驗到。
- **找到三個發現，都已開票：**

  | 發現 | 類別 | 票 |
  |---|---|---|
  | `PASSWORD_REQUIRED` 的 `message` 和 `CORRUPT_PDF` 同一句，和 Source API 文件 §7 的範例不同 | 文件和程式不一致 | #643 |
  | Source API 文件沒有 PDF 的來源錯誤與上限（預設 64 頁、每頁 20,000,000 像素） | 文件沒列的 `reason` | #645 |
  | admission 的 8 個測試從 2026-12-19 16:00（台北）起固定失敗，CI 全紅 | 測試資料的缺陷，擋住合併 | #644 |

- **列給使用者、不在本票決定的有四點**（[第 7 節](#7-發現與處置)）。兩點查到先前的裁決；另外兩點是 canonical 的 stall 沒有終點，以及平台原因的 `error` 保留全部 `metadata`。四點都建議不改狀態機。
- **端到端跑不出來的列有 8 項**（[第 8 節](#8-要補的情境canonical-階段)）。canonical 階段的已交接到 #638：21 項裡它收了 15 項（其中一項只做了一部分），沒收 6 項。

## 怎麼做的

- **狀態從程式列，不從文件列。** 讀的是 admission 的資料表定義、request 的顯示（`shown`）、batch、上傳、status report 的接收、dispatcher、reconciler、掃描、文件狀態，以及 canonicalization 每一處 `ProcessingFailure` 與兩個工作流程送出的回報。
- **基準**（已經裁決的不算發現）。第一段讀過的：ADR-0017、admission 規格 §5.5、§5.6、§7.1 到 §7.3、§12，Source API 文件 §5.3、§5.5 的失敗那一段、§6 的開頭到 §6.2、§10.2、§10.3、§11。還沒讀、屬於第二段的：ADR-0018、規格 §5.7、§5.8、§7.4、§8，Source API §6.3 到 §6.6、§7、§8。
- **證據有三種，每一列標明是哪一種：**

  | 記號 | 是什麼 | 誰跑的 |
  |---|---|---|
  | **T** | 測試的斷言，對著真的 api 與 PostgreSQL | 本票 2026-12-19 至 20 在 `c80e798a` 上跑 `tests/admission`：1384 過、8 失敗、17 略過。8 個失敗都是 #644（測試資料寫死的日期過了保留期），不是斷言的內容錯；它們在 2026-12-18 的 CI 是綠的。用到這 8 個當證據的列標 **T\*** |
  | **U** | 工作流程或 stage 的單元測試：驗的是工作流程送出的 failure，不是 Source 讀到的回應 | 本票在 `c80e798a` 上跑：627 過、3 略過 |
  | **E** | 端到端 driver 的情境：真的 workflow、真的 api，Source 輪詢到的回應 | 情境 1 到 35 是先前各票跑的，本票沒有重跑。情境 36 到 47 是 #638 跑的（它的 PR 還沒合併）。本票讀了它證據檔裡 Source 收到的 16 個 error block，`reason`、`message`、`retryable`、`metadata` 都和 5.6 的表一致 |

- **判定四類：** ① 合理，已經跑出來看過。② 合理，端到端跑不出來（只有 U，或只有 T）。③ 程式、規格與文件不一致，或訊息不合規定：開票。④ 狀態機本身不合理：列給使用者。
- **沒有做的：** 沒有重跑端到端 driver；`message` 的原文取自程式的常數，沒有逐一核對每個測試是否逐字斷言它。

## 1. 軸

資料表的限制（`CHECK`）是「型別允許」的範圍；「顯示」是 Source 在路由上看到的值。

| 欄位 | 存的值 | Source 看到的值 | 誰改它 |
|---|---|---|---|
| request `kind` | `process`、`delete` | 同 | 建立時定，不變 |
| request `state`（`process`） | `queued`、`processing`、`succeeded`、`failed`，另有 `final_state`：空、`succeeded`、`failed`、`cancelled` | `queued`、`processing`、`succeeded`、`failed`、`cancelled` | 見第 2 節 |
| request `phase` | 不存 | `null`、`canonical`、`projections`，由 `state` 推出 | 同上 |
| request `state`（`delete`） | `received`、`applied`、`enforced` | `processing`、`succeeded` | 第二段 |
| request 的 projection 列 | canonical 成功時記下名單；final 時記下當時的列 | `served`、`skipped`、`failed`、`waiting`；`delete` 的是 `waiting`、`removed` | 第二段 |
| 文件 `readiness` | 存一份，回應時重算 | `deleted`、`deleting`、`withdrawn`、`not_ready`、`canonical_ready`、`partially_ready`、`ready_stale`、`ready` | 第一段只到 `canonical_ready` |
| 文件 `canonical.state` | 不存 | `not_ready`、`ready`、`stale` | canonical 的接受 |
| 文件 `serving[].state` | 不存 | `not_ready`、`ready`、`stale` | 第二段 |
| batch `state` | `open`、`finalized`、`expired` | 同；過期而還沒被排程標記的 `open` 也顯示 `expired` | 宣告、finalize、過期的排程 |
| item `status` | `declared`、`unchanged`、`queued`、`rejected`、`expired` | `declared`、`unchanged`、`rejected`、`expired`；存的是 `queued` 時顯示它的 request 的 `state` | 宣告、finalize、過期的排程 |
| Source Revision 的結果（內部） | `pending`、`accepted`、`rejected`、`failed` | 不顯示；決定重送與平台重跑 | canonical 結束時 |

## 2. 誰造成哪個轉移（第一段）

| 轉移 | 造成它的呼叫或排程 |
|---|---|
| 沒有 → batch `open`，item `declared`、`unchanged` 或 `rejected` | `POST /v1/batches`。每個 item 都不用上傳時直接 `finalized` |
| batch `open` → `finalized`；item `declared` → `queued`、`unchanged` 或 `rejected`；request 建立為 `queued` | `POST /v1/batches/{batch_id}/finalize`，一個交易 |
| batch `open` → `expired`；item `declared` → `expired` | 過期的排程；在它跑之前，回應已經照 `expires_at` 顯示 `expired` |
| request `queued`：排進 outbox → 已派出 | dispatcher 啟動 workflow。啟動失敗時留在 outbox 等下一次，`state` 不變 |
| `queued` → `processing` | canonical 的第一則 status report |
| `processing` → 存成 `failed` | 一則 `failed` 的 status report；或 reconciler 看到 workflow 已經結束 |
| `processing` → 存成 `succeeded` | 最後一個 stage 的 `succeeded` 回報，或 reconciler。同一個交易裡做 Canonical 的接受、記下 projection 名單、嘗試結算 |
| `queued` → 存成 `failed`（`VERSION_WITHDRAWN`） | dispatcher 發現版本已撤回；reconciler 終止撤回版本的 workflow |
| 已派出 → 回到 outbox，`details` 清空，`state` 不變 | reconciler 找不到 workflow |
| 任何還沒 final 的 → 顯示 `cancelled` | `DELETE /v1/documents/{document_id}`，記錄刪除的同一個交易。workflow 不取消，結果丟棄 |
| 失敗之後的新 request | Source 重送同樣的檔案（只有 retryable 的失敗會開新的）；掃描每 5 分鐘一次的重跑 |
| `error` 出現又消失（`PROGRESS_STALLED`） | 不是轉移：回應時用最後一則回報的時間算，下一則回報就消失 |

## 3. 全表（第一段）

### 3.1 宣告到 finalize：batch 與 item

這一段還沒有 request，文件狀態不受影響。

| # | batch `state` | item `status` | 怎麼走到 | 出處 | 證據 | 判定 |
|---|---|---|---|---|---|---|
| B1 | `open` | `declared`（要上傳）、`unchanged`（同樣的內容已經送過）、`rejected`（帶 `error`） | `POST /v1/batches` 回 `201` | 規格 §5.1；Source API §5.2 | T：`test_batches.py::test_1_a_batch_of_four_uploads_only_what_changed` | ① |
| B2 | 沒有 batch | 每個 item 都 `rejected` | 宣告回 `422` `ALL_ITEMS_REJECTED` | Source API §10.3 | T：`test_batches.py::test_9_no_decision_refuses_the_whole_request_and_a_deleted_resource_rejects_at_finalize` | ① |
| B3 | `expired` | `declared` 的變成 `expired`，其他不變 | 宣告後 24 小時沒有 finalize | Source API §11 | T：`test_batches.py::test_10_missing_files_reject_only_their_item_and_an_open_batch_expires` | ① |
| B4 | `finalized` | `declared` 的變成 `queued`（之後顯示 request 的 `state`：`queued`、`processing`、`succeeded`、`failed`、`cancelled`）、`unchanged` 或 `rejected` | finalize 回 `202` | 規格 §5.4；ADR-0017 的第 5 點 | T：同 B1 | ① |
| B5 | `finalized` | 每個 item 都 `rejected` | finalize 回 `422` `ALL_ITEMS_REJECTED`，batch 關閉 | Source API §10.2 | T：同 B2 | ① |

### 3.2 同樣的檔案再宣告一次

結果由這個 Source Revision 最後的 request 決定。五種都不必再上傳。

| # | 當時的情況 | item | request | 計不計額度 | 證據 | 判定 |
|---|---|---|---|---|---|---|
| C1 | 還有 request 在 `queued` 或 `processing`（存的狀態） | `queued`，指向那一個 request | 不開新的 | 計 | T：`test_batches.py::test_a_resend_and_the_scan_at_once_leave_one_active_request`；E：情境 10 | ① |
| C2 | 最後一個 request 失敗，平台原因且 `retryable` `true` | `queued`，新的 `request_id` | 新的 request 帶 `retry_of`；舊的顯示 `retried_by` | 計 | T：`test_batches.py::test_a_platform_failed_revision_declared_again_is_retried_without_upload`；T\*：`test_request_shown.py::test_retried_by_names_the_next_request_of_the_revision_and_source_version` | ① |
| C3 | 最後一個 request 失敗：來源的錯，或平台原因而 `retryable` `false` | `unchanged`，指向最新的 request | 不開新的 | 不計 | T：`test_batches.py::test_a_revision_failed_for_good_declared_again_is_unchanged`；E：情境 44、45 | ①；Source 的出路見第 7 節 |
| C4 | 已經處理過（包含 canonical 成功、還在等 projection） | `unchanged` | 不開新的 | 計 | T：同 B1、`test_request_shown.py::test_a_request_waiting_for_projections_is_not_active`；E：情境 10 | ① |
| C5 | 最後一個 request 是 `NO_CANONICAL_REVISION` | `unchanged` | 不開新的；平台自己重跑 | 計 | 從程式讀的，沒有找到測試 | ② |

來源的錯修好之後用**不同的內容**、同一個 `source_version` 再送，是新的 Source Revision，走 B1 到 B4（E：情境 37）。

### 3.3 finalize 之後：request

request 都是 `kind` `process`。「三處」是 request 路由、batch 路由的 item、文件狀態路由。這一段 `projections` 都是空的，除了 A12 到 A14。A6 到 A8 各自有哪些 `reason`，在 [5.6](#56-canonical-的四個階段)。

| # | `state` / `phase` | 怎麼走到 | request 的 `error` 與 `details` | item | 文件狀態 | 出處 | 證據 | 判定 |
|---|---|---|---|---|---|---|---|---|
| A1 | `queued` / `null` | finalize 回 `202` 之後、第一則回報之前。包含三種等待：在 outbox 等 dispatcher、Temporal 啟動失敗後的退避、已啟動但還沒回報 | 無；`details` `null` | `queued` | `readiness` 是文件原本的（規則見表後）；`latest` 是這個 request | 規格 §5.5；Source API §6.1 | T：`test_status.py::test_reports_move_a_request_to_processing_then_succeeded`、`test_batches.py::test_1_a_batch_of_four_uploads_only_what_changed`；E：情境 5、9 | ① |
| A2 | `queued` / `null`，帶 `PROGRESS_STALLED` | 已派出，`start_deadline_s`（1800 秒）內沒有回報 | `PROGRESS_STALLED`，固定句子，`retryable` `false`，`cause` `platform`，`occurred_at` 是過掉的期限 | `queued` | `latest.error` 相同 | 規格 §7.2、§5.5 | T：`test_status.py::test_an_attempt_past_its_deadline_is_progress_stalled` | ②：端到端沒跑（#638 沒收 P8） |
| A3 | `processing` / `canonical` | 第一則回報之後 | 無；`details` 是最後一則回報的 `stage` 與 `progress` | `processing` | `latest` 相同 | 規格 §5.5 | T：同 A1；E：情境 5、9、12 | ① |
| A4 | `processing` / `canonical`，帶 `PROGRESS_STALLED` | `update_interval_s`（1800 秒）內沒有新的回報 | 同 A2 | `processing` | `latest.error` 相同 | 規格 §7.2 | T：同 A2 | ② |
| A5 | `processing` / `canonical`，`details` 回到 `null` | reconciler 找不到 workflow，送回 outbox 重派 | 無；重派之前不判 stall | `processing` | 相同 | 規格 §7.3、§9；Source API §6.1（「again when processing restarts」） | T：`test_reconciler.py::test_the_reconciler_redispatches_a_lost_workflow_under_the_same_id`（驗的是存的欄位清空，不是回應） | ② |
| A6 | `failed` / `null`，來源的錯 | canonical 回報 `failed`，`cause` `source` | 回報的 error 原樣；`details` 停在失敗的 stage | `failed` | `readiness` 不變；`latest.error` 相同；`needs_source_action` 為真 | 規格 §7.2 第一列；Source API §6.2 | T\*：`test_status.py::test_a_first_revision_rejected_is_not_ready_with_no_canonical_content`、`test_a_rejected_latest_revision_leaves_its_canonical_content_stale`；E：情境 36、38 | ① |
| A7 | `failed` / `null`，平台的錯，`retryable` `true` | canonical 回報 `failed`，`cause` 不是 `source` | `message` 換成固定句子，其他欄位原樣 | `failed` | 同上，`needs_source_action` 為假 | 規格 §7.2 第二列、§5.5 Errors | T\*：`test_status.py::test_a_platform_failure_shows_on_latest_with_the_fixed_message`；E：情境 39、40、41、43（401）、46 | ① |
| A8 | `failed` / `null`，平台的錯，`retryable` `false` | 同上 | 同上 | `failed` | 同上 | 同上 | T：`test_batches.py::test_a_revision_failed_for_good_declared_again_is_unchanged`；E：情境 42、43（400）、44、45 | ① |
| A9 | `failed` / `null`，`VERSION_WITHDRAWN` | 派出前或執行中，版本被撤回 | 固定句子，`retryable` `true`，`cause` `platform` | `failed` | `latest` 很快換成掃描開的新 request | 規格 §9、§12；Source API §6.2 | T：`test_dispatcher.py::test_a_queued_request_of_a_withdrawn_version_ends_instead_of_starting`、`test_reconciler.py::test_the_reconciler_terminates_a_running_workflow_of_a_withdrawn_version`、`test_scan.py::test_a_withdrawn_version_s_queued_request_ends_and_is_rerun_under_the_adopted_one` | ② |
| A10 | `failed` / `null`，`WORKFLOW_ENDED_WITHOUT_RESULT` | workflow 被終止或逾時，沒有留下 error block，reconciler 記下 | 固定句子，`retryable` `true`；`metadata` 只有 `status`，沒有 `cause` | `failed` | 相同 | 規格 §12、§5.5 Errors | T：`test_reconciler.py::test_the_reconciler_records_ended_workflows_and_leaves_running_ones` | ②，並見第 7 節的觀察 |
| A11 | `failed` / `null`，`NO_CANONICAL_REVISION` | canonical 回報成功，但沒有形成 Canonical Revision（沒有 candidate、`ref` 不對、版本已撤回） | 固定句子，`retryable` `false`，`cause` `platform` | `failed` | `readiness` 不變 | 規格 §5.5 的表第五列；ADR-0017 的第 1 點 | T\*：`test_request_shown.py::test_a_success_that_formed_no_canonical_revision_shows_failed`；T：`test_acceptance.py` 的三個 `…_forms_no_acceptance` | ②：真的 workflow 造不出來 |
| A12 | `processing` / `projections` | canonical 成功並形成 Canonical Revision，還有 projection 沒有最後的答案 | 無 | `processing` | 第一版：`canonical_ready`；`canonical.state` `ready` | 規格 §5.5 | T：`test_request_shown.py::test_after_canonical_success_the_request_waits_in_the_projections_phase`、`test_readiness.py::test_the_first_acceptance_records_canonical_ready_and_the_scan_corrects_nothing`；E：情境 1、5、9 | ①；之後的組合在第二段 |
| A13 | `succeeded` / `null`，canonical 結束的同一刻 | Source 不要求任何 projection；或每一列在那一刻已經是最後的答案（較新的版本已經被提供、平台的 refresh） | 無 | `succeeded` | 沒有 projection 時停在 `canonical_ready` | 規格 §5.5 Settling | T：`test_request_shown.py::test_with_no_required_projection_canonical_success_settles_the_request`、`test_a_platform_refresh_of_a_served_revision_settles_at_canonical_end`、`test_a_later_revision_served_settles_the_earlier_request`、`test_readiness.py::test_a_source_requiring_no_projection_stays_canonical_ready` | ① |
| A14 | 舊版的 request 在較新的版本之後才結束 canonical | 兩個版本的 request 同時在跑，舊版較晚結束 | 無 | 依列而定 | 目前的 Canonical Revision 仍是新版的；舊版的結果記下但不成為目前版本 | 規格 §3、§5.5 | T：`test_acceptance.py::test_the_newer_source_revision_is_current_whichever_result_arrives_first`（驗的是存的結果，不是回應）、`test_request_shown.py::test_a_later_revision_served_settles_the_earlier_request`；E：情境 12 | ②：舊版較晚結束時 Source 讀到的回應，沒有一個測試直接驗 |
| A15 | `cancelled` / `null` | request 還沒 final 時文件被刪除 | 無 | `cancelled` | `deleting` 再到 `deleted`；`latest`、`canonical` 是 `null`，`serving` 是空的 | 規格 §5.5 的表第一列、§8 | T\*：`test_request_shown.py::test_a_deletion_cancels_the_requests_not_shown_final_and_keeps_their_rows`；T：`test_deletion_shown.py::test_the_cancelled_request_and_the_delete_request_agree`；E：情境 13 | ① |
| A16 | 2026-12-07 之前就結束的 request | 升級前的資料 | 照當時存的顯示，沒有列；當時因刪除而結束的顯示 `failed` 帶 `DOCUMENT_DELETED` | 相同 | — | 規格 §5.5、§13；Source API §6.2 第一列 | T\*：`test_request_shown.py::test_a_request_that_ended_before_shows_what_it_showed`；T：`test_deletion_shown.py::test_deletions_an_earlier_image_recorded_show_as_section_8_says` | ②：只有舊資料會有 |

**`readiness` 和這些列怎麼搭配。** `readiness` 看的是文件，不是這一個 request，所以用規則寫：

| 規則 | 內容 | 證據 |
|---|---|---|
| G1 | 文件沒有目前的 Canonical Revision 時是 `not_ready`，不論 request 在哪個狀態。第一版的 A1 到 A11 都是 `not_ready` | T\*：`test_a_first_revision_rejected_is_not_ready_with_no_canonical_content` |
| G2 | 已經有內容的文件送新版：finalize 的那一刻，原本 `ready` 的變成 `ready_stale`；之後新版的 request 走 A1 到 A11，`readiness` 都不再變，`canonical.state` 是 `stale` | T：`test_readiness.py::test_a_finalized_revision_makes_a_ready_document_stale_from_that_moment`、`test_an_update_whose_projections_serve_the_older_revision_is_ready_stale`；E：情境 38 |
| G3 | 所以最新版的 request 還在 A1 到 A11 時，`readiness` 只會是 `not_ready`、`canonical_ready`、`partially_ready`、`ready_stale` 之一 | 由 G1、G2 |
| G4 | `ready` 和一個還沒結束的 request 同時出現只有兩種：平台的 refresh（不進 `latest`）、較舊版本的 request（A14） | T：`test_status.py::test_a_platform_refresh_changes_neither_readiness_nor_latest` |
| G5 | 刪除被記錄的那一刻，這份文件每一個還沒 final 的 `process` request 都顯示 `cancelled`。所以 `deleting`、`deleted` 不會和 `queued`、`processing` 同時出現 | T\*：同 A15 |
| G6 | request 在自己的路由上過了 30 天回 `404`，文件的 `latest` 仍然指著它並顯示它的 `state` 與 `error` | 規格 §5.6 寫明；本票的 8 個失敗測試（#644）正是這個行為 |

## 4. 型別允許但到不了的組合（第一段）

| # | 組合 | 擋住它的程式 | 判定 |
|---|---|---|---|
| N1 | `phase` 不是 `null` 而 `state` 不是 `processing`；或 `processing` 而 `phase` 是 `null` | `shown.state` 只對 `processing` 給 `phase`，而且一定給 | 到不了 |
| N2 | 存的是 `queued` 或 `processing`，卻顯示 `succeeded` 或 `failed` | 結算只選存成 `succeeded` 的 request（`_SETTLE` 的條件）；`final_state` 只由結算與刪除寫入 | 到不了 |
| N3 | 顯示 `processing` / `projections` 或 `succeeded`，但這個 request 沒有形成 Canonical Revision | canonical 成功的交易裡，結算先看有沒有形成；沒有就當場記成 `failed`（A11）。同一個交易，外面看不到中間狀態 | 到不了；例外是 A16 的舊資料 |
| N4 | `failed` 而 `error` 是 `null` | 存成 `failed` 的三個來源（回報、reconciler、撤回）都帶 error block，status report 的檢查要求 `failed` 一定有 `error`；由 `succeeded` 轉成的 `failed` 由顯示補上 | 到不了 |
| N5 | `succeeded` 或 `cancelled` 帶 `error` | `_request_error` 只對顯示為 `failed` 的給 error；stall 只對 `queued` 與 `canonical` 階段判 | 到不了 |
| N6 | `queued` 而 `details` 不是 `null` | 收下回報與把 `queued` 改成 `processing` 是同一句 SQL | 到不了 |
| N7 | 還在 outbox（沒派出）的 request 帶 `PROGRESS_STALLED` | 期限從派出的時間或最後一則回報算；兩者都沒有就不判 | 到不了。後果見第 7 節：Temporal 停擺時 Source 只看到 `queued`，沒有 error |
| N8 | `readiness` `withdrawn` | 沒有任何程式會產生它（pilot 不做撤回，2026-11-18 的裁決） | 到不了 |
| N9 | `readiness` 是 `not_ready` 而 `canonical.state` 是 `ready` 或 `stale`；或反過來 | 兩者由同一個欄位（目前的 Canonical Revision）在同一次讀取算出 | 到不了 |
| N10 | 同一個 Source Revision 有兩個還在 `queued` 或 `processing` 的 request | 資料表的唯一索引 `request_one_active` | 到不了 |
| N11 | finalize 之後還有 `declared` 的 item | finalize 在一個交易裡處理每一個 `declared` 的 item，再把 batch 改成 `finalized` | 到不了 |
| N12 | `kind` `delete` 的 request 顯示 `queued`、`failed` 或 `cancelled`，或帶 `phase` | `deletion_state` 只回 `processing` 或 `succeeded` | 到不了（細節在第二段） |

`readiness` 是 `not_ready` 而某個 `serving[]` 的列不是 `not_ready` 這一格，程式沒有交叉檢查，靠的是「沒有 Canonical Revision 就不會交給 projection」。它留到第二段，連同擋住它的程式一起寫。

## 5. 失敗表

每一列看四件事：Source 讀了知道要不要做事（懂）、沒有內部的東西（淨）、和文件一致（文）、三處不矛盾（三）。沒有問題的不另外寫，有問題的寫在「判定」欄。

### 5.0 註冊 Resource（#635 之後）

| 情況 | Source 看到什麼 | 證據 | 判定 |
|---|---|---|---|
| `PUT /v1/resources/{key}` 的 key 不在規則內（英文字母、數字、`-`、`_`，1 到 200 字） | `400 INVALID_ARGUMENT` | T：`test_resources.py::test_registering_a_key_outside_the_rule_is_invalid_argument`、`test_the_key_rule_is_judged_before_the_permission_as_the_length_is` | ① |
| 規則之前註冊的 key | 照樣讀得到、刪得掉、宣告得進去；只是不能再註冊一次 | T：`test_resources.py::test_a_key_registered_before_the_rule_is_read_listed_and_deleted_but_not_registered_again`、`test_batches.py::test_a_document_is_declared_into_a_key_registered_before_the_key_rule` | ① |

#635 沒有新增 `reason`：宣告裡沒註冊過的 key 仍是 item 的 `RESOURCE_NOT_FOUND`（5.2）。

### 5.1 宣告：整個呼叫被拒

Source 在 `POST /v1/batches` 的回應讀到，`error.details[0].reason`。沒有 batch、沒有 request，文件狀態不受影響。文件寫在 Source API §10.2。

| `reason` | HTTP | `message` 的原文 | Source 該做什麼 | 證據 | 判定 |
|---|---|---|---|---|---|
| `UNAUTHENTICATED` | 401 | `A registered credential is required.` | 修憑證，不重試 | T：`test_api.py::test_a_caller_without_a_registered_pep_credential_is_rejected` | ① |
| `PERMISSION_DENIED` | 403 | `The credential needs <權限>.` | 同上 | T：`test_resources.py::test_a_write_needs_a_manage_relations_credential_and_a_read_any_source_credential` | ① |
| `INVALID_ARGUMENT` | 400 | 依欄位而定，指出 `body.items.<index>.<field>` | 修好再送 | T：`test_api.py::test_a_body_that_cannot_be_read_as_json_is_an_aip_193_error`、`test_declared_constraints.py` | ① |
| `TOO_MANY_ITEMS` | 400 | `At most 50 items.` | 少送幾個 | T：`test_batches.py::test_7_too_many_items_is_400_and_too_frequent_declarations_429` | ① |
| `IDEMPOTENCY_KEY_REUSED` | 422 | `The Idempotency-Key was used with another body.` | 新的宣告用新的 key | T：`test_batches.py::test_2_a_repeated_declaration_or_finalization_returns_the_first_answer` | ① |
| `ALL_ITEMS_REJECTED` | 422 | `Every item is rejected.`，回應另帶 `items` | 逐項讀 `items[].error` | T：`test_batches.py::test_9_…`、`test_10_…`；文件範例的測試 | ① |
| `RATE_LIMITED` | 429 | `At most 50 declared items per minute.`，帶 `Retry-After` | 等了再送 | T：同 `test_7_…` | ① |
| `ADMISSION_PAUSED` | 503 | `Admission is paused.` | 等了再送 | T：`test_batches.py::test_8_a_pause_refuses_declarations_and_still_finalizes_open_batches` | ① |
| `AUTHZ_UNAVAILABLE` | 503 | `No decision could be made.` | 等了再送 | T：`test_batches.py::test_9_…` | ① |

### 5.2 宣告：單一 item 被拒

Source 在同一個回應的 `items[].status` `rejected` 與 `items[].error` 讀到，之後 `GET /v1/batches/{batch_id}` 也讀得到。其他 item 照常。文件寫在 Source API §10.3，每一個 `reason` 都有列。

| `reason` | `message` 的原文 | 證據 | 判定 |
|---|---|---|---|
| `INVALID_ARGUMENT`，帶 `metadata.field` 與 `metadata.rule` | 規格 §12 的 19 條，每條一句，不重複 Source 送的值 | T：`test_item_errors.py::test_the_same_items_are_refused_with_the_same_reason_as_before`、`test_batches.py::test_malformed_items_are_rejected_one_by_one` | ① |
| `TOO_MANY_FILES` | `The item has more than 1000 files.` | T：`test_batches.py::test_an_item_of_more_than_1000_files_is_rejected_alone` | ① |
| `FILE_LIST_TOO_LARGE` | `The item's file list is too large; shorten its paths or media types.` | T：`test_batches.py::test_a_file_list_at_its_size_limit_is_accepted_and_one_byte_more_is_rejected` | ① |
| `FILE_TOO_LARGE` | `A file is larger than the maximum file size.` | T：`test_batches.py::test_malformed_items_are_rejected_one_by_one` | ① |
| `UNSUPPORTED_FORMAT` | `No Processing Profile version is adopted for the main file's format.` | T：`test_batches.py::test_a_type_not_adopted_stays_unsupported_in_any_spelling` | ①；`message` 用的是平台的詞（Processing Profile），文件已說明 `message` 可能如此 |
| `SOURCE_VERSION_REQUIRED` | `The Source orders by source_version; the item has none.` | T：`test_batches.py::test_6_stale_conflicting_and_unversioned_items_are_rejected` | ① |
| `RESOURCE_REQUIRED` | `A new document needs a Resource and the Source has no default.` | T：`test_batches.py::test_malformed_items_are_rejected_one_by_one` | ① |
| `RESOURCE_NOT_FOUND` | `The Source registered no Resource with this key.` | T：`test_batches.py::test_11_…` | ① |
| `BINDING_CONFLICT` | `The document is bound to another Resource.` | T：`test_batches.py::test_11_…` | ① |
| `STALE_SOURCE_VERSION` | `A higher source_version is already admitted.` | T：`test_batches.py::test_6_…` | ① |
| `VERSION_CONFLICT` | `This source_version is already admitted with other content.` | T：`test_batches.py::test_6_…` | ① |

### 5.3 上傳

Source 在 `PUT` 的回應讀到。batch 留在 `open`，item 留在 `declared`。文件寫在 Source API §5.3 與 §10.2。

| `reason` | HTTP | `message` 的原文 | 證據 | 判定 |
|---|---|---|---|---|
| `LENGTH_REQUIRED` | 411 | `Content-Length is required.` | T：`test_openapi_v1.py::test_an_upload_without_content_length_is_411` | ① |
| `SIZE_MISMATCH` | 400 | `The size differs from the declaration.` | T：`test_uploads.py::test_a_size_other_than_declared_is_refused_before_any_byte_is_stored` | ① |
| `DIGEST_MISMATCH` | 422 | `The SHA-256 differs from the declaration.` | T：`test_uploads.py::test_a_file_that_differs_from_its_declaration_is_not_staged` | ① |
| `MEDIA_TYPE_MISMATCH` | 422 | `The detected media type differs from the declaration.` | T：`test_media_type_flow.py::test_an_attachments_type_unlike_its_bytes_in_any_spelling_fails_detection` | ① |
| `NOT_FOUND` | 404 | `The batch item has no such upload.` | T：`test_uploads.py`（沒有核對是哪一個測試） | ① |
| `BATCH_FINALIZED` | 409 | `The batch is finalized.` | T：`test_uploads.py::test_an_upload_that_ends_after_finalization_is_refused_and_leaves_nothing` | ① |
| `BATCH_EXPIRED` | 409 | `The batch expired.` | T：`test_batches.py::test_10_…` | ① |
| `UNAVAILABLE` | 503 | `Storage is unavailable; repeat the upload.` | 沒有找到對應的測試 | ② |

### 5.4 finalize

整個呼叫被拒時在回應讀到；單一 item 被拒時在回應的 `items[]` 與 batch 路由讀到。文件寫在 Source API §5.4、§10.2、§10.3。

| 層 | `reason` | `message` 的原文 | 證據 | 判定 |
|---|---|---|---|---|
| 呼叫 | `BATCH_EXPIRED`（409） | `The batch expired.` | T：`test_batches.py::test_10_…` | ① |
| 呼叫 | `ALL_ITEMS_REJECTED`（422） | `Every item is rejected.`；batch 關閉 | T：`test_batches.py::test_9_…` | ① |
| 呼叫 | `UNAVAILABLE`（503） | `Storage cannot say whether the files are in place.` | T：`test_batches.py::test_storage_that_cannot_answer_is_503_and_the_batch_stays_open` | ① |
| item | `FILES_MISSING` | `A file to upload is not in place.` | T：`test_batches.py::test_10_missing_files_reject_only_their_item_and_an_open_batch_expires` | ① |
| item | `STALE_DECLARATION` | `Another batch created the document after the declaration; declare again.` | T：`test_batches.py::test_a_document_another_batch_created_meanwhile_is_a_stale_declaration` | ① |
| item | `DOCUMENT_DELETED` | `The document was deleted after the declaration.` | T：`test_batches.py::test_14_an_item_declared_before_a_deletion_is_rejected_and_a_new_c_is_a_new_document` | ① |
| item | `RESOURCE_NOT_FOUND`、`UNSUPPORTED_FORMAT`、`STALE_SOURCE_VERSION`、`VERSION_CONFLICT`、`INVALID_ARGUMENT`（`SOURCE_VERSION_KIND`） | 同 5.2 | T：`test_batches.py::test_9_…`、`test_without_an_adopted_version_the_format_is_unsupported_at_finalize`、`test_12_…` | ① |

### 5.5 dispatcher 啟動 workflow

| 情況 | Source 看到什麼 | 平台接下來 | 證據 | 判定 |
|---|---|---|---|---|
| Temporal 啟動失敗 | 什麼都沒變：`queued`，沒有 `error`，沒有時限 | 1、2、4 秒…最多 60 秒後再試；平台的儀表與警示負責 | T：`test_dispatcher.py::test_rows_wait_through_a_temporal_outage_and_all_start_once_after_it`、`test_a_row_that_failed_many_times_waits_the_cap_and_no_longer` | ②。規格 §7.2 寫明還在 outbox 的不算 stall；Source API §6.1 的 `queued` 那一列說「Keep polling」。Source 無從分辨「排隊」與「平台啟動不了」，這是規格的選擇，不是發現 |
| 額度滿（全平台 1000、每個 Source 500 個在處理中） | 同上 | 有空位就派出 | T：`test_dispatcher.py::test_sources_take_turns_and_one_at_its_budget_waits` | ② |
| 版本在派出前被撤回 | `failed`，`VERSION_WITHDRAWN`，固定句子，`retryable` `true` | 掃描在 5 分鐘內用新採用的版本重跑 | T：見 A9 | ② |
| 文件在派出前被刪除 | `cancelled`，沒有 `error`（存的是 `DOCUMENT_DELETED`） | 不啟動 | T：`test_deletion.py::test_a_deletion_ends_its_requests_not_dispatched_and_leaves_a_dispatched_one`、見 A15 | ① |

### 5.6 canonical 的四個階段

Source 在三處讀到同一個 error：request 的 `error`、文件狀態的 `latest.error`；batch 的 item 只顯示 `status` `failed`，不帶 error（item 的 `error` 是宣告或 finalize 被拒時才有）。三處不矛盾。

**規則（admission 的顯示）：** `metadata.cause` 是 `source` 時整個 error 原樣給 Source。其他一律把 `message` 換成 `Processing failed for a platform reason; the platform owner is alerted.`，`reason`、`domain`、`retryable`、`metadata`、`support_ref` 原樣。

**來源的錯**（`cause` `source`，`retryable` `false`；Source 修好檔案再宣告，同一個 `source_version` 可以重用；平台不重跑，同樣的檔案重送是 `unchanged` 且不計額度）

| 階段 | `reason` | `message` 的原文 | `metadata` 另帶 | 證據 | 判定 |
|---|---|---|---|---|---|
| prepare（PDF） | `PASSWORD_REQUIRED` | `PDF cannot be opened or read` | — | U：`test_prepare.py::test_password_protected_pdf_is_a_source_failure`；E：情境 36 | ③ #643：和下一列同一句，和文件的範例不同。③ #645：文件沒列 |
| prepare（PDF） | `CORRUPT_PDF` | `PDF cannot be opened or read`；零頁時 `PDF has no pages` | — | U：`test_prepare.py::test_corrupt_pdf_is_a_source_failure`；E：情境 36、38（零頁沒跑） | ③ #645：文件沒列 |
| prepare（PDF） | `PAGE_LIMIT_EXCEEDED` | `Source exceeds the processing limit` | `limit`、`actual` | U：`test_prepare.py::test_too_many_pages_is_a_source_failure`；E：情境 36 | ③ #645：文件沒列，上限也沒寫 |
| prepare（PDF） | `PIXEL_LIMIT_EXCEEDED` | 同上 | `limit`、`actual`、`page` | U：`test_prepare.py::test_too_many_pixels_on_a_page_is_a_source_failure` | ②、③ #645 |
| prepare（PDF） | `SIZE_LIMIT_EXCEEDED` | 同上 | `limit`、`actual` | U：`test_prepare.py` | 預設設定下到不了：處理上限 100 MiB，宣告的檔案上限 50 MiB 先擋 |
| prepare（Markdown） | `SIZE_LIMIT_EXCEEDED` | 同上 | `limit`、`actual` | U：`test_markdown.py::test_a_main_file_over_the_size_limit_is_rejected`；E：情境 36 | ① |
| prepare（Markdown） | `ENCODING_UNSUPPORTED` | `Main file is not UTF-8` | — | U：`test_markdown.py::test_a_main_file_that_is_not_utf8_is_rejected`；E：情境 36 | ① |
| parse（Markdown） | `NESTING_LIMIT_EXCEEDED` | `Source exceeds the processing limit` | `limit`、`line` | U：`test_markdown.py::test_a_nesting_too_deep_fails_the_parse_stage_as_a_source_rejection`；E：情境 36 | ① |
| parse（Markdown） | `ATTACHMENT_MISSING` | `Image target matches no attachment` | `line`、`target`（Source 自己寫的路徑，最多 200 字） | U：`test_markdown.py::test_a_target_matching_no_attachment_fails_with_the_target_and_line`；E：情境 36 | ① |
| parse（Markdown） | `IMAGE_LIMIT_EXCEEDED` | `Source exceeds the processing limit` | `limit`、`actual` | U：`test_markdown.py::test_more_distinct_images_than_the_limit_are_rejected` | ② |
| parse（Markdown） | `ATTACHMENT_UNREADABLE` | `Attachment image cannot be decoded` | `line`、`path` | U：`test_markdown.py::test_an_attachment_in_a_read_format_that_does_not_decode_is_unreadable` | ② |
| parse（Markdown） | `PIXEL_LIMIT_EXCEEDED` | `Source exceeds the processing limit` | `limit`、`actual`、`line`、`path` | U：`test_markdown.py::test_an_image_over_the_pixel_limit_is_rejected` | ② |

三個上限的 `message` 都是同一句 `Source exceeds the processing limit`，要看 `reason` 與 `metadata` 才知道是哪一個上限。Markdown 的在 Source API §5.5 有說明；PDF 的沒有（#645）。

**平台的錯**（Source 讀到固定句子；Source 不用做事）

「平台接下來」只有兩種。`retryable` `true`：掃描在 10 分鐘後重跑，間隔加倍到 1 小時；Source 重送同樣的檔案會開新的 request。`retryable` `false`：下一次採用新的 method 版本後重跑一次；Source 重送同樣的檔案是 `unchanged`。

| 階段 | `reason` | `retryable` | `metadata` 另帶 | 什麼時候發生 | 證據 | 判定 |
|---|---|---|---|---|---|---|
| prepare | `INVALID_START_INPUT` | `false` | — | 啟動輸入不合規格，或主檔型別不是這個工作流程的 | U：`test_prepare.py`、`test_workflow_start.py` | ②；已知的一例是 #552 |
| prepare | `ADOPTED_VERSION_MISMATCH` | `false` | — | worker 的 profile 不是 request 採用的版本 | U：`test_prepare.py::test_adopted_version_other_than_the_worker_profile_is_an_integrity_failure` | ② |
| prepare、parse、finalize | `SOURCE_NOT_FOUND` | `false` | — | custody 的原始檔不在 | U：`test_prepare.py`；E：情境 44 | ①；Source 的出路見第 7 節 |
| prepare、parse、finalize | `SOURCE_DIGEST_MISMATCH` | `false` | — | custody 的原始檔和宣告的不同 | U：`test_markdown.py::test_main_bytes_that_differ_from_the_declaration_are_a_platform_failure`；E：情境 45 | ①；同上 |
| parse（PDF） | `NATIVE_PARSE_FAILED` | `false` | — | docling 轉換一組頁失敗 | 沒有測試 | ②：連單元測試都沒有 |
| parse（PDF） | `NATIVE_COVERAGE_INCOMPLETE` | `false` | — | 各組頁的結果湊不齊 | U：`test_parse.py::test_groups_that_do_not_cover_every_page_fail_integrity` | ② |
| enrich | `INPUT_DIGEST_MISMATCH` | `true` | `item_id` | 項目的輸入不見或被改 | U：`test_enrich_local.py::test_an_input_that_differs_from_its_digest_fails_integrity` | ② |
| enrich | `METHOD_UNAVAILABLE` | `true` | `item_id` | 模型權重或模型服務的連線沒有設定 | U：`test_enrich_local.py::test_missing_ocr_weights_are_a_configuration_failure` | ②。它在工作流程裡的 `message` 是 exception 的文字，admission 會換掉 |
| enrich | `METHOD_ERROR` | `false` | `item_id` | 一個 method 拋出沒預期的例外 | U：`test_enrich_local.py::test_an_exception_inside_a_method_is_a_method_failure` | ② |
| enrich | `REQUEST_CAP_EXCEEDED` | `false` | `item_id`、`limit` | 一次 attempt 送出的外部請求超過上限 | U：`test_enrich_vlm.py`、`test_check.py::test_the_request_cap_counts_the_check_items` | ② |
| enrich | `RECEIPT_CONFLICT` | `true` | `item_id` | 兩個 worker 在同一次 attempt 送同一個請求 | U：`test_enrich_vlm.py::test_a_receipt_another_worker_took_fails_the_document_retryably` | ② |
| enrich | `INFERENCE_REQUEST_REJECTED` | 401、403、404、3xx 是 `true`，其他是 `false` | `item_id`、`status` | 模型服務拒絕請求 | U：`test_enrich_vlm.py::test_a_rejected_request_fails_the_document`；E：情境 43 | ① |
| enrich | `SECTIONS_MISSING` | `false` | `item_id` | 摘要的段落檔不見或被改 | 沒有測試 | ②：連單元測試都沒有 |
| finalize | `ENRICHMENT_INCOMPLETE` | 缺的結果全是服務中斷時 `true`，否則 `false` | `failed`、`not_run`、`item_id`；`category` 是 `platform` 或 `method` | 任何一個 enrichment 項目沒有結果（#276） | U：`test_finalize.py`、`test_check.py`；E：情境 39、40、42 | ①；摘要與 d3 的壞答案沒有端到端 |
| finalize | `QUALITY_CHECK_INCOMPLETE` | 同上 | 同上 | 任何一個 d3 檢查沒有判斷 | U：`test_check.py::test_without_an_answer_the_request_fails_retryably_and_a_rerun_fills_the_judgement_in`、`test_a_reply_without_a_score_fails_the_request_for_good`；E：情境 41 | ① |
| finalize | `OUTCOME_RECORD_MISSING` | `true` | `item_id` | 項目的結果紀錄不見或被改 | U：`test_finalize.py::test_an_item_without_an_outcome_record_fails_integrity` | ② |
| finalize | `STATUS_RULE_UNKNOWN` | `false` | — | profile 指名的 status rule 不存在 | U：`test_finalize.py::test_an_unknown_status_rule_is_a_configuration_failure` | ② |
| finalize | `CANONICAL_INVALID` | `false` | `check`、`detail`（最多 200 字） | 做出來的 Canonical content 沒通過自己的檢查 | U：`test_canonical_mapping.py::test_a_candidate_that_breaks_a_check_fails_it_not_retryable` | ②；`detail` 見第 7 節 |
| finalize | `ARTIFACT_MISMATCH` | `true` | `check`、`detail`（content 裡公開的 artifact 參照） | 內容的圖或檔不見或被改 | U：`test_canonical_mapping.py::test_an_artifact_missing_or_changed_fails_retryable` | ② |
| 任何階段 | `PLATFORM_ERROR` | `true` | `activity`（Activity 的名稱） | 一個 Activity 重試用盡、逾時，或拋出沒有分類的例外。在工作流程裡 `message` 是 exception 的文字 | U：`test_workflow.py::test_an_unclassified_activity_failure_is_a_retryable_platform_error`；E：情境 46 | ①：Source 讀到的是固定句子 |

### 5.7 admission 自己判的

| `reason` | 什麼時候 | `state` | `message` 的原文 | 文件 | 證據 | 判定 |
|---|---|---|---|---|---|---|
| `PROGRESS_STALLED` | canonical 超過期限沒有回報 | 仍是 `queued` 或 `processing`，不是 `failed` | `Not finished within the time limit; the platform owner is alerted.` | Source API §6.1、§6.4 | T：見 A2、A4 | ② |
| `WORKFLOW_ENDED_WITHOUT_RESULT` | workflow 結束而沒有 error block | `failed` | 固定句子 | §6.2「Anything else」 | T：見 A10 | ② |
| `VERSION_WITHDRAWN` | 版本被撤回 | `failed` | 固定句子 | §6.2 有專列 | T：見 A9 | ② |
| `NO_CANONICAL_REVISION` | 成功但沒有形成 Canonical Revision | `failed` | 固定句子 | §6.2 有專列 | T\*：見 A11 | ② |
| `DOCUMENT_DELETED` | 升級前因刪除而結束的 request | `failed`（現在的是 `cancelled`） | `The document was deleted before its processing started.` | §6.2 第一列 | T：見 A16 | ② |

`PROJECTION_RETRIES_EXHAUSTED` 與 `DELETION_STALLED` 在第二段。

### 5.8 訊息的四項判定，整體

| 項目 | 結果 |
|---|---|
| 懂：Source 知道要不要做事 | 來源的錯：`reason` 加 `metadata` 足以知道修什麼，但 `PASSWORD_REQUIRED` 的 `message` 幫不上忙（#643），PDF 的上限 Source 事先不知道（#645）。平台的錯：固定句子說明不用做事。`retryable` `false` 時沒有寫等不及的出路（第 7 節，列給使用者） |
| 淨：沒有內部的東西 | `message` 都乾淨。`metadata` 有四個鍵帶平台自己的識別碼：`activity`、`item_id`、`status`、`detail`，其中一種情況會是整個物件鍵（第 7 節） |
| 文：和文件一致 | Source API §6.2 照 `cause` 分，不逐個列平台的 `reason`，並寫明 `reason` 會增加，所以平台的 `reason` 沒有逐個列不算發現。來源的 `reason`：Markdown 的七個都在 §5.5；PDF 的四個都沒列（#645） |
| 三：三處不矛盾 | request 的 `error` 與文件的 `latest.error` 由同一段程式算出；item 只帶 `status`。沒有矛盾 |

## 6. `details`：每個階段回報什麼

request 的 `details` 是目前這一次 attempt 最後一則回報的 `attempt_id`、`seq`、`stage`、`progress`。它不帶那則回報是 `running`、`succeeded` 還是 `failed`。

| 工作流程 | 階段 | 什麼時候報 | `progress` 的值 | 當下是不是事實 |
|---|---|---|---|---|
| PDF | prepare | 開始、結束 | `null` | 是：沒有數字 |
| PDF | parse | 開始；每一組頁做完；結束 | `{done, total, "pages"}`：開始時 0，之後是做完的最後一頁的頁碼 | 是。組是依序做的，`done` 是實際做完的頁數 |
| PDF | enrich | 開始 | `null`（#636，已合併） | 是 |
| PDF、Markdown | enrich，摘要超過 600 秒時 | 每 600 秒內最多一次 | `{done, total, "chunks"}`，之後換成 `{done, total, "requests"}` | `done` 是事實。`requests` 的 `total` 是計畫的上限，`done` 可能到不了；重試時 `done` 會從 0 再來。規格 §7.3 與 Source API §6.1 都寫明 |
| PDF、Markdown | enrich | 結束 | `{done, total, "items"}`，done 等於做完的項目數 | 是 |
| PDF、Markdown | finalize | 開始、結束 | `null` | 是 |
| Markdown | prepare、parse | 開始、結束 | `null` | 是 |
| 兩者 | 任何階段失敗 | 失敗時 | `null`，`stage` 是失敗的階段 | 是。注意 `ENRICHMENT_INCOMPLETE` 與 `QUALITY_CHECK_INCOMPLETE` 是在 `finalize` 判的，所以模型服務中斷時 `stage` 顯示 `finalize`，不是 `enrich` |

另外三點，都合規格：

- parse 結束到 enrich 開始之間（列出 enrichment 項目的那一步），`details` 停在 parse 的 N of N。
- 重派之後 `details` 回到 `null`，`state` 仍是 `processing`（A5）。
- 進入 `projections` 階段後 `details` 不再變，停在 `finalize`。

這一節沒有新的發現。#636 是已知的那一例，已經修好。

## 7. 發現與處置

### 已開票

| 票 | 發現 | 趕不趕得上 `v0.8.0` |
|---|---|---|
| #643 | `PASSWORD_REQUIRED` 的 `message` 和 `CORRUPT_PDF` 同一句（`PDF cannot be opened or read`）；Source API 文件 §7 的兩個範例寫 `PDF needs a password`。範例是從 admission 的測試擷取的，那裡的 error block 是手寫的 | 還沒開工；改一句話加測試。使用者還沒裁決改程式或只改文件 |
| #644 | admission 的 8 個測試從 2026-12-19 16:00（台北）起固定失敗：status report 的測試資料把 `observed_at` 寫死成 2026-11-19，失敗的 request 過了 30 天保留期，再讀就是 `404`。之後每一次 CI 的 `tests` 都會紅 | 還沒開工；它擋住截止前所有要跑 CI 的合併 |
| #645 | Source API 文件沒有 PDF 的來源錯誤與上限：四個 `reason` 都沒列，預設 64 頁與每頁 20,000,000 像素也沒寫。65 頁的 PDF 宣告、上傳、finalize 都過，處理時才失敗 | 還沒開工；只補文件 |

### 觀察，不算發現

- `WORKFLOW_ENDED_WITHOUT_RESULT` 的 error 沒有 `metadata.cause`，其他平台的 error 都有 `platform`。「是 `source` 就歸 Source，否則歸平台」的規則照樣成立，所以不算不一致；補上 `cause` 是純新增。
- Temporal 啟動不了時，Source 只看到 `queued`，沒有 error、沒有時限（N7、5.5）。規格 §7.2 明寫還在 outbox 的不算 stall。

### 列給使用者，不在本票決定

1. **平台原因、`retryable` `false` 的失敗，Source 沒有被告知出路。**
   - 現況：`SOURCE_NOT_FOUND`、`SOURCE_DIGEST_MISMATCH`，以及模型連兩次回壞答案造成的 `ENRICHMENT_INCOMPLETE`。Source API §6.2 寫「不用做事」；重送同樣的檔案是 `unchanged`；平台要等採用新的 method 版本才重跑一次。情境 42、44、45 跑出來就是這樣。
   - 先前的裁決：canonical persistence 設計 §7 寫明原始檔不在時「同樣內容重交一樣失敗，Source 刪除後重交」，pilot 不做新機制，PROD 前由 #269 決定。壞答案那一種是 #276 的分類。
   - 建議：不改狀態機、不改程式。只在 Source API §6.2「Anything else」那一列補上等不及時的出路（送新內容，或刪除文件再送一次），和同一張表 `PROJECTION_RETRIES_EXHAUSTED` 那一列的寫法一致。只靠新增就能做。
   - 要使用者決定的：要不要在文件上告訴 Source 可以刪除再送。刪除會讓原本提供的舊版在新版完成前消失。
2. **檔案內容造成的項目失敗，顯示成平台原因。**
   - 現況：一個沒有儲存格的表格（`NO_TABLE_CELLS`）或解不開的圖（`RENDER_FAILED`）讓整份以 `ENRICHMENT_INCOMPLETE` 失敗，`cause` `platform`、不可重試。
   - 先前的裁決：#276 的分類表明寫「內容造成的失敗」是平台原因、不可重試，依據是 2026-11-21 的 B7。
   - 建議：不處理。Source 改不了解析器的判斷，標成 `source` 反而叫他修修不了的東西。已提交的驗證資料裡這兩個代碼沒有出現過，實際多常發生沒有量過。
3. **canonical 的 stall 沒有終點。**
   - 現況：workflow 沒有整體的時限。它的 worker 不回來時，request 一直是 `queued` 或 `processing` 帶 `PROGRESS_STALLED`；reconciler 看到 workflow 還在執行就不動它。這段期間 Source 重送同樣的檔案會落在同一個 request 上（C1），不會開新的。
   - 規格怎麼說：ADR-0017 第 4 點與規格 §7.2 定的是 stall 怎麼顯示（還沒結束的 request 帶 error），沒有定它什麼時候結束。平台的負責人會收到警示；worker 回來後 workflow 接著跑，error 消失。
   - Source 的出路：送內容不同的新版，或刪除文件。
   - 能不能只靠新增修掉：能。例如過了更長的期限由平台終止 workflow，request 以 retryable 的失敗結束，掃描重跑；不改既有的狀態與欄位。
   - 建議：`v0.8.0` 不做。先看公司環境上 stall 實際出現的情況再決定期限；現在定一個數字沒有依據。
4. **平台原因的 request `error` 保留全部 `metadata`。**
   - 現況：只換掉 `message`，`metadata` 照原樣。情境 39 到 46 的證據檔裡 Source 實際收到的鍵：`category`、`cause`、`failed`、`not_run`、`item_id`（如 `document-summary:#`、`d3-check:table-status:#/tables/0`）、`status`（模型服務回的 HTTP 狀態）、`activity`（如 `finalize`）。projection 列的 error 則只留 `metadata.cause`（規格 §5.5），兩者規則不同。
   - 規格怎麼說：規格 §5.5 寫 canonical 的 error「as the reporter sent it」，Source API §6.2 寫其他的鍵是平台的、會變、程式不要依賴。所以照原樣給是寫明的行為。
   - 哪一處會踩到「不含物件鍵」：`CANONICAL_INVALID` 的檢查是 `REFERENCE_FORM` 時，`detail` 是不合格的參照本身；落在文件自己的前綴之外的 artifact，那就是整個物件鍵。這要先有另一個 bug 才會發生，沒有跑出來過。
   - 能不能只靠新增修掉：不能。收斂成只留 `cause` 與 `category` 是拿掉欄位，只有 pilot release 之前可以做（`GET /v1/requests/{request_id}` 在那之前可以改）。
   - 建議：不改。這些鍵對回報問題的人有用，文件也已經說明；`REFERENCE_FORM` 那一處等真的出現再處理。

## 8. 要補的情境（canonical 階段）

2026-12-19 交接到 #638（它的[交接留言](https://github.com/davidlinnnn/data-ingestion/issues/638#issuecomment-7846669340)）。它收了 15 項，做成情境 36 到 47。下面是端到端還跑不出來的，都標在上面的表裡：

| 項 | 沒跑的 | 怎麼造 | 現有的證據 |
|---|---|---|---|
| S2 | 零頁的 PDF（`CORRUPT_PDF` 的第二句 `message`） | 一份沒有頁的 PDF；pdfium 可能根本打不開，那就和截斷的檔相同 | 無 |
| S5 | PDF 的 `PIXEL_LIMIT_EXCEEDED` | 一頁的版面面積超過 5,000,000 平方點，例如 A0 | U |
| S10 | `ATTACHMENT_UNREADABLE` | 型別對、但解不開的圖檔（型別不符在上傳就被擋） | U |
| S11 | `IMAGE_LIMIT_EXCEEDED` | 101 張不同的圖 | U |
| S12 | Markdown 附件的 `PIXEL_LIMIT_EXCEEDED` | 超過 20,000,000 像素的圖 | U |
| P4 的一部分 | 摘要與 d3 的壞答案（`ENRICHMENT_INCOMPLETE`、`QUALITY_CHECK_INCOMPLETE`，`retryable` `false`） | 模型替身對摘要或 d3 回格式錯的答案，連兩次 | U |
| P8 | canonical 的 `PROGRESS_STALLED`（A2、A4） | 停掉 canonical worker，或把 `KP_PIPELINES` 的期限調短 | T |
| — | 模型服務逾時（不是回 503） | 模型替身不回應，等到逾時 | U |

第一段另外有四列只有 T、沒有 E，而且用真的 workflow 造不出來，不建議補：A5（重派）、A9（版本撤回）、A10（workflow 沒有結果就結束）、A11（成功但沒有 Canonical Revision）。

## 9. 第二段還沒做的

- 讀 ADR-0018、規格 §7.4、§8。
- 全表接著 A12 往下：`processing` / `projections` 乘上兩個 projection 各自的列（`served`、`skipped`、`failed`、`waiting`，含 stall 與停止交付）乘上 `readiness`（`canonical_ready`、`partially_ready`、`ready_stale`、`ready`），以及 `succeeded`、帶 `PROJECTION_RETRIES_EXHAUSTED` 的 `failed`。
- 途中的事件：新版本、重送、刪除、一個 projection 先完成、失敗或沉默到上限、保留的交付、平台重跑。
- `kind` `delete` 的 request 與它的列、`deleting`、`deleted`、`DELETION_STALLED`。
- 到不了的組合補上第 4 節留下的那一格。
- 失敗表補上每個 projection 的接手與回報、刪除；projection 列的 `details`。
- handoff 的「要補的情境」交接到 #543。
- #635 改到的路徑（註冊 Resource、Source id 的檢查）已經在第一段對過（5.0）。

## 附：測試的執行

| 範圍 | 什麼時候 | 結果 |
|---|---|---|
| `tests/admission` | 2026-12-19 23:50（台北），`c80e798a` | 1384 過、8 失敗、17 略過。8 個失敗列在 #644 |
| canonical 的 stage 與工作流程測試（`tests/stages` 的九個檔、`test_canonical_mapping.py`、`test_workflow.py`、`test_markdown_workflow.py`、`test_workflow_start.py`） | 2026-12-20（台北），`c80e798a` | 627 過、3 略過 |
