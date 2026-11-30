import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

from official_releases import OfficialRelease  # noqa: E402
import version_table  # noqa: E402

REPO = "KiLABGaming/baritone-early-builds"


def official(tag, *mc_versions):
    return OfficialRelease(tag, f"https://github.com/cabaletta/baritone/releases/tag/{tag}", "2026-09-23T00:00:00Z",
                           mc_versions)


class RenderTableTest(unittest.TestCase):
    def test_rows_newest_first_with_right_links(self):
        table = version_table.render_table(
            {"26.3": official("v1.20.0", "26.3"), "1.12.2": official("v1.2.19", "1.12.2")},
            {"26.1.2": "26.1.2-snapshot.20260920.101500"},
            REPO,
        )
        rows = [line for line in table.splitlines() if line.startswith("| ") and "Minecraft" not in line]
        self.assertEqual([row.split("|")[1].strip() for row in rows], ["26.3", "26.1.2", "1.12.2"])
        self.assertIn(f"{REPO}/releases/tag/26.1.2-snapshot.20260920.101500", rows[1])
        self.assertIn("Early build", rows[1])
        self.assertIn("cabaletta/baritone/releases/tag/v1.20.0", rows[0])
        self.assertIn("Official", rows[0])

    def test_official_wins_when_version_is_in_both(self):
        table = version_table.render_table(
            {"26.1.2": official("v1.21.0", "26.1.2")}, {"26.1.2": "26.1.2-snapshot.20260920.101500"}, REPO
        )
        row = next(line for line in table.splitlines() if line.startswith("| 26.1.2"))
        self.assertIn("Official", row)
        self.assertNotIn("Early build", row)


class ReplaceTableTest(unittest.TestCase):
    README = f"intro\n{version_table.TABLE_START}\nold table\n{version_table.TABLE_END}\noutro\n"

    def test_replaces_only_between_markers(self):
        result = version_table.replace_table(self.README, "NEW")
        self.assertEqual(result, f"intro\n{version_table.TABLE_START}\nNEW\n{version_table.TABLE_END}\noutro\n")

    def test_missing_marker_raises(self):
        with self.assertRaises(ValueError):
            version_table.replace_table(f"intro\n{version_table.TABLE_START}\nold\n", "NEW")

    def test_markers_out_of_order_raise(self):
        with self.assertRaises(ValueError):
            version_table.replace_table(f"{version_table.TABLE_END}\nold\n{version_table.TABLE_START}\n", "NEW")


if __name__ == "__main__":
    unittest.main()
