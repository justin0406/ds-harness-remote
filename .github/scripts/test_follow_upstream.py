import io
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

import record_follow_failure as record
import select_upstream_candidates as select


def release(tag, ipa_size=None, draft=False, prerelease=False):
    assets = []
    if ipa_size is not None:
        assets.append({"name": f"dsh-remote-ios-{tag}-unsigned.ipa", "size": ipa_size})
    return {
        "tag_name": tag,
        "draft": draft,
        "prerelease": prerelease,
        "assets": assets,
    }


def blocked_issue(tag, labels=("upstream-follow-blocked",)):
    return {
        "title": f"[follow-upstream] {tag} failed",
        "labels": [{"name": label} for label in labels],
    }


class SelectUpstreamCandidatesTest(unittest.TestCase):
    def test_old_failed_tag_with_fork_release_is_not_permanently_skipped(self):
        result = select.select(
            [release("v0.6.13"), release("v0.6.14"), release("v0.6.15")],
            [release("v0.6.13"), release("v0.6.14", ipa_size=123)],
            [],
            recent=2,
        )
        self.assertEqual(result["missing"], ["v0.6.13", "v0.6.15"])
        self.assertEqual(result["recent_window"], ["v0.6.14", "v0.6.15"])
        self.assertEqual(result["candidates"], ["v0.6.13", "v0.6.15"])

    def test_old_missing_tag_beyond_window_is_still_reported(self):
        result = select.select(
            [release("v0.6.12"), release("v0.6.13"), release("v0.6.14"), release("v0.6.15")],
            [release("v0.6.12", ipa_size=1)],
            [],
            recent=2,
        )
        self.assertEqual(result["candidates"], ["v0.6.14", "v0.6.15"])
        self.assertEqual(result["missing"], ["v0.6.13", "v0.6.14", "v0.6.15"])

    def test_recent_window_counts_from_all_upstream_stable_tags(self):
        # v0.6.14 already has an IPA, so the newest two tags are still 14/15;
        # v0.6.13 must not leak back into the window.
        result = select.select(
            [release("v0.6.13"), release("v0.6.14"), release("v0.6.15")],
            [release("v0.6.14", ipa_size=10)],
            [],
            recent=2,
        )
        self.assertEqual(result["candidates"], ["v0.6.15"])

    def test_zero_size_or_non_ipa_asset_does_not_count(self):
        fork = release("v0.6.15", ipa_size=0)
        fork["assets"].append({"name": "notes.txt", "size": 12})
        result = select.select(
            [release("v0.6.15")], [fork], [], recent=1
        )
        self.assertEqual(result["has_ipa"], [])
        self.assertEqual(result["candidates"], ["v0.6.15"])

    def test_non_ipa_asset_with_other_extension_is_not_enough(self):
        fork = release("v0.6.15")
        fork["assets"].append({"name": "dsh-remote-ios-v0.6.15.ipa.sha256", "size": 64})
        result = select.select([release("v0.6.15")], [fork], [], recent=2)
        self.assertEqual(result["candidates"], ["v0.6.15"])

    def test_draft_prerelease_and_non_semver_are_filtered(self):
        result = select.select(
            [
                release("v0.6.13", draft=True),
                release("v0.6.14", prerelease=True),
                release("nightly"),
                release("v0.6.15"),
            ],
            [],
            [],
            recent=2,
        )
        self.assertEqual(result["upstream_tags"], ["v0.6.15"])
        self.assertEqual(result["candidates"], ["v0.6.15"])

    def test_semver_ordering_is_numeric(self):
        result = select.select(
            [release("v0.6.9"), release("v0.6.12"), release("v0.10.0")],
            [],
            [],
            recent=2,
        )
        self.assertEqual(result["upstream_tags"], ["v0.6.9", "v0.6.12", "v0.10.0"])
        self.assertEqual(result["candidates"], ["v0.6.12", "v0.10.0"])

    def test_blocked_issue_excludes_tag_until_closed(self):
        result = select.select(
            [release("v0.6.15")],
            [],
            [blocked_issue("v0.6.15")],
            recent=2,
        )
        self.assertEqual(result["missing"], ["v0.6.15"])
        self.assertEqual(result["blocked"], ["v0.6.15"])
        self.assertEqual(result["candidates"], [])

    def test_issue_without_blocked_label_does_not_block(self):
        result = select.select(
            [release("v0.6.15")],
            [],
            [blocked_issue("v0.6.15", labels=("upstream-follow-failed",))],
            recent=2,
        )
        self.assertEqual(result["candidates"], ["v0.6.15"])

    def test_outputs_use_empty_scalar_for_empty_candidates(self):
        text = select.render_outputs(select.select([], [], [], recent=2))
        self.assertIn("candidates=\n", text)
        self.assertIn("missing=\n", text)

    def test_outputs_heredoc_lists(self):
        result = select.select([release("v0.6.14"), release("v0.6.15")], [], [], recent=2)
        text = select.render_outputs(result)
        self.assertIn("candidates<<__CANDIDATES__\nv0.6.14\nv0.6.15\n__CANDIDATES__\n", text)
        self.assertIn("missing<<__MISSING__\nv0.6.14\nv0.6.15\n__MISSING__\n", text)

    def test_cli_writes_github_output_and_summary(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            upstream = tmp_path / "upstream.ndjson"
            fork = tmp_path / "fork.ndjson"
            blocked = tmp_path / "blocked.ndjson"
            summary = tmp_path / "summary.md"
            upstream.write_text(
                (
                    '{"tag_name":"v0.6.13","draft":false,"prerelease":false,"assets":[]}\n'
                    '{"tag_name":"v0.6.15","draft":false,"prerelease":false,"assets":[]}\n'
                ),
                encoding="utf-8",
            )
            fork.write_text(
                '{"tag_name":"v0.6.13","draft":false,"assets":[]}\n', encoding="utf-8"
            )
            blocked.write_text(
                '{"title":"[follow-upstream] v0.6.15 failed",'
                '"labels":[{"name":"upstream-follow-blocked"}]}',
                encoding="utf-8",
            )
            buffer = io.StringIO()
            stderr = io.StringIO()
            with redirect_stdout(buffer), redirect_stderr(stderr):
                rc = select.main(
                    [
                        "--upstream-releases",
                        str(upstream),
                        "--fork-releases",
                        str(fork),
                        "--blocked-issues",
                        str(blocked),
                        "--recent",
                        "1",
                        "--summary",
                        str(summary),
                    ]
                )
            self.assertEqual(rc, 0)
            output = buffer.getvalue()
            self.assertIn("candidates<<__CANDIDATES__\nv0.6.13\n__CANDIDATES__\n", output)
            self.assertIn("blocked<<__BLOCKED__\nv0.6.15\n__BLOCKED__\n", output)
            # stdout is redirected to $GITHUB_OUTPUT, so human log lines must
            # not leak into it (GitHub rejects lines without key=value format).
            self.assertTrue(output.startswith("candidates<<__CANDIDATES__"))
            self.assertNotIn("Candidate release:", output)
            self.assertNotIn("Missing IPA asset:", output)
            self.assertIn("Candidate release: v0.6.13", stderr.getvalue())
            self.assertIn("Missing IPA asset: v0.6.15", stderr.getvalue())
            text = summary.read_text(encoding="utf-8")
            self.assertIn("Missing `.ipa` asset: `v0.6.13`, `v0.6.15`", text)
            self.assertIn("Blocked after repeated failures: `v0.6.15`", text)


class RecordFollowFailureTest(unittest.TestCase):
    def test_attempts_round_trip_and_threshold(self):
        body = record.format_body("v0.6.13", 2, 5, "boom", "https://example.invalid/run")
        self.assertEqual(record.attempts_from_body(body), 2)
        self.assertEqual(record.attempts_from_body("no marker"), 0)
        self.assertEqual(record.next_attempt(None, 5), (1, False))
        self.assertEqual(record.next_attempt(body, 5), (3, False))
        self.assertEqual(record.next_attempt("<!-- follow-upstream-attempts: 4 -->", 5), (5, True))

    def test_dry_run_record_and_resolve_do_not_call_gh(self):
        with patch.object(record, "gh", return_value="[]") as fake_gh:
            self.assertIn("would record attempt 1/5", record.record_failure(
                "owner/repo", "v0.6.15", 5, "error", "url", dry_run=True
            ))
            self.assertIn("no open failure issue", record.resolve_failure(
                "owner/repo", "v0.6.15", "url", dry_run=True
            ))
        self.assertEqual(fake_gh.call_count, 2)
        for call in fake_gh.call_args_list:
            self.assertEqual(call.args[:2], ("issue", "list"))


if __name__ == "__main__":
    unittest.main()
