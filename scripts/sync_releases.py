"""Baritone Early Builds: mirror rfresh2's Baritone builds for Minecraft versions Baritone
doesn't officially release yet.

Each run:
  1. Reads Baritone's official releases to learn which Minecraft versions are officially supported.
  2. Reads rfresh2's Maven (maven.2b2t.vc) and keeps only builds for the other ("gap") versions.
  3. Copies rfresh2's version branches, full history, into this repo as source/<version>.
  4. For each new gap build: downloads every jar and verifies it against the Maven's checksum, matches
     it to its source commit, tags that commit and creates a GitHub Release with the jars.
  5. Adds a "now officially supported" notice to our releases for versions that became official.
  6. Regenerates the version table in the README.

Standard library only. Needs `git` and the `gh` CLI (authenticated via GH_TOKEN in CI) unless run
with --dry-run, which downloads and verifies everything but pushes and publishes nothing.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path

from official_releases import OfficialRelease, fetch_official_releases, official_by_mc_version
from source_mirror import SourceMirror, disable_foreign_workflows, snapshot_to_iso
from version_table import render_table, replace_table, version_sort_key

MAVEN_BASE = "https://maven.2b2t.vc/releases/com/github/rfresh2"
LOADERS = ("fabric", "forge", "neoforge")
ALLMINECRAFT_WORKFLOW = "allminecraft.yml"
SOURCE_REPO = "https://github.com/rfresh2/baritone"
UPSTREAM_REPO = "https://github.com/cabaletta/baritone"
AUTHOR_PROFILE = "https://github.com/rfresh2"
USER_AGENT = "baritone-early-builds"
DEFAULT_REPO = "KiLABGaming/baritone-early-builds"
HTTP_TIMEOUT_SECONDS = 60
MAX_WORKERS = 8

SNAPSHOT_SUFFIX = "-SNAPSHOT"


@dataclass(frozen=True)
class LoaderJar:
    loader: str
    file_name: str
    url: str
    # Snapshot timestamp like "20260919.053102"; None for full releases.
    timestamp: str | None


@dataclass
class Build:
    """All loader jars for one Maven version (e.g. "1.21.11-SNAPSHOT" or "1.21.5")."""

    maven_version: str
    jars: list[LoaderJar] = field(default_factory=list)

    @property
    def is_snapshot(self) -> bool:
        return self.maven_version.endswith(SNAPSHOT_SUFFIX)

    @property
    def mc_version(self) -> str:
        return self.maven_version.removesuffix(SNAPSHOT_SUFFIX)

    @property
    def tag(self) -> str:
        return build_tag(self.mc_version, [jar.timestamp for jar in self.jars])


def build_tag(mc_version: str, timestamps: list[str | None]) -> str:
    """Release tag for a build.

    Full releases are tagged with the plain Minecraft version ("1.21.5").
    Snapshots get the newest loader timestamp ("1.21.11-snapshot.20260919.053102"),
    so a fresh build of any loader produces a new tag and a new release.
    """
    stamps = [stamp for stamp in timestamps if stamp]
    if not stamps:
        return mc_version
    return f"{mc_version}-snapshot.{max(stamps)}"


# --------------------------------------------------------------------------- HTTP


def http_get(url: str) -> bytes:
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(request, timeout=HTTP_TIMEOUT_SECONDS) as response:
        return response.read()


def http_get_optional(url: str) -> bytes | None:
    try:
        return http_get(url)
    except urllib.error.HTTPError as error:
        if error.code == 404:
            return None
        raise


# ------------------------------------------------------------------ Maven metadata


def parse_versions(metadata_xml: bytes) -> list[str]:
    root = ET.fromstring(metadata_xml)
    return [node.text.strip() for node in root.iterfind("./versioning/versions/version") if node.text]


def parse_snapshot_jar_value(metadata_xml: bytes) -> str | None:
    """Return the resolved snapshot version ("1.21.11-20260919.053102-4") of the jar."""
    root = ET.fromstring(metadata_xml)
    for node in root.iterfind("./versioning/snapshotVersions/snapshotVersion"):
        extension = node.findtext("extension")
        classifier = node.findtext("classifier")
        if extension == "jar" and not classifier:
            return node.findtext("value")
    return None


def snapshot_timestamp(resolved_value: str, maven_version: str) -> str:
    """"1.21.11-20260919.053102-4" -> "20260919.053102"."""
    base = maven_version.removesuffix(SNAPSHOT_SUFFIX)
    match = re.fullmatch(re.escape(base) + r"-(\d{8}\.\d{6})-\d+", resolved_value)
    if not match:
        raise ValueError(f"Unexpected snapshot value {resolved_value!r} for {maven_version}")
    return match.group(1)


def artifact_base(loader: str) -> str:
    return f"{MAVEN_BASE}/baritone-{loader}"


def list_loader_versions(loader: str) -> list[str]:
    metadata = http_get_optional(f"{artifact_base(loader)}/maven-metadata.xml")
    return parse_versions(metadata) if metadata else []


def resolve_jar(loader: str, maven_version: str) -> LoaderJar | None:
    version_url = f"{artifact_base(loader)}/{maven_version}"
    if not maven_version.endswith(SNAPSHOT_SUFFIX):
        file_name = f"baritone-{loader}-{maven_version}.jar"
        return LoaderJar(loader, file_name, f"{version_url}/{file_name}", None)

    metadata = http_get_optional(f"{version_url}/maven-metadata.xml")
    if metadata is None:
        print(f"  ! {loader} {maven_version}: no snapshot metadata, skipping", file=sys.stderr)
        return None
    value = parse_snapshot_jar_value(metadata)
    if value is None:
        print(f"  ! {loader} {maven_version}: no jar in snapshot metadata, skipping", file=sys.stderr)
        return None
    file_name = f"baritone-{loader}-{value}.jar"
    return LoaderJar(loader, file_name, f"{version_url}/{file_name}", snapshot_timestamp(value, maven_version))


def discover_builds() -> list[Build]:
    with ThreadPoolExecutor(max_workers=len(LOADERS)) as pool:
        versions_by_loader = dict(zip(LOADERS, pool.map(list_loader_versions, LOADERS)))

    pairs = [(loader, version) for loader, versions in versions_by_loader.items() for version in versions]
    with ThreadPoolExecutor(max_workers=MAX_WORKERS) as pool:
        jars = list(pool.map(lambda pair: resolve_jar(*pair), pairs))

    builds: dict[str, Build] = {}
    for (_, maven_version), jar in zip(pairs, jars):
        if jar is None:
            continue
        builds.setdefault(maven_version, Build(maven_version)).jars.append(jar)

    for build in builds.values():
        build.jars.sort(key=lambda jar: LOADERS.index(jar.loader))

    # Oldest first, full release before the snapshot of the same MC version,
    # so the newest Minecraft version is created last.
    return sorted(builds.values(), key=lambda b: (version_sort_key(b.mc_version), b.is_snapshot))


# ------------------------------------------------------------- download + verify


@dataclass(frozen=True)
class VerifiedJar:
    jar: LoaderJar
    path: Path
    sha256: str
    verified_with: str


def download_and_verify(jar: LoaderJar, directory: Path) -> VerifiedJar:
    """Download a jar and check it against the strongest checksum the Maven publishes."""
    content = http_get(jar.url)
    for algorithm in ("sha512", "sha256", "sha1"):
        published = http_get_optional(f"{jar.url}.{algorithm}")
        if published is None:
            continue
        expected = published.decode().split()[0].strip().lower()
        actual = hashlib.new(algorithm, content).hexdigest()
        if actual != expected:
            raise RuntimeError(f"{algorithm} mismatch for {jar.url}: expected {expected}, got {actual}")
        path = directory / jar.file_name
        path.write_bytes(content)
        return VerifiedJar(jar, path, hashlib.sha256(content).hexdigest(), algorithm)
    raise RuntimeError(f"No published checksum for {jar.url}; refusing to mirror an unverified jar")


# ----------------------------------------------------------------------- the gap


def gap_builds(builds: list[Build], official: dict[str, OfficialRelease]) -> list[Build]:
    """Builds for Minecraft versions Baritone hasn't officially released."""
    return [build for build in builds if build.mc_version not in official]


