from __future__ import annotations

import sys
import tempfile
import unittest
import hashlib
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from release_policy import (  # noqa: E402
    Version,
    decide_rolling,
    eligible_stable_releases,
    extract_workspace_version,
    normalize_sha256,
    parse_sha256_file,
    parse_sha256sums,
    parse_stable_version,
    relevant_build_inputs,
    rolling_change_requires_build,
    rolling_tag,
    rolling_tags,
    select_latest_stable,
    shanghai_date,
    stable_tags,
    validate_asset_metadata,
)
from fetch_stable import verify_package  # noqa: E402


def release(tag: str, *, draft: bool = False, prerelease: bool = False) -> dict:
    return {"tag_name": tag, "draft": draft, "prerelease": prerelease}


class StableSelectionTests(unittest.TestCase):
    def test_only_official_stable_v2_releases_are_eligible(self) -> None:
        releases = [
            release("v2.0.0", draft=True),
            release("v2.1.0", prerelease=True),
            release("v1.6.1"),
            release("v2.0.0-rc1"),
            release("2.2.0"),
            release("v2.0"),
            release("v2.9.0"),
            release("v2.10.0"),
            release("v2.2.0"),
        ]
        eligible = eligible_stable_releases(releases)
        self.assertEqual([item.tag for item in eligible], ["v2.10.0", "v2.9.0", "v2.2.0"])
        self.assertEqual(select_latest_stable(releases).tag, "v2.10.0")

    def test_manual_version_is_strict_and_normalized(self) -> None:
        self.assertEqual(str(parse_stable_version("v2.0.0")), "2.0.0")
        self.assertEqual(str(parse_stable_version("2.10.3")), "2.10.3")
        for invalid in ("v2.0", "v2.0.0-rc1", "v1.6.1", "2.01.0", "v3.0.0", "latest"):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                parse_stable_version(invalid)

    def test_newest_stable_gets_official_tag_and_latest_only(self) -> None:
        releases = [release("v2.0.0"), release("v2.1.0"), release("v1.6.1")]
        tags = stable_tags(Version(2, 1, 0), releases)
        self.assertEqual(tags["immutable"], ["v2.1.0"])
        self.assertEqual(tags["aliases"], ["latest"])
        self.assertEqual(tags["targets"], ["v2.1.0", "latest"])

    def test_older_stable_never_creates_numeric_version_aliases(self) -> None:
        releases = [release("v2.0.1"), release("v2.0.0"), release("v2.1.0")]
        tags = stable_tags(Version(2, 0, 1), releases)
        self.assertEqual(tags["aliases"], [])
        self.assertNotIn("latest", tags["aliases"])
        self.assertNotIn("2.0.1", tags["targets"])
        self.assertNotIn("2.0", tags["targets"])
        self.assertNotIn("2", tags["targets"])

    def test_manual_older_stable_never_moves_aliases_backwards(self) -> None:
        releases = [release("v2.0.2"), release("v2.0.1"), release("v2.0.0")]
        tags = stable_tags(Version(2, 0, 0), releases)
        self.assertEqual(tags["immutable"], ["v2.0.0"])
        self.assertEqual(tags["aliases"], [])
        self.assertEqual(tags["targets"], ["v2.0.0"])

    def test_unreleased_requested_version_cannot_get_tags(self) -> None:
        with self.assertRaises(ValueError):
            stable_tags(Version(2, 0, 1), [release("v2.0.0")])


