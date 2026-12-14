import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

if __package__:
    from .test_factory import BIN_DIR, clean_git_env, init_temp_repo
else:
    from test_factory import BIN_DIR, clean_git_env, init_temp_repo


SERVICE = """\
import json, os, sys
from pathlib import Path
repo = Path(sys.argv[2])
cmd, *args = sys.argv[3:]
if cmd == 'queue':
    with (repo/'scans').open('a') as f: f.write('scan\\n')
    print((repo/'tickets.json').read_text())
elif cmd == 'eligible':
    if (repo/'offline').exists(): sys.exit('offline')
    print('false' if (repo/('stale-' + args[0])).exists() else 'true')
else:
    sys.exit('unexpected service command: ' + cmd)
"""

WRAPPER = """\
import json, os, runpy, subprocess, sys, time
from pathlib import Path
bin_dir = Path.cwd()/'factory'/'bin'
sys.path.insert(0, str(bin_dir))
module = runpy.run_path(str(bin_dir/'dispatch'))
namespace = module['main'].__globals__
invoke = namespace['invoke']
run = subprocess.run
def offline(cmd, **kwargs):
    if cmd[0] != 'gh':
        return run(cmd, **kwargs)
    number = cmd[-1].split('/')[-1]
    assert cmd == ['gh', 'api', 'repos/K0V4C/Erwin/issues/' + number]
    with Path('calls').open('a') as f: f.write('lookup ' + number + '\\n')
    item = json.loads(Path('metadata').read_text())[number]
    return subprocess.CompletedProcess(cmd, int(item is None), json.dumps(item), 'lookup failed')
subprocess.run = offline
def hooked(repo, script, *args):
    if script == 'job':
        with Path('calls').open('a') as f: f.write(' '.join(args[:2]) + '\\n')
    reply = invoke(repo, script, *args)
    if args[0] == 'queue' and 'RENDEZVOUS' in os.environ:
        barrier = Path(os.environ['RENDEZVOUS'])
        (barrier/repo.parent.name).touch()
        deadline = time.monotonic() + 15
        while len(list(barrier.iterdir())) != 2:
            if time.monotonic() >= deadline: raise RuntimeError('queue barrier timed out')
            time.sleep(.025)
    if args[0] == 'resume' and reply.returncode == 0 and 'LOSE_HANDOFF' in os.environ:
        os._exit(73)
    return reply
namespace['invoke'] = hooked
module['main']()
"""


class DispatchFixture:
    def setUp(self):
        area = tempfile.TemporaryDirectory(dir=Path(__file__).parent)
        self.addCleanup(area.cleanup)
        self.root = Path(area.name)
        env = {k: v for k, v in clean_git_env().items() if not k.startswith("GIT_")}
        self.env = {**env, "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull,
                    "GIT_ALLOW_PROTOCOL": "file", "GIT_TERMINAL_PROMPT": "0"}
        self.repo = init_temp_repo(self.root)
        shutil.copy2(BIN_DIR / "dispatch", self.repo / "factory" / "bin" / "dispatch")
        (self.repo / "factory" / "bin" / "github").write_text(SERVICE, encoding="utf-8")
        self.git(self.repo, "add", "factory/bin")
        self.git(self.repo, "commit", "-m", "offline queue and intake recorder")
        self.origin = self.root / "origin.git"
        self.git(self.root, "clone", "--bare", self.repo, self.origin)
        self.remote = "https://github.com/K0V4C/Erwin.git"
        self.git(self.repo, "remote", "add", "origin", self.remote)
        self.env.update(GIT_CONFIG_COUNT="1", GIT_CONFIG_KEY_0=f"url.{self.origin.as_uri()}.insteadOf",
                        GIT_CONFIG_VALUE_0=self.remote)
        self.configure(self.repo, [10])

    def git(self, repo, *args):
        return subprocess.check_output(["git", "-C", repo, *args], env=self.env, stderr=subprocess.PIPE,
                                       text=True, timeout=20).strip()

    def configure(self, repo, numbers):
        self.metadata(repo, {n: "K0V4C" for n in numbers})
        (repo / "tickets.json").write_text(json.dumps([{"number": n, "title": f"task {n}"} for n in numbers]))
        (repo / "factory" / "config.local.json").write_text(json.dumps({"concurrency": 1,
                                                                         "worktree_root": str(repo.parent / "trees")}))

    def metadata(self, repo, authors):
        items = {n: {"number": n, "url": f"https://api.github.com/repos/K0V4C/Erwin/issues/{n}",
                     "user": {"login": author}} for n, author in authors.items()}
        (repo / "metadata").write_text(json.dumps(items))
        return items

    def run_dispatch(self, repo=None, *args, response="PASS\n", **env):
        repo = repo or self.repo
        proc = subprocess.run([sys.executable, "-c", WRAPPER, "--repo", str(repo), *args],
                              cwd=repo, env={**self.env, **env}, input=response,
                              capture_output=True, text=True, timeout=40)
        events = [json.loads(line) for line in proc.stdout.splitlines()]
        return proc, events

    def ref(self, n):
        return self.git(self.origin, "show-ref", "--hash", f"refs/heads/factory-claims/issue-{n}")

    def race(self, *args):
        barrier = self.root / "barrier"
        barrier.mkdir()
        workers = [self.root / w / "checkout" for w in ["alice", "bob"]]
        for w in workers:
            w.parent.mkdir()
            self.git(self.root, "clone", "--no-local", self.origin, w)
            self.git(w, "remote", "set-url", "origin", self.remote)
            self.configure(w, [10])
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(lambda w: self.run_dispatch(w, *args, RENDEZVOUS=str(barrier)), workers))
        intakes = []
        for w, (proc, events) in zip(workers, results):
            self.assertEqual(proc.returncode, 0, proc.stderr)
            jobs = list((w / "factory" / "jobs").glob("*/job.json"))
            handoffs = [e for e in events if e["event"] == "intake"]
            self.assertEqual(len(jobs), len(handoffs))
            self.assertEqual((w / "scans").read_text().count("scan"), 1)
            self.assertFalse((w.parent / "trees").exists())
            if handoffs:
                self.assertEqual(json.loads(jobs[0].read_text())["claim"]["sha"], self.ref(10))
            else:
                self.assertEqual((events[-1]["status"], events[-1]["busy"]), ("idle", 1))
            intakes.extend(handoffs)
        self.assertEqual(len(intakes), 1)
        self.assertEqual(intakes[0]["claim_sha"], self.ref(10))


