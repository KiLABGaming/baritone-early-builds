import json
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

import official_releases as official  # noqa: E402
import sync_releases as sync  # noqa: E402

VERSIONS_XML = b"""<?xml version="1.0" encoding="UTF-8"?>
<metadata>
  <versioning>
    <versions>
      <version>1.21.5</version>
      <version>1.21.11-SNAPSHOT</version>
    </versions>
  </versioning>
</metadata>"""

SNAPSHOT_XML = b"""<?xml version="1.0" encoding="UTF-8"?>
<metadata modelVersion="1.1.0">
  <versioning>
    <snapshotVersions>
      <snapshotVersion><extension>pom</extension><value>1.21.11-20260919.053102-4</value></snapshotVersion>
      <snapshotVersion><extension>jar</extension><value>1.21.11-20260919.053102-4</value></snapshotVersion>
    </snapshotVersions>
  </versioning>
</metadata>"""


class MetadataParsingTest(unittest.TestCase):
    def test_parse_versions(self):
        self.assertEqual(sync.parse_versions(VERSIONS_XML), ["1.21.5", "1.21.11-SNAPSHOT"])

    def test_parse_snapshot_jar_value_ignores_pom(self):
        self.assertEqual(sync.parse_snapshot_jar_value(SNAPSHOT_XML), "1.21.11-20260919.053102-4")

    def test_snapshot_timestamp(self):
        self.assertEqual(
            sync.snapshot_timestamp("1.21.11-20260919.053102-4", "1.21.11-SNAPSHOT"), "20260919.053102"
        )

    def test_snapshot_timestamp_rejects_unexpected_value(self):
        with self.assertRaises(ValueError):
            sync.snapshot_timestamp("garbage", "1.21.11-SNAPSHOT")


class TaggingTest(unittest.TestCase):
    def test_release_tag_is_plain_version(self):
        self.assertEqual(sync.build_tag("1.21.5", [None, None]), "1.21.5")

    def test_snapshot_tag_uses_newest_loader_timestamp(self):
        tag = sync.build_tag("1.21.11", ["20260919.053102", "20260920.010000", None])
        self.assertEqual(tag, "1.21.11-snapshot.20260920.010000")

    def test_version_sort_is_numeric(self):
        versions = ["26.1", "1.21.10", "1.21.9", "1.21"]
        self.assertEqual(sorted(versions, key=sync.version_sort_key), ["1.21", "1.21.9", "1.21.10", "26.1"])


def snapshot_build(mc_version, timestamp="20260920.101500"):
    build = sync.Build(f"{mc_version}-SNAPSHOT")
    for loader in ("fabric", "neoforge"):
        name = f"baritone-{loader}-{mc_version}-{timestamp}-1.jar"
        build.jars.append(sync.LoaderJar(loader, name, f"{sync.MAVEN_BASE}/baritone-{loader}/{name}", timestamp))
    return build


OFFICIAL_26_1_2 = official.OfficialRelease(
    "v1.21.0", "https://github.com/cabaletta/baritone/releases/tag/v1.21.0", "2027-01-01T00:00:00Z", ("26.1.2",)
)


class GapBuildsTest(unittest.TestCase):
    def test_keeps_only_versions_without_official_release(self):
        builds = [snapshot_build("1.21.11"), snapshot_build("26.1.2")]
        gap = sync.gap_builds(builds, {"1.21.11": OFFICIAL_26_1_2})
        self.assertEqual([b.mc_version for b in gap], ["26.1.2"])

    def test_build_timestamp(self):
        self.assertEqual(sync.build_timestamp(snapshot_build("26.1.2")), "20260920.101500")
        self.assertIsNone(sync.build_timestamp(sync.Build("1.21.5")))


class ReleaseNotesTest(unittest.TestCase):
    def test_notes_link_source_license_and_checksums(self):
        build = snapshot_build("26.1.2")
        verified = [
            sync.VerifiedJar(jar, Path(jar.file_name), f"{i:064x}", "sha512") for i, jar in enumerate(build.jars, 1)
        ]
        notes = sync.release_notes(build, verified, "KiLABGaming/baritone-early-builds", "abc1234def")
        for expected in (
            "isn't officially supported by Baritone yet",
            "https://github.com/KiLABGaming/baritone-early-builds/tree/abc1234def",
            "https://github.com/rfresh2/baritone/commit/abc1234def",
            "matched by build time",
            "LGPL-3.0",
            *(v.sha256 for v in verified),
        ):
            self.assertIn(expected, notes)
        self.assertNotIn(" his ", notes)


class ExistingReleasesTest(unittest.TestCase):
    def test_drafts_are_reported_separately(self):
        # A run killed mid-upload leaves a draft release; it must be retried, not treated as released.
        lines = "\n".join(json.dumps(r) for r in (
            {"tag_name": "26.1.1-snapshot.20260402.221312", "body": "notes", "draft": False},
            {"tag_name": "26.1.2-snapshot.20260919.053612", "body": "", "draft": True},
        ))
        with mock.patch.object(sync, "run_gh", return_value=lines):
            published, drafts = sync.existing_releases("KiLABGaming/baritone-early-builds")
        self.assertEqual(published, {"26.1.1-snapshot.20260402.221312": "notes"})
        self.assertEqual(drafts, {"26.1.2-snapshot.20260919.053612"})


class OfficialNoticeTest(unittest.TestCase):
    def test_prepends_notice_once(self):
        noticed = sync.with_official_notice("body", OFFICIAL_26_1_2)
        self.assertTrue(noticed.startswith(sync.OFFICIAL_NOTICE_MARKER))
        self.assertIn("Now officially supported", noticed)
        self.assertIn(OFFICIAL_26_1_2.url, noticed)
        self.assertTrue(noticed.endswith("body"))
        self.assertEqual(sync.with_official_notice(noticed, OFFICIAL_26_1_2), noticed)

    def test_newest_tag_per_mc_version(self):
        tags = ["26.1.2-snapshot.20260410.000000", "26.1.2-snapshot.20260919.053612", "26.1.1-snapshot.20260402.221312"]
        self.assertEqual(sync.newest_tags(tags), {
            "26.1.2": "26.1.2-snapshot.20260919.053612",
            "26.1.1": "26.1.1-snapshot.20260402.221312",
        })

    def test_mc_version_of_tag(self):
        self.assertEqual(sync.mc_version_of_tag("26.1.2-snapshot.20260920.101500"), "26.1.2")
        self.assertEqual(sync.mc_version_of_tag("1.21.5"), "1.21.5")


if __name__ == "__main__":
    unittest.main()
