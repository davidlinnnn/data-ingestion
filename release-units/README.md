# 拆分與發布：三個產物 repo、兩個 image 與 kp-sdk 的 wheel

公司一個 repo 出一個 image，而且連不到 GitHub。所以每次上線從這個 repo 的一個 commit 拆出三個樹，
各自發布成 GitHub 上同名的公開產物 repo 的一個 commit：`kp-admission`、`kp-canonicalization`（兩個
release unit）與 `knowledge-platform-chart`（#541 的 chart）。三個 commit 打同一個 tag `vX.Y.Z`，
那就是這一版的名字（#628，下面「版本號」）。公司的 pipeline 把三個 repo 拉進內部的
GitLab，公司的 CI 從那裡建 image。開發只在這個 repo 做；產物 repo 與公司內部那幾份都不在裡面開發
（#208，2026-12-10 的裁決與使用者的回答）。拆分、發布的指令與兩個 Dockerfile 是 #540 做的。

- 每個檔放哪裡：[`ownership.toml`](ownership.toml)。最長的前綴決定歸屬；沒有歸屬的檔讓拆分失敗。
  新增檔案時在這裡補一行，`tests/test_split.py` 在 CI 上檢查。
- `release-units/<樹>/` 底下的檔放到那個樹的根目錄（Dockerfile、`.dockerignore`、README，worker 的 `assemble-weights.py`）。
- 兩個 release unit 的 `pyproject.toml` 與 `uv.lock` 由拆分從這個 repo 的那一份產生；和這個 repo 的
  lock 共有的套件版本相同，不同時拆分失敗。
- 每個樹的根目錄有 `SOURCE.md`，記來源的 commit。
- 每個樹的根目錄有給 coding agent 讀的 `AGENTS.md`（來源是 `release-units/<樹>/AGENTS.md`）與只有一行 `@AGENTS.md` 的
  `CLAUDE.md`（給讀不到 `AGENTS.md` 的 Claude Code）。三個樹都帶 `CODING_STANDARDS.md`、`CONTEXT.md` 與 `docs/adr/`
  （`ownership.toml` 的 `all`），和這個 repo 的逐字相同；它們指向沒帶的文件的連結指向這個 repo（#655）。
- 樹裡不會有公司 CI 設定檔那個路徑的檔（預設 `.gitlab-ci.yml`，`--ci-file` 可換），有的話拆分失敗；
  發布時產物 repo 裡已有的那個檔保留不動。這是唯一留在公司那一側的檔。

## 每次上線

一次上線是一版。在開發機上，照下面的順序：

1. **拆分**，對要上線的 commit，給權重目錄（`scripts/fetch-models` 下載到的，預設
   `~/models/docling`），輸出到一個還不存在的目錄。`uv lock` 要連得到 PyPI 與 PyTorch 的套件來源，
   或已有它們的快取。要上線的 commit 要在這個 repo 的 `origin` 的某個分支上，通常是 `dev` 的一個
   commit（第 3 步檢查）：分支 squash-merge 之後，是合併進 `dev` 的那個 commit，不是分支上的。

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