class DispatchTests(DispatchFixture, unittest.TestCase):
    def test_two_queue_dispatchers_scan_same_snapshot_authorize_intake_only_once(self):
        self.race()

    def test_owner_race(self):
        self.race("--owner-only", "--limit", "1")

    def test_guard_eof_or_inexact_acknowledgment_cannot_start_job(self):
        for response in ("", "PASS", "PASS \n", "FAIL\n"):
            with self.subTest(response=response):
                proc, events = self.run_dispatch(self.repo, "--owner-only", response=response)
                self.assertNotEqual(proc.returncode, 0)
                self.assertEqual([e["event"] for e in events], ["guard", "error"])
        self.assertNotIn("init", (self.repo / "calls").read_text())
        self.assertFalse(self.git(self.origin, "for-each-ref", "refs/heads/factory-claims"))

    def test_live_identity_before_job_skips_spoof_busy_stale_then_limits(self):
        self.configure(self.repo, [10, 11, 12, 13, 14])
        (self.repo / "factory/config.local.json").write_text('{"concurrency": 3}')
        tickets = self.repo / "tickets.json"
        rows = json.loads(tickets.read_text())
        rows[0].update(author="TeodorDjelic", title="By @K0V4C")
        rows[3].update(author="outsider")
        tickets.write_text(json.dumps(rows))
        self.metadata(self.repo, {10: "other", 11: "K0V4C", 12: "K0V4C", 13: "TeodorDjelic"})
        self.git(self.origin, "update-ref", "refs/heads/factory-claims/issue-11", "HEAD")
        (self.repo / "stale-12").touch()
        proc, events = self.run_dispatch(self.repo, "--owner-only", "--limit", "1")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(events[0], {"event": "external", "issue": 10})
        self.assertEqual([e["event"] for e in events], ["external", "guard", "intake", "done"])
        self.assertEqual((events[2]["issue"], events[2]["claim_sha"]), (13, self.ref(13)))
        self.assertEqual([events[-1][k] for k in ("busy", "stale", "started")], [1, 1, 1])
        self.assertEqual([line.split("-")[0] for line in (self.repo / "calls").read_text().splitlines()],
                         ["lookup 10", "lookup 11", "lookup 11", "init issue", "lookup 12", "init issue",
                          "lookup 13", "init issue", "resume issue"])
        self.assertFalse(self.git(self.origin, "for-each-ref", "refs/heads/factory-claims/issue-10"))

    def test_failed_metadata_never_reaches_init_manual_still_works(self):
        item = self.metadata(self.repo, {10: "K0V4C"})[10]
        for bad in [None, [], {}, dict(item, user=None), dict(item, user={"login": " "}),
                    dict(item, number=11), dict(item, url="other"), dict(item, pull_request={})]:
            with self.subTest(bad=bad):
                (self.repo / "metadata").write_text(json.dumps({10: bad}))
                proc, events = self.run_dispatch(self.repo, "--owner-only")
                self.assertNotEqual(proc.returncode, 0)
                self.assertEqual([e["event"] for e in events], ["error"])
        self.assertNotIn("init", (self.repo / "calls").read_text())
        (self.repo / "metadata").unlink()
        proc, events = self.run_dispatch()
        self.assertEqual((proc.returncode, events[0]["event"]), (0, "intake"))

    def test_recovery_rechecks_owner_without_replacing_claim(self):
        (self.repo / "offline").touch()
        proc, _ = self.run_dispatch(self.repo, "--owner-only")
        self.assertNotEqual(proc.returncode, 0)
        sha = self.ref(10)
        marker = self.repo / "factory/jobs/.dispatch/10.json"
        original = marker.read_bytes()
        (self.repo / "offline").unlink()
        self.configure(self.repo, [])
        self.metadata(self.repo, {10: "other"})
        (self.repo / "calls").unlink()
        proc, events = self.run_dispatch(self.repo, "--owner-only")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual([e["event"] for e in events], ["external", "done"])
        self.assertEqual((self.repo / "calls").read_text().splitlines(), ["lookup 10"])
        self.assertEqual(marker.read_bytes(), original)
        self.assertEqual(self.ref(10), sha)
        self.metadata(self.repo, {10: "K0V4C"})
        proc, events = self.run_dispatch(self.repo, "--owner-only")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual([e["event"] for e in events], ["guard", "intake", "done"])
        self.assertEqual((events[1]["claim_sha"], events[1]["job_id"]), (sha, json.loads(original)["job"]))

    def test_single_slot_continues_after_busy_stale_and_duplicate_then_stops(self):
        self.git(self.origin, "update-ref", "refs/heads/factory-claims/issue-10", "HEAD")
        (self.repo / "stale-11").touch()
        self.configure(self.repo, [13, 12, 10, 11, 10])
        proc, events = self.run_dispatch(self.repo, "--label", "triage")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual([e["issue"] for e in events if e["event"] == "intake"], [12])
        self.assertEqual([events[-1][k] for k in ("busy", "stale", "started")], [1, 1, 1])
        job = self.repo / "factory" / "jobs" / events[0]["job_id"] / "job.json"
        self.assertEqual(json.loads(job.read_text())["queue_label"], "triage")
        self.assertEqual(len(list(job.parent.parent.glob("*/job.json"))), 1)
        proc, events = self.run_dispatch()
        self.assertEqual((proc.returncode, events[-1]["reason"]), (0, "no-slot"))
        self.assertEqual((self.repo / "scans").read_text().count("scan"), 1)

    def test_restart_reuses_exact_attempt_even_when_claim_excluded_from_queue(self):
        (self.repo / "offline").touch()
        proc, events = self.run_dispatch()
        self.assertNotEqual(proc.returncode, 0)
        self.assertEqual(events[-1]["event"], "error")
        marker = self.repo / "factory" / "jobs" / ".dispatch" / "10.json"
        old = json.loads(marker.read_text())
        sha = self.ref(10)
        self.assertFalse(list(marker.parent.parent.glob("*/job.json")))
        (self.repo / "offline").unlink()
        self.configure(self.repo, [])
        proc, events = self.run_dispatch()
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual((events[0]["job_id"], events[0]["claim_sha"]), (old["job"], sha))
        self.assertFalse(marker.exists())
        self.assertEqual(self.ref(10), sha)

    def test_uncertain_handoff_in_reserved_final_slot_never_replayed_or_reported_idle(self):
        proc, events = self.run_dispatch(self.repo, LOSE_HANDOFF="1")
        self.assertEqual((proc.returncode, events), (73, []))
        sha = self.ref(10)
        proc, events = self.run_dispatch()
        self.assertNotEqual(proc.returncode, 0)
        self.assertEqual([e["event"] for e in events], ["error"])
        self.assertIn("already authorized", events[-1]["reason"])
        self.assertEqual(self.ref(10), sha)
        self.assertEqual((self.repo / "scans").read_text().count("scan"), 1)

    def test_existing_unresolved_direct_start_is_not_replaced_by_a_new_dispatch_budget(self):
        (self.repo / "offline").touch()
        direct = subprocess.run([sys.executable, self.repo / "factory" / "bin" / "job", "--repo", self.repo,
                                 "init", "direct", "--title", "manual", "--issue", "10"], capture_output=True,
                                text=True, env=self.env, timeout=30)
        self.assertNotEqual(direct.returncode, 0)
        sha = self.ref(10)
        proc, events = self.run_dispatch()
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("existing local attempt direct", events[-1]["reason"])
        self.assertEqual(self.ref(10), sha)
        self.assertFalse(list((self.repo / "factory" / "jobs" / ".dispatch").glob("*.json")))

    def test_bad_listing_never_admits_partial_work_or_reports_idle(self):
        (self.repo / "tickets.json").write_text('[{"number":10,"title":"ok"}, {"number":false}]')
        proc, events = self.run_dispatch()
        self.assertNotEqual(proc.returncode, 0)
        self.assertEqual([e["event"] for e in events], ["error"])
        self.assertEqual(self.git(self.origin, "for-each-ref", "--format=%(refname)", "refs/heads/factory-claims"), "")
        self.assertFalse(list((self.repo / "factory" / "jobs").glob("*/job.json")))


if __name__ == "__main__":
    unittest.main()
