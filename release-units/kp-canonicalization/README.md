# kp-canonicalization

Knowledge Platform 的 canonical processing：每個 Processing Profile 版本（`paper-pdf@1`、`markdown@1`）的 processing
worker 與 promoter，image 帶著 profile 檔與模型權重，執行時不下載任何東西。這個 repo 是發布出來的產物，不在這裡開發；
來源的 commit 記在 `SOURCE.md`。現場改了程式或文件，當天帶回來源的 repo，否則下一次發布會蓋掉它。

**入口在 `kp-admission` repo 的 `README.md`**：三個 repo 的關係、先讀什麼與順序、部署後怎麼測（物件儲存的探測程式與
契約測試也在那裡）、現場清單。部署步驟在 `kp-admission` 的 `docs/design/knowledge-platform-file-upload.md` 第 6.9 節；
chart 在 `knowledge-platform-chart`；端到端流程在 `kp-admission` 的 `docs/validation/510/README.md`。

## 建置、檢查與測試

CI 在 repo 的根目錄做（`uv` 照 `uv.lock` 建 `.venv`，`scripts/check` 用 `.venv/bin` 裡的工具）：

```sh
uv sync --frozen
scripts/check                                             # ruff check、ruff format --check、pyright
docker build --platform linux/amd64 -t kp-canonicalization:<timestamp> .
```

- 權重在 `weights/`：manifest（`src/kp_canonicalization/model-manifest.json`）列的每個檔，超過 45 MiB 的切成
  `<name>.part00`、`.part01`…；來源、revision 與授權在 `weights/README.md`。建置時接回並照 sha256 驗過，缺檔或不符就失敗。
  公司放行從 Hugging Face 下載某一組之後，那一組可以不放在 `weights/`，由 CI 在建置前照 manifest 的路徑下載進去
  （`weights/README.md`）；Dockerfile 不用改。
- 建置參數（預設都是公開的來源）：`--build-arg PYTHON_IMAGE=...`（Debian 上的 Python 3.12，要有 apt）、`UV_IMAGE=...`、
  `PYPI_URL=...`（PyPI 的鏡像）、`TORCH_URL=...`（PyTorch CPU 版的鏡像）。最後一層用 apt 裝 `libgl1`、`libglib2.0-0`、
  `libxcb1`，沒有換 apt 來源的參數（現場清單）。image 以 uid 10001 執行，`DOCLING_ARTIFACTS_PATH=/models`、`HF_HUB_OFFLINE=1`。
- 測試：`scripts/check --all` 起 S3 stand-in（`tests/s3/compose.yaml`）、設好 `KP_S3_*`，跑全部的 pytest；要 Docker 與
  PATH 上的 `temporal` CLI（`network` 標記的測試用它的 dev server）。docling 的測試讀 `$DOCLING_ARTIFACTS_PATH`
  （預設 `~/models/docling`）的權重，沒有就失敗，不會跳過。從這個 repo 的 `weights/` 接回去（照 manifest 驗過）：

  ```sh
  .venv/bin/python assemble-weights.py weights ~/models/docling
  ```

  `scripts/fetch-models` 是從 Hugging Face 與 ModelScope 下載同樣的檔，要連得到它們。`scripts/heavy-lock <name> -- <指令>`
  讓同一台機器一次只跑一個重的工作（docling），可以不用。
- `scripts/test-shard N [pytest 參數]`：把測試分成 8 份，跑第 N 份，照 repo 裡的 `.test_durations` 分；不用別的檔。

## 指令

image 的 `PATH` 上是 `kp-canonicalization`；chart 給每個容器啟動指令（chart repo 的
`deploy/knowledge-platform/templates/workers.yaml`）。每個子指令的參數與環境變數寫在 `src/kp_canonicalization/cli.py` 的開頭。

| 指令 | chart 怎麼跑 |
|---|---|
| `kp-canonicalization worker --queue <orchestration\|inference\|vlm\|summary\|d3>` | 每個 profile 版本、每個 build、每條 queue 一個 Deployment；`TEMPORAL_DEPLOYMENT_NAME`（例如 `paper-pdf-1`）決定載入哪個 profile |
| `kp-canonicalization promote <profiles.yaml>` | promoter 的 CronJob，每分鐘 |
| `kp-canonicalization profile [PATH]` | 不在 chart 裡：印出 profile 的每個 method、module digest 與 component |
| `kp-canonicalization start-request START.json [--wait]` | 不在 chart 裡：照 dispatcher 的做法啟動一個 workflow |

worker 的設定（Temporal、物件儲存、回報用的 token、模型端點、`KP_CANONICALIZATION_SETTINGS`）由 chart 從 values 產生，
見指南第 6.9 節「平台的設定」的 worker 那一項與 `src/kp_canonicalization/profiles/README.md` 的 Settings。

## 模型端點要提供什麼

每種服務只有它那一種 worker 連。chart 從 `inference.<queue>.baseUrl` 給 `KP_<QUEUE>_BASE_URL`；它的 Secret 裡選填的
`api-key` 變成 `Authorization: Bearer <key>`，選填的 `headers`（JSON 物件）每一項加到每個請求上，同名的 header 以它為準。

| 服務 | 請求 | `model` |
|---|---|---|
| VLM（`vlm` worker：圖片解讀、公式、程式碼） | `POST {baseUrl}/chat/completions`，OpenAI 的 chat completions 格式；回答要有 `choices[0].message` | profile 的 component 第一個 `/` 之後的部分：`company-vlm/Qwen3.8-27B` 送 `Qwen3.8-27B` |
| 摘要（`summary` worker：`document-summary@3`） | 同上 | 同上 |
| d3（`d3` worker：`d3-check@1`，只有 `paper-pdf@1`） | `POST {baseUrl}/v1/systemone`（`baseUrl` 是服務的根，程式加上 `/v1/systemone`）；回答要是有 `answers` 物件的 JSON | 請求本身帶 `vllm-sr/d3-mini` |

VLM 與摘要的 `baseUrl` 是 `/chat/completions` 前面的那一段（例如結尾是 `/v1`）。不會跟著 redirect；`429`、`5xx`、
連不上與逾時算服務不可用，其他非 2xx 算被拒。`markdown@1` 沒有 `d3` 這條 queue。

## `paper-pdf@1` 的狀態

`src/kp_canonicalization/profiles/README.md` 開頭的 **Not in force yet** 記錄：`paper-pdf@1` 由一個讓
`scripts/check-method-versions` 把這個目錄的每個檔都算成已發布的 pull request 發布；在那之前 CI 的規則 1 與 2 不約束任何檔，
也沒有 tag 或 release branch。第一次驗證因三個輸出缺陷擋下發布，三個都修好後重跑通過，記為「`paper-pdf@1` is releasable」。

部署上：這個 image 帶著 `src/kp_canonicalization/profiles/paper-pdf@1.yaml` 與 `markdown@1.yaml`，worker 載入 image 裡的這一份；
chart 的範例值採用 `paper-pdf@1` 與 `markdown@1`。兩個檔的 VLM 與摘要 component 都是 `company-vlm/Qwen3.8-27B`。
