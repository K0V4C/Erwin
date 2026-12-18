"""No credentials or network: real #106 dispatcher on a local bare origin, trapped gh and gates."""

import io
import json
import os
import subprocess
import sys
import unittest
from contextlib import redirect_stdout
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from factory.operator import cli, host
from factory.operator.config import OperatorConfig
from factory.operator.host import OwnerHost
from factory.operator.receiver import ensure_private_file
from factory.operator.writer import WriteBlockedError
from factory.tests import test_operator_coordinator as fixtures
from factory.tests.test_dispatch import DispatchFixture, WRAPPER


def owner(root, shared=None, reads=None, actor="TeodorDjelic"):
    cfg = OperatorConfig(repo_root=root, mode="live", enabled=True, operator=actor)
    url = "https://github.com/K0V4C/Erwin.git"
    with patch.object(host, "__file__", str(root / "factory/operator/host.py")), \
            patch.dict(os.environ, GH_HOST="github.com"), \
            patch.object(OwnerHost, "run", side_effect=["main", "", url, url, "--owner-only"]):
        return OwnerHost(cfg, shared, reads)


class GuardedScanTests(DispatchFixture, unittest.TestCase):
    def scan(self, verdict):
        self.configure(self.repo, [10, 12, 13])
        self.metadata(self.repo, {10: "outsider", 12: "K0V4C", 13: "TeodorDjelic"})
        (self.repo / "stale-12").touch()
        adapter = owner(self.repo)
        original = adapter.command
        events = []

        def offline(name, *args):
            if name == "dispatch":
                self.assertEqual(args, ("--owner-only", "--limit", "1"))
                return [sys.executable, "-c", WRAPPER, "--repo", str(self.repo), *args]
            if name == "prompt-guard":
                self.assertEqual(args, ("--full", "--json"))
                report = json.dumps({"verdict": verdict, "llm": {"verdict": verdict}})
                return [sys.executable, "-c", f"print({report!r})"]
            return original(name, *args)

        with patch.dict(os.environ, self.env, clear=True), patch.object(adapter, "command", side_effect=offline):
            adapter.scan(lambda **kw: events.append("ack" if kw else "guard"), events.append)
            self.assertTrue(adapter.admitted(events[-1]))
        return events

    def test_dispatch_owns_selection_and_handoff_matches_acquired_claim(self):
        events = self.scan("PASS")
        self.assertEqual(events[:-1], [{"event": "external", "issue": 10}, "guard", "ack"])
        self.assertEqual(events[-1]["issue"], 13)
        self.assertEqual(events[-1]["claim_sha"], self.ref(13))
        self.assertEqual((self.repo / "scans").read_text(), "scan\n")
        self.assertNotIn("init issue-10", (self.repo / "calls").read_text())

    def test_failed_prompt_guard_never_acknowledges(self):
        with self.assertRaises(WriteBlockedError):
            self.scan("BLOCK")
        self.assertNotIn("init", (self.repo / "calls").read_text())
        self.assertFalse(self.git(self.origin, "for-each-ref", "refs/heads/factory-claims"))


