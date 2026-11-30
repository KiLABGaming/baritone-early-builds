import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

import official_releases as official  # noqa: E402


def release_json(tag, published_at, body, prerelease=False, draft=False):
    return {
        "tag_name": tag,
        "html_url": f"https://github.com/cabaletta/baritone/releases/tag/{tag}",
        "published_at": published_at,
        "body": body,
        "prerelease": prerelease,
        "draft": draft,
    }


class ParseMcVersionsTest(unittest.TestCase):
    def test_two_versions_joined_by_and(self):
        self.assertEqual(
            official.parse_mc_versions("For Minecraft 1.21.2 and 1.21.3. Forge is supported."),
            ("1.21.2", "1.21.3"),
        )

    def test_new_style_version_number(self):
        self.assertEqual(
            official.parse_mc_versions(
                "For Minecraft 26.3. Forge is supported. Fabric is supported. NeoForge is supported."
            ),
            ("26.3",),
        )

    def test_or_minecraft(self):
        self.assertEqual(
            official.parse_mc_versions("For Minecraft 1.20 OR Minecraft 1.20.1. Forge IS supported."),
            ("1.20", "1.20.1"),
        )

    def test_comma_list(self):
        self.assertEqual(
            official.parse_mc_versions("For Minecraft 1.21.6, 1.21.7 and 1.21.8. Forge is supported."),
            ("1.21.6", "1.21.7", "1.21.8"),
        )

    def test_ignores_baritone_version_token(self):
        self.assertEqual(
            official.parse_mc_versions("v1.2._ releases are for Minecraft 1.12.2 only."), ("1.12.2",)
        )

    def test_version_at_end_of_sentence(self):
        self.assertEqual(official.parse_mc_versions("This release is for 1.13. "), ("1.13",))

    def test_dont_use_and_empty(self):
        self.assertEqual(official.parse_mc_versions("Don't use. Buggy."), ())
        self.assertEqual(official.parse_mc_versions(""), ())

    def test_ignores_lines_that_dont_name_a_minecraft_version(self):
        self.assertEqual(
            official.parse_mc_versions(
                "Lots of bugfixes, I know I said hotfix 3 would be the last one with 1.0.0 compatibility"
            ),
            (),
        )
        self.assertEqual(
            official.parse_mc_versions("This will likely be the last release with compatibility with Impact 4.4."),
            (),
        )

    def test_only_first_line_counts(self):
        self.assertEqual(
            official.parse_mc_versions("For Minecraft 1.19.4 only.\nUpgraded from 1.19.3"), ("1.19.4",)
        )


class ParseReleasesTest(unittest.TestCase):
    def test_drops_prerelease_draft_and_unversioned(self):
        releases = official.parse_releases([
            release_json("v1.20.0", "2026-09-23T00:00:00Z", "For Minecraft 26.3. Forge is supported."),
            release_json("v9.0.0", "2026-10-01T00:00:00Z", "For Minecraft 99.1.", prerelease=True),
            release_json("v9.0.1", "2026-10-02T00:00:00Z", "For Minecraft 99.2.", draft=True),
            release_json("v1.2.18", "2023-08-15T00:00:00Z", "Don't use. Buggy."),
            release_json("v0.0.3", "2018-01-01T00:00:00Z", None),
        ])
        self.assertEqual([r.tag for r in releases], ["v1.20.0"])
        self.assertEqual(releases[0].mc_versions, ("26.3",))
        self.assertEqual(releases[0].url, "https://github.com/cabaletta/baritone/releases/tag/v1.20.0")


class OfficialByMcVersionTest(unittest.TestCase):
    def test_newest_release_wins(self):
        releases = official.parse_releases([
            release_json("v1.10.4", "2025-05-13T00:00:00Z", "For Minecraft 1.20.3 and 1.20.4."),
            release_json("v1.10.7", "2026-09-01T00:00:00Z", "For Minecraft 1.20.3 and 1.20.4."),
        ])
        result = official.official_by_mc_version(releases)
        self.assertEqual(result["1.20.4"].tag, "v1.10.7")
        self.assertEqual(result["1.20.3"].tag, "v1.10.7")


if __name__ == "__main__":
    unittest.main()
