"""Offline regressions for the frozen #107 lifecycle decisions."""

import json
import sqlite3
from contextlib import closing
from dataclasses import replace
from datetime import timedelta
from unittest import TestCase
from unittest.mock import patch

from factory.operator import gates, host, state
from factory.operator.github_client import CommentRecord, IssueRecord, ReviewThreadComment, ReviewThreadRecord
from factory.operator.receiver import ensure_private_file
from factory.tests import test_operator_host as fixtures
from factory.tests.test_operator_claims_and_gates import git


class DeliveryTests(TestCase):
    def setUp(self):
        self.h = fixtures.HostTests()
        self.h.setUp()
        self.addCleanup(self.h.doCleanups)
        self.fx = self.h.fx
        self.pr = self.h.gh.prs[104]
        self.shared = self.fx.shared

    def adapter(self, actor):
        return fixtures.owner(self.h.root, self.shared, self.h.gh, actor)

    def request(self, actor="K0V4C"):
        actions = self.h.tick(actor, freed=True)
        requests = [a for a in actions if a["lane"] == "handoff"]
        self.assertEqual(len(requests), 1, actions)
        request = requests[0]
        if request["temporary"]:
            self.addCleanup(self.h.original, ["git", "-C", str(self.h.root), "worktree", "remove",
                                             "--force", request["path"]], capture_output=True)
        return request

    def results(self, request):
        return {name: dict(slot=name, model=model, pin=request["pin"], verdict="PASS", cost_risk="low")
                for name, model in request["slots"].items()}

    def test_claimant_peer_and_shadow_require_same_run_and_branch(self):
        job, sha = "issue-16-" + "a"*32, "c"*40
        branch = "factory/" + job
        admission = dict(job=job, claim_sha=sha, run="A", writer_owner=self.pr.author)
        self.shared.cas("issue-16", None, admission)
        claim = dict(job=job, head=branch, owner="worker", repo="K0V4C/Erwin", issue=16, run="A")
        local = dict(job=job, sha=sha, owner="worker", phase="acquired", run="A", head=branch)
        status = dict(sha=sha, owner=claim, local=[local])
        claimant, peer = self.adapter(self.pr.author), self.adapter("K0V4C")
        shadow = state.SharedSnapshots(self.fx.coordinator().cfg, self.h.gh)
        with patch.object(shadow, "read", return_value=("oid", admission)), \
                patch.object(shadow, "commit", return_value=claim), \
                patch.object(host.OwnerHost, "script", return_value=status):
            for adapter in (claimant, peer, shadow):
                self.assertEqual(adapter.verify_claim(16, sha, branch), self.pr.author)
                for field in ("head", "run"):
                    for value in ("wrong", None):
                        with self.subTest(adapter=type(adapter).__name__, field=field, value=value), patch.dict(claim):
                            if value is None:
                                del claim[field]
                            else:
                                claim[field] = value
                            self.assertIsNone(adapter.verify_claim(16, sha, branch))
                with patch.dict(admission), patch.object(self.shared, "read", return_value=("oid", admission)):
                    del admission["run"]
                    self.assertIsNone(adapter.verify_claim(16, sha, branch))
            status["local"] = []
            self.assertIsNone(claimant.verify_claim(16, sha, branch))

    def test_active_builder_excludes_same_branch_fix_but_not_independent_review(self):
        lease = dict(target="issue-16", lane="build", branch="factory/issue-16", owner=self.pr.author)
        candidate = dict(target="pr-104", lane="fix", branch=lease["branch"])
        self.assertIsNone(gates.reserve({"job": lease}, "fix", candidate))
        self.assertIsNotNone(gates.reserve({"job": lease}, "peer", dict(candidate, lane="review")))

    def test_ack_pair_recovers_once_without_new_intake(self):
        self.h.gh.prs.clear()
        self.h.gh.issues[16] = IssueRecord(16, "Build", self.pr.author, "OPEN", (), self.fx.time.isoformat())
        c = self.fx.coordinator(self.pr.author)
        delivery, = [a for a in c.tick()["planned_actions"] if a["lane"] == "intake"]
        token = delivery["token"]
        self.assertEqual(self.shared.read("capacity")[1][token]["branch"], "factory/" + delivery["job_id"])
        c.journal.put("ack:" + token, True)  # A torn pair from the pre-repair journal.
        with patch.object(self.fx, "build_finished", return_value=True) as finished:
            for _ in range(2):
                self.assertFalse(self.fx.coordinator(self.pr.author).tick()["planned_actions"])
            finished.assert_called_once()
        self.assertIsNone(c.journal.get("delivery:" + token))
        self.assertEqual(self.shared.read("capacity")[1], {})
        self.assertIn(16, self.fx.claims)

    def test_atomic_ack_rolls_back_on_delete_failure(self):
        c = self.fx.coordinator(mode="shadow")
        c.tick()
        c.journal.put("delivery:T", {"token": "T"})
        with closing(c.journal.connect()) as db:
            db.execute("CREATE TRIGGER fail_delete BEFORE DELETE ON entries BEGIN SELECT RAISE(ABORT, 'stop'); END")
        with self.assertRaises(sqlite3.IntegrityError):
            c.journal.acknowledge("T")
        self.assertFalse(c.journal.get("ack:T"))
        self.assertIsNotNone(c.journal.get("delivery:T"))

    def test_known_unlaunched_intake_settles_once_without_releasing_claim(self):
        self.h.gh.prs.clear()
        self.h.gh.issues[16] = IssueRecord(16, "Build", self.pr.author, "OPEN", (), self.fx.time.isoformat())
        c = self.fx.coordinator(self.pr.author)
        delivery, = [a for a in c.tick()["planned_actions"] if a["lane"] == "intake"]
        token = delivery["token"]
        self.assertTrue(c.tick(acknowledge=token)["accepted"])
        c.effects = self.adapter(self.pr.author)
        c.effects.writer_dir = c.store.state_dir
        path = c.store.state_dir / f"{token}.unlaunched.json"
        proof = dict(actor=self.pr.author, token=token, lane="intake", target=delivery["job_id"], launched=False)
        for change in (dict(launched=True), dict(actor="K0V4C"), dict(token="wrong"), dict(target="another")):
            path.write_text(json.dumps(dict(proof, **change)))
            ensure_private_file(path)
            with self.assertRaises(host.WriteBlockedError):
                c.tick(completion=token)
            self.assertIn(token, self.shared.read("capacity")[1])
        path.write_text(json.dumps(proof))
        with patch.object(c.effects, "release_claim", side_effect=AssertionError("claim released")):
            for _ in range(2):
                self.assertEqual(c.tick(completion=token)["unlaunched"], token)
        self.assertFalse(self.shared.read("capacity")[1])
        self.assertEqual(self.fx.claims[16], delivery["claim_sha"])
        self.assertFalse(self.fx.calls)
        self.assertIsNotNone(c.journal.get("intent:" + token))
        with patch.object(c.effects, "scan", side_effect=AssertionError("duplicate scan")), \
                patch.object(c.effects, "admitted", return_value=True) as admitted:
            oid, _ = self.shared.read("capacity")
            busy = {"fix": dict(lane="fix", target="pr-1", branch="factory/" + delivery["job_id"])}
            rev = self.shared.cas("capacity", oid, busy)
            with self.assertRaises(host.WriteBlockedError):
                c.tick(resume_build=token)
            self.shared.cas("capacity", rev, {})
            admitted.return_value = False
            with self.assertRaises(host.WriteBlockedError):
                c.tick(resume_build=token)
            admitted.return_value = True
            with patch.dict(self.fx.summary["budgets"], daily_usd=0), self.assertRaises(host.WriteBlockedError):
                c.tick(resume_build=token)
            self.assertFalse(self.shared.read("capacity")[1])
            with patch.object(state.Journal, "redeliver", side_effect=InterruptedError()), self.assertRaises(InterruptedError):
                c.tick(resume_build=token)
            restarted = self.fx.coordinator(self.pr.author)
            restarted.effects = c.effects
            retry, = [a for a in restarted.tick()["planned_actions"] if a["lane"] == "intake"]
            self.assertNotEqual(retry["token"], token)
            self.assertEqual((retry["claim_sha"], retry["job_id"]), (delivery["claim_sha"], delivery["job_id"]))
            self.assertTrue(c.tick(acknowledge=retry["token"])["accepted"])
            self.assertFalse(c.tick(acknowledge=retry["token"])["accepted"])
            with self.assertRaises(host.WriteBlockedError):
                c.tick(resume_build=token)

    def test_real_parked_job_requires_bound_exit_and_capacity_before_resume(self):
        self.h.gh.prs.clear()
        self.h.gh.issues[16] = IssueRecord(16, "Build", self.pr.author, "OPEN", (), self.fx.time.isoformat())
        c = self.fx.coordinator(self.pr.author)
        delivery, = [a for a in c.tick()["planned_actions"] if a["lane"] == "intake"]
        token, job, sha = delivery["token"], delivery["job_id"], delivery["claim_sha"]
        c.tick(acknowledge=token)
        adapter = self.adapter(self.pr.author)
        adapter.writer_dir = c.store.state_dir
        c.effects = adapter
        record = dict(id=job, issue=16, claim=dict(sha=sha, run=delivery["run"]), history=[])
        owner = dict(job=job, owner="w", head="factory/" + job, run=delivery["run"])
        claim = dict(sha=sha, owner=owner, local=[dict(owner, phase="acquired", sha=sha)])
        receipt = adapter.writer_dir / f"{token}.pause.json"
        proof = {k: delivery[k] for k in ("token", "issue", "job_id", "claim_sha", "run")}
        with patch.object(adapter, "script", side_effect=lambda _, command, *a: record if command == "status" else claim):
            for stage in ("spec-approval", "needs-human"):
                record.update(stage=stage, history=[dict(stage=stage, at=stage + "-time")])
                proof.update(actor=self.pr.author, stage=stage, at=stage + "-time", exited=True)
                receipt.write_text(json.dumps(dict(proof, token="unknown")))
                ensure_private_file(receipt)
                c.tick()
                self.assertIn(token, self.shared.read("capacity")[1])
                receipt.write_text(json.dumps(proof))
                c.tick()
                c.tick()
                self.assertEqual(self.shared.read("capacity")[1], {})
                self.assertEqual(self.fx.claims[16], sha)
                oid, _ = self.shared.read("capacity")
                busy = dict(branch=owner["head"], target="pr-104", lane="fix")
                rev = self.shared.cas("capacity", oid, {"other": busy})
                with self.assertRaises(host.WriteBlockedError):
                    c.tick(resume_build=token)
                self.shared.cas("capacity", rev, {})
                self.assertTrue(c.tick(resume_build=token)["reacquired"])
                c.tick()
                self.assertIn(token, self.shared.read("capacity")[1])

    def claimed_rework(self):
        job, sha, run = "issue-16-" + "f"*32, "c"*40, "run"
        branch = "factory/" + job
        route = self.h.root / "claimed"
        git(self.h.root, "worktree", "add", "-b", branch, str(route), self.pr.head_sha)
        self.fx.claims[16] = sha
        self.shared.cas("issue-16", None, dict(job=job, run=run, writer_owner=self.pr.author, claim_sha=sha,
                                              clock=gates.admission(int(self.fx.time.timestamp()), "medium")))
        edit = CommentRecord("IC_edit", 42, "K0V4C", "Required edit: validate the input", "2026-12-12")
        self.h.gh.prs[104] = replace(self.pr, head_ref=branch, comments=(edit,), linked_issue_numbers=(16,),
                                    linked_issue_authors={16: self.pr.author}, review_decision="APPROVED",
                                    body=self.pr.body + f"\n<!-- erwin-claim:{sha} -->")
        status = dict(id=job, stage="merging", claim=dict(sha=sha, run=run), branch=branch, pr_number=104,
                      worktree=str(route), issue=16, history=[dict(at="checkpoint")])
        owner = dict(job=job, owner="w", head=branch, run=run)
        claim = dict(sha=sha, owner=owner, local=[dict(owner, phase="acquired", sha=sha)])
        service = patch.object(host.OwnerHost, "script", side_effect=lambda _, command, *a:
                               status if command == "status" else claim)
        service.start()
        self.addCleanup(service.stop)
        return job, route, status

    def test_rework_proven_unlaunched_requires_fresh_feedback_before_redelivery(self):
        job, route, status = self.claimed_rework()
        c = self.fx.coordinator(self.pr.author)
        c.effects = self.adapter(self.pr.author)
        c.effects.writer_dir = c.cfg.state_dir / "writer"
        request, = [a for a in c.tick()["planned_actions"] if a["lane"] == "factory_rework"]
        token = request["token"]
        self.assertTrue(c.tick(acknowledge=token)["accepted"])
        path = c.effects.writer_dir / f"{token}.unlaunched.json"
        path.write_text(json.dumps(dict(actor=self.pr.author, token=token, lane="factory_rework",
                                        target=job, launched=False)))
        ensure_private_file(path)
        c.tick(completion=token)
        self.assertFalse(self.shared.read("capacity")[1])
        with patch.dict(status, history=[dict(at="another")]), self.assertRaises(host.WriteBlockedError):
            c.tick(resume_build=token)
        self.assertTrue(c.tick(resume_build=token)["reacquired"])
        retry, = [a for a in c.tick()["planned_actions"] if a["lane"] == "factory_rework"]
        self.assertNotEqual(retry["token"], token)
        self.assertEqual((retry["job_id"], retry["path"]), (job, str(route)))
        self.assertTrue(c.tick(acknowledge=retry["token"])["accepted"])
        self.assertFalse(self.h.calls)

    def test_required_edit_on_approved_claim_routes_only_the_bound_factory_job(self):
        job, route, status = self.claimed_rework()
        with self.subTest(job=job):
            actions = self.h.tick(self.pr.author)
            self.assertNotIn("handoff", [a["lane"] for a in actions])
            delivery, = [a for a in actions if a["lane"] == "factory_rework"]
            self.assertEqual((delivery["job_id"], delivery["path"]), (job, str(route)))
            self.h.tick(self.pr.author, acknowledge=delivery["token"])
            self.h.tick(self.pr.author)
            self.assertIn(delivery["token"], self.shared.read("capacity")[1])
            token = delivery["token"]
            active = self.fx.coordinator(self.pr.author)
            active.effects = self.adapter(self.pr.author)
            initial = active.tick(build_deadline=token)
            self.assertEqual(initial["deadline_at"], delivery["deadline_at"])
            self.fx.time += timedelta(minutes=145)
            passed = replace(self.pr.checks[0], completed_at=self.fx.time.isoformat())
            self.h.gh.prs[104] = replace(self.h.gh.prs[104], checks=(passed,))
            self.h.tick(extension=104)
            active = self.fx.coordinator(self.pr.author)
            active.effects = self.adapter(self.pr.author)
            self.assertEqual(active.tick(build_deadline=token)["deadline_at"], initial["deadline_at"] + 30*60)
            status.update(stage="needs-human", history=[dict(stage="needs-human", at="paused")])
            proof = {k: delivery[k] for k in ("token", "issue", "job_id", "claim_sha", "run")}
            proof.update(actor=self.pr.author, stage="needs-human", at="paused", exited=True)
            receipt = self.h.root / self.pr.author / "writer" / f"{token}.pause.json"

            def restart(**options):
                c = self.fx.coordinator(self.pr.author)
                c.effects = self.adapter(self.pr.author)
                c.effects.writer_dir = receipt.parent
                return c.tick(**options)

            receipt.write_text(json.dumps(proof))
            ensure_private_file(receipt)
            restart(completion=token)
            self.assertFalse(self.shared.read("capacity")[1])
            self.fx.time += timedelta(minutes=6)
            rev, binding = self.shared.read("pr-104")
            changed = self.shared.cas("pr-104", rev, dict(binding, claim_sha="a"*40))
            with self.assertRaises(host.WriteBlockedError):
                restart(resume_build=token)
            self.shared.cas("pr-104", changed, binding)
            self.assertTrue(restart(resume_build=token)["reacquired"])
            status["history"][-1]["at"] = proof["at"] = "paused-again"
            receipt.write_text(json.dumps(proof))
            restart(completion=token)
            self.fx.time += timedelta(minutes=29)
            with self.assertRaises(host.WriteBlockedError):
                restart(resume_build=token)
            self.assertFalse(self.shared.read("capacity")[1])
        self.assertFalse(self.h.calls)

    def test_deadline_during_active_review_preserves_checkout_and_human_hold(self):
        request = self.request()
        self.h.tick(acknowledge=request["token"])
        self.fx.time += timedelta(hours=2)
        self.h.gh.prs[104] = replace(self.pr, labels=("factory:needs-human",))
        with patch.object(host.OwnerHost, "flag") as flag:
            self.h.tick(freed=True)
            flag.assert_called_once_with("pr-104", ["status:blocked"])
        self.assertEqual(self.shared.read("pr-104")[1]["stall"]["category"], "timebox_expired")
        self.assertIn(request["token"], self.shared.read("capacity")[1])
        self.assertEqual(self.h.gh.prs[104].labels, ("factory:needs-human",))

    def test_historical_review_settles_after_base_or_head_drift_without_evidence(self):
        request = self.request()
        self.fx.interrupt = True
        with self.assertRaises(TimeoutError):
            self.h.complete(request, self.results(request))
        self.h.gh.prs[104] = replace(self.h.gh.prs[104], base_sha="e"*40, checks=())
        self.h.tick(completion=request["token"])
        self.assertNotIn(request["token"], self.shared.read("capacity")[1])
        self.assertIsNone(self.shared.read("pr-104")[1]["council_evidence"])
        self.assertEqual(self.fx.events, ["APPROVE"])

    def test_historical_reply_settles_after_push_without_reposting(self):
        q = CommentRecord("IC_need", 42, "K0V4C", "Why?", "2026-12-11")
        self.h.gh.prs[104] = replace(self.pr, comments=(q,))
        request = self.request(self.pr.author)
        with self.fx.interrupt_answer(), self.assertRaises(TimeoutError):
            self.h.complete(request, {"rework": dict(target=q.id, answer="Local only.")})
        head = "c"*40
        self.h.gh.prs[104] = replace(self.h.gh.prs[104], head_sha=head,
                                    commits=(replace(self.pr.commits[0], sha=head),), checks=())
        self.h.tick(self.pr.author, completion=request["token"])
        self.assertFalse(self.shared.read("capacity")[1])
        self.assertFalse(self.fx.events)
        self.assertEqual(self.fx.queued_answer(q.id)["sha"], self.pr.head_sha)

    def test_outsider_during_handoff_does_not_consume_retry(self):
        request = self.request()
        chatter = CommentRecord("IC_chatter", 42, "outside", "What?", "2026-12-12")
        self.h.gh.prs[104] = replace(self.pr, comments=(chatter,), labels=("suspicious_comment",))
        with patch.object(host.OwnerHost, "flag") as flag:
            self.h.complete(request, self.results(request))
            self.h.tick(freed=True)
            flag.assert_called_once_with("pr-104", ["suspicious_comment"])
        self.assertEqual(self.fx.events, ["APPROVE"])

    def test_outsider_and_optional_note_during_final_refresh_do_not_veto(self):
        request = self.request()
        read = self.h.gh.get_pr_bundle
        count = 0

        def arriving(n):
            nonlocal count
            count += 1
            if count == 2:
                notes = (CommentRecord("IC_other", 1, "outside", "No!", "2026-12-12"),
                         CommentRecord("IC_note", 2, "K0V4C", "Optional: could we rename?", "2026-12-12"))
                self.h.gh.prs[n] = replace(self.pr, comments=notes)
            return read(n)

        with patch.object(self.h.gh, "get_pr_bundle", side_effect=arriving), patch.object(host.OwnerHost, "flag") as flag:
            self.h.complete(request, self.results(request))
            flag.assert_called_once_with("pr-104", ["suspicious_comment"])
        self.assertEqual(self.fx.events, ["APPROVE"])

    def test_missing_preparation_never_calls_a_synchronous_worker(self):
        with patch.object(self.fx, "prepare", None), patch.object(self.fx, "worker") as worker:
            result = self.fx.coordinator().tick()
        self.assertFalse(worker.called)
        self.assertEqual(result["planned_actions"][0]["blocked"], "WriteBlockedError")
        self.assertFalse(self.shared.read("capacity")[1])
        self.assertFalse(self.fx.events)

    def test_informational_feedback_cannot_change_actionable_question_or_acceptance(self):
        writer = self.pr.author
        note = CommentRecord("IC_note", 2, "K0V4C", "Optional: Could we rename this?", "2026-12-12")
        self.assertEqual(gates.feedback(replace(self.pr, comments=(note,)), writer), ({}, {}))
        root = ReviewThreadComment("PRRC_question", 91, "K0V4C", "Why?", "2026-12-11")
        reply = ReviewThreadComment("PRRC_answer", 92, writer, "Local.", "2026-12-12")
        thanks = ReviewThreadComment("PRRC_ack", 93, "K0V4C", "Thanks!", "2026-12-13")
        thread = ReviewThreadRecord("PRRT_thread", False, False, "a.dart", 1, (root, reply))
        feedback = lambda *rows: gates.feedback(replace(self.pr, review_threads=(replace(thread, comments=rows),)), writer)
        self.assertEqual(feedback(root, reply), feedback(root, reply, thanks))
        edit = replace(root, body="Why again?", last_edited_at="2026-12-14")
        self.assertIn(thread.id, feedback(edit, reply, thanks)[0])

    def test_unclaimed_adapter_never_uses_head_only_put(self):
        adapter = self.adapter(self.pr.author)
        adapter.proof(self.pr)
        row = dict(number=104, state="open", merged=False, head=dict(ref=self.pr.head_ref, sha=self.pr.head_sha),
                   base=dict(ref="main", sha=self.pr.base_sha))
        with patch.object(adapter, "api", return_value=row) as api:
            with self.assertRaises(host.LandingChanged):
                adapter.merge_pr(104, self.pr.head_sha)
            self.assertFalse(any("PUT" in call.args for call in api.call_args_list))
