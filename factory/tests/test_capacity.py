import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from test_factory import BIN_DIR, clean_git_env

sys.path.insert(0, str(BIN_DIR))
from factory_lib import capacity_lock, capacity_snapshot, require_capacity


class CapacityTests(unittest.TestCase):
    def setUp(self):
        env = patch.dict(os.environ, clean_git_env(), clear=True)
        env.start()
        self.addCleanup(env.stop)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.repo = Path(tmp.name) / "repo"
        self.repo.mkdir()
        self.git("init", "-b", "main")
        self.cfg = {"concurrency": 2, "parallel_worktrees": {"max_concurrent": 1}}
        factory = self.repo / "factory"
        factory.mkdir()
        (factory / "config.json").write_text(json.dumps(self.cfg), encoding="utf-8")
        self.git("add", "factory/config.json")
        self.git("-c", "user.name=Test", "-c", "user.email=t@example.com", "commit", "-m", "init")

    def git(self, *args):
        subprocess.run(["git", "-C", str(self.repo), *args], env=clean_git_env(),
                       capture_output=True, check=True, timeout=15)

    def worktree(self, *args, repo=None):
        return subprocess.run([sys.executable, str(BIN_DIR / "worktree"), "--repo", str(repo or self.repo),
                               *args], env=clean_git_env(), text=True, capture_output=True, timeout=15)

    def test_admission_reserves_capacity_pause_and_resume_use_real_tree(self):
        tree = self.repo.parent / "Erwin-worktrees" / "owner"
        job = self.repo / "factory" / "jobs" / "owner" / "job.json"
        job.parent.mkdir(parents=True)

        def stage(name, **updates):
            job.write_text(json.dumps({"id": "owner", "stage": name, "issue": 3,
                                       "worktree": str(tree), **updates}), encoding="utf-8")

        stage("intake")
        self.assertFalse(tree.exists())
        self.assertNotEqual(self.worktree("create", "owner").returncode, 0)
        self.assertNotEqual(self.worktree("create", "other").returncode, 0)
        stage("build")
        result = self.worktree("create", "owner")
        self.assertEqual(result.returncode, 0, result.stderr)
        stage("spec-approval")
        with capacity_lock(self.repo):
            slots = capacity_snapshot(self.repo, self.cfg)
            self.assertEqual(slots["active_count"], 0)
            self.assertEqual(slots["available_slots"], 0)
            with self.assertRaisesRegex(SystemExit, "worktree limit"):
                require_capacity(self.repo, self.cfg, "other")
            require_capacity(self.repo, self.cfg, "owner")
        stage("merged")
        self.assertEqual(self.worktree("remove", "owner").returncode, 0)
        # Simulate a crash after git worktree remove, before the job records completion.
        linked = self.repo.parent / "other-checkout"
        self.git("worktree", "add", "--detach", str(linked))
        with capacity_lock(linked), self.assertRaisesRegex(SystemExit, "Another checkout"):
            require_capacity(linked, self.cfg, "owner")
        contender = self.worktree("create", "owner", "--ignore-limit", repo=linked)
        self.assertIn("Another checkout", contender.stderr)
        self.assertFalse(tree.exists())
        stage("merged", teardown="done")
        self.assertEqual(capacity_snapshot(self.repo, self.cfg)["available_slots"], 1)
        contender = self.worktree("create", "owner", repo=linked)
        self.assertEqual(contender.returncode, 0, contender.stderr)

    def test_compute_limit_is_independent_of_existing_tree_on_resume(self):
        cfg = {"concurrency": 1, "parallel_worktrees": {"max_concurrent": 3}}
        root = self.repo / "factory" / "jobs"

        def stage(job_id, name):
            folder = root / job_id
            folder.mkdir(parents=True, exist_ok=True)
            (folder / "job.json").write_text(json.dumps({
                "id": job_id, "stage": name, "issue": 4,
                "worktree": str(self.repo.parent / "Erwin-worktrees" / job_id),
            }), encoding="utf-8")

        stage("paused", "spec-approval")
        stage("running", "intake")
        with capacity_lock(self.repo):
            with self.assertRaisesRegex(SystemExit, "compute limit"):
                require_capacity(self.repo, cfg, "paused")
            stage("running", "needs-human")
            require_capacity(self.repo, cfg, "paused")


if __name__ == "__main__":
    unittest.main()
