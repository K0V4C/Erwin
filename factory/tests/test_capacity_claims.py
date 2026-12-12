import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

from test_factory import BIN_DIR, clean_git_env, init_temp_repo

sys.path.insert(0, str(BIN_DIR))
from factory_lib import capacity_lock, capacity_snapshot, load_config


PRE_RECEIVE_HOOK = (
    b"#!/bin/sh\n"
    b"while IFS= read -r line; do\n"
    b"  printf '%s\\n' \"$line\" >> claim-writes.log\n"
    b"done\n"
)

SERVICE = """\
import json, sys
from pathlib import Path

repo = Path(sys.argv[2])
cmd, *args = sys.argv[3:]
if cmd == "queue":
    with (repo / "scans").open("a", encoding="utf-8") as handle:
        handle.write("scan\\n")
    print((repo / "tickets.json").read_text(encoding="utf-8"))
elif cmd == "eligible":
    print("false" if (repo / f"stale-{args[0]}").exists() else "true")
elif cmd == "parked":
    print("true" if (repo / f"parked-{args[0]}").exists() else "false")
elif cmd == "disposition":
    number = args[0]
    disposed = (repo / f"disposed-{number}").exists() or (repo / f"parked-{number}").exists()
    print("true" if disposed else "false")
elif cmd == "label":
    with (repo / "label-calls").open("a", encoding="utf-8") as handle:
        handle.write(" ".join(args) + "\\n")
    if "--add" in args and "factory:parked" in args:
        (repo / f"parked-{args[0]}").write_text("1", encoding="utf-8")
    print("true")
elif cmd == "unpark":
    job_id = args[0]
    with (repo / "unpark-calls").open("a", encoding="utf-8") as handle:
        handle.write(job_id + "\\n")
    job_path = repo / "factory" / "jobs" / job_id / "job.json"
    if job_path.is_file():
        issue = json.loads(job_path.read_text(encoding="utf-8")).get("issue")
        if issue is not None:
            (repo / f"parked-{issue}").unlink(missing_ok=True)
    print("true")
else:
    sys.exit("unexpected service command: " + cmd)
"""

WRAPPER = """\
import os, runpy, sys, time
from pathlib import Path

bin_dir = Path.cwd() / "factory" / "bin"
sys.path.insert(0, str(bin_dir))
module = runpy.run_path(str(bin_dir / "dispatch"))
namespace = module["main"].__globals__
invoke = namespace["invoke"]


def hooked(repo, script, *args):
    reply = invoke(repo, script, *args)
    if script == "github" and args and args[0] == "queue" and "AFTER_QUEUE_READY" in os.environ:
        Path(os.environ["AFTER_QUEUE_READY"]).touch()
        release = Path(os.environ["AFTER_QUEUE_RELEASE"])
        deadline = time.monotonic() + 15
        while not release.exists():
            if time.monotonic() >= deadline:
                raise RuntimeError("after-queue barrier timed out")
            time.sleep(0.02)
    if script == "job" and args and args[0] == "init" and reply.returncode == 0 and os.environ.get("CRASH_AFTER_INIT"):
        os._exit(73)
    return reply


namespace["invoke"] = hooked
module["main"]()
"""