def build_timestamp(build: Build) -> str | None:
    """Newest loader timestamp of a snapshot build; None for full releases."""
    stamps = [jar.timestamp for jar in build.jars if jar.timestamp]
    return max(stamps) if stamps else None


def mc_version_of_tag(tag: str) -> str:
    """"26.1.2-snapshot.20260920.101500" -> "26.1.2"; "1.21.5" -> "1.21.5"."""
    return tag.split("-snapshot.", 1)[0]


def newest_tags(tags) -> dict[str, str]:
    """Minecraft version -> its newest release tag (snapshot timestamps sort as text)."""
    newest: dict[str, str] = {}
    for tag in sorted(tags):
        newest[mc_version_of_tag(tag)] = tag
    return newest


# ------------------------------------------------------------------ GitHub release

LOADER_NAMES = {"fabric": "Fabric", "forge": "Forge", "neoforge": "NeoForge"}
OFFICIAL_NOTICE_MARKER = "<!-- official-notice -->"


def run_gh(*args: str) -> str:
    result = subprocess.run(["gh", *args], check=True, capture_output=True, text=True, encoding="utf-8")
    return result.stdout


def existing_releases(repo: str) -> tuple[dict[str, str], set[str]]:
    """(tag -> release notes for published releases, tags of draft releases) in `repo`.

    A draft is what `gh release create` leaves behind when a run dies mid-upload; it gets recreated.
    """
    output = run_gh("api", "--paginate", f"repos/{repo}/releases?per_page=100",
                    "--jq", ".[] | {tag_name, body, draft}")
    releases = [json.loads(line) for line in output.splitlines() if line.strip()]
    published = {r["tag_name"]: r["body"] or "" for r in releases if not r["draft"]}
    drafts = {r["tag_name"] for r in releases if r["draft"]}
    return published, drafts


