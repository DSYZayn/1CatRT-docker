#!/usr/bin/env python3
"""ELF, dynamic-link, version, and CLI smoke checks before image construction."""

from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

RUNTIME_IMAGE = (
    "nvidia/cuda:12.8.0-runtime-ubuntu22.04@"
    "sha256:a5dc56795348ea8fe46305612afaf7f9882cb438b08a582d4e5bd762369d7922"
)


def run(command: list[str], *, env: dict[str, str] | None = None) -> str:
    completed = subprocess.run(
        command,
        check=False,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        env=env,
    )
    if completed.returncode != 0:
        raise RuntimeError(f"{' '.join(command)} failed:\n{completed.stdout}")
    return completed.stdout


def check_elf(path: Path, allowed_runpaths: set[str]) -> None:
    header = run(["readelf", "-h", str(path)])
    if "ELF64" not in header or "Advanced Micro Devices X86-64" not in header:
        raise RuntimeError(f"{path.name} is not an ELF64 x86-64 artifact")
    dynamic = run(["readelf", "-d", str(path)])
    forbidden = ("libtorch", "libpython", "libc10", "libATen")
    lowered = dynamic.lower()
    if any(name.lower() in lowered for name in forbidden):
        raise RuntimeError(f"{path.name} unexpectedly depends on Python or PyTorch libraries")
    for line in dynamic.splitlines():
        if "(RPATH)" not in line and "(RUNPATH)" not in line:
            continue
        value = line.rsplit("[", 1)[-1].split("]", 1)[0]
        entries = set(value.split(":")) if value else set()
        if not entries or not entries.issubset(allowed_runpaths):
            raise RuntimeError(f"{path.name} has non-relocatable RUNPATH/RPATH {value!r}")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--package-root", required=True)
    parser.add_argument("--version", required=True)
    parser.add_argument("--runtime-image", required=True)
    args = parser.parse_args()

    if args.runtime_image != RUNTIME_IMAGE:
        raise ValueError(f"runtime validation image must be exactly {RUNTIME_IMAGE}")

    root = Path(args.package_root)
    binary = root / "bin" / "onecat"
    library = root / "lib" / "lib1cat_sm70.so"
    check_elf(binary, {"$ORIGIN", "$ORIGIN/../lib"})
    check_elf(library, {"$ORIGIN"})

    smoke = r"""
set -eu
test -w /tmp
! ldd /artifact/bin/onecat | grep -q "not found"
! ldd /artifact/lib/lib1cat_sm70.so | grep -q "not found"
version_output="$(/artifact/bin/onecat --version)"
test "${version_output}" = "onecat ${EXPECTED_VERSION}"
/artifact/bin/onecat --help >/dev/null
/artifact/bin/onecat serve --help >/dev/null
printf '%s\n' "${version_output}"
"""
    output = run(
        [
            "docker",
            "run",
            "--rm",
            "--platform",
            "linux/amd64",
            "--volume",
            f"{root.resolve()}:/artifact:ro",
            "--env",
            f"EXPECTED_VERSION={args.version}",
            "--env",
            "LD_LIBRARY_PATH=/artifact/lib",
            RUNTIME_IMAGE,
            "sh",
            "-c",
            smoke,
        ]
    )
    version_output = output.strip().splitlines()[-1]
    print(
        f"artifact validation passed: ELF64 x86-64, relocatable RUNPATH, ldd clean, "
        f"version={version_output!r}, help/serve CLI smoke passed in pinned runtime image"
    )
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (ValueError, RuntimeError, OSError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        raise SystemExit(1)