class OfflineClaimFixture:
    def __init__(self, root: Path):
        self.root = root
        base_env = {k: v for k, v in clean_git_env().items() if not k.startswith("GIT_")}
        self.env = {
            **base_env,
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_ALLOW_PROTOCOL": "file",
            "GIT_TERMINAL_PROMPT": "0",
        }
        with patch.dict(os.environ, self.env, clear=True):
            self.repo = init_temp_repo(self.root)
        shutil.copy2(BIN_DIR / "dispatch", self.repo / "factory" / "bin" / "dispatch")
        (self.repo / "factory" / "bin" / "github").write_text(SERVICE, encoding="utf-8")
        self.git(self.repo, "add", "factory/bin")
        self.git(self.repo, "commit", "-m", "test: offline dispatch and github stub")
        self.origin = self.root / "origin.git"
        self.git(self.root, "clone", "--bare", str(self.repo), str(self.origin))
        hook = self.origin / "hooks" / "pre-receive"
        hook.write_bytes(PRE_RECEIVE_HOOK)
        hook.chmod(0o755)
        self.remote = "https://github.com/K0V4C/Erwin.git"
        self.git(self.repo, "remote", "add", "origin", self.remote)
        self.env.update(
            GIT_CONFIG_COUNT="1",
            GIT_CONFIG_KEY_0=f"url.{self.origin.as_uri()}.insteadOf",
            GIT_CONFIG_VALUE_0=self.remote,
        )
        self.trees = self.root / "trees"
        self.configure(self.repo, [10, 11], concurrency=1, worktree_limit=1, worktree_root=self.trees)

    def git(self, repo: Path, *args: str) -> str:
        return subprocess.check_output(
            ["git", "-C", str(repo), *args],
            env=self.env,
            stderr=subprocess.PIPE,
            text=True,
            timeout=20,
        ).strip()

    def configure(
        self,
        repo: Path,
        numbers: list[int],
        *,
        concurrency: int = 1,
        worktree_limit: int = 1,
        worktree_root: Path | None = None,
    ) -> None:
        tickets = [{"number": n, "title": f"task {n}"} for n in numbers]
        (repo / "tickets.json").write_text(json.dumps(tickets), encoding="utf-8")
        local_cfg = {
            "concurrency": concurrency,
            "parallel_worktrees": {"enabled": True, "max_concurrent": worktree_limit},
            "worktree_root": str(worktree_root or (repo.parent / "trees")),
        }
        (repo / "factory" / "config.local.json").write_text(json.dumps(local_cfg), encoding="utf-8")

    def clone_worker(self, name: str, numbers: list[int], *, concurrency: int = 1, worktree_limit: int = 1) -> Path:
        worker_dir = self.root / name
        worker_dir.mkdir(parents=True)
        clone = worker_dir / "repo"
        self.git(self.root, "clone", "--no-local", str(self.origin), str(clone))
        self.git(clone, "remote", "set-url", "origin", self.remote)
        self.configure(
            clone,
            numbers,
            concurrency=concurrency,
            worktree_limit=worktree_limit,
            worktree_root=worker_dir / "trees",
        )
        return clone

    def claim_writes(self) -> list[tuple[str, str, str]]:
        log = self.origin / "claim-writes.log"
        if not log.is_file():
            return []
        writes = []
        for line in log.read_text(encoding="utf-8").splitlines():
            parts = line.split()
            if len(parts) == 3 and parts[2].startswith("refs/heads/factory-claims/"):
                writes.append((parts[0], parts[1], parts[2]))
        return writes

    def claim_creates(self) -> list[tuple[str, str, str]]:
        return [w for w in self.claim_writes() if set(w[0]) == {"0"}]

    def claim_deletes(self) -> list[tuple[str, str, str]]:
        return [w for w in self.claim_writes() if set(w[1]) == {"0"}]

    def claim_refs(self) -> list[str]:
        out = self.git(self.origin, "for-each-ref", "--format=%(refname)", "refs/heads/factory-claims/")
        return [line for line in out.splitlines() if line]

    def claim_sha(self, number: int) -> str:
        return self.git(self.origin, "show-ref", "--hash", f"refs/heads/factory-claims/issue-{number}")

    def pending_pins(self, repo: Path) -> list[str]:
        out = self.git(repo, "for-each-ref", "--format=%(refname)", "refs/worktree/erwin/pending/")
        return [line for line in out.splitlines() if line]

    def claim_wals(self, repo: Path) -> list[Path]:
        return sorted((repo / "factory" / "jobs" / ".claims").glob("*.json"))

    def dispatch_markers(self, repo: Path) -> list[Path]:
        return sorted((repo / "factory" / "jobs" / ".dispatch").glob("*.json"))

    def job_ids(self, repo: Path) -> set[str]:
        return {path.parent.name for path in (repo / "factory" / "jobs").glob("*/job.json")}

    def worktree_dirs(self, root: Path | None = None) -> set[str]:
        target = root or self.trees
        if not target.exists():
            return set()
        return {entry.name for entry in target.iterdir()}

    def scan_count(self, repo: Path) -> int:
        scans = repo / "scans"
        return scans.read_text(encoding="utf-8").count("scan") if scans.is_file() else 0

    def unpark_count(self, repo: Path) -> int:
        calls = repo / "unpark-calls"
        return len(calls.read_text(encoding="utf-8").splitlines()) if calls.is_file() else 0

    def slots(self, repo: Path) -> dict:
        with patch.dict(os.environ, self.env, clear=True), capacity_lock(repo):
            return capacity_snapshot(repo, load_config(repo))

    def run_job(self, repo: Path, *args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, str(repo / "factory" / "bin" / "job"), "--repo", str(repo), *args],
            cwd=repo,
            env=self.env,
            capture_output=True,
            text=True,
            timeout=40,
        )

    def run_worktree(self, repo: Path, *args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, str(repo / "factory" / "bin" / "worktree"), "--repo", str(repo), *args],
            cwd=repo,
            env=self.env,
            capture_output=True,
            text=True,
            timeout=40,
        )

    def run_dispatch(
        self,
        repo: Path,
        *args: str,
        **extra_env: str,
    ) -> tuple[subprocess.CompletedProcess[str], list[dict]]:
        proc = subprocess.run(
            [sys.executable, "-c", WRAPPER, "--repo", str(repo), *args],
            cwd=repo,
            env={**self.env, **extra_env},
            capture_output=True,
            text=True,
            timeout=40,
        )
        events = [json.loads(line) for line in proc.stdout.splitlines() if line.strip()]
        return proc, events


