# 1CatRT-docker

Community container packaging and automated publication for the NVIDIA Tesla V100 (SM70) build of 1CatRT. This repository acquires, verifies, builds, and publishes `linux/amd64` images without modifying the source code in [1CatAI/1CatRT](https://github.com/1CatAI/1CatRT).

All images are published to:

```text
ghcr.io/dsyzayn/1catrt
```

## Publication channels

Documentation languages: [简体中文](README.zh-CN.md) | [繁體中文](README.zh-TW.md).

### 1. Official stable

`Publish stable` polls official `1CatAI/1CatRT` Releases every day and accepts only releases that satisfy all of these conditions:

- the GitHub release has `draft=false` and `prerelease=false`;
- the official release provides exactly one `1catrt-VERSION-linux-x86_64-sm70-thin.tar.gz`, where the filename version is strict stable V2 `2.x.y`, and exactly one matching `.sha256` sidecar;
- both assets have complete GitHub `state`, `size`, and `digest` metadata, and the downloaded bytes match the GitHub-reported SHA-256 and size exactly.

The release tag and the package version are separate values. The package version comes from the tarball filename. Every published tag is copied from the official GitHub Release tag without adding or removing a prefix; tags such as `v2.0.0-a` and other official names are preserved. A selected tag must be valid Docker tag syntax. An invalid tag, `latest`, or a channel collision fails explicitly and is never renamed or overwritten.

`workflow_dispatch` may be left empty to select the newest eligible formal release by GitHub `published_at`, or it may receive an exact official release tag. For compatibility with existing automation, a legacy package version such as `2.0.0` (or `v2.0.0`) is also accepted when it uniquely identifies an eligible package. An exact official tag takes precedence, and an exact but ineligible tag fails instead of falling back to another release.

Stable tag policy:

| Tag | Meaning | Moving |
| --- | --- | --- |
| `v2.0.0-a` | Example immutable tag identical to the official GitHub Release tag | No |
| `latest` | Newest official stable release | Yes |

Stable never creates `2.0.0`, `2.0`, `2`, `stable`, or another invented version alias. Its only possible targets are the exact official release tag and `latest` when that release is the newest eligible formal release. A manual request for an older release never moves `latest` backwards. If the immutable official tag already exists, the workflow first verifies its source, version, artifact digest, labels, platform, user, environment, and health check, then preserves that digest; it never overwrites the tag. The three retired numeric aliases from the earlier policy have been removed. Post-push verification classifies every registry tag as an official Release tag, the stable `latest` alias, or a provenance-checked rolling date tag; other tags fail validation.

### 2. Rolling snapshots from official main

`Publish rolling snapshot` resolves the exact 40-character commit SHA of `1CatAI/1CatRT` `main` and reads `[workspace.package].version` from `crates/Cargo.toml` at that SHA as the package/binary version. The Docker date tag uses the newest official formal stable release version plus the date:

The date always uses `Asia/Shanghai` (UTC+08:00). For example:

```text
v2.0.0-20261218
```

The tag prefix therefore stays on the latest official stable series even when unreleased `main` already carries a bumped Cargo version (for example, tag `v2.0.0-20261222` built from a `2.0.1` package). Image labels `org.opencontainers.image.version` and `io.github.1catrt.version` report the actual package version, while `io.github.1catrt.tag` records the tag.

Rolling tag policy:

- each successful build publishes one immutable dated tag and no moving alias;
- it never creates `nightly`, `v2-nightly`, or `nightly-COMMIT_SHA` tags or aliases;
- it never creates or updates `latest`;
- if the exact source SHA has already been published under any dated tag, the run is skipped;
- if the target date tag belongs to a different SHA, or an existing image has no verifiable provenance label, the run fails explicitly instead of overwriting;
- a same-day content collision fails closed; no `.1` suffix is added.

Rolling is not a mechanical comparison of yesterday's `main` with today's `main`. The publication planner reads `io.github.1catrt.source.sha` and `org.opencontainers.image.created` from every dated rolling image in GHCR, selects the most recently published rolling image as the baseline, and compares the complete accumulated Git tree difference from that baseline commit to current official `main`. Consequently, multiple docs-only commits followed later by a runtime commit are still detected and built.

Only changes to inputs that actually participate in building `onecat`, `lib1cat_sm70.so`, or the thin package trigger a build:

- `crates/**` (workspace configuration, lockfile, Rust source, and dependency configuration);
- `csrc/sm70/**` (CMake configuration, runtime library, and AOT SM70 kernels);
- `rust-toolchain.toml`;
- `LICENSE`, `LICENSES/**`, and `NOTICE` (included in the thin package and image);
- `tools/v2/package_release.sh`, which determines the packaged layout and checksums.

Changes to README files, docs, benchmarks, CHANGELOG, upstream CI workflows, hygiene-check scripts, or other scripts that do not enter the artifact do not trigger an image update. The first run has no rolling baseline and publishes an initial snapshot. A current `main` SHA already present on any rolling tag is skipped idempotently. An unchanged tree, or accumulated changes containing none of the build inputs above, is also skipped without creating that day's tag or pushing anything. If accumulated changes do contain a build input and the target date tag belongs to another SHA, the immutable-tag collision rule still fails the run. A same-day collision is detected even when the current cumulative diff is docs-only.

The rolling image label `io.github.1catrt.v100-hardware-validated=false` is explicit. A rolling snapshot comes from `main` before it is published as stable. It passes compilation, ELF/dependency/version/CLI checks, and container-structure smoke tests, but it has not been validated on a physical V100. The stable container is also not GPU-hardware-tested by this repository's CI; its source and official-artifact identity are established by the official release and verification chain.

## Schedules

Both publication workflows configure a daily cron and `workflow_dispatch`:

| Workflow | Cron (UTC) | Asia/Shanghai |
| --- | --- | --- |
| stable | `17 2 * * *` | Daily 10:17 |
| rolling | `47 3 * * *` | Daily 11:47 |

GitHub Actions scheduling can be delayed. A cron entry proves that daily scheduling is configured; it does not mean GitHub will trigger exactly on the minute. `workflow_dispatch` follows the same resolution, validation, build, and publication path as cron.

## Rolling build and publication isolation

The rolling route has three jobs:

1. `plan` resolves official `main`, its exact SHA, version, dated tag, GHCR rolling baseline, and accumulated build-input changes; it also records the `latest` digest before rolling publication.
2. `build` runs CMake/Ninja AOT SM70 and the locked Rust release build inside the CUDA 12.8 devel container on a standard GitHub-hosted `ubuntu-22.04` runner, checks ABI, ELF hygiene, AOT `sm_70`, and PTX zero-spill, then uploads a small thin artifact.
3. `publish` downloads that artifact on a fresh standard runner, constructs the image with exactly the same Dockerfile and layout as stable, runs smoke tests, pushes only the immutable dated tag, and verifies that `latest` has exactly the digest recorded during planning.

The devel container used by the compile job is pinned to:

```text
nvidia/cuda:12.8.0-devel-ubuntu22.04@sha256:54f18e2a8e1b3d03f77b9a6dc905533da46ac93a5513f10e8ba8e560db9fa5ab
```

The final image base is the digest-pinned minimal Ubuntu 22.04 image:

```text
ubuntu:22.04@sha256:f8094bc50f643efc04935a4bc01e4050c7e117cfaefc6653c8215aa876f7762f
```

`onecat` does not require the CUDA toolkit, compiler, or NVIDIA driver, but the thin artifact dynamically links `libcudart.so.12`, `libcublas.so.12`, and `libcublasLt.so.12`. The Dockerfile therefore uses the following exact CUDA runtime image only as a library-source stage and copies only those three runtime libraries and their same-version files into the minimal Ubuntu final stage:

```text
nvidia/cuda:12.8.0-runtime-ubuntu22.04@sha256:a5dc56795348ea8fe46305612afaf7f9882cb438b08a582d4e5bd762369d7922
```

The final stage installs no apt packages, curl, or compiler toolchain. Its health check uses the Ubuntu-provided bash `/dev/tcp` feature to request `/health` directly. This minimization does not change GPU kernels or throughput, but it reduces final image size, pull volume, and container startup overhead. The Dockerfile and publication jobs use `linux/amd64` only.

## Image contents and execution

The image contains no Python, PyTorch, Triton JIT, or compiler toolchain. It contains only:

- `/usr/local/bin/onecat`
- `/usr/local/lib/lib1cat_sm70.so`
- the three required CUDA runtime shared libraries
- upstream `LICENSE` and `NOTICE`, plus `LICENSES/Apache-2.0.txt` when included in the package
- `/usr/local/share/1catrt/provenance.json`

The default user is `onecat:onecat` (UID/GID 1000). `/var/cache/onecat` and `/var/cache/onecat/packs` are owned by that user and writable; `/models` is the model mount point. The image sets:

```text
LD_LIBRARY_PATH=/usr/local/lib
ONECAT_BACKEND_LIB_DIR=/usr/local/lib
ONECAT_CACHE_DIR=/var/cache/onecat/packs
```

The image exposes `18000/tcp` and has a Docker `HEALTHCHECK` that requests `http://127.0.0.1:18000/health` through bash `/dev/tcp`. Its default `ENTRYPOINT` is `onecat` and its default command is `doctor`. Override the command to serve:

```bash
docker run --rm --gpus all \
  -p 18000:18000 \
  -v /path/to/models:/models \
  -v onecat-cache:/var/cache/onecat \
  ghcr.io/dsyzayn/1catrt:latest \
  serve --model /models/example-model --host 0.0.0.0 --port 18000
```

If a host directory created by root is used as a cache bind mount, correct its ownership first; a named volume is recommended. Image validation checks ELF64 x86-64, dynamic-link completeness, `onecat --version`, `--help`, `serve --help`, a non-root UID, cache writability, the health check, and key labels.

## Verification and provenance labels

Before building stable, the workflow cross-checks:

1. GitHub release draft/prerelease status, the exact official tag, and Docker tag syntax;
2. that exactly one SM70 thin tarball and one matching sidecar exist, plus their GitHub sizes and `sha256:` digests;
3. the downloaded tarball and `.sha256` asset independently against GitHub digest and size metadata;
4. that `.sha256` contains one line, names the exact tarball, and matches the GitHub tarball digest;
5. after safe extraction, that the package `SHA256SUMS` covers and exactly matches `bin/onecat`, `lib/lib1cat_sm70.so`, `install.sh`, `LICENSE`, and `NOTICE`, plus `LICENSES/Apache-2.0.txt` when present in the package.

After compilation, rolling verifies the sidecar checksum and the same internal `SHA256SUMS`; the fresh publication job verifies the downloaded artifact again. Both routes write provenance through the same Dockerfile:

- `org.opencontainers.image.{title,description,version,revision,created,source,url,documentation,vendor,licenses,base.name,base.digest}`
- `io.github.1catrt.{channel,version,tag,source.sha,upstream.repository,upstream.ref,artifact.name,artifact.sha256,artifact.size,artifact.type,cuda.version,cuda.source.image,sm70.aot,platform,v100-hardware-validated}`

`org.opencontainers.image.licenses` is set from the SPDX identifier declared in the package `LICENSE` (`Apache-2.0` for older Apache packages without an SPDX header).

After push, the workflow reads each target tag's manifest, config, and labels back from the GHCR Registry API and verifies platform, user, environment, health check, tag set, and digest. Rolling also verifies that the `latest` digest before and after publication is identical.

## Compatibility

This repository uses a separate GitHub repository, workflows, and GHCR namespace `ghcr.io/dsyzayn/1catrt`. It does not modify, rename, redirect, or retag content in legacy repositories and does not change legacy GHCR image paths. Existing image pull addresses and tag semantics remain unchanged; users opt into the new packaging path by explicitly switching to the new namespace.

This is not an official `1CatAI/1CatRT` release repository. Stable images are traceable container packaging of official release artifacts; rolling images are community snapshots of exact official `main` commits.

## Local checks

Release-policy tests require no third-party Python packages:

```bash
uv run python -m unittest discover -s tests -v
```

GitHub Actions workflows should be checked with `actionlint` and the shell scripts with ShellCheck. Real publication must run in GitHub Actions with Docker/GHCR. A local Docker daemon is not required to inspect remote manifests; use `scripts/registry.py` or the anonymous Registry API.
