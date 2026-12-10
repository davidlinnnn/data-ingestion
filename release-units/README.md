# 拆分與發布：三個產物 repo、兩個 image 與 kp-sdk 的 wheel

公司一個 repo 出一個 image，而且連不到 GitHub。所以每次上線從這個 repo 的一個 commit 拆出三個樹，
各自發布成 GitHub 上同名的公開產物 repo 的一個 commit：`kp-admission`、`kp-canonicalization`（兩個
release unit）與 `knowledge-platform-chart`（#541 的 chart）。公司的 pipeline 把三個 repo 拉進內部的
GitLab，公司的 CI 從那裡建 image。開發只在這個 repo 做；產物 repo 與公司內部那幾份都不在裡面開發
（#208，2026-12-10 的裁決與使用者的回答）。拆分、發布的指令與兩個 Dockerfile 是 #540 做的。

- 每個檔放哪裡：[`ownership.toml`](ownership.toml)。最長的前綴決定歸屬；沒有歸屬的檔讓拆分失敗。
  新增檔案時在這裡補一行，`tests/test_split.py` 在 CI 上檢查。
- `release-units/<樹>/` 底下的檔放到那個樹的根目錄（兩個 Dockerfile）。
- 兩個 release unit 的 `pyproject.toml` 與 `uv.lock` 由拆分從這個 repo 的那一份產生；和這個 repo 的
  lock 共有的套件版本相同，不同時拆分失敗。
- 每個樹的根目錄有 `SOURCE.md`，記來源的 commit。
- 樹裡不會有公司 CI 設定檔那個路徑的檔（預設 `.gitlab-ci.yml`，`--ci-file` 可換），有的話拆分失敗；
  發布時產物 repo 裡已有的那個檔保留不動。這是唯一留在公司那一側的檔。

## 每次上線

在開發機上：

1. **拆分**，對要上線的 commit，給權重目錄（`scripts/fetch-models` 下載到的，預設
   `~/models/docling`），輸出到一個還不存在的目錄。`uv lock` 要連得到 PyPI 與 PyTorch 的套件來源，
   或已有它們的快取。

   ```sh
   scripts/split --weights ~/models/docling <commit> <out>
   ```

   `kp-canonicalization` 的樹多一個 `weights/`：manifest 列的 11 個檔（約 397 MB），照 sha256 驗過，
   超過 45 MiB 的切成依序的分塊，加一個逐組寫來源、revision 與授權的 `weights/README.md`。

   Hugging Face 的放行以模型為單位（使用者 2026-12-10）。某一組放行之後，拆分時用
   `--leave-out <component>` 把它留在外面（例如 `--leave-out layout-heron@8f39ad3c
   --leave-out tableformer-accurate@v1`），公司的 CI 在建 image 之前把那一組照 manifest 的路徑下載到
   `weights/`；Dockerfile 不用改，缺的檔讓建置失敗並指出是哪一個。下載那一組的指令屬於公司那一側（#208），
   `scripts/fetch-models` 不分組。OCR 那一組在 ModelScope，留在 repo 裡。

2. **在樹的複本裡驗一次。** 驗證會留下 `.venv`、`.git` 與快取，所以在複本裡做，`<out>` 保持原樣給
   發布用。測試與 `scripts/check-sdk-wheel` 讀 `git ls-files`，所以複本先成為 git repo；worker 的
   測試讀 `~/models/docling` 的權重。

   ```sh
   cp -R <out> <verify>
   cd <verify>/kp-admission
   git init -q -b main && git add -A && git commit -qm verify
   uv sync --frozen && scripts/check --all
   cd <verify>/kp-canonicalization
   git init -q -b main && git add -A && git commit -qm verify
   uv sync --frozen && scripts/heavy-lock split-tests -- scripts/check --all
   docker build --platform linux/amd64 -t kp-canonicalization:verify .   # 權重從 weights/ 接回
   ```

3. **發布，分兩步。** 第一步只準備：每個 repo 的 commit 放在 `<out>/.publish/`，印出變動，什麼都不推。
   推到 GitHub 是對外的動作，使用者看過、同意了才做第二步。第二步只推準備好的那幾個 commit，就是
   使用者看過的那幾個；推之前先確認每個產物 repo 的 `master` 從準備之後都沒有動過，有一個動了就
   一個都不推，回到第一步重新準備。

   ```sh
   scripts/publish <out> https://github.com/davidlinnnn/            # 準備，印出每個 commit 的變動
   scripts/publish --push <out> https://github.com/davidlinnnn/     # 推準備好的 commit 到 master
   ```

   每個 repo 多一個 commit，訊息記著來源的 commit；內容以新的樹為準，樹裡沒有的檔會被刪掉，公司的
   CI 設定檔除外。權重沒變的話，同樣的內容 git 只存一份，repo 不會變大。只發布其中幾個時在網址後面
   寫樹的名稱（chart 在 #541 合併之前是空的，可以先不發布：`... kp-admission kp-canonicalization`）。
   產物 repo 要是空的，或有 `master`；只有別的分支時拒絕發布。

