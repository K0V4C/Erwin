"""Run the installed slash-command contract through the real CLI with offline transports."""

import io
import json
import os
import re
import sqlite3
import subprocess
import sys
import time
import unittest
from pathlib import Path
from contextlib import ExitStack, redirect_stdout
from unittest.mock import patch

from factory.operator import cli, host
from factory.tests import test_operator_host as fixtures
from factory.tests import test_pr_monitor_skill as legacy
from factory.tests.test_pr_monitor_skill import SKILL_PATH, extract_snapshot_script


def deadline(ticket):
    return dict(job_id=ticket["job_id"], issue=ticket["issue"], run=ticket["run"],
                claim_sha=ticket["claim_sha"], pr_number=ticket.get("number"), deadline_at=ticket["deadline_at"])


class OperatorInvocationTests(unittest.TestCase):
    def setUp(self):
        skill = SKILL_PATH.read_text(encoding="utf-8")
        self.code = {"__name__": "monitor"}
        exec(extract_snapshot_script(skill), self.code)
        exec(re.search(r"```python\n(# pr-monitor-pass:.*?)```", skill, re.S)[1], self.code)
        self.h = fixtures.HostTests()
        self.h.setUp()
        self.addCleanup(self.h.doCleanups)
        self.repo = self.h.root
        factory = self.repo / "factory"
        raw = dict(self.h.fx.raw, escalation={"owners": ["K0V4C", "TeodorDjelic"]})
        (factory / "config.json").write_text(json.dumps(raw))
        self.local = factory / "config.local.json"
        self.local.write_text('{"operator":{"enabled":true,"monitor_cutover":true}}')
        self.state = factory / "jobs/pr-monitor/state.json"
        stack = ExitStack()
        self.addCleanup(stack.close)
        stack.enter_context(patch.object(host, "__file__", str(factory / "operator/host.py")))
        stack.enter_context(patch.dict(os.environ, GH_HOST="github.com"))
        stack.enter_context(patch.object(cli, "SubprocessGitHubReadClient", return_value=self.h.gh))
        stack.enter_context(patch("factory.operator.state.GitRefSharedStateStore", return_value=self.h.fx.shared))
        stack.enter_context(patch("factory.operator.github_client.read_remote_claims", return_value={}))
        stack.enter_context(patch.object(host.OwnerHost, "scan", side_effect=AssertionError("unexpected scan")))
        stack.enter_context(patch("subprocess.run", side_effect=self.offline))
        self.code["pickup"] = self.code["compute_snapshot"] = self.fail
        self.ready = dict(rollout=True, cost=True, disposable=True, shadow=True, exclusive=True)
        self.calls = []
        self.login = "K0V4C"

    def offline(self, cmd, **kwargs):
        if cmd[:3] != [sys.executable, "-m", "factory.operator"]:
            return self.h.offline(cmd, **kwargs)
        self.assertEqual(kwargs["cwd"], self.repo)
        self.assertEqual(cmd[-6:], ["--repo", str(self.repo), "--operator", self.login, "--mode", "live"])
        self.calls.append(cmd[3])
        out = io.StringIO()
        with redirect_stdout(out):
            code = cli.main(cmd[3:])
        self.assertEqual(code, 0, out.getvalue())
        return subprocess.CompletedProcess(cmd, code, out.getvalue())

    def foreman(self, stage, item=None):
        if stage == "identity":
            return self.login
        if stage == "operator_ready":
            return self.ready
        self.calls.append(stage)
        custody = json.loads(self.state.read_text())["operator_custody"][item["token"]]
        self.assertEqual(custody["actor"], self.login)
        if stage == "operator_launch":
            self.assertEqual(item["skills"], {"gemini": "/ponytail-review"})
            self.assertEqual(set(item["slots"]), {"gemini", "terra", "sol", "haiku", "security"})
            return {slot: "worker-" + slot for slot in item["slots"]}
        self.assertEqual(stage, "operator_wait")
        self.assertEqual(item["agent_ids"], custody["agent_ids"])
        return dict(exited=True, results={
            slot: dict(slot=slot, model=model, pin=item["pin"], verdict="PASS", cost_risk="low")
            for slot, model in item["slots"].items()
        })

    def invoke(self, mode="operator once"):
        return self.code["monitor_pass"](self.repo, mode, self.foreman)

    def test_installed_mode_executes_tick_custody_workers_and_completion_once(self):
        self.invoke()
        self.assertEqual(self.calls, ["tick", "ack-handoff", "operator_launch", "operator_wait", "complete-handoff"])
        self.assertEqual(self.h.fx.events, ["APPROVE"])
        self.assertFalse(self.h.fx.shared.read("capacity")[1])
        self.invoke()
        self.assertEqual(self.calls.count("operator_launch"), 1)
        self.assertEqual(self.h.fx.events, ["APPROVE"])

    def test_launch_independent_fix_and_review_before_first_wait(self):
        from dataclasses import replace
        from factory.operator.github_client import CommentRecord
        pr = self.h.gh.prs[104]
        self.h.gh.prs[105] = replace(pr, number=105, author=self.login, head_ref="feature/mine",
                                    comments=(CommentRecord("IC_peer", 1, pr.author, "Why?", "2026-12-11"),))
        order = []
        def foreman(stage, item=None):
            if stage not in ("operator_launch", "operator_wait"):
                return self.foreman(stage, item)
            order.append((stage, item["number"]))
            if stage == "operator_launch":
                self.addCleanup(self.h.original, ["git", "-C", str(self.repo), "worktree", "remove",
                                                 item["path"]], capture_output=True)
                return {slot: item["token"] + slot for slot in item["slots"]}
            records = json.loads(self.state.read_text())["operator_custody"]
            self.assertEqual(len([r for r in records.values() if r["agent_ids"]]), 2)
            if item["number"] == 105:
                return dict(exited=True, results={"rework": dict(target="IC_peer", answer="Local only.")})
            return self.foreman(stage, item)

        from factory.operator import slack
        self.code["monitor_pass"](self.repo, "operator once", foreman)
        answer, = slack.Board(self.repo, self.login).db.get("105")["out"].values()
        self.assertEqual(answer["target"], slack.digest("IC_peer"))
        self.assertEqual(answer["answer"], "Local only.")
        self.assertEqual(self.h.fx.events, ["APPROVE"])
        self.assertEqual(order, [("operator_launch", 105), ("operator_launch", 104),
                                 ("operator_wait", 105), ("operator_wait", 104)])
        self.assertFalse(self.h.fx.shared.read("capacity")[1])

    def test_bound_stage_refreshes_deadline_after_peer_extension(self):
        calls = []
        ticket = dict(token="a"*32, job_id="job", issue=16, number=104, actor=self.login, run="r", claim_sha="b"*40,
                      deadline_at=int(time.time()) - 5)
        def current(repo, me, command, *args):
            calls.append((me, command, args))
            return dict(deadline(ticket), deadline_at=int(time.time()) + (60 if len(calls) < 3 else -1))
        self.code["operator_call"] = current
        stages = []
        with self.assertRaisesRegex(RuntimeError, "Expired"):
            self.code["continue_ticket"](self.repo, ticket, lambda stage, _: stages.append(stage) is None, operator=True)
        self.assertEqual(stages, ["intake", "route"])
        self.assertEqual(calls, [(self.login, "tick", ("--build-deadline", ticket["token"]))]*3)

    def test_no_fallback_or_overlap_when_cutover_or_approval_is_missing(self):
        for mode in ("once", "5m", "operator", "operator 5m"):
            with self.assertRaises(RuntimeError):
                self.invoke(mode)
        for gate in self.ready:
            with patch.dict(self.ready, {gate: False}), self.assertRaises(RuntimeError):
                self.invoke()
        self.login = "outside"
        with self.assertRaises(RuntimeError):
            self.invoke()
        self.login = "K0V4C"
        with self.code["locked_state"](self.state) as state:
            state["worktrees"] = {"busy": {"token": "in-flight"}}
        with self.assertRaises(RuntimeError):
            self.invoke()
        self.local.write_text('{"operator":{"enabled":true}}')
        with self.assertRaises(RuntimeError):
            self.invoke()
        self.assertFalse(self.calls)

    def test_invalid_telemetry_stops_before_tick(self):
        self.h.fx.db.unlink()
        with self.assertRaises(sqlite3.OperationalError):
            self.invoke()
        self.assertFalse(self.calls)

    def test_deadline_crossed_in_spec_gate_never_starts_build(self):
        stages = []
        ticket = dict(deadline_at=int(time.time()) + 60, token="a"*32, job_id="job", issue=16,
                      actor=self.login, run="r", claim_sha="b"*40)
        self.code["operator_call"] = lambda *_: deadline(ticket)

        def gate(stage, item):
            stages.append(stage)
            if stage == "spec_gate":
                item["deadline_at"] = int(time.time()) - 1
            return True

        with self.assertRaisesRegex(RuntimeError, "Expired"):
            self.code["continue_ticket"](self.repo, ticket, gate, operator=True)
        self.assertEqual(stages, ["intake", "route", "worktree", "spec", "spec_gate"])

    def test_rework_uses_legal_transition_or_explicit_owner_gate(self):
        for stage in ("validate", "critic", "review", "approve", "merging"):
            ticket = dict(job_id="existing", number=104, issue=16, path="tree", branch="factory/existing", claim_sha="c"*40,
                          run="r", stage=stage, checkpoint="now", deadline_at=int(time.time()) + 60,
                          actor=self.login, token="a"*32)
            self.code["operator_call"] = lambda *_: deadline(ticket)
            calls = []
            def factory(repo, name, verb, job, *args):
                self.assertEqual(job, "existing")
                if verb == "status":
                    return dict(id=job, issue=16, worktree="tree", branch=ticket["branch"], pr_number=104,
                                stage=stage, history=[dict(at="now")],
                                claim=dict(sha=ticket["claim_sha"], run="r"))
                if verb == "merge-status":
                    return "open"
                self.assertEqual((name, verb), ("job", "transition"))
                calls.append(args[0])
            with self.subTest(stage=stage), patch.dict(self.code, factory=factory):
                self.code["rework_ticket"](self.repo, ticket, lambda name, _: calls.append(name) is None)
                expected = (["needs-human", "operator_rework_required"] if stage in ("approve", "merging")
                            else ["build", "operator_rework", "validate", "critic", "reviews", "approval", "operator_return"])
                self.assertEqual(calls, expected)

    def test_relative_path_and_budget_reached_by_worker_still_complete(self):
        def spend(stage, item=None):
            if stage == "operator_wait":
                self.h.fx.summary["budgets"]["daily_usd"] = 0
            return self.foreman(stage, item)

        cwd = Path.cwd()
        try:
            os.chdir(self.repo)
            self.code["monitor_pass"](Path("."), "operator once", spend)
        finally:
            os.chdir(cwd)
        self.assertEqual(self.calls[-1], "complete-handoff")
        self.assertFalse(self.h.fx.shared.read("capacity")[1])

    def test_restart_before_wait_and_before_completion_never_relaunches(self):
        def crash(stage, item=None):
            if stage == "operator_wait":
                raise InterruptedError()
            return self.foreman(stage, item)

        with self.assertRaises(InterruptedError):
            self.code["monitor_pass"](self.repo, "operator once", crash)
        original = self.code["operator_call"]

        def lost(repo, me, command, *args):
            if command == "complete-handoff":
                raise InterruptedError()
            return original(repo, me, command, *args)

        with patch.dict(self.code, operator_call=lost), self.assertRaises(InterruptedError):
            self.invoke()
        self.h.fx.summary["budgets"]["daily_usd"] = 0
        self.invoke()
        self.assertEqual(self.calls.count("operator_launch"), 1)
        self.assertEqual(self.calls.count("operator_wait"), 1)
        self.assertEqual(self.h.fx.events, ["APPROVE"])
        self.assertFalse(self.h.fx.shared.read("capacity")[1])

    def test_unknown_exit_never_completes_or_relaunches(self):
        def uncertain(stage, item=None):
            if stage == "operator_wait":
                self.addCleanup(self.h.original, ["git", "-C", str(self.repo), "worktree", "remove", item["path"]],
                                capture_output=True, check=True)
                return {"exited": False}
            return self.foreman(stage, item)

        with self.assertRaisesRegex(RuntimeError, "exit unconfirmed"):
            self.code["monitor_pass"](self.repo, "operator once", uncertain)
        self.invoke()
        self.assertEqual(self.calls.count("operator_launch"), 1)
        self.assertNotIn("complete-handoff", self.calls)
        self.assertTrue(self.h.fx.shared.read("capacity")[1])
        self.assertFalse(self.h.calls)

    def test_lost_launch_response_is_not_a_known_nonlaunch(self):
        attempted = []
        def lost(stage, item=None):
            if stage == "operator_launch":
                attempted.append(item["token"])
                self.addCleanup(self.h.original, ["git", "-C", str(self.repo), "worktree", "remove",
                                                 item["path"]], capture_output=True)
                raise InterruptedError("task launch returned no IDs")
            return self.foreman(stage, item)

        with self.assertRaises(InterruptedError):
            self.code["monitor_pass"](self.repo, "operator once", lost)
        self.invoke()
        self.assertEqual(len(attempted), 1)
        self.assertEqual(set(self.h.fx.shared.read("capacity")[1]), set(attempted))
        self.assertNotIn("operator_launch", self.calls)
        self.assertNotIn("complete-handoff", self.calls)
        self.assertFalse(self.h.calls)

    def test_exhausted_budget_after_ack_settles_without_launch(self):
        call = self.code["operator_call"]
        def exhaust(repo, me, command, *args):
            result = call(repo, me, command, *args)
            if command == "ack-handoff":
                self.h.fx.summary["budgets"]["daily_usd"] = 0
            return result

        with patch.dict(self.code, operator_call=exhaust), self.assertRaisesRegex(RuntimeError, "budget"):
            self.invoke()
        self.assertFalse(self.h.fx.shared.read("capacity")[1])
        self.h.fx.summary["budgets"]["daily_usd"] = 5
        self.invoke()
        self.assertNotIn("operator_launch", self.calls)
        self.assertFalse(self.h.calls)

    def test_deadline_after_ack_recovers_private_unlaunched_proof_after_restart(self):
        call = self.code["operator_call"]
        clock = self.code["datetime"]
        token = []
        def expire(repo, me, command, *args):
            if command == "complete-handoff":
                raise InterruptedError("lost call before settlement")
            result = call(repo, me, command, *args)
            if command == "ack-handoff":
                token.append(args[-1])
                self.code["datetime"] = type("Expired", (), {"now": lambda tz: clock.fromtimestamp(2200000000, tz)})
            return result

        with patch.dict(self.code, operator_call=expire), self.assertRaises(InterruptedError):
            self.invoke()
        self.assertIn(token[0], self.h.fx.shared.read("capacity")[1])
        self.invoke()
        self.assertFalse(self.h.fx.shared.read("capacity")[1])
        self.invoke()
        self.assertNotIn("operator_launch", self.calls)
        self.assertFalse(self.h.calls)

    def test_refused_ack_leaves_custody_without_launch(self):
        token = "b" * 32
        ticket = dict(lane="intake", job_id="issue-11-" + "a"*32, token=token, author=self.login,
                      deadline_at=int(time.time()) + 60)
        self.code["verified_ticket"] = lambda repo, item: dict(item)
        calls = []

        def refused(repo, me, command, *args):
            calls.append(command)
            return {"planned_actions": [ticket]} if command == "tick" else {"accepted": False}

        self.code["operator_call"] = refused
        with self.assertRaisesRegex(RuntimeError, "Unconfirmed operator custody"):
            self.invoke()
        with self.assertRaisesRegex(RuntimeError, "Existing custody"):
            self.invoke()
        self.assertEqual(calls, ["tick", "ack-handoff", "tick"])
        self.assertFalse(self.calls)