3. **準備，給版本**（下面「版本號」）。在這個 repo 的 checkout 裡跑：第 6 步的 `--push` 會在這個
   checkout 的 `origin` 打 tag，不用手動打。

   ```sh
   scripts/publish <out> https://github.com/davidlinnnn/ v0.8.0     # 準備，印出每個 commit 的變動與 tag
   ```

   每個產物 repo 的 clone 在 `<out>/.publish/<樹>`：多一個 commit，訊息記著來源的 commit，commit 上
   一個 annotated tag，名稱是版本，訊息也記著來源的 commit。什麼都不推。內容以新的樹為準，樹裡沒有
   的檔會被刪掉，公司的 CI 設定檔除外。權重沒變的話，同樣的內容 git 只存一份，repo 不會變大。
   一律是三個樹一起，不能只發布其中幾個：`<out>` 裡要剛好是 `ownership.toml` 的 `trees` 那三個目錄。

   下列情況拒絕，什麼都不準備，之前準備好的 `<out>/.publish/` 原樣留著（推到一半失敗之後，第 6 步
   還要用它）；訊息說出留著的那份是哪個版本、從哪個來源 commit，第 6 步推的就是它：
   - 沒給版本，或版本不是 `v<數字>.<數字>.<數字>`（`0.8.0`、`v0.8`、`v0.8.0-rc1` 都不行）。
   - 版本不比已經發布的每一版大（三個產物 repo 與這個 repo 的 `origin` 上的 `vX.Y.Z` tag，照三個整數比）；
     訊息說出最高的那一版。
   - 之前準備好的那一版推到一半：它的 tag 在它的四個 repo 裡有的有、有的沒有。用第 6 步的 `--push`
     把它推完；或刪掉 `<out>/.publish/`，放棄那一版（見第 6 步 `master` 動過的那一條）。這一條只看
     這個 `<out>`。那一版是從另一個 `<out>` 準備的話不拒絕，輸出的最後有一行 `NOTE:`，說哪一版只在
     四個 repo 的幾個上。順序是先回那個 `<out>` 用 `--push` 把它推完，再重新準備這一版：推完它會動到
     產物 repo 的 `master`，這次準備好的就不能推了。那一版已經放棄的話，這一行照樣會出現，不用理它。
   - `<out>` 不是剛好那三個樹；三個 `SOURCE.md` 記的來源 commit 不同，或沒記。
   - 產物 repo 已經有這個 tag；產物 repo 不是空的又沒有 `master`。
   - 這個 repo 的 `origin` 或 checkout 已經有同名的 tag，而它不是 annotated tag，或不在來源 commit 上。
   - 這個 checkout 的 `origin` 推的網址和抓的網址不同（設了 `pushurl`）：檢查讀的是一個，tag 會推到另一個。
   - 之前準備好的那一份指向的 repo 問不到了（例如對著試驗用的 repo 準備過，那些 repo 已經刪掉）：它
     沒推過的話，刪掉 `<out>/.publish/` 再準備。
   - 來源 commit 不在這個 repo 的 `origin` 的任何分支上：推 tag 會把還沒公開的 commit 一起公開。從已經
     在 `origin` 上的 commit 重新拆分（squash-merge 之後，是合併進 `dev` 的那個 commit），或把那個
     分支原樣推上去。這個 checkout 拿不到 `origin` 的分支（fetch 的設定被縮小過）時也是這個訊息。

   最後幾行印出 `--push` 要寫的全部：每個產物 repo 的 `master`、`dev` 與 tag，都在印出的那個 commit
   上；然後是這個 repo 的 `origin` 在來源 commit 上的 annotated tag，訊息記著三個產物 commit。

4. **預演**，發布動到程式、chart 或 Dockerfile 時（只改註解也算；相依套件與權重會進 image，也算；
   只有文件的發布不用）。在 Kubernetes
   叢集上（目前是開發機上的 kind 叢集）：image 從準備好的 commit 的 clone（`<out>/.publish/kp-admission`、
   `kp-canonicalization`）建，chart 用 `<out>/.publish/knowledge-platform-chart`，照部署文件
   [`docs/operations/knowledge-platform-deployment.md`](../docs/operations/knowledge-platform-deployment.md)
   第 2 節部署，再跑端到端的驅動程式（[`docs/validation/510/README.md`](../docs/validation/510/README.md)）。
   預演的 commit 就是第 6 步推上去的 commit。產物 repo 的 `master` 動了、重新準備之後，預演重跑。
   較早的預演紀錄：[`docs/validation/541/README.md`](../docs/validation/541/README.md)、
   [`docs/validation/562/README.md`](../docs/validation/562/README.md)。

5. **使用者同意。** 推到 GitHub 是對外的動作，tag 推上去就不再移動。使用者看過第 3 步印出的變動與
   第 4 步預演的結果，同意了才做第 6 步。每次發布各自同意，上一次的同意不算這一次。重新準備之後
   commit 不同了，要重新同意；推到一半失敗之後重跑 `--push`，推的是同一組 commit，不用再同意。

