from __future__ import annotations

import hashlib
import io
import json
import sys
import tarfile
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from cleanup_legacy_stable_aliases import (  # noqa: E402
    isolated_package_version,
    isolation_manifest,
)
from fetch_stable import safe_extract, verify_package  # noqa: E402
from release_policy import (  # noqa: E402
    Version,
    decide_rolling,
    eligible_stable_releases,
    extract_workspace_version,
    is_valid_rolling_tag,
    normalize_sha256,
    official_release_tags,
    package_license_expression,
    parse_sha256_file,
    parse_sha256sums,
    parse_stable_version,
    registry_tag_violation,
    relevant_build_inputs,
    resolve_requested_stable,
    rolling_change_requires_build,
    rolling_tag,
    rolling_tag_version,
    rolling_tags,
    select_latest_stable,
    shanghai_date,
    stable_tags,
    validate_asset_metadata,
    validate_docker_tag,
)
from stage_artifact import main as stage_artifact_main  # noqa: E402
from verify_registry import expected_labels, validate_metadata  # noqa: E402


def asset(name: str, digest_char: str = "a") -> dict:
    return {
        "name": name,
        "state": "uploaded",
        "size": 123,
        "digest": f"sha256:{digest_char * 64}",
        "browser_download_url": (
            "https://github.com/1CatAI/1CatRT/releases/download/example/" + name
        ),
    }


def release(
    tag: str,
    *,
    version: str = "2.0.0",
    published_at: str = "2026-12-18T00:00:00Z",
    draft: bool = False,
    prerelease: bool = False,
    assets: list[dict] | None = None,
) -> dict:
    if assets is None:
        tarball = f"1catrt-{version}-linux-x86_64-sm70-thin.tar.gz"
        assets = [asset(tarball), asset(f"{tarball}.sha256", "b")]
    return {
        "tag_name": tag,
        "draft": draft,
        "prerelease": prerelease,
        "published_at": published_at,
        "html_url": f"https://github.com/1CatAI/1CatRT/releases/tag/{tag}",
        "assets": assets,
    }


def rolling_metadata(tag: str = "v2.0.0-20261218") -> dict:
    return {
        "schema": 1,
        "repository": "1CatAI/1CatRT",
        "channel": "rolling",
        "version": "2.0.0",
        "source_sha": "a" * 40,
        "tag": tag,
        "rolling_date": "20261218",
        "targets": [tag],
        "immutable_tags": [tag],
        "aliases": [],
        "latest_digest_before": None,
        "assets": {
            "tarball": {
                "name": "1catrt-2.0.0-linux-x86_64-sm70-thin.tar.gz",
                "size": 123,
                "sha256": "c" * 64,
            }
        },
    }


def stable_metadata(*, is_latest: bool = True) -> dict:
    tag = "v2.0.0-a"
    aliases = ["latest"] if is_latest else []
    return {
        "schema": 1,
        "repository": "1CatAI/1CatRT",
        "channel": "stable",
        "version": "2.0.0",
        "source_sha": "d" * 40,
        "release_tag": tag,
        "tag": tag,
        "immutable_tag": tag,
        "immutable_tags": [tag],
        "aliases": aliases,
        "targets": [tag] + aliases,
        "is_latest": is_latest,
        "assets": {
            "tarball": {
                "name": "1catrt-2.0.0-linux-x86_64-sm70-thin.tar.gz",
                "size": 123,
                "sha256": "e" * 64,
            }
        },
    }


