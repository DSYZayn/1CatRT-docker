# 1CatRT-docker

適用於 NVIDIA Tesla V100（SM70）1CatRT 建置的社群容器封裝與自動發佈專案。本專案負責取得、驗證、建置及發佈 `linux/amd64` 映像，不修改 [1CatAI/1CatRT](https://github.com/1CatAI/1CatRT) 的原始碼。

所有映像統一發佈至：

```text
ghcr.io/dsyzayn/1catrt
```

## 發佈通道

文件語言：[English](README.md) | [简体中文](README.zh-CN.md)。

### 1. 官方 stable

`Publish stable` 每天輪詢官方 `1CatAI/1CatRT` Releases，只接受同時符合下列全部條件的發佈：

- GitHub release 的 `draft=false` 且 `prerelease=false`；
- 官方 release 恰好提供一個 `1catrt-VERSION-linux-x86_64-sm70-thin.tar.gz`，檔名中的版本必須是嚴格 stable V2 `2.x.y`，並提供一個名稱精確符合的 `.sha256` 附屬檔案；
- 兩個資產的 GitHub `state`、`size`、`digest` 中繼資料完整，且下載位元組與 GitHub 回報的 SHA-256、大小完全一致。

發佈標籤與封裝版本是兩個獨立值，封裝版本從 tarball 檔名讀取。發佈標籤原樣使用官方 GitHub Release 標籤，不增減前綴；`v2.0.0-a` 及其他官方命名都會保留。被選中的標籤必須符合 Docker 標籤語法；非法標籤、`latest` 或通道衝突會明確失敗，絕不擅自改名或覆寫。

`workflow_dispatch` 可留空，依 GitHub `published_at` 選擇最新合格正式版；也可輸入精確官方 release 標籤。為相容既有自動化，輸入唯一對應某個合格封裝的舊式版本號（例如 `2.0.0` 或 `v2.0.0`）仍然有效。精確官方標籤優先；若該精確標籤存在但不合格，工作流程直接失敗，不會退回其他發佈。

stable 標籤策略：

| 標籤 | 意義 | 是否移動 |
| --- | --- | --- |
| `v2.0.0-a` | 與官方 GitHub Release 完全一致且不可變的標籤範例 | 否 |
| `latest` | 最新官方 stable release | 是 |

stable 絕不建立 `2.0.0`、`2.0`、`2`、`stable` 或其他自行建立的版本別名。它可能使用的目標只有精確官方 release 標籤，以及該發佈為最新合格正式版時的 `latest`。手動選擇舊版不會讓 `latest` 回退。若不可變官方標籤已經存在，工作流程先驗證其原始碼、版本、製品 digest、labels、平台、使用者、環境變數與健康檢查，再保留原 digest，絕不覆寫標籤。早期策略留下的三個數字別名現已刪除。推送後驗證會把倉庫中的每個標籤歸類為官方 Release 標籤、stable `latest` 別名或帶來源驗證的 rolling 日期標籤；其他標籤都會失敗。

### 2. 官方 main 的 rolling snapshot

`Publish rolling snapshot` 解析 `1CatAI/1CatRT` `main` 的精確 40 位元提交 SHA，並在該 SHA 上讀取 `crates/Cargo.toml` 的 `[workspace.package].version` 作為製品/二進位版本。Docker 日期標籤使用最新官方正式穩定版的版本號加日期產生：

日期固定依 `Asia/Shanghai`（UTC+08:00）計算。例如：

```text
v2.0.0-20261218
```

因此，即使尚未正式發佈的 `main` 已把 Cargo 版本升到下一個版本，標籤前綴仍保持最新正式穩定版系列（例如以 `2.0.1` 套件建置的標籤仍是 `v2.0.0-20261222`）。映像 label `org.opencontainers.image.version` 與 `io.github.1catrt.version` 記錄實際套件版本，`io.github.1catrt.tag` 記錄標籤名。

rolling 標籤策略：

- 每次成功建置只發佈一個不可變的日期標籤，不附帶任何移動別名；
- 絕不建立 `nightly`、`v2-nightly` 或 `nightly-COMMIT_SHA` 標籤或別名；
- 絕不建立或更新 `latest`；
- 若同一精確原始碼 SHA 已以任一日期標籤發佈，則略過；
- 若目標日期標籤屬於另一個 SHA，或既有映像缺少可驗證的來源 label，則明確失敗，絕不覆寫；
- 同日內容衝突採失敗關閉策略，不附加 `.1` 後綴。

rolling 不是機械式比較「昨天的 main」與「今天的 main」。發佈規劃器會從 GHCR 讀取所有日期 rolling 映像的 `io.github.1catrt.source.sha` 與 `org.opencontainers.image.created`，選取最近一次發佈的 rolling 映像作為基準，再比較該基準提交到目前官方 main 之間的全部累積 Git tree 差異。因此，即使先累積多個 docs-only commit、之後才出現 runtime commit，仍會被偵測並建置。

只有實際參與建置 `onecat`、`lib1cat_sm70.so` 或 thin 製品的輸入變更才會觸發建置：

- `crates/**`（工作區設定、鎖定檔、Rust 原始碼與相依性設定）；
- `csrc/sm70/**`（CMake 設定、執行期函式庫與 AOT SM70 核心）；
- `rust-toolchain.toml`；
- `LICENSE`、`LICENSES/**` 與 `NOTICE`（會進入 thin 製品與映像）；
- 決定封裝配置與校驗和的 `tools/v2/package_release.sh`。

README、docs、benchmarks、CHANGELOG、上游 CI workflow、hygiene 檢查指令碼或其他不進入製品的指令碼變更不會觸發映像更新。首次執行沒有 rolling 基準，會發佈初始 snapshot。目前的 `main` SHA 已出現在任一 rolling 標籤時會冪等略過。tree 沒有變更，或累積變更中沒有任何上述建置輸入時，也會略過，不建立當日標籤，也不推送任何內容。若累積變更包含建置輸入，且目標日期標籤屬於另一個 SHA，仍依不可變標籤衝突規則失敗；即使目前累積 diff 只有 docs，同日衝突也會先被偵測並失敗。

rolling 映像明確寫入 label `io.github.1catrt.v100-hardware-validated=false`。rolling snapshot 來自尚未以 stable 發佈的 `main`。它通過編譯、ELF／相依性／版本／CLI 檢查與容器結構 smoke test，但尚未在實體 V100 上驗證。本專案 CI 也沒有對 stable 容器執行 GPU 硬體驗證；其原始碼與官方製品身分由官方 release 和驗證鏈確定。

## 排程

兩個發佈 workflow 都設定每日 cron 與 `workflow_dispatch`：

| Workflow | Cron（UTC） | Asia/Shanghai |
| --- | --- | --- |
| stable | `17 2 * * *` | 每日 10:17 |
| rolling | `47 3 * * *` | 每日 11:47 |

GitHub Actions 排程可能延遲。cron 項目證明每日排程已設定，並不表示 GitHub 一定在整分鐘觸發。`workflow_dispatch` 會走與 cron 相同的解析、驗證、建置及發佈路徑。

## rolling 建置與發佈隔離

rolling 路徑包含三個 Job：

1. `plan` 解析官方 `main`、精確 SHA、版本、日期標籤、GHCR rolling 基準與累積建置輸入變更，同時記錄 rolling 發佈前的 `latest` digest。
2. `build` 在標準 GitHub-hosted `ubuntu-22.04` Runner 的 CUDA 12.8 devel 容器內執行 CMake/Ninja AOT SM70 與鎖定相依性的 Rust release 建置，檢查 ABI、ELF hygiene、AOT `sm_70` 與 PTX zero-spill，然後上傳小型 thin artifact。
3. `publish` 在全新的標準 Runner 下載該 artifact，使用與 stable 完全相同的 Dockerfile 與目錄配置建立映像，執行 smoke test，只推送不可變日期標籤，並驗證 `latest` 與 plan 階段記錄的 digest 完全一致。

編譯 Job 使用的 devel 容器固定為：

```text
nvidia/cuda:12.8.0-devel-ubuntu22.04@sha256:54f18e2a8e1b3d03f77b9a6dc905533da46ac93a5513f10e8ba8e560db9fa5ab
```

最終映像的 base 是精確 digest 固定的最小 Ubuntu 22.04：

```text
ubuntu:22.04@sha256:f8094bc50f643efc04935a4bc01e4050c7e117cfaefc6653c8215aa876f7762f
```

`onecat` 不需要 CUDA toolkit、編譯器或 NVIDIA 驅動程式，但 thin 製品動態連結 `libcudart.so.12`、`libcublas.so.12` 與 `libcublasLt.so.12`。因此，Dockerfile 只把下列精確 CUDA runtime 映像作為函式庫來源階段，僅將這三個執行期函式庫及其同版本檔案複製到最小 Ubuntu 最終階段：

```text
nvidia/cuda:12.8.0-runtime-ubuntu22.04@sha256:a5dc56795348ea8fe46305612afaf7f9882cb438b08a582d4e5bd762369d7922
```

最終階段不安裝 apt 套件、curl 或編譯工具鏈。健康檢查直接使用 Ubuntu 內建的 bash `/dev/tcp` 請求 `/health`。這種最小化不會改變 GPU 核心或輸送量，但可減少最終映像大小、拉取量與容器啟動開銷。Dockerfile 與發佈 Job 均只使用 `linux/amd64`。

## 映像內容與執行

映像不包含 Python、PyTorch、Triton JIT 或編譯工具鏈，只包含：

- `/usr/local/bin/onecat`
- `/usr/local/lib/lib1cat_sm70.so`
- 三個必要的 CUDA runtime 共享函式庫
- 上游 `LICENSE` 與 `NOTICE`，以及製品內附帶的 `LICENSES/Apache-2.0.txt`
- `/usr/local/share/1catrt/provenance.json`

預設使用者為 `onecat:onecat`（UID/GID 1000）。`/var/cache/onecat` 與 `/var/cache/onecat/packs` 屬於該使用者且可寫入；`/models` 是模型掛載點。映像設定：

```text
LD_LIBRARY_PATH=/usr/local/lib
ONECAT_BACKEND_LIB_DIR=/usr/local/lib
ONECAT_CACHE_DIR=/var/cache/onecat/packs
```

映像公開 `18000/tcp`，並內建透過 bash `/dev/tcp` 請求 `http://127.0.0.1:18000/health` 的 Docker `HEALTHCHECK`。預設 `ENTRYPOINT` 為 `onecat`，預設命令為 `doctor`。執行服務時覆寫命令：

```bash
docker run --rm --gpus all \
  -p 18000:18000 \
  -v /path/to/models:/models \
  -v onecat-cache:/var/cache/onecat \
  ghcr.io/dsyzayn/1catrt:latest \
  serve --model /models/example-model --host 0.0.0.0 --port 18000
```

若使用由 root 建立的宿主機目錄作為 cache bind mount，請先修正目錄擁有權；建議使用命名卷。映像驗證會檢查 ELF64 x86-64、動態連結完整性、`onecat --version`、`--help`、`serve --help`、非 root UID、cache 可寫性、健康檢查與關鍵 label。

## 驗證與來源 label

stable 在建置前交叉檢查：

1. GitHub release 的 draft/prerelease 狀態、精確官方標籤與 Docker 標籤語法；
2. 恰好一個 SM70 thin tarball 與一個精確符合的附屬檔案，以及它們的 GitHub size 與 `sha256:` digest；
3. 下載後的 tarball 與 `.sha256` 資產分別符合 GitHub digest 與大小中繼資料；
4. `.sha256` 只包含一行、名稱精確符合 tarball，並符合 GitHub tarball digest；
5. 安全解壓後，封裝內 `SHA256SUMS` 涵蓋且精確符合 `bin/onecat`、`lib/lib1cat_sm70.so`、`install.sh`、`LICENSE`、`NOTICE`，以及封裝內存在的 `LICENSES/Apache-2.0.txt`。

編譯完成後，rolling 會驗證附屬 checksum 與相同的封裝內 `SHA256SUMS`；全新的發佈 Job 會再次驗證下載的 artifact。兩條路徑都透過同一 Dockerfile 寫入來源資訊：

- `org.opencontainers.image.{title,description,version,revision,created,source,url,documentation,vendor,licenses,base.name,base.digest}`
- `io.github.1catrt.{channel,version,tag,source.sha,upstream.repository,upstream.ref,artifact.name,artifact.sha256,artifact.size,artifact.type,cuda.version,cuda.source.image,sm70.aot,platform,v100-hardware-validated}`

`org.opencontainers.image.licenses` 取自封裝內 `LICENSE` 聲明的 SPDX 識別碼（未聲明 SPDX 標頭的舊版 Apache 封裝記為 `Apache-2.0`）。

推送後，工作流程透過 GHCR Registry API 讀回每個目標標籤的 manifest、config 與 labels，驗證平台、使用者、環境變數、健康檢查、標籤集合與 digest。rolling 還會驗證發佈前後的 `latest` digest 完全相同。

## 相容性

本專案使用獨立 GitHub 專案、workflow 與 GHCR 命名空間 `ghcr.io/dsyzayn/1catrt`。它不會修改、重新命名、重新導向或重新標記舊專案中的內容，也不會變更舊 GHCR 映像路徑。既有映像拉取位址與標籤語意保持不變；使用者可明確切換至新命名空間以採用新封裝方式。

本專案不是 `1CatAI/1CatRT` 的官方發佈專案。stable 映像屬於官方 release 製品的可追溯容器封裝；rolling 映像是指定官方 `main` 提交的社群 snapshot。

## 本機檢查

發佈策略測試不依賴第三方 Python 套件：

```bash
uv run python -m unittest discover -s tests -v
```

GitHub Actions workflow 應使用 `actionlint` 檢查，shell 指令碼應使用 ShellCheck 檢查。真實發佈必須在具備 Docker/GHCR 的 GitHub Actions 中完成。檢查遠端 manifest 不需要本機 Docker daemon，可使用 `scripts/registry.py` 或匿名 Registry API。
