# 拆分與發布：三個產物 repo、兩個 image 與 kp-sdk 的 wheel

公司一個 repo 出一個 image，而且連不到 GitHub。所以每次上線從這個 repo 的一個 commit 拆出三個樹，
各自發布成 GitHub 上同名的公開產物 repo 的一個 commit：`kp-admission`、`kp-canonicalization`（兩個
release unit）與 `knowledge-platform-chart`（#541 的 chart）。公司的 pipeline 把三個 repo 拉進內部的
GitLab，公司的 CI 從那裡建 image。開發只在這個 repo 做；產物 repo 與公司內部那幾份都不在裡面開發
（#208，2026-12-10 的裁決與使用者的回答）。拆分、發布的指令與兩個 Dockerfile 是 #540 做的。

- 每個檔放哪裡：[`ownership.toml`](ownership.toml)。最長的前綴決定歸屬；沒有歸屬的檔讓拆分失敗。
  新增檔案時在這裡補一行，`tests/test_split.py` 在 CI 上檢查。
- `release-units/<樹>/` 底下的檔放到那個樹的根目錄（Dockerfile、`.dockerignore`、README，worker 的 `assemble-weights.py`）。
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
  `UV_IMAGE=...`、`PYPI_URL=...`（PyPI 的鏡像），worker 另有 `TORCH_URL=...`（PyTorch CPU 版的鏡像）與
  `DEBIAN_URL=...`、`DEBIAN_SECURITY_URL=...`（apt 那一步的 Debian 鏡像；不給時用 base image 本來的來源。給了而 base image
  沒有 `deb.debian.org` 那一行、網址含 `&`、`|` 或反斜線，或 apt 讀不到任何一個來源時建置失敗；網址留在 image 裡，不能帶帳密）。
  公司的 CI 設定檔只要給參數，不用改 Dockerfile。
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

現場清單分兩處，拆分之後都在公司讀得到：部署的（開始前先問、部署、SIT 從範例值開始時要改的）在部署文件 `docs/operations/knowledge-platform-deployment.md` 第 5 節（放到 `knowledge-platform-chart` 樹的同一個路徑，#573）；建 image 與 repo 的在 `release-units/kp-admission/README.md` 的「現場清單」（放到 `kp-admission` 樹的根目錄）。
建 image 與 repo 的那幾項（base image、套件與 Debian 套件的來源、CPU 架構、建置工具、wheel、CI 設定檔的路徑與會不會被蓋掉、
建置快取、大小上限）列在它的「建 image 與 repo」。其中兩項的來源：公司的機器是 Ubuntu VM、公司的 CI 設定檔放在內部拉進來
的那一份，都是使用者 2026-12-10 的回答；wheel 與 CI 設定檔的做法見 #208。
