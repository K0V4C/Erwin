"""Round-two behavioral controls; use the same tests against the pre-rework checkout."""

import io
import json
import runpy
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from dataclasses import replace
from datetime import timedelta
from pathlib import Path
from unittest.mock import patch

from factory.operator import gates, host, slack, state
from factory.operator.github_client import (CanonicalReadError, CommentRecord, IssueRecord, ReviewThreadComment, ReviewThreadRecord,
                                            SubprocessGitHubReadClient, TickBudgetExhaustedError)
from factory.operator.receiver import ensure_private_file
from factory.operator.writer import WriteBlockedError
from factory.tests import test_operator_coordinator as coordinator_tests
from factory.tests import test_operator_host as host_tests
from factory.tests.test_operator_claims_and_gates import git
from factory.tests.test_operator_observer import _write_readonly_stub_gh


class RecoveryTests(unittest.TestCase):
    def setUp(self):
        self.fx = coordinator_tests.CoordinatorTests()
        self.fx.setUp()
        self.addCleanup(self.fx.doCleanups)
        self.gh, self.shared, self.pr = self.fx.gh, self.fx.shared, self.fx.pr

    def test_acknowledged_job_retains_shared_builder_capacity_until_handback(self):
        self.gh.prs.clear()
        self.gh.issues[16] = IssueRecord(16, "Report", self.pr.author, "OPEN", (), self.fx.time.isoformat())
        tick = lambda **kw: self.fx.coordinator(self.pr.author).tick(**kw)
        delivery, = [a for a in tick()["planned_actions"] if a["lane"] == "intake"]
        self.assertTrue(tick(acknowledge=delivery["token"])["accepted"])
        tick()
        slots = self.shared.read("capacity")[1]
        self.assertEqual(slots[delivery["token"]]["target"], "issue-16")
        slots = gates.reserve(slots, "fix", dict(lane="fix", target="pr-2"))
        self.assertIsNone(gates.reserve(slots, "another", dict(lane="fix", target="pr-3")))
        self.assertIsNotNone(gates.reserve(slots, "peer", dict(lane="review", target="pr-4")))
        with patch.object(self.fx, "build_finished", return_value=True):
            tick()
        self.assertFalse(self.shared.read("capacity")[1])

    def test_scan_external_event_flagged_once_without_claim(self):
        self.gh.prs.clear()
        self.gh.issues[16] = IssueRecord(16, "Report", self.pr.author, "OPEN", (), self.fx.time.isoformat())
        with patch.object(self.fx, "scan", side_effect=lambda guard, emit: emit(dict(event="external", issue=17))):
            result = self.fx.coordinator().tick()
            self.fx.coordinator().tick(freed=True)
        self.assertEqual(self.fx.flags, [("issue-17", ["suspicious", "factory:needs-human"])])
        self.assertIn("external", [a["lane"] for a in result["planned_actions"]])
        self.assertFalse(self.fx.claims)

    def test_thread_resolution_neither_accepts_nor_overrides_exact_peer_acceptance(self):
        self.fx.coordinator().tick()
        root = ReviewThreadComment("PRRC_root", 91, "K0V4C", "Required question: why?", "2026-12-12")
        answer = ReviewThreadComment("PRRC_answer", 92, self.pr.author, "Local only.", "2026-12-13")
        thread = ReviewThreadRecord("PRRT_thread", True, False, "a.dart", 1, (root, answer))
        self.gh.prs[104] = replace(self.gh.prs[104], review_threads=(thread,))
        self.fx.coordinator(self.pr.author).tick()
        self.assertNotIn("merge", self.fx.events)
        self.gh.prs[104] = replace(self.gh.prs[104], review_threads=(replace(thread, is_resolved=False),))
        self.fx.time += timedelta(minutes=1)
        self.fx.coordinator().tick(freed=True)
        self.assertEqual(self.fx.events, ["APPROVE", "APPROVE"])
        self.assertEqual(self.fx.calls[-1][0], "questions")
        thanks = ReviewThreadComment("PRRC_ack", 93, "K0V4C", "Thanks!", "2026-12-14")
        acknowledged = replace(thread, is_resolved=False, comments=(root, answer, thanks))
        self.gh.prs[104] = replace(self.gh.prs[104], review_threads=(acknowledged,))
        calls = list(self.fx.calls)
        self.fx.coordinator(self.pr.author).tick(freed=True)
        self.assertEqual(self.fx.events[-1], "merge")
        self.assertEqual(self.fx.calls, calls)

    def test_sweep_waits_for_oldest_green_on_last_page(self):
        older = replace(self.pr.checks[0], completed_at="2026-12-09T01:00:00Z")
        self.gh.prs[105] = replace(self.pr, number=105, head_ref="older", checks=(older,))
        original = self.gh.get_pr_bundle

        def partial(number):
            if number == 105:
                raise TickBudgetExhaustedError("page limit")
            return original(number)

        with patch.object(self.gh, "get_pr_bundle", side_effect=partial):
            self.fx.coordinator().tick()
        self.assertFalse(self.fx.calls)
        self.fx.coordinator().tick()
        self.assertTrue(self.gh.prs[105].reviews)
        self.assertFalse(self.gh.prs[104].reviews)

    def test_scan_permission_survives_planning_budget_and_intake_replays_until_ack(self):
        self.gh.prs.clear()
        self.gh.issues[16] = IssueRecord(16, "Report", self.pr.author, "OPEN", (), self.fx.time.isoformat())
        with patch.object(self.gh, "get_issue", side_effect=TickBudgetExhaustedError("planning")):
            first = self.fx.coordinator(self.pr.author).tick()
        self.assertEqual(first.get("deferred"), "read_budget")
        with patch.object(self.fx, "scan", wraps=self.fx.scan) as scan:
            second = self.fx.coordinator(self.pr.author).tick()
            deliveries = [a for a in second["planned_actions"] if a["lane"] == "intake"]
            self.assertEqual(len(deliveries), 1)
            token = deliveries[0]["token"]
            self.assertEqual(self.fx.coordinator(self.pr.author).tick()["planned_actions"], deliveries)
            self.assertTrue(self.fx.coordinator(self.pr.author).tick(acknowledge=token)["accepted"])
            self.assertFalse(self.fx.coordinator(self.pr.author).tick(acknowledge=token)["accepted"])
            self.assertFalse(self.fx.coordinator(self.pr.author).tick()["planned_actions"])
            self.assertEqual(scan.call_count, 1)

    def test_large_eligible_queue_yields_to_peer_after_bounded_restart(self):
        self.gh.issues = {n: IssueRecord(n, "Task", self.pr.author, "OPEN", (), self.fx.time.isoformat())
                          for n in range(200, 321)}
        read = self.gh.get_issue
        visited = []

        def bounded(n):
            if self.gh.requests_used >= 120:
                raise TickBudgetExhaustedError("tick cap")
            visited.append(n)
            return read(n)

        with patch.object(self.gh, "get_issue", side_effect=bounded), \
                patch.object(self.fx, "scan", return_value=None) as scan:
            for _ in range(4):
                result = self.fx.coordinator().tick()
                self.assertLessEqual(result["api_requests_used"], 120)
                if not result.get("deferred"):
                    break
            self.assertEqual(self.fx.events, ["APPROVE"])
            self.assertEqual(scan.call_count, 1)
            self.assertEqual(visited, list(self.gh.issues))

    def test_inline_correction_after_rejection_requires_fresh_judgment(self):
        self.fx.coordinator().tick()
        root = ReviewThreadComment("PRRC_root", 91, "K0V4C", "Required question: why?", "2026-12-11")
        first = ReviewThreadComment("PRRC_answer", 92, self.pr.author, "Not sure.", "2026-12-12")
        thread = ReviewThreadRecord("PRRT_thread", False, False, "a.dart", 1, (root, first))
        self.gh.prs[104] = replace(self.gh.prs[104], review_threads=(thread,))
        with patch.object(self.fx, "worker", return_value=False) as judge:
            self.fx.coordinator().tick(freed=True)
            self.assertEqual(judge.call_count, 1)
        corrected = replace(first, id="PRRC_corrected", database_id=93, body="Local only.", created_at="2026-12-13")
        self.gh.prs[104] = replace(self.gh.prs[104], review_threads=(replace(thread, comments=(root, first, corrected)),))
        self.fx.coordinator(self.pr.author).tick(freed=True)
        self.assertEqual(self.fx.events, ["APPROVE"])
        self.fx.time += timedelta(minutes=1)
        self.fx.coordinator().tick(freed=True)
        self.assertEqual(self.fx.events, ["APPROVE", "APPROVE"])
        self.assertEqual([c[0] for c in self.fx.calls[5:]], ["questions"])

    def test_factory_branch_without_claim_link_is_held_on_both_pcs(self):
        self.fx.claims[16] = "c"*40
        q = CommentRecord("IC_need", 1, "K0V4C", "Why?", "2026-12-11")
        self.gh.prs[104] = replace(self.pr, head_ref="factory/issue-16-"+"f"*32, comments=(q,))
        for actor in (self.pr.author, "K0V4C"):
            actions = self.fx.coordinator(actor).tick()["planned_actions"]
            self.assertEqual([item["lane"] for item in actions], ["hold"])
        self.assertFalse(self.fx.calls)
        self.assertFalse(self.fx.events)

    def test_crash_between_deadline_and_pr_deletion_releases_landing_once(self):
        issue = IssueRecord(16, "Report", self.pr.author, "OPEN", (), self.fx.time.isoformat())
        self.gh.prs.clear()
        self.gh.issues[16] = issue
        intake, = [a for a in self.fx.coordinator(self.pr.author).tick()["planned_actions"] if a["lane"] == "intake"]
        self.assertTrue(self.fx.coordinator(self.pr.author).tick(acknowledge=intake["token"])["accepted"])
        self.gh.prs[104] = replace(self.pr, head_ref="factory/" + intake["job_id"],
                                    linked_issue_numbers=(16,), linked_issue_authors={16: issue.author},
                                    body=self.pr.body + f"\n<!-- erwin-claim:{self.fx.claims[16]} -->")
        self.fx.coordinator().tick()
        self.gh.issues[16] = replace(issue, state="CLOSED")
        cas = self.shared.cas

        def crash(key, oid, data):
            if key == "pr-104" and data is None:
                raise InterruptedError("interrupted cleanup")
            return cas(key, oid, data)

        with patch.object(self.shared, "cas", side_effect=crash), self.assertRaises(InterruptedError):
            self.fx.coordinator(self.pr.author).tick(freed=True)
        self.assertIsNone(self.shared.read("issue-16")[1])
        self.assertTrue(self.shared.read("capacity")[1])
        with patch.object(self.fx, "release_claim", side_effect=AssertionError("claim released twice")):
            self.fx.coordinator(self.pr.author).tick()
        self.assertFalse(self.shared.read("capacity")[1])
        self.assertIsNone(self.shared.read("pr-104")[1])
        self.assertEqual(self.fx.events.count("merge"), 1)

    def test_crash_after_issue_cas_recovers_intake_without_new_scan(self):
        self.gh.prs.clear()
        self.gh.issues[16] = IssueRecord(16, "Report", self.pr.author, "OPEN", (), self.fx.time.isoformat())
        cas = self.shared.cas

        def crash(key, rev, value):
            result = cas(key, rev, value)
            if key == "issue-16":
                raise InterruptedError("after admission, before output")
            return result

        with patch.object(self.shared, "cas", side_effect=crash), self.assertRaises(InterruptedError):
            self.fx.coordinator(self.pr.author).tick()
        token = next(iter(self.shared.read("capacity")[1]))
        with patch.object(self.fx, "scan", side_effect=AssertionError("duplicate intake scan")):
            actions = self.fx.coordinator(self.pr.author).tick()["planned_actions"]
        self.assertEqual([a["token"] for a in actions if a["lane"] == "intake"], [token])
        self.assertEqual(self.shared.read("capacity")[1], {token: dict(
            owner=self.pr.author, lane="build", target="issue-16",
            branch="factory/issue-16-"+"d"*32, job="issue-16-"+"d"*32)})

    def test_root_change_after_worker_started_cannot_post(self):
        root = ReviewThreadComment("PRRC_xxxx", 123, "K0V4C", "Required question: why?", "2026-12-12")
        thread = ReviewThreadRecord("PRRT_note", False, False, "a.dart", 5, (root,))
        self.gh.prs[104] = replace(self.pr, review_threads=(thread,))

        def drift(*args, **kwargs):
            moved = replace(thread, comments=(replace(root, database_id=456),))
            self.gh.prs[104] = replace(self.pr, review_threads=(moved,))
            return dict(target=thread.id, answer="Fixed locally.")

        with patch.object(self.fx, "worker", side_effect=drift) as worker, \
                patch.object(slack.Board, "queue", side_effect=AssertionError("stale root reply")):
            self.fx.coordinator(self.pr.author).tick()
        self.assertEqual(worker.call_count, 1)
        self.assertFalse(self.fx.events)

    def test_discovery_persists_sizes_and_check_or_review_progress(self):
        self.gh.prs[104] = replace(self.pr, labels=("size:medium",), checks=())
        self.gh.prs[105] = replace(self.pr, number=105, labels=("size:large",), head_ref="second")
        self.fx.coordinator().tick()
        self.fx.time += timedelta(minutes=5)
        passed = replace(self.pr.checks[0], completed_at=self.fx.time.isoformat())
        self.gh.prs[104] = replace(self.gh.prs[104], labels=(), checks=(passed,))
        for number, base, extra, progress in ((104, 150, 30, "check"), (105, 240, 60, "review")):
            with self.subTest(number=number):
                before = self.shared.read(f"pr-{number}")[1]
                self.assertEqual(before["deadline_at"] - before["admitted_at"], base * 60)
                self.fx.coordinator().tick(extension=number)
                after = self.shared.read(f"pr-{number}")[1]
                self.assertEqual(after["deadline_at"] - before["deadline_at"], extra * 60)
                self.assertEqual(after["peer_extension"]["progress"], progress)

    def test_inline_optional_and_author_only_neither_dispatch_nor_veto(self):
        root = ReviewThreadComment("PRRC_xxxx", 919, "K0V4C", "Optional suggestion: simplify?", "2026-12-12")
        note = ReviewThreadRecord("PRRT_note", False, False, "a.dart", 5, (root,))
        own = replace(note, id="PRRT_self", comments=(replace(root, id="PRRC_self", author=self.pr.author),))
        self.gh.prs[104] = replace(self.pr, review_threads=(note, own))
        with patch.object(slack.Board, "queue", side_effect=AssertionError("optional reply")):
            self.fx.coordinator(self.pr.author).tick()
        self.assertFalse(self.fx.calls)
        self.fx.coordinator().tick()
        self.assertEqual(self.fx.events, ["APPROVE"])
        self.fx.coordinator(self.pr.author).tick(freed=True)
        self.assertEqual(self.fx.events[-1], "merge")

    def test_missing_numeric_inline_root_blocks_before_spending(self):
        root = ReviewThreadComment("PRRC_xxxx", None, "K0V4C", "Required edit: fix this", "2026-12-12")
        note = ReviewThreadRecord("PRRT_note", False, False, "a.dart", 5, (root,))
        self.gh.prs[104] = replace(self.pr, review_threads=(note,))
        result = self.fx.coordinator(self.pr.author).tick()
        self.assertFalse(self.fx.calls)
        self.assertEqual(result["planned_actions"][0]["blocked"], "missing inline root")
        self.assertIn(note.id, gates.feedback(self.gh.prs[104], self.pr.author)[0])

    def test_proof_exception_backoff_and_expired_other_lane(self):
        self.gh.prs[105] = replace(self.pr, number=105, checks=(), head_ref="another")
        with patch.object(self.fx, "proof", side_effect=WriteBlockedError("bad risk")) as proof:
            self.fx.coordinator().tick()
            self.fx.coordinator().tick(freed=True)
            self.assertEqual(proof.call_count, 1)
            self.fx.time += timedelta(minutes=5)
            self.fx.coordinator().tick()
            self.fx.time += timedelta(minutes=5)
            self.fx.coordinator().tick()
            self.assertEqual(proof.call_count, 2)
            self.fx.time += timedelta(hours=1)
            self.fx.coordinator().tick()
        self.assertTrue(self.shared.read("pr-105")[1]["stall"])
        self.assertFalse(self.fx.calls)

    def test_failed_landing_proof_is_bounded_and_parks_at_expiry(self):
        self.fx.coordinator().tick()
        with patch.object(self.fx, "proof", side_effect=WriteBlockedError("failed checks")) as proof:
            for _ in range(3):
                self.fx.coordinator(self.pr.author).tick(freed=True)
                self.fx.time += timedelta(minutes=5)
            self.assertEqual(proof.call_count, 2)
            self.fx.time += timedelta(hours=1)
            self.fx.coordinator(self.pr.author).tick()
        self.assertTrue(self.shared.read("pr-104")[1]["stall"])
        self.assertNotIn("merge", self.fx.events)

    def test_proof_failure_after_global_lock_is_not_retried_on_every_wake(self):
        self.fx.coordinator().tick()
        approved = self.fx.proof(self.pr)
        with patch.object(self.fx, "proof", side_effect=[approved, WriteBlockedError("lost proof")]) as proof:
            self.fx.coordinator(self.pr.author).tick()
            self.fx.coordinator(self.pr.author).tick(freed=True)
        self.assertEqual(proof.call_count, 2)
        self.assertFalse(self.shared.read("capacity")[1])
        self.assertIsNone(self.shared.read("pr-104")[1]["merge_intent"])
        self.assertNotIn("merge", self.fx.events)

    def test_claimed_shadow_both_identities_no_fetch_or_writer_state(self):
        sha, admission_sha = "c"*40, "d"*40
        job = "issue-16-abc"
        self.fx.claims[16] = sha
        admission = dict(job=job, run="run", claim_sha=sha, writer_owner=self.pr.author,
                         clock=gates.admission(int(self.fx.time.timestamp()), "medium"))
        claim = dict(repo="K0V4C/Erwin", job=job, run="run", head="factory/"+job, issue=16)
        question = CommentRecord("IC_1111", 2, "K0V4C", "Why?", "2026-12-13")
        self.gh.prs[104] = replace(self.pr, linked_issue_numbers=(16,), linked_issue_authors={16: self.pr.author},
                                    comments=(question,), head_ref=claim["head"],
                                    body=self.pr.body + f"\n<!-- erwin-claim:{sha} -->")

        def snapshot(cmd):
            self.assertEqual(cmd[0], "api")
            oid = cmd[1].split("/")[-1]
            return dict(sha=oid, message=json.dumps({sha: claim, admission_sha: admission}[oid]))

        def remote(cmd, **kwargs):
            self.assertIn("ls-remote", cmd)
            ref = cmd[-1]
            out = f"{admission_sha}\t{ref}" if ref.endswith("issue-16") else ""
            return subprocess.CompletedProcess(cmd, 0, out, "")

        self.gh._run_gh_json = snapshot
        with patch("subprocess.run", side_effect=remote):
            for actor, lane in ((self.pr.author, "fix"), ("K0V4C", "review")):
                c = self.fx.coordinator(actor, mode="shadow")
                c.shared = state.SharedSnapshots(c.cfg, self.gh)
                self.assertEqual(c.tick()["planned_actions"][0]["lane"], lane)
                self.assertFalse((c.cfg.state_dir / "writer").exists())
        self.assertFalse(self.fx.calls)