class RollingPolicyTests(unittest.TestCase):
    def test_date_uses_asia_shanghai_utc_plus_eight(self) -> None:
        instant = datetime(2026, 12, 17, 16, 30, tzinfo=timezone.utc)
        self.assertEqual(shanghai_date(instant), "20261218")

    def test_rolling_has_one_dated_immutable_tag_and_no_alias(self) -> None:
        tags = rolling_tags(Version(2, 0, 0), "20261218")
        self.assertEqual(tags, ["v2.0.0-20261218"])
        self.assertNotIn("latest", tags)
        self.assertFalse(any("nightly" in tag.lower() for tag in tags))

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

    def test_new_source_publishes_only_the_desired_dated_tag(self) -> None:
        self.assertEqual(
            decide_rolling(
                "a" * 40,
                "v2.0.0-20261218",
                [],
                None,
                desired_tag_present=False,
            ),
            "publish",
        )

    def test_runtime_and_packaging_inputs_are_build_relevant(self) -> None:
        changed = [
            "crates/Cargo.toml",
            "crates/Cargo.lock",
            "crates/onecat-serve/src/lib.rs",
            "csrc/sm70/CMakeLists.txt",
            "csrc/sm70/kernels/gemm/gemm.cu",
            "rust-toolchain.toml",
            "tools/v2/check_v2_hygiene.sh",
            "tools/v2/package_release.sh",
            "LICENSE",
            "NOTICE",
        ]
        self.assertEqual(relevant_build_inputs(changed), sorted(changed))

    def test_docs_benchmarks_and_ci_only_changes_do_not_trigger_build(self) -> None:
        changed = [
            "README.md",
            "README.zh-CN.md",
            "CHANGELOG.md",
            "docs/design/architecture.md",
            "benchmarks/results.md",
            "tools/v2/nightly_v100.sh",
            ".github/workflows/v2-ci.yml",
            "docker/Dockerfile.v2",
        ]
        self.assertEqual(relevant_build_inputs(changed), [])
        self.assertFalse(
            rolling_change_requires_build("a" * 40, "b" * 40, changed)
        )

    def test_docs_only_history_does_not_hide_a_later_runtime_change(self) -> None:
        baseline = "a" * 40
        head = "c" * 40
        accumulated = [
            "README.md",
            "docs/deployment.md",
            "crates/onecat-cli/src/main.rs",
        ]
        self.assertTrue(rolling_change_requires_build(baseline, head, accumulated))

    def test_same_sha_and_initial_snapshot_are_idempotent_rules(self) -> None:
        sha = "a" * 40
        self.assertFalse(rolling_change_requires_build(sha, sha, ["crates/anything"]))
        self.assertTrue(rolling_change_requires_build(None, sha, []))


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
        self.assertEqual(parse_sha256sums(f"{digest}  bin/onecat\n"), {"bin/onecat": digest})
        for text in (
            f"{digest}  ../escape\n",
            f"{digest}  /absolute\n",
            f"{digest}  bin/onecat\n{digest}  bin/onecat\n",
            "abcd  bin/onecat\n",
        ):
            with self.subTest(text=text), self.assertRaises(ValueError):
                parse_sha256sums(text)

    def test_github_asset_metadata_requires_size_uploaded_state_and_digest(self) -> None:
        digest = "c" * 64
        asset = {
            "name": "asset.tar.gz",
            "state": "uploaded",
            "size": 123,
            "digest": f"sha256:{digest}",
            "browser_download_url": "https://github.com/1CatAI/1CatRT/releases/download/v2.0.0/asset.tar.gz",
        }
        result = validate_asset_metadata(asset, "asset.tar.gz")
        self.assertEqual(result["sha256"], digest)
        for key, bad_value in (
            ("size", 0),
            ("state", "starter"),
            ("digest", None),
            ("digest", "md5:abc"),
        ):
            broken = dict(asset)
            broken[key] = bad_value
            with self.subTest(key=key, value=bad_value), self.assertRaises(ValueError):
                validate_asset_metadata(broken, "asset.tar.gz")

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
            (root / "SHA256SUMS").write_text("\n".join(lines) + "\n", encoding="utf-8")
            verify_package(root, "2.0.0")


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
        self.assertIn("ONECAT_BACKEND_LIB_DIR=\"/usr/local/lib\"", dockerfile)
        self.assertIn("ONECAT_CACHE_DIR=\"/var/cache/onecat/packs\"", dockerfile)
        self.assertIn("HEALTHCHECK", dockerfile)
        self.assertIn("USER onecat:onecat", dockerfile)

    def test_both_workflows_have_daily_schedule_and_manual_dispatch(self) -> None:
        for name in ("stable.yml", "rolling.yml"):
            workflow = (ROOT / ".github" / "workflows" / name).read_text(encoding="utf-8")
            with self.subTest(workflow=name):
                self.assertRegex(workflow, r'(?m)^\s+- cron: "[0-9*/ ,-]+"$')
                self.assertIn("workflow_dispatch:", workflow)

    def test_rolling_build_and_publish_are_separate_jobs(self) -> None:
        workflow = (ROOT / ".github" / "workflows" / "rolling.yml").read_text(
            encoding="utf-8"
        )
        self.assertIn("  build:\n", workflow)
        self.assertIn("  publish:\n", workflow)
        self.assertIn("needs: [plan, build]", workflow)
        self.assertIn("needs.plan.outputs.should_build == 'true'", workflow)
        self.assertNotIn("nightly", workflow.lower())

    def test_english_homepage_links_both_complete_chinese_editions(self) -> None:
        readme = (ROOT / "README.md").read_text(encoding="utf-8")
        self.assertTrue(readme.startswith("# 1CatRT-docker\n"))
        self.assertIn("[简体中文](README.zh-CN.md)", readme)
        self.assertIn("[繁體中文](README.zh-TW.md)", readme)
        self.assertTrue((ROOT / "README.zh-CN.md").is_file())
        self.assertTrue((ROOT / "README.zh-TW.md").is_file())

    def test_three_readmes_keep_tags_build_inputs_and_digests_aligned(self) -> None:
        required = (
            "`v2.0.0`",
            "`latest`",
            "v2.0.0-20261218",
            "`crates/**`",
            "`csrc/sm70/**`",
            "`rust-toolchain.toml`",
            "`tools/v2/check_v2_hygiene.sh`",
            "`tools/v2/package_release.sh`",
            "ubuntu:22.04@sha256:f8094bc50f643efc04935a4bc01e4050c7e117cfaefc6653c8215aa876f7762f",
            "nvidia/cuda:12.8.0-runtime-ubuntu22.04@sha256:a5dc56795348ea8fe46305612afaf7f9882cb438b08a582d4e5bd762369d7922",
            "io.github.1catrt.v100-hardware-validated=false",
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
