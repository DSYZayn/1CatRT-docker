# 1CatRT-docker

面向 NVIDIA Tesla V100（SM70）的 1CatRT 社区容器打包与自动发布仓库。本仓库只负责获取、校验、构建和发布 `linux/amd64` 镜像，不修改 [1CatAI/1CatRT](https://github.com/1CatAI/1CatRT) 源码。

镜像统一发布到：

```text
ghcr.io/dsyzayn/1catrt
```

## 发布通道

### 1. 官方 stable

`Publish stable` 每天轮询官方 `1CatAI/1CatRT` Releases，只接受同时满足以下条件的版本：

- GitHub release 的 `draft=false` 且 `prerelease=false`；
- 标签严格匹配 `v2.x.y`，其中 `x`、`y` 是无前导零的十进制非负整数；
- 官方 release 同时提供
  `1catrt-<version>-linux-x86_64-sm70-thin.tar.gz` 和对应 `.sha256`；
- 两个资产的 GitHub asset `state`、`size`、`digest` 完整，且下载内容与 GitHub 报告的 SHA-256、大小完全一致。

`workflow_dispatch` 可留空以选择最新官方 stable，也可指定 `2.x.y` 或 `v2.x.y`。指定版本同样必须存在于官方非 draft、非 prerelease Releases 中。

stable 标签规则：

| 标签 | 含义 | 是否移动 |
| --- | --- | --- |
| `v2.0.0` | 与官方 GitHub Release 完全一致的不可变标签 | 否 |
| `latest` | 最新官方 stable | 是 |

stable 不创建 `2.0.0`、`2.0`、`2` 等任何自造版本别名；一般形式只有官方 `vX.Y.Z` 与绑定最新官方 stable 的 `latest`。`latest` 只前进，不回退。例如手动重发较旧的 `v2.0.0` 时，只检查/保留其官方标签，不会把 `latest` 指回旧版本。若官方标签已存在，工作流不会覆盖它；它只会把 `latest` 通过 Registry API 字节级重定向到既有 manifest digest。旧策略曾创建的纯数字别名已通过 GitHub Packages API 清理，推送后校验会拒绝任何残留。

### 2. 官方 main 的 rolling snapshot

`Publish rolling snapshot` 每天从 `1CatAI/1CatRT` 的 `main` 解析精确的 40 位提交 SHA，在该 SHA 上读取 `crates/Cargo.toml` 的 `[workspace.package].version`，并生成：

```text
v<version>-<YYYYMMDD>
```

日期固定按 `Asia/Shanghai`（UTC+08:00）计算。例如：

```text
v2.0.0-20261218
```

rolling 标签规则：

- 每次成功构建只发布一个日期标签，该标签不可变，不附带任何移动别名；
- 不创建 `nightly`、`v2-nightly` 或 `nightly-<sha>` 标签或别名；
- 不创建也不更新 `latest`；
- 若同一精确提交 SHA 已经以任一日期标签发布，则跳过，不重复构建；
- 若目标日期标签已存在且属于不同 SHA，或已有镜像没有可验证的来源标签，则明确失败，绝不覆盖；
- 同一天内容冲突时采用失败策略，不追加 `.1` 后缀。

rolling 不是机械比较“昨天与今天的 main”。发布计划会从 GHCR 读取所有日期标签的 OCI
`io.github.1catrt.source.sha` 与 `org.opencontainers.image.created`，选择最近一次成功发布的 rolling 镜像作为基线，再比较该基线提交树与当前官方 main 提交树之间的全部累积变化。因此即使先累积多个 docs-only commit、之后才出现 runtime commit，仍会检测到并构建。

只有下列真实参与 `onecat`、`lib1cat_sm70.so` 或 thin 制品打包的输入变化才会触发构建：

- `crates/**`（工作区、锁文件、Rust 源码与依赖配置）；
- `csrc/sm70/**`（CMake 配置、运行库与 AOT SM70 内核）；
- `rust-toolchain.toml`；
- `LICENSE`、`NOTICE`（打包进 thin 制品和镜像）；
- 上游 V2 构建实际调用的 `tools/v2/check_v2_hygiene.sh` 与 `tools/v2/package_release.sh`。

README、docs、benchmarks、CHANGELOG、上游 CI workflow 或其他不进入构建/打包的脚本变化不会触发镜像更新。无 rolling 基线时首次发布；当前 main SHA 已出现在任一 rolling 标签时幂等跳过；tree 无变化或累积变化中没有任何上述构建输入时也跳过，不创建当天标签、不推送。若累积变化包含构建输入且目标日期标签属于另一 SHA，仍按不可覆盖规则失败。

rolling 镜像的 OCI label 明确写入
`io.github.1catrt.v100-hardware-validated=false`。滚动快照来自尚未发布为 stable 的 `main`，只完成编译、ELF/依赖/版本/CLI 与容器结构 smoke test，**未经 V100 实机验证**。stable 容器同样未在本仓库 CI 中进行 GPU 硬件测试；stable 的源码与官方制品身份由官方 release 和校验链确定。

## 调度

两个工作流都同时配置每日 cron 和 `workflow_dispatch`：

| 工作流 | Cron（UTC） | 北京时间 |
| --- | --- | --- |
| stable | `17 2 * * *` | 每日 10:17 |
| rolling | `47 3 * * *` | 每日 11:47 |

GitHub Actions 的定时队列可能延迟，cron 表示已启用的每日调度配置，不代表 GitHub 会在整点自然触发。`workflow_dispatch` 走与 cron 相同的解析、校验、构建和发布路径。

## rolling 构建与发布隔离

rolling 路线分为三个 Job：

1. `plan`：解析官方 `main` 的精确 SHA、版本、日期标签和 GHCR rolling 基线；比较基线到 main 的累积 tree diff，判断是否真的存在构建输入变化，并记录 rolling 开始前的 `latest` digest。
2. `build`：在标准 GitHub-hosted `ubuntu-22.04` Runner 的 CUDA 12.8 devel 容器中运行 CMake/Ninja AOT SM70 与锁定依赖的 Rust release 构建，检查 ABI、ELF hygiene、AOT `sm_70` 和 PTX zero-spill，并上传 thin 小制品。
3. `publish`：在一个全新标准 Runner 下载小制品，使用与 stable 完全相同的 Dockerfile 和目录布局构建镜像、执行 smoke test、推送唯一的日期标签，并核对 `latest` 的 digest 与 plan 阶段记录完全一致。

编译 Job 使用的 devel 容器固定为：

```text
nvidia/cuda:12.8.0-devel-ubuntu22.04@sha256:54f18e2a8e1b3d03f77b9a6dc905533da46ac93a5513f10e8ba8e560db9fa5ab
```

最终镜像的 base 是精确固定 digest 的最小 Ubuntu 22.04：

```text
ubuntu:22.04@sha256:f8094bc50f643efc04935a4bc01e4050c7e117cfaefc6653c8215aa876f7762f
```

`onecat` 不需要 CUDA toolkit、编译器或 NVIDIA 驱动，但 thin 制品动态依赖 `libcudart.so.12`、`libcublas.so.12`、`libcublasLt.so.12`。Dockerfile 因此把下列精确固定的 CUDA runtime 镜像只作为取库阶段，只复制这三个运行库及其同版本文件到最小 Ubuntu 最终阶段：

```text
nvidia/cuda:12.8.0-runtime-ubuntu22.04@sha256:a5dc56795348ea8fe46305612afaf7f9882cb438b08a582d4e5bd762369d7922
```

最终阶段不安装 apt 包、curl 或编译工具链；健康检查使用 Ubuntu 自带 bash 的 `/dev/tcp` 直接请求 `/health`。这种最小化不会改变 GPU 计算内核或吞吐，但能减少最终镜像体积、拉取量和容器启动开销。Dockerfile 同时使用 `--platform=linux/amd64`；发布 Job 也只构建和推送 `linux/amd64` manifest。

## 镜像内容与运行

镜像不包含 Python、PyTorch、Triton JIT 或编译工具链，只包含：

- `/usr/local/bin/onecat`
- `/usr/local/lib/lib1cat_sm70.so`
- 上游 `LICENSE`、`NOTICE`
- `/usr/local/share/1catrt/provenance.json`

默认用户为 `onecat:onecat`（UID/GID 1000）。`/var/cache/onecat` 和 `/var/cache/onecat/packs` 归该用户所有且可写，`/models` 为模型挂载点。镜像设置：

```text
LD_LIBRARY_PATH=/usr/local/lib
ONECAT_BACKEND_LIB_DIR=/usr/local/lib
ONECAT_CACHE_DIR=/var/cache/onecat/packs
```

镜像暴露 `18000/tcp`，内置通过 bash `/dev/tcp` 请求 `http://127.0.0.1:18000/health` 的 Docker `HEALTHCHECK`。默认 `ENTRYPOINT` 为 `onecat`，默认命令为 `doctor`。运行服务时覆盖命令，例如：

```bash
docker run --rm --gpus all \
  -p 18000:18000 \
  -v /path/to/models:/models \
  -v onecat-cache:/var/cache/onecat \
  ghcr.io/dsyzayn/1catrt:latest \
  serve --model /models/<model> --host 0.0.0.0 --port 18000
```

若使用 root 创建的宿主机目录作为 cache bind mount，需要先修正目录所有权；更推荐使用命名卷。镜像会校验 ELF64 x86-64、动态链接完整性、`onecat --version`、`--help`、`serve --help`、非 root UID、cache 可写、健康检查和关键 label。

## 校验与来源 label

stable 在构建前交叉验证：

1. GitHub release 的 draft/prerelease 状态与严格 `v2.x.y` 标签；
2. 资产名称、GitHub asset size 与 GitHub asset `sha256:` digest；
3. 下载后的 tarball 和 `.sha256` 资产分别与 GitHub digest/size 一致；
4. `.sha256` 只包含一行，文件名与 tarball 完全一致，摘要与 GitHub tarball digest 一致；
5. 安全解包后，包内 `SHA256SUMS` 覆盖且精确匹配 `bin/onecat`、`lib/lib1cat_sm70.so`、`install.sh`、`LICENSE`、`NOTICE`。

rolling 在编译后验证 sidecar checksum 和同一包内 `SHA256SUMS`，最终 Job 再独立验证一次。两种通道都通过同一 Dockerfile 写入以下来源与构建信息：

- `org.opencontainers.image.{title,description,version,revision,created,source,url,documentation,vendor,licenses,base.name,base.digest}`
- `io.github.1catrt.{channel,version,tag,source.sha,upstream.repository,upstream.ref,artifact.name,artifact.sha256,artifact.size,artifact.type,cuda.version,cuda.source.image,sm70.aot,platform,v100-hardware-validated}`

推送后，工作流通过 GHCR Registry API 重新读取每个目标标签的 manifest、config 与 labels，核对平台、用户、环境变量、healthcheck、标签集合和 digest；rolling 还会核对 `latest` 前后 digest 相同。

## 兼容性

本仓库使用独立 GitHub 仓库、工作流和 GHCR 命名空间 `ghcr.io/dsyzayn/1catrt`。它不会修改、重命名、重定向或重新打标签旧仓库中的内容，也不会改动旧 GHCR 镜像路径。旧镜像的拉取地址和标签语义保持不变；需要新打包方式时显式改用新命名空间。

本仓库不是 `1CatAI/1CatRT` 的官方发布仓库；stable 镜像是对官方 release 制品的可追溯容器封装，rolling 镜像是对官方 `main` 精确提交的社区快照。

## 本地检查

发布策略测试不依赖第三方 Python 包：

```bash
python -m unittest discover -s tests -v
```

GitHub Actions 工作流应使用 `actionlint` 检查。真实发布只能由 GitHub Actions 中的 Docker/GHCR 环境完成；本地无需运行 Docker daemon，可使用 `scripts/registry.py` 或匿名 Registry API 检查远端 manifest。
