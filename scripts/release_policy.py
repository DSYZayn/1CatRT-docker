#!/usr/bin/env python3
"""Pure release-selection, tagging, and checksum policy for 1CatRT-docker."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from typing import Any, Iterable, Mapping

STABLE_VERSION_RE = re.compile(r"^(?P<major>2)\.(?P<minor>0|[1-9]\d*)\.(?P<patch>0|[1-9]\d*)$")
STABLE_TAG_RE = re.compile(r"^v(?P<version>2\.(?:0|[1-9]\d*)\.(?:0|[1-9]\d*))$")
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
SHANGHAI_TZ = timezone(timedelta(hours=8), name="Asia/Shanghai")
FORBIDDEN_ROLLING_WORDS = ("nightly",)
ROLLING_BUILD_INPUT_FILES = {
    "LICENSE",
    "NOTICE",
    "rust-toolchain.toml",
    "tools/v2/check_v2_hygiene.sh",
    "tools/v2/package_release.sh",
}
ROLLING_BUILD_INPUT_PREFIXES = (
    "crates/",
    "csrc/sm70/",
)


@dataclass(frozen=True, order=True)
class Version:
    major: int
    minor: int
    patch: int

    def __str__(self) -> str:
        return f"{self.major}.{self.minor}.{self.patch}"


@dataclass(frozen=True)
class StableRelease:
    tag: str
    version: Version
    draft: bool
    prerelease: bool


def parse_stable_version(value: str) -> Version:
    """Parse a strict stable V2 version, accepting an optional leading ``v``."""
    candidate = value.strip()
    if candidate.startswith("v"):
        candidate = candidate[1:]
    match = STABLE_VERSION_RE.fullmatch(candidate)
    if not match:
        raise ValueError(f"expected a stable V2 version matching 2.x.y, got {value!r}")
    return Version(
        major=int(match.group("major")),
        minor=int(match.group("minor")),
        patch=int(match.group("patch")),
    )


def parse_stable_tag(tag: str) -> Version | None:
    match = STABLE_TAG_RE.fullmatch(tag)
    if not match:
        return None
    return parse_stable_version(match.group("version"))


def eligible_stable_releases(releases: Iterable[Mapping[str, Any]]) -> list[StableRelease]:
    """Return non-draft, non-prerelease official V2 stable releases only."""
    eligible: list[StableRelease] = []
    for release in releases:
        if release.get("draft") is not False or release.get("prerelease") is not False:
            continue
        tag = release.get("tag_name")
        if not isinstance(tag, str):
            continue
        version = parse_stable_tag(tag)
        if version is None:
            continue
        eligible.append(
            StableRelease(
                tag=tag,
                version=version,
                draft=False,
                prerelease=False,
            )
        )
    return sorted(eligible, key=lambda item: item.version, reverse=True)


def select_latest_stable(releases: Iterable[Mapping[str, Any]]) -> StableRelease:
    eligible = eligible_stable_releases(releases)
    if not eligible:
        raise ValueError("no eligible official non-draft, non-prerelease v2.x.y release found")
    return eligible[0]


def stable_tags(version: Version, releases: Iterable[Mapping[str, Any]]) -> dict[str, list[str]]:
    """Use the exact official release tag and, only for newest stable, latest."""
    eligible = eligible_stable_releases(releases)
    if version not in {item.version for item in eligible}:
        raise ValueError(f"{version} is not an eligible official stable release")

    aliases = ["latest"] if version == eligible[0].version else []
    immutable = [f"v{version}"]
    return {
        "immutable": immutable,
        "aliases": aliases,
        "targets": immutable + aliases,
    }


def shanghai_date(now_utc: datetime) -> str:
    if now_utc.tzinfo is None:
        raise ValueError("now_utc must be timezone-aware")
    return now_utc.astimezone(SHANGHAI_TZ).date().strftime("%Y%m%d")


def rolling_tag(version: Version, date_yyyymmdd: str) -> str:
    try:
        date(int(date_yyyymmdd[0:4]), int(date_yyyymmdd[4:6]), int(date_yyyymmdd[6:8]))
    except (ValueError, IndexError) as exc:
        raise ValueError(f"invalid Asia/Shanghai date {date_yyyymmdd!r}; expected YYYYMMDD") from exc
    if not re.fullmatch(r"\d{8}", date_yyyymmdd):
        raise ValueError(f"invalid Asia/Shanghai date {date_yyyymmdd!r}; expected YYYYMMDD")
    tag = f"v{version}-{date_yyyymmdd}"
    if any(word in tag.lower() for word in FORBIDDEN_ROLLING_WORDS):
        raise ValueError(f"forbidden rolling tag {tag!r}")
    return tag


def rolling_tags(version: Version, date_yyyymmdd: str) -> list[str]:
    """Rolling snapshots have one immutable dated tag and no moving alias."""
    return [rolling_tag(version, date_yyyymmdd)]


def is_runtime_build_input(path: str) -> bool:
    """Return whether an upstream path can change onecat or lib1cat_sm70 packaging."""
    normalized = path.replace("\\", "/")
    if normalized.startswith("/") or ".." in normalized.split("/"):
        raise ValueError(f"unsafe repository-relative path {path!r}")
    return normalized in ROLLING_BUILD_INPUT_FILES or normalized.startswith(
        ROLLING_BUILD_INPUT_PREFIXES
    )


def relevant_build_inputs(paths: Iterable[str]) -> list[str]:
    return sorted({path for path in paths if is_runtime_build_input(path)})


def rolling_change_requires_build(
    baseline_source_sha: str | None,
    source_sha: str,
    changed_paths: Iterable[str],
) -> bool:
    """Decide from the last published rolling SHA, never from yesterday's main."""
    if baseline_source_sha is None:
        return True
    if baseline_source_sha == source_sha:
        return False
    return bool(relevant_build_inputs(changed_paths))


