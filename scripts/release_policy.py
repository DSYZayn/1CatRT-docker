#!/usr/bin/env python3
"""Pure release-selection, tagging, and checksum policy for 1CatRT-docker."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from typing import Any, Iterable, Mapping

STABLE_VERSION_RE = re.compile(r"^(?P<major>2)\.(?P<minor>0|[1-9]\d*)\.(?P<patch>0|[1-9]\d*)$")
THIN_ASSET_RE = re.compile(
    r"^1catrt-(?P<version>[A-Za-z0-9][A-Za-z0-9._+-]*)-"
    r"linux-x86_64-sm70-thin\.tar\.gz$"
)
DOCKER_TAG_RE = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.-]{0,127}$")
ROLLING_TAG_RE = re.compile(r"^v\d+\.\d+\.\d+-(\d{8})$")
NUMERIC_ALIAS_RE = re.compile(r"^\d+(?:\.\d+){0,2}$")
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
SHANGHAI_TZ = timezone(timedelta(hours=8), name="Asia/Shanghai")
FORBIDDEN_ROLLING_WORDS = ("nightly",)
ROLLING_BUILD_INPUT_FILES = {
    "LICENSE",
    "NOTICE",
    "rust-toolchain.toml",
    "tools/v2/package_release.sh",
}
ROLLING_BUILD_INPUT_PREFIXES = (
    "crates/",
    "csrc/sm70/",
    "LICENSES/",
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
    artifact_version: str
    published_at: datetime
    tarball: dict[str, Any]
    checksum: dict[str, Any]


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


def parse_stable_release(release: Mapping[str, Any]) -> StableRelease:
    """Validate one formal release and its unique, verifiable thin artifact."""
    if release.get("draft") is not False or release.get("prerelease") is not False:
        raise ValueError("release is not a non-draft, non-prerelease formal release")
    tag = release.get("tag_name")
    if not isinstance(tag, str) or not tag:
        raise ValueError("release has no string tag name")
    assets = release.get("assets")
    if not isinstance(assets, list):
        raise ValueError("release assets are not a list")
    asset_mappings = [asset for asset in assets if isinstance(asset, Mapping)]
    thin_assets = [
        (asset, match)
        for asset in asset_mappings
        if isinstance(asset.get("name"), str)
        for match in [THIN_ASSET_RE.fullmatch(asset["name"])]
        if match is not None
    ]
    if len(thin_assets) != 1:
        raise ValueError(f"release has {len(thin_assets)} SM70 thin tarballs; expected exactly one")
    tarball_raw, match = thin_assets[0]
    artifact_version = match.group("version")
    parse_stable_version(artifact_version)
    tarball_name = match.group(0)
    checksum_name = f"{tarball_name}.sha256"
    checksum_assets = [
        asset for asset in asset_mappings if asset.get("name") == checksum_name
    ]
    if len(checksum_assets) != 1:
        raise ValueError(
            f"release has {len(checksum_assets)} sidecars for {tarball_name}; expected exactly one"
        )
    tarball = validate_asset_metadata(tarball_raw, tarball_name)
    checksum = validate_asset_metadata(checksum_assets[0], checksum_name)
    published_at = release.get("published_at")
    if not isinstance(published_at, str):
        raise ValueError("release has no published_at timestamp")
    try:
        published = datetime.fromisoformat(published_at.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError("release has an invalid published_at timestamp") from exc
    if published.tzinfo is None:
        raise ValueError("release published_at timestamp has no timezone")
    return StableRelease(
        tag=tag,
        artifact_version=artifact_version,
        published_at=published.astimezone(timezone.utc),
        tarball=tarball,
        checksum=checksum,
    )


def eligible_stable_releases(releases: Iterable[Mapping[str, Any]]) -> list[StableRelease]:
    """Return official formal releases carrying one verifiable V2 thin package."""
    eligible: list[StableRelease] = []
    for release in releases:
        try:
            eligible.append(parse_stable_release(release))
        except ValueError:
            continue
    return sorted(eligible, key=lambda item: (item.published_at, item.tag), reverse=True)


def select_latest_stable(releases: Iterable[Mapping[str, Any]]) -> StableRelease:
    eligible = eligible_stable_releases(releases)
    if not eligible:
        raise ValueError("no eligible official non-draft, non-prerelease V2 release found")
    return eligible[0]


def rolling_tag_version(releases: Iterable[Mapping[str, Any]]) -> Version:
    """Rolling tag prefix tracks the latest official stable release, not unreleased main."""
    return parse_stable_version(select_latest_stable(releases).artifact_version)


def resolve_requested_stable(
    releases: Iterable[Mapping[str, Any]],
    requested: str,
) -> StableRelease:
    """Prefer an exact official tag and retain legacy package-version input."""
    release_list = list(releases)
    eligible = eligible_stable_releases(release_list)
    if not eligible:
        raise ValueError("no eligible official non-draft, non-prerelease V2 release found")
    if not requested:
        return eligible[0]

    exact = [
        release
        for release in release_list
        if release.get("tag_name") == requested
    ]
    if exact:
        if len(exact) != 1:
            raise ValueError(f"requested release tag {requested!r} is duplicated in the API")
        try:
            return parse_stable_release(exact[0])
        except ValueError as exc:
            raise ValueError(
                f"requested official release tag {requested!r} is not eligible: {exc}"
            ) from exc

    try:
        legacy_version = str(parse_stable_version(requested))
    except ValueError as exc:
        raise ValueError(
            f"{requested!r} is neither an official release tag nor a legacy 2.x.y package version"
        ) from exc
    matches = [item for item in eligible if item.artifact_version == legacy_version]
    if not matches:
        raise ValueError(
            f"legacy version {requested!r} matches no eligible official release package"
        )
    if len(matches) != 1:
        raise ValueError(
            f"legacy version {requested!r} matches multiple official release tags; "
            "specify the exact release tag"
        )
    return matches[0]


def validate_docker_tag(tag: str) -> str:
    if not isinstance(tag, str) or not DOCKER_TAG_RE.fullmatch(tag):
        raise ValueError(
            f"official release tag {tag!r} is not a valid Docker tag; refusing to rename it"
        )
    return tag


def stable_tags(release_tag: str, releases: Iterable[Mapping[str, Any]]) -> dict[str, list[str]]:
    """Preserve the exact official tag and add only latest for the newest stable."""
    validate_docker_tag(release_tag)
    if release_tag == "latest":
        raise ValueError(
            "official release tag 'latest' conflicts with the moving stable alias"
        )
    eligible = eligible_stable_releases(releases)
    if release_tag not in {item.tag for item in eligible}:
        raise ValueError(f"{release_tag!r} is not an eligible official stable release")

    aliases = ["latest"] if release_tag == eligible[0].tag else []
    immutable = [release_tag]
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


def is_valid_rolling_tag(tag: str) -> bool:
    match = ROLLING_TAG_RE.fullmatch(tag)
    if not match:
        return False
    try:
        date(
            int(match.group(1)[0:4]),
            int(match.group(1)[4:6]),
            int(match.group(1)[6:8]),
        )
    except ValueError:
        return False
    return True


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


def official_release_tags(releases: Iterable[Mapping[str, Any]]) -> set[str]:
    """Return every publicly published official release tag, including prereleases."""
    result: set[str] = set()
    for release in releases:
        tag = release.get("tag_name")
        if release.get("draft") is False and isinstance(tag, str) and tag:
            result.add(tag)
    return result


def registry_tag_violation(
    tag: str,
    official_tags: set[str],
    channel: str | None,
) -> str | None:
    """Classify a registry tag without allowing arbitrary invented aliases."""
    if tag == "latest":
        if channel == "stable":
            return None
        return "moving latest tag is not owned by the stable channel"
    if tag in official_tags:
        if channel == "stable":
            return None
        return f"official release tag {tag!r} has channel {channel!r}, expected 'stable'"
    if is_valid_rolling_tag(tag):
        if channel == "rolling":
            return None
        return f"dated rolling tag {tag!r} has channel {channel!r}, expected 'rolling'"
    if NUMERIC_ALIAS_RE.fullmatch(tag):
        return f"retired self-created numeric alias {tag!r} is present"
    return f"unsupported self-created tag or alias {tag!r} is present"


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


def package_license_expression(license_text: str) -> str:
    """Return the SPDX identifier declared by the package LICENSE, or legacy Apache-2.0."""
    match = re.search(r"^SPDX-License-Identifier:[ \t]*([^\r\n]+)$", license_text, re.MULTILINE)
    if match is None:
        return "Apache-2.0"
    identifier = match.group(1).strip()
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9.+-]{0,127}", identifier):
        raise ValueError(f"invalid SPDX license identifier in LICENSE: {identifier!r}")
    return identifier
