import subprocess
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path

from factory.operator import gates
from factory.operator.comments import extract_reply_targets
from factory.operator.github_client import CommentRecord, CommitAuthorRecord, ReviewRecord
from factory.operator.state import Conflict, GitRefSharedStateStore
from factory.operator.writer import CORE, OperatorComment, panel, render_operator_comment
from factory.tests.test_operator_observer import BOLD_COST_BODY, PLAIN_COST_BODY, _make_pr


def git(root, *args):
    return subprocess.run(["git", "-C", str(root), *args], text=True, capture_output=True,
                          check=True, timeout=30).stdout.strip()


class GateTests(unittest.TestCase):
    def test_two_clones_one_last_lease(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            git(root, "init", "--bare", "origin")
            stores = []
            for name in ("one", "two"):
                git(root, "clone", str(root / "origin"), name)
                stores.append(GitRefSharedStateStore(root / name))
            initial = {"a": dict(lane="fix", branch="x", target="pr-1")}
            stores[0].cas("capacity", None, initial)
            reads = [store.read("capacity") for store in stores]

            def compete(i):
                oid, slots = reads[i]
                new = gates.reserve(slots, str(i), dict(lane="fix", branch=str(i), target=f"pr-{2+i}"))
                try:
                    stores[i].cas("capacity", oid, new)
                    return True
                except Conflict:
                    return False

            with ThreadPoolExecutor(max_workers=2) as pool:
                self.assertEqual(sum(pool.map(compete, [0, 1])), 1)
            _, slots = stores[0].read("capacity")
            self.assertEqual(len(slots), 2)
            self.assertIsNone(gates.reserve(slots, "x", dict(lane="build", target="issue-3")))
            self.assertIsNone(gates.reserve(slots, "x", dict(lane="fix", branch="x", target="pr-9")))
            slots = gates.reserve(slots, "r", dict(lane="review", target="pr-10"))
            self.assertIsNone(gates.reserve(slots, "s", dict(lane="review", target="pr-11")))
            slots = gates.reserve(slots, "m", dict(lane="merge", target="pr-9"))
            self.assertIsNone(gates.reserve(slots, "n", dict(lane="merge", target="pr-8")))

    def test_claim_and_single_progress_extension(self):
        sha = "3" * 40
        pr = _make_pr(body=f"<!-- erwin-claim:{sha} -->")
        verify = lambda *_: pr.author
        self.assertIsNone(gates.ownership(pr, {}, verify))
        self.assertIsNone(gates.ownership(pr, {104: sha}, lambda *_: None))
        identity = gates.ownership(pr, {104: sha}, verify)
        self.assertEqual(identity, (pr.author, sha, 104))
        pushed = replace(pr, head_sha="c" * 40, commits=pr.commits + (
            CommitAuthorRecord("c" * 40, pr.author, pr.author),))
        for size, minutes, extra in (("small", 60, 15), ("medium", 150, 30), ("large", 240, 60)):
            record = gates.bind(pr, identity, gates.admission(100, size))
            self.assertEqual(record.deadline_at, 100 + minutes * 60)
            for actor, bundle in ((pr.author, pushed), ("K0V4C", pr)):
                with self.assertRaises(ValueError):
                    gates.extend(record, bundle, actor, 200)
            updated = gates.extend(record, pushed, "K0V4C", 200)
            self.assertEqual(updated.deadline_at, record.deadline_at + extra * 60)
            with self.assertRaises(ValueError):
                gates.extend(updated, pushed, "K0V4C", 201)

    def test_exact_cost_and_feedback_through_landing_gate(self):
        review = ReviewRecord("PRR_pass", "K0V4C", "APPROVED", "", "b" * 40, "2026-01-01")
        pr = _make_pr(head_ref="feature/export", reviews=(review,), review_decision="APPROVED")
        identity = gates.ownership(pr, {}, None)
        evidence = dict(pin=gates.pin(pr), reviewer="K0V4C", verdict="PASS", required_edits=[],
                        slots={k: dict(model=v, verdict="PASS", cost_risk="low") for k, v in CORE.items()},
                        human_gates=[], approval_id=review.id, accepted={}, open_required_question_ids=[])
        record = replace(gates.bind(pr, identity, gates.admission(0, "small")), council_evidence=evidence)
        proof = dict(pin=gates.pin(pr), risk_classify=True, test_diff=True, checks=True,
                     auto_merge_eligible=True, human_gates=[])

        def land(bundle, actor=pr.author, verified=proof):
            return gates.can_land(bundle, record, actor, gates.ownership(bundle, {}, None), verified)

        for body in (BOLD_COST_BODY, PLAIN_COST_BODY):
            self.assertTrue(land(replace(pr, body=body)))
        for body in (PLAIN_COST_BODY.split("- AI")[0], PLAIN_COST_BODY.replace("Tracked automatically", ""),
                     PLAIN_COST_BODY.replace("- AI", "## Other\n- AI"),
                     PLAIN_COST_BODY + "- Cost-Spike Risk: low\n",
                     PLAIN_COST_BODY.replace("none", "lowest"), PLAIN_COST_BODY.replace("none", "spike-risk")):
            self.assertFalse(land(replace(pr, body=body)), body)
        for key, value in dict(base_ref="feature", base_sha="f"*40, head_sha="f"*40, checks=(),
                               reviews=(), mergeable="UNKNOWN", merge_state_status="DIRTY",
                               head_repository_owner=None, is_cross_repository=True, is_draft=True,
                               review_decision="REVIEW_REQUIRED").items():
            self.assertFalse(land(replace(pr, **{key: value})), key)
        for field in ("risk_classify", "test_diff", "checks", "auto_merge_eligible"):
            self.assertFalse(land(pr, verified=dict(proof, **{field: False})))
        self.assertFalse(land(pr, "K0V4C"))
        question = CommentRecord("IC_1234", 10, "K0V4C", "Why?", "2026-01-02")
        answer = CommentRecord("IC_2222", 11, pr.author, "Re: IC_1234", "2026-01-03")
        self.assertFalse(land(replace(pr, comments=(question,))))
        self.assertFalse(land(replace(pr, comments=(question, answer))))
        for text in ("Thanks", "Optional suggestion: rename?"):
            self.assertTrue(land(replace(pr, comments=(replace(question, body=text),))))

    def test_comment_roundtrip_and_no_substitute_reviewer(self):
        spec = OperatorComment("The export stays local.", "K0V4C", ("IC_abcd", "PRR_abc1", "IC_abcd"))
        body = render_operator_comment(spec)
        self.assertEqual(extract_reply_targets(body), ["IC_abcd", "PRR_abc1"])
        self.assertIn("AI agent on behalf of @K0V4C", body)
        for text in ("```", "~~~", "IC_1234", "Re: 123456", "a"*40, "hello\n> quoted", "delivery_id"):
            with self.assertRaises(ValueError):
                render_operator_comment(replace(spec, lead=text))
        with self.assertRaises((KeyError, ValueError)):
            panel({"review_panel": {"substitute": {"model": "unapproved"}}}, _make_pr(), [])