6. **推。** 只寫準備好的，就是使用者看過的：

   ```sh
   scripts/publish --push <out> https://github.com/davidlinnnn/
   ```

   每個產物 repo 推三樣：`master`、`dev` 分支與 tag，都指向準備好的 commit（`dev` 和 `master` 一致，
   使用者 2026-12-13）；三樣用一次 atomic push，一起到或一起不到。三個產物 repo 之後，在這個 repo 的
   來源 commit 上打同名的 annotated tag（訊息記著三個產物 commit）並推上去。

   推之前先檢查每一樣，有一樣不符就哪裡都不推，訊息說出是哪個 repo 的哪一樣：
   - 產物 repo 的 `master` 從準備之後動過：回到第 3 步重新準備，再預演、再同意。這是唯一要重新準備的
     情況。哪裡都還沒推過的話版本照用。已經推了一部分（下一段）的話這個版本號用掉了：那一版就只留在
     部分的 repo 上，發布紀錄寫明；先刪掉 `<out>/.publish/`，才能準備下一號。
   - 產物 repo 的 `dev` 不能快轉到準備好的 commit。
   - 產物 repo 已經有同名的 tag，而不是準備好的那個。
   - 這個 repo 的 `origin` 或 checkout 已經有同名的 tag，而它不是 annotated tag，或不在來源 commit 上。
   - 來源 commit 不在這個 repo 的 `origin` 的任何分支上（第 3 步也檢查，怎麼辦寫在那裡）。
   - 這個 checkout 的 `origin` 不是第 3 步印出的那一個（準備之後改過）。

   `master` 以外的幾條不符，表示有人在腳本之外動過產物 repo 的 `dev`、某個 tag 或這個 checkout 的
   `origin`。腳本不替它補救：先弄清楚是誰、為什麼，問過使用者再動手。

   推到一半失敗（例如網路斷了，或遠端拒絕）時，修好原因再跑一次 `--push`，不要重新準備（例外只有上面
   `master` 動過的那一條）：已經到位的 repo 不再推，其餘的補上，最後是這個 repo 的 tag。

7. **發布紀錄**，留在「公司環境確認：#80 的 V1 與 V8 在公司 Temporal 重跑」
   （[#137](https://github.com/davidlinnnn/data-ingestion/issues/137)）的一則留言：tag、三個產物 repo 的
   commit（和上一版的）、來源 commit、這一版多了什麼（和上一版比）、發布前的驗證（樹的測試、預演）、
   沒有做的、到現場要做的（三個 repo 重拉；每個 repo 的 image 要不要重建，見下面「只有 `SOURCE.md`
   不同的 repo」）。

8. **在公司：** 使用者各跑一次 pipeline，三個 pipeline 照同一個 tag 把三個產物 repo 拉進內部的 GitLab
   （pipeline 可以照 branch 也可以照 tag 拉）。公司的 CI 建 image 與 wheel，image 的 tag 照公司的
   `<release unit>:<timestamp>`，和版本的 tag 是兩回事。CI 要做的事就是下面「建 image」與
   「建 kp-sdk 的 wheel」兩節。

### 版本號

照 Semantic Versioning（[semver.org](https://semver.org/)），tag 寫成 `vX.Y.Z`，版本是 `X.Y.Z`。tag
是一版的名字，不觸發任何事：不拆分、不發布，我們這邊也沒有 CI 跟著跑。

從 `1.0.0` 起，看 Source、projection owner 與部署的人要不要改東西：

| 升哪一位 | 什麼時候 | 例子 |
|---|---|---|
| PATCH | 沒有人要改任何東西 | 修 bug、文件 |
| MINOR | 加了東西，舊的照常可用 | 新的路由或欄位、有預設值的新 chart 值、新的 Processing Profile 版本、在 `/v1/` 旁邊加 `/v2/` |
| MAJOR | 有人要改東西，不改就壞 | 拿掉 `/v1/`、chart 值的 key 改名、credential 的格式改變 |

- 下一版要比已經發布的每一版大，準備時會檢查。
- `1.0.0` 之前不照上表：要預演的發布（動到程式、chart 或 Dockerfile，第 4 步）升 MINOR，只有文件的
  發布升 PATCH。第八次發布是 `v0.8.0`；月底的 pilot release（#536）是 `v1.0.0`。
- 版本是整個平台的：每次發布三個產物 repo 都推、都打同一個 tag，只有一個樹有變動時也一樣。
- 版本 `v1.0.0`、路由的 `/v1/` 與 Processing Profile 的 `@1` 是三件事，彼此無關。
- tag 不移動、不刪除。推錯了就發下一號。準備好而還沒推的 tag 只在 `<out>/.publish/` 的 clone 裡，
  不算用掉。

### 只有 `SOURCE.md` 不同的 repo

照樣推新的 commit 與 tag，它的 image 不必重建。chart 的 repo 沒有 image：對它來說是沒有 values 或
template 的變動，部署那邊不用同步任何東西。發布紀錄的「到現場要做的」寫明。怎麼查：在那個產物
repo 裡，和公司現在部署的那一版比（通常是上一版；中間有公司沒拉的版本時不是）

```sh
git diff <公司現在那一版的 tag> <這一版的 tag> --stat     # 只列出 SOURCE.md
```

`v0.8.0` 之前的版本沒有 tag（第七次發布沒有打）：那時 tag 換成發布紀錄裡那個 repo 的 commit。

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
