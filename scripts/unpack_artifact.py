#!/usr/bin/env python3
"""Verify a locally built rolling archive and safely unpack its package root."""

from __future__ import annotations

import argparse
import hashlib
import shutil
import sys
from pathlib import Path

from fetch_stable import safe_extract, verify_package
from release_policy import parse_sha256_file


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(1024 * 1024):
            digest.update(chunk)
    return digest.hexdigest()


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--tarball", required=True)
    parser.add_argument("--work-dir", required=True)
    parser.add_argument("--version", required=True)
    args = parser.parse_args()

    tarball = Path(args.tarball)
    sidecar = Path(f"{tarball}.sha256")
    if not sidecar.is_file():
        raise ValueError(f"missing checksum sidecar {sidecar.name}")
    actual = sha256_file(tarball)
    expected = parse_sha256_file(sidecar.read_text(encoding="utf-8"), tarball.name)
    if actual != expected:
        raise ValueError(f"{tarball.name}: archive SHA-256 {actual} does not match {expected}")

    work = Path(args.work_dir)
    if work.exists():
        shutil.rmtree(work)
    expected_root = f"1catrt-{args.version}-linux-x86_64-sm70-thin"
    root = safe_extract(tarball, work, expected_root)
    verify_package(root, args.version)
    print(f"verified local archive {tarball.name}: sha256={actual}")
    print(f"package_root={root}")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (ValueError, RuntimeError, OSError, KeyError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        raise SystemExit(1)