def release_title(build: Build) -> str:
    kind = "snapshot " + build.tag.split("-snapshot.", 1)[1] if build.is_snapshot else "release"
    return f"Baritone {build.mc_version} ({kind})"


def release_notes(build: Build, verified: list[VerifiedJar], repo: str, source_sha: str) -> str:
    mc = build.mc_version
    rows = "\n".join(
        f"| {LOADER_NAMES[v.jar.loader]} | [`{v.jar.file_name}`]({v.jar.url}) | `{v.sha256}` |" for v in verified
    )
    return f"""\
Baritone for **Minecraft {mc}**, a development build ported and built by **[rfresh2]({AUTHOR_PROFILE})**.
Minecraft {mc} isn't officially supported by Baritone yet. When it is, this release will link to the official one.

These jars are byte-for-byte copies of rfresh2's builds, each verified against the checksum on their Maven before being attached here.

| Loader | Original file on rfresh2's Maven | SHA-256 |
|---|---|---|
{rows}

**Source code:** the "Source code" downloads below are the exact commit [`{source_sha[:7]}`](https://github.com/{repo}/tree/{source_sha}) \
([on rfresh2's repo]({SOURCE_REPO}/commit/{source_sha})), from branch `{mc}`. Maven builds don't record their commit, \
so it's matched by build time: the newest commit on that branch before the build was published. \
Baritone is licensed under [LGPL-3.0](https://github.com/{repo}/blob/main/LICENSE).

All credit for this port goes to rfresh2 and the [Baritone]({UPSTREAM_REPO}) developers.
"""


def with_official_notice(body: str, official: OfficialRelease) -> str:
    """Prepend the "now officially supported" notice, once."""
    if OFFICIAL_NOTICE_MARKER in body:
        return body
    mc = ", ".join(official.mc_versions)
    notice = (
        f"{OFFICIAL_NOTICE_MARKER}\n"
        "> [!IMPORTANT]\n"
        f"> **Now officially supported.** Baritone has released an official build for Minecraft {mc}: "
        f"**[{official.tag}]({official.url})**. Use that instead. This early build stays here for reference.\n\n"
    )
    return notice + body


