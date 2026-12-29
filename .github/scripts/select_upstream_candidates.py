#!/usr/bin/env python3
"""Select upstream stable releases that still need an unsigned IPA on the fork.

The old follow-up workflow compared every tag against a single "highest fork
release with an IPA" baseline, so once a newer release succeeded an older tag
that had failed was silently skipped forever. This selector drops that
monotonic gate and keeps the candidate set bounded instead:

* the newest ``--recent`` upstream stable tags that still lack an IPA asset, or
* tags that already have a fork release whose assets contain no non-empty
  ``.ipa`` file (for example a tag was pushed but the build or upload failed).

Tags with an open issue labeled ``upstream-follow-blocked`` are excluded until a
maintainer closes the issue. Every missing tag is still reported in the run
summary so old or blocked releases stay visible instead of disappearing.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

STABLE_TAG = re.compile(r"^v(\d+)\.(\d+)\.(\d+)(?:[-.+]([0-9A-Za-z.-]+))?$")
ISSUE_TITLE = re.compile(r"^\[follow-upstream\]\s+(\S+)\s+failed$")
BLOCKED_LABEL = "upstream-follow-blocked"


def load_ndjson(path: Path) -> list[dict]:
    items: list[dict] = []
    if not path.is_file():
        return items
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line:
            items.append(json.loads(line))
    return items


def semver_key(tag: str) -> tuple:
    match = STABLE_TAG.match(tag)
    if not match:
        raise ValueError(f"not a stable version tag: {tag!r}")
    major, minor, patch, suffix = match.groups()
    # Stable release without a suffix sorts after a same-version pre-release.
    return (int(major), int(minor), int(patch), 0 if suffix is None else 1, suffix or "")


def has_ipa_asset(release: dict) -> bool:
    return any(
        int(asset.get("size") or 0) > 0 and str(asset.get("name", "")).endswith(".ipa")
        for asset in release.get("assets") or []
    )


def blocked_tags(issues: list[dict]) -> set[str]:
    tags: set[str] = set()
    for issue in issues:
        labels = {label.get("name") for label in issue.get("labels") or []}
        if BLOCKED_LABEL not in labels:
            continue
        match = ISSUE_TITLE.match(str(issue.get("title", "")).strip())
        if match:
            tags.add(match.group(1))
    return tags


def select(
    upstream_releases: list[dict],
    fork_releases: list[dict],
    blocked_issues: list[dict],
    recent: int = 2,
) -> dict:
    upstream_tags = sorted(
        {
            str(release.get("tag_name", ""))
            for release in upstream_releases
            if not release.get("draft")
            and not release.get("prerelease")
            and STABLE_TAG.match(str(release.get("tag_name", "")))
        },
        key=semver_key,
    )

    fork_release_tags: set[str] = set()
    has_ipa: set[str] = set()
    for release in fork_releases:
        if release.get("draft"):
            continue
        tag = str(release.get("tag_name", ""))
        fork_release_tags.add(tag)
        if has_ipa_asset(release):
            has_ipa.add(tag)

    missing = [tag for tag in upstream_tags if tag not in has_ipa]
    window = set(upstream_tags[-recent:]) if recent > 0 else set()
    blocked = blocked_tags(blocked_issues)
    candidates = [
        tag
        for tag in missing
        if (tag in window or tag in fork_release_tags) and tag not in blocked
    ]
    return {
        "upstream_tags": upstream_tags,
        "has_ipa": sorted(has_ipa, key=semver_key),
        "fork_release_tags": sorted(fork_release_tags, key=semver_key),
        "recent_window": sorted(window, key=semver_key),
        "missing": missing,
        "blocked": sorted(blocked, key=semver_key),
        "candidates": candidates,
    }


def _output_list(key: str, values: list[str]) -> str:
    if not values:
        return f"{key}=\n"
    return f"{key}<<__{key.upper()}__\n" + "\n".join(values) + f"\n__{key.upper()}__\n"


def render_outputs(result: dict) -> str:
    lines = [
        _output_list("candidates", result["candidates"]),
        _output_list("missing", result["missing"]),
        _output_list("blocked", result["blocked"]),
        "upstream_tags=" + " ".join(result["upstream_tags"]) + "\n",
        "recent_window=" + " ".join(result["recent_window"]) + "\n",
    ]
    return "".join(lines)


def render_summary(result: dict, recent: int, dry_run: bool) -> str:
    def joined(values: list[str]) -> str:
        return ", ".join(f"`{value}`" for value in values) if values else "none"

    lines = [
        "### Follow upstream release",
        "",
        f"- Stable upstream releases: {joined(result['upstream_tags'])}",
        f"- Fork releases with a non-empty `.ipa` asset: {joined(result['has_ipa'])}",
        f"- Newest {recent} upstream stable releases: {joined(result['recent_window'])}",
        "- Candidates (newest missing tag or fork release without `.ipa`): "
        + joined(result["candidates"]),
        f"- Missing `.ipa` asset: {joined(result['missing'])}",
        f"- Blocked after repeated failures: {joined(result['blocked'])}",
    ]
    if dry_run:
        lines.append(
            "- dry_run=true: merge, tag push, and workflow dispatch skipped"
        )
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--upstream-releases", type=Path, required=True)
    parser.add_argument("--fork-releases", type=Path, required=True)
    parser.add_argument("--blocked-issues", type=Path, required=True)
    parser.add_argument("--recent", type=int, default=2)
    parser.add_argument("--dry-run", default="false")
    parser.add_argument("--summary", type=Path)
    args = parser.parse_args(argv)

    if args.recent < 1:
        parser.error("--recent must be at least 1")

    result = select(
        load_ndjson(args.upstream_releases),
        load_ndjson(args.fork_releases),
        load_ndjson(args.blocked_issues),
        recent=args.recent,
    )
    # Human-readable progress goes to stderr: stdout is redirected straight
    # into $GITHUB_OUTPUT by the workflow and must contain only output lines.
    for tag in result["candidates"]:
        print(f"Candidate release: {tag}", file=sys.stderr)
    if not result["candidates"]:
        print("No missing upstream releases.", file=sys.stderr)
    for tag in result["missing"]:
        print(f"Missing IPA asset: {tag}", file=sys.stderr)
    for tag in result["blocked"]:
        print(f"Blocked (open upstream-follow-blocked issue): {tag}", file=sys.stderr)

    sys.stdout.write(render_outputs(result))
    if args.summary:
        with args.summary.open("a", encoding="utf-8") as handle:
            handle.write(render_summary(result, args.recent, args.dry_run == "true"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
