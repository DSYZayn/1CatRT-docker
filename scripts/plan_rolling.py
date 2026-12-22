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
    is_valid_rolling_tag,
    official_release_tags,
    registry_tag_violation,
    relevant_build_inputs,
    rolling_change_requires_build,
    rolling_tag_version,
    rolling_tags,
    shanghai_date,
)

UPSTREAM = "1CatAI/1CatRT"
API = "https://api.github.com"
SOURCE_SHA_LABEL = "io.github.1catrt.source.sha"
CREATED_LABEL = "org.opencontainers.image.created"
CHANNEL_LABEL = "io.github.1catrt.channel"


def append_github_output(path: str, values: dict[str, str]) -> None:
    with open(path, "a", encoding="utf-8", newline="\n") as handle:
        for key, value in values.items():
            if "\n" in value or "\r" in value:
                raise ValueError(f"GitHub output {key} must be single-line")
            handle.write(f"{key}={value}\n")


def parse_created(value: str, tag: str) -> datetime:
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise RuntimeError(f"rolling tag {tag} has invalid OCI created label {value!r}") from exc
    if parsed.tzinfo is None:
        raise RuntimeError(f"rolling tag {tag} has timezone-naive OCI created label")
    return parsed.astimezone(timezone.utc)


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


def tree_snapshot(tree_sha: str, token: str) -> dict[str, tuple[str, str, str]]:
    response = github_json(
        f"{API}/repos/{UPSTREAM}/git/trees/{tree_sha}?recursive=1",
        token,
    )
    if response.get("truncated") is not False:
        raise RuntimeError(
            f"GitHub tree {tree_sha} was truncated; refusing an incomplete build-input comparison"
        )
    entries: dict[str, tuple[str, str, str]] = {}
    for entry in response.get("tree", []):
        if entry.get("type") == "tree":
            continue
        path = entry.get("path")
        sha = entry.get("sha")
        mode = entry.get("mode")
        entry_type = entry.get("type")
        if not all(isinstance(value, str) and value for value in (path, sha, mode, entry_type)):
            raise RuntimeError(f"GitHub tree {tree_sha} returned an incomplete entry")
        entries[path] = (entry_type, sha, mode)
    return entries