def publish(build: Build, verified: list[VerifiedJar], repo: str, source_sha: str, is_latest: bool,
            notes_dir: Path) -> None:
    notes_path = notes_dir / f"{build.tag}.md"
    notes_path.write_text(release_notes(build, verified, repo, source_sha), encoding="utf-8")
    run_gh(
        "release", "create", build.tag,
        *(str(v.path) for v in verified),
        "--repo", repo,
        "--verify-tag",  # the tag was pushed at the source commit first; never let gh create it
        "--title", release_title(build),
        "--notes-file", str(notes_path),
        # Only the newest gap Minecraft version may become "Latest".
        f"--latest={'true' if is_latest else 'false'}",
    )


def mark_officially_supported(releases: dict[str, str], official: dict[str, OfficialRelease], repo: str | None,
                              notes_dir: Path) -> None:
    for tag, body in releases.items():
        release = official.get(mc_version_of_tag(tag))
        if release is None or OFFICIAL_NOTICE_MARKER in body:
            continue
        if repo is None:
            print(f"[dry-run] would mark {tag} as officially supported by {release.tag}")
            continue
        notes_path = notes_dir / f"{tag}.official.md"
        notes_path.write_text(with_official_notice(body, release), encoding="utf-8")
        run_gh("release", "edit", tag, "--repo", repo, "--notes-file", str(notes_path))
        print(f"Marked {tag}: officially supported by {release.tag}")


# ------------------------------------------------------------------------ README


def update_readme(path: Path, official: dict[str, OfficialRelease], releases: dict[str, str], repo: str) -> None:
    """Regenerate the version table; the workflow commits the README if it changed."""
    readme = path.read_text(encoding="utf-8")
    updated = replace_table(readme, render_table(official, newest_tags(releases), repo))
    if updated == readme:
        print("README table unchanged")
        return
    path.write_text(updated, encoding="utf-8", newline="\n")
    print("README table updated")


# --------------------------------------------------------------------------- main


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--repo", default=os.environ.get("GITHUB_REPOSITORY"),
                        help="owner/name of the GitHub repo to publish to (default: $GITHUB_REPOSITORY)")
    parser.add_argument("--dry-run", action="store_true",
                        help="download and verify everything, but push and publish nothing")
    parser.add_argument("--only", metavar="MC_VERSION", action="append",
                        help="limit to these Minecraft versions (repeatable), e.g. --only 26.1.2")
    parser.add_argument("--source-dir", type=Path,
                        help="bare git repo to keep rfresh2's source in (default: a temporary directory)")
    parser.add_argument("--push-url", default=os.environ.get("SOURCE_PUSH_URL"),
                        help="git URL that source branches and tags are pushed to (default: $SOURCE_PUSH_URL)")
    parser.add_argument("--readme", type=Path, default=Path("README.md"),
                        help="README whose version table is regenerated (default: README.md)")
    return parser.parse_args()


def release_build(build: Build, mirror: SourceMirror, repo: str | None, is_latest: bool, has_draft: bool,
                  tmp_dir: Path) -> None:
    timestamp = build_timestamp(build)
    sha = mirror.commit_at(build.mc_version, timestamp) if timestamp else None
    if sha is None:
        when = snapshot_to_iso(timestamp) if timestamp else "(no build timestamp)"
        raise RuntimeError(f"no source commit on rfresh2/baritone@{build.mc_version} at or before {when}")

    build_dir = tmp_dir / build.tag
    build_dir.mkdir()
    with ThreadPoolExecutor(max_workers=len(build.jars)) as pool:
        verified = list(pool.map(lambda jar: download_and_verify(jar, build_dir), build.jars))
    summary = ", ".join(f"{v.jar.loader} ({v.verified_with} ok)" for v in verified)

    if repo is None:
        print(f"[dry-run] {build.tag}: {summary}")
        print(f"[dry-run] would tag {build.tag} at {sha}")
        return
    sha = mirror.push_tag(build.tag, sha)
    if has_draft:
        # Left by a run that died mid-upload. Deleting the draft release keeps its tag.
        run_gh("release", "delete", build.tag, "--repo", repo, "--yes")
    publish(build, verified, repo, sha, is_latest, tmp_dir)
    print(f"Released {build.tag} at {sha[:7]}: {summary}")
    dispatch_allminecraft(build.tag, repo)


