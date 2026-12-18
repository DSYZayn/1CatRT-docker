#!/usr/bin/env python3
"""Isolate and delete retired numeric aliases without changing protected tags."""

from __future__ import annotations

import argparse
import json
import sys
import time
import uuid
from typing import Any

from http_client import HttpStatusError, RegistryClient, registry_from_env


def require(condition: bool, message: str) -> None:
    if not condition:
        raise RuntimeError(message)


def status_error(exc: HttpStatusError, operation: str) -> RuntimeError:
    return RuntimeError(f"{operation} failed with registry HTTP {exc.status}")


def isolation_manifest(
    original: bytes,
) -> tuple[bytes, str]:
    document: dict[str, Any] = json.loads(original.decode("utf-8"))
    annotations = dict(document.get("annotations") or {})
    annotations["io.github.1catrt.retired-alias-isolation"] = str(uuid.uuid4())
    document["annotations"] = annotations
    if "manifests" in document:
        media_type = "application/vnd.oci.image.index.v1+json"
    else:
        media_type = "application/vnd.oci.image.manifest.v1+json"
    document["mediaType"] = media_type
    body = json.dumps(
        document,
        ensure_ascii=True,
        separators=(",", ":"),
        sort_keys=True,
    ).encode("utf-8")
    return body, media_type


def restore_tags(
    client: RegistryClient,
    tags: list[str],
    body: bytes,
    media_type: str,
    expected_digest: str,
) -> list[str]:
    failures: list[str] = []
    for tag in tags:
        try:
            restored = client.put_manifest(tag, body, media_type)
            if restored != expected_digest:
                failures.append(tag)
        except (HttpStatusError, RuntimeError, ValueError):
            failures.append(tag)
    return failures


def wait_for_removal(
    client: RegistryClient,
    retired_tags: list[str],
    isolation_digest: str,
) -> list[str]:
    remaining = retired_tags
    for attempt in range(15):
        remaining = [
            tag for tag in retired_tags if client.digest(tag) is not None
        ]
        isolation_absent = client.digest(isolation_digest) is None
        listed_remaining = sorted(set(retired_tags).intersection(client.tags()))
        if not remaining and isolation_absent and not listed_remaining:
            return []
        if isolation_absent and not remaining:
            remaining = listed_remaining
        if attempt in (0, 4):
            try:
                client.delete_manifest(isolation_digest)
            except HttpStatusError:
                pass
        time.sleep(2)
    return sorted(set(remaining) | set(retired_tags).intersection(client.tags()))


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--image", required=True)
    parser.add_argument("--official-tag", required=True)
    parser.add_argument("--retired-tag", action="append", required=True)
    args = parser.parse_args()

    retired = set(args.retired_tag)
    require(bool(retired), "at least one retired alias is required")
    require("latest" not in retired, "latest cannot be retired")
    require(args.official_tag not in retired, "the official tag cannot be retired")

    client = registry_from_env(args.image)
    official_digest = client.digest(args.official_tag)
    latest_digest = client.digest("latest")
    require(official_digest is not None, f"official tag {args.official_tag!r} is missing")
    require(latest_digest is not None, "latest tag is missing")

    present = sorted(retired.intersection(client.tags()))
    if not present:
        require(client.digest(args.official_tag) == official_digest, "official tag changed")
        require(client.digest("latest") == latest_digest, "latest tag changed")
        print(
            f"legacy aliases already absent; preserved official={official_digest} "
            f"latest={latest_digest}"
        )
        return 0

    retired_digests = {tag: client.digest(tag) for tag in present}
    unexpected = {
        tag: digest
        for tag, digest in retired_digests.items()
        if digest != official_digest
    }
    require(
        not unexpected,
        "refusing to move retired aliases that no longer share the official digest: "
        + ", ".join(sorted(unexpected)),
    )

    original = client.manifest(args.official_tag)
    require(original is not None, "official manifest disappeared")
    original_digest, original_headers, original_body = original
    require(original_digest == official_digest, "official manifest digest changed")
    original_media_type = (
        original_headers.get("Content-Type") or original_headers.get("content-type")
    )
    require(
        isinstance(original_media_type, str) and bool(original_media_type),
        "official manifest has no content type",
    )
    isolated_body, isolated_media_type = isolation_manifest(original_body)

    moved: list[str] = []
    try:
        for tag in present:
            try:
                isolated_digest = client.put_manifest(
                    tag,
                    isolated_body,
                    isolated_media_type,
                )
            except HttpStatusError as exc:
                raise status_error(exc, f"isolating {tag}") from exc
            moved.append(tag)
            require(
                isolated_digest != official_digest,
                "isolation manifest unexpectedly equals the protected digest",
            )
            require(
                client.digest(tag) == isolated_digest,
                f"isolated alias {tag} did not resolve to the isolation manifest",
            )
    except (RuntimeError, ValueError) as exc:
        rollback_failures = restore_tags(
            client,
            moved,
            original_body,
            original_media_type,
            official_digest,
        )
        if rollback_failures:
            raise RuntimeError(
                f"{exc}; rollback failed for {', '.join(rollback_failures)}"
            ) from exc
        raise

    require(
        client.digest(args.official_tag) == official_digest,
        "official tag moved during alias isolation",
    )
    require(client.digest("latest") == latest_digest, "latest moved during alias isolation")

    try:
        client.delete_manifest(isolated_digest)
    except HttpStatusError as exc:
        rollback_failures = restore_tags(
            client,
            moved,
            original_body,
            original_media_type,
            official_digest,
        )
        detail = (
            f"; rollback failed for {', '.join(rollback_failures)}"
            if rollback_failures
            else "; aliases restored"
        )
        raise RuntimeError(
            f"deleting the isolation manifest failed with registry HTTP {exc.status}{detail}"
        ) from exc

    remaining = wait_for_removal(client, moved, isolated_digest)
    if remaining:
        rollback_failures = restore_tags(
            client,
            remaining,
            original_body,
            original_media_type,
            official_digest,
        )
        detail = (
            f"; rollback failed for {', '.join(rollback_failures)}"
            if rollback_failures
            else "; aliases restored"
        )
        raise RuntimeError(
            f"registry did not remove retired aliases {', '.join(remaining)}{detail}"
        )

    require(
        client.digest(args.official_tag) == official_digest,
        "official tag changed during alias cleanup",
    )
    require(client.digest("latest") == latest_digest, "latest changed during alias cleanup")
    print(
        f"removed retired aliases {','.join(moved)}; preserved official={official_digest} "
        f"latest={latest_digest}"
    )
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (ValueError, RuntimeError, KeyError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        raise SystemExit(1)
