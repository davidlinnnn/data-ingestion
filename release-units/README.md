# 拆分：兩個 release unit 的樹、image 與 kp-sdk 的 wheel

公司一個 repo 出一個 image，所以每次上線從這個 repo 的一個 commit 拆出兩個樹，`kp-admission` 與
`kp-canonicalization`，各自放進公司同名的 repo。開發只在這個 repo 做；公司的兩個 repo 是產物
（#208，2026-12-10 的裁決）。拆分的指令與兩個 Dockerfile 是 #540 做的。

- 每個檔放哪裡：[`ownership.toml`](ownership.toml)。最長的前綴決定歸屬；沒有歸屬的檔讓拆分失敗。
  新增檔案時在這裡補一行，`tests/test_split.py` 在 CI 上檢查。
- 兩個 Dockerfile 在 `kp-admission/` 與 `kp-canonicalization/` 底下，拆分時放到各自的樹的根目錄。
- 每個樹的 `pyproject.toml` 與 `uv.lock` 由拆分從這個 repo 的那一份產生；兩個 lock 和這個 repo 的
  lock 共有的套件版本相同，不同時拆分失敗。
- 每個樹的根目錄有 `SOURCE.md`，記來源的 commit。

## 第一次帶進公司

在開發機（這台 Mac）上：

1. **拆分。** 對要上線的 commit 跑，輸出到一個還不存在的目錄。`uv lock` 要連得到 PyPI 與
   PyTorch 的套件來源，或已有它們的快取。

   ```sh
   scripts/split <commit> <out>
   ```

2. **每個樹成為一個 git repo**，它的第一個 commit。測試與 `scripts/check-sdk-wheel` 讀 `git ls-files`。

   ```sh
   cd <out>/kp-admission && git init -q -b master && git add -A && git commit -qm "kp-admission from <commit>"
   ```

   `kp-canonicalization` 一樣。

3. **在兩個樹各自驗一次**（帶進公司前），然後推到公司同名的 repo（`git remote add origin ...`、
   `git push -u origin master`）：

   ```sh
   cd <out>/kp-admission && uv sync --frozen && scripts/check --all
   cd <out>/kp-canonicalization && uv sync --frozen && scripts/heavy-lock split-tests -- scripts/check --all
   ```

4. **建 image。** 在各自的樹的根目錄。tag 照公司的 `<release unit>:<timestamp>`。

   ```sh
   docker build --platform linux/amd64 -t kp-admission:<timestamp> .
   docker build --platform linux/amd64 --build-context models=<權重目錄> \
     -t kp-canonicalization:<timestamp> .
   ```

   - 權重目錄由 worker 的樹裡的 `scripts/fetch-models` 下載（`DOCLING_ARTIFACTS_PATH=<權重目錄>`，
     約 540 MB），或把開發機的 `~/models/docling` 整個帶進去。建置時照
     `src/kp_canonicalization/model-manifest.json` 的 sha256 驗過，缺檔或不符就失敗。
   - 來源可以在建置時換掉，預設是公開的：`--build-arg PYTHON_IMAGE=...`（Debian 上的 Python 3.12）、
     `UV_IMAGE=...`、`PYPI_URL=...`（PyPI 的鏡像）、worker 另有 `TORCH_URL=...`（PyTorch CPU 版的鏡像）。
     套件照 lock 的版本與 sha256 裝，換了來源也裝不出別的檔。

5. **建 kp-sdk 的 wheel**，在 kp-admission 的樹裡：

   ```sh
   uv build --wheel sdk            # 產物在 dist/
   scripts/check-sdk-wheel 3.12
   ```

## 之後每次更新

1. 對新的 commit 拆分並驗過（上面第 1 到 3 步；第 2 步只為了驗，驗完的 `.git` 不用）。
2. 把新的樹放進已有的公司 repo：新的樹為準，刪掉它沒有的檔，但**留下公司自己的檔案**。公司自己的
   檔案列在公司 repo 根目錄的 `COMPANY-FILES`，一行一個 rsync 的 pattern（例如 `/.gitlab-ci.yml`），
   這個檔本身也是公司的。清單由 #208 在現場列出。

   ```sh
   cd <公司的 kp-admission repo>
   rsync -a --delete --exclude=/.git --exclude=/COMPANY-FILES --exclude-from=COMPANY-FILES \
     <out>/kp-admission/ ./
   git add -A && git commit -m "kp-admission from <commit>"
   ```

   `--delete` 不刪被 exclude 的檔，所以 `.git`、`COMPANY-FILES` 與它列的檔都留著。

3. 建 image 與 wheel 同上。

## 現場改了程式或文件時

當天帶回這個 repo（開 PR 到 `dev`），否則下一次拆分會蓋掉它。公司自己的檔案不帶回：公司 CI 的設定與
部署 repo 裡真正的值只留在公司。

## 只有在現場才能確認的

| 項目 | 影響 | 開發機上的預設 |
|---|---|---|
| base image 的來源：Python 3.12 的 Debian image 與 uv 的 image | `PYTHON_IMAGE`、`UV_IMAGE` | Docker Hub 的 `python:3.12-slim-bookworm`、`ghcr.io/astral-sh/uv:0.11.14` |
| Python 套件的來源：PyPI 與 PyTorch CPU 版的鏡像 | `PYPI_URL`、`TORCH_URL` | `pypi.org`、`download.pytorch.org/whl/cpu` |
| Debian 套件的來源 | worker 的 image 用 apt 裝 `libgl1`、`libglib2.0-0`、`libxcb1`；連不到 Debian 的來源時，base image 要先帶著它們或設好鏡像 | `deb.debian.org` |
| 模型權重的來源 | 公司 CI 連不連得到 Hugging Face 與 ModelScope；連不到就把權重目錄帶進去，放在 CI 拿得到的地方 | `scripts/fetch-models` |
| 節點的 CPU 架構 | `--platform`；公司機器是 Ubuntu VM（使用者 2026-12-10），多半是 `linux/amd64`，用 `uname -m` 或 `kubectl get nodes -o wide` 確認 | 兩種都建過（#540） |
| 一個 repo 能不能出 image 再加 wheel | 不行的話，wheel 在開發機建好手動交給 owner 團隊（#208） | |
| 更新用的 `rsync` | 公司那台機器上有沒有 | |
| 公司自己的檔案清單（`COMPANY-FILES`） | 更新時不能刪的檔 | 空 |
