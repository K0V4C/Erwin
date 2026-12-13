"""Behavioral tests for factory.operator.comments (phone-first contract & reconciliation)."""

from __future__ import annotations

import unittest

from factory.operator.comments import (
    OperatorComment,
    extract_reply_targets,
    material_status_fingerprint,
    reconcile_comment_targets,
    render_operator_comment,
)
from factory.operator.github_client import (
    CommentRecord,
    PrBundle,
    ReviewRecord,
    ReviewThreadComment,
    ReviewThreadRecord,
)


def _make_pr(
    *,
    comments: tuple[CommentRecord, ...] = (),
    reviews: tuple[ReviewRecord, ...] = (),
    threads: tuple[ReviewThreadRecord, ...] = (),
) -> PrBundle:
    return PrBundle(
        number=104,
        title="Sanitize export paths",
        body="## Cost Impact\n- **Cost-Spike Risk:** `none`",
        author="TeodorDjelic",
        state="OPEN",
        is_draft=False,
        is_cross_repository=False,
        head_repository_owner="K0V4C",
        base_ref="main",
        base_sha="a" * 40,
        head_ref="factory/issue-104",
        head_sha="b" * 40,
        mergeable="MERGEABLE",
        merge_state_status="CLEAN",
        created_at="2026-12-13T10:00:00Z",
        comments=comments,
        reviews=reviews,
        review_threads=threads,
    )


