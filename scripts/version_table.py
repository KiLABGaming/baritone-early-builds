"""The README's "Which version do I download?" table: one row per Minecraft version, newest first.

A version with an official Baritone release links to it; a version only covered here links to our
newest early build. The table lives between two HTML-comment markers so it can be regenerated in place.
"""

from __future__ import annotations

import re

from official_releases import OfficialRelease

TABLE_START = "<!-- version-table:start -->"
TABLE_END = "<!-- version-table:end -->"


def version_sort_key(mc_version: str) -> tuple[int, ...]:
    """Numeric sort key: "1.21.10" > "1.21.9", "26.1" > "1.21.11"."""
    return tuple(int(part) for part in re.findall(r"\d+", mc_version))


def render_table(official: dict[str, OfficialRelease], early_tags: dict[str, str], repo: str) -> str:
    rows = ["| Minecraft | Download |", "|---|---|"]
    for mc_version in sorted(official.keys() | early_tags.keys(), key=version_sort_key, reverse=True):
        if mc_version in official:
            release = official[mc_version]
            download = f"Official: [`{release.tag}`]({release.url})"
        else:
            tag = early_tags[mc_version]
            download = f"**Early build:** [`{tag}`](https://github.com/{repo}/releases/tag/{tag})"
        rows.append(f"| {mc_version} | {download} |")
    return "\n".join(rows)


def replace_table(readme: str, table: str) -> str:
    start, end = readme.find(TABLE_START), readme.find(TABLE_END)
    if start == -1 or end == -1 or end < start:
        raise ValueError("README is missing the version table markers")
    return f"{readme[:start + len(TABLE_START)]}\n{table}\n{readme[end:]}"
