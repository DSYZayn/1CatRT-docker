#!/usr/bin/env python3
"""One-time safe removal of the retired numeric aliases from one package version."""

from __future__ import annotations

import argparse
import os
import sys
from typing import Any

from http_client import github_json, github_request

API = "https://api.github.com"


def package_versions(owner: str, package: str, token: str) -> list[dict[str, Any]]:
    versions: list[dict[str, Any]] = []
    for page in range(1, 21):
        batch = github_json(
            f"{API}/users/{owner}/packages/container/{package}/versions?per_page=100&page={page}",
            token,
        )
        if not isinstance(batch, list):
            raise RuntimeError("GitHub package versions API did not return a list")
        versions.extend(batch)
        if len(batch) < 100:
            break
    return versions


def tags_for(version: dict[str, Any]) -> set[str]:
    tags = version.get("metadata", {}).get("container", {}).get("tags", [])
    return {tag for tag in tags if isinstance(tag, str)}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--owner", required=True)
    parser.add_argument("--package", required=True)
    parser.add_argument("--official-tag", required=True)
    parser.add_argument("--retired-tag", action="append", required=True)
    args = parser.parse_args()

    token = os.environ.get("GITHUB_TOKEN")
    if not token:
        raise ValueError("GITHUB_TOKEN is required")
    versions = package_versions(args.owner, args.package, token)
    retired = set(args.retired_tag)
    matches = [
        version
        for version in versions
        if retired.intersection(tags_for(version))
        and tags_for(version).isdisjoint({args.official_tag, "latest"})
    ]
    if len(matches) != 1:
        raise RuntimeError(
            "expected exactly one retired numeric-only package version after the new image "
            f"received {args.official_tag} and latest; found {len(matches)}"
        )
    target = matches[0]
    tags = tags_for(target)
    allowed = retired
    if not tags.issubset(allowed) or not retired.issubset(tags):
        raise RuntimeError(f"refusing unexpected package tag set: {sorted(tags)}")

    github_request(
        f"{API}/users/{args.owner}/packages/container/{args.package}/versions/{target['id']}",
        token,
        method="DELETE",
    )
    remaining = package_versions(args.owner, args.package, token)
    leftover = [
        version
        for version in remaining
        if retired.intersection(tags_for(version))
    ]
    if leftover:
        raise RuntimeError("retired aliases remain after package version deletion")
    print(
        f"deleted package version {target['id']} containing {sorted(tags)}; "
        "official tag and latest must now be republished by the stable workflow"
    )
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (ValueError, RuntimeError, KeyError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        raise SystemExit(1)
