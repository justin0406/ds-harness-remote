#!/usr/bin/env python3
"""Fail when an upstream-only workflow in this fork loses its repository guard.

follow-upstream-release.yml merges upstream tags into fork main automatically.
Upstream guards its release and publish jobs with
`github.repository == 'liguobao/ds-harness-remote'`. If a merge ever drops one
of those guards, this fork would run that workflow on its own events, so check
the guarded workflows after checkout and again after every upstream merge,
before anything is pushed. Disabling the inherited workflows stays a separate
repository setting and is not done here.
"""
import sys
from pathlib import Path

GUARD = "github.repository == 'liguobao/ds-harness-remote'"
WORKFLOWS = (
    "release.yml",
    "publish-p2p.yml",
    "harmony-hap.yml",
    "comment-watch.yml",
    "haru-e2e.yml",
)


def main():
    root = Path(sys.argv[1] if len(sys.argv) > 1 else ".github/workflows")
    broken = []
    for name in WORKFLOWS:
        path = root / name
        if not path.is_file():
            print(f"::error::{path} is missing; its upstream repository guard cannot be verified")
            broken.append(name)
            continue
        text = path.read_text(encoding="utf-8")
        if GUARD not in text:
            print(
                f"::error::{path} no longer contains `{GUARD}`; "
                "review the workflow before pushing upstream changes to this fork"
            )
            broken.append(name)
    if broken:
        return 1
    print("Upstream-only workflows still carry the repository guard: " + ", ".join(WORKFLOWS))
    return 0


if __name__ == "__main__":
    sys.exit(main())