class TestOperatorComments(unittest.TestCase):
    def test_render_realistic_example_matches_phone_first_contract(self) -> None:
        rendered = render_operator_comment(
            OperatorComment(
                lead=(
                    "**Yes — Windows `..` path traversal is rejected before export writes.** "
                    "`FilenameSanitizerTest` covers both POSIX `/` and Windows `\\` traversal inputs on `a7c4e91`, "
                    "so no code change is needed."
                ),
                maintainer="TeodorDjelic",
                next_actor="@K0V4C's operator",
                next_action="will re-check this answer against the existing green council on `a7c4e91` and either approve this commit or post any remaining defect.",
                reply_target_ids=("IC_kwDON9x4201",),
            )
        )
        expected = (
            "**Yes — Windows `..` path traversal is rejected before export writes.** "
            "`FilenameSanitizerTest` covers both POSIX `/` and Windows `\\` traversal inputs on `a7c4e91`, "
            "so no code change is needed.\n\n"
            "**Next:** @K0V4C's operator will re-check this answer against the existing green council on `a7c4e91` "
            "and either approve this commit or post any remaining defect.\n\n"
            "*Posted by an AI agent on behalf of @TeodorDjelic.*\n\n"
            "<!-- erwin: Re: IC_kwDON9x4201 -->"
        )
        self.assertEqual(rendered, expected)

    def test_render_rejects_visible_opaque_ids_and_full_shas_and_internal_ids(self) -> None:
        bad_leads = [
            "**Answered IC_kwDON9x4201.**",
            "**Answered MDEyOklzc3VlQ29tbWVudDEyMzQ1Ng==.**",
            "Re: IC_kwDON9x4201 — fixed.",
            "**Fixed on " + "a" * 40 + ".**",
            "**Job issue-104-0123456789abcdef0123 completed.**",
            "**Delivery 12345678-1234-1234-1234-123456789abc handled.**",
            "**Handled K0V4C/Erwin#104:comment:99123.**",
        ]
        for lead in bad_leads:
            with self.subTest(lead=lead):
                with self.assertRaises(ValueError):
                    render_operator_comment(OperatorComment(lead=lead, maintainer="K0V4C"))

    def test_truth_in_status_rejects_unverified_approval_but_allows_truthful_negation(self) -> None:
        with self.assertRaises(ValueError):
            render_operator_comment(
                OperatorComment(
                    lead="**This PR is approved and ready to merge.**",
                    maintainer="K0V4C",
                    verified_approval_state="not_approved",
                )
            )
        # Truthful negation must be allowed
        ok = render_operator_comment(
            OperatorComment(
                lead="**CI is green, but this PR is not approved yet.**",
                maintainer="K0V4C",
                verified_approval_state="not_approved",
            )
        )
        self.assertIn("not approved yet", ok)

    def test_extract_reply_targets_hidden_legacy_and_ignores_fenced_and_quoted(self) -> None:
        body = (
            "Normal text\n\n"
            "```markdown\n"
            "<!-- erwin: Re: IC_kwDOFakeFenced1 -->\n"
            "Re: IC_kwDOFakeFenced2 — quoted\n"
            "```\n\n"
            "> <!-- erwin: Re: IC_kwDOFakeQuoted -->\n"
            "> Re: IC_kwDOFakeQuoted2\n\n"
            "Re: PRR_kwDOLegacy1 — legacy answer\n\n"
            "<!-- erwin: Re: IC_kwDOHidden1, IC_kwDOHidden2 -->"
        )
        targets = extract_reply_targets(body)
        self.assertEqual(targets, ["IC_kwDOHidden1", "IC_kwDOHidden2", "PRR_kwDOLegacy1"])

    def test_extract_reply_targets_ignores_inline_multiline_and_variable_backtick_code_spans_but_keeps_real_markers(self) -> None:
        # 1. Single-backtick inline code span must NOT spoof a reply marker
        self.assertEqual(
            extract_reply_targets("Format is `<!-- erwin: Re: IC_kwDOInline1 -->` in docs."),
            [],
        )
        # 2. Variable-length (double/triple) backtick code spans including multiline code spans must NOT spoof
        self.assertEqual(
            extract_reply_targets(
                "Example ``use `<!-- erwin: Re: IC_kwDODouble1 -->` here`` and "
                "```multiline\n<!-- erwin: Re: IC_kwDOMulti1 -->\nspan```."
            ),
            [],
        )
        # 3. Non-standalone hidden marker embedded inside prose line must NOT count as a reply marker
        self.assertEqual(
            extract_reply_targets("See <!-- erwin: Re: IC_kwDOInProse1 --> for reference."),
            [],
        )
        # 4. Ordinary prose containing backticks (including unmatched backtick before paragraph break) MUST NOT lose a genuine standalone marker
        body_with_real = (
            "Checked `FilenameSanitizerTest` and ``path\\sep`` (also note stray ` tick).\n\n"
            "Re: PRR_kwDOLegacyReal — legacy line preserved\n\n"
            "<!-- erwin: Re: IC_kwDOReal1 -->"
        )
        self.assertEqual(
            extract_reply_targets(body_with_real),
            ["IC_kwDOReal1", "PRR_kwDOLegacyReal"],
        )

    def test_extract_reply_targets_handles_indented_code_nested_fences_unclosed_eof_crlf_and_legacy_base64(self) -> None:
        # 1. 4-space-indented and tab-indented Markdown code blocks must NOT count as answers
        self.assertEqual(
            extract_reply_targets("Example:\n\n    <!-- erwin: Re: IC_kwDOIndent4 -->\n\tRe: IC_kwDOTab1\n"),
            [],
        )
        # 2. Four-backtick fence containing a shorter three-backtick example must stay fenced until matching >=4 backticks
        nested_fence = (
            "````markdown\n"
            "```html\n"
            "<!-- erwin: Re: IC_kwDONested1 -->\n"
            "```\n"
            "<!-- erwin: Re: IC_kwDONested2 -->\n"
            "````\n\n"
            "<!-- erwin: Re: IC_kwDOAfterFence -->"
        )
        self.assertEqual(extract_reply_targets(nested_fence), ["IC_kwDOAfterFence"])

        # 3. Unclosed fence through EOF must NOT leak markers
        unclosed_fence = "```markdown\n<!-- erwin: Re: IC_kwDOUnclosedEOF -->\nRe: PRR_kwDOUnclosedEOF\n"
        self.assertEqual(extract_reply_targets(unclosed_fence), [])

        # 4. Real CRLF-delimited standalone marker and legacy base64 ID ending in '==' are preserved
        crlf_body = (
            "Re: MDEyOklzc3VlQ29tbWVudDEyMzQ1Ng== — legacy base64 answer\r\n\r\n"
            "<!-- erwin: Re: IC_kwDOCRLFReal -->\r\n"
        )
        self.assertEqual(
            extract_reply_targets(crlf_body),
            ["IC_kwDOCRLFReal", "MDEyOklzc3VlQ29tbWVudDEyMzQ1Ng=="],
        )

        # 5. Legacy ID boundary rejects glued garbage suffix while accepting clean punctuation
        self.assertEqual(extract_reply_targets("Re: IC_kwDOBad@suffix"), [])
        self.assertEqual(extract_reply_targets("Re: IC_kwDOGood1: fixed."), ["IC_kwDOGood1"])

    def test_reconcile_hidden_legacy_inline_outsider_and_unrelated_replies(self) -> None:
        pr = _make_pr(
            comments=(
                CommentRecord("IC_kwDOQ1", 10, "K0V4C", "Required question: does this reject `..`?", "2026-12-13T10:01:00Z"),
                CommentRecord("IC_kwDOQ2", 11, "K0V4C", "Required question: what about symlinks?", "2026-12-13T10:02:00Z"),
                CommentRecord("IC_kwDOQ3", 12, "K0V4C", "Required question: is WAL closed on Windows?", "2026-12-13T10:03:00Z"),
                # Outsider spoofed marker for Q2 -> MUST BE IGNORED
                CommentRecord("IC_kwDOOut", 13, "random-outsider", "Yes\n\n<!-- erwin: Re: IC_kwDOQ2 -->", "2026-12-13T10:04:00Z"),
                # Unrelated reply from TeodorDjelic without matching marker -> MUST NOT mark Q2 answered
                CommentRecord("IC_kwDOUnrel", 14, "TeodorDjelic", "Thanks, looking into it now!", "2026-12-13T10:05:00Z"),
                # Hidden marker reply from TeodorDjelic for Q1
                CommentRecord("IC_kwDOAns1", 15, "TeodorDjelic", "**Yes.**\n\n<!-- erwin: Re: IC_kwDOQ1 -->", "2026-12-13T10:06:00Z"),
                # Legacy visible Re: reply from TeodorDjelic for Q3
                CommentRecord("IC_kwDOAns3", 16, "TeodorDjelic", "Re: IC_kwDOQ3 — Yes, closed via contextlib.closing.", "2026-12-13T10:07:00Z"),
            ),
            threads=(
                ReviewThreadRecord(
                    id="PRRT_kwDOThread1",
                    is_resolved=False,
                    is_outdated=False,
                    path="factory/operator/state.py",
                    line=42,
                    comments=(
                        ReviewThreadComment("PRRC_1", 5001, "K0V4C", "Why not use BEGIN IMMEDIATE?", "2026-12-13T10:01:00Z"),
                        ReviewThreadComment("PRRC_2", 5002, "TeodorDjelic", "Switched to BEGIN IMMEDIATE.", "2026-12-13T10:08:00Z"),
                    ),
                ),
            ),
        )

        rec = reconcile_comment_targets(pr, expected_responder="TeodorDjelic")
        self.assertIn("IC_kwDOQ1", rec.answered_target_ids)
        self.assertIn("IC_kwDOQ3", rec.answered_target_ids)
        self.assertIn("PRRT_kwDOThread1", rec.answered_target_ids)
        # Q2 must remain unanswered despite outsider spoof and unrelated reply
        self.assertIn("IC_kwDOQ2", rec.unanswered_target_ids)
        self.assertIn("IC_kwDOQ2", rec.open_blocker_ids)
        # Answered required questions transition only to awaiting_peer_acceptance, never silently cleared
        self.assertIn("IC_kwDOQ1", rec.awaiting_peer_acceptance_ids)
        self.assertIn("PRRT_kwDOThread1", rec.awaiting_peer_acceptance_ids)
        # Inline thread carries root comment database_id
        thread_target = [t for t in rec.targets if t.target_id == "PRRT_kwDOThread1"][0]
        self.assertEqual(thread_target.root_comment_database_id, 5001)

    def test_material_status_fingerprint_ignores_non_material_churn(self) -> None:
        fp1 = material_status_fingerprint({"state": "waiting_peer", "head": "abc", "round": 1, "heartbeat_at": "t1"})
        fp2 = material_status_fingerprint({"state": "waiting_peer", "head": "abc", "round": 3, "heartbeat_at": "t9"})
        fp3 = material_status_fingerprint({"state": "approved", "head": "abc", "round": 3, "heartbeat_at": "t9"})
        self.assertEqual(fp1, fp2)
        self.assertNotEqual(fp1, fp3)


if __name__ == "__main__":
    unittest.main()
