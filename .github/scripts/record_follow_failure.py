#!/usr/bin/env python3
"""Record or resolve follow-upstream release failures as GitHub issues.

A failed tag gets (or updates) an open issue titled
``[follow-upstream] <tag> failed`` labeled ``upstream-follow-failed``. The body
carries the attempt count in a hidden HTML marker; once it reaches
``--max-attempts`` the issue also gets ``upstream-follow-blocked``, which makes
select_upstream_candidates.py stop retrying the tag until a maintainer closes
the issue. ``--resolve`` closes the open failure issue after a successful run.
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys

FAILED_LABEL = "upstream-follow-failed"
BLOCKED_LABEL = "upstream-follow-blocked"
ATTEMPTS_RE = re.compile(r"<!--\s*follow-upstream-attempts:\s*(\d+)\s*-->")

LABELS = (
    (FAILED_LABEL, "b60205", "follow-upstream-release could not process this tag"),
    (BLOCKED_LABEL, "5319e7", "follow-upstream-release stopped retrying this tag"),
)


def issue_title(tag: str) -> str:
    return f"[follow-upstream] {tag} failed"


def attempts_from_body(body: str) -> int:
    matches = ATTEMPTS_RE.findall(body or "")
    return max((int(value) for value in matches), default=0)


def format_body(tag: str, attempts: int, max_attempts: int, reason: str, run_url: str) -> str:
    return (
        f"Upstream release `{tag}` could not be followed automatically.\n\n"
        f"- Attempts: {attempts}/{max_attempts}\n"
        f"- Latest run: {run_url}\n"
        f"- Latest error: {reason}\n\n"
        "The tag is retried on the next daily run until the attempt limit is "
        f"reached; at {max_attempts} attempts the issue also receives the "
        f"`{BLOCKED_LABEL}` label and the tag is skipped until this issue is closed.\n\n"
        f"<!-- follow-upstream-attempts: {attempts} -->\n"
    )


def next_attempt(body: str | None, max_attempts: int) -> tuple[int, bool]:
    attempts = (attempts_from_body(body) if body else 0) + 1
    return attempts, attempts >= max_attempts


def gh(*args: str) -> str:
    result = subprocess.run(
        ["gh", *args], check=True, text=True, capture_output=True
    )
    return result.stdout


def ensure_labels(repo: str) -> None:
    for name, color, description in LABELS:
        gh(
            "label",
            "create",
            name,
            "--repo",
            repo,
            "--color",
            color,
            "--description",
            description,
            "--force",
        )


def find_open_issue(repo: str, tag: str) -> dict | None:
    raw = gh(
        "issue",
        "list",
        "--repo",
        repo,
        "--state",
        "open",
        "--label",
        FAILED_LABEL,
        "--limit",
        "100",
        "--json",
        "number,title,body,labels",
    )
    title = issue_title(tag)
    for issue in json.loads(raw or "[]"):
        if issue.get("title") == title:
            return issue
    return None


def record_failure(
    repo: str, tag: str, max_attempts: int, reason: str, run_url: str, dry_run: bool = False
) -> str:
    issue = find_open_issue(repo, tag)
    attempts, blocked = next_attempt(issue.get("body") if issue else None, max_attempts)
    body = format_body(tag, attempts, max_attempts, reason, run_url)
    if dry_run:
        return f"would record attempt {attempts}/{max_attempts} for {tag} (blocked={blocked})"

    ensure_labels(repo)
    if issue is None:
        gh(
            "issue",
            "create",
            "--repo",
            repo,
            "--title",
            issue_title(tag),
            "--body",
            body,
            "--label",
            FAILED_LABEL,
        )
        action = "created"
    else:
        number = str(issue["number"])
        gh(
            "issue",
            "comment",
            number,
            "--repo",
            repo,
            "--body",
            f"Attempt {attempts}/{max_attempts} failed: {reason}\nRun: {run_url}",
        )
        gh("issue", "edit", number, "--repo", repo, "--body", body)
        action = "updated"

    if blocked:
        issue = find_open_issue(repo, tag)
        if issue is not None:
            number = str(issue["number"])
            gh("issue", "edit", number, "--repo", repo, "--add-label", BLOCKED_LABEL)
            gh(
                "issue",
                "comment",
                number,
                "--repo",
                repo,
                "--body",
                f"Reached {max_attempts} failed attempts; labeled `{BLOCKED_LABEL}` and "
                "stopped automatic retries. Close this issue after fixing the cause to retry.",
            )
    return f"{action} issue for {tag}: attempt {attempts}/{max_attempts} (blocked={blocked})"


def resolve_failure(repo: str, tag: str, run_url: str, dry_run: bool = False) -> str:
    issue = find_open_issue(repo, tag)
    if issue is None:
        return f"no open failure issue for {tag}"
    if dry_run:
        return f"would close issue #{issue['number']} for {tag}"
    number = str(issue["number"])
    gh(
        "issue",
        "comment",
        number,
        "--repo",
        repo,
        "--body",
        f"Follow-up succeeded for `{tag}`; closing.\nRun: {run_url}",
    )
    gh("issue", "close", number, "--repo", repo)
    return f"closed issue #{issue['number']} for {tag}"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", required=True)
    parser.add_argument("--tag", required=True)
    parser.add_argument("--max-attempts", type=int, default=5)
    parser.add_argument("--reason", default="workflow failed; see run log")
    parser.add_argument("--run-url", default="")
    parser.add_argument("--resolve", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)

    if args.max_attempts < 1:
        parser.error("--max-attempts must be at least 1")
    if args.resolve:
        print(resolve_failure(args.repo, args.tag, args.run_url, dry_run=args.dry_run))
    else:
        print(
            record_failure(
                args.repo,
                args.tag,
                args.max_attempts,
                args.reason,
                args.run_url,
                dry_run=args.dry_run,
            )
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
