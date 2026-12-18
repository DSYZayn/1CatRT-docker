#!/usr/bin/env python3
"""Resolve and validate one official 1CatRT stable release."""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from pathlib import Path
from typing import Any
from urllib.parse import quote

from http_client import github_json
from release_policy import (
    resolve_requested_stable,
    stable_tags,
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
    selected = resolve_requested_stable(releases, args.requested)
    tags = stable_tags(selected.tag, releases)
    version_text = selected.artifact_version

    commit = github_json(
        f"{API}/repos/{UPSTREAM}/commits/{quote(selected.tag, safe='')}",
        token,
    )
    source_sha = commit.get("sha")
    if not isinstance(source_sha, str) or not re.fullmatch(r"[0-9a-f]{40}", source_sha):
        raise RuntimeError(f"could not resolve a 40-character commit SHA for {selected.tag}")

    release_record = next(
        release for release in releases if release.get("tag_name") == selected.tag
    )
    resolved = {
        "schema": 1,
        "repository": UPSTREAM,
        "channel": "stable",
        "version": version_text,
        "release_tag": selected.tag,
        "is_latest": "latest" in tags["aliases"],
        "source_sha": source_sha,
        "published_at": selected.published_at.isoformat().replace("+00:00", "Z"),
        "release_url": release_record.get("html_url"),
        "immutable_tag": selected.tag,
        "immutable_tags": tags["immutable"],
        "aliases": tags["aliases"],
        "targets": tags["targets"],
        "assets": {
            "tarball": selected.tarball,
            "checksum": selected.checksum,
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
                "release_tag": selected.tag,
                "source_sha": source_sha,
                "immutable_tag": selected.tag,
                "targets": ",".join(tags["targets"]),
            },
        )
    print(
        f"resolved stable {selected.tag}: version={version_text}, "
        f"source={source_sha}, targets={','.join(tags['targets'])}"
    )
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (ValueError, RuntimeError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        raise SystemExit(1)
