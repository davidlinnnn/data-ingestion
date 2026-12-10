# 拆分：兩個 release unit 的樹、image 與 kp-sdk 的 wheel

公司一個 repo 出一個 image，所以每次上線從這個 repo 的一個 commit 拆出兩個樹，`kp-admission` 與
`kp-canonicalization`。每個樹發布成 GitHub 上同名的公開產物 repo 的一個 commit，公司的 pipeline 把它拉進
內部的 GitLab，公司的 CI 從那裡建 image。開發只在這個 repo 做；產物 repo 與內部那一份都不在裡面開發
（#208，2026-12-10 的裁決與使用者的回答）。拆分的指令與兩個 Dockerfile 是 #540 做的；chart 的 repo
`knowledge-platform-chart` 是 #541 的。

- 每個檔放哪裡：[`ownership.toml`](ownership.toml)。最長的前綴決定歸屬；沒有歸屬的檔讓拆分失敗。
  新增檔案時在這裡補一行，`tests/test_split.py` 在 CI 上檢查。
- 兩個 Dockerfile 在 `kp-admission/` 與 `kp-canonicalization/` 底下，拆分時放到各自的樹的根目錄。
- 每個樹的 `pyproject.toml` 與 `uv.lock` 由拆分從這個 repo 的那一份產生；兩個 lock 和這個 repo 的
  lock 共有的套件版本相同，不同時拆分失敗。
- 每個樹的根目錄有 `SOURCE.md`，記來源的 commit。

## 每次上線

在開發機上：

1. **拆分。** 對要上線的 commit 跑，輸出到一個還不存在的目錄。`uv lock` 要連得到 PyPI 與 PyTorch 的
   套件來源，或已有它們的快取。

   ```sh
   scripts/split <commit> <out>
   ```

2. **在兩個樹的複本裡各自驗一次。** 驗證會留下 `.venv`、`.git` 與快取，所以在複本裡做，`<out>`
   保持原樣給第 3 步。測試與 `scripts/check-sdk-wheel` 讀 `git ls-files`，所以複本先成為 git repo。
   worker 的測試讀 `~/models/docling` 的權重。

   ```sh
   cp -R <out> <verify>
   cd <verify>/kp-admission
   git init -q -b main && git add -A && git commit -qm verify
   uv sync --frozen && scripts/check --all
   cd <verify>/kp-canonicalization
   git init -q -b main && git add -A && git commit -qm verify
   uv sync --frozen && scripts/heavy-lock split-tests -- scripts/check --all
   ```

3. **發布到產物 repo。** 新的樹為準，刪掉它沒有的檔，但留下公司的 CI 設定檔（如果它放在產物 repo 裡；
   檔名照公司的，下面以 `.gitlab-ci.yml` 為例）。`--delete` 不刪被 exclude 的檔。

   ```sh
   git clone <產物 repo，例如 kp-admission> <clone>
   rsync -a --delete --exclude=/.git --exclude=/.gitlab-ci.yml <out>/kp-admission/ <clone>/
   cd <clone> && git add -A && git commit -m "kp-admission from <commit>" && git push
   ```

   `kp-canonicalization` 一樣。第一次發布時產物 repo 是空的，同一組指令也適用。

4. **在公司：** 各跑一次 pipeline 把產物 repo 拉進內部的 GitLab，公司的 CI 建 image 與 wheel，tag 照
   公司的 `<release unit>:<timestamp>`。CI 要做的事就是下面兩節。

## 建 image

在各自的樹的根目錄。Dockerfile 只用一般的 `docker build` 寫法（沒有 cache mount 或額外的 build
context），換建置工具也能用。

```sh
docker build --platform linux/amd64 -t kp-admission:<timestamp> .

DOCLING_ARTIFACTS_PATH=models scripts/fetch-models   # 或把已驗過的權重目錄放到 models/
docker build --platform linux/amd64 -t kp-canonicalization:<timestamp> .
```

- worker 的 image 從樹的根目錄的 `models/` 取權重，只放 `src/kp_canonicalization/model-manifest.json`
  列的檔（三組 11 個檔，約 397 MB），每個照 sha256 驗過，缺檔或不符就建置失敗。`models/` 不進 git。
- 來源可以在建置時換掉，預設是公開的：`--build-arg PYTHON_IMAGE=...`（Debian 上的 Python 3.12）、
  `UV_IMAGE=...`、`PYPI_URL=...`（PyPI 的鏡像），worker 另有 `TORCH_URL=...`（PyTorch CPU 版的鏡像）。
  套件照 lock 的版本與 sha256 裝，換了來源也裝不出別的檔。
- 兩個 image 都以 uid 10001 執行；chart 給每個容器的啟動指令。

## 建 kp-sdk 的 wheel

在 kp-admission 的樹裡：

```sh
uv build --wheel sdk -o dist     # 產物 dist/kp_sdk-<version>-py3-none-any.whl
scripts/check-sdk-wheel 3.12     # 讀 git ls-files：在 git repo 裡跑
```

## 現場改了程式或文件時

當天帶回這個 repo（開 PR 到 `dev`），否則下一次拆分會蓋掉它。公司的 CI 設定檔與部署 repo 裡真正的值
只留在公司，不帶回。

## 只有在現場才能確認的

| 項目 | 影響 | 開發機上的預設 |
|---|---|---|
| base image 的來源：Debian 上的 Python 3.12，與 uv 的 image | `PYTHON_IMAGE`、`UV_IMAGE` | Docker Hub 的 `python:3.12-slim-bookworm`、`ghcr.io/astral-sh/uv:0.11.14` |
| Python 套件的來源：PyPI 與 PyTorch CPU 版的鏡像 | `PYPI_URL`、`TORCH_URL` | `pypi.org`、`download.pytorch.org/whl/cpu` |
| Debian 套件的來源 | worker 的 image 用 apt 裝 `libgl1`、`libglib2.0-0`、`libxcb1`；連不到 Debian 的來源時，base image 要先帶著它們或設好鏡像 | `deb.debian.org` |
| 模型權重怎麼到 `models/` | Hugging Face 的審核（OCR 那組在 ModelScope，審核涵蓋不到）；或權重切塊放在產物 repo，建置前接回（#208 的建議，使用者還沒有同意） | `scripts/fetch-models` |
| 節點的 CPU 架構 | `--platform`；公司機器是 Ubuntu VM（使用者 2026-12-10），多半是 `linux/amd64`，用 `uname -m` 或 `kubectl get nodes -o wide` 確認 | 兩種都建過（#540） |
| 公司 CI 的建置工具 | Dockerfile 用一般寫法，應該都能建；`--platform` 是 docker 的參數，其他工具有各自的寫法 | Docker 29 與 BuildKit |
| 一個 repo 能不能出 image 再加 wheel | 不行的話，wheel 在開發機建好手動交給 owner 團隊（#208） | |
| 公司的 CI 設定檔放在哪一份、叫什麼 | 第 3 步 exclude 的路徑；pipeline 再拉一次會不會蓋掉內部那一份（#208） | `.gitlab-ci.yml` |
