#!/usr/bin/env python3
"""Resolve official main, derive its dated tag, and make a collision-safe decision."""

from __future__ import annotations

import argparse
import base64
import json
import os
import re
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from http_client import github_json, registry_from_env
from release_policy import (
    decide_rolling,
    extract_workspace_version,
    rolling_tags,
    shanghai_date,
)

UPSTREAM = "1CatAI/1CatRT"
API = "https://api.github.com"
SOURCE_SHA_LABEL = "io.github.1catrt.source.sha"


def append_github_output(path: str, values: dict[str, str]) -> None:
    with open(path, "a", encoding="utf-8", newline="\n") as handle:
        for key, value in values.items():
            if "\n" in value or "\r" in value:
                raise ValueError(f"GitHub output {key} must be single-line")
            handle.write(f"{key}={value}\n")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--image", default=os.environ.get("IMAGE", "ghcr.io/dsyzayn/1catrt"))
    parser.add_argument("--output", required=True)
    parser.add_argument("--github-output", default=os.environ.get("GITHUB_OUTPUT", ""))
    args = parser.parse_args()

    token = os.environ.get("GITHUB_TOKEN")
    if not token:
        raise ValueError("GITHUB_TOKEN is required")

    commit = github_json(f"{API}/repos/{UPSTREAM}/commits/main", token)
    source_sha = commit.get("sha")
    if not isinstance(source_sha, str) or not re.fullmatch(r"[0-9a-f]{40}", source_sha):
        raise RuntimeError("GitHub main commit API returned no exact 40-character SHA")

    cargo = github_json(
        f"{API}/repos/{UPSTREAM}/contents/crates/Cargo.toml?ref={source_sha}",
        token,
    )
    encoded = cargo.get("content")
    if not isinstance(encoded, str) or cargo.get("encoding") != "base64":
        raise RuntimeError("GitHub contents API did not return base64 crates/Cargo.toml")
    cargo_text = base64.b64decode(encoded).decode("utf-8")
    version = extract_workspace_version(cargo_text)
    snapshot_date = shanghai_date(datetime.now(timezone.utc))
    tags = rolling_tags(version, snapshot_date)
    desired_tag = tags[0]

    registry = registry_from_env(args.image)
    all_tags = registry.tags()
    version_tag_pattern = re.compile(
        rf"^v{re.escape(str(version))}-\d{{8}}(?:\.\d+)?$"
    )
    existing_source_tags: list[str] = []
    desired_tag_present = False
    desired_tag_source_sha: str | None = None
    for tag in all_tags:
        if not version_tag_pattern.fullmatch(tag):
            continue
        _, _, labels = registry.config_and_labels(tag)
        owner = labels.get(SOURCE_SHA_LABEL)
        if owner == source_sha:
            existing_source_tags.append(tag)
        if tag == desired_tag:
            desired_tag_present = True
            desired_tag_source_sha = owner

    decision = decide_rolling(
        source_sha,
        desired_tag,
        existing_source_tags,
        desired_tag_source_sha,
        desired_tag_present=desired_tag_present,
    )
    latest_digest_before = registry.digest("latest")
    should_build = decision == "publish"
    reason = (
        "new official main snapshot"
        if should_build
        else f"official main source already published as {', '.join(sorted(existing_source_tags))}"
    )
    plan: dict[str, Any] = {
        "schema": 1,
        "repository": UPSTREAM,
        "channel": "rolling",
        "version": str(version),
        "source_sha": source_sha,
        "source_ref": "main",
        "tag": desired_tag,
        "targets": tags,
        "immutable_tags": tags,
        "aliases": [],
        "rolling_date": snapshot_date,
        "rolling_timezone": "Asia/Shanghai (UTC+08:00)",
        "latest_digest_before": latest_digest_before,
        "v100_hardware_validated": False,
        "should_build": should_build,
        "reason": reason,
        "artifact_upload_name": f"rolling-artifact-{source_sha[:12]}",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "assets": {},
    }
    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(plan, indent=2) + "\n", encoding="utf-8")

    if args.github_output:
        append_github_output(
            args.github_output,
            {
                "should_build": str(should_build).lower(),
                "version": str(version),
                "source_sha": source_sha,
                "tag": desired_tag,
                "artifact_upload_name": plan["artifact_upload_name"],
            },
        )
    print(
        f"rolling plan: should_build={str(should_build).lower()}, source={source_sha}, "
        f"version={version}, date={snapshot_date}, tag={desired_tag}, reason={reason}"
    )
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (ValueError, RuntimeError, KeyError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        raise SystemExit(1)