class BoundaryTests(unittest.TestCase):
    def test_metadata_hook_is_not_a_source_gate(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            git(root, "init", "--bare", "origin")
            git(root, "clone", str(root / "origin"), "clone")
            checkout = root / "clone"
            hook = checkout / ".git/hooks/pre-push"
            hook.write_bytes(b"#!/bin/sh\nexit 1\n")
            hook.chmod(0o755)
            git(checkout, "config", "core.hooksPath", str(hook.parent))
            shared = state.GitRefSharedStateStore(checkout)
            rev = shared.cas("capacity", None, {})
            self.assertEqual(shared.read("capacity"), (rev, {}))
            with self.assertRaises(subprocess.CalledProcessError):
                git(checkout, "push", "origin", f"{rev}:refs/heads/source")
            shared.cas("capacity", rev, None)
            self.assertEqual(shared.read("capacity"), (None, None))

    def test_git_for_windows_bash(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(host.sys, "platform", "win32"):
            root = Path(tmp)
            bash = root / "bin/bash.exe"
            bash.parent.mkdir()
            bash.touch()
            script = root / "factory/checks.sh"
            with patch.object(subprocess, "check_output", return_value=str(root / "mingw64/libexec/git-core")):
                self.assertEqual(host.checks_command(script, root),
                                 [str(bash), "--", script.as_posix(), root.as_posix()])


class HostRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.h = host_tests.HostTests()
        self.h.setUp()
        self.addCleanup(self.h.doCleanups)
        self.fx = self.h.fx
        self.pr = self.h.gh.prs[104]

    def adapter(self):
        return host_tests.owner(self.h.root, self.fx.shared, self.h.gh, "K0V4C")

    def request(self):
        request, = [action for action in self.h.tick() if action["lane"] == "handoff"]
        self.addCleanup(self.discard, request)
        return request

    def discard(self, request):
        if Path(request["path"]).is_dir():
            self.h.original(["git", "-C", str(self.h.root), "worktree", "remove", "--force", request["path"]],
                            check=True, capture_output=True)

    @staticmethod
    def results(request):
        return {name: dict(slot=name, pin=request["pin"], model=model, verdict="PASS", cost_risk="none")
                for name, model in request["slots"].items()}

    def test_unacknowledged_expired_request_releases_without_launch(self):
        request = self.request()
        self.fx.time += timedelta(hours=2)
        with patch.object(host.OwnerHost, "flag") as flag:
            self.assertIn("expired", [a["lane"] for a in self.h.tick()])
            flag.assert_called_once_with("pr-104", ["status:blocked"])
        self.assertFalse(self.fx.shared.read("capacity")[1])
        self.assertFalse(Path(request["path"]).exists())

    def test_claimed_merging_writer_is_answer_only(self):
        job, sha = "issue-16-" + "f"*32, "c"*40
        branch = "factory/" + job
        route = self.h.root / "claimed"
        git(self.h.root, "worktree", "add", "-b", branch, str(route), self.pr.head_sha)
        self.fx.claims[16] = sha
        self.fx.shared.cas("issue-16", None, dict(job=job, writer_owner=self.pr.author, claim_sha=sha,
                                                clock=gates.admission(int(self.fx.time.timestamp()), "medium")))
        q = CommentRecord("IC_late", 23, "K0V4C", "Why?", "2026-12-12")
        self.h.gh.prs[104] = replace(self.pr, head_ref=branch, linked_issue_numbers=(16,),
                                   linked_issue_authors={16: self.pr.author}, comments=(q,), review_decision="APPROVED",
                                   body=self.pr.body + f"\n<!-- erwin-claim:{sha} -->")
        status = dict(stage="merging", branch=branch, worktree=str(route), claim=dict(sha=sha), pr_number=104)
        rev, admission = self.fx.shared.read("issue-16")
        self.fx.shared.cas("issue-16", rev, dict(admission, run="A"))
        claim = dict(sha=sha, owner=dict(job=job, owner="worker", head=branch, run="A"),
                     local=[dict(job=job, sha=sha, phase="acquired", owner="worker", run="A", head=branch)])

        def service(name, command, *args):
            self.assertEqual(name, "job")
            return {"status": status, "claim-status": claim}[command]

        def offline(args, **kwargs):
            if args[:2] == ["git", "symbolic-ref"]:
                return self.h.original(args, **kwargs)
            return self.h.offline(args, **kwargs)

        with patch.object(host.OwnerHost, "script", side_effect=service), patch("subprocess.run", side_effect=offline):
            request, = [a for a in self.h.tick(self.pr.author) if a["lane"] == "handoff"]
            self.assertEqual(request["slots"], {"answer": "claude-haiku-5.5"})
            self.assertEqual(request["path"], str(route))
            self.assertFalse(request["temporary"])
            with self.assertRaises(ValueError):
                self.h.complete(request, {"answer": dict(sha="b"*40)})
            self.assertFalse(self.h.calls)
            self.fx.time += timedelta(minutes=5)
            retry, = [a for a in self.h.tick(self.pr.author) if a["lane"] == "handoff"]
            self.h.complete(retry, {"answer": dict(target=q.id, answer="Local only.")})
        self.assertFalse(self.fx.events)
        self.assertFalse(self.h.calls)
        self.assertEqual(self.fx.queued_answer(q.id)["answer"], "Local only.")
        self.assertTrue(route.is_dir())
        self.assertEqual(git(route, "rev-parse", "HEAD"), self.pr.head_sha)

    def test_unclaimed_adapter_rejects_last_moment_base_drift(self):
        adapter = self.adapter()
        adapter.proof(self.pr)
        for key, value in (("ref", "other"), ("sha", "c"*40)):
            base = {"ref": "main", "sha": self.pr.base_sha, key: value}
            row = dict(number=104, state="open", merged=False, base=base,
                       head=dict(ref=self.pr.head_ref, sha=self.pr.head_sha))
            with patch.object(adapter, "api", return_value=row) as api, self.assertRaises(WriteBlockedError):
                adapter.merge_pr(104, self.pr.head_sha)
            api.assert_not_called()

    def test_real_reader_to_checkout_proof_and_specialist_routing(self):
        pr = self.pr
        state_file = self.h.root / "read.json"
        fixture = dict(title=pr.title, body=pr.body, author=pr.author, base_sha=pr.base_sha,
                       override_meta={"headRefName": pr.head_ref},
                       head_sha=pr.head_sha, commits=[dict(commit=dict(
                           oid=pr.head_sha, message="change", author=dict(user=dict(login=pr.author)),
                           committer=dict(user=dict(login="web-flow"))))])
        check = dict(__typename="CheckRun", name="factory-checks", status="COMPLETED",
                     conclusion="SUCCESS", completedAt="2026-12-13T10:05:00Z")
        state_file.write_text(json.dumps(dict(prs={"104": fixture}, required_checks=["factory-checks"],
                                              checks_by_oid={pr.head_sha: [check]})), encoding="utf-8")
        stub = _write_readonly_stub_gh(self.h.root, state_file, self.h.root / "gh.log")
        client = SubprocessGitHubReadClient("K0V4C/Erwin", gh_executable=str(stub))
        with patch("subprocess.run", side_effect=self.h.original):
            bundle = client.get_pr_bundle(104)
        self.h.gh.prs[104] = bundle
        request = self.request()
        self.assertIn("security", request["slots"])
        self.assertEqual(request["pin"], gates.pin(pr))
        self.assertTrue((Path(request["path"]) / "factory/operator/coordinator.py").is_file())

    def test_full_diff_routes_both_surfaces_even_when_bundle_has_no_paths(self):
        path = self.h.root / "app/lib/home.dart"
        path.parent.mkdir(parents=True)
        path.write_text("class Home {}\n", encoding="utf-8")
        git(self.h.root, "add", "app/lib/home.dart")
        git(self.h.root, "commit", "-m", "UI fixture")
        head = git(self.h.root, "rev-parse", "HEAD")
        self.fx.pr = replace(self.pr, head_sha=head, commits=(replace(self.pr.commits[0], sha=head),),
                             checks=(replace(self.pr.checks[0], head_sha=head),))
        self.h.gh.prs[104] = self.fx.pr
        self.fx.raw["surface_reviewers"]["ui"] = {"ui": "claude-haiku-5.5", "ux": "claude-sonnet-5.5"}
        with self.assertRaises(WriteBlockedError):
            self.adapter().proof(self.fx.pr)  # Stub reports just one file.

        def report(args, **kwargs):
            if Path(args[1]).name == "risk-classify":
                return subprocess.CompletedProcess(args, 0, json.dumps(dict(
                    base_ref=self.pr.base_sha, files_changed=2, computed_risk="low",
                    auto_merge_eligible=True, escalation_triggers=[])), "")
            return self.h.offline(args, **kwargs)

        with patch("subprocess.run", side_effect=report):
            request = self.request()
        self.assertEqual(set(request["slots"]) - set(coordinator_tests.CORE),
                         {"security", "ui", "ux"})

    def historical_reply(self, request, answer):
        """Seed the previous release's interrupted inline effect for read-only recovery."""
        cls = coordinator_tests.OperatorCoordinator
        save = cls.effect

        def historical(coordinator, intent, kind, **data):
            self.assertEqual(kind, "slack")
            target = data["target"]
            root = intent["item"]["roots"][target]
            pr = self.h.gh.get_pr_bundle(request["number"])
            previous = coordinator.reply_messages(pr, target, root)
            save(coordinator, intent, "reply", body=answer, target=target, root=root,
                 previous=[message.id for message in previous])
            coordinator.effects.api(f"pulls/{pr.number}/comments/{root}/replies", "POST", body=answer)

        with patch.object(cls, "effect", historical), self.assertRaises(TimeoutError):
            self.h.complete(request, {"rework": dict(target="PRRT_target", answer=answer)})

    def test_host_reconciles_pre_migration_exact_reply_on_restart(self):
        root = ReviewThreadComment("PRRC_origin", 9000000001, "K0V4C", "Why?", "2026-12-11")
        thread = ReviewThreadRecord("PRRT_target", False, False, "a.dart", 8, (root,))
        self.h.gh.prs[104] = replace(self.pr, review_threads=(thread,))
        request, = [a for a in self.h.tick(self.pr.author) if a["lane"] == "handoff"]
        self.addCleanup(self.discard, request)
        calls = []

        def post(args, **kwargs):
            if args[0] != "gh":
                return self.h.offline(args, **kwargs)
            calls.append(args[5:])
            body = json.loads(kwargs["input"])["body"]
            self.assertNotIn("<!--", body)
            answer = ReviewThreadComment("PRRC_reply", 9000000002, self.pr.author, body, "2026-12-14")
            self.h.gh.prs[104] = replace(self.pr, review_threads=(replace(thread, comments=(root, answer)),))
            raise TimeoutError("lost successful response")

        with patch("subprocess.run", side_effect=post):
            self.historical_reply(request, "Only local data is used.")
            self.h.tick(self.pr.author, freed=True)
        self.assertEqual(calls, [["POST", "repos/K0V4C/Erwin/pulls/104/comments/9000000001/replies", "--input", "-"]])
        self.assertFalse(self.fx.shared.read("capacity")[1])

    def canonical_thread(self):
        """Route every read through the real adapter; only the outbound POST is simulated."""
        pr = self.pr
        root = dict(id="PRRC_root", databaseId="9000000001", author={"login": "K0V4C"},
                    body="What about Windows?", createdAt="2026-12-13T10:01:00Z",
                    lastEditedAt="2026-12-13T11:03:00+01:00")
        previous = dict(id="PRRC_old", databaseId=9000000002, author={"login": pr.author},
                        body="Only local data is used.", createdAt="2026-12-13T10:02:00Z", lastEditedAt=None)
        thread = dict(id="PRRT_target", isResolved=False, isOutdated=False, path="a.dart", line=8,
                      comments=dict(nodes=[root], pageInfo=dict(hasNextPage=True, endCursor="next")))
        row = dict(title=pr.title, body=pr.body, author=pr.author, base_sha=pr.base_sha, head_sha=pr.head_sha,
                   override_meta={"headRefName": pr.head_ref},
                   review_threads=[thread], commits=[dict(commit=dict(oid=pr.head_sha, message="change",
                       author=dict(user=dict(login=pr.author)), committer=dict(user=dict(login="web-flow"))))])
        page = [previous]
        data = dict(auth_login=pr.author, prs={"104": row}, issues={}, required_checks=["build"], thread_page=page)
        source = self.h.root / "inline.json"
        log = self.h.root / "inline.log"
        stub = str(_write_readonly_stub_gh(self.h.root, source, log))
        self.fx.gh = self.h.gh = SubprocessGitHubReadClient("K0V4C/Erwin", gh_executable=stub)
        calls = []
        self.inline_flags = []

        def offline(args, **kwargs):
            if args[0] == stub:
                # Run the same hermetic gh driver without launching Python for each GraphQL page.
                source.write_text(json.dumps(data), encoding="utf-8")
                driver = str(self.h.root / "stub_gh.py")
                output = io.StringIO()
                with patch.object(sys, "argv", [driver, str(source), str(log), *args[1:]]), \
                        redirect_stdout(output), self.assertRaises(SystemExit) as stop:
                    runpy.run_path(driver)
                return subprocess.CompletedProcess(args, stop.exception.code, output.getvalue(), "")
            if args[0] != "gh":
                return self.h.offline(args, **kwargs)
            if args[5:] == ["POST", "repos/K0V4C/Erwin/issues/104/labels", "--input", "-"]:
                self.inline_flags.append(json.loads(kwargs["input"])["labels"])
                return subprocess.CompletedProcess(args, 0, "[]", "")
            self.assertEqual(args[5:], ["POST", "repos/K0V4C/Erwin/pulls/104/comments/9000000001/replies",
                                        "--input", "-"])
            body = json.loads(kwargs["input"])["body"]
            self.assertNotIn("<!--", body)
            calls.append(body)
            page.append(dict(previous, id="PRRC_posted", databaseId=9000000003, body=body,
                             createdAt="2026-12-13T10:04:00Z"))
            raise TimeoutError("reply accepted but response lost")

        transport = patch("subprocess.run", side_effect=offline)
        transport.start()
        self.addCleanup(transport.stop)
        return root, page, calls

    def inline_request(self):
        actions = self.h.tick(self.pr.author, freed=True)
        requests = [a for a in actions if a["lane"] == "handoff"]
        self.assertEqual(len(requests), 1, actions)
        request = requests[0]
        self.addCleanup(self.discard, request)
        self.assertEqual(set(request["targets"]), {"PRRT_target"})
        self.assertEqual(request["slots"], {"rework": coordinator_tests.CORE["gemini"]})
        return request

    def test_canonical_inline_edit_acknowledgment_post_and_restart(self):
        root, page, calls = self.canonical_thread()
        root["lastEditedAt"] = None
        self.assertEqual(self.h.tick(self.pr.author, freed=True), [])
        root["lastEditedAt"] = "2026-12-13T11:03:00+01:00"
        request = self.inline_request()
        token = request["token"]
        for accepted in (True, False):
            c = self.fx.coordinator(self.pr.author)
            c.effects = host_tests.owner(self.h.root, self.fx.shared, self.h.gh, self.pr.author)
            self.assertIs(c.tick(acknowledge=token)["accepted"], accepted)
        self.assertEqual(self.h.tick(self.pr.author)[0]["lane"], "awaiting_completion")
        self.historical_reply(request, "Only local data is used.")
        self.assertIn(token, self.fx.shared.read("capacity")[1])
        self.assertEqual(self.h.tick(self.pr.author, freed=True), [])
        self.assertFalse(self.fx.shared.read("capacity")[1])
        self.assertEqual(len(calls), 1)
        bundle = self.h.gh.get_pr_bundle(104)
        self.assertEqual(bundle.review_threads[0].comments[0].database_id, 9000000001)
        self.assertIn("PRRT_target", gates.feedback(bundle, self.pr.author)[1])
        self.assertEqual(page[-1]["body"], calls[0])

    def test_canonical_inline_bad_metadata_cannot_launch_or_complete(self):
        root, page, calls = self.canonical_thread()
        for field, value in (("databaseId", True), ("lastEditedAt", "not a timestamp")):
            with self.subTest(field=field), patch.dict(root, {field: value}):
                with self.assertRaises(CanonicalReadError):
                    self.h.tick(self.pr.author, freed=True)
                self.assertFalse(self.fx.shared.read("capacity")[1])
        request = self.inline_request()
        self.h.tick(self.pr.author, acknowledge=request["token"])
        del page[0]["lastEditedAt"]
        with self.assertRaises(CanonicalReadError):
            self.h.complete(request, {"rework": dict(target="PRRT_target", answer="Local only.")})
        self.assertFalse(calls)
        self.assertIn(request["token"], self.fx.shared.read("capacity")[1])
        page[0]["lastEditedAt"] = None
        root["databaseId"] = "9000000099"
        with self.assertRaises(state.Conflict):
            self.h.tick(self.pr.author, completion=request["token"])
        self.assertFalse(calls)

    def test_edited_again_before_recovery_does_not_strand_successful_post(self):
        root, page, calls = self.canonical_thread()
        request = self.inline_request()
        self.h.tick(self.pr.author, acknowledge=request["token"])
        self.historical_reply(request, "Local only.")
        root.update(body="And on Linux?", lastEditedAt="2026-12-13T10:05:00Z")
        posted = page.pop()
        page[0]["body"] = posted["body"]
        page.append(dict(posted, id="PRRC_other", databaseId=9000000004, author={"login": "outside"}))
        self.h.tick(self.pr.author)
        self.assertIn(request["token"], self.fx.shared.read("capacity")[1])
        page.append(posted)
        second = self.inline_request()
        self.assertNotEqual(request["targets"], second["targets"])
        self.assertNotIn(request["token"], self.fx.shared.read("capacity")[1])
        self.assertEqual(len(calls), 1)
        self.assertEqual(self.inline_flags, [["suspicious_comment"]])

    def test_verified_exit_with_missing_checkout_releases_for_bounded_retry(self):
        request = self.request()
        self.h.tick(acknowledge=request["token"])
        self.discard(request)
        with self.assertRaises((RuntimeError, OSError)):
            self.h.complete(request, self.results(request))
        self.assertFalse(self.fx.shared.read("capacity")[1])
        self.assertEqual(self.h.tick(freed=True)[0]["blocked"], "failed")
        self.assertFalse(self.h.calls)

    def test_quota_before_post_reuses_receipt_instead_of_waiting_for_an_absent_effect(self):
        request = self.request()
        self.h.tick(acknowledge=request["token"])
        with patch.object(self.h.gh, "_consume_request", side_effect=TickBudgetExhaustedError("no POST budget")):
            self.h.complete(request, self.results(request))
        self.assertFalse(self.h.calls)
        self.assertIn(request["token"], self.fx.shared.read("capacity")[1])
        self.h.tick(completion=request["token"])
        self.assertEqual([call[2]["event"] for call in self.h.calls], ["APPROVE"])
        self.assertFalse(self.fx.shared.read("capacity")[1])

    def test_quota_before_merge_releases_only_the_unattempted_landing(self):
        request = self.request()
        self.h.complete(request, self.results(request))
        # Exercise the pinned fake rather than pretending the REST adapter can pin a base.
        self.fx.proof = self.adapter().proof
        with patch.object(self.fx, "merge_pr", side_effect=host.WriteNotSent("no PUT budget")) as send:
            result = self.fx.coordinator(self.pr.author).tick(freed=True)
            send.assert_called_once_with(104, sha=self.pr.head_sha)
            self.assertEqual(result["deferred"], "read_budget")
        self.assertEqual([call[0] for call in self.h.calls], ["POST"])
        self.assertIsNone(self.fx.shared.read("pr-104")[1]["merge_intent"])
        self.assertFalse(self.fx.shared.read("capacity")[1])
        self.fx.coordinator(self.pr.author).tick()
        self.assertEqual(self.fx.events, ["APPROVE", "merge"])
        self.assertFalse(self.fx.shared.read("capacity")[1])

    def test_failed_rework_preserves_clean_but_unpublished_commit(self):
        q = CommentRecord("IC_review", 2, "K0V4C", "Why?", "2026-12-13")
        self.h.gh.prs[104] = replace(self.pr, comments=(q,))
        request, = [a for a in self.h.tick(self.pr.author) if a["lane"] == "handoff"]
        self.addCleanup(self.discard, request)
        path = Path(request["path"])
        (path / "change.txt").write_text("prepared fix", encoding="utf-8")
        git(path, "add", "change.txt")
        git(path, "commit", "-m", "prepared fix")
        prepared = git(path, "rev-parse", "HEAD")
        with self.assertRaises(RuntimeError):
            self.h.complete(request, {}, failed=True)
        self.assertTrue(path.is_dir())
        self.assertEqual(git(path, "rev-parse", "HEAD"), prepared)
        self.assertFalse(self.h.calls)
        self.assertFalse(self.fx.shared.read("capacity")[1])

    def test_verified_bad_answer_is_a_failed_attempt_not_an_active_worker(self):
        q = CommentRecord("IC_review", 2, "K0V4C", "Why?", "2026-12-13")
        self.h.gh.prs[104] = replace(self.pr, comments=(q,))
        request, = [a for a in self.h.tick(self.pr.author) if a["lane"] == "handoff"]
        self.addCleanup(self.discard, request)
        with self.assertRaises((ValueError, RuntimeError)):
            self.h.complete(request, {"rework": dict(target=q.id, answer=None)})
        self.assertFalse(self.h.calls)
        self.assertFalse(self.fx.shared.read("capacity")[1])
        self.assertEqual(self.h.tick(self.pr.author, freed=True)[0]["blocked"], "failed")

    def test_failed_checks_and_skipped_diff_are_not_proof(self):
        for stage in ("checks", "test_diff"):
            with self.subTest(stage=stage):
                def fail(args, **kwargs):
                    if stage == "checks" and Path(args[0]).name in ("bash", "bash.exe"):
                        return subprocess.CompletedProcess(args, 1, "", "failed")
                    if stage == "test_diff" and Path(args[1]).name == "verify-test-diff":
                        return subprocess.CompletedProcess(args, 0, '{"verdict":"SKIP","results":[]}', "")
                    return self.h.offline(args, **kwargs)

                with patch("subprocess.run", side_effect=fail):
                    proof = self.adapter().proof(self.pr)
                self.assertIs(proof[stage], False)
                self.assertIs(proof["auto_merge_eligible"], False)
                self.assertIn(stage, proof["human_gates"])

    def test_human_hold_comment_has_owner_and_concrete_next_step(self):
        request = self.request()
        results = self.results(request)
        results["security"]["cost_risk"] = "spike-risk"
        self.h.complete(request, results)
        payload = self.h.calls[0][2]
        self.assertEqual(payload["event"], "COMMENT")
        self.assertIn(f"**Next:** @{self.pr.author} decide", payload["body"])
        self.assertIn("cost-spike", payload["body"])

    def test_lost_handoff_is_replayed_only_until_ack_and_failed_exit_is_bounded(self):
        request = self.request()
        lost, = self.h.tick()
        self.assertEqual(lost, request)
        token = request["token"]
        self.h.tick(acknowledge=token)
        reminder, = self.h.tick()
        self.assertEqual(reminder["lane"], "awaiting_completion")
        self.assertEqual(reminder["token"], token)
        with self.assertRaises(WriteBlockedError):
            self.h.complete(request, {}, exited=False)
        self.assertIn(token, self.fx.shared.read("capacity")[1])
        (Path(request["path"]) / "scratch.txt").write_text("worker scratch", encoding="utf-8")
        with self.assertRaises(RuntimeError):
            self.h.complete(request, {})
        self.assertFalse(self.fx.shared.read("capacity")[1])
        self.assertFalse(Path(request["path"]).exists())
        self.assertFalse(self.h.calls)
        self.assertEqual(self.h.tick(freed=True)[0]["blocked"], "failed")
        self.fx.time += timedelta(minutes=5)
        retry = self.request()
        with self.assertRaises(RuntimeError):
            self.h.complete(retry, {})
        self.fx.time += timedelta(minutes=5)
        self.assertEqual(self.h.tick()[0]["blocked"], "escalated")

    def test_ambiguous_review_recovery_preserves_other_cas_updates(self):
        request = self.request()
        self.fx.interrupt = True
        with self.assertRaises(TimeoutError):
            self.h.complete(request, self.results(request))
        rev, record = self.fx.shared.read("pr-104")
        self.fx.shared.cas("pr-104", rev, dict(record, deadline_at=record["deadline_at"] + 900))
        self.h.tick()
        data = self.fx.shared.read("pr-104")[1]
        self.assertEqual(data["deadline_at"], record["deadline_at"] + 900)
        self.assertEqual(data["council_evidence"]["approval_id"], self.h.gh.prs[104].reviews[0].id)
        self.assertFalse(self.fx.shared.read("capacity")[1])
        self.assertEqual(len(self.h.calls), 1)

    def test_abandonment_requires_private_owner_and_token_bound_receipt(self):
        adapter = self.adapter()
        adapter.writer_dir = self.h.root / "K0V4C/writer"
        self.fx.coordinator().tick(freed=True)
        token = "a"*32
        self.assertEqual(adapter.worker_status(token), "unknown")
        path = adapter.writer_dir / (token + ".abandoned.json")
        receipt = dict(actor="K0V4C", token=token, state="abandoned", exited=True, guard_acknowledged=False)
        for change in (dict(actor=self.pr.author), dict(token="b"*32), dict(exited=False), dict(guard_acknowledged=True)):
            path.write_text(json.dumps(dict(receipt, **change)), encoding="utf-8")
            ensure_private_file(path)
            with self.assertRaises(WriteBlockedError):
                adapter.worker_status(token)
        path.write_text(json.dumps(receipt), encoding="utf-8")
        self.assertEqual(adapter.worker_status(token), "abandoned")

    def test_bridge_is_required_and_all_three_pins_reach_claimed_landing(self):
        adapter = self.adapter()
        pr = self.pr
        job = "issue-16-" + "a"*32
        adapter.jobs[pr.head_ref] = job
        with patch.object(adapter, "run", wraps=adapter.run) as run:
            def unsupported(args, **kwargs):
                if args[-1] == "--help":
                    return "--pr-number"
                return host.OwnerHost.run(adapter, args, **kwargs)
            run.side_effect = unsupported
            self.assertFalse(adapter.proof(pr)["auto_merge_eligible"])
        calls = []

        def command(args, **kwargs):
            if args[0] == "git":
                return pr.head_sha
            if args[-1] == "--help":
                return "--reviewed BASE_REF BASE_SHA HEAD_SHA" if supported else "--pr-number"
            if args[4] == "status":
                return json.dumps(dict(pr_number=104, branch=pr.head_ref, stage="merging"))
            calls.append(args[4:])
            return "{}"

        with patch.object(adapter, "run", side_effect=command):
            supported = False
            with self.assertRaises(WriteBlockedError):
                adapter.merge_pr(104, pr.head_sha)
            self.assertFalse(calls)
            supported = True
            adapter.merge_pr(104, pr.head_sha)
        self.assertEqual(calls, [["merge-pr", job, "--pr-number", "104", "--reviewed", *gates.pin(pr)]])