class CapacityClaimTests(unittest.TestCase):
    def make_fixture(self) -> OfflineClaimFixture:
        area = tempfile.TemporaryDirectory(prefix="erwin-cap-claims-")
        self.addCleanup(area.cleanup)
        return OfflineClaimFixture(Path(area.name))

    def test_pre_receive_hook_records_real_claim_creates_and_deletes(self):
        fx = self.make_fixture()
        init = fx.run_job(fx.repo, "init", "hook-check", "--title", "hook check", "--issue", "10")
        self.assertEqual(init.returncode, 0, init.stderr)
        sha = fx.claim_sha(10)
        creates = fx.claim_creates()
        self.assertEqual(len(creates), 1)
        self.assertEqual(creates[0][1:], (sha, "refs/heads/factory-claims/issue-10"))
        self.assertEqual(fx.claim_deletes(), [])

        (fx.repo / "disposed-10").write_text("1", encoding="utf-8")
        reject = fx.run_job(fx.repo, "transition", "hook-check", "rejected")
        self.assertEqual(reject.returncode, 0, reject.stderr)
        deletes = fx.claim_deletes()
        self.assertEqual(len(deletes), 1)
        self.assertEqual((deletes[0][0], deletes[0][2]), (sha, "refs/heads/factory-claims/issue-10"))
        self.assertEqual(fx.claim_refs(), [])

    def test_full_capacity_dispatch_exits_no_slot_with_zero_claim_writes(self):
        scenarios = [
            "standalone-worktree",
            "paused-spec-approval",
            "reserved-intake",
            "retiring-pending-teardown",
            "compute-cap",
        ]
        for scenario in scenarios:
            with self.subTest(scenario=scenario):
                fx = self.make_fixture()
                if scenario == "standalone-worktree":
                    fx.configure(fx.repo, [11, 12], concurrency=2, worktree_limit=1, worktree_root=fx.trees)
                    res = fx.run_worktree(fx.repo, "create", "occupied-slot")
                    self.assertEqual(res.returncode, 0, res.stderr)
                    self.assertEqual(fx.claim_writes(), [])
                elif scenario == "paused-spec-approval":
                    fx.configure(fx.repo, [11, 12], concurrency=2, worktree_limit=1, worktree_root=fx.trees)
                    self.assertEqual(
                        fx.run_job(fx.repo, "init", "owner", "--title", "task 10", "--issue", "10").returncode, 0
                    )
                    self.assertEqual(fx.run_job(fx.repo, "transition", "owner", "spec").returncode, 0)
                    self.assertEqual(fx.run_worktree(fx.repo, "create", "owner").returncode, 0)
                    self.assertEqual(fx.run_job(fx.repo, "transition", "owner", "spec-approval").returncode, 0)
                    self.assertEqual(len(fx.claim_creates()), 1)
                elif scenario == "reserved-intake":
                    fx.configure(fx.repo, [11, 12], concurrency=2, worktree_limit=1, worktree_root=fx.trees)
                    self.assertEqual(
                        fx.run_job(fx.repo, "init", "owner", "--title", "task 10", "--issue", "10").returncode, 0
                    )
                    self.assertFalse((fx.trees / "owner").exists())
                    self.assertEqual(len(fx.claim_creates()), 1)
                elif scenario == "retiring-pending-teardown":
                    fx.configure(fx.repo, [11, 12], concurrency=2, worktree_limit=1, worktree_root=fx.trees)
                    self.assertEqual(
                        fx.run_job(fx.repo, "init", "owner", "--title", "task 10", "--issue", "10").returncode, 0
                    )
                    job_path = fx.repo / "factory" / "jobs" / "owner" / "job.json"
                    data = json.loads(job_path.read_text(encoding="utf-8"))
                    data["stage"] = "merged"
                    data["teardown"] = "pending"
                    job_path.write_text(json.dumps(data, indent=2), encoding="utf-8")
                    self.assertFalse((fx.trees / "owner").exists())
                    self.assertEqual(len(fx.claim_creates()), 1)
                else:
                    fx.configure(fx.repo, [11, 12], concurrency=1, worktree_limit=2, worktree_root=fx.trees)
                    self.assertEqual(
                        fx.run_job(fx.repo, "init", "owner", "--title", "task 10", "--issue", "10").returncode, 0
                    )
                    self.assertEqual(len(fx.claim_creates()), 1)

                self.assertEqual(fx.slots(fx.repo)["available_slots"], 0)
                before_writes = fx.claim_writes()
                before_jobs = fx.job_ids(fx.repo)
                before_wals = fx.claim_wals(fx.repo)
                before_pins = fx.pending_pins(fx.repo)
                before_markers = fx.dispatch_markers(fx.repo)
                before_trees = fx.worktree_dirs()

                for argv in ((), ("--limit", "1"), ("--label", "triage"), ("--labeled-only",)):
                    proc, events = fx.run_dispatch(fx.repo, *argv)
                    self.assertEqual(proc.returncode, 0, proc.stderr)
                    self.assertEqual(
                        events,
                        [
                            {
                                "event": "done",
                                "status": "idle",
                                "reason": "no-slot",
                                "started": 0,
                                "busy": 0,
                                "stale": 0,
                            }
                        ],
                    )
                    self.assertEqual(fx.scan_count(fx.repo), 0)
                    self.assertEqual(fx.claim_writes(), before_writes)
                    self.assertEqual(fx.job_ids(fx.repo), before_jobs)
                    self.assertEqual(fx.claim_wals(fx.repo), before_wals)
                    self.assertEqual(fx.pending_pins(fx.repo), before_pins)
                    self.assertEqual(fx.dispatch_markers(fx.repo), before_markers)
                    self.assertEqual(fx.worktree_dirs(), before_trees)

    def test_full_capacity_direct_init_and_requeue_exit_no_slot_with_zero_claim_writes(self):
        for scenario in ("occupied-worktree", "reserved-intake", "compute-cap", "orphan-collision"):
            with self.subTest(scenario=scenario):
                fx = self.make_fixture()
                target_job = "new-job"
                owner_sha = None
                if scenario == "occupied-worktree":
                    fx.configure(fx.repo, [11], concurrency=2, worktree_limit=1, worktree_root=fx.trees)
                    self.assertEqual(fx.run_worktree(fx.repo, "create", "occupied-slot").returncode, 0)
                elif scenario == "reserved-intake":
                    fx.configure(fx.repo, [11], concurrency=2, worktree_limit=1, worktree_root=fx.trees)
                    self.assertEqual(
                        fx.run_job(fx.repo, "init", "owner", "--title", "task 10", "--issue", "10").returncode, 0
                    )
                    owner_sha = fx.claim_sha(10)
                    self.assertEqual(len(fx.claim_creates()), 1)
                elif scenario == "compute-cap":
                    fx.configure(fx.repo, [11], concurrency=1, worktree_limit=2, worktree_root=fx.trees)
                    self.assertEqual(
                        fx.run_job(fx.repo, "init", "owner", "--title", "task 10", "--issue", "10").returncode, 0
                    )
                    owner_sha = fx.claim_sha(10)
                    self.assertEqual(len(fx.claim_creates()), 1)
                else:
                    fx.configure(fx.repo, [11], concurrency=2, worktree_limit=2, worktree_root=fx.trees)
                    target_job = "orphan-slot"
                    self.assertEqual(fx.run_worktree(fx.repo, "create", target_job).returncode, 0)

                before_writes = fx.claim_writes()
                before_jobs = fx.job_ids(fx.repo)
                before_wals = fx.claim_wals(fx.repo)
                before_pins = fx.pending_pins(fx.repo)
                before_trees = fx.worktree_dirs()

                res = fx.run_job(fx.repo, "init", target_job, "--title", "task 11", "--issue", "11")
                self.assertEqual(res.returncode, 22, res.stderr)
                self.assertIn("no-slot:", res.stderr)
                self.assertEqual(fx.claim_writes(), before_writes)
                self.assertEqual(fx.unpark_count(fx.repo), 0)
                self.assertEqual(fx.job_ids(fx.repo), before_jobs)
                self.assertEqual(fx.claim_wals(fx.repo), before_wals)
                self.assertEqual(fx.pending_pins(fx.repo), before_pins)
                self.assertEqual(fx.worktree_dirs(), before_trees)
                if owner_sha:
                    self.assertEqual(fx.claim_sha(10), owner_sha)

        with self.subTest(scenario="requeue-when-full"):
            fx = self.make_fixture()
            fx.configure(fx.repo, [10, 11], concurrency=1, worktree_limit=1, worktree_root=fx.trees)
            self.assertEqual(
                fx.run_job(fx.repo, "init", "old-parked", "--title", "task 11", "--issue", "11").returncode, 0
            )
            park = fx.run_job(fx.repo, "transition", "old-parked", "needs-info", "--worker-stopped")
            self.assertEqual(park.returncode, 0, park.stderr)
            self.assertTrue((fx.repo / "parked-11").is_file())
            self.assertEqual(len(fx.claim_creates()), 1)
            self.assertEqual(len(fx.claim_deletes()), 1)

            self.assertEqual(
                fx.run_job(fx.repo, "init", "blocker", "--title", "task 10", "--issue", "10").returncode, 0
            )
            owner_sha = fx.claim_sha(10)
            self.assertEqual(len(fx.claim_creates()), 2)

            before_writes = fx.claim_writes()
            before_jobs = fx.job_ids(fx.repo)
            before_wals = fx.claim_wals(fx.repo)
            before_pins = fx.pending_pins(fx.repo)
            before_trees = fx.worktree_dirs()

            req = fx.run_job(fx.repo, "requeue", "old-parked", "new-requeue")
            self.assertEqual(req.returncode, 22, req.stderr)
            self.assertIn("no-slot:", req.stderr)
            self.assertEqual(fx.claim_writes(), before_writes)
            self.assertEqual(fx.unpark_count(fx.repo), 0)
            self.assertEqual(fx.job_ids(fx.repo), before_jobs)
            self.assertEqual(fx.claim_wals(fx.repo), before_wals)
            self.assertEqual(fx.pending_pins(fx.repo), before_pins)
            self.assertEqual(fx.worktree_dirs(), before_trees)
            self.assertEqual(fx.claim_sha(10), owner_sha)

    def test_two_local_direct_starts_different_issues_one_slot_at_most_one_claim_write(self):
        for concurrency in (2, 1):
            with self.subTest(mode="same-checkout", concurrency=concurrency):
                fx = self.make_fixture()
                fx.configure(fx.repo, [10, 11], concurrency=concurrency, worktree_limit=1, worktree_root=fx.trees)
                barrier = threading.Barrier(2)

                def start(job_id: str, issue: int):
                    barrier.wait(timeout=15)
                    return job_id, issue, fx.run_job(fx.repo, "init", job_id, "--title", f"task {issue}", "--issue", str(issue))

                with ThreadPoolExecutor(max_workers=2) as pool:
                    futures = [pool.submit(start, "job-10", 10), pool.submit(start, "job-11", 11)]
                    results = [f.result() for f in futures]

                winners = [r for r in results if r[2].returncode == 0]
                losers = [r for r in results if r[2].returncode == 22]
                self.assertEqual(len(winners), 1, results)
                self.assertEqual(len(losers), 1, results)
                win_job, win_issue, _ = winners[0]
                lose_job, lose_issue, lose_proc = losers[0]
                self.assertIn("no-slot:", lose_proc.stderr)
                self.assertEqual(fx.job_ids(fx.repo), {win_job})
                self.assertFalse((fx.repo / "factory" / "jobs" / lose_job / "job.json").exists())
                self.assertEqual(len(fx.claim_wals(fx.repo)), 1)
                self.assertEqual(len(fx.pending_pins(fx.repo)), 1)
                self.assertEqual(fx.worktree_dirs(), set())

                writes = fx.claim_writes()
                self.assertEqual(len(writes), 1, writes)
                self.assertEqual(len(fx.claim_creates()), 1)
                self.assertEqual(fx.claim_deletes(), [])
                self.assertEqual(writes[0][2], f"refs/heads/factory-claims/issue-{win_issue}")
                self.assertFalse(any(w[2].endswith(f"issue-{lose_issue}") for w in writes))

        with self.subTest(mode="main-and-linked-checkout"):
            fx = self.make_fixture()
            fx.configure(fx.repo, [10, 11], concurrency=2, worktree_limit=1, worktree_root=fx.trees)
            linked = fx.root / "linked-checkout"
            fx.git(fx.repo, "worktree", "add", "--detach", str(linked))
            fx.configure(linked, [10, 11], concurrency=2, worktree_limit=1, worktree_root=fx.trees)
            barrier = threading.Barrier(2)

            def start(repo: Path, job_id: str, issue: int):
                barrier.wait(timeout=15)
                return repo, job_id, issue, fx.run_job(repo, "init", job_id, "--title", f"task {issue}", "--issue", str(issue))

            with ThreadPoolExecutor(max_workers=2) as pool:
                futures = [
                    pool.submit(start, fx.repo, "job-10", 10),
                    pool.submit(start, linked, "job-11", 11),
                ]
                results = [f.result() for f in futures]

            winners = [r for r in results if r[3].returncode == 0]
            losers = [r for r in results if r[3].returncode == 22]
            self.assertEqual(len(winners), 1, results)
            self.assertEqual(len(losers), 1, results)
            win_repo, win_job, win_issue, _ = winners[0]
            lose_repo, lose_job, lose_issue, lose_proc = losers[0]
            self.assertIn("no-slot:", lose_proc.stderr)
            self.assertEqual(fx.job_ids(win_repo), {win_job})
            self.assertEqual(fx.job_ids(lose_repo), set())
            self.assertEqual(fx.claim_wals(lose_repo), [])
            self.assertEqual(fx.pending_pins(lose_repo), [])

            writes = fx.claim_writes()
            self.assertEqual(len(writes), 1, writes)
            self.assertEqual(len(fx.claim_creates()), 1)
            self.assertEqual(fx.claim_deletes(), [])
            self.assertEqual(writes[0][2], f"refs/heads/factory-claims/issue-{win_issue}")
            self.assertFalse(any(w[2].endswith(f"issue-{lose_issue}") for w in writes))

    def test_dispatch_and_direct_start_race_different_issues_one_slot_at_most_one_claim_write(self):
        fx = self.make_fixture()
        fx.configure(fx.repo, [10], concurrency=2, worktree_limit=1, worktree_root=fx.trees)
        ready = fx.root / "queue-ready"
        release = fx.root / "queue-release"

        with ThreadPoolExecutor(max_workers=1) as pool:
            dispatch_future = pool.submit(
                fx.run_dispatch,
                fx.repo,
                AFTER_QUEUE_READY=str(ready),
                AFTER_QUEUE_RELEASE=str(release),
            )
            try:
                deadline = time.monotonic() + 15
                while not ready.exists():
                    if dispatch_future.done():
                        proc, evs = dispatch_future.result()
                        self.fail(
                            f"dispatch exited before queue barrier: rc={proc.returncode} err={proc.stderr} events={evs}"
                        )
                    if time.monotonic() >= deadline:
                        self.fail("dispatch did not reach after-queue barrier")
                    time.sleep(0.02)
                direct_proc = fx.run_job(
                    fx.repo,
                    "init",
                    "direct-11",
                    "--title",
                    "task 11",
                    "--issue",
                    "11",
                )
                self.assertEqual(direct_proc.returncode, 0, direct_proc.stderr)
                self.assertEqual(len(fx.claim_writes()), 1)
                self.assertEqual(fx.claim_creates()[0][2], "refs/heads/factory-claims/issue-11")
            finally:
                release.touch()
            dispatch_proc, events = dispatch_future.result()

        self.assertEqual(dispatch_proc.returncode, 0, dispatch_proc.stderr)
        intakes = [e for e in events if e["event"] == "intake"]
        self.assertEqual(intakes, [])
        self.assertEqual(
            events[-1],
            {
                "event": "done",
                "status": "idle",
                "reason": "no-slot",
                "started": 0,
                "busy": 0,
                "stale": 0,
            },
        )
        writes = fx.claim_writes()
        self.assertEqual(len(writes), 1, writes)
        self.assertEqual(len(fx.claim_creates()), 1)
        self.assertEqual(fx.claim_deletes(), [])
        self.assertEqual(writes[0][2], "refs/heads/factory-claims/issue-11")
        self.assertFalse(any(w[2].endswith("issue-10") for w in writes))
        self.assertEqual(fx.job_ids(fx.repo), {"direct-11"})
        self.assertEqual(len(fx.claim_wals(fx.repo)), 1)
        self.assertEqual(len(fx.pending_pins(fx.repo)), 1)
        self.assertEqual(fx.worktree_dirs(), set())

    def test_other_machine_takes_untouched_issue_and_local_admits_after_slot_freed(self):
        fx = self.make_fixture()
        fx.configure(fx.repo, [11, 12], concurrency=1, worktree_limit=1, worktree_root=fx.trees)
        self.assertEqual(
            fx.run_job(fx.repo, "init", "owner-10", "--title", "task 10", "--issue", "10").returncode, 0
        )
        self.assertEqual(fx.run_job(fx.repo, "transition", "owner-10", "spec").returncode, 0)
        wt = fx.run_worktree(fx.repo, "create", "owner-10")
        self.assertEqual(wt.returncode, 0, wt.stderr)
        self.assertEqual(len(fx.claim_creates()), 1)

        proc, events = fx.run_dispatch(fx.repo)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(events[-1]["reason"], "no-slot")
        direct = fx.run_job(fx.repo, "init", "blocked-11", "--title", "task 11", "--issue", "11")
        self.assertEqual(direct.returncode, 22, direct.stderr)
        self.assertIn("no-slot:", direct.stderr)
        self.assertEqual(len(fx.claim_writes()), 1)

        worker_b = fx.clone_worker("worker-b", [11, 12], concurrency=1, worktree_limit=1)
        b_proc, b_events = fx.run_dispatch(worker_b)
        self.assertEqual(b_proc.returncode, 0, b_proc.stderr)
        b_intakes = [e for e in b_events if e["event"] == "intake"]
        self.assertEqual(len(b_intakes), 1)
        self.assertEqual(b_intakes[0]["issue"], 11)
        self.assertEqual(len(fx.claim_creates()), 2)
        self.assertEqual(fx.claim_creates()[1][2], "refs/heads/factory-claims/issue-11")

        (fx.repo / "disposed-10").write_text("1", encoding="utf-8")
        reject = fx.run_job(fx.repo, "transition", "owner-10", "rejected")
        self.assertEqual(reject.returncode, 0, reject.stderr)
        self.assertEqual(len(fx.claim_deletes()), 1)
        self.assertEqual(fx.claim_deletes()[0][2], "refs/heads/factory-claims/issue-10")
        self.assertFalse((fx.trees / "owner-10").exists())
        self.assertEqual(fx.slots(fx.repo)["available_slots"], 1)

        fx.configure(fx.repo, [12], concurrency=1, worktree_limit=1, worktree_root=fx.trees)
        a_proc, a_events = fx.run_dispatch(fx.repo)
        self.assertEqual(a_proc.returncode, 0, a_proc.stderr)
        a_intakes = [e for e in a_events if e["event"] == "intake"]
        self.assertEqual(len(a_intakes), 1)
        self.assertEqual(a_intakes[0]["issue"], 12)
        self.assertEqual(len(fx.claim_creates()), 3)
        self.assertEqual(fx.claim_creates()[2][2], "refs/heads/factory-claims/issue-12")

    def test_full_worker_preserves_existing_claim_and_allows_safe_resume_and_cleanup_without_second_claim(self):
        with self.subTest(mode="direct-reserved-lifecycle-while-full"):
            fx = self.make_fixture()
            fx.configure(fx.repo, [11], concurrency=1, worktree_limit=1, worktree_root=fx.trees)
            init = fx.run_job(fx.repo, "init", "owner", "--title", "task 10", "--issue", "10")
            self.assertEqual(init.returncode, 0, init.stderr)
            sha10 = fx.claim_sha(10)
            self.assertEqual(len(fx.claim_creates()), 1)

            proc, events = fx.run_dispatch(fx.repo)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertEqual(events[-1]["reason"], "no-slot")
            direct = fx.run_job(fx.repo, "init", "other", "--title", "task 11", "--issue", "11")
            self.assertEqual(direct.returncode, 22, direct.stderr)
            self.assertEqual(fx.claim_sha(10), sha10)
            self.assertEqual(len(fx.claim_writes()), 1)

            for cmd in (
                ("job", ("init", "owner", "--title", "task 10", "--issue", "10")),
                ("job", ("resume", "owner")),
                ("job", ("transition", "owner", "spec")),
                ("worktree", ("create", "owner")),
                ("job", ("transition", "owner", "spec-approval")),
                ("job", ("transition", "owner", "build")),
            ):
                runner = fx.run_job if cmd[0] == "job" else fx.run_worktree
                res = runner(fx.repo, *cmd[1])
                self.assertEqual(res.returncode, 0, f"{cmd}: {res.stderr}")
            self.assertEqual(len(fx.claim_writes()), 1)
            self.assertEqual(fx.claim_sha(10), sha10)

            (fx.repo / "disposed-10").write_text("1", encoding="utf-8")
            reject = fx.run_job(fx.repo, "transition", "owner", "rejected")
            self.assertEqual(reject.returncode, 0, reject.stderr)
            self.assertEqual(len(fx.claim_creates()), 1)
            self.assertEqual(len(fx.claim_deletes()), 1)
            self.assertEqual((fx.claim_deletes()[0][0], fx.claim_deletes()[0][2]), (sha10, "refs/heads/factory-claims/issue-10"))
            self.assertEqual(fx.slots(fx.repo)["available_slots"], 1)

        with self.subTest(mode="dispatch-recovers-reserved-final-slot"):
            fx = self.make_fixture()
            fx.configure(fx.repo, [10], concurrency=1, worktree_limit=1, worktree_root=fx.trees)
            crashed, _ = fx.run_dispatch(fx.repo, CRASH_AFTER_INIT="1")
            self.assertEqual(crashed.returncode, 73, crashed.stderr)
            self.assertEqual(len(fx.claim_creates()), 1)
            marker_path = fx.repo / "factory" / "jobs" / ".dispatch" / "10.json"
            self.assertTrue(marker_path.is_file())
            orig_job_id = json.loads(marker_path.read_text(encoding="utf-8"))["job"]
            orig_sha = fx.claim_sha(10)
            job_data = json.loads((fx.repo / "factory" / "jobs" / orig_job_id / "job.json").read_text(encoding="utf-8"))
            self.assertIsNone(job_data.get("dispatch_intent"))
            scans_before = fx.scan_count(fx.repo)

            fx.configure(fx.repo, [10, 11], concurrency=1, worktree_limit=1, worktree_root=fx.trees)
            resumed, events = fx.run_dispatch(fx.repo)
            self.assertEqual(resumed.returncode, 0, resumed.stderr)
            self.assertEqual(fx.scan_count(fx.repo), scans_before)
            intakes = [e for e in events if e["event"] == "intake"]
            self.assertEqual(len(intakes), 1)
            self.assertEqual((intakes[0]["issue"], intakes[0]["job_id"], intakes[0]["claim_sha"]), (10, orig_job_id, orig_sha))
            self.assertEqual(fx.job_ids(fx.repo), {orig_job_id})
            self.assertEqual(len(fx.claim_writes()), 1)

        with self.subTest(mode="parked-needs-info-cleanup-while-full"):
            fx = self.make_fixture()
            fx.configure(fx.repo, [11], concurrency=1, worktree_limit=1, worktree_root=fx.trees)
            init = fx.run_job(fx.repo, "init", "owner", "--title", "task 10", "--issue", "10")
            self.assertEqual(init.returncode, 0, init.stderr)
            sha10 = fx.claim_sha(10)
            self.assertEqual(len(fx.claim_creates()), 1)

            park = fx.run_job(fx.repo, "transition", "owner", "needs-info")
            self.assertNotEqual(park.returncode, 0)
            self.assertEqual(fx.slots(fx.repo)["available_slots"], 0)

            proc, events = fx.run_dispatch(fx.repo)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertEqual(events[-1]["reason"], "no-slot")
            direct = fx.run_job(fx.repo, "init", "other", "--title", "task 11", "--issue", "11")
            self.assertEqual(direct.returncode, 22, direct.stderr)
            self.assertEqual(len(fx.claim_writes()), 1)
            self.assertEqual(fx.claim_sha(10), sha10)

            cleanup = fx.run_job(fx.repo, "cleanup", "owner", "--worker-stopped")
            self.assertEqual(cleanup.returncode, 0, cleanup.stderr)
            self.assertEqual(len(fx.claim_creates()), 1)
            self.assertEqual(len(fx.claim_deletes()), 1)
            self.assertEqual((fx.claim_deletes()[0][0], fx.claim_deletes()[0][2]), (sha10, "refs/heads/factory-claims/issue-10"))
            self.assertEqual(fx.slots(fx.repo)["available_slots"], 1)


if __name__ == "__main__":
    unittest.main()
