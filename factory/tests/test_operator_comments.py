"""Read-only behavioral tests for factory.operator.comments (Slice 1 extraction & reconciliation)."""

from __future__ import annotations

import unittest
from dataclasses import replace

from factory.operator.comments import (
    extract_reply_targets,
    material_status_fingerprint,
    reconcile_comment_targets,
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


class TestOperatorCommentsReadOnly(unittest.TestCase):
    def test_unclosed_list_fence_ends_on_nonblank_dedent(self):
        for marker in ("~~~", "```"):
            with self.subTest(marker=marker):
                body = f"- Example\n\n  {marker}md\n  Re: IC_hidden\n\n  sample\nRe: IC_real"
                self.assertEqual(extract_reply_targets(body), ["IC_real"])
                nested = f"1. Outer\n   - {marker}\n     Re: IC_hidden\n   Re: IC_parent"
                self.assertEqual(extract_reply_targets(nested), ["IC_parent"])
                self.assertEqual(extract_reply_targets(f"{marker}\nRe: IC_hidden"), [])

    def test_thematic_break_does_not_open_list_containers(self):
        for divider in ("- - -", "* * *", "   -  -  -  ", "_ _ _"):
            with self.subTest(divider=divider):
                example = f"{divider}\n\n    ~~~\nRe: IC_visible\n"
                self.assertEqual(extract_reply_targets(example), ["IC_visible"])
                self.assertEqual(extract_reply_targets(f"{divider}\n~~~\n    ~~~\nRe: IC_hidden\n~~~"), [])
                self.assertEqual(extract_reply_targets(f"{divider}\n  ~~~\n    ~~~\n  Re: IC_hidden\n  ~~~"), [])
        self.assertEqual(extract_reply_targets("- - -\n  ~~~\n      ~~~\n  Re: IC_hidden\n  ~~~\nRe: IC_visible"), ["IC_visible"])

    def test_same_second_replies_require_order_in_same_connection_without_edit(self):
        stamp = "2026-12-14T01:00:00Z"
        comment = CommentRecord("IC_peer", 1, "K0V4C", "Question?", stamp)
        review = ReviewRecord("PRR_peer", "K0V4C", "COMMENTED", "Question?", None, stamp)
        for key, peer in (("comments", comment), ("reviews", review)):
            reply = replace(peer, id="IC_reply", author="TeodorDjelic", body=f"Re: {peer.id}")
            for rows, answered in (((peer, reply), True), ((reply, peer), False),
                                    ((replace(peer, last_edited_at=stamp), reply), False)):
                with self.subTest(kind=key, rows=rows):
                    pr = _make_pr(**{key: rows})
                    result = reconcile_comment_targets(pr, "TeodorDjelic")
                    self.assertEqual(peer.id in result.answered_target_ids, answered)
        cross = replace(review, author="TeodorDjelic", body="Re: IC_peer")
        pr = _make_pr(comments=(comment,), reviews=(cross,))
        self.assertIn("IC_peer", reconcile_comment_targets(pr, "TeodorDjelic").unanswered_target_ids)
        earlier = replace(comment, id="IC_earlier", created_at="2026-12-13T00:00:00Z")
        reply = replace(comment, id="IC_reply", author="TeodorDjelic", body="Re: IC_peer")
        pr = _make_pr(comments=(comment, reply, earlier))
        self.assertIn("IC_peer", reconcile_comment_targets(pr, "TeodorDjelic").unanswered_target_ids)

    def test_list_continuation_fences_hide_examples_but_not_later_replies(self):
        example = "- Example:\n\n    ~~~markdown\n  Re: IC_1\n    ~~~\n"
        self.assertEqual(extract_reply_targets(example), [])
        self.assertEqual(extract_reply_targets(example + "Re: IC_2\n"), ["IC_2"])
        continuation = "- Example:\n  ~~~text\n  sample\n    ~~~\n\n"
        self.assertEqual(extract_reply_targets(continuation + "Re: IC_1\n"), ["IC_1"])

    def test_nested_fence_dedent_restores_parent_then_top_level(self):
        body = (
            "- Outer\n  1. Inner\n\n       ```md\n     sample\n\n        ```\n"
            "  Parent again\n\n    ~~~\n  Re: IC_parent_example\n    ~~~\n"
            "Outside\n\n    ```\nRe: IC_real\n"
        )
        self.assertEqual(extract_reply_targets(body), ["IC_real"])

    def test_four_space_fence_is_literal_outside_a_list(self):
        for fence in ("~~~", "```"):
            with self.subTest(fence=fence):
                example = f"{fence}markdown\n    {fence}\nRe: IC_1\n{fence}\n"
                self.assertEqual(extract_reply_targets(example), [])
                self.assertEqual(extract_reply_targets(example + "Re: IC_2"), ["IC_2"])
                self.assertEqual(extract_reply_targets(f"- {fence}\n    {fence}\nRe: IC_3"), ["IC_3"])

    def test_inline_comment_suffix_is_not_a_standalone_reply(self):
        self.assertEqual(extract_reply_targets("Editor note <!--\n--> Re: IC_1\n"), [])
        self.assertEqual(extract_reply_targets("Editor note <!--\n-->\nRe: IC_1\n"), ["IC_1"])

    def test_pre_interrupts_quoted_example_before_hidden_marker(self):
        example = "Example `\n<pre>\n`\n\n<!-- erwin: Re: IC_1 -->\n</pre>"
        self.assertEqual(extract_reply_targets(example), [])
        self.assertEqual(extract_reply_targets(example + "\n<!-- erwin: Re: IC_2 -->"), ["IC_2"])
        self.assertEqual(extract_reply_targets("Example `\n<https://example.org>\n<!-- erwin: Re: IC_1 -->\n`"), [])

    def test_quoted_openers_do_not_hide_replies_and_raw_html_is_not_a_reply(self):
        body = "Use `<!--` here.\n\nRe: IC_real\n\n<div>\nRe: IC_example\n<!-- erwin: Re: IC_hidden -->\n</div>"
        self.assertEqual(extract_reply_targets(body), ["IC_real"])

    def test_unrelated_html_comments_and_raw_blocks_are_not_replies(self) -> None:
        body = "<!-- example\nRe: IC_hidden\n-->\n<pre>\nRe: IC_pre\n</pre>\n<!-- erwin: Re: IC_ok -->\nRe: IC_real"
        self.assertEqual(extract_reply_targets(body), ["IC_ok", "IC_real"])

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
        self.assertEqual(
            extract_reply_targets(body),
            ["IC_kwDOHidden1", "IC_kwDOHidden2", "PRR_kwDOLegacy1"],
        )

    def test_extract_reply_targets_ignores_inline_multiline_and_variable_backtick_code_spans_but_keeps_real_markers(self) -> None:
        self.assertEqual(extract_reply_targets("Format is `<!-- erwin: Re: IC_kwDOInline1 -->` in docs."), [])
        self.assertEqual(
            extract_reply_targets(
                "Example ``use `<!-- erwin: Re: IC_kwDODouble1 -->` here`` and "
                "```multiline\n<!-- erwin: Re: IC_kwDOMulti1 -->\nspan```."
            ),
            [],
        )
        self.assertEqual(extract_reply_targets("See <!-- erwin: Re: IC_kwDOInProse1 --> for reference."), [])
        # Panel Defect 11: inline code span replaced with non-whitespace sentinel so trailing marker is NOT standalone!
        self.assertEqual(extract_reply_targets("`note` <!-- erwin: Re: IC_kwDOSentinel1 -->"), [])
        # Panel Defect 11: lazy blockquote continuation line before blank line is ignored!
        self.assertEqual(
            extract_reply_targets("> quoted context\nRe: IC_kwDOLazyBQ1 — continuation\n\nReal prose."),
            [],
        )
        body_with_real = (
            "Checked `FilenameSanitizerTest` and ``path\\sep`` (also note stray ` tick).\n\n"
            "Re: PRR_kwDOLegacyReal — legacy line preserved\n\n"
            "<!-- erwin: Re: IC_kwDOReal1 -->"
        )
        self.assertEqual(extract_reply_targets(body_with_real), ["IC_kwDOReal1", "PRR_kwDOLegacyReal"])

    def test_extract_reply_targets_handles_indented_code_nested_fences_unclosed_eof_crlf_and_legacy_base64(self) -> None:
        self.assertEqual(
            extract_reply_targets("Example:\n\n    <!-- erwin: Re: IC_kwDOIndent4 -->\n\tRe: IC_kwDOTab1\n"),
            [],
        )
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
        self.assertEqual(
            extract_reply_targets("```markdown\n<!-- erwin: Re: IC_kwDOUnclosedEOF -->\nRe: PRR_kwDOUnclosedEOF\n"),
            [],
        )
        crlf_body = (
            "Re: MDEyOklzc3VlQ29tbWVudDEyMzQ1Ng== — legacy base64 answer\r\n\r\n"
            "<!-- erwin: Re: IC_kwDOCRLFReal -->\r\n"
        )
        self.assertEqual(
            extract_reply_targets(crlf_body),
            ["IC_kwDOCRLFReal", "MDEyOklzc3VlQ29tbWVudDEyMzQ1Ng=="],
        )
        self.assertEqual(extract_reply_targets("Re: IC_kwDOBad@suffix"), [])
        self.assertEqual(extract_reply_targets("Re: IC_kwDOGood1: fixed."), ["IC_kwDOGood1"])

    def test_reconcile_hidden_legacy_inline_outsider_and_unrelated_replies(self) -> None:
        hidden = "<!-- example\n<!-- erwin: Re: IC_1 -->\n-->"
        self.assertEqual(extract_reply_targets(hidden), [])
        for body, answered in ((hidden, False), (hidden + "\n<!-- erwin: Re: IC_1 -->", True)):
            example = _make_pr(comments=(
                CommentRecord("IC_1", 1, "K0V4C", "Question?", "1"),
                CommentRecord("IC_2", 2, "TeodorDjelic", body, "2"),
            ))
            self.assertEqual("IC_1" in reconcile_comment_targets(example, "TeodorDjelic").answered_target_ids, answered)
        pr = _make_pr(
            comments=(
                CommentRecord("IC_kwDOQ1", 10, "K0V4C", "Required question: does this reject `..`?", "2026-12-13T10:01:00Z"),
                CommentRecord("IC_kwDOQ2", 11, "K0V4C", "Required question: what about symlinks?", "2026-12-13T10:02:00Z"),
                CommentRecord("IC_kwDOQ3", 12, "K0V4C", "Required question: is WAL closed on Windows?", "2026-12-13T10:03:00Z"),
                CommentRecord("IC_kwDOOut", 13, "random-outsider", "Yes\n\n<!-- erwin: Re: IC_kwDOQ2 -->", "2026-12-13T10:04:00Z"),
                CommentRecord("IC_kwDOUnrel", 14, "TeodorDjelic", "Thanks, looking into it now!", "2026-12-13T10:05:00Z"),
                CommentRecord("IC_kwDOAns1", 15, "TeodorDjelic", "**Yes.**\n\n<!-- erwin: Re: IC_kwDOQ1 -->", "2026-12-13T10:06:00Z"),
                CommentRecord("IC_kwDOAns3", 16, "TeodorDjelic", "Re: IC_kwDOQ3 — Yes, closed via contextlib.closing.", "2026-12-13T10:07:00Z"),
            ),
            threads=(
                ReviewThreadRecord(
                    id="PRRT_kwDOThread1",
                    is_resolved=False,
                    is_outdated=False,
                    path="factory/operator/observer.py",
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
        self.assertIn("IC_kwDOQ2", rec.unanswered_target_ids)
        self.assertIn("IC_kwDOQ2", rec.open_blocker_ids)
        self.assertIn("IC_kwDOQ1", rec.awaiting_peer_acceptance_ids)
        thread_target = [t for t in rec.targets if t.target_id == "PRRT_kwDOThread1"][0]
        self.assertEqual(thread_target.root_comment_database_id, 5001)

    def test_material_status_fingerprint_ignores_non_material_churn(self) -> None:
        fp1 = material_status_fingerprint({"state": "waiting_peer", "head": "abc", "round": 1, "heartbeat_at": "t1"})
        fp2 = material_status_fingerprint({"state": "waiting_peer", "head": "abc", "round": 3, "heartbeat_at": "t9"})
        fp3 = material_status_fingerprint({"state": "approved", "head": "abc", "round": 3, "heartbeat_at": "t9"})
        self.assertEqual(fp1, fp2)
        self.assertNotEqual(fp1, fp3)

    def test_reconcile_tracks_latest_peer_comment_id_on_same_inline_thread(self) -> None:
        pr1 = _make_pr(
            threads=(
                ReviewThreadRecord(
                    id="PRRT_kwDOThread2",
                    is_resolved=False,
                    is_outdated=False,
                    path="factory/operator/observer.py",
                    line=10,
                    comments=(
                        ReviewThreadComment("PRRC_A", None, "K0V4C", "First question?", "2026-12-13T10:01:00Z"),
                    ),
                ),
            )
        )
        pr2 = _make_pr(
            threads=(
                ReviewThreadRecord(
                    id="PRRT_kwDOThread2",
                    is_resolved=False,
                    is_outdated=False,
                    path="factory/operator/observer.py",
                    line=10,
                    comments=(
                        ReviewThreadComment("PRRC_A", None, "K0V4C", "First question?", "2026-12-13T10:01:00Z"),
                        ReviewThreadComment("PRRC_B", None, "K0V4C", "Follow-up on same thread?", "2026-12-13T10:02:00Z"),
                    ),
                ),
            )
        )
        rec1 = reconcile_comment_targets(pr1, expected_responder="TeodorDjelic")
        rec2 = reconcile_comment_targets(pr2, expected_responder="TeodorDjelic")
        self.assertEqual(rec1.targets[0].latest_peer_comment_id, "PRRC_A")
        self.assertEqual(rec2.targets[0].latest_peer_comment_id, "PRRC_B")
        self.assertNotEqual(rec1.targets[0].latest_peer_comment_id, rec2.targets[0].latest_peer_comment_id)

    def test_list_item_fenced_example_and_indented_html_comment_close_ignored(self) -> None:
        from factory.operator.comments import strip_non_authoritative_markdown

        # Fenced example opened on a list-item line must NOT mark a peer question answered!
        list_fenced = (
            "Example format:\n"
            "- ```markdown\n"
            "  Re: IC_kwDOListFenced1 — example only\n"
            "  <!-- erwin: Re: IC_kwDOListFenced2 -->\n"
            "  ```\n"
        )
        self.assertEqual(extract_reply_targets(list_fenced), [])

        # HTML comment whose closing `-->` is indented by 4 spaces must still strip the entire commented block!
        indented_close = (
            "<!--\n"
            "## Cost Impact\n"
            "- **Cost-Spike Risk:** `none`\n"
            "    -->\n"
            "Visible prose\n"
        )
        cleaned = strip_non_authoritative_markdown(indented_close, strip_code_spans=False, strip_html_comments=True)
        self.assertNotIn("Cost Impact", cleaned)
        self.assertIn("Visible prose", cleaned)


if __name__ == "__main__":
    unittest.main()