def changed_paths_between_trees(
    before: dict[str, tuple[str, str, str]],
    after: dict[str, tuple[str, str, str]],
) -> list[str]:
    return sorted(
        path
        for path in set(before) | set(after)
        if before.get(path) != after.get(path)
    )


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
    source_tree_sha = commit.get("commit", {}).get("tree", {}).get("sha")
    if not isinstance(source_tree_sha, str) or not re.fullmatch(r"[0-9a-f]{40}", source_tree_sha):
        raise RuntimeError("GitHub main commit API returned no exact tree SHA")

    cargo = github_json(
        f"{API}/repos/{UPSTREAM}/contents/crates/Cargo.toml?ref={source_sha}",
        token,
    )
    encoded = cargo.get("content")
    if not isinstance(encoded, str) or cargo.get("encoding") != "base64":
        raise RuntimeError("GitHub contents API did not return base64 crates/Cargo.toml")
    cargo_text = base64.b64decode(encoded).decode("utf-8")
    version = extract_workspace_version(cargo_text)
    releases = all_releases(token)
    tag_version = rolling_tag_version(releases)
    snapshot_date = shanghai_date(datetime.now(timezone.utc))
    tags = rolling_tags(tag_version, snapshot_date)
    desired_tag = tags[0]

    official_tags = official_release_tags(releases)
    registry = registry_from_env(args.image)
    all_tags = registry.tags()
    all_tag_set = set(all_tags)
    rolling_records: list[dict[str, Any]] = []
    for tag in all_tags:
        digest, _, labels = registry.config_and_labels(tag)
        channel = labels.get(CHANNEL_LABEL)
        violation = registry_tag_violation(tag, official_tags, channel)
        if violation is not None:
            raise RuntimeError(violation)
        if tag in official_tags or not is_valid_rolling_tag(tag):
            continue
        owner = labels.get(SOURCE_SHA_LABEL)
        created = labels.get(CREATED_LABEL)
        if (
            channel != "rolling"
            or not isinstance(owner, str)
            or not re.fullmatch(r"[0-9a-f]{40}", owner)
            or not isinstance(created, str)
        ):
            raise RuntimeError(f"rolling tag {tag} lacks reliable source/channel/created provenance")
        rolling_records.append(
            {
                "tag": tag,
                "digest": digest,
                "source_sha": owner,
                "created": parse_created(created, tag),
                "created_raw": created,
            }
        )

    if desired_tag in official_tags:
        raise RuntimeError(
            f"rolling tag collision: {desired_tag} is reserved by an official release tag"
        )
    desired_record = next(
        (item for item in rolling_records if item["tag"] == desired_tag),
        None,
    )
    if desired_record is not None and desired_record["source_sha"] != source_sha:
        raise RuntimeError(
            f"rolling tag collision: {desired_tag} already contains "
            f"{desired_record['source_sha']}, not source {source_sha}; refusing to overwrite it"
        )
    if desired_tag in all_tag_set and desired_record is None:
        raise RuntimeError(
            f"rolling tag collision: {desired_tag} already exists outside the rolling channel"
        )

    baseline = max(
        rolling_records,
        key=lambda item: (item["created"], item["tag"]),
        default=None,
    )
    existing_source_tags = [
        item["tag"] for item in rolling_records if item["source_sha"] == source_sha
    ]
    changed_paths: list[str] = []
    relevant_changed_paths: list[str] = []
    build_required = False
    decision = "skip-same-source"

    if existing_source_tags:
        reason = (
            f"official main source already published as {', '.join(sorted(existing_source_tags))}"
        )
    else:
        if baseline is None:
            build_required = rolling_change_requires_build(None, source_sha, [])
            change_reason = "no previously published rolling image; initial snapshot"
        elif baseline["source_sha"] == source_sha:
            build_required = False
            change_reason = "latest rolling baseline already uses this exact source SHA"
        else:
            baseline_commit = github_json(
                f"{API}/repos/{UPSTREAM}/commits/{baseline['source_sha']}",
                token,
            )
            baseline_tree_sha = baseline_commit.get("commit", {}).get("tree", {}).get("sha")
            if not isinstance(baseline_tree_sha, str) or not re.fullmatch(
                r"[0-9a-f]{40}", baseline_tree_sha
            ):
                raise RuntimeError("baseline rolling commit has no exact tree SHA")
            changed_paths = changed_paths_between_trees(
                tree_snapshot(baseline_tree_sha, token),
                tree_snapshot(source_tree_sha, token),
            )
            relevant_changed_paths = relevant_build_inputs(changed_paths)
            build_required = rolling_change_requires_build(
                baseline["source_sha"],
                source_sha,
                changed_paths,
            )
            if not changed_paths:
                change_reason = "upstream tree is unchanged since the rolling baseline"
            elif not relevant_changed_paths:
                change_reason = (
                    f"{len(changed_paths)} files changed since the rolling baseline, "
                    "but none are runtime or packaging build inputs"
                )
            else:
                change_reason = (
                    f"{len(relevant_changed_paths)} runtime or packaging build inputs changed "
                    f"since {baseline['tag']}"
                )

        if build_required:
            decision = decide_rolling(
                source_sha,
                desired_tag,
                existing_source_tags,
                None,
                desired_tag_present=False,
            )
            reason = change_reason
        else:
            decision = "skip-no-build-input"
            reason = change_reason

    latest_digest_before = registry.digest("latest")
    should_build = decision == "publish"
    plan: dict[str, Any] = {
        "schema": 1,
        "repository": UPSTREAM,
        "channel": "rolling",
        "version": str(version),
        "tag_version": str(tag_version),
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
        "decision": decision,
        "reason": reason,
        "baseline_source_sha": baseline["source_sha"] if baseline else None,
        "baseline_tag": baseline["tag"] if baseline else None,
        "baseline_digest": baseline["digest"] if baseline else None,
        "baseline_created": baseline["created_raw"] if baseline else None,
        "changed_file_count": len(changed_paths),
        "relevant_changed_file_count": len(relevant_changed_paths),
        "relevant_changed_files": relevant_changed_paths[:200],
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
                "decision": decision,
                "artifact_upload_name": plan["artifact_upload_name"],
            },
        )
    print(
        f"rolling plan: should_build={str(should_build).lower()}, source={source_sha}, "
        f"package_version={version}, tag_version={tag_version}, date={snapshot_date}, tag={desired_tag}, "
        f"decision={decision}, reason={reason}"
    )
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (ValueError, RuntimeError, KeyError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        raise SystemExit(1)
