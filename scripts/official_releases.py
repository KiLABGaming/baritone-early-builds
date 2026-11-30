"""Which Minecraft versions Baritone officially releases (github.com/cabaletta/baritone).

Each official release note starts with a line like "For Minecraft 1.21.2 and 1.21.3. Forge is supported."
That line is the only place the Minecraft version is stated, so it is what we parse.
"""

from __future__ import annotations

import json
import re
import subprocess
from dataclasses import dataclass

OFFICIAL_REPO = "cabaletta/baritone"

# A Minecraft version: "1.21", "1.21.11", "26.3". Not part of a longer token like "v1.2._" or "1.2.3.4".
MC_VERSION_PATTERN = re.compile(r"(?<![\w.])\d+\.\d+(?:\.\d+)?(?!\.?\d)")
FOR_VERSION_PATTERN = re.compile(r"\bfor\s+\d")


@dataclass(frozen=True)
class OfficialRelease:
    tag: str
    url: str
    published_at: str
    mc_versions: tuple[str, ...]


def parse_mc_versions(body: str) -> tuple[str, ...]:
    """Minecraft versions named on the first line of a release note; () for "Don't use" releases."""
    first_line = (body or "").splitlines()[0] if body else ""
    lowered = first_line.strip().lower()
    if lowered.startswith("don't use"):
        return ()
    # Only lines that actually say which Minecraft version the release is for ("For Minecraft 1.21",
    # "This release is for 1.13."); old hotfix notes mention unrelated versions like "Impact 4.4".
    if "minecraft" not in lowered and not FOR_VERSION_PATTERN.search(lowered):
        return ()
    return tuple(dict.fromkeys(MC_VERSION_PATTERN.findall(first_line)))


def parse_releases(releases_json: list[dict]) -> list[OfficialRelease]:
    releases = []
    for item in releases_json:
        if item.get("prerelease") or item.get("draft"):
            continue
        mc_versions = parse_mc_versions(item.get("body") or "")
        if not mc_versions:
            continue
        releases.append(OfficialRelease(item["tag_name"], item["html_url"], item["published_at"], mc_versions))
    return releases


def official_by_mc_version(releases: list[OfficialRelease]) -> dict[str, OfficialRelease]:
    """Each Minecraft version mapped to its newest official release."""
    newest: dict[str, OfficialRelease] = {}
    for release in sorted(releases, key=lambda r: r.published_at):
        for mc_version in release.mc_versions:
            newest[mc_version] = release
    return newest


def fetch_official_releases() -> list[OfficialRelease]:
    result = subprocess.run(
        ["gh", "api", "--paginate", f"repos/{OFFICIAL_REPO}/releases?per_page=100", "--jq", ".[]"],
        check=True, capture_output=True, text=True, encoding="utf-8",
    )
    return parse_releases([json.loads(line) for line in result.stdout.splitlines() if line.strip()])