class HostTests(unittest.TestCase):
    def setUp(self):
        self.fx = fixtures.CoordinatorTests()
        self.fx.setUp()
        self.addCleanup(self.fx.doCleanups)
        self.root, self.gh = self.fx.root, self.fx.gh
        self.calls = []
        self.gh._consume_request = lambda: None
        self.gh.prs[104] = replace(self.fx.pr, linked_issue_numbers=(), linked_issue_authors={}, changed_files=())
        self.original = subprocess.run
        transport = patch("subprocess.run", side_effect=self.offline)
        transport.start()
        self.addCleanup(transport.stop)

    def offline(self, args, **kwargs):
        def ok(value):
            return subprocess.CompletedProcess(args, 0, json.dumps(value), "")

        if args[0] == "git":
            if args[1] == "symbolic-ref":
                return subprocess.CompletedProcess(args, 0, "main\n", "")
            if args[1] == "status" and "--" in args:
                self.assertIn("factory/operator", args)
                return subprocess.CompletedProcess(args, 0, "", "")
            if args[1] == "remote":
                return subprocess.CompletedProcess(args, 0, "https://github.com/K0V4C/Erwin.git\n", "")
            if args[1] == "ls-remote":
                ref = args[-1]
                sha = self.fx.pr.base_sha if ref == "refs/heads/main" else self.fx.pr.head_sha
                return subprocess.CompletedProcess(args, 0, f"{sha}\t{ref}\n", "")
            if args[1] == "fetch":
                return ok({})
            self.assertNotIn(args[1], ("pull", "push", "clone"))
            return self.original(args, **kwargs)
        if args[0] == "gh":
            method, endpoint = args[5:7]
            payload = json.loads(kwargs["input"]) if kwargs["input"] else {}
            self.calls.append((method, endpoint, payload))
            self.assertTrue(endpoint.startswith("repos/K0V4C/Erwin/"))
            if endpoint.endswith("/reviews"):
                self.fx.submit_pr_review(104, payload["event"], payload["body"], payload["commit_id"])
            elif endpoint.endswith("/comments"):
                self.fx.post_pr_comment(104, payload["body"])
            elif endpoint.endswith("/merge"):
                self.fx.merge_pr(104, payload["sha"])
            elif endpoint.endswith("/pulls/104"):
                if not self.gh.prs[104].merged:
                    pr = self.gh.prs[104]
                    return ok(dict(number=104, state="open", merged=False,
                                   base=dict(ref=pr.base_ref, sha=pr.base_sha),
                                   head=dict(ref=pr.head_ref, sha=pr.head_sha)))
                return ok(dict(number=104, merged=True, head={"sha": self.fx.pr.head_sha},
                               merge_commit_sha="a"*40, merged_by={"login": self.fx.pr.author}))
            else:
                self.fail(f"unexpected gh endpoint {endpoint}")
            return ok({})
        if Path(args[0]).name in ("bash", "bash.exe"):
            self.assertEqual(Path(args[-2]), self.root / "factory/checks.sh")
            return ok({})
        self.assertEqual(args[0], sys.executable)
        self.assertEqual(Path(args[1]).parent, self.root / "factory/bin")
        if Path(args[1]).name == "dispatch":
            self.assertEqual(args[-1], "--help")
            return ok("--owner-only")
        if Path(args[1]).name == "usage":
            return ok(self.fx.summary)
        self.assertEqual(args[-2:], ["--base", self.fx.pr.base_sha])
        if Path(args[1]).name == "risk-classify":
            return ok(dict(base_ref=args[-1], files_changed=1, computed_risk="low",
                           auto_merge_eligible=True, escalation_triggers=[]))
        self.assertEqual(Path(args[1]).name, "verify-test-diff")
        return ok(dict(base_ref=args[-1], verdict="PASS", results=[dict(status="VERIFIED_REGRESSION_GUARD")]))

    def test_cli_constructs_real_host_and_emits_only_a_pinned_handoff(self):
        factory = self.root / "factory"
        factory.mkdir(exist_ok=True)
        raw = dict(self.fx.raw, escalation={"owners": ["K0V4C", "TeodorDjelic"]})
        (factory / "config.json").write_text(json.dumps(raw))
        (factory / "config.local.json").write_text('{"operator":{"enabled":true}}')
        out = io.StringIO()
        with patch.object(host, "__file__", str(factory / "operator/host.py")), \
                patch.dict(os.environ, GH_HOST="github.com"), \
                patch.object(cli, "SubprocessGitHubReadClient", return_value=self.gh), \
                patch("factory.operator.state.GitRefSharedStateStore", return_value=self.fx.shared), \
                patch("factory.operator.github_client.read_remote_claims", return_value={}), redirect_stdout(out):
            code = cli.main(["tick", "--repo", str(self.root), "--mode", "live", "--once",
                             "--state-dir", str(self.root / "K0V4C")])
        self.assertEqual(code, 0, out.getvalue())
        actions = json.loads(out.getvalue())["planned_actions"]
        request, = [a for a in actions if a["lane"] == "handoff"]
        self.assertEqual(request["pin"], ["main", self.fx.pr.base_sha, self.fx.pr.head_sha])
        self.assertFalse(self.calls)
        self.assertIn(request["token"], self.fx.shared.read("capacity")[1])
        self.original(["git", "-C", str(self.root), "worktree", "remove", request["path"]], check=True)

    def tick(self, actor="K0V4C", **options):
        c = self.fx.coordinator(actor)
        c.effects = owner(self.root, self.fx.shared, self.gh, actor)
        return c.tick(**options)["planned_actions"]

    def complete(self, request, results, **overrides):
        record = {k: request[k] for k in ("token", "pin", "number", "actor")}
        record.update(exited=True, results=results)
        record.update(overrides)
        path = Path(request["result_file"])
        path.write_text(json.dumps(record), encoding="utf-8")
        ensure_private_file(path)
        self.tick(request["actor"], completion=request["token"])

    def test_persistent_review_exact_effect_and_pinned_merge(self):
        request, = [a for a in self.tick() if a["lane"] == "handoff"]
        self.assertEqual(request["skills"]["gemini"], "/ponytail-review")
        self.assertIn("security", request["slots"])
        self.assertTrue(Path(request["path"]).is_dir())
        results = {k: dict(slot=k, model=m, verdict="PASS", cost_risk="low", pin=request["pin"])
                   for k, m in request["slots"].items()}
        with self.assertRaises(WriteBlockedError):
            self.complete(request, results, exited=False)
        self.assertFalse(self.calls)
        self.assertTrue(Path(request["path"]).is_dir())
        self.complete(request, results)
        self.assertFalse(Path(request["path"]).exists())
        self.assertEqual(self.calls[0][2]["commit_id"], self.fx.pr.head_sha)
        self.assertEqual(self.calls[0][2]["event"], "APPROVE")
        actions = self.tick(self.fx.pr.author)
        self.assertIn("base-pinned", actions[0]["blocked"])
        self.assertEqual([r[0] for r in self.calls], ["POST"])
        self.assertFalse(self.fx.shared.read("capacity")[1])

    def test_fix_handoff_replies_once_after_interruption(self):
        q = fixtures.CommentRecord("IC_abcd", 2, "K0V4C", "Where?", "2026-12-10")
        self.gh.prs[104] = replace(self.fx.pr, comments=(q,), checks=())
        request, = [a for a in self.tick(self.fx.pr.author) if a["lane"] == "handoff"]
        self.assertEqual(request["skills"], {"rework": "/ponytail"})
        self.fx.interrupt = True
        with self.assertRaises(TimeoutError):
            self.complete(request, {"rework": {"target": q.id, "answer": "Stored locally."}})
        self.tick(self.fx.pr.author, freed=True)
        self.assertEqual(len(self.calls), 1)
        self.assertIn("<!-- erwin: Re: IC_abcd -->", self.calls[0][2]["body"])
        self.assertFalse(self.fx.shared.read("capacity")[1])

    def test_claimed_merge_receipt_recovery_uses_verified_terminal_bridge(self):
        job = "issue-16-" + "f"*32
        sha = "a"*40
        self.fx.shared.cas("issue-16", None, dict(claim_sha=sha, writer_owner=self.fx.pr.author, job=job))
        adapter = owner(self.root, self.fx.shared, self.gh)
        calls = []
        reviewed = ["main", self.fx.pr.base_sha, self.fx.pr.head_sha]

        def bridge(args, **kwargs):
            name, command = Path(args[1]).name, args[4]
            if args[-1] == "--help":
                return subprocess.CompletedProcess(args, 0, "--reviewed BASE_REF BASE_SHA HEAD_SHA", "")
            if command == "merge-pr":
                self.assertEqual(args[5:], [job, "--pr-number", "104", "--reviewed", *reviewed])
            calls.append((name, command))
            replies = {"status": dict(stage="merging", issue=16, pr_number=104, claim={"sha": sha}),
                       "merge-status": "merged", "merge-pr": dict(merged=True, pr_number=104),
                       "transition": {}, "cleanup": {}, "claim-status": {"sha": None}}
            return subprocess.CompletedProcess(args, 0, json.dumps(replies[command]), "")

        with patch("subprocess.run", side_effect=bridge):
            self.assertTrue(adapter.release_claim(16, sha, 104, reviewed))
        self.assertEqual(calls, [("job", "status"), ("github", "merge-status"), ("github", "merge-pr"),
                                 ("job", "transition"), ("job", "cleanup"), ("job", "claim-status")])

    def test_push_requires_matching_ref_advance_and_actual_pusher(self):
        adapter = owner(self.root, self.fx.shared, self.gh)
        pr = self.fx.pr
        ref = "refs/heads/" + pr.head_ref
        event = dict(type="PushEvent", repo={"name": "K0V4C/Erwin"}, actor={"login": "K0V4C"},
                     payload=dict(ref=ref, head=pr.head_sha, before=pr.base_sha))
        commands = []

        def boundary(args, **kwargs):
            commands.append(args)
            if args[:2] == ["git", "push"]:
                self.assertEqual(kwargs["cwd"], self.root / "writer")
                self.assertGreaterEqual(kwargs["timeout"], 1800)
                self.assertNotIn("--no-verify", args)
                return subprocess.CompletedProcess(args, 0, "", "")
            if args[:2] == ["gh", "api"]:
                self.assertEqual(args[-1], "repos/K0V4C/Erwin/events?per_page=100&page=1")
                return subprocess.CompletedProcess(args, 0, json.dumps([event]), "")
            return self.offline(args, **kwargs)

        with patch("subprocess.run", side_effect=boundary):
            adapter.push(self.root / "writer", pr.head_ref, pr.head_sha, pr.base_sha)
            self.assertIn(f"--force-with-lease={ref}:{pr.base_sha}", commands[1])
            self.assertEqual(commands[1][-1], f"{pr.head_sha}:{ref}")
            self.assertFalse(adapter.verify_push(pr, pr.base_sha, pr.author))
            event["actor"]["login"] = pr.author
            self.assertTrue(adapter.verify_push(pr, pr.base_sha, pr.author))
            event["payload"]["before"] = "d"*40
            self.assertFalse(adapter.verify_push(pr, pr.base_sha, pr.author))
