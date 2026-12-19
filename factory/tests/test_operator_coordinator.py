import io
import json
import os
import random
import sqlite3
import tempfile
import unittest
from contextlib import closing, redirect_stdout
from copy import deepcopy
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from factory.operator import cli, gates, slack
from factory.operator.config import OperatorConfig
from factory.operator.coordinator import OperatorCoordinator
from factory.operator.github_client import (CanonicalReadError, CommentRecord, CommitAuthorRecord,
                                            IssueRecord, ReviewRecord, ReviewThreadComment,
                                            ReviewThreadRecord, TickBudgetExhaustedError)
from factory.operator.state import Conflict
from factory.operator.host import WorkerFailed
from factory.operator.writer import CORE, TERRA, WriteBlockedError, detached
from factory.tests.test_operator_claims_and_gates import git
from factory.tests.test_operator_observer import _FakeReadClient, _make_pr


class Shared:
    def __init__(self):
        self.refs = {}
        self.version = 0

    def read(self, key):
        return deepcopy(self.refs.get(key, (None, None)))

    def cas(self, key, oid, data):
        if self.read(key)[0] != oid:
            raise Conflict(key)
        self.version += 1
        if data is None:
            self.refs.pop(key)
        else:
            self.refs[key] = self.version, deepcopy(data)
        return self.version


class OfflineForeman(OperatorCoordinator):
    """Drive a single delivery through separate custody and completion commands."""

    def tick(self, **options):
        result = super().tick(**options)
        if not isinstance(self.effects, CoordinatorTests) or options.get("completion"):
            return result
        for request in result.get("planned_actions", []):
            if request["lane"] != "handoff":
                continue
            token = request["token"]
            self.effects.assertEqual(self.journal.get("intent:" + token)["stage"], "waiting")
            self.effects.assertTrue(super().tick(acknowledge=token)["accepted"])
            # Follow-up discovery is a separate input in these single-pass tests.
            with patch.object(self.reads, "list_open_prs", return_value=[]), \
                    patch.object(self.reads, "list_open_issues", return_value=[]):
                try:
                    super().tick(completion=token)
                except TimeoutError:
                    super().tick(completion=token)
                except (WorkerFailed, Conflict, KeyError, ValueError):
                    self.effects.assertNotIn(token, self.shared.read("capacity")[1])
        return result