def decide_rolling(
    source_sha: str,
    desired_tag: str,
    existing_source_tags: Iterable[str],
    desired_tag_source_sha: str | None,
    desired_tag_present: bool | None = None,
) -> str:
    """Return publish/skip_existing_sha, or raise for a same-date content collision."""
    existing = sorted(set(existing_source_tags))
    if existing:
        return "skip_existing_sha"
    if desired_tag_present is None:
        desired_tag_present = desired_tag_source_sha is not None
    if desired_tag_present and desired_tag_source_sha != source_sha:
        owner = desired_tag_source_sha or "an image without source provenance"
        raise ValueError(
            f"rolling tag collision: {desired_tag} already contains {owner}, "
            f"not source {source_sha}; refusing to overwrite it"
        )
    return "publish"


def normalize_sha256(value: str) -> str:
    digest = value.strip().lower()
    if digest.startswith("sha256:"):
        digest = digest.removeprefix("sha256:")
    if not SHA256_RE.fullmatch(digest):
        raise ValueError(f"invalid SHA-256 digest {value!r}")
    return digest


def validate_asset_metadata(
    asset: Mapping[str, Any],
    expected_name: str,
    *,
    require_uploaded: bool = True,
) -> dict[str, Any]:
    if asset.get("name") != expected_name:
        raise ValueError(f"asset name mismatch: expected {expected_name!r}, got {asset.get('name')!r}")
    if require_uploaded and asset.get("state") != "uploaded":
        raise ValueError(f"{expected_name}: asset state is not uploaded")
    size = asset.get("size")
    if not isinstance(size, int) or size <= 0:
        raise ValueError(f"{expected_name}: invalid GitHub asset size {size!r}")
    digest = asset.get("digest")
    if not isinstance(digest, str) or not digest.startswith("sha256:"):
        raise ValueError(f"{expected_name}: GitHub asset digest is missing or not SHA-256")
    sha256 = normalize_sha256(digest)
    url = asset.get("browser_download_url")
    if not isinstance(url, str) or not url.startswith("https://github.com/"):
        raise ValueError(f"{expected_name}: unexpected browser_download_url {url!r}")
    return {
        "name": expected_name,
        "size": size,
        "digest": f"sha256:{sha256}",
        "sha256": sha256,
        "url": url,
    }


def parse_sha256_file(text: str, expected_name: str) -> str:
    """Parse the one-line sha256sum format and require the exact asset basename."""
    match = re.fullmatch(r"([0-9A-Fa-f]{64}) [ *]([^\r\n]+)\r?\n?", text)
    if not match:
        raise ValueError("checksum file must contain exactly one sha256sum-format line")
    digest, filename = match.groups()
    if filename != expected_name:
        raise ValueError(
            f"checksum file names {filename!r}, expected exact asset name {expected_name!r}"
        )
    return normalize_sha256(digest)


def parse_sha256sums(text: str) -> dict[str, str]:
    """Parse a multi-file SHA256SUMS manifest with safe relative file names."""
    result: dict[str, str] = {}
    for line_number, line in enumerate(text.splitlines(), start=1):
        if not line.strip():
            continue
        match = re.fullmatch(r"([0-9A-Fa-f]{64}) [ *](.+)", line)
        if not match:
            raise ValueError(f"invalid SHA256SUMS line {line_number}")
        digest, filename = match.groups()
        if filename.startswith("/") or ".." in filename.replace("\\", "/").split("/"):
            raise ValueError(f"unsafe SHA256SUMS path {filename!r}")
        if filename in result:
            raise ValueError(f"duplicate SHA256SUMS path {filename!r}")
        result[filename] = normalize_sha256(digest)
    if not result:
        raise ValueError("empty SHA256SUMS manifest")
    return result


def extract_workspace_version(cargo_toml: str) -> Version:
    """Read ``[workspace.package].version`` from the upstream Cargo manifest."""
    in_workspace_package = False
    for raw_line in cargo_toml.splitlines():
        line = raw_line.split("#", 1)[0].strip()
        if not line:
            continue
        if line.startswith("[") and line.endswith("]"):
            in_workspace_package = line == "[workspace.package]"
            continue
        if in_workspace_package:
            match = re.fullmatch(r'version\s*=\s*"([^"]+)"', line)
            if match:
                return parse_stable_version(match.group(1))
    raise ValueError("crates/Cargo.toml has no strict stable V2 [workspace.package].version")
