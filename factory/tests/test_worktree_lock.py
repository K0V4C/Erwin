import json
import os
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
from factory_lib import capacity_lock


class WorktreeLockTests(unittest.TestCase):
    def setUp(self):
        env = patch.dict(os.environ, clean_git_env(), clear=True)
        env.start()
        self.addCleanup(env.stop)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.repo = init_temp_repo(Path(tmp.name))
        (self.repo / "factory" / "config.local.json").write_text(
            json.dumps({"parallel_worktrees": {"max_concurrent": 1}}), encoding="utf-8"
        )

    def worktree(self, *args):
        return subprocess.run([sys.executable, str(BIN_DIR / "worktree"), "--repo", str(self.repo),
                               *args], env=clean_git_env(), text=True, capture_output=True, timeout=15)

    def test_simultaneous_last_slot_and_retryable_dirty_removal(self):
        ready = threading.Barrier(2)

        def create(name):
            ready.wait(timeout=5)
            return self.worktree("create", name)

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(create, ("first", "second")))
        winners = [json.loads(r.stdout) for r in results if r.returncode == 0]
        self.assertEqual(len(winners), 1, [r.stderr for r in results])
        self.assertIn("worktree limit", next(r.stderr for r in results if r.returncode))
        tree = Path(winners[0]["path"])
        dirty = tree / "untracked"
        dirty.touch()
        self.assertNotEqual(self.worktree("remove", tree.name).returncode, 0)
        self.assertTrue(dirty.exists())
        self.assertEqual(json.loads(self.worktree("slots").stdout)["available_slots"], 0)
        dirty.unlink()
        for _ in range(2):
            removed = self.worktree("remove", tree.name)
            self.assertEqual(removed.returncode, 0, removed.stderr)
        self.assertEqual(json.loads(self.worktree("slots").stdout)["available_slots"], 1)

    def test_process_death_releases_shared_linked_checkout_lock(self):
        linked = self.repo.parent / "other"
        subprocess.run(["git", "-C", str(self.repo), "worktree", "add", "--detach", str(linked)],
                       env=clean_git_env(), capture_output=True, check=True, timeout=15)
        ready = self.repo / "locked"
        with subprocess.Popen([
            sys.executable, "-c",
            "from factory_lib import capacity_lock; import sys,time; from pathlib import Path\n"
            "with capacity_lock(Path(sys.argv[1])): Path(sys.argv[2]).touch(); time.sleep(20)",
            str(linked), str(ready),
        ], cwd=BIN_DIR, env=clean_git_env()) as holder:
            try:
                deadline = time.monotonic() + 8
                while not ready.exists() and time.monotonic() < deadline and holder.poll() is None:
                    time.sleep(0.02)
                self.assertTrue(ready.exists())
                with self.assertRaisesRegex(SystemExit, "Timed out waiting"):
                    with capacity_lock(self.repo, timeout=0.1):
                        self.fail("main and linked checkouts acquired the same lock simultaneously")
            finally:
                if holder.poll() is None:
                    holder.kill()
                    holder.wait(timeout=5)
        result = self.worktree("create", "after-death")
        self.assertEqual(result.returncode, 0, result.stderr)


if __name__ == "__main__":
    unittest.main()