class StableSelectionTests(unittest.TestCase):
    def test_only_formal_releases_with_one_verifiable_thin_package_are_eligible(self) -> None:
        releases = [
            release("draft", draft=True),
            release("prerelease", prerelease=True),
            release("no-thin", assets=[]),
            release(
                "two-thin",
                assets=[
                    asset("1catrt-2.0.0-linux-x86_64-sm70-thin.tar.gz"),
                    asset("1catrt-2.0.0-linux-x86_64-sm70-thin.tar.gz"),
                    asset("1catrt-2.0.0-linux-x86_64-sm70-thin.tar.gz.sha256", "b"),
                ],
            ),
            release("v1.6.1", version="1.6.1", assets=[]),
            release("v2.0.0-a", published_at="2026-12-18T00:00:00Z"),
            release("nightly", published_at="2026-12-17T00:00:00Z"),
        ]
        eligible = eligible_stable_releases(releases)
        self.assertEqual([item.tag for item in eligible], ["v2.0.0-a", "nightly"])
        self.assertEqual(select_latest_stable(releases).tag, "v2.0.0-a")

    def test_selection_uses_published_at_and_keeps_tag_separate_from_package_version(self) -> None:
        releases = [
            release("v9.9.9", version="2.0.0", published_at="2026-01-01T00:00:00Z"),
            release("release-current", version="2.7.3", published_at="2026-12-20T00:00:00Z"),
        ]
        selected = select_latest_stable(releases)
        self.assertEqual(selected.tag, "release-current")
        self.assertEqual(selected.artifact_version, "2.7.3")
        self.assertEqual(selected.tarball["name"], "1catrt-2.7.3-linux-x86_64-sm70-thin.tar.gz")

    def test_exact_official_tag_is_preferred_and_legacy_version_still_works(self) -> None:
        releases = [
            release("release-a", version="2.0.0"),
            release("release-b", version="2.1.0"),
        ]
        self.assertEqual(
            resolve_requested_stable(releases, "release-a").tag,
            "release-a",
        )
        self.assertEqual(
            resolve_requested_stable(releases, "2.0.0").tag,
            "release-a",
        )
        self.assertEqual(
            resolve_requested_stable(releases, "v2.1.0").tag,
            "release-b",
        )

    def test_ambiguous_legacy_version_requires_exact_release_tag(self) -> None:
        releases = [
            release("release-a", version="2.0.0"),
            release("release-b", version="2.0.0"),
        ]
        with self.assertRaisesRegex(ValueError, "multiple official release tags"):
            resolve_requested_stable(releases, "2.0.0")

    def test_requested_ineligible_exact_tag_fails_instead_of_falling_back(self) -> None:
        releases = [
            release("release-a", version="2.0.0", draft=True),
            release("release-b", version="2.0.0"),
        ]
        with self.assertRaisesRegex(ValueError, "not eligible"):
            resolve_requested_stable(releases, "release-a")

    def test_invalid_docker_tag_and_latest_conflict_fail_without_renaming(self) -> None:
        with self.assertRaisesRegex(ValueError, "not a valid Docker tag"):
            validate_docker_tag("release/tag")
        with self.assertRaisesRegex(ValueError, "conflicts"):
            stable_tags("latest", [release("latest")])

    def test_newest_stable_gets_exact_official_tag_and_latest_only(self) -> None:
        releases = [
            release("release-a", published_at="2026-01-01T00:00:00Z"),
            release("release-b", published_at="2026-02-01T00:00:00Z"),
        ]
        tags = stable_tags("release-b", releases)
        self.assertEqual(tags["immutable"], ["release-b"])
        self.assertEqual(tags["aliases"], ["latest"])
        self.assertEqual(tags["targets"], ["release-b", "latest"])

    def test_older_official_release_never_moves_latest_or_creates_aliases(self) -> None:
        releases = [
            release("release-a", published_at="2026-01-01T00:00:00Z"),
            release("release-b", published_at="2026-02-01T00:00:00Z"),
        ]
        tags = stable_tags("release-a", releases)
        self.assertEqual(tags["immutable"], ["release-a"])
        self.assertEqual(tags["aliases"], [])
        self.assertEqual(tags["targets"], ["release-a"])
        self.assertNotIn("2.0.0", tags["targets"])
        self.assertNotIn("2.0", tags["targets"])
        self.assertNotIn("2", tags["targets"])

    def test_asset_metadata_requires_upload_state_size_and_digest(self) -> None:
        valid = asset("asset.tar.gz", "c")
        self.assertEqual(
            validate_asset_metadata(valid, "asset.tar.gz")["sha256"],
            "c" * 64,
        )
        for key, bad_value in (
            ("size", 0),
            ("state", "starter"),
            ("digest", None),
            ("digest", "md5:abc"),
        ):
            broken = dict(valid)
            broken[key] = bad_value
            with self.subTest(key=key, value=bad_value), self.assertRaises(ValueError):
                validate_asset_metadata(broken, "asset.tar.gz")


