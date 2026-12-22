#!/usr/bin/env python3
"""Verify pushed GHCR tags, provenance, platform, labels, and channel isolation."""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

from http_client import github_json, registry_from_env
from release_policy import (
    official_release_tags,
    parse_stable_version,
    registry_tag_violation,
    rolling_tags,
    validate_docker_tag,
)

UPSTREAM = "1CatAI/1CatRT"
API = "https://api.github.com"
PROJECT_SOURCE = "https://github.com/DSYZayn/1CatRT-docker"
BASE_DIGEST = "sha256:f8094bc50f643efc04935a4bc01e4050c7e117cfaefc6653c8215aa876f7762f"
CUDA_SOURCE_IMAGE = (
    "nvidia/cuda:12.8.0-runtime-ubuntu22.04@"
    "sha256:a5dc56795348ea8fe46305612afaf7f9882cb438b08a582d4e5bd762369d7922"
)


def require(condition: bool, message: str) -> None:
    if not condition:
        raise RuntimeError(message)


def all_releases(token: str) -> list[dict[str, Any]]:
    releases: list[dict[str, Any]] = []
    for page in range(1, 11):
        batch = github_json(
            f"{API}/repos/{UPSTREAM}/releases?per_page=100&page={page}",
            token,
        )
        if not isinstance(batch, list):
            raise RuntimeError("GitHub releases API did not return a list")
        releases.extend(batch)
        if len(batch) < 100:
            break
    return releases


def validate_metadata(
    metadata: dict[str, Any],
    official_tags: set[str],
) -> None:
    require(metadata.get("schema") == 1, "unsupported metadata schema")
    require(metadata.get("repository") == UPSTREAM, "metadata upstream repository mismatch")
    channel = metadata.get("channel")
    require(channel in {"stable", "rolling"}, f"invalid metadata channel {channel!r}")
    version = metadata.get("version")
    require(isinstance(version, str) and bool(version), "metadata version is missing")
    parse_stable_version(version)
    source_sha = metadata.get("source_sha")
    require(
        isinstance(source_sha, str) and re.fullmatch(r"[0-9a-f]{40}", source_sha),
        "metadata source SHA is invalid",
    )
    targets = metadata.get("targets")
    immutable_tags = metadata.get("immutable_tags")
    aliases = metadata.get("aliases")
    require(
        isinstance(targets, list)
        and targets
        and all(isinstance(tag, str) for tag in targets),
        "metadata targets are invalid",
    )
    require(
        isinstance(immutable_tags, list)
        and immutable_tags
        and all(isinstance(tag, str) for tag in immutable_tags),
        "metadata immutable tags are invalid",
    )
    require(
        isinstance(aliases, list) and all(isinstance(tag, str) for tag in aliases),
        "metadata aliases are invalid",
    )
    require(len(targets) == len(set(targets)), "metadata contains duplicate target tags")
    license_expression = metadata.get("license_expression", "Apache-2.0")
    require(
        isinstance(license_expression, str)
        and bool(re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9.+-]{0,127}", license_expression)),
        "metadata license_expression is invalid",
    )

    if channel == "rolling":
        tag = metadata.get("tag")
        require(isinstance(tag, str), "rolling metadata has no target tag")
        require(targets == [tag], "rolling metadata must target exactly one tag")
        require(immutable_tags == [tag], "rolling metadata immutable tags are invalid")
        require(aliases == [], "rolling metadata must not contain moving aliases")
        require("latest" not in targets, "rolling metadata must never target latest")
        rolling_date = metadata.get("rolling_date")
        require(
            isinstance(rolling_date, str)
            and re.fullmatch(r"\d{8}", rolling_date),
            "rolling metadata date is invalid",
        )
        tag_version = metadata.get("tag_version", version)
        require(isinstance(tag_version, str), "rolling metadata tag_version is invalid")
        expected_tag = rolling_tags(
            parse_stable_version(tag_version),
            rolling_date,
        )[0]
        require(tag == expected_tag, "rolling tag does not match stable base version and date")
        require(tag not in official_tags, "rolling target conflicts with an official release tag")
        return

    release_tag = metadata.get("release_tag")
    immutable_tag = metadata.get("immutable_tag")
    is_latest = metadata.get("is_latest")
    require(isinstance(release_tag, str), "stable metadata has no release tag")
    validate_docker_tag(release_tag)
    require(release_tag != "latest", "official tag latest conflicts with the moving alias")
    require(release_tag in official_tags, "stable target is not an official release tag")
    require(immutable_tag == release_tag, "stable immutable tag differs from official tag")
    require(immutable_tags == [release_tag], "stable immutable tags are invalid")
    require(metadata.get("tag") == release_tag, "stable metadata tag differs from official tag")
    require(isinstance(is_latest, bool), "stable metadata is_latest flag is invalid")
    expected_aliases = ["latest"] if is_latest else []
    require(aliases == expected_aliases, "stable aliases do not match is_latest")
    require(targets == immutable_tags + aliases, "stable targets do not match tags and aliases")


