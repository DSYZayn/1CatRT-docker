# 1CatRT-docker

面向 NVIDIA Tesla V100（SM70）1CatRT 构建的社区容器打包与自动发布仓库。本仓库负责获取、校验、构建和发布 `linux/amd64` 镜像，不修改 [1CatAI/1CatRT](https://github.com/1CatAI/1CatRT) 的源代码。

所有镜像统一发布到：

```text
ghcr.io/dsyzayn/1catrt
```

## 发布通道

文档语言：[English](README.md) | [繁體中文](README.zh-TW.md)。

### 1. 官方 stable

`Publish stable` 每天轮询官方 `1CatAI/1CatRT` Releases，只接受同时满足以下全部条件的发布：

- GitHub release 的 `draft=false` 且 `prerelease=false`；
- 官方 release 恰好提供一个 `1catrt-VERSION-linux-x86_64-sm70-thin.tar.gz`，文件名中的版本必须是严格 stable V2 `2.x.y`，并提供一个名称精确匹配的 `.sha256` 附属文件；
- 两个资产的 GitHub `state`、`size`、`digest` 元数据完整，且下载字节与 GitHub 报告的 SHA-256、大小完全一致。

发布标签与包版本是两个独立值，包版本从 tarball 文件名读取。发布标签原样使用官方 GitHub Release 标签，不增删前缀；`v2.0.0-a` 及其他官方命名都会保留。被选中的标签必须符合 Docker 标签语法；非法标签、`latest` 或通道冲突会明确失败，绝不擅自改名或覆盖。

`workflow_dispatch` 可留空，按 GitHub `published_at` 选择最新合格正式版；也可输入精确官方 release 标签。为兼容既有自动化，输入唯一对应某个合格包的旧式版本号（例如 `2.0.0` 或 `v2.0.0`）仍然有效。精确官方标签优先；若该精确标签存在但不合格，工作流直接失败，不会回退到其他发布。

stable 标签策略：

| 标签 | 含义 | 是否移动 |
| --- | --- | --- |
| `v2.0.0-a` | 与官方 GitHub Release 完全一致的不可变标签示例 | 否 |
| `latest` | 最新官方 stable release | 是 |

stable 绝不创建 `2.0.0`、`2.0`、`2`、`stable` 或其他自造版本别名。它可能使用的目标只有精确官方 release 标签，以及该发布为最新合格正式版时的 `latest`。手动选择旧版不会让 `latest` 回退。若不可变官方标签已经存在，工作流先核验其源码、版本、制品 digest、labels、平台、用户、环境变量和健康检查，再保留原 digest，绝不覆盖标签。早期策略留下的三个数字别名现已删除。推送后校验会把仓库中的每个标签归类为官方 Release 标签、stable `latest` 别名或带来源校验的 rolling 日期标签；其他标签都会失败。

### 2. 官方 main 的 rolling snapshot

`Publish rolling snapshot` 解析 `1CatAI/1CatRT` `main` 的精确 40 位提交 SHA，并在该 SHA 上读取 `crates/Cargo.toml` 的 `[workspace.package].version` 作为制品/二进制版本。Docker 日期标签使用最新官方正式稳定版的版本号加日期生成：

日期固定按 `Asia/Shanghai`（UTC+08:00）计算。例如：

```text
v2.0.0-20261218
```

因此，即使未正式发布的 `main` 已经把 Cargo 版本升到下一个版本，标签前缀仍保持最新正式稳定版系列（例如用 `2.0.1` 包构建的标签仍是 `v2.0.0-20261222`）。镜像 label `org.opencontainers.image.version` 与 `io.github.1catrt.version` 记录实际包版本，`io.github.1catrt.tag` 记录标签名。

rolling 标签策略：

- 每次成功构建只发布一个不可变的日期标签，不附带任何移动别名；
- 绝不创建 `nightly`、`v2-nightly` 或 `nightly-COMMIT_SHA` 标签或别名；
- 绝不创建或更新 `latest`；
- 若同一精确源码 SHA 已经以任一日标签发布，则跳过；
- 若目标日期标签属于另一 SHA，或既有镜像缺少可验证的来源 label，则明确失败，绝不覆盖；
- 同日内容冲突采用失败关闭策略，不追加 `.1` 后缀。

rolling 不是机械地比较“昨天的 main”与“今天的 main”。发布规划器会从 GHCR 读取所有日期 rolling 镜像的 `io.github.1catrt.source.sha` 和 `org.opencontainers.image.created`，选择最近一次发布的 rolling 镜像作为基线，再比较该基线提交到当前官方 main 之间的全部累积 Git tree 差异。因此，即使先累积多个 docs-only commit、之后才出现 runtime commit，仍会被检测并构建。

只有实际参与构建 `onecat`、`lib1cat_sm70.so` 或 thin 制品的输入变化才会触发构建：

- `crates/**`（工作区配置、锁文件、Rust 源码和依赖配置）；
- `csrc/sm70/**`（CMake 配置、运行库与 AOT SM70 内核）；
- `rust-toolchain.toml`；
- `LICENSE`、`LICENSES/**` 与 `NOTICE`（会进入 thin 制品和镜像）；
- 决定打包布局和校验和的 `tools/v2/package_release.sh`。

README、docs、benchmarks、CHANGELOG、上游 CI workflow、hygiene 检查脚本或其他不进入制品的脚本变化不会触发镜像更新。首次运行没有 rolling 基线，会发布初始 snapshot。当前 `main` SHA 已出现在任一 rolling 标签时会幂等跳过。tree 没有变化，或累积变化中没有任何上述构建输入时，也会跳过，不创建当天标签，也不推送任何内容。若累积变化包含构建输入且目标日期标签属于另一 SHA，仍按不可变标签冲突规则失败；即使当前累积 diff 只有 docs，同日冲突也会先被检测并失败。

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
- 上游 `LICENSE` 与 `NOTICE`，以及包内附带的 `LICENSES/Apache-2.0.txt`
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
  serve --model /models/example-model --host 0.0.0.0 --port 18000
```

若使用由 root 创建的宿主机目录作为 cache bind mount，请先修正目录所有权；推荐使用命名卷。镜像校验会检查 ELF64 x86-64、动态链接完整性、`onecat --version`、`--help`、`serve --help`、非 root UID、cache 可写性、健康检查与关键 label。

## 校验与来源 label

stable 在构建前交叉检查：

1. GitHub release 的 draft/prerelease 状态、精确官方标签与 Docker 标签语法；
2. 恰好一个 SM70 thin tarball 与一个精确匹配的附属文件，以及它们的 GitHub size 与 `sha256:` digest；
3. 下载后的 tarball 与 `.sha256` 资产分别匹配 GitHub digest 和大小元数据；
4. `.sha256` 只包含一行、名称精确匹配 tarball，并匹配 GitHub tarball digest；
5. 安全解包后，包内 `SHA256SUMS` 覆盖且精确匹配 `bin/onecat`、`lib/lib1cat_sm70.so`、`install.sh`、`LICENSE`、`NOTICE`，以及包内存在的 `LICENSES/Apache-2.0.txt`。

编译完成后，rolling 会验证附属 checksum 和相同的包内 `SHA256SUMS`；全新发布 Job 会再次验证下载的 artifact。两条路线都通过同一 Dockerfile 写入来源信息：

- `org.opencontainers.image.{title,description,version,revision,created,source,url,documentation,vendor,licenses,base.name,base.digest}`
- `io.github.1catrt.{channel,version,tag,source.sha,upstream.repository,upstream.ref,artifact.name,artifact.sha256,artifact.size,artifact.type,cuda.version,cuda.source.image,sm70.aot,platform,v100-hardware-validated}`

`org.opencontainers.image.licenses` 取自包内 `LICENSE` 声明的 SPDX 标识（未声明 SPDX 头的旧版 Apache 包记为 `Apache-2.0`）。

推送后，工作流通过 GHCR Registry API 回读每个目标标签的 manifest、config 与 labels，校验平台、用户、环境变量、健康检查、标签集合与 digest。rolling 还会验证发布前后的 `latest` digest 完全相同。

## 兼容性

本仓库使用独立 GitHub 仓库、workflow 和 GHCR 命名空间 `ghcr.io/dsyzayn/1catrt`。它不会修改、重命名、重定向或重新打标签旧仓库中的内容，也不会改变旧 GHCR 镜像路径。既有镜像拉取地址和标签语义保持不变；用户显式切换到新命名空间即可采用新打包方式。

本仓库不是 `1CatAI/1CatRT` 的官方发布仓库。stable 镜像是对官方 release 制品的可追溯容器封装；rolling 镜像是指定官方 `main` 提交的社区 snapshot。

## 本地检查

发布策略测试不依赖第三方 Python 包：

```bash
uv run python -m unittest discover -s tests -v
```

GitHub Actions workflow 应使用 `actionlint` 检查，shell 脚本应使用 ShellCheck 检查。真实发布必须在具备 Docker/GHCR 的 GitHub Actions 中完成。检查远端 manifest 不需要本地 Docker daemon，可使用 `scripts/registry.py` 或匿名 Registry API。
