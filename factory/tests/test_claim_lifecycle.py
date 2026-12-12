import argparse
import contextlib
import io
import json
import os
import runpy
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

BIN = Path(__file__).resolve().parents[1] / "bin"
sys.path.insert(0, str(BIN))
import issue_claim as claims
from factory_lib import load_config
from test_factory import init_temp_repo, mock_issue_service


class ClaimLifecycleTests(unittest.TestCase):
    def setUp(self):
        area = tempfile.TemporaryDirectory(dir=Path.cwd())
        self.addCleanup(area.cleanup)
        root = Path(area.name)
        self.repo = init_temp_repo(root)
        self.origin = root / "origin.git"
        subprocess.run(["git", "init", "--bare", self.origin], check=True, capture_output=True)
        self.cfg = load_config(self.repo)
        self.remote = f"https://github.com/{self.cfg['repo']}.git"
        claims.git(self.repo, "remote", "add", "origin", self.remote)
        self.enter_patch(patch.dict(os.environ, mock_issue_service(root, self.origin, 9)))
        self.enter_patch(patch.object(claims.time, "sleep", return_value=None))
        self.job = runpy.run_path(str(BIN / "job"))

    def enter_patch(self, context):
        result = context.start()
        self.addCleanup(context.stop)
        return result

    def acquire(self):
        return claims.acquire_issue(self.repo, self.cfg, "first", 9)

    def observed(self):
        return claims.observe(self.repo, self.remote, 9)

    def test_timeout_budget_survives_restart_and_reuses_pin(self):
        budget = []

        def disconnected(repo, *args, **kwargs):
            if args[0] == "push":
                a = claims.read_record(repo, "first")
                budget.append((a["pushes"], a["sha"]))
                if len(budget) == 1:
                    raise KeyboardInterrupt  # Process lost immediately after recording the intent.
                raise subprocess.TimeoutExpired("git push", 60)
            return real_git(repo, *args, **kwargs)

        real_git = claims.git
        with patch.object(claims, "git", disconnected):
            with self.assertRaises(KeyboardInterrupt):
                self.acquire()
            for _ in range(2):
                with self.assertRaisesRegex(SystemExit, "blocked-acquire"):
                    self.acquire()
        self.assertEqual([x[0] for x in budget], [1, 2, 3])
        self.assertEqual(len({x[1] for x in budget}), 1)
        self.assertIsNone(self.observed())

    def test_permission_failure_is_not_retried(self):
        with patch.object(claims, "send", return_value="fatal: permission denied") as sent:
            for _ in range(2):
                with self.assertRaisesRegex(SystemExit, "blocked-acquire"):
                    self.acquire()
            self.assertEqual(sent.call_count, 1)
        self.assertIsNone(self.observed())

    def test_disposition_and_ambiguous_cleanup_reconcile_without_replay(self):
        claim = self.acquire()
        data = {"id": "first", "issue": 9, "claim": claim, "stage": "merged"}
        with patch.object(claims, "bridge", return_value=False):
            with self.assertRaisesRegex(SystemExit, "disposition"):
                claims.release_job_claim(self.repo, self.cfg, data)
        self.assertEqual(self.observed(), claim["sha"])
        original = claims.send

        def lost(*args):
            original(*args)
            raise KeyboardInterrupt

        with patch.object(claims, "bridge", return_value=True), patch.object(claims, "send", lost):
            with self.assertRaises(KeyboardInterrupt):
                claims.release_job_claim(self.repo, self.cfg, data)
        self.assertIsNone(self.observed())
        self.assertEqual(claims.read_record(self.repo, "first")["phase"], "cleanup")
        # Another run acquired before cleanup restarted; do not delete or mutate it.
        with patch.object(claims, "bridge", return_value=True):
            replacement = claims.acquire_issue(self.repo, self.cfg, "next", 9)
        with patch.object(claims, "send", side_effect=AssertionError):
            claims.release_job_claim(self.repo, self.cfg, data)
        self.assertEqual(self.observed(), replacement["sha"])
        with self.assertRaisesRegex(SystemExit, "released"):
            claims.verify_job_claim(self.repo, self.cfg, data)

    def test_manual_release_requires_stopped_worker_and_determinate_merge(self):
        claim = self.acquire()
        data = {"id": "first", "claim": claim, "issue": 9, "stage": "merging"}
        self.job["save_job"](self.repo, "first", data)
        args = argparse.Namespace(number=9, expected_sha=claim["sha"], worker_stopped=False,
                                  operations_reconciled=True)
        with self.assertRaisesRegex(SystemExit, "stop worker"):
            claims.manual_release(self.repo, self.cfg, args)
        args.worker_stopped = True
        with patch.object(claims, "bridge", return_value="open"):
            with self.assertRaisesRegex(SystemExit, "Indeterminate merge"):
                claims.manual_release(self.repo, self.cfg, args)
        self.assertEqual(self.observed(), claim["sha"])
        with patch.object(claims, "bridge", side_effect=["merged", False]), patch.object(
                claims, "complete_cleanup", side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):
                claims.manual_release(self.repo, self.cfg, args)
        self.assertIsNone(self.observed())
        with patch.object(claims, "bridge", return_value=True):
            new = claims.acquire_issue(self.repo, self.cfg, "second", 9)
        with patch.object(claims, "send", side_effect=AssertionError):
            claims.manual_release(self.repo, self.cfg, args)
        self.assertEqual(self.observed(), new["sha"])
        self.assertEqual(claims.read_record(self.repo, "first")["phase"], "released")

    def test_indeterminate_then_replaced_owner_cannot_resume(self):
        claim = self.acquire()
        data = {"id": "first", "issue": 9, "claim": claim, "stage": "intake"}
        with patch.object(claims, "observe", side_effect=SystemExit("network offline")):
            with self.assertRaisesRegex(SystemExit, "indeterminate"):
                claims.verify_job_claim(self.repo, self.cfg, data)
        self.assertEqual(claims.read_record(self.repo, "first")["phase"], "verify-unknown")
        # Operator stops old worker and conditionally releases; a new clone takes over.
        self.assertFalse(claims.send(self.repo, self.remote, 9, claim["sha"], ""))
        with patch.object(claims, "bridge", return_value=True):
            replacement = claims.acquire_issue(self.repo, self.cfg, "second", 9)
        with self.assertRaisesRegex(SystemExit, "quarantined"):
            claims.verify_job_claim(self.repo, self.cfg, data, retry_unknown=True)
        self.assertEqual(self.observed(), replacement["sha"])

    def test_lost_checkout_recovery_requires_settled_bound_pr_and_preserves_local_pin(self):
        claim = self.acquire()
        maintainer = self.repo.parent / "maintainer"
        subprocess.run(["git", "clone", "--no-local", self.repo, maintainer],
                       capture_output=True, check=True, timeout=30)
        claims.git(maintainer, "remote", "set-url", "origin", self.remote)
        # An unrelated job with the same ID in the maintainer's checkout must survive takeover.
        with patch.object(claims, "bridge", return_value=True):
            unrelated = claims.acquire_issue(maintainer, self.cfg, "first", 10)
        slug = {"full_name": self.cfg["repo"]}
        pr = dict(number=17, state="open", merged=False, body=f"Closes #9\n<!-- erwin-claim:{claim['sha']} -->",
                  head=dict(ref="factory/first", repo=slug, sha="2" * 40), base=dict(ref="main", repo=slug))
        def fake_gh(argv):
            self.assertNotIn("--method", argv)
            url = argv[-1]
            if "/pulls?" in url:
                return 'HTTP/2 200 OK\n\n[{"number":17}]'
            if url.endswith("/pulls/17"):
                return json.dumps(pr)
            if url.endswith("/issues/9"):
                return json.dumps(dict(number=9, state="closed", labels=[]))
            self.fail(f"unexpected {url}")

        github = runpy.run_path(str(BIN / "github"))["main"]
        def service(repo, *args):
            stdout = io.StringIO()
            with patch.dict(github.__globals__, run_gh=fake_gh), \
                    patch.object(sys, "argv", ["github", "--repo", str(repo), *map(str, args)]), \
                    contextlib.redirect_stdout(stdout):
                github()
            return json.loads(stdout.getvalue())

        args = argparse.Namespace(number=9, expected_sha=claim["sha"], worker_stopped=True,
                                  operations_reconciled=True)
        self.enter_patch(patch.object(claims, "bridge", service))
        for state, body, allow in (("open", pr["body"], False), ("closed", "Closes #9", False),
                                   ("closed", pr["body"], True)):
            pr.update(state=state, body=body, merged=state == "closed", merge_commit_sha="3" * 40)
            if not allow:
                with self.assertRaises(SystemExit):
                    claims.manual_release(maintainer, self.cfg, args)
                self.assertEqual(self.observed(), claim["sha"])
            else:
                claims.manual_release(maintainer, self.cfg, args)
        self.assertIsNone(self.observed())
        self.assertEqual(claims.read_record(maintainer, "first")["sha"], unrelated["sha"])
        self.assertEqual(claims.git(maintainer, "rev-parse", claims.pin_name("first")).stdout.strip(), unrelated["sha"])
        self.assertEqual(json.loads(claims.recovery_path(maintainer, claim["sha"]).read_text())["phase"], "released")

    def test_same_run_dispatch_is_one_shot_across_processes(self):
        def job(*args):
            return subprocess.Popen([sys.executable, BIN / "job", "--repo", self.repo, *args],
                                    text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)

        first = job("init", "first", "--title", "Test", "--issue", "9")
        first.communicate(timeout=30)
        self.assertEqual(first.returncode, 0)
        processes = [job("resume", "first"), job("resume", "first")]
        replies = [p.communicate(timeout=30) for p in processes]
        self.assertEqual(sorted(bool(p.returncode) for p in processes), [False, True], replies)
        self.assertIn("dispatch already authorized", "".join(err for _, err in replies))
        state = self.job["load_job"](self.repo, "first")
        self.assertTrue(state["dispatch_intent"])
        self.assertEqual(self.observed(), state["claim"]["sha"])

    def test_park_requeue_and_superseded_worker(self):
        init = argparse.Namespace(job_id="first", title="Test", issue=9, stage="intake", label=None)
        tr = argparse.Namespace(job_id="first", stage="needs-info", round=None, note="", worker_stopped=True)
        requeue = argparse.Namespace(old_job="first", job_id="replacement")
        remote = {"parked": False, "parks": 0, "unparks": 0}

        def service(_, command, *args):
            if command == "eligible":
                return not remote["parked"]
            if command == "parked":
                return remote["parked"]
            if command == "label":
                remote.update(parked=True, parks=remote["parks"] + 1)
                raise SystemExit("lost parking reply")
            if command == "unpark":
                remote.update(parked=False, unparks=remote["unparks"] + 1)
                raise SystemExit("lost unpark reply")
            self.fail(command)

        with patch.object(claims, "bridge", service), patch.dict(self.job["cmd_transition"].__globals__, bridge=service), \
                contextlib.redirect_stdout(io.StringIO()):
            self.job["cmd_init"](self.repo, self.cfg, init)
            old = self.job["load_job"](self.repo, "first")
            with self.assertRaisesRegex(SystemExit, "lost parking reply"):
                self.job["cmd_transition"](self.repo, self.cfg, tr)
            self.assertEqual(self.observed(), old["claim"]["sha"])
            self.job["cmd_transition"](self.repo, self.cfg, tr)
            self.assertIsNone(self.observed())
            with self.assertRaisesRegex(SystemExit, "lost unpark reply"):
                self.job["cmd_requeue"](self.repo, self.cfg, requeue)
            self.job["cmd_requeue"](self.repo, self.cfg, requeue)
            new = self.job["load_job"](self.repo, "replacement")
            self.assertEqual(new["stage"], "intake")
            self.assertNotEqual(new["claim"]["sha"], old["claim"]["sha"])
            self.assertEqual(remote, {"parked": False, "parks": 1, "unparks": 1})
            with self.assertRaisesRegex(SystemExit, "released"):
                claims.verify_job_claim(self.repo, self.cfg, old)
            self.assertEqual(self.observed(), new["claim"]["sha"])