def expected_labels(metadata: dict[str, Any]) -> dict[str, str]:
    upstream_ref = metadata.get("release_tag") or metadata["source_sha"]
    return {
        "org.opencontainers.image.title": "1CatRT (SM70)",
        "org.opencontainers.image.description": (
            "Native 1CatRT SM70 CUDA 12.8 inference engine packaged for NVIDIA Tesla V100"
        ),
        "org.opencontainers.image.version": metadata["version"],
        "org.opencontainers.image.revision": metadata["source_sha"],
        "org.opencontainers.image.source": PROJECT_SOURCE,
        "org.opencontainers.image.url": PROJECT_SOURCE,
        "org.opencontainers.image.documentation": f"{PROJECT_SOURCE}#readme",
        "org.opencontainers.image.vendor": "DSYZayn community packaging",
        "org.opencontainers.image.licenses": metadata.get("license_expression", "Apache-2.0"),
        "org.opencontainers.image.base.name": "ubuntu:22.04",
        "org.opencontainers.image.base.digest": BASE_DIGEST,
        "io.github.1catrt.channel": metadata["channel"],
        "io.github.1catrt.version": metadata["version"],
        "io.github.1catrt.tag": metadata["tag"],
        "io.github.1catrt.source.sha": metadata["source_sha"],
        "io.github.1catrt.upstream.repository": metadata["repository"],
        "io.github.1catrt.upstream.ref": upstream_ref,
        "io.github.1catrt.artifact.name": metadata["assets"]["tarball"]["name"],
        "io.github.1catrt.artifact.sha256": metadata["assets"]["tarball"]["sha256"],
        "io.github.1catrt.artifact.size": str(metadata["assets"]["tarball"]["size"]),
        "io.github.1catrt.artifact.type": "thin",
        "io.github.1catrt.cuda.version": "12.8",
        "io.github.1catrt.cuda.source.image": CUDA_SOURCE_IMAGE,
        "io.github.1catrt.sm70.aot": "true",
        "io.github.1catrt.platform": "linux/amd64",
        "io.github.1catrt.v100-hardware-validated": "false",
    }


def validate_created_label(value: str | None, tag: str) -> None:
    require(isinstance(value, str) and bool(value), f"{tag}: created label is missing")
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise RuntimeError(f"{tag}: created label is not an ISO-8601 timestamp") from exc
    require(parsed.tzinfo is not None, f"{tag}: created label has no timezone")


def validate_target(
    client: Any,
    metadata: dict[str, Any],
    tag: str,
    expected_digest: str,
) -> str | None:
    digest, config, labels = client.config_and_labels(tag)
    require(
        digest == expected_digest,
        f"{tag} resolves to {digest}, expected {expected_digest}",
    )
    require(config.get("os") == "linux", f"{tag}: config OS is not linux")
    require(config.get("architecture") == "amd64", f"{tag}: config architecture is not amd64")
    image_config = config.get("config", {})
    user = image_config.get("User", "")
    require(
        bool(user) and user not in {"0", "0:0", "root", "root:root"},
        f"{tag}: image user is root or unset ({user!r})",
    )
    environment = image_config.get("Env") or []
    require(
        "LD_LIBRARY_PATH=/usr/local/lib" in environment,
        f"{tag}: LD_LIBRARY_PATH is not fixed",
    )
    require(
        "ONECAT_BACKEND_LIB_DIR=/usr/local/lib" in environment,
        f"{tag}: backend library directory environment is missing",
    )
    require(
        "ONECAT_CACHE_DIR=/var/cache/onecat/packs" in environment,
        f"{tag}: writable cache environment is missing",
    )
    healthcheck = image_config.get("Healthcheck") or {}
    require(bool(healthcheck.get("Test")), f"{tag}: healthcheck is missing")
    validate_created_label(labels.get("org.opencontainers.image.created"), tag)
    for label, expected in expected_labels(metadata).items():
        require(
            labels.get(label) == expected,
            f"{tag}: label {label} is {labels.get(label)!r}, expected {expected!r}",
        )
    return labels.get("io.github.1catrt.channel")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--image", required=True)
    parser.add_argument("--metadata", required=True)
    parser.add_argument("--expected-digest", required=True)
    parser.add_argument(
        "--scope",
        choices=("targets", "immutable"),
        default="targets",
    )
    args = parser.parse_args()

    require(
        bool(re.fullmatch(r"sha256:[0-9a-f]{64}", args.expected_digest)),
        "expected digest is invalid",
    )
    metadata: dict[str, Any] = json.loads(Path(args.metadata).read_text(encoding="utf-8"))
    token = os.environ.get("GITHUB_TOKEN")
    require(bool(token), "GITHUB_TOKEN is required for official tag classification")
    releases = all_releases(token)
    official_tags = official_release_tags(releases)
    validate_metadata(metadata, official_tags)

    client = registry_from_env(args.image)
    all_tags = client.tags()
    channel_by_tag: dict[str, str | None] = {}
    scoped_tags = (
        metadata["immutable_tags"]
        if args.scope == "immutable"
        else metadata["targets"]
    )
    for tag in scoped_tags:
        channel_by_tag[tag] = validate_target(
            client,
            metadata,
            tag,
            args.expected_digest,
        )

    for tag in all_tags:
        if tag in channel_by_tag:
            continue
        _, _, labels = client.config_and_labels(tag)
        channel_by_tag[tag] = labels.get("io.github.1catrt.channel")

    violations = [
        violation
        for tag in sorted(all_tags)
        for violation in [
            registry_tag_violation(tag, official_tags, channel_by_tag.get(tag))
        ]
        if violation is not None
    ]
    require(
        not violations,
        "registry tag policy violations: " + "; ".join(violations),
    )

    if metadata["channel"] == "rolling":
        current_latest = client.digest("latest")
        require(
            current_latest == metadata.get("latest_digest_before"),
            "rolling publish changed latest: "
            f"before={metadata.get('latest_digest_before')}, after={current_latest}",
        )

    print(
        f"registry verification passed: scope={args.scope}, tags={','.join(scoped_tags)} "
        f"digest={args.expected_digest}; labels/platform/healthcheck/user/cache and "
        f"channel-isolated tag policy verified; latest-before="
        f"{metadata.get('latest_digest_before', 'n/a')}"
    )
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (ValueError, RuntimeError, KeyError, TypeError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        raise SystemExit(1)
