#!/usr/bin/env python3
"""Normalize a verified upstream archive into the shared image build context."""

from __future__ import annotations

import argparse
import hashlib
import json
import shlex
import shutil
import sys
from pathlib import Path
from typing import Any

from fetch_stable import verify_package
from release_policy import package_license_expression, parse_sha256_file


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(1024 * 1024):
            digest.update(chunk)
    return digest.hexdigest()


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--package-root", required=True)
    parser.add_argument("--tarball", required=True)
    parser.add_argument("--metadata", required=True)
    parser.add_argument("--tag", required=True)
    parser.add_argument("--created", required=True)
    parser.add_argument("--out-dir", required=True)
    parser.add_argument("--github-output", default="")
    args = parser.parse_args()

    package_root = Path(args.package_root)
    tarball = Path(args.tarball)
    metadata_path = Path(args.metadata)
    metadata: dict[str, Any] = json.loads(metadata_path.read_text(encoding="utf-8"))
    verify_package(package_root, metadata["version"])

    if tarball.name != f"1catrt-{metadata['version']}-linux-x86_64-sm70-thin.tar.gz":
        raise ValueError(f"unexpected tarball name {tarball.name!r}")
    checksum_path = Path(f"{tarball}.sha256")
    if not checksum_path.is_file():
        raise ValueError(f"missing sidecar checksum {checksum_path.name}")
    actual_sha256 = sha256_file(tarball)
    sidecar_sha256 = parse_sha256_file(
        checksum_path.read_text(encoding="utf-8"),
        tarball.name,
    )
    if actual_sha256 != sidecar_sha256:
        raise ValueError(
            f"{tarball.name}: SHA-256 {actual_sha256} does not match sidecar {sidecar_sha256}"
        )
    actual_size = tarball.stat().st_size
    expected_asset = metadata.get("assets", {}).get("tarball")
    if expected_asset:
        if expected_asset.get("sha256") != actual_sha256 or expected_asset.get("size") != actual_size:
            raise ValueError("downloaded stable tarball no longer matches resolved GitHub metadata")
    metadata.setdefault("assets", {})["tarball"] = {
        "name": tarball.name,
        "size": actual_size,
        "sha256": actual_sha256,
        "digest": f"sha256:{actual_sha256}",
    }
    metadata["tag"] = args.tag
    metadata["created"] = args.created
    metadata["v100_hardware_validated"] = False
    metadata["image"] = "ghcr.io/dsyzayn/1catrt"
    license_expression = package_license_expression(
        (package_root / "LICENSE").read_text(encoding="utf-8")
    )
    metadata["license_expression"] = license_expression
    metadata["base_image"] = (
        "ubuntu:22.04@"
        "sha256:f8094bc50f643efc04935a4bc01e4050c7e117cfaefc6653c8215aa876f7762f"
    )
    metadata["cuda_source_image"] = (
        "nvidia/cuda:12.8.0-runtime-ubuntu22.04@"
        "sha256:a5dc56795348ea8fe46305612afaf7f9882cb438b08a582d4e5bd762369d7922"
    )

    out = Path(args.out_dir)
    if out.exists():
        shutil.rmtree(out)
    (out / "artifact" / "bin").mkdir(parents=True)
    (out / "artifact" / "lib").mkdir(parents=True)
    (out / "licenses").mkdir(parents=True)
    shutil.copy2(package_root / "bin" / "onecat", out / "artifact" / "bin" / "onecat")
    shutil.copy2(
        package_root / "lib" / "lib1cat_sm70.so",
        out / "artifact" / "lib" / "lib1cat_sm70.so",
    )
    shutil.copy2(package_root / "LICENSE", out / "licenses" / "LICENSE")
    shutil.copy2(package_root / "NOTICE", out / "licenses" / "NOTICE")
    apache_license = package_root / "LICENSES" / "Apache-2.0.txt"
    if apache_license.is_file():
        staged_apache = out / "licenses" / "LICENSES" / "Apache-2.0.txt"
        staged_apache.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(apache_license, staged_apache)
    (out / "provenance.json").write_text(json.dumps(metadata, indent=2) + "\n", encoding="utf-8")
    (out / "metadata.json").write_text(json.dumps(metadata, indent=2) + "\n", encoding="utf-8")

    build_args = {
        "ONECAT_CHANNEL": metadata["channel"],
        "ONECAT_VERSION": metadata["version"],
        "ONECAT_REVISION": metadata["source_sha"],
        "ONECAT_UPSTREAM_REPOSITORY": metadata["repository"],
        "ONECAT_UPSTREAM_REF": metadata.get("release_tag") or metadata["source_sha"],
        "ONECAT_TAG": args.tag,
        "ONECAT_CREATED": args.created,
        "ONECAT_ARTIFACT_NAME": tarball.name,
        "ONECAT_ARTIFACT_SHA256": actual_sha256,
        "ONECAT_ARTIFACT_SIZE": str(actual_size),
        "ONECAT_V100_HARDWARE_VALIDATED": "false",
        "ONECAT_LICENSE": license_expression,
    }
    with (out / "build-args.env").open("w", encoding="utf-8", newline="\n") as handle:
        for key, value in build_args.items():
            if "\n" in value or "\r" in value:
                raise ValueError(f"{key} must not contain a newline")
            handle.write(f"{key}={shlex.quote(value)}\n")
    if args.github_output:
        with open(args.github_output, "a", encoding="utf-8", newline="\n") as handle:
            handle.write(f"artifact_sha256={actual_sha256}\n")
            handle.write(f"artifact_size={actual_size}\n")
            handle.write(f"artifact_name={tarball.name}\n")
    print(
        f"staged shared image context at {out}: channel={metadata['channel']} "
        f"version={metadata['version']} source={metadata['source_sha']} tag={args.tag}"
    )
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (ValueError, RuntimeError, OSError, KeyError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        raise SystemExit(1)