class CoordinatorTests(unittest.TestCase):
    owner_only = True
    supports_unclaimed_landing = True  # Atomic simulated landing, never the REST adapter.

    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir=Path.home() if os.name == "nt" else None)
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        git(self.root, "init")
        git(self.root, "config", "user.name", "Fixture")
        git(self.root, "config", "user.email", "fixture@localhost")
        git(self.root, "commit", "--allow-empty", "-m", "base")
        base = git(self.root, "rev-parse", "HEAD")
        source = self.root / "factory/operator/coordinator.py"
        source.parent.mkdir(parents=True)
        (self.root / "factory/config.local.json").write_text('{"operator":{"enabled":true,"monitor_cutover":true}}')
        source.write_text("enabled = False\n", encoding="utf-8")
        git(self.root, "add", "factory/operator/coordinator.py")
        git(self.root, "commit", "-m", "head")
        head = git(self.root, "rev-parse", "HEAD")
        pr = _make_pr(head_ref="feature/export")
        self.pr = replace(pr, head_sha=head, base_sha=base, linked_issue_numbers=(),
                          changed_files=("factory/operator/coordinator.py",),
                          commits=(replace(pr.commits[0], sha=head),),
                          checks=(replace(pr.checks[0], head_sha=head),))
        self.gh = _FakeReadClient(auth_login="K0V4C", prs={104: self.pr})
        self.shared, self.claims = Shared(), {}
        self.time = datetime(2026, 12, 14, tzinfo=timezone.utc)
        self.calls, self.events, self.flags = [], [], []
        self.checkouts = {}
        self.db = self.root / "usage.sqlite3"
        with closing(sqlite3.connect(self.db)) as db:
            db.execute("CREATE TABLE sessions(id)")
            db.execute("CREATE TABLE assistant_usage_events(id)")
        self.raw = dict(usage=dict(session_db_path=str(self.db)), budgets=dict(daily_usd=5),
                        review_panel={key: dict(model=model) for key, model in CORE.items()},
                        surface_reviewers={"security": {"security": TERRA}})
        self.summary = dict(budgets={"daily_usd": 5}, alerts=[], by_day=[])
        self.worker_timeout = False
        self.ask = False
        self.interrupt = False

    def coordinator(self, actor="K0V4C", mode="live"):
        self.gh.auth_login = actor
        peer = "TeodorDjelic" if actor == "K0V4C" else "K0V4C"
        cfg = OperatorConfig(repo_root=self.root, state_dir=self.root / actor, mode=mode,
                             enabled=mode == "live", operator=actor, peer=peer)
        return OfflineForeman(cfg, self.gh, lambda: self.claims, shared=self.shared,
                              effects=self, clock=lambda: self.time, raw=self.raw,
                              summary=lambda: self.summary, rng=random.Random(1))

    def prepare(self, token, pr, route):
        if route is not None:
            return dict(path=str(route), temporary=False)
        checkout = detached(self.root, pr)
        path = checkout.__enter__()
        self.checkouts[token] = checkout
        self.addCleanup(self.close_checkout, token)
        return dict(path=str(path), temporary=True)

    def close_checkout(self, token):
        checkout = self.checkouts.pop(token, None)
        if checkout:
            checkout.__exit__(None, None, None)

    def cleanup(self, request, **kwargs):
        self.close_checkout(request["token"])

    def completion(self, request):
        try:
            results = {slot: self.worker(request["token"], slot, model, request["skills"].get(slot),
                                      path=Path(request["path"]), pin=request["pin"], targets=request["targets"])
                    for slot, model in request["slots"].items()}
            return results, {}
        except TimeoutError as exc:
            raise WorkerFailed("verified failed exit") from exc

    def proof(self, pr):
        return dict(pin=gates.pin(pr), risk_classify=True, checks=True, test_diff=True,
                    auto_merge_eligible=True, human_gates=[], surfaces=[])

    def verify_claim(self, issue, sha, branch):
        return "TeodorDjelic"

    def worker(self, token, slot, model, skill, **kwargs):
        self.calls.append((slot, model, skill))
        if slot == "questions":
            return True
        if slot == "rework":
            return dict(target=next(iter(kwargs["targets"])), answer="It stays on this computer.")
        path = kwargs["path"]
        self.last_path = path
        self.assertEqual(git(path, "rev-parse", "HEAD"), kwargs["pin"][2])
        self.assertEqual(git(path, "rev-parse", "--abbrev-ref", "HEAD"), "HEAD")
        git(path, "cat-file", "-e", kwargs["pin"][1])
        if self.worker_timeout:
            raise TimeoutError()
        return dict(slot=slot, model=model, pin=kwargs["pin"], verdict="PASS", cost_risk="none",
                    question="Where is it stored?" if self.ask and slot == "sol" else None)

    def submit_pr_review(self, number, event, body, sha):
        self.events.append(event)
        pr = self.gh.prs[number]
        state = {"APPROVE": "APPROVED", "COMMENT": "COMMENTED", "REQUEST_CHANGES": "CHANGES_REQUESTED"}[event]
        row = ReviewRecord(f"PRR_000{len(self.events)}", self.gh.auth_login, state,
                           body, sha, self.time.isoformat())
        self.gh.prs[number] = replace(pr, reviews=pr.reviews + (row,), review_decision=state)
        if self.interrupt:
            raise TimeoutError()

    def existing_writer(self, pr, claim):
        return self.root

    def queued_answer(self, target, n=104):
        board = slack.Board(self.root, self.pr.author)
        answer, = board.db.get(str(n))["out"].values()
        self.assertEqual(answer["target"], gates.digest(target))
        self.assertEqual(answer["kind"], "answer")
        self.assertEqual(answer["sha"], self.pr.head_sha)
        return answer

    def interrupt_answer(self):
        queue = slack.Board.queue

        def lost(board, msg):
            queue(board, msg)
            raise TimeoutError("queued before acknowledgment")

        return patch.object(slack.Board, "queue", lost)

    def merge_pr(self, n, sha):
        marker = self.shared.read(f"pr-{n}")[1]["merge_intent"]
        self.assertEqual(marker["pin"], gates.pin(self.gh.prs[n]))
        self.assertEqual(sha, self.pr.head_sha)
        self.events.append("merge")
        self.gh.prs[n] = replace(self.gh.prs[n], merged=True, merge_commit_sha="a"*40, state="MERGED")
        if self.interrupt:
            raise TimeoutError()

    def verify_merge(self, pr, actor):
        return actor == pr.author

    def flag(self, key, labels):
        self.flags.append((key, labels))

    def scan(self, guard, intake):
        guard()
        guard(authorize=True)
        self.assertIsNone(self.shared.read("issue-16")[1])
        if self.gh.issues[16].author != self.pr.author:
            return
        self.claims[16] = "c"*40
        intake(dict(event="intake", issue=16, job_id="issue-16-"+"d"*32, run="e"*32, claim_sha="c"*40))

    def admitted(self, event):
        return self.claims[event["issue"]] == event["claim_sha"] and self.gh.auth_login == self.pr.author

    def build_finished(self, event):
        return any(event["issue"] in pr.linked_issue_numbers and pr.review_decision == "APPROVED"
                   for pr in self.gh.prs.values())

    def pause_proof(self, token, event):
        return None

    def unlaunched(self, token, lane, target):
        return False

    def release_claim(self, issue, sha, number, reviewed):
        self.assertEqual(number, self.pr.number)
        self.assertEqual(reviewed, gates.pin(self.pr))
        self.assertEqual(self.claims.pop(issue), sha)
        return True

    def test_from_admission_to_claim_bound_review_and_confirmed_disposition(self):
        self.gh.prs.clear()
        issue = IssueRecord(16, "Report", self.pr.author, "OPEN", (), self.time.isoformat())
        self.gh.issues = {16: issue, 17: replace(issue, number=17, author="outside"),
                          18: replace(issue, number=18, labels=("factory:parked",))}
        self.owner_only = False
        self.coordinator(self.pr.author).tick()
        self.assertNotIn("issue-16", self.shared.refs)
        self.owner_only = True
        result = self.coordinator(self.pr.author).tick(freed=True)
        intake, = [a for a in result["planned_actions"] if a["lane"] == "intake"]
        self.assertTrue(self.coordinator(self.pr.author).tick(acknowledge=intake["token"])["accepted"])
        self.assertEqual(intake["issue"], 16)
        for stage in ("spec", "build"):
            self.assertEqual(intake[stage], dict(model=CORE["gemini"], skill="/ponytail"))
        self.assertFalse(self.calls)
        self.assertEqual(list(self.claims), [16])
        admitted = self.shared.read("issue-16")[1]["clock"]
        self.time += timedelta(minutes=35)
        self.gh.prs[104] = replace(self.pr, head_ref="factory/" + intake["job_id"],
                                   linked_issue_numbers=(16,), linked_issue_authors={16: issue.author},
                                   body=self.pr.body + f"\n<!-- erwin-claim:{self.claims[16]} -->")
        self.coordinator().tick()
        data = self.shared.read("pr-104")[1]
        self.assertEqual(data["deadline_at"], admitted["admitted_at"] + 150*60)
        self.assertEqual(data["council_evidence"]["verdict"], "PASS")
        self.interrupt = True
        self.coordinator(self.pr.author).tick(freed=True)
        self.assertEqual(self.events, ["APPROVE", "merge"])
        self.assertIn(16, self.claims)
        slots = self.shared.read("capacity")[1]
        self.assertEqual(len(slots), 1)
        self.gh.issues[16] = replace(issue, state="CLOSED")
        self.coordinator(self.pr.author).tick(completion=next(iter(slots)))
        self.assertEqual(self.shared.read("capacity")[1], {})
        self.assertEqual(self.claims, {})
        self.assertEqual(self.events.count("merge"), 1)

    def test_outsider_injected_before_admission(self):
        self.gh.prs.clear()
        issue = IssueRecord(16, "Report", self.pr.author, "OPEN", (), self.time.isoformat())
        self.gh.issues[16] = issue

        scan = self.scan

        def swap(guard, intake):
            self.gh.issues[16] = replace(issue, author="outsider")
            scan(guard, intake)

        with patch.object(self, "scan", side_effect=swap):
            self.coordinator().tick()
        self.assertFalse(self.claims)
        self.assertNotIn("issue-16", self.shared.refs)

    def test_one_guard_per_pass_and_no_spec_before_verified_claim(self):
        self.gh.prs.clear()
        self.gh.issues = {n: IssueRecord(n, "Report", self.pr.author, "OPEN", (), self.time.isoformat())
                          for n in (16, 17)}

        def attempt(guard, intake):
            with self.assertRaises(WriteBlockedError):
                intake({})
            guard()
            with self.assertRaises(WriteBlockedError):
                guard()
            guard(authorize=True)
            event = dict(issue=17, claim_sha="c"*40, job_id="issue-17-"+"d"*32, run="e"*32)
            intake(event)
            with self.assertRaises(WriteBlockedError):
                intake(event)

        with patch.object(self, "scan", side_effect=attempt) as scan:
            result = self.coordinator(self.pr.author).tick()
        self.assertEqual(scan.call_count, 1)
        self.assertNotIn("intake", [a["lane"] for a in result["planned_actions"]])
        self.assertFalse(self.calls)
        self.assertEqual(len(self.shared.read("capacity")[1]), 1)

    def test_targeted_burst_is_debounced_and_outside_comment_not_a_veto(self):
        outsider = CommentRecord("IC_1111", 11, "outside", "Please stop?", "2026-12-13")
        self.gh.prs[104] = replace(self.pr, comments=(outsider,))
        self.gh.prs[105] = replace(self.pr, number=105, author="outside")

        def wake(seq):
            return dict(latest_seq=seq, cursor_gap=False, wake=dict(
                target_kind="pr", target_number=104, head_sha=self.pr.head_sha,
                dedup_key="K0V4C/Erwin:pr:104", revision=seq, seq=seq))

        self.coordinator().tick(wake_response=wake(1))
        self.assertEqual(self.flags, [("pr-104", ["suspicious_comment"])])
        self.assertEqual(self.events, ["APPROVE"])
        for seq in range(2, 7):
            result = self.coordinator().tick(wake_response=wake(seq))
            self.assertEqual(result["api_requests_used"], 0)
            self.assertFalse(result["live_queue_acked"])
        self.time += timedelta(seconds=16)
        self.coordinator().tick(wake_response=wake(6))
        self.assertEqual(len(self.flags), 1)
        self.assertEqual(len(self.calls), 5)

    def test_targeted_issue_does_not_start_a_different_queue_job(self):
        self.gh.issues = {n: IssueRecord(n, "Report", self.pr.author, "OPEN", (), self.time.isoformat())
                          for n in (16, 17)}
        wake = dict(latest_seq=1, cursor_gap=False, wake=dict(
            target_kind="issue", target_number=17, head_sha=None,
            dedup_key="K0V4C/Erwin:issue:17", revision=1, seq=1))
        with patch.object(self, "scan", side_effect=AssertionError):
            self.coordinator(self.pr.author).tick(wake_response=wake)
        self.assertFalse(self.claims)

    def test_shadow_plans_the_writer_during_pending_ci_without_touching_writer_progress(self):
        q = CommentRecord("IC_1111", 11, "K0V4C", "Where is the data?", "2026-12-13")
        self.gh.prs[104] = replace(self.pr, checks=(), comments=(q,))
        result = self.coordinator(self.pr.author, "shadow").tick()
        action, = result["planned_actions"]
        self.assertEqual((action["actor"], action["lane"]), (self.pr.author, "fix"))
        self.assertFalse(self.shared.refs)
        self.assertFalse(self.calls)
        self.coordinator(self.pr.author).tick()
        self.queued_answer(q.id)
        self.assertFalse(self.events)

    def test_advance_and_reconcile_exact_push(self):
        question = CommentRecord("IC_1111", 11, "K0V4C", "Blocking: fix this", "2026-12-13")
        self.gh.prs[104] = replace(self.pr, comments=(question,))
        intended = "a"*40

        def push(route, branch, sha, expected):
            self.assertEqual(branch, self.pr.head_ref)
            self.assertEqual(sha, intended)
            self.assertEqual(expected, self.pr.head_sha)
            self.events.append("push")
            self.gh.prs[104] = replace(self.pr, head_sha="d"*40)
            raise TimeoutError()

        self.push = push
        self.verify_fix = lambda *_: True
        self.verify_push = lambda *_: True
        with patch.object(self, "worker", return_value={"sha": intended}):
            self.coordinator(self.pr.author).tick()
        slots = self.shared.read("capacity")[1]
        self.assertEqual(len(slots), 1)
        self.gh.prs[104] = replace(self.pr, base_sha="e"*40, head_sha=intended, commits=self.pr.commits + (
            CommitAuthorRecord(intended, self.pr.author, self.pr.author),))
        self.coordinator(self.pr.author).tick(completion=next(iter(slots)))
        self.assertEqual(self.shared.read("capacity")[1], {})
        self.assertEqual(self.events, ["push"])

    def test_review_recovery_requires_exact_event_and_actor(self):
        def interrupted(number, event, body, sha):
            self.events.append(event)
            row = ReviewRecord("PRR_xxxx", "K0V4C", "COMMENTED", body, sha, self.time.isoformat())
            self.gh.prs[number] = replace(self.pr, reviews=(row,))
            raise TimeoutError()

        with patch.object(self, "submit_pr_review", side_effect=interrupted):
            self.coordinator().tick()
        row = self.gh.prs[104].reviews[0]
        token = next(iter(self.shared.read("capacity")[1]))
        self.assertIsNone(self.shared.read("pr-104")[1]["council_evidence"])
        self.gh.prs[104] = replace(self.pr, reviews=(replace(row, state="APPROVED", author=self.pr.author),))
        self.coordinator().tick(completion=token)
        self.assertIn(token, self.shared.read("capacity")[1])
        self.gh.prs[104] = replace(self.pr, reviews=(replace(row, state="APPROVED"),))
        self.coordinator().tick(completion=token)
        self.assertEqual(self.shared.read("capacity")[1], {})
        self.assertEqual(self.events, ["APPROVE"])

    def test_stale_review_cannot_land_and_deadline_survives_extension(self):
        self.coordinator().tick()
        original = self.shared.read("pr-104")[1]
        new = "b"*40
        self.gh.prs[104] = replace(self.gh.prs[104], head_sha=new, checks=(),
                                   commits=self.pr.commits + (CommitAuthorRecord(new, self.pr.author, self.pr.author),))
        self.coordinator(self.pr.author).tick()
        self.assertNotIn("merge", self.events)
        with self.assertRaises(WriteBlockedError):
            self.coordinator(self.pr.author).tick(extension=104)
        self.coordinator().tick(extension=104)
        self.coordinator().tick(extension=104)
        current = self.shared.read("pr-104")[1]
        self.assertEqual(current["deadline_at"], original["deadline_at"] + 900)
        self.assertIn(("pr-104", ["factory:needs-human"]), self.flags)

    def test_partial_budget_and_stop_do_not_consume_remaining_work(self):
        self.gh.prs[105] = replace(self.pr, number=105, head_ref="another")
        old_read = self.gh.get_pr_bundle
        calls = []

        def limited(n):
            calls.append(n)
            if len(calls) == 4:
                raise TickBudgetExhaustedError("fixture limit")
            return old_read(n)

        with patch.object(self.gh, "get_pr_bundle", side_effect=limited):
            coordinator = self.coordinator()
            result = coordinator.tick()
        self.assertEqual(result["deferred"], "read_budget")
        self.assertFalse(self.events)
        coordinator.store.write_stop_sentinel()
        self.assertTrue(self.coordinator().tick()["stopped"])
        self.assertFalse(self.events)
        self.coordinator().tick()
        self.assertEqual(self.events, ["APPROVE"])
        self.assertIn("pr-105", self.shared.refs)

    def test_final_drift_and_failed_claims_block_effects(self):
        coordinator = self.coordinator()
        coordinator.claims = lambda: (_ for _ in ()).throw(CanonicalReadError("claims failed"))
        with self.assertRaises(CanonicalReadError):
            coordinator.tick()
        self.assertFalse(self.calls)
        self.time += timedelta(seconds=300)
        before = self.worker

        def drift(*args, **kwargs):
            result = before(*args, **kwargs)
            self.gh.prs[104] = replace(self.pr, base_sha="f"*40)
            return result

        with patch.object(self, "worker", side_effect=drift):
            self.coordinator().tick()
        self.assertFalse(self.events)
        self.assertFalse(self.last_path.exists())

    def test_disabled_all_commands_and_shadow_isolation(self):
        with patch("subprocess.run", side_effect=AssertionError), patch("socket.socket", side_effect=AssertionError), \
                patch("sqlite3.connect", side_effect=AssertionError), patch("sys.stdin", None):
            for command in ("tick", "observe", "complete-handoff", "stop", "serve-receiver", "status"):
                out = io.StringIO()
                with redirect_stdout(out):
                    self.assertEqual(cli.main([command]), 0)
                self.assertEqual(json.loads(out.getvalue())["mode"], "disabled")
        shadow = self.coordinator(mode="shadow")
        with self.assertRaises(WriteBlockedError):
            shadow.effects.merge_pr(104)
        self.assertEqual(shadow.tick()["planned_actions"][0]["lane"], "review")
        self.assertFalse(self.shared.refs)
        self.assertFalse(self.calls)
        self.assertFalse((self.root / "K0V4C/writer").exists())
        self.assertFalse(shadow.tick()["sweep_ran"])
        self.time += timedelta(seconds=300)
        self.assertTrue(shadow.tick()["sweep_ran"])

    def test_retry_due_and_two_total_attempts_across_restart(self):
        self.worker_timeout = True
        self.coordinator().tick()
        self.assertFalse(self.last_path.exists())
        self.assertEqual(len(self.calls), 1)
        self.time += timedelta(seconds=50)
        self.coordinator().tick(freed=True)
        self.assertEqual(len(self.calls), 1)
        self.time += timedelta(seconds=2)
        self.coordinator().tick(freed=True)
        self.time += timedelta(seconds=300)
        result = self.coordinator().tick()
        self.assertEqual(len(self.calls), 2)
        self.assertEqual(result["planned_actions"][0]["blocked"], "escalated")
        self.assertEqual(self.shared.read("capacity")[1], {})

    def test_budget_fails_closed_once_daily(self):
        self.summary["by_day"] = [{"date": "2026-12-14", "estimated_usd": 5}]
        result = self.coordinator().tick()
        self.assertIn("budget_alert", [a["lane"] for a in result["planned_actions"]])
        self.summary = {}
        result = self.coordinator().tick(freed=True)
        self.assertNotIn("budget_alert", [a["lane"] for a in result["planned_actions"]])
        self.time += timedelta(days=1)
        self.gh.prs[105] = replace(self.pr, number=105)
        with closing(sqlite3.connect(self.db)) as db:
            db.execute("DROP TABLE sessions")
        self.summary = dict(budgets={"daily_usd": 5}, alerts=[], by_day=[])
        result = self.coordinator().tick(freed=True)
        self.assertIn("budget_alert", [a["lane"] for a in result["planned_actions"]])
        self.assertFalse(self.calls)

    def test_same_diff_question_evaluation_and_serialized_landing(self):
        self.ask = self.interrupt = True
        self.coordinator().tick()
        self.assertEqual(self.events, ["COMMENT"])
        self.assertEqual([c[0] for c in self.calls], [*CORE, "security"])
        self.assertEqual(self.calls[0][2], "/ponytail-review")
        self.assertFalse(self.last_path.exists())
        self.time += timedelta(seconds=10)
        self.coordinator("TeodorDjelic").tick()
        self.assertEqual(self.calls[-1][2], "/ponytail")
        self.assertEqual(self.events, ["COMMENT"])
        answer = self.queued_answer("PRR_0001")
        self.coordinator("TeodorDjelic").tick(freed=True)
        self.assertNotIn("merge", self.events)
        self.time += timedelta(seconds=10)
        slack.Board(self.root, "K0V4C").db.put("104", {"in": {gates.digest(answer): answer}})
        self.coordinator().tick(freed=True)
        self.assertEqual(self.events, ["COMMENT", "APPROVE"])
        self.assertEqual(self.calls[-1][0], "questions")
        self.assertEqual(len(self.calls), 7)
        self.time += timedelta(seconds=10)
        pr = self.gh.prs[104]
        correction = CommentRecord("IC_correction", 55, pr.author,
                                   "Correction: it syncs.\n\n<!-- erwin: Re: PRR_0001 -->", self.time.isoformat())
        self.gh.prs[104] = replace(pr, comments=pr.comments + (correction,))
        self.coordinator(pr.author).tick(freed=True)
        self.assertNotIn("merge", self.events)
        self.time += timedelta(seconds=10)
        self.coordinator().tick(freed=True)
        self.assertEqual([c[0] for c in self.calls[6:]], ["questions", "questions"])
        self.assertEqual(self.events[-1], "APPROVE")
        self.coordinator("TeodorDjelic").tick(freed=True)
        self.assertEqual(self.events[-1], "merge")
        self.assertIsNone(self.shared.read("pr-104")[1])
        self.assertEqual(self.shared.read("capacity")[1], {})

    def test_oldest_green_and_pending_feedback(self):
        older = replace(self.pr.checks[0], completed_at="2026-12-10T12:00:00Z")
        self.gh.prs[105] = replace(self.pr, number=105, head_ref="other", checks=(older,))
        self.coordinator().tick()
        self.assertTrue(self.gh.prs[105].reviews)
        self.assertFalse(self.gh.prs[104].reviews)
        q = CommentRecord("IC_1234", 12, "K0V4C", "Required question: why?", "2026-12-12")
        self.gh.prs[105] = replace(self.gh.prs[105], comments=(q,), checks=())
        self.coordinator("TeodorDjelic").tick()
        self.queued_answer(q.id, 105)
        self.assertEqual(self.events, ["APPROVE"])

    def test_same_thread_root_and_no_duplicate_after_restart(self):
        root = ReviewThreadComment("PRRC_root", 901, "K0V4C", "Why?", "2026-12-13")
        thread = ReviewThreadRecord("PRRT_test", False, False, "example.py", 5, (root,))
        self.gh.prs[104] = replace(self.pr, review_threads=(thread,))

        self.coordinator(self.pr.author).tick()
        self.coordinator(self.pr.author).tick(freed=True)
        self.assertFalse(self.events)
        answer = self.queued_answer(thread.id)
        self.assertEqual(answer["version"], gates.feedback(self.gh.prs[104], self.pr.author)[0][thread.id])
        self.assertEqual(gates.blocking_threads(self.gh.prs[104], self.pr.author)[thread.id], 901)
        self.assertEqual(len(self.calls), 1)
        self.assertFalse(self.shared.read("capacity")[1])

    def test_no_approval_with_missing_terra_or_malformed_worker_and_cleanup(self):
        terra = self.raw["review_panel"].pop("terra")
        self.raw["review_panel"]["substitute"] = {"model": "unapproved"}
        self.coordinator().tick()
        self.assertFalse(self.calls)
        self.raw["review_panel"]["terra"] = terra
        run = self.worker

        def malformed(*args, **kwargs):
            result = run(*args, **kwargs)
            result.pop("cost_risk")
            return result

        with patch.object(self, "worker", side_effect=malformed):
            self.coordinator().tick(freed=True)
        self.assertFalse(self.last_path.exists())
        self.assertFalse(self.events)
        self.assertIsNone(self.shared.read("pr-104")[1]["council_evidence"])

    def test_spike_and_concrete_edit_events(self):
        run = self.worker

        def spike(*args, **kwargs):
            result = run(*args, **kwargs)
            if result["slot"] == "security":
                result["cost_risk"] = "spike-risk"
            return result

        with patch.object(self, "worker", side_effect=spike):
            self.coordinator().tick()
        self.assertEqual(self.events, ["COMMENT"])
        self.gh.prs[105] = replace(self.pr, number=105, head_ref="second")

        def edit(*args, **kwargs):
            result = run(*args, **kwargs)
            if result["slot"] == "terra":
                result.update(verdict="FAIL", edits=[dict(location="file.py:2", impact="Lost data", fix="Save first")])
            return result

        with patch.object(self, "worker", side_effect=edit):
            self.coordinator().tick(freed=True)
        self.assertEqual(self.events, ["COMMENT", "REQUEST_CHANGES"])
        self.assertIn("file.py:2: Lost data", self.gh.prs[105].reviews[0].body)

    def test_drift_at_final_merge_read_releases_only_unattempted_lock(self):
        self.coordinator().tick()
        approved = self.gh.prs[104]
        read = self.gh.get_pr_bundle
        for key, value in dict(mergeable="UNKNOWN", is_draft=True, base_ref="feature", reviews=(),
                               checks=(), head_repository_owner=None, body="", base_sha="f"*40,
                               head_sha="f"*40, merge_state_status="DIRTY").items():
            def drift(n):
                if self.shared.read("pr-104")[1]["merge_intent"]:
                    self.events.append("final")
                    return replace(approved, **{key: value})
                return read(n)

            with self.subTest(key=key), patch.object(self.gh, "get_pr_bundle", side_effect=drift):
                self.coordinator(self.pr.author).tick(freed=True)
                self.assertEqual(self.events.pop(), "final")
                self.assertIsNone(self.shared.read("pr-104")[1]["merge_intent"])
                self.assertFalse(self.shared.read("capacity")[1])
        self.assertEqual(self.events, ["APPROVE"])

    def test_missing_shared_authority_and_active_worker_recovery(self):
        c = self.coordinator()
        c.shared = None
        with self.assertRaises(WriteBlockedError):
            c.tick()
        c = self.coordinator()
        run = c.finish

        def crash(intent, status):
            if status == "failed":
                raise InterruptedError("process stopped before reservation cleanup")
            run(intent, status)

        self.gh.prs.clear()
        self.gh.issues[16] = IssueRecord(16, "Guard", self.pr.author, "OPEN", (), self.time.isoformat())
        def interrupted_guard(guard, intake):
            guard()
            self.calls.append("guard")
            raise TimeoutError()
        self.scan = interrupted_guard
        with patch.object(c, "finish", side_effect=crash), self.assertRaises(InterruptedError):
            c.tick()
        token = next(iter(self.shared.read("capacity")[1]))
        self.worker_status = lambda _: "active"
        self.coordinator().tick(completion=token)
        self.assertIn(token, self.shared.read("capacity")[1])
        self.worker_status = lambda _: "abandoned"
        self.coordinator().tick(completion=token)
        self.assertFalse(self.shared.read("capacity")[1])
        self.assertEqual(len(self.calls), 1)

    def test_expiry_and_external_holds(self):
        self.gh.prs[104] = replace(self.pr, checks=())
        self.gh.prs[105] = replace(self.pr, number=105, author="other")
        self.coordinator().tick()
        self.time += timedelta(hours=1)
        self.coordinator().tick()
        self.assertEqual(self.flags, [("pr-105", ["suspicious", "factory:needs-human"]),
                                      ("pr-104", ["status:blocked"])])
        self.assertEqual(self.shared.read("pr-104")[1]["stall"]["responsible_party"], self.pr.author)
        self.assertFalse(self.calls)