def dispatch_allminecraft(tag: str, repo: str) -> None:
    """Start the AllMinecraft publish workflow for `tag`.

    Releases created with GITHUB_TOKEN don't fire `release` events, so that workflow is started explicitly.
    A failed dispatch is reported but doesn't fail the release, which is already published.
    """
    try:
        run_gh("workflow", "run", ALLMINECRAFT_WORKFLOW, "--repo", repo, "--ref", "main", "-f", f"tag={tag}")
        print(f"Dispatched {ALLMINECRAFT_WORKFLOW} for {tag}")
    except subprocess.CalledProcessError as error:
        print(f"WARNING: could not dispatch {ALLMINECRAFT_WORKFLOW} for {tag}: {error.stderr}", file=sys.stderr)


def disable_and_report(repo: str) -> None:
    for path in disable_foreign_workflows(repo):
        print(f"Disabled foreign workflow {path}")


def main() -> int:
    args = parse_args()
    if not args.dry_run and not (args.repo and args.push_url):
        print("--repo and --push-url (or $GITHUB_REPOSITORY and $SOURCE_PUSH_URL) are required unless --dry-run",
              file=sys.stderr)
        return 2
    repo = None if args.dry_run else args.repo

    with ThreadPoolExecutor(max_workers=2) as pool:
        official_future = pool.submit(lambda: official_by_mc_version(fetch_official_releases()))
        builds_future = pool.submit(discover_builds)
        official, builds = official_future.result(), builds_future.result()

    gap = gap_builds(builds, official)
    if args.only:
        gap = [b for b in gap if b.mc_version in set(args.only)]
    print(f"{len(official)} Minecraft versions officially supported; "
          f"{len(gap)} gap builds on the Maven: {', '.join(b.tag for b in gap) or 'none'}")

    releases, drafts = existing_releases(repo) if repo else ({}, set())
    pending = [b for b in gap if b.tag not in releases]
    print(f"{len(pending)} not yet released")

    failures = 0
    with tempfile.TemporaryDirectory() as tmp:
        tmp_dir = Path(tmp)
        mirror = SourceMirror(args.source_dir or tmp_dir / "source.git", None if args.dry_run else args.push_url)
        branches = mirror.fetch()
        # rfresh2's CI workflows arrive with the source branches. Disable them before and after pushing,
        # so any already known never run and any new ones are switched off as soon as GitHub registers them.
        if repo:
            disable_and_report(repo)
        mirror.push_branches()
        print(f"Source: {len(branches)} version branches synced from rfresh2/baritone")
        if repo:
            disable_and_report(repo)

        newest_gap = max((version_sort_key(b.mc_version) for b in gap), default=())
        for build in pending:
            try:
                release_build(build, mirror, repo, version_sort_key(build.mc_version) == newest_gap,
                              build.tag in drafts, tmp_dir)
                releases[build.tag] = ""
            except (RuntimeError, urllib.error.URLError, subprocess.CalledProcessError) as error:
                failures += 1
                detail = error.stderr if isinstance(error, subprocess.CalledProcessError) else error
                print(f"FAILED {build.tag}: {detail}", file=sys.stderr)

        mark_officially_supported(releases, official, repo, tmp_dir)

    if args.dry_run:
        releases.update((build.tag, "") for build in pending)  # show the table as it would look
    update_readme(args.readme, official, releases, args.repo or DEFAULT_REPO)
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
