"""Keep rfresh2's Baritone source in this repo, with full history, and tie each release to its commit.

rfresh2 keeps one branch per Minecraft version (e.g. "26.1.2"). Each is copied here as "source/26.1.2",
and every release tag points at the source commit its jars were built from, so the release's
"Source code" downloads are the actual Baritone code.

Pushes go to `push_url` (a deploy-key SSH URL in CI) using whatever GIT_SSH_COMMAND the environment
sets; this module never handles keys itself. With `push_url=None` nothing is pushed (dry run).
"""

from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path

RFRESH2_REPO_URL = "https://github.com/rfresh2/baritone.git"
SOURCE_BRANCH_PREFIX = "source/"
OWN_WORKFLOWS = frozenset({".github/workflows/sync.yml", ".github/workflows/allminecraft.yml"})

MC_VERSION_BRANCH = re.compile(r"\d+(\.\d+)+")
SNAPSHOT_TIMESTAMP = re.compile(r"(\d{4})(\d{2})(\d{2})\.(\d{2})(\d{2})(\d{2})")


def is_mc_version_branch(name: str) -> bool:
    return MC_VERSION_BRANCH.fullmatch(name) is not None


def snapshot_to_iso(timestamp: str) -> str:
    """Maven snapshot timestamp (UTC) "20260919.053102" -> "2026-09-19T05:31:02Z"."""
    match = SNAPSHOT_TIMESTAMP.fullmatch(timestamp)
    if not match:
        raise ValueError(f"Unexpected snapshot timestamp {timestamp!r}")
    year, month, day, hour, minute, second = match.groups()
    return f"{year}-{month}-{day}T{hour}:{minute}:{second}Z"


class SourceMirror:
    def __init__(self, work_dir: Path, push_url: str | None):
        self.work_dir = Path(work_dir)
        self.push_url = push_url

    def _git(self, *args: str, check: bool = True) -> subprocess.CompletedProcess:
        return subprocess.run(
            ["git", "-C", str(self.work_dir), *args], check=check, capture_output=True, text=True
        )

    def fetch(self) -> list[str]:
        """Fetch every Minecraft-version branch of rfresh2's repo, full history, as source/<branch>."""
        if not (self.work_dir / "HEAD").exists():
            self.work_dir.mkdir(parents=True, exist_ok=True)
            self._git("init", "-q", "--bare")
        heads = self._git("ls-remote", "--heads", RFRESH2_REPO_URL).stdout
        branches = sorted(
            name for line in heads.splitlines()
            if is_mc_version_branch(name := line.split("\trefs/heads/", 1)[-1].strip())
        )
        refspecs = [f"+refs/heads/{b}:refs/heads/{SOURCE_BRANCH_PREFIX}{b}" for b in branches]
        if refspecs:
            self._git("fetch", "-q", "--no-tags", RFRESH2_REPO_URL, *refspecs)
        return branches

    def push_branches(self) -> None:
        """Force-update source/* to follow rfresh2. Commits a release tag points at stay alive via the tag."""
        if self.push_url is None:
            return
        prefix = f"refs/heads/{SOURCE_BRANCH_PREFIX}"
        self._git("push", "-q", "--force", self.push_url, f"{prefix}*:{prefix}*")

    def commit_at(self, branch: str, timestamp: str) -> str | None:
        """Newest commit on source/<branch> at or before the build's Maven timestamp."""
        ref = f"refs/heads/{SOURCE_BRANCH_PREFIX}{branch}"
        if self._git("rev-parse", "--verify", "--quiet", ref, check=False).returncode != 0:
            return None
        sha = self._git("rev-list", "-1", f"--before={snapshot_to_iso(timestamp)}", ref).stdout.strip()
        return sha or None

    def push_tag(self, tag: str, sha: str) -> str:
        """Point release tag `tag` at `sha` on the remote and return the commit the tag points at.

        Safe to repeat and never moves an existing tag: if an earlier run already pushed it (and then failed
        before the release was created), that commit was matched when the source was current, so it wins
        even if rfresh2 has rewritten the branch since.
        """
        if self.push_url is None:
            return sha
        ref = f"refs/tags/{tag}"
        remote = self._git("ls-remote", self.push_url, ref).stdout.split()
        if remote:
            return remote[0]
        self._git("update-ref", ref, sha)
        self._git("push", "-q", self.push_url, ref)
        return sha


def disable_foreign_workflows(repo: str) -> list[str]:
    """Disable every active workflow that isn't ours (rfresh2's CI arrives with the source branches)."""
    listing = subprocess.run(
        ["gh", "api", f"repos/{repo}/actions/workflows?per_page=100"],
        check=True, capture_output=True, text=True,
    )
    disabled = []
    for workflow in json.loads(listing.stdout)["workflows"]:
        if workflow["state"] != "active" or workflow["path"] in OWN_WORKFLOWS:
            continue
        subprocess.run(
            ["gh", "api", "-X", "PUT", f"repos/{repo}/actions/workflows/{workflow['id']}/disable"],
            check=True, capture_output=True, text=True,
        )
        disabled.append(workflow["path"])
    return disabled
