#!/usr/bin/env python3
"""Verify pushed GHCR tags, manifest/config labels, platform, and rolling isolation."""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any

from http_client import registry_from_env

PROJECT_SOURCE = "https://github.com/DSYZayn/1CatRT-docker"
BASE_DIGEST = "sha256:f8094bc50f643efc04935a4bc01e4050c7e117cfaefc6653c8215aa876f7762f"
CUDA_SOURCE_IMAGE = (
    "nvidia/cuda:12.8.0-runtime-ubuntu22.04@"
    "sha256:a5dc56795348ea8fe46305612afaf7f9882cb438b08a582d4e5bd762369d7922"
)


def require(condition: bool, message: str) -> None:
    if not condition:
        raise RuntimeError(message)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--image", required=True)
    parser.add_argument("--metadata", required=True)
    parser.add_argument("--expected-digest", required=True)
    args = parser.parse_args()

    metadata: dict[str, Any] = json.loads(Path(args.metadata).read_text(encoding="utf-8"))
    client = registry_from_env(args.image)
    tags = metadata["targets"]
    require(bool(tags), "metadata contains no target tags")
    if metadata["channel"] == "rolling":
        require("latest" not in tags, "rolling metadata must never target latest")
        require(len(tags) == 1, "rolling metadata must contain exactly one immutable dated tag")
        require(
            all("nightly" not in tag.lower() for tag in tags),
            "rolling metadata contains a forbidden nightly-style tag",
        )

    config_digests: dict[str, str] = {}
    for tag in tags:
        digest, config, labels = client.config_and_labels(tag)
        require(
            digest == args.expected_digest,
            f"{tag} resolves to {digest}, expected {args.expected_digest}",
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

        expected_labels = {
            "org.opencontainers.image.title": "1CatRT (SM70)",
            "org.opencontainers.image.version": metadata["version"],
            "org.opencontainers.image.revision": metadata["source_sha"],
            "org.opencontainers.image.source": PROJECT_SOURCE,
            "org.opencontainers.image.base.name": "ubuntu:22.04",
            "org.opencontainers.image.base.digest": BASE_DIGEST,
            "io.github.1catrt.channel": metadata["channel"],
            "io.github.1catrt.version": metadata["version"],
            "io.github.1catrt.tag": metadata["tag"],
            "io.github.1catrt.source.sha": metadata["source_sha"],
            "io.github.1catrt.upstream.repository": metadata["repository"],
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
        for label, expected in expected_labels.items():
            require(
                labels.get(label) == expected,
                f"{tag}: label {label} is {labels.get(label)!r}, expected {expected!r}",
            )
        config_digests[tag] = config.get("config", {}).get("digest", "")

    all_tags = client.tags()
    forbidden = [tag for tag in all_tags if "nightly" in tag.lower()]
    require(not forbidden, f"registry contains forbidden nightly-style tags: {forbidden}")
    numeric_aliases = [
        tag
        for tag in all_tags
        if re.fullmatch(r"(?:\d+|\d+\.\d+|\d+\.\d+\.\d+)", tag)
    ]
    require(
        not numeric_aliases,
        f"registry contains retired self-created numeric aliases: {numeric_aliases}",
    )
    allowed_rolling = {
        tag
        for tag in all_tags
        if re.fullmatch(r"v2\.\d+\.\d+-\d{8}(?:\.\d+)?", tag)
    }
    allowed_stable = {
        tag for tag in all_tags if re.fullmatch(r"v2\.\d+\.\d+", tag)
    }
    unexpected = set(all_tags) - (
        set(tags) | allowed_rolling | allowed_stable | {"latest"}
    )
    require(
        not unexpected,
        f"registry contains unsupported aliases outside the tag policy: {sorted(unexpected)}",
    )

    if metadata["channel"] == "rolling":
        current_latest = client.digest("latest")
        require(
            current_latest == metadata.get("latest_digest_before"),
            "rolling publish changed latest: "
            f"before={metadata.get('latest_digest_before')}, after={current_latest}",
        )

    print(
        f"registry verification passed: tags={','.join(tags)} digest={args.expected_digest} "
        f"labels/platform/healthcheck/user/cache verified; latest-before="
        f"{metadata.get('latest_digest_before', 'n/a')}"
    )
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (ValueError, RuntimeError, KeyError, TypeError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        raise SystemExit(1)
