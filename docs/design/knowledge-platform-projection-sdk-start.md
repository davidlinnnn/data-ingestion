# Projection SDK 上手（方向）

> **類型：Notes。** 這是方向，不是契約。wire 已寫進[規格 §7.4](knowledge-platform-admission-spec.md#74-projection-reports)（#408），平台這一側還沒實作；owner 看到的介面（`kp_sdk.handoff`）定在 #407，wire 定案時只改 SDK 的內部。生效中的裁決在 #325、#406、#408 的留言與 ADR-0018，優先於本頁。

你寫一個 Temporal worker：一個 activity 向平台拿文件，其他 activity 處理、寫入並回報。SDK 是一個 Python 函式庫，在你自己的 activity 裡呼叫，沒有要另外部署的程序（E2）。

## 你寫的

| 呼叫 | 用途 |
|---|---|
| `take(limit)` | 拿現在欠著的文件，最多 `limit` 份；移除先、日常更新次、大量工作最後（C5）。每份是一個 `Work`：`uid`、`resource_id`、`kind`、要寫的 `canonical_revision_id`（移除時是 `None`）。`kind` 是 `removal`、`update`、`redo`（宣告的全部重做）或 `bulk`（宣告 ack 作廢後的全部重交、新 projection 的補齊） |
| `content()`、`artifact()` | 讀那一版的 Canonical content，和 `ProjectionClient` 的同名呼叫一樣 |
| `confirm(works)` | 寫入儲存之前問平台，移除也一樣。逐份回 `write`（現在寫）、`discard`（這次交付過期或被取代，丟掉，不回報）、`done`（已經做完，不回報） |
| `done(works)` | 寫好了（發布出去的內容已經反映它），或移除完成。這就是 ack（B4） |
| `skipped(works, reason, cause)` | 刻意不寫；也是 ack |
| `failed(works, reason)` | 失敗；平台之後再交，間隔一次比一次長（B6） |
| `working(works, stage, progress)` | 還在做；平台多等一個等待時限（B5），Source 看得到 `stage` 與 `progress`，所以不要放別份文件的資訊；`failed` 的原因也一樣。`confirm` 回 `write` 之後的寫入時間不能延長 |

團隊對自己的 projection 有兩個宣告，不放在處理程式裡（F8）：

- **全部重做**（C6）：ack 仍然為真，該有的文件以 `redo` 再做一次；**不會**把移除再交一次。用在相容的改動就地重做、填一份新的資料。
- **ack 作廢、全部重交**（B3′）：每一筆 ack 都作廢，每一份文件再交一次，**包含移除**；儲存已經正確的只補 ack。用途有兩個：儲存從備份還原（期間關閉查詢端）；程式錯誤造成 ack 不實，例如已刪除的文件被寫回去、保留的舊資料沒清，修好程式之後宣告。這類錯誤的補救是這個宣告，不是全部重做。

宣告的形式（F7a）：呼叫平台的 API，帶一個團隊自己往上加的編號；全部重做之前可以先預覽會影響幾份。端點是規格 §7.4 的 `POST /handoff/v1/resets`、`POST /handoff/v1/redos` 與 `GET /handoff/v1/summary`（還原改名為 Reset，見 CONTEXT.md）；SDK 的呼叫由 {#HANDOFF_SDK} 加入，本介面還沒有。

回報與 `confirm` 都把拿到的 `Work` 原樣交回。一次可以帶多份，逐份得到結果：以 Resource 為單位的 owner 在一次生成結束時一起確認、一起回報（D1、D1′）。處理的單位、平行度、湊批的大小與時機都由你的 workflow 決定，換掉它們不用改 SDK。

## 平台做的

- 沒回報的文件，等待時限過後再交一次（B4、B5）。等待時限由 projection 登記，移除與寫入各一個值，移除的較短（F6）；數值都是暫定的。你不保存讀取位置（F3）。
- 多個 worker 可以同時拉，同一份文件同一時間只交給其中一個（E3）。例外是移除：它不等還在你手上、還沒確認的更新（D3），那份更新之後的 `confirm` 會回 `discard`。
- 只交這個 projection 該有的文件；Source 不再要它時交付移除（E5）。新加入的 projection 補齊多少，平台從 ack 得知（E4）。

## 你的義務

1. **每次寫入儲存之前先 `confirm`**，只有 `write` 的才寫（F1）。得到 `write` 之後要在登記的時間內寫完，否則放棄：資料庫交易的逾時設得比它短。時間的數值還是暫定的。
2. **重複交付時略過。** 同一版再交給你、而且 `kind` 不是 `redo` 時，讀一次自己的儲存就回報 `done`。
3. **移除要清掉手上每一份資料**，包括你為了切換或退回保留的那幾份（C0）。
4. **等待時限要涵蓋湊批的時間**，加上生成的時間；涵蓋不了就定期回報 `working`（D3、B5）。
5. **只 ack 真的做進去的。** 一次生成裡失敗的那篇回報 `failed`，頁上保留它的舊內容（D2）；`confirm` 沒放行的新內容不能進入儲存。
6. **已刪除的文件不能被晚到的發布寫回去**（F2）。頁可能沿用其他文件的舊內容，平台不知道頁，不收也不檢查頁上有哪些文件；做法由你決定。範例的做法：同一個 Resource 的變更一次只跑一個，移除排在正在跑的那次生成之後，生成用的是開始時的內容。

## 一份文件一筆

[`examples/per_document.py`](../../examples/per_document.py)：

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

## 以 Resource 為單位、湊批後生成多頁

[`examples/per_resource.py`](../../examples/per_resource.py)：workflow 把同一個 Resource 的文件留著，滿 `Batching.size` 份或第一份等滿 `Batching.window` 秒就生成。移除不等湊批，也把排隊中的同一份拿掉，但排在那個 Resource 正在跑的生成之後。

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

## 測試

`kp_sdk.fake_platform.FakePlatform` 是記憶體裡的平台，照上面的規則運作：`publish()`、`delete()` 扮演 Source，`redo_all()`、`restored()` 扮演宣告，`status()` 是 Source 看到的列，時間由你傳入的 `now` 控制。它不是契約；真的 `api` 完成後，同一組測試要能對著它跑。範例在 CI 裡對它跑：[`tests/test_handoff_examples.py`](../../tests/test_handoff_examples.py)。

```python
def platform(clock: Clock) -> FakePlatform:
    return FakePlatform(wait=WAIT, retry=RETRY, now=clock)
```
