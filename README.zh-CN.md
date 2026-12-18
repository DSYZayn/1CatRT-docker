# 1CatRT-docker

面向 NVIDIA Tesla V100（SM70）1CatRT 构建的社区容器打包与自动发布仓库。本仓库负责获取、校验、构建和发布 `linux/amd64` 镜像，不修改 [1CatAI/1CatRT](https://github.com/1CatAI/1CatRT) 的源代码。

所有镜像统一发布到：

```text
ghcr.io/dsyzayn/1catrt
```

## 发布通道

文档语言：[English](README.md) | [繁體中文](README.zh-TW.md)。

### 1. 官方 stable

`Publish stable` 每天轮询官方 `1CatAI/1CatRT` Releases，只接受同时满足以下全部条件的版本：

- GitHub release 的 `draft=false` 且 `prerelease=false`；
- 标签严格匹配 `v2.x.y`，其中 `x`、`y` 是无前导零的十进制非负整数；
- 官方 release 同时提供 `1catrt-<version>-linux-x86_64-sm70-thin.tar.gz` 和对应的 `.sha256` 附属文件；
- 两个资产的 GitHub `state`、`size`、`digest` 元数据完整，且下载字节与 GitHub 报告的 SHA-256、大小完全一致。

`workflow_dispatch` 可留空以选择最新官方 stable，也可指定 `2.x.y` 或 `v2.x.y`。指定版本仍必须是官方非 draft、非 prerelease 的 GitHub release。

stable 标签策略：

| 标签 | 含义 | 是否移动 |
| --- | --- | --- |
| `v2.0.0` | 与官方 GitHub Release 完全一致的不可变标签 | 否 |
| `latest` | 最新官方 stable release | 是 |

stable 不创建 `2.0.0`、`2.0`、`2` 或任何其他自造版本别名。一般而言，它只使用官方 `vX.Y.Z` 标签，并在该版本为最新官方 stable 时使用 `latest`。`latest` 只向前移动。例如，手动重发较旧的 `v2.0.0` 时，只检查或保留其官方标签，不会把 `latest` 指回旧版本。若官方标签已经存在，工作流绝不覆盖它，只会通过 Registry API 将 `latest` 按字节重定向到既有 manifest digest。早期策略创建的数字别名已通过 GitHub Packages API 删除，推送后校验会拒绝任何残留别名。

### 2. 官方 main 的 rolling snapshot

`Publish rolling snapshot` 解析 `1CatAI/1CatRT` `main` 的精确 40 位提交 SHA，在该 SHA 上读取 `crates/Cargo.toml` 的 `[workspace.package].version`，并生成：

```text
v<version>-<YYYYMMDD>
```

日期固定按 `Asia/Shanghai`（UTC+08:00）计算。例如：

```text
v2.0.0-20261218
```

rolling 标签策略：

- 每次成功构建只发布一个不可变的日期标签，不附带任何移动别名；
- 绝不创建 `nightly`、`v2-nightly` 或 `nightly-<sha>` 标签或别名；
- 绝不创建或更新 `latest`；
- 若同一精确源码 SHA 已经以任一日标签发布，则跳过；
- 若目标日期标签属于另一 SHA，或既有镜像缺少可验证的来源 label，则明确失败，绝不覆盖；
- 同日内容冲突采用失败关闭策略，不追加 `.1` 后缀。

rolling 不是机械地比较“昨天的 main”与“今天的 main”。发布规划器会从 GHCR 读取所有日期 rolling 镜像的 `io.github.1catrt.source.sha` 和 `org.opencontainers.image.created`，选择最近一次发布的 rolling 镜像作为基线，再比较该基线提交到当前官方 main 之间的全部累积 Git tree 差异。因此，即使先累积多个 docs-only commit、之后才出现 runtime commit，仍会被检测并构建。

只有实际参与构建 `onecat`、`lib1cat_sm70.so` 或 thin 制品的输入变化才会触发构建：

- `crates/**`（工作区配置、锁文件、Rust 源码和依赖配置）；
- `csrc/sm70/**`（CMake 配置、运行库与 AOT SM70 内核）；
- `rust-toolchain.toml`；
- `LICENSE` 与 `NOTICE`（会进入 thin 制品和镜像）；
- 上游 V2 构建实际调用的 `tools/v2/check_v2_hygiene.sh` 与 `tools/v2/package_release.sh`。

README、docs、benchmarks、CHANGELOG、上游 CI workflow 或其他不进入构建/打包的脚本变化不会触发镜像更新。首次运行没有 rolling 基线，会发布初始 snapshot。当前 `main` SHA 已出现在任一 rolling 标签时会幂等跳过。tree 没有变化，或累积变化中没有任何上述构建输入时，也会跳过，不创建当天标签，也不推送任何内容。若累积变化包含构建输入且目标日期标签属于另一 SHA，仍按不可变标签冲突规则失败。

rolling 镜像明确写入 label `io.github.1catrt.v100-hardware-validated=false`。rolling snapshot 来自尚未作为 stable 发布的 `main`。它通过编译、ELF/依赖/版本/CLI 检查与容器结构 smoke test，但尚未在实体 V100 上验证。本仓库 CI 也没有对 stable 容器进行 GPU 硬件测试；其源码与官方制品身份由官方 release 和校验链确定。

## 调度

两个发布 workflow 都配置每日 cron 和 `workflow_dispatch`：

| Workflow | Cron（UTC） | Asia/Shanghai |
| --- | --- | --- |
| stable | `17 2 * * *` | 每日 10:17 |
| rolling | `47 3 * * *` | 每日 11:47 |

GitHub Actions 调度可能延迟。cron 条目证明每日调度已经配置，并不表示 GitHub 一定会在整分钟触发。`workflow_dispatch` 走与 cron 相同的解析、校验、构建和发布路径。

## rolling 构建与发布隔离

rolling 路线包含三个 Job：

1. `plan` 解析官方 `main`、精确 SHA、版本、日期标签、GHCR rolling 基线与累积构建输入变化，同时记录 rolling 发布前的 `latest` digest。
2. `build` 在标准 GitHub-hosted `ubuntu-22.04` Runner 的 CUDA 12.8 devel 容器内运行 CMake/Ninja AOT SM70 与锁定依赖的 Rust release 构建，检查 ABI、ELF hygiene、AOT `sm_70` 和 PTX zero-spill，然后上传小型 thin artifact。
3. `publish` 在全新标准 Runner 下载该 artifact，使用与 stable 完全相同的 Dockerfile 和目录布局构造镜像，执行 smoke test，仅推送不可变日期标签，并验证 `latest` 与 plan 阶段记录的 digest 完全一致。

编译 Job 使用的 devel 容器固定为：

```text
nvidia/cuda:12.8.0-devel-ubuntu22.04@sha256:54f18e2a8e1b3d03f77b9a6dc905533da46ac93a5513f10e8ba8e560db9fa5ab
```

最终镜像 base 是精确 digest 固定的最小 Ubuntu 22.04：

```text
ubuntu:22.04@sha256:f8094bc50f643efc04935a4bc01e4050c7e117cfaefc6653c8215aa876f7762f
```

`onecat` 不需要 CUDA toolkit、编译器或 NVIDIA 驱动，但 thin 制品动态链接 `libcudart.so.12`、`libcublas.so.12` 和 `libcublasLt.so.12`。因此，Dockerfile 只把下列精确 CUDA runtime 镜像作为取库阶段，仅将这三个运行库及其同版本文件复制到最小 Ubuntu 最终阶段：

```text
nvidia/cuda:12.8.0-runtime-ubuntu22.04@sha256:a5dc56795348ea8fe46305612afaf7f9882cb438b08a582d4e5bd762369d7922
```

最终阶段不安装 apt 包、curl 或编译工具链。健康检查直接使用 Ubuntu 自带的 bash `/dev/tcp` 请求 `/health`。这种最小化不会改变 GPU 内核或吞吐，但可以减少最终镜像体积、拉取量和容器启动开销。Dockerfile 和发布 Job 均只使用 `linux/amd64`。

## 镜像内容与运行

镜像不包含 Python、PyTorch、Triton JIT 或编译工具链，只包含：

- `/usr/local/bin/onecat`
- `/usr/local/lib/lib1cat_sm70.so`
- 三个必需的 CUDA runtime 共享库
- 上游 `LICENSE` 与 `NOTICE`
- `/usr/local/share/1catrt/provenance.json`

默认用户为 `onecat:onecat`（UID/GID 1000）。`/var/cache/onecat` 和 `/var/cache/onecat/packs` 归该用户所有且可写；`/models` 是模型挂载点。镜像设置：

```text
LD_LIBRARY_PATH=/usr/local/lib
ONECAT_BACKEND_LIB_DIR=/usr/local/lib
ONECAT_CACHE_DIR=/var/cache/onecat/packs
```

镜像暴露 `18000/tcp`，并内置通过 bash `/dev/tcp` 请求 `http://127.0.0.1:18000/health` 的 Docker `HEALTHCHECK`。默认 `ENTRYPOINT` 为 `onecat`，默认命令为 `doctor`。运行服务时覆盖命令：

```bash
docker run --rm --gpus all \
  -p 18000:18000 \
  -v /path/to/models:/models \
  -v onecat-cache:/var/cache/onecat \
  ghcr.io/dsyzayn/1catrt:latest \
  serve --model /models/<model> --host 0.0.0.0 --port 18000
```

若使用由 root 创建的宿主机目录作为 cache bind mount，请先修正目录所有权；推荐使用命名卷。镜像校验会检查 ELF64 x86-64、动态链接完整性、`onecat --version`、`--help`、`serve --help`、非 root UID、cache 可写性、健康检查与关键 label。

## 校验与来源 label

stable 在构建前交叉检查：

1. GitHub release 的 draft/prerelease 状态与严格 `v2.x.y` 标签；
2. 资产名称、GitHub asset size 与 GitHub asset `sha256:` digest；
3. 下载后的 tarball 与 `.sha256` 资产分别匹配 GitHub digest 和大小元数据；
4. `.sha256` 只包含一行、名称精确匹配 tarball，并匹配 GitHub tarball digest；
5. 安全解包后，包内 `SHA256SUMS` 覆盖且精确匹配 `bin/onecat`、`lib/lib1cat_sm70.so`、`install.sh`、`LICENSE`、`NOTICE`。

编译完成后，rolling 会验证附属 checksum 和相同的包内 `SHA256SUMS`；全新发布 Job 会再次验证下载的 artifact。两条路线都通过同一 Dockerfile 写入来源信息：

- `org.opencontainers.image.{title,description,version,revision,created,source,url,documentation,vendor,licenses,base.name,base.digest}`
- `io.github.1catrt.{channel,version,tag,source.sha,upstream.repository,upstream.ref,artifact.name,artifact.sha256,artifact.size,artifact.type,cuda.version,cuda.source.image,sm70.aot,platform,v100-hardware-validated}`

推送后，工作流通过 GHCR Registry API 回读每个目标标签的 manifest、config 与 labels，校验平台、用户、环境变量、健康检查、标签集合与 digest。rolling 还会验证发布前后的 `latest` digest 完全相同。

## 兼容性

本仓库使用独立 GitHub 仓库、workflow 和 GHCR 命名空间 `ghcr.io/dsyzayn/1catrt`。它不会修改、重命名、重定向或重新打标签旧仓库中的内容，也不会改变旧 GHCR 镜像路径。既有镜像拉取地址和标签语义保持不变；用户显式切换到新命名空间即可采用新打包方式。

本仓库不是 `1CatAI/1CatRT` 的官方发布仓库。stable 镜像是对官方 release 制品的可追溯容器封装；rolling 镜像是指定官方 `main` 提交的社区 snapshot。

## 本地检查

发布策略测试不依赖第三方 Python 包：

```bash
python -m unittest discover -s tests -v
```

GitHub Actions workflow 应使用 `actionlint` 检查。真实发布必须在具备 Docker/GHCR 的 GitHub Actions 中完成。检查远端 manifest 不需要本地 Docker daemon，可使用 `scripts/registry.py` 或匿名 Registry API。