4. **在公司：** 使用者各跑一次 pipeline，把三個產物 repo 拉進內部的 GitLab；公司的 CI 建 image 與
   wheel，tag 照公司的 `<release unit>:<timestamp>`。CI 要做的事就是下面兩節。

## 建 image

在各自的樹的根目錄。Dockerfile 只用一般的 `docker build` 寫法（沒有 cache mount、heredoc 或額外的
build context），換建置工具也能用。

```sh
docker build --platform linux/amd64 -t kp-admission:<timestamp> .
docker build --platform linux/amd64 -t kp-canonicalization:<timestamp> .
```

- worker 的 image 從 `weights/` 接回每個權重檔，照 manifest 的 sha256 驗過，缺檔或不符就建置失敗。
- 來源可以在建置時換掉，預設是公開的：`--build-arg PYTHON_IMAGE=...`（Debian 上的 Python 3.12）、
  `UV_IMAGE=...`、`PYPI_URL=...`（PyPI 的鏡像），worker 另有 `TORCH_URL=...`（PyTorch CPU 版的鏡像）。
  lock 裡的套件照它的版本與 sha256 裝，換了來源也裝不出別的檔。例外：把專案本身裝進去時要的建置
  工具 hatchling，從 `PYPI_URL` 取最新版，沒有固定。
- 兩個 image 都以 uid 10001 執行；chart 給每個容器的啟動指令。

## 建 kp-sdk 的 wheel

在 kp-admission 的樹裡（要是 git repo）：

```sh
uv build --wheel sdk -o dist     # dist/kp_sdk-<version>-py3-none-any.whl
scripts/check-sdk-wheel 3.12
```

## 現場改了程式或文件時

當天帶回這個 repo（開 PR 到 `dev`），否則下一次發布會蓋掉它。不會被蓋掉的只有公司的 CI 設定檔；
公司環境的設定值只在公司，不帶回。

## 只有在現場才能確認的

| 項目 | 影響 | 開發機上的預設 |
|---|---|---|
| base image 的來源：Debian 上的 Python 3.12，與 uv 的 image | `PYTHON_IMAGE`、`UV_IMAGE` | Docker Hub 的 `python:3.12-slim-bookworm`、`ghcr.io/astral-sh/uv:0.11.14` |
| Python 套件的來源：PyPI 與 PyTorch CPU 版的鏡像 | `PYPI_URL`、`TORCH_URL` | `pypi.org`、`download.pytorch.org/whl/cpu` |
| Debian 套件的來源 | worker 的 image 用 apt 裝 `libgl1`、`libglib2.0-0`、`libxcb1`；連不到 Debian 的來源時，base image 要先帶著它們或設好鏡像 | `deb.debian.org` |
| 節點的 CPU 架構 | `--platform`；公司機器是 Ubuntu VM（使用者 2026-12-10），多半是 `linux/amd64`，用 `uname -m` 或 `kubectl get nodes -o wide` 確認 | 兩種都建過（#540） |
| 公司 CI 的建置工具 | Dockerfile 用一般寫法，應該都能建；`--platform` 是 docker 的參數，其他工具有各自的寫法 | Docker 29 與 BuildKit |
| 一個 repo 能不能出 image 再加 wheel | 不行的話，wheel 在開發機建好手動交給 owner 團隊（#208） | |
| pipeline 再拉一次時，公司加的 CI 設定檔會不會被蓋掉 | 會的話，GitLab 可以把 CI 設定檔指到另一個 project（#208） | |
| 公司的 CI 設定檔的路徑（放在內部拉進來的那一份，使用者 2026-12-10） | `--ci-file` | `.gitlab-ci.yml` |
| 公司的 CI 有沒有保留建置快取 | 有的話，只改程式碼的發布只多一層約 1.6 MB 的 image；每次從零建的話，套件與權重那兩層可能也換新 | |
| 公司的 GitLab 與那條 pipeline 有沒有 repo 或單檔大小的上限 | `kp-canonicalization` 約 400 MB，最大的檔 45 MiB | |