class RollingPolicyTests(unittest.TestCase):
    def test_date_uses_asia_shanghai_utc_plus_eight(self) -> None:
        instant = datetime(2026, 12, 17, 16, 30, tzinfo=timezone.utc)
        self.assertEqual(shanghai_date(instant), "20261218")

    def test_rolling_has_one_dated_immutable_tag_and_no_alias(self) -> None:
        tags = rolling_tags(Version(2, 0, 0), "20261218")
        self.assertEqual(tags, ["v2.0.0-20261218"])
        self.assertTrue(is_valid_rolling_tag(tags[0]))
        self.assertFalse(is_valid_rolling_tag("v2.0.0-20261218.1"))
        self.assertNotIn("latest", tags)

    def test_rolling_tag_prefix_tracks_latest_official_stable_not_unreleased_main(self) -> None:
        releases = [
            release("v2.0.0", published_at="2026-12-18T10:03:31Z"),
            release("v1.6.1", published_at="2026-12-09T01:48:30Z"),
        ]
        tag_version = rolling_tag_version(releases)
        self.assertEqual(tag_version, Version(2, 0, 0))
        # main may already carry an unreleased Cargo package version such as 2.0.1.
        self.assertEqual(rolling_tag(tag_version, "20261222"), "v2.0.0-20261222")

    def test_invalid_dates_and_forbidden_style_are_rejected(self) -> None:
        for invalid in ("20261301", "20260230", "261218", "latest"):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                rolling_tag(Version(2, 0, 0), invalid)

    def test_same_source_on_another_day_is_skipped(self) -> None:
        source = "a" * 40
        self.assertEqual(
            decide_rolling(
                source,
                "v2.0.0-20261219",
                ["v2.0.0-20261218"],
                None,
                desired_tag_present=False,
            ),
            "skip_existing_sha",
        )

    def test_same_day_different_source_fails_closed(self) -> None:
        with self.assertRaisesRegex(ValueError, "rolling tag collision"):
            decide_rolling(
                "a" * 40,
                "v2.0.0-20261218",
                [],
                "b" * 40,
                desired_tag_present=True,
            )

    def test_existing_unprovenanced_tag_also_fails_closed(self) -> None:
        with self.assertRaisesRegex(ValueError, "without source provenance"):
            decide_rolling(
                "a" * 40,
                "v2.0.0-20261218",
                [],
                None,
                desired_tag_present=True,
            )

    def test_runtime_and_packaging_inputs_are_build_relevant(self) -> None:
        changed = [
            "crates/Cargo.toml",
            "crates/Cargo.lock",
            "crates/onecat-serve/src/lib.rs",
            "csrc/sm70/CMakeLists.txt",
            "csrc/sm70/kernels/gemm/gemm.cu",
            "rust-toolchain.toml",
            "tools/v2/package_release.sh",
            "LICENSE",
            "NOTICE",
            "LICENSES/Apache-2.0.txt",
        ]
        self.assertEqual(relevant_build_inputs(changed), sorted(changed))

    def test_docs_benchmarks_and_non_artifact_scripts_do_not_trigger_build(self) -> None:
        changed = [
            "README.md",
            "README.zh-CN.md",
            "CHANGELOG.md",
            "docs/design/architecture.md",
            "benchmarks/results.md",
            "tools/v2/check_v2_hygiene.sh",
            "tools/v2/nightly_v100.sh",
            ".github/workflows/v2-ci.yml",
            "docker/Dockerfile.v2",
        ]
        self.assertEqual(relevant_build_inputs(changed), [])
        self.assertFalse(
            rolling_change_requires_build("a" * 40, "b" * 40, changed)
        )

    def test_docs_only_history_does_not_hide_a_later_runtime_change(self) -> None:
        accumulated = [
            "README.md",
            "docs/deployment.md",
            "crates/onecat-cli/src/main.rs",
        ]
        self.assertTrue(
            rolling_change_requires_build("a" * 40, "c" * 40, accumulated)
        )

    def test_same_sha_and_initial_snapshot_are_idempotent_rules(self) -> None:
        sha = "a" * 40
        self.assertFalse(
            rolling_change_requires_build(sha, sha, ["crates/anything"])
        )
        self.assertTrue(rolling_change_requires_build(None, sha, []))

    def test_cross_channel_classifier_preserves_official_tags_and_rejects_aliases(self) -> None:
        official = {
            "nightly",
            "2.0.0",
            "release-a",
            "v2.0.0-20261218",
        }
        self.assertIsNone(registry_tag_violation("nightly", official, "stable"))
        self.assertIsNone(registry_tag_violation("2.0.0", official, "stable"))
        self.assertIsNone(registry_tag_violation("v2.0.0-20261218", official, "stable"))
        self.assertIsNone(registry_tag_violation("latest", official, "stable"))
        self.assertIsNone(
            registry_tag_violation("v2.0.0-20261219", official, "rolling")
        )
        self.assertIn(
            "retired self-created numeric alias",
            registry_tag_violation("2.0.0", set(), "stable"),
        )
        self.assertIn(
            "unsupported self-created tag",
            registry_tag_violation("nightly", set(), "stable"),
        )
        self.assertIn(
            "expected 'stable'",
            registry_tag_violation("nightly", official, "rolling"),
        )
        self.assertIn(
            "expected 'rolling'",
            registry_tag_violation("v2.0.0-20261219", official, "stable"),
        )
        self.assertIn(
            "not owned by the stable channel",
            registry_tag_violation("latest", official, "rolling"),
        )

    def test_official_tag_set_includes_prereleases_but_not_drafts(self) -> None:
        tags = official_release_tags(
            [
                release("stable-tag"),
                release("prerelease-tag", prerelease=True),
                release("draft-tag", draft=True),
            ]
        )
        self.assertEqual(tags, {"stable-tag", "prerelease-tag"})

    def test_metadata_validation_allows_only_exact_channel_semantics(self) -> None:
        official = {"v2.0.0-a"}
        validate_metadata(stable_metadata(), official)
        validate_metadata(rolling_metadata(), official)
        self.assertEqual(
            expected_labels(stable_metadata())["io.github.1catrt.tag"],
            "v2.0.0-a",
        )
        broken_stable = stable_metadata()
        broken_stable["aliases"] = ["stable"]
        with self.assertRaisesRegex(RuntimeError, "aliases"):
            validate_metadata(broken_stable, official)
        with self.assertRaisesRegex(RuntimeError, "conflicts with an official"):
            validate_metadata(
                rolling_metadata("v2.0.0-20261218"),
                official | {"v2.0.0-20261218"},
            )
        next_package = rolling_metadata("v2.0.0-20261222")
        next_package["version"] = "2.0.1"
        next_package["tag_version"] = "2.0.0"
        next_package["rolling_date"] = "20261222"
        next_package["assets"]["tarball"]["name"] = "1catrt-2.0.1-linux-x86_64-sm70-thin.tar.gz"
        validate_metadata(next_package, official)
        self.assertEqual(
            expected_labels(next_package)["io.github.1catrt.version"],
            "2.0.1",
        )
        self.assertEqual(
            expected_labels(next_package)["io.github.1catrt.tag"],
            "v2.0.0-20261222",
        )
        wrong_tag = dict(next_package, tag="v2.0.1-20261222", targets=["v2.0.1-20261222"])
        wrong_tag["immutable_tags"] = ["v2.0.1-20261222"]
        with self.assertRaisesRegex(RuntimeError, "stable base version"):
            validate_metadata(wrong_tag, official)


