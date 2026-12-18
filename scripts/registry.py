#!/usr/bin/env python3
"""Query GHCR tags and manifest digests without a local Docker daemon."""

from __future__ import annotations

import argparse
import os
import sys

from http_client import HttpStatusError, registry_from_env
from release_policy import parse_stable_version


def append_output(path: str, key: str, value: str) -> None:
    with open(path, "a", encoding="utf-8", newline="\n") as handle:
        handle.write(f"{key}={value}\n")


def main() -> int:
    parser = argparse.ArgumentParser()
    subparsers = parser.add_subparsers(dest="command", required=True)

    digest_parser = subparsers.add_parser("digest")
    digest_parser.add_argument("image")
    digest_parser.add_argument("tag")
    digest_parser.add_argument("--github-output", default="")
    digest_parser.add_argument("--output-key", default="digest")

    tags_parser = subparsers.add_parser("tags")
    tags_parser.add_argument("image")

    retag_parser = subparsers.add_parser("retag")
    retag_parser.add_argument("image")
    retag_parser.add_argument("source_tag")
    retag_parser.add_argument("target_tags", nargs="+")

    prune_parser = subparsers.add_parser("prune-retired-stable-aliases")
    prune_parser.add_argument("image")
    prune_parser.add_argument("source_tag")
    prune_parser.add_argument("version")

    args = parser.parse_args()
    client = registry_from_env(args.image)

    if args.command == "digest":
        digest = client.digest(args.tag)
        if digest is None:
            return 3
        if args.github_output:
            append_output(args.github_output, args.output_key, digest)
        print(digest)
        return 0
    if args.command == "tags":
        for tag in client.tags():
            print(tag)
        return 0
    if args.command == "retag":
        digest = None
        for target in args.target_tags:
            digest = client.copy_manifest(args.source_tag, target)
            print(f"retagged {args.image}:{target} -> {digest}")
        return 0
    if args.command == "prune-retired-stable-aliases":
        version = parse_stable_version(args.version)
        source_digest = client.digest(args.source_tag)
        if source_digest is None:
            raise RuntimeError(f"source tag {args.source_tag} does not exist")
        retired = [str(version), f"{version.major}.{version.minor}", str(version.major)]
        for tag in retired:
            target_digest = client.digest(tag)
            if target_digest is None:
                print(f"retired alias {args.image}:{tag} is absent")
                continue
            if target_digest != source_digest:
                print(
                    f"leaving {args.image}:{tag}: it points to {target_digest}, "
                    f"not this image {source_digest}"
                )
                continue
            client.delete_tag(tag)
            print(f"deleted retired alias {args.image}:{tag}")
        return 0
    raise AssertionError(args.command)


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (ValueError, RuntimeError, HttpStatusError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        raise SystemExit(1)
