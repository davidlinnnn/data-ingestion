# Knowledge Platform projection owner 指南（已撤回）

**狀態：2026-12-06 撤回，不要照舊版做新的 projection。類型：Notes。** 本文原本是讀取端（projection）與平台之間 handoff 的契約，以及 consumer SDK 的說明（[#301](https://github.com/davidlinnnn/data-ingestion/issues/301)、[#296](https://github.com/davidlinnnn/data-ingestion/issues/296)）。那套 handoff 已經重新裁決（[ADR-0018](../adr/0018-platform-holds-handoff-state-thin-projection-side.md)，2026-12-05 與 12-06）：handoff 的狀態改由平台保存，沒確認的文件由平台再交，projection 這一側變薄。舊版描述的機制大多被取代：讀 Change Feed 與 cursor、`fact_version`、heartbeat、repair view、Build 的切換與保留、backfill 回報、遺失寫入後的恢復順序。全文留在原處會讓新的 owner 照著做，所以撤下，只留這一頁。

## 現在讀什麼

| 你要做的 | 讀 |
|---|---|
| 開始寫一個 projection：owner 的介面、義務、兩個範例、在記憶體裡運作的平台 | [Projection SDK 上手說明](knowledge-platform-projection-sdk-start.md) |
| handoff 的裁決、理由與還沒定的項目 | [ADR-0018](../adr/0018-platform-holds-handoff-state-thin-projection-side.md) |
| 讀一個版本的 Canonical 內容與產物 | [admission 規格](knowledge-platform-admission-spec.md) §5.9；內容的格式與讀取端要守的規則在 [Canonical content 規格](knowledge-platform-canonical-content-spec.md)。§5.9 的錯誤表裡「Reader」那一欄（讀不到時回去讀文件狀態、等下一個事件）寫的是舊協定；新協定下讀不到時怎麼做還沒寫進規格（#408），上手說明的範例回報 `failed`，那是範例的做法 |
| 判斷使用者能讀哪些 Resource | [授權指南](knowledge-platform-authorization-guide.md) |
| Source 看到的狀態（你的回報怎麼變成 Source 看到的一列） | [ADR-0017](../adr/0017-source-visible-status-states-confirmed-facts.md) |

## 還沒有的

- **真的平台端點。** 新協定已設計並模擬（[#406](https://github.com/davidlinnnn/data-ingestion/issues/406)），還沒寫進規格，也還沒實作（[#408](https://github.com/davidlinnnn/data-ingestion/issues/408) 與它開出的實作票）。在那之前，對著上手說明裡的介面與記憶體裡的平台開發與測試。
- **新的 owner 指南。** 會照新的規格重新寫一份，由 #408 開出的票承接。
- **新協定下 projection 要登記什麼**（例如等待時限）還沒寫進規格（#408）。讀取用的身分照[授權指南](knowledge-platform-authorization-guide.md) §6.2 與規格 §7.4 的 Identity 登記，這一點沒有裁決改變它。
- **Source 看到的狀態**（ADR-0017）也還沒實作（[#332](https://github.com/davidlinnnn/data-ingestion/issues/332) 到 [#334](https://github.com/davidlinnnn/data-ingestion/issues/334)）。

## SDK 在哪裡、哪些呼叫還在用

- SDK 是這個 repo 的 `src/kp_sdk/`，從 `dev` 取用；還沒有套件，也沒有版本號。新的介面是 `kp_sdk.handoff`，記憶體裡的平台是 `kp_sdk.fake_platform`，範例在 `examples/`。
- `kp_sdk.projection.ProjectionClient` 裡仍然在用的呼叫：`content()`、`artifact()`（`Handoff` 的同名呼叫與它們相同）與查詢端的 `readable()`。其餘的呼叫（feed、cursor、登記、事實、heartbeat、repair view、Build、backfill）與範例 `kp_sdk.minimal_projection` 屬於舊協定，不要用來做新的 projection。

## 舊的全文

[2026-12-06 撤回前的最後一版](https://github.com/davidlinnnn/data-ingestion/blob/15cbfb73df25484e26f1f03273a03db898c6726e/docs/design/knowledge-platform-projection-owner-guide.md)。它描述的是目前程式實作的協定：`kp_sdk.projection.ProjectionClient`、範例 `kp_sdk.minimal_projection`、reference projection 與 admission 規格 §7.4。只供維護這些程式到它們被取代為止的人查閱。feed、cursor、文件狀態與 Source 列舉這幾個 `/read/v1/` 讀取，規格沒有條文，那一版的 §7.1 是它們唯一寫下來的契約。