class IntegrityPolicyTests(unittest.TestCase):
    def test_checksum_file_requires_exact_asset_name(self) -> None:
        digest = "a" * 64
        name = "1catrt-2.0.0-linux-x86_64-sm70-thin.tar.gz"
        self.assertEqual(parse_sha256_file(f"{digest}  {name}\n", name), digest)
        self.assertEqual(parse_sha256_file(f"{digest} *{name}\n", name), digest)
        with self.assertRaises(ValueError):
            parse_sha256_file(f"{digest}  other.tar.gz\n", name)
        with self.assertRaises(ValueError):
            parse_sha256_file(f"{digest}  {name}\n{digest}  {name}\n", name)

    def test_checksum_manifest_rejects_traversal_duplicates_and_short_hash(self) -> None:
        digest = "b" * 64
        self.assertEqual(
            parse_sha256sums(f"{digest}  bin/onecat\n"),
            {"bin/onecat": digest},
        )
        for text in (
            f"{digest}  ../escape\n",
            f"{digest}  /absolute\n",
            f"{digest}  bin/onecat\n{digest}  bin/onecat\n",
            "abcd  bin/onecat\n",
        ):
            with self.subTest(text=text), self.assertRaises(ValueError):
                parse_sha256sums(text)

    def test_normalize_sha256_accepts_prefixed_and_plain_values(self) -> None:
        self.assertEqual(normalize_sha256("sha256:" + "d" * 64), "d" * 64)
        with self.assertRaises(ValueError):
            normalize_sha256("not-a-digest")

    def test_workspace_version_comes_from_workspace_package_not_dependency(self) -> None:
        cargo = """
[workspace.package]
version = "2.3.4"
edition = "2024"

[dependencies]
serde = { version = "1" }
"""
        self.assertEqual(str(extract_workspace_version(cargo)), "2.3.4")
        with self.assertRaises(ValueError):
            extract_workspace_version('[package]\nversion = "2.0.0"\n')

    def test_package_manifest_covers_exact_payload_but_not_itself(self) -> None:
        payload = {
            "bin/onecat": b"binary",
            "lib/lib1cat_sm70.so": b"library",
            "install.sh": b"installer",
            "LICENSE": b"license",
            "NOTICE": b"notice",
        }
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            lines = []
            for relative, content in payload.items():
                path = root / relative
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(content)
                lines.append(f"{hashlib.sha256(content).hexdigest()}  {relative}")
            (root / "SHA256SUMS").write_text(
                "\n".join(lines) + "\n",
                encoding="utf-8",
            )
            verify_package(root, "2.0.0")

    @staticmethod
    def write_thin_package(root: Path, payload: dict[str, bytes]) -> None:
        root.mkdir(parents=True, exist_ok=True)
        lines = []
        for relative, content in payload.items():
            path = root / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(content)
            lines.append(f"{hashlib.sha256(content).hexdigest()}  {relative}")
        (root / "SHA256SUMS").write_text("\n".join(lines) + "\n", encoding="utf-8")

    def test_package_manifest_accepts_only_known_apache_license_addition(self) -> None:
        base_payload = {
            "bin/onecat": b"binary",
            "lib/lib1cat_sm70.so": b"library",
            "install.sh": b"installer",
            "LICENSE": b"license\nSPDX-License-Identifier: LicenseRef-MITNC-1.0\n",
            "NOTICE": b"notice",
        }
        apache_license = {"LICENSES/Apache-2.0.txt": b"apache license"}

        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            with_apache = base / "with-apache"
            self.write_thin_package(with_apache, {**base_payload, **apache_license})
            verify_package(with_apache, "2.0.1")

            unlisted_apache = base / "unlisted-apache"
            self.write_thin_package(unlisted_apache, base_payload)
            (unlisted_apache / "LICENSES").mkdir()
            (unlisted_apache / "LICENSES" / "Apache-2.0.txt").write_bytes(b"apache license")
            with self.assertRaises(ValueError):
                verify_package(unlisted_apache, "2.0.1")

            extra_license = base / "extra-license"
            self.write_thin_package(
                extra_license,
                {**base_payload, **apache_license, "LICENSES/Other.txt": b"other"},
            )
            with self.assertRaises(ValueError):
                verify_package(extra_license, "2.0.1")

    def test_stage_artifact_stages_license_file_and_spdx_label_metadata(self) -> None:
        self.assertEqual(package_license_expression("plain Apache text\n"), "Apache-2.0")
        self.assertEqual(
            package_license_expression("MITNC\nSPDX-License-Identifier: LicenseRef-MITNC-1.0\n"),
            "LicenseRef-MITNC-1.0",
        )
        with self.assertRaises(ValueError):
            package_license_expression('SPDX-License-Identifier: Bad"Label\n')

        base_payload = {
            "bin/onecat": b"binary",
            "lib/lib1cat_sm70.so": b"library",
            "install.sh": b"installer",
            "LICENSE": b"MITNC\nSPDX-License-Identifier: LicenseRef-MITNC-1.0\n",
            "NOTICE": b"notice",
        }
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            for name, extra, expected_license, has_apache in (
                ("legacy", {}, "Apache-2.0", False),
                (
                    "mitnc",
                    {"LICENSES/Apache-2.0.txt": b"apache license"},
                    "LicenseRef-MITNC-1.0",
                    True,
                ),
            ):
                with self.subTest(case=name):
                    payload = dict(base_payload)
                    if not has_apache:
                        payload["LICENSE"] = b"plain Apache text\n"
                    payload.update(extra)
                    package_root = base / f"{name}-pkg"
                    self.write_thin_package(package_root, payload)
                    tarball = base / f"{name}" / "1catrt-2.0.1-linux-x86_64-sm70-thin.tar.gz"
                    tarball.parent.mkdir(parents=True, exist_ok=True)
                    tarball.write_bytes(b"archive-bytes")
                    digest = hashlib.sha256(b"archive-bytes").hexdigest()
                    Path(f"{tarball}.sha256").write_text(
                        f"{digest}  {tarball.name}\n",
                        encoding="utf-8",
                    )
                    metadata_path = base / f"{name}" / "plan.json"
                    metadata_path.write_text(
                        json.dumps(
                            {
                                "version": "2.0.1",
                                "channel": "rolling",
                                "source_sha": "a" * 40,
                                "repository": "https://github.com/1CatAI/1CatRT",
                            }
                        ),
                        encoding="utf-8",
                    )
                    out_dir = base / f"{name}" / "out"
                    argv = [
                        "stage_artifact.py",
                        "--package-root", str(package_root),
                        "--tarball", str(tarball),
                        "--metadata", str(metadata_path),
                        "--tag", "v2.0.1-20261222",
                        "--created", "2026-12-22T00:00:00Z",
                        "--out-dir", str(out_dir),
                    ]
                    with mock.patch.object(sys, "argv", argv):
                        self.assertEqual(stage_artifact_main(), 0)

                    staged_metadata = json.loads(
                        (out_dir / "metadata.json").read_text(encoding="utf-8")
                    )
                    self.assertEqual(staged_metadata["license_expression"], expected_license)
                    self.assertEqual(
                        expected_labels(staged_metadata)["org.opencontainers.image.licenses"],
                        expected_license,
                    )
                    self.assertIn(
                        f"ONECAT_LICENSE={expected_license}\n",
                        (out_dir / "build-args.env").read_text(encoding="utf-8"),
                    )
                    self.assertEqual(
                        (out_dir / "licenses" / "LICENSES" / "Apache-2.0.txt").is_file(),
                        has_apache,
                    )
                    if has_apache:
                        self.assertEqual(
                            (out_dir / "licenses" / "LICENSES" / "Apache-2.0.txt").read_bytes(),
                            b"apache license",
                        )

    def test_safe_extract_rejects_traversal_links_and_duplicate_members(self) -> None:
        root_name = "1catrt-2.0.0-linux-x86_64-sm70-thin"
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            cases: list[tuple[str, list[tarfile.TarInfo]]] = []

            traversal = tarfile.TarInfo(f"{root_name}/../escape")
            traversal.size = 0
            cases.append(("traversal", [traversal]))

            link = tarfile.TarInfo(f"{root_name}/link")
            link.type = tarfile.SYMTYPE
            link.linkname = "target"
            cases.append(("link", [link]))

            duplicate_one = tarfile.TarInfo(f"{root_name}/same")
            duplicate_one.size = 0
            duplicate_two = tarfile.TarInfo(f"{root_name}/same")
            duplicate_two.size = 0
            cases.append(("duplicate", [duplicate_one, duplicate_two]))

            for name, members in cases:
                archive_path = base / f"{name}.tar.gz"
                with tarfile.open(archive_path, "w:gz") as archive:
                    for member in members:
                        archive.addfile(member, io.BytesIO(b""))
                with self.subTest(case=name), self.assertRaises(ValueError):
                    safe_extract(archive_path, base / name, root_name)

    def test_isolation_manifest_changes_only_manifest_identity_and_media_type(self) -> None:
        original = json.dumps(
            {
                "schemaVersion": 2,
                "mediaType": "application/vnd.docker.distribution.manifest.v2+json",
                "config": {
                    "mediaType": "application/vnd.docker.container.image.v1+json",
                    "size": 1,
                    "digest": "sha256:" + "1" * 64,
                },
                "layers": [],
            },
            separators=(",", ":"),
        ).encode()
        isolated, media_type = isolation_manifest(original)
        document = json.loads(isolated)
        self.assertEqual(media_type, "application/vnd.oci.image.manifest.v1+json")
        self.assertEqual(document["mediaType"], media_type)
        self.assertEqual(document["config"]["digest"], "sha256:" + "1" * 64)
        self.assertEqual(document["layers"], [])
        self.assertNotEqual(hashlib.sha256(original).digest(), hashlib.sha256(isolated).digest())
        self.assertIn("io.github.1catrt.retired-alias-isolation", document["annotations"])

    def test_package_version_selection_requires_exact_retired_tags_and_digest(self) -> None:
        digest = "sha256:" + "9" * 64
        target = {
            "id": 7,
            "name": digest,
            "metadata": {
                "container": {
                    "tags": ["2", "2.0", "2.0.0"],
                }
            },
        }
        selected = isolated_package_version(
            [target],
            {"2", "2.0", "2.0.0"},
            digest,
        )
        self.assertEqual(selected["id"], 7)
        with self.assertRaisesRegex(RuntimeError, "different digest"):
            isolated_package_version(
                [target],
                {"2", "2.0", "2.0.0"},
                "sha256:" + "8" * 64,
            )
        with self.assertRaisesRegex(RuntimeError, "exactly one"):
            isolated_package_version(
                [target],
                {"2", "2.0"},
                digest,
            )


