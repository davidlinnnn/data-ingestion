# Knowledge Platform projection owner 指南（已撤回）

**狀態：2026-12-06 撤回，不要照舊版做新的 projection。** 本文原本是讀取端（projection）與平台之間 handoff 的契約，以及 consumer SDK 的說明（[#301](https://github.com/davidlinnnn/data-ingestion/issues/301)、[#296](https://github.com/davidlinnnn/data-ingestion/issues/296)）。那套 handoff 已經重新裁決（[ADR-0018](../adr/0018-platform-holds-handoff-state-thin-projection-side.md)，2026-12-05 與 12-06）：handoff 的狀態改由平台保存，沒確認的文件由平台再交，projection 這一側變薄。舊版描述的機制大多被取代：讀 Change Feed 與 cursor、`fact_version`、heartbeat、repair view、Build 的切換與保留、backfill 回報、遺失寫入後的恢復順序。全文留在原處會讓新的 owner 照著做，所以撤下，只留這一頁。

## 現在讀什麼

| 你要做的 | 讀 |
|---|---|
| 開始寫一個 projection：owner 的介面、義務、兩個範例、在記憶體裡運作的平台 | [Projection SDK 上手說明](knowledge-platform-projection-sdk-start.md) |
| handoff 的裁決、理由與還沒定的項目 | [ADR-0018](../adr/0018-platform-holds-handoff-state-thin-projection-side.md) |
| 讀一個版本的 Canonical 內容與產物 | [admission 規格](knowledge-platform-admission-spec.md) §5.9；內容的格式在 [Canonical content 規格](knowledge-platform-canonical-content-spec.md) |
| 判斷使用者能讀哪些 Resource | [授權指南](knowledge-platform-authorization-guide.md) |
| Source 看到的狀態（你的回報怎麼變成 Source 看到的一列） | [ADR-0017](../adr/0017-source-visible-status-states-confirmed-facts.md) |

## 還沒有的

- **真的平台端點。** 新協定已設計並模擬（[#406](https://github.com/davidlinnnn/data-ingestion/issues/406)），還沒寫進規格，也還沒實作（[#408](https://github.com/davidlinnnn/data-ingestion/issues/408) 與它開出的實作票）。在那之前，對著上手說明裡的介面與記憶體裡的平台開發與測試。
- **新的 owner 指南。** 會照新的規格重新寫一份，由 #408 開出的票承接。連線、憑證與上線前的登記會隨新協定改變，寫在新的指南裡。

## 舊的全文

[2026-12-06 撤回前的最後一版](https://github.com/davidlinnnn/data-ingestion/blob/15cbfb73df25484e26f1f03273a03db898c6726e/docs/design/knowledge-platform-projection-owner-guide.md)。它描述的是目前程式實作的協定：`kp_sdk.projection.ProjectionClient`、reference projection 與 admission 規格 §7.4。只供維護這些程式到它們被取代為止的人查閱。
