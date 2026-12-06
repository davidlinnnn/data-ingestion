# Knowledge Platform projection owner 指南

**類型：Contract companion。日期：2026-12-06。狀態：協定已寫進規格，還沒實作。**
本文是新的 projection owner 指南的第一版（#416；本票保持開著，之後再修一輪）。它解釋
[admission 規格](knowledge-platform-admission-spec.md) §7.4 的 handoff 協定，以及 SDK
`kp_sdk.handoff` 怎麼用。本文不另立契約：**本文與規格不同的地方，以規格為準。** 平台這一側還沒有
實作：#412 建平台的紀錄、四個呼叫與宣告，#413 建 SDK 對真的 api 的 client，#414 讓 readiness
與刪除判定改讀紀錄，#415 移除舊協定。在那之前，api 照舊協定回答（規格 §7.4 開頭連結的舊版）。

舊的 owner 指南描述被 [ADR-0018](../adr/0018-platform-holds-handoff-state-thin-projection-side.md)
取代的協定，已撤回：[2026-12-06 撤回前的最後一版](https://github.com/davidlinnnn/data-ingestion/blob/15cbfb73df25484e26f1f03273a03db898c6726e/docs/design/knowledge-platform-projection-owner-guide.md)。

本文分三部分。第一部分講設計，給第一次看到它的人。第二部分是狀態機：每個機器先有表格，每一列附規格的
句子，圖只照表格畫。第三部分是 SDK：介面、義務、兩個範例、記憶體裡的平台、名稱對照與現況。

引用的寫法：「§7.4 Offers」指規格 §7.4 裡粗體標題 **Offers.** 那一段；「」裡是規格或 ADR 的原文；
A1、B2、F8、G1 這類代號是 ADR-0018 的裁決。規格沒有定的地方，本文一律寫 **規格未定**，不自己補規則。

## 第三部分：SDK

### SDK 是什麼

SDK 是這個 repo 的 `src/kp_sdk/`。owner 寫的程式只依賴 `kp_sdk.handoff` 這個介面；
`kp_sdk.fake_platform.FakePlatform` 是記憶體裡的平台，給單元測試與範例用；兩個範例 owner 在
`examples/`。SDK 是一個 Python 函式庫，在團隊自己的 Temporal activity 裡呼叫，沒有要另外部署的程序
（E2）。

`kp_sdk.handoff` 的方法簽名定在 #407；簽名以下的 wire 會在 #413 換成規格 §7.4 的路由，簽名不變
（模組 docstring：「everything below the method signatures may change, the signatures not」）。
簽名和規格的差異列在下面的名稱對照表；#413 怎麼處理那些差異，**規格未定**，是 #413 的事。

### 你寫的：每個呼叫

| 呼叫 | 用途 | 對應的規格呼叫 |
|---|---|---|
| `take(limit)` | 拿現在欠著的文件，最多 `limit` 份；移除先、日常更新次、大量工作最後（C5）。每份是一個 `Work`：`uid`、`resource_id`、`kind`、要寫的 `canonical_revision_id`（移除時是 `None`）。`kind` 是 `removal`、`update`、`redo`（宣告的 Redo）或 `bulk`（Reset 之後重交的寫入、新加入的 projection 的補齊）。空的答案表示現在沒有欠的 | `take`：`POST /handoff/v1/offers` |
| `content()`、`artifact()` | 讀那一版的 Canonical content 與產物（規格 §5.9），和 `ProjectionClient` 的同名呼叫一樣 | `GET /read/v1/documents/...` |
| `confirm(works)` | **每次**寫入自己的儲存之前問平台，移除也一樣。逐份回 `write`（現在寫）、`done`（已經 ack，丟掉工作，不回報）、`discard`（丟掉工作，不回報；還欠著的話平台會再交） | `confirm`：`POST /handoff/v1/confirmations` |
| `done(works)` | 寫好了（發布出去的內容已經反映它），或移除完成。這就是 ack（B4）。只能在同一份文件的 `confirm` 回 `write` 之後送 | `report`，`outcome` 為 `done` |
| `skipped(works, reason, cause)` | 刻意不寫這一版；也是 ack。移除不能 `skipped` | `report`，`outcome` 為 `skipped` |
| `failed(works, reason)` | 失敗；平台之後再交，間隔一次比一次長（B6） | `report`，`outcome` 為 `failed` |
| `working(works, stage, progress)` | 還在做；平台多等一個等待時限（B5）。Source 看得到 `stage` 與 `progress`，所以不要放別份文件的資訊；`failed` 的原因也一樣。`confirm` 回 `write` 之後的 write window 不能延長 | `working`：`POST /handoff/v1/progress` |

回報與 `confirm` 都把拿到的 `Work` 原樣交回（`FakePlatform` 拒絕 owner 自己組出來的 `Work`，丟
`ValueError`）。一次可以帶多份，逐份得到結果：以 Resource 為單位的 owner 在一次生成結束時一起確認、
一起回報（D1、D1′）。處理的單位、平行度、湊批的大小與時機都由你的 workflow 決定，換掉它們不用改 SDK。

每個答案、每種回報結果下 owner 該做什麼，在第二部分的 c 節。

### 平台做的

- 沒回報的文件，等待時限過後再交一次（B4、B5）。等待時限由 projection 登記，寫入與移除各一個值，
  移除的較短（F6）；數值都是暫定的（第一部分的數值表）。你不保存讀取位置（F3）。
- 多個 worker 可以同時拉，同一份文件同一時間只交給其中一個（E3）。一份還沒 `confirm` 的交付擋不住
  新的變更：文件被刪除或有新版時，那份交付結束，紀錄立刻再交（移除也一樣），舊交付之後的 `confirm`
  回 `discard`（§7.4 Confirmations，D3）。
- 只交這個 projection 該有的文件；Source 不再要它時交付移除（E5）。新加入的 projection 補齊多少，
  平台從 ack 得知（E4）。

### 你的義務（用 SDK 的說法）

完整的義務清單與規格出處在第一部分〈團隊自己要做的〉。用 SDK 寫時是這幾條：

1. **每次寫入儲存之前先 `confirm`**，只有 `write` 的才寫（F1）。得到 `write` 之後要在 write window
   內寫完，否則放棄：資料庫交易的逾時設得比它短。規格的期限是送出 `confirm` 的時刻加上答案裡的
   `write_within_s`；SDK 的 `confirm` 現在只回 `Answer`，沒有 `write_within_s`（#413），在那之前以登記的
   `write_window_s` 為上限。
2. **重複交付時不做昂貴的工作。** 同一版再交給你、而且 `kind` 不是 `redo` 時，讀一次自己的儲存，確認
   已經有那一版，然後**照樣先 `confirm`、得到 `write` 再 `done`**。規格：「A store that already holds
   the target still asks first, then reports」；沒有 `confirm` 放行的 `done` 會被 `refused`、
   `UNCONFIRMED`，紀錄仍然欠著、會再交。兩個範例與原本上手說明的寫法是直接 `done`，在 `FakePlatform`
   上會通過，對真的 api 不會（見下面的範例說明與差異表）。
3. **移除要清掉手上每一份資料**，包括你為了切換或退回保留的那幾份（C0），而且只清移除所指的
   Resource 底下那一份：同一份文件在別的 Resource 下的留著。
4. **等待時限要涵蓋湊批的時間**，加上生成的時間；涵蓋不了就定期回報 `working`（D3、B5）。
5. **只 ack 真的做進去的。** 一次生成裡失敗的那篇回報 `failed`，頁上保留它的舊內容（D2）；`confirm`
   沒放行的新內容不能進入儲存（F2）。
6. **已刪除的文件不能被晚到的發布寫回去**（F2）。頁可能沿用其他文件的舊內容，平台不知道頁，不收也
   不檢查頁上有哪些文件；做法由你決定。範例的做法：同一個 Resource 的變更一次只跑一個，移除排在正在
   跑的那次生成之後，生成用的是開始時的內容。
7. **讀內容時遇到 `410` 或 `503` `CONTENT_MISSING`，回報 `failed`**（G2）。
8. **儲存從備份還原之後宣告 Reset；程式錯誤讓 ack 不實時，修好程式再宣告 Reset**（B3′、F8）。

### 團隊的兩個宣告

團隊對自己的 projection 有兩個宣告，不放在處理程式裡（F8）。什麼時候用哪一個，在第一部分〈兩個宣告〉；
它們對紀錄、token 與交付做什麼，在第二部分的 d 節。

- **Redo**（C6）：ack 仍然為真，target 是一個版本的文件以 `redo` 再做一次；**不會**把移除再交一次。
- **Reset**（B3′、F8）：每一筆 ack 都作廢，每一份文件再交一次，**包含移除**；儲存已經正確的只補 ack。

宣告的形式（F7a）：呼叫平台的 API，帶一個團隊自己往上加的整數。端點是規格 §7.4 的
`POST /handoff/v1/resets`、`POST /handoff/v1/redos`；Redo 之前可以用 `GET /handoff/v1/summary` 的
`redo_count` 先看會影響幾筆。**SDK 現在沒有這三個呼叫**，由 #413 加入。`FakePlatform` 用
`redo_all()` 與 `restored()` 扮演這兩個宣告，沒有編號。

### 一份文件一筆

[`examples/per_document.py`](../../examples/per_document.py)：一個 workflow 拉文件，每個移除與寫入各是
一個 activity；Temporal 的重試是第一層，平台的再交是後備（B4）。

```python
        if same and work.kind != Kind.REDO:
            await self.handoff.done([work])  # offered again: one read, no costly work (A2)
            return
        served = await self.handoff.content(work.uid, work.canonical_revision_id)
        vector = await asyncio.to_thread(embed, served.body.decode())  # off the event loop
        if await self.handoff.confirm([work]) == [Answer.WRITE]:  # else expired, or done
            self.index.put(work.uid, Entry(work.resource_id, work.canonical_revision_id, vector))
            await self.handoff.done([work])
```

和規格不同的兩處（程式碼照 `examples/` 原樣，CI 逐字比對，所以差異寫在這裡）：

- 第一個分支沒有 `confirm` 就 `done`。依規格那個 `done` 會被 `refused`、`UNCONFIRMED`（§7.4
  Reports），紀錄仍然欠著。照規格的寫法：讀到儲存已經有那一版之後，先 `confirm`，得到 `write` 再
  `done`，不重做 `embed`。
- 註解「else expired, or done」：依規格，等待時限過了的舊交付，token 在 `seq` 與 generation 不變時
  仍然可以得到 `write`（§7.4 Offers）；`discard` 的原因是更新的 `seq`、另一個 generation、target 變了，
  或別的 worker 的寫入正在 write window 裡。

### 以 Resource 為單位、湊批後生成多頁

[`examples/per_resource.py`](../../examples/per_resource.py)：workflow 把同一個 Resource 的文件留著，滿
`Batching.size` 份或第一份等滿 `Batching.window` 秒就生成。移除不等湊批，也把排隊中的同一份拿掉，
但排在那個 Resource 正在跑的生成之後。

```python
        writing = [w for w in works if w.uid in new]
        answers = await self.handoff.confirm(writing)
        confirmed = [w for w, a in zip(writing, answers, strict=True) if a == Answer.WRITE]
        written = {w.uid: new[w.uid] for w in confirmed}  # failed ones keep old content (D2)
        self.wiki.publish(resource_id, written, render(before | written))
        # Only what the published pages reflect is acknowledged (D1′).
        await self.handoff.done(held_already + confirmed)
        await self.handoff.failed(unreadable, "UNREADABLE")
```

和規格不同的一處：`held_already`（儲存已經有那一版的文件）沒有經過 `confirm` 就放進 `done`，依規格
會被 `refused`、`UNCONFIRMED`。照規格要把它們也放進 `confirm`，只對回 `write` 的送 `done`。範例對讀
內容失敗（`PlatformError`）回報 `failed`，符合 G2；內容讀取回 `410` 時 target 已經變了，那個 `failed`
會被 `ignored`（規格 §5.9 的 2026-12-06 註記）。

### 測試

`kp_sdk.fake_platform.FakePlatform` 是記憶體裡的平台：`publish()`、`delete()` 扮演 Source 與平台的
變更，`redo_all()`、`restored()` 扮演宣告，`status()` 近似 Source 看到的一列，時間由你傳入的 `now`
控制。它不是契約。它的模組 docstring 說同一組測試之後要能對著真的 api 跑；下面差異表裡有幾項是
`tests/test_handoff.py` 直接斷言的行為（例如沒有 `confirm` 的 `done` 被接受、舊交付的 `confirm` 回
`discard`），那些測試對著真的 api 不會照原樣通過。範例在 CI 裡對它跑：
[`tests/test_handoff_examples.py`](../../tests/test_handoff_examples.py)。

```python
def platform(clock: Clock) -> FakePlatform:
    return FakePlatform(wait=WAIT, retry=RETRY, now=clock)
```

### 名稱對照：`dev` 上的 SDK 與規格

左欄是 `dev` 上 `src/kp_sdk/handoff.py` 與 `src/kp_sdk/fake_platform.py` 的名稱，中欄是規格 §7.4 的
名稱與路由，右欄列出每一個不一致。

| SDK / `FakePlatform` | 規格 | 不一致 |
|---|---|---|
| `Handoff.take(limit=1)` | `take`，`POST /handoff/v1/offers`，body `{"limit"}`，1 到 1000 | SDK 有預設值 1 |
| `Work` | 一個 offer（§7.4 Offers 的欄位表） | 無 |
| `Work.uid` | `document_uid` | 名稱不同 |
| `Work.resource_id` | `resource_id` | 無 |
| `Work.kind`：`Kind.REMOVAL`、`UPDATE`、`REDO`、`BULK` | `kind`：`removal`、`update`、`redo`、`bulk` | 值相同 |
| 無 | `action`：`write` 或 `remove` | SDK 沒有這個欄位；owner 用 `kind == Kind.REMOVAL` 判斷 |
| `Work.canonical_revision_id` | `canonical_revision_id` | 無 |
| 無 | `source_revision_id` | SDK 沒有這個欄位 |
| `Work._handle`（私有，`FakePlatform` 給 uuid 字串） | `token`：不透明、最多 512 字元、平台簽章、帶拿走它的 projection | 名稱不同；fake 的值沒有簽章，也不帶 `seq` 或 generation |
| `Handoff.working(works, stage, progress)`，回傳 `None` | `working`，`POST /handoff/v1/progress`，逐項回 `taken` 或 `ignored` | SDK 不回結果 |
| `Progress(done, total, unit)` | `progress`：`{"done", "total", "unit"}` | 無 |
| `Handoff.confirm(works)`，回傳 `list[Answer]` | `confirm`，`POST /handoff/v1/confirmations`，逐項 `{"answer"}`，`write` 另帶 `write_within_s` | SDK 沒有 `write_within_s` |
| `Answer.WRITE`、`DISCARD`、`DONE` | `write`、`discard`、`done` | 值相同 |
| `Handoff.done(works)`、`skipped(...)`、`failed(...)`，回傳 `None` | 一個 `report`，`POST /handoff/v1/reports`，`outcome` 為 `done`、`skipped`、`failed`；逐項回 `taken`、`ignored` 或 `refused` | SDK 分成三個方法；不回結果，看不到 `refused` 與它的原因 `UNCONFIRMED`、`REMOVAL_NOT_SKIPPABLE` |
| `skipped(works, reason, cause)`、`failed(works, reason)` | `error`：§7.3 的錯誤區塊，`domain`、`reason`、`message`、`retryable` 必填，`skipped` 與 `failed` 都要帶 | SDK 只收 `reason`（`skipped` 另收 `cause`）；`domain`、`message`、`retryable` 由誰填、怎麼填，**規格未定**，是 #413 的事 |
| `Handoff.content()`、`artifact()` | §5.9 的兩個 `/read/v1/` 讀取 | 無 |
| `FakePlatform(wait=..., removal_wait=..., write_within=...)` | 登記值 `wait_s`、`removal_wait_s`、`write_window_s` | 名稱不同；fake 的 `removal_wait` 預設等於 `wait`，`write_within` 預設 60 且沒有 300 的上限 |
| `FakePlatform(retry=...)` | 失敗後的間隔：30 秒 × 2^(k−1)，平台定的，不是登記值 | fake 的起始間隔是參數 |
| `FakePlatform.redo_all()` | Redo：`POST /handoff/v1/redos`（`declare_redo`），`{"number"}` | fake 沒有編號、沒有 `{"applied", "records"}`、沒有 `409` `DECLARATION_STALE` |
| `FakePlatform.restored()` | Reset：`POST /handoff/v1/resets`（`declare_reset`），`{"number"}` | 名稱不同（規格的詞是 Reset，restore 只是它的用途之一）；同上沒有編號 |
| 無 | `GET /handoff/v1/summary`（`get_summary`） | 都沒有 |
| `FakePlatform.publish(uid, resource_id, canonical_revision_id, body, artifacts, first_fill)` | 一次 raise：Canonical Acceptance 或 rebind；`first_fill=True` 對應新加入的 projection 的 `bulk` | 只是測試的驅動 |
| `FakePlatform.delete(uid)` | target 變成「nothing」的 raise：刪除，或 Knowledge Profile 不再指名這個 projection | 只是測試的驅動 |
| `FakePlatform.status(uid, resource_id)`，回傳 `Row` | §5.5 一個 request 的一列 | fake 是每筆紀錄一列，不分 request |
| `Row.state`：`waiting`、`processing`、`done`、`skipped`、`failed`、`removed` | `process` request 的列：`served`、`skipped`、`failed`、`waiting`；`delete` request 的列：`waiting`、`removed` | `processing` 與 `done` 不是規格的狀態；規格裡交付中的文件是 `waiting` 加 `details`，寫入 ack 之後是 `served` |
| `Row.stage`、`Row.progress` | 列的 `details`：`stage` 與 `progress` | 無 |
| `Row.reason` | 列的 `error`（錯誤區塊） | fake 只存一個字串 |
| fake 對不存在的版本丟 `PlatformError(503, "CONTENT_MISSING")` | §5.9：不存在的版本是 `404` `REVISION_NOT_FOUND` | 錯誤碼不同 |

### `FakePlatform` 的行為與規格的差異

`FakePlatform` 是在規格寫成之前照 #325 的裁決做的。下面每一項都是它和規格 §7.4 不一致的地方：左邊是
fake 的行為（`src/kp_sdk/fake_platform.py`），右邊是規格。

| # | `FakePlatform` | 規格 |
|---|---|---|
| 1 | 沒有 `seq`、沒有 generation，用版本比對判斷 ack 與 `confirm` | 以 `seq` 排序：「an acknowledgement is ordered by it, not by the revision」（§7.4 The record，#406 ABA） |
| 2 | 沒有 `confirm` 的 `done` 也算 ack（`_settle` 只比版本） | 「any other is `refused`, `UNCONFIRMED`, and changes nothing」（§7.4 Reports） |
| 3 | 等待時限過了、已經再交給別人的舊交付，`confirm` 回 `discard`（`test_confirm_lets_the_current_offer_write_and_tells_the_others_why_not` 斷言這一點） | 「the earlier holder's token stays valid for a confirmation while the `seq` and the generation are unchanged」（§7.4 Offers）；兩個 token 先後問時，先問的得到 `write`，後問的因為 write window 開著得到 `discard` |
| 4 | 已放行的 token 再問一次，得到 `write` 並**延長** write window | 「answers `write` again while its window is open, with the time left and without extending the window」（§7.4 Confirmations） |
| 5 | 交付還沒 `confirm` 時有新版，紀錄等舊交付結束才再交（`test_done_for_a_superseded_revision_leaves_the_new_one_owed`） | 「a raise of the record's `seq` ends it, its token gets `discard`, and the record is offered again at once」（§7.4 Confirmations） |
| 6 | 「曾經交付過」就算可能持有：交付過但沒放行寫入的文件，刪除時仍欠一個移除（`test_a_document_offered_once_owes_its_removal_even_with_nothing_acknowledged`） | 「A record offered but never let through to write is not held」（§7.4 The record）；這樣的紀錄刪除後不欠移除 |
| 7 | write window 裡收到 `failed`，紀錄在重試間隔後就能再交 | 「a write window opened for it stays open until it ends」，window 開著時「the platform offers it to no one」 |
| 8 | 移除可以 `skipped`，算 ack | 「A removal cannot be skipped: `refused`, `REMOVAL_NOT_SKIPPABLE`」 |
| 9 | `restored()` 把列改成 `waiting` | G1：「so a Reset changes no row」（§7.4 The record） |
| 10 | `restored()` 不結束手上的交付，舊 token 仍然有效，宣告前放行的寫入的回報照樣算 | Reset 結束目前的交付（write window 除外）；舊 generation 的 token 得到 `discard`，回報與 `working` 是 `ignored` |
| 11 | `redo_all()` 跳過已經欠著的紀錄 | Redo：「Each record whose target is a revision gets a new `seq`」；已經欠著日常更新的紀錄遇到 Redo 時以哪個 `kind` 交付，**規格未定**（反方向，先有 Redo 再有日常更新，規格說是 `update`） |
| 12 | 回報與 `working` 不回結果 | 逐項回 `taken`、`ignored` 或 `refused` |
| 13 | 交付中的列是 `processing`，ack 後是 `done` | 交付中是 `waiting`（帶 `details`），寫入 ack 後是 `served`（§5.5） |
| 14 | 起始重試間隔是參數；移除上限 300 秒、寫入上限 3600 秒 | 30 秒起，加倍，寫入最多 1 小時、移除最多 5 分鐘（§7.4 Reports） |

### 現況：今天能跑什麼，什麼在等哪張票

| 項目 | 今天（`dev`） | 等 |
|---|---|---|
| owner 介面 `kp_sdk.handoff` | 有；簽名定在 #407 | 簽名以下的 wire：#413 |
| 記憶體裡的平台 `kp_sdk.fake_platform` | 有；不是契約，差異見上表 | 無 |
| 兩個範例與它們的測試 | 有；CI 對 `FakePlatform` 跑 | 無 |
| 平台的紀錄、`take`、`working`、`confirm`、`report`、宣告、`get_summary`、CronJob `kp-admission declare`、handoff 的 gauge | 沒有 | #412 |
| SDK 對真的 api 的 client，包括 `write_within_s` 與宣告的呼叫 | 沒有 | #413（在 #412 之後） |
| readiness 的 serving 部分與刪除判定改讀紀錄；reference projection 改用 SDK 拿交付 | 沒有；在那之前讀舊協定的 serving facts | #414（在 #412、#413 之後） |
| 移除舊協定：Build、facts、heartbeat、repair view、`writes-lost`、attempt、backfill、Change Feed 的讀取路由與 cursor | 舊協定就是 api 今天回答的 | #415（在 #414 之後） |
| Source 看到的狀態（ADR-0017：`process` request 的列、readiness 的新值、`deleting` 與 `deleted`） | 沒有 | #332、#333、#334 |

依據：規格 §14 的票表（I7 到 I7d、I6 到 I6b）與 §7.4 開頭。