class OperatorIntakeTests(unittest.TestCase):
    def test_fetch_failure_precedes_custody_and_retry_uses_original_claim(self):
        fixture = legacy.MonitorPassTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        ticket, = [e for e in fixture.code["scan"](fixture.repo) if e["event"] == "intake"]
        ticket.update(lane="intake", token="d"*32, author=fixture.author, deadline_at=int(time.time()) + 60)
        config = fixture.repo / "factory/config.local.json"
        config.write_text(json.dumps(dict(json.loads(config.read_text()),
                                          operator=dict(enabled=True, monitor_cutover=True))))
        fixture.stop = "spec_gate"
        acks = []
        def operator(repo, me, command, *args):
            if command == "ack-handoff":
                acks.append(args[-1])
                return {"accepted": True}
            if "--build-deadline" in args:
                return deadline(ticket)
            return {"planned_actions": [ticket]}
        def foreman(stage, item=None):
            if stage == "operator_ready":
                return dict(rollout=True, cost=True, shadow=True, disposable=True, exclusive=True)
            return fixture.foreman(stage, item)
        def unavailable(repo, tool, *args):
            if tool == "github" and args[0] == "fetch":
                raise RuntimeError("fetch unavailable")
            return fixture.factory(repo, tool, *args)
        fixture.code["operator_call"] = operator
        with patch.dict(fixture.code, factory=unavailable), self.assertRaisesRegex(RuntimeError, "fetch unavailable"):
            fixture.code["monitor_pass"](fixture.repo, "operator once", foreman)
        self.assertFalse(acks)
        self.assertNotIn(ticket["token"], json.loads(fixture.state.read_text()).get("operator_custody", {}))
        fixture.code["monitor_pass"](fixture.repo, "operator once", foreman)
        self.assertEqual(acks, [ticket["token"]])
        self.assertEqual(fixture.calls.count("dispatch"), 1)
        self.assertEqual(fixture.calls.count("intake"), 1)
        self.assertEqual(fixture.ref(10), ticket["claim_sha"])

    def test_consumes_bound_dispatch_intake_without_another_scan(self):
        fixture = legacy.MonitorPassTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        ticket, = [e for e in fixture.code["scan"](fixture.repo) if e["event"] == "intake"]
        ticket.update(lane="intake", token="c"*32, author=fixture.author, deadline_at=int(time.time()) + 60)
        config = fixture.repo / "factory/config.local.json"
        raw = json.loads(config.read_text())
        raw["operator"] = dict(enabled=True, monitor_cutover=True)
        config.write_text(json.dumps(raw))
        fixture.stop = "spec_gate"

        def foreman(stage, item=None):
            if stage == "operator_ready":
                return dict(rollout=True, cost=True, shadow=True, disposable=True, exclusive=True)
            return fixture.foreman(stage, item)

        def operator(repo, me, command, *args):
            if "--build-deadline" in args:
                return deadline(ticket)
            if command == "tick":
                return {"planned_actions": [ticket]}
            self.assertEqual((command, args), ("ack-handoff", ("--handoff-id", ticket["token"])))
            return {"accepted": True}

        fixture.code["operator_call"] = operator
        fixture.code["monitor_pass"](fixture.repo, "operator once", foreman)
        self.assertEqual(fixture.calls.count("dispatch"), 1)
        self.assertEqual(fixture.calls.count("intake"), 1)
        self.assertEqual(fixture.calls[-1], "spec_gate")
        self.assertNotIn("build", fixture.calls)
