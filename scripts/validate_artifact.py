#!/usr/bin/env python3
"""ELF, dynamic-link, version, and CLI smoke checks before image construction."""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
from pathlib import Path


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
    args = parser.parse_args()

    root = Path(args.package_root)
    binary = root / "bin" / "onecat"
    library = root / "lib" / "lib1cat_sm70.so"
    check_elf(binary, {"$ORIGIN", "$ORIGIN/../lib"})
    check_elf(library, {"$ORIGIN"})

    env = os.environ.copy()
    env["LD_LIBRARY_PATH"] = str(root / "lib")
    for target in (binary, library):
        linked = run(["ldd", str(target)], env=env)
        if "not found" in linked:
            raise RuntimeError(f"{target.name} has unresolved shared libraries:\n{linked}")

    version_output = run([str(binary), "--version"], env=env).strip()
    expected = f"onecat {args.version}"
    if version_output != expected:
        raise RuntimeError(f"version smoke expected {expected!r}, got {version_output!r}")
    help_output = run([str(binary), "--help"], env=env)
    if "Usage:" not in help_output or "serve" not in help_output:
        raise RuntimeError("onecat --help did not advertise the serve CLI")
    run([str(binary), "serve", "--help"], env=env)
    print(
        f"artifact validation passed: ELF64 x86-64, relocatable RUNPATH, ldd clean, "
        f"version={version_output!r}, help/serve CLI smoke passed"
    )
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (ValueError, RuntimeError, OSError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        raise SystemExit(1)