class RepositoryContractTests(unittest.TestCase):
    def test_shared_dockerfile_contract(self) -> None:
        dockerfile = (ROOT / "Dockerfile").read_text(encoding="utf-8")
        self.assertIn(
            "FROM --platform=linux/amd64 ubuntu:22.04@"
            "sha256:f8094bc50f643efc04935a4bc01e4050c7e117cfaefc6653c8215aa876f7762f AS runtime",
            dockerfile,
        )
        self.assertIn(
            "FROM --platform=linux/amd64 nvidia/cuda:12.8.0-runtime-ubuntu22.04@"
            "sha256:a5dc56795348ea8fe46305612afaf7f9882cb438b08a582d4e5bd762369d7922 AS cuda-runtime",
            dockerfile,
        )
        self.assertIn("libcudart.so.12*", dockerfile)
        self.assertIn("libcublas.so.12*", dockerfile)
        self.assertIn("libcublasLt.so.12*", dockerfile)
        self.assertNotIn("apt-get", dockerfile)
        self.assertIn('ONECAT_BACKEND_LIB_DIR="/usr/local/lib"', dockerfile)
        self.assertIn('ONECAT_CACHE_DIR="/var/cache/onecat/packs"', dockerfile)
        self.assertIn('org.opencontainers.image.licenses="${ONECAT_LICENSE}"', dockerfile)
        self.assertIn("COPY --chown=root:root licenses /usr/local/share/licenses/1catrt", dockerfile)
        self.assertIn("HEALTHCHECK", dockerfile)
        self.assertIn("USER onecat:onecat", dockerfile)

    def test_both_publication_workflows_are_daily_manual_and_serialized(self) -> None:
        for name in ("stable.yml", "rolling.yml"):
            workflow = (ROOT / ".github" / "workflows" / name).read_text(
                encoding="utf-8"
            )
            with self.subTest(workflow=name):
                self.assertRegex(workflow, r'(?m)^\s+- cron: "[0-9*/ ,-]+"$')
                self.assertIn("workflow_dispatch:", workflow)
                self.assertIn("group: 1catrt-registry-publish", workflow)

    def test_stable_input_is_passed_through_environment_and_rechecked_before_mutation(self) -> None:
        workflow = (ROOT / ".github" / "workflows" / "stable.yml").read_text(
            encoding="utf-8"
        )
        self.assertIn("release_tag:", workflow)
        self.assertIn("REQUESTED_RELEASE: ${{ inputs.release_tag }}", workflow)
        self.assertNotIn('--requested "${{ inputs', workflow)
        self.assertIn("Re-resolve immediately before registry mutation", workflow)
        self.assertIn('--scope immutable', workflow)

    def test_rolling_build_and_publish_are_separate_jobs(self) -> None:
        workflow = (ROOT / ".github" / "workflows" / "rolling.yml").read_text(
            encoding="utf-8"
        )
        self.assertIn("  build:\n", workflow)
        self.assertIn("  publish:\n", workflow)
        self.assertIn("needs: [plan, build]", workflow)
        self.assertIn("needs.plan.outputs.should_build == 'true'", workflow)
        self.assertIn("nvidia/cuda:12.8.0-devel-ubuntu22.04@", workflow)
        self.assertIn("--locked --bin onecat", workflow)

    def test_english_homepage_links_both_complete_chinese_editions(self) -> None:
        readme = (ROOT / "README.md").read_text(encoding="utf-8")
        self.assertTrue(readme.startswith("# 1CatRT-docker\n"))
        self.assertIn("[简体中文](README.zh-CN.md)", readme)
        self.assertIn("[繁體中文](README.zh-TW.md)", readme)
        self.assertTrue((ROOT / "README.zh-CN.md").is_file())
        self.assertTrue((ROOT / "README.zh-TW.md").is_file())

    def test_readmes_document_final_tag_and_build_input_policy(self) -> None:
        required = (
            "`latest`",
            "v2.0.0-20261218",
            "`crates/**`",
            "`csrc/sm70/**`",
            "`rust-toolchain.toml`",
            "`tools/v2/package_release.sh`",
            "`LICENSES/**`",
            "ubuntu:22.04@sha256:f8094bc50f643efc04935a4bc01e4050c7e117cfaefc6653c8215aa876f7762f",
            "nvidia/cuda:12.8.0-runtime-ubuntu22.04@sha256:a5dc56795348ea8fe46305612afaf7f9882cb438b08a582d4e5bd762369d7922",
            "io.github.1catrt.v100-hardware-validated=false",
            "uv run",
        )
        for name in ("README.md", "README.zh-CN.md", "README.zh-TW.md"):
            text = (ROOT / name).read_text(encoding="utf-8")
            with self.subTest(readme=name):
                for token in required:
                    self.assertIn(token, text)

    def test_traditional_readme_uses_traditional_prose(self) -> None:
        text = (ROOT / "README.zh-TW.md").read_text(encoding="utf-8")
        self.assertIn("專案", text)
        self.assertIn("驗證", text)
        self.assertIn("映像", text)
        self.assertNotIn("对官方", text)


if __name__ == "__main__":
    unittest.main()
