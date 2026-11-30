import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

import source_mirror  # noqa: E402


def git(*args, cwd, env=None):
    result = subprocess.run(
        ["git", *args], cwd=cwd, check=True, capture_output=True, text=True, env={**os.environ, **(env or {})}
    )
    return result.stdout.strip()


def commit(repo, message, date):
    env = {"GIT_AUTHOR_DATE": date, "GIT_COMMITTER_DATE": date}
    git("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "--allow-empty", "-m", message,
        cwd=repo, env=env)
    return git("rev-parse", "HEAD", cwd=repo)


class PureFunctionsTest(unittest.TestCase):
    def test_is_mc_version_branch(self):
        for name in ("1.21.11", "26.1.2", "1.21"):
            self.assertTrue(source_mirror.is_mc_version_branch(name), name)
        for name in ("1.21.1-compat", "master", "neo-1.21.11", "26"):
            self.assertFalse(source_mirror.is_mc_version_branch(name), name)

    def test_snapshot_to_iso(self):
        self.assertEqual(source_mirror.snapshot_to_iso("20260919.053102"), "2026-09-19T05:31:02Z")

    def test_snapshot_to_iso_rejects_garbage(self):
        with self.assertRaises(ValueError):
            source_mirror.snapshot_to_iso("garbage")


class SourceMirrorTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        tmp = Path(self._tmp.name)
        self.upstream = tmp / "upstream"
        self.upstream.mkdir()
        git("init", "-q", "-b", "26.1.2", cwd=self.upstream)
        self.first = commit(self.upstream, "first", "2026-09-10T00:00:00Z")
        self.second = commit(self.upstream, "second", "2026-09-20T00:00:00Z")
        git("branch", "feature-x", cwd=self.upstream)

        self.origin = tmp / "origin.git"
        git("init", "-q", "--bare", str(self.origin), cwd=tmp)
        self.work_dir = tmp / "work"

        patcher = mock.patch.object(source_mirror, "RFRESH2_REPO_URL", str(self.upstream))
        patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(self._tmp.cleanup)

    def origin_refs(self):
        return git("for-each-ref", "--format=%(refname) %(objectname)", cwd=self.origin)

    def test_fetch_copies_only_version_branches(self):
        mirror = source_mirror.SourceMirror(self.work_dir, None)
        self.assertEqual(mirror.fetch(), ["26.1.2"])
        self.assertEqual(git("rev-parse", "refs/heads/source/26.1.2", cwd=self.work_dir), self.second)

    def test_commit_at_picks_newest_commit_before_timestamp(self):
        mirror = source_mirror.SourceMirror(self.work_dir, None)
        mirror.fetch()
        self.assertEqual(mirror.commit_at("26.1.2", "20260915.000000"), self.first)
        self.assertEqual(mirror.commit_at("26.1.2", "20260921.000000"), self.second)

    def test_commit_at_returns_none_when_nothing_matches(self):
        mirror = source_mirror.SourceMirror(self.work_dir, None)
        mirror.fetch()
        self.assertIsNone(mirror.commit_at("26.1.2", "20260101.000000"))
        self.assertIsNone(mirror.commit_at("9.9", "20260921.000000"))

    def test_push_branches_and_tags(self):
        mirror = source_mirror.SourceMirror(self.work_dir, str(self.origin))
        mirror.fetch()
        mirror.push_branches()
        self.assertIn(f"refs/heads/source/26.1.2 {self.second}", self.origin_refs())

        tag = "26.1.2-snapshot.20260920.000000"
        self.assertEqual(mirror.push_tag(tag, self.second), self.second)
        self.assertEqual(mirror.push_tag(tag, self.second), self.second)  # idempotent
        self.assertIn(f"refs/tags/{tag} {self.second}", self.origin_refs())

    def test_existing_tag_wins_over_a_rematched_commit(self):
        # A previous run tagged `second`, then failed to create the release. If rfresh2 has rewritten the
        # branch since, the match differs; the tag is kept and its commit used, never moved.
        mirror = source_mirror.SourceMirror(self.work_dir, str(self.origin))
        mirror.fetch()
        tag = "26.1.2-snapshot.20260920.000000"
        mirror.push_tag(tag, self.second)
        self.assertEqual(mirror.push_tag(tag, self.first), self.second)
        self.assertIn(f"refs/tags/{tag} {self.second}", self.origin_refs())

    def test_dry_run_pushes_nothing(self):
        mirror = source_mirror.SourceMirror(self.work_dir, None)
        mirror.fetch()
        mirror.push_branches()
        mirror.push_tag("26.1.2-snapshot.20260920.000000", self.second)
        self.assertEqual(self.origin_refs(), "")


class DisableForeignWorkflowsTest(unittest.TestCase):
    def test_disables_only_active_foreign_workflows(self):
        workflows = {"workflows": [
            {"id": 1, "path": ".github/workflows/sync.yml", "state": "active"},
            {"id": 4, "path": ".github/workflows/allminecraft.yml", "state": "active"},
            {"id": 2, "path": ".github/workflows/gradle_build.yml", "state": "active"},
            {"id": 3, "path": ".github/workflows/run_tests.yml", "state": "disabled_manually"},
        ]}
        calls = []

        def fake_run(args, **kwargs):
            calls.append(args)
            stdout = json.dumps(workflows) if "PUT" not in args else ""
            return subprocess.CompletedProcess(args, 0, stdout=stdout, stderr="")

        with mock.patch.object(source_mirror.subprocess, "run", side_effect=fake_run):
            disabled = source_mirror.disable_foreign_workflows("KiLABGaming/baritone-early-builds")

        self.assertEqual(disabled, [".github/workflows/gradle_build.yml"])
        puts = [args for args in calls if "PUT" in args]
        self.assertEqual(len(puts), 1)
        self.assertIn("repos/KiLABGaming/baritone-early-builds/actions/workflows/2/disable", puts[0])


if __name__ == "__main__":
    unittest.main()
