# Projection SDK 上手（方向）

> **類型：Notes。** 這是方向，不是契約。wire（#406、#408）與平台這一側都還沒完成；owner 看到的介面（`kp_sdk.handoff`）定在 #407，wire 定案時只改 SDK 的內部。生效中的裁決在 #325 的留言，優先於本頁。

你寫一個 Temporal worker：一個 activity 向平台拿文件，其他 activity 處理並回報。SDK 是一個 Python 函式庫，在你自己的 activity 裡呼叫，沒有要另外部署的程序（E2）。

## 你寫的

| 呼叫 | 用途 |
|---|---|
| `take(limit)` | 拿現在欠著的文件，最多 `limit` 份；移除先、日常更新次、大量工作最後（C5）。每份是一個 `Work`：`uid`、`resource_id`、`kind`（`removal`、`update`、`bulk`）、要寫的 `canonical_revision_id`（移除時是 `None`） |
| `content()`、`artifact()` | 讀那一版的 Canonical content，和 `ProjectionClient` 的同名呼叫一樣 |
| `done(works)` | 寫好了（發布出去的內容已經反映它），或移除完成。這就是 ack（B4） |
| `skipped(works, reason, cause)` | 刻意不寫；也是 ack |
| `failed(works, reason)` | 失敗；平台之後再交，間隔一次比一次長（B6） |
| `working(works, stage, progress)` | 還在做；平台多等一個等待時限（B5），Source 看得到 `stage` 與 `progress` |
| `redo_all()`、`restored()` | 宣告「全部重做一次」（C6）與「儲存從備份還原」（B3′）。從發布步驟呼叫，或用命令列 `kp-projection redo-all`、`kp-projection restored`；不放在處理程式裡 |

回報時把拿到的 `Work` 原樣交回。一次回報可以帶多份：以 Resource 為單位的 owner 在一次生成結束時一起回報（D1、D1′）。處理的單位、平行度、湊批的大小與時機都由你的 workflow 決定，換掉它們不用改 SDK。

## 平台做的

- 沒回報的文件，等待時限過後再交一次（B4、B5）。你不保存讀取位置。
- 同一份文件同一時間只在一個 worker 手上；多個 worker 可以同時拉（E3）。例外是移除：它不等還在你手上的更新（D3），所以會同時交出去（見義務 3）。
- 只交這個 projection 該有的文件；Source 不再要它時交付移除（E5）。新加入的 projection 補齊多少，平台從 ack 得知（E4）。

## 你的義務

1. **重複交付時略過。** 同一版再交給你時，讀一次自己的儲存就回報 `done`。比的是 `canonical_revision_id` 加上你自己的程式版本：改了處理方式就換版本、部署，再宣告 `redo_all`，否則重做會被略過。
2. **移除要清掉手上每一份資料**，包括你為了切換或退回保留的那幾份（C0）。
3. **已刪除的文件不能被晚到的寫入寫回去。** 移除不等你的湊批（D3），所以一批裡的文件可能先被移除；寫入時檢查它在交給你之後有沒有被移除，被移除的不寫也不回報。兩個時間用同一個時鐘（你資料庫的），交付的時間在拉取之前讀，檢查與寫入在同一個操作裡。
4. **等待時限要涵蓋湊批的時間**，加上生成的時間；涵蓋不了就定期回報 `working`（D3、B5）。
5. **只 ack 真的做進去的。** 一次生成裡失敗的那篇回報 `failed`，頁上保留它的舊內容（D2）；已刪除的文件不能留在頁上。

## 一份文件一筆

[`examples/per_document.py`](../../examples/per_document.py)：

```python
    @activity.defn
    async def write(self, work: Work, taken_at: float) -> None:
        assert work.canonical_revision_id is not None
        held = self.index.get(work.uid)
        mine = (work.resource_id, work.canonical_revision_id, self.pipeline)
        if held and (held.resource_id, held.canonical_revision_id, held.pipeline) == mine:
            await self.handoff.done([work])  # handed over again: one read, no costly work (A2)
            return
        served = await self.handoff.content(work.uid, work.canonical_revision_id)
        vector = await asyncio.to_thread(embed, served.body.decode())  # off the event loop
        entry = Entry(work.resource_id, work.canonical_revision_id, self.pipeline, vector)
        if self.index.put(work.uid, entry, taken_at):
            await self.handoff.done([work])
```

## 以 Resource 為單位、湊批後生成多頁

[`examples/per_resource.py`](../../examples/per_resource.py)：workflow 把同一個 Resource 的文件留著，滿 `Batching.size` 份或第一份等滿 `Batching.window` 秒就生成；移除立刻做。

```python
        written = self.wiki.publish(resource_id, new)
        # Only what the published pages reflect is acknowledged (D1′).
        await self.handoff.done([w for w in works if w.uid in written])
        await self.handoff.failed(unreadable, "UNREADABLE")
```

## 測試

`kp_sdk.fake_platform.FakePlatform` 是記憶體裡的平台，照上面的規則運作：`publish()`、`delete()` 扮演 Source，`status()` 是 Source 看到的列，時間由你傳入的 `now` 控制。它不是契約；真的 `api` 完成後，同一組測試要能對著它跑。範例在 CI 裡對它跑：[`tests/test_handoff_examples.py`](../../tests/test_handoff_examples.py)。

```python
def platform(clock: Clock) -> FakePlatform:
    return FakePlatform(wait=WAIT, retry=RETRY, now=clock)
```
