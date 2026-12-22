#!/usr/bin/env python3
"""Download, cross-verify, safely unpack, and stage an official stable archive."""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import sys
import tarfile
import urllib.request
from pathlib import Path, PurePosixPath
from typing import Any

from http_client import USER_AGENT
from release_policy import parse_sha256_file, parse_sha256sums


def download_verified(asset: dict[str, Any], destination: Path) -> None:
    digest = hashlib.sha256()
    size = 0
    request = urllib.request.Request(asset["url"], headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(request, timeout=120) as response:
        with destination.open("wb") as output:
            while True:
                chunk = response.read(1024 * 1024)
                if not chunk:
                    break
                output.write(chunk)
                digest.update(chunk)
                size += len(chunk)
    if size != asset["size"]:
        raise ValueError(
            f"{asset['name']}: downloaded size {size} does not match GitHub metadata {asset['size']}"
        )
    actual = digest.hexdigest()
    if actual != asset["sha256"]:
        raise ValueError(
            f"{asset['name']}: downloaded SHA-256 {actual} does not match GitHub metadata "
            f"{asset['sha256']}"
        )


def safe_extract(tarball: Path, destination: Path, expected_root: str) -> Path:
    destination.mkdir(parents=True, exist_ok=True)
    with tarfile.open(tarball, mode="r:gz") as archive:
        members = archive.getmembers()
        if not members:
            raise ValueError("archive is empty")
        total_size = 0
        seen_paths: set[tuple[str, ...]] = set()
        for member in members:
            path = PurePosixPath(member.name)
            if path.is_absolute() or ".." in path.parts or not path.parts:
                raise ValueError(f"unsafe archive member path {member.name!r}")
            if path.parts in seen_paths:
                raise ValueError(f"duplicate archive member path {member.name!r}")
            seen_paths.add(path.parts)
            if path.parts[0] != expected_root:
                raise ValueError(
                    f"archive member {member.name!r} is outside expected root {expected_root!r}"
                )
            if not (member.isdir() or member.isfile()):
                raise ValueError(f"archive member {member.name!r} is not a regular file or directory")
            if member.isfile():
                total_size += member.size
                if member.size > 512 * 1024 * 1024 or total_size > 2 * 1024 * 1024 * 1024:
                    raise ValueError("archive exceeds safe extraction size limits")

        for member in members:
            target = destination.joinpath(*PurePosixPath(member.name).parts)
            if member.isdir():
                target.mkdir(parents=True, exist_ok=True)
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            source = archive.extractfile(member)
            if source is None:
                raise ValueError(f"cannot read archive member {member.name!r}")
            with source, target.open("wb") as output:
                shutil.copyfileobj(source, output, length=1024 * 1024)
            target.chmod(0o755 if member.mode & 0o111 else 0o644)
    root = destination / expected_root
    if not root.is_dir():
        raise ValueError(f"archive did not contain expected root directory {expected_root!r}")
    return root


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(1024 * 1024):
            digest.update(chunk)
    return digest.hexdigest()


def verify_package(root: Path, version: str) -> None:
    required = {
        "bin/onecat",
        "lib/lib1cat_sm70.so",
        "install.sh",
        "LICENSE",
        "NOTICE",
        "SHA256SUMS",
    }
    missing = sorted(item for item in required if not (root / item).is_file())
    if missing:
        raise ValueError(f"release package is missing required files: {missing}")

    sums = parse_sha256sums((root / "SHA256SUMS").read_text(encoding="utf-8"))
    manifest_required = required - {"SHA256SUMS"}
    if not manifest_required.issubset(sums):
        raise ValueError(
            f"SHA256SUMS does not cover required files: {sorted(manifest_required - set(sums))}"
        )
    optional_manifest = {"LICENSES/Apache-2.0.txt"}
    expected_manifest = manifest_required | {
        item for item in optional_manifest if (root / item).is_file()
    }
    for relative, expected in sums.items():
        path = root / relative
        if not path.is_file():
            raise ValueError(f"SHA256SUMS lists missing file {relative!r}")
        actual = sha256_file(path)
        if actual != expected:
            raise ValueError(f"internal checksum mismatch for {relative}: {actual} != {expected}")

    if set(sums) != expected_manifest:
        raise ValueError(
            f"SHA256SUMS has unexpected file set: expected {sorted(expected_manifest)}, "
            f"got {sorted(sums)}"
        )


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--metadata", required=True)
    parser.add_argument("--work-dir", required=True)
    args = parser.parse_args()

    metadata = json.loads(Path(args.metadata).read_text(encoding="utf-8"))
    work = Path(args.work_dir)
    downloads = work / "downloads"
    extract_dir = work / "extracted"
    downloads.mkdir(parents=True, exist_ok=True)
    if extract_dir.exists():
        shutil.rmtree(extract_dir)

    tarball_asset = metadata["assets"]["tarball"]
    checksum_asset = metadata["assets"]["checksum"]
    tarball = downloads / tarball_asset["name"]
    checksum = downloads / checksum_asset["name"]
    download_verified(tarball_asset, tarball)
    download_verified(checksum_asset, checksum)

    checksum_text = checksum.read_text(encoding="utf-8")
    checksum_value = parse_sha256_file(checksum_text, tarball_asset["name"])
    if checksum_value != tarball_asset["sha256"]:
        raise ValueError(
            f".sha256 value {checksum_value} does not match GitHub tarball digest "
            f"{tarball_asset['sha256']}"
        )

    expected_root = f"1catrt-{metadata['version']}-linux-x86_64-sm70-thin"
    root = safe_extract(tarball, extract_dir, expected_root)
    verify_package(root, metadata["version"])
    (work / "package-root.txt").write_text(str(root) + "\n", encoding="utf-8")
    print(
        f"verified {tarball_asset['name']}: size={tarball_asset['size']} "
        f"sha256={tarball_asset['sha256']} and checksum asset"
    )
    print(f"package_root={root}")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (ValueError, RuntimeError, OSError, KeyError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        raise SystemExit(1)
