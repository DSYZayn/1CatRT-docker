#!/usr/bin/env python3
"""Resolve and validate one official 1CatRT stable release."""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Any
from urllib.parse import quote

from http_client import github_json
from release_policy import (
    eligible_stable_releases,
    parse_stable_version,
    stable_tags,
    validate_asset_metadata,
)

UPSTREAM = "1CatAI/1CatRT"
API = "https://api.github.com"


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


def append_github_output(path: str, values: dict[str, str]) -> None:
    with open(path, "a", encoding="utf-8", newline="\n") as handle:
        for key, value in values.items():
            if "\n" in value or "\r" in value:
                raise ValueError(f"GitHub output {key} must be single-line")
            handle.write(f"{key}={value}\n")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--requested", default="")
    parser.add_argument("--output", required=True)
    parser.add_argument("--github-output", default=os.environ.get("GITHUB_OUTPUT", ""))
    args = parser.parse_args()

    token = os.environ.get("GITHUB_TOKEN")
    if not token:
        raise SystemExit("GITHUB_TOKEN is required")

    releases = all_releases(token)
    eligible = eligible_stable_releases(releases)
    if not eligible:
        raise SystemExit("no eligible official non-draft, non-prerelease v2.x.y release found")

    requested = parse_stable_version(args.requested) if args.requested else eligible[0].version
    selected_eligible = next((item for item in eligible if item.version == requested), None)
    if selected_eligible is None:
        raise SystemExit(
            f"requested version {requested} is not an official non-draft, "
            "non-prerelease v2.x.y GitHub release"
        )

    selected = next(
        item
        for item in releases
        if item.get("tag_name") == selected_eligible.tag
        and item.get("draft") is False
        and item.get("prerelease") is False
    )
    version_text = str(requested)
    package_stem = f"1catrt-{version_text}-linux-x86_64-sm70-thin.tar.gz"
    checksum_name = f"{package_stem}.sha256"
    assets_by_name = {
        asset.get("name"): asset
        for asset in selected.get("assets", [])
        if isinstance(asset, dict)
    }
    missing = [name for name in (package_stem, checksum_name) if name not in assets_by_name]
    if missing:
        raise SystemExit(f"release {selected_eligible.tag} is missing required assets: {missing}")

    tarball_asset = validate_asset_metadata(assets_by_name[package_stem], package_stem)
    checksum_asset = validate_asset_metadata(assets_by_name[checksum_name], checksum_name)

    commit = github_json(
        f"{API}/repos/{UPSTREAM}/commits/{quote(selected_eligible.tag, safe='')}",
        token,
    )
    source_sha = commit.get("sha")
    if not isinstance(source_sha, str) or len(source_sha) != 40:
        raise RuntimeError(f"could not resolve a 40-character commit SHA for {selected_eligible.tag}")

    tags = stable_tags(requested, releases)
    resolved = {
        "schema": 1,
        "repository": UPSTREAM,
        "channel": "stable",
        "version": version_text,
        "release_tag": selected_eligible.tag,
        "source_sha": source_sha,
        "published_at": selected.get("published_at"),
        "release_url": selected.get("html_url"),
        "immutable_tag": f"v{version_text}",
        "immutable_tags": tags["immutable"],
        "aliases": tags["aliases"],
        "targets": tags["targets"],
        "assets": {
            "tarball": tarball_asset,
            "checksum": checksum_asset,
        },
        "v100_hardware_validated": False,
    }
    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(resolved, indent=2) + "\n", encoding="utf-8")

    if args.github_output:
        append_github_output(
            args.github_output,
            {
                "version": version_text,
                "release_tag": selected_eligible.tag,
                "source_sha": source_sha,
                "immutable_tag": f"v{version_text}",
                "targets": ",".join(tags["targets"]),
            },
        )
    print(
        f"resolved stable {selected_eligible.tag}: version={version_text}, "
        f"source={source_sha}, targets={','.join(tags['targets'])}"
    )
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (ValueError, RuntimeError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        raise SystemExit(1)
