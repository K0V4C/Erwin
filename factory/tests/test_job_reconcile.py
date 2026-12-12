import json
import os
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

TESTS_DIR = Path(__file__).resolve().parent
if str(TESTS_DIR) not in sys.path:
    sys.path.insert(0, str(TESTS_DIR))

from test_factory import clean_git_env, init_temp_repo, run_script


def _setup_repo_with_origin(root: Path) -> tuple[Path, Path]:
    repo = init_temp_repo(root)
    origin = root / "origin.git"
    env = clean_git_env()
    subprocess.run(["git", "init", "--bare", str(origin)], check=True, capture_output=True, env=env)
    subprocess.run(["git", "-C", str(repo), "remote", "add", "origin", str(origin)], check=True, env=env)
    subprocess.run(["git", "-C", str(repo), "push", "-u", "origin", "main"], check=True, capture_output=True, env=env)
    # Rewrite GitHub URL to local bare origin so issue_claim.endpoint() accepts it.
    subprocess.run(
        ["git", "-C", str(repo), "config", f"url.{origin}.insteadOf", "https://github.com/K0V4C/Erwin.git"],
        check=True,
        env=env,
    )
    return repo, origin


def _write_fake_gh(bin_dir: Path, prs_payload: list[dict]) -> None:
    bin_dir.mkdir(parents=True, exist_ok=True)
    payload_file = bin_dir / "prs.json"
    payload_file.write_text(json.dumps(prs_payload), encoding="utf-8")
    gh_path = bin_dir / "gh"
    gh_path.write_text(
        f"""#!/usr/bin/env python3
import json, sys
from pathlib import Path
args = sys.argv[1:]
data = json.loads(Path({str(payload_file)!r}).read_text(encoding="utf-8"))
if args[:2] == ["pr", "list"]:
    print(json.dumps(data))
    sys.exit(0)
if args[:2] == ["pr", "view"]:
    num = int(args[2])
    for item in data:
        if item.get("number") == num:
            print(json.dumps(item))
            sys.exit(0)
    sys.exit(1)
sys.exit(1)
""",
        encoding="utf-8",
    )
    gh_path.chmod(gh_path.stat().st_mode | stat.S_IEXEC)


def _write_job(repo: Path, data: dict) -> Path:
    jdir = repo / "factory" / "jobs" / data["id"]
    jdir.mkdir(parents=True, exist_ok=True)
    jf = jdir / "job.json"
    jf.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    return jf


class TestJobReconcile(unittest.TestCase):
    def test_reconcile_github_merged_pr_legacy_job_without_claim(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            repo, _ = _setup_repo_with_origin(root)
            merge_sha = "a" * 40
            merged_at = "2026-04-16T15:30:00Z"

            _write_job(
                repo,
                {
                    "id": "add-ponytail-skill",
                    "title": "Add Ponytail skill",
                    "issue": 46,
                    "stage": "needs-human",
                    "round": 1,
                    "branch": "factory/add-ponytail-skill",
                    "worktree": str(root / "wt" / "add-ponytail-skill"),
                    "pr_url": None,
                    "pr_number": None,
                    "created_at": "2026-04-16T14:00:00+00:00",
                    "updated_at": "2026-04-16T14:30:00+00:00",
                    "stage_spans": [
                        {
                            "stage": "build",
                            "round": 1,
                            "started_at": "2026-04-16T14:00:00+00:00",
                            "ended_at": "2026-04-16T14:20:00+00:00",
                        },
                        {
                            "stage": "needs-human",
                            "round": 1,
                            "started_at": "2026-04-16T14:20:00+00:00",
                            "ended_at": None,
                        },
                    ],
                    "history": [{"at": "2026-04-16T14:20:00+00:00", "stage": "needs-human", "round": 1, "note": "escalated"}],
                },
            )

            fake_bin = root / "fake-bin"
            _write_fake_gh(
                fake_bin,
                [
                    {
                        "number": 50,
                        "url": "https://github.com/K0V4C/Erwin/pull/50",
                        "state": "MERGED",
                        "mergedAt": merged_at,
                        "mergeCommit": {"oid": merge_sha},
                        "headRefName": "factory/add-ponytail-skill",
                        "baseRefName": "main",
                        "body": "Closes #46",
                    }
                ],
            )
            env = {"PATH": f"{fake_bin}{os.pathsep}{os.environ.get('PATH', '')}"}
            res = run_script("job", "--repo", str(repo), "reconcile", env=env)
            self.assertEqual(res.returncode, 0, res.stderr)
            out = json.loads(res.stdout)

            self.assertEqual(len(out["reconciled"]), 1)
            self.assertEqual(out["reconciled"][0]["id"], "add-ponytail-skill")
            self.assertEqual(out["reconciled"][0]["source"], "github_pr")

            updated = json.loads((repo / "factory" / "jobs" / "add-ponytail-skill" / "job.json").read_text(encoding="utf-8"))
            self.assertEqual(updated["stage"], "merged")
            self.assertEqual(updated["merge_sha"], merge_sha)
            self.assertEqual(updated["pr_number"], 50)
            self.assertEqual(updated["pr_url"], "https://github.com/K0V4C/Erwin/pull/50")
            self.assertEqual(updated["stage_spans"][-1]["ended_at"], merged_at)
            self.assertEqual(updated["history"][-1]["stage"], "merged")
            self.assertEqual(updated["history"][-1]["at"], merged_at)

    def test_reconcile_issue_null_and_deleted_claim_jobs(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            repo, _ = _setup_repo_with_origin(root)
            sha_null = "b" * 40
            sha_claim = "c" * 40
            claim_sha = "d" * 40

            # 1) issue: null job
            _write_job(
                repo,
                {
                    "id": "owner-policy",
                    "title": "Owner policy",
                    "issue": None,
                    "stage": "needs-human",
                    "round": 1,
                    "branch": "factory/owner-policy",
                    "worktree": str(root / "wt" / "owner-policy"),
                    "pr_url": None,
                    "pr_number": None,
                    "created_at": "2026-04-16T10:00:00+00:00",
                    "updated_at": "2026-04-16T10:20:00+00:00",
                    "stage_spans": [{"stage": "build", "round": 1, "started_at": "2026-04-16T10:00:00+00:00", "ended_at": None}],
                    "history": [],
                },
            )

            # 2) Claim-backed job whose remote claim ref is already absent/deleted
            claim_ident = {
                "repo": "K0V4C/Erwin",
                "issue": 77,
                "job": "claimed-job",
                "owner": "1" * 32,
                "run": "2" * 32,
                "sha": claim_sha,
                "ref": "refs/heads/factory-claims/issue-77",
            }
            _write_job(
                repo,
                {
                    "id": "claimed-job",
                    "title": "Claimed job",
                    "issue": 77,
                    "claim": claim_ident,
                    "stage": "needs-human",
                    "round": 1,
                    "branch": "factory/claimed-job",
                    "worktree": str(root / "wt" / "claimed-job"),
                    "pr_url": None,
                    "pr_number": 78,
                    "created_at": "2026-04-16T10:00:00+00:00",
                    "updated_at": "2026-04-16T10:20:00+00:00",
                    "stage_spans": [{"stage": "build", "round": 1, "started_at": "2026-04-16T10:00:00+00:00", "ended_at": None}],
                    "history": [],
                },
            )
            import hashlib
            claims_dir = repo / "factory" / "jobs" / ".claims"
            claims_dir.mkdir(parents=True, exist_ok=True)
            wal_path = claims_dir / f"{hashlib.sha256(b'claimed-job').hexdigest()}.json"
            wal_path.write_text(json.dumps({**claim_ident, "phase": "acquired"}), encoding="utf-8")

            fake_bin = root / "fake-bin"
            _write_fake_gh(
                fake_bin,
                [
                    {
                        "number": 60,
                        "url": "https://github.com/K0V4C/Erwin/pull/60",
                        "state": "MERGED",
                        "mergedAt": "2026-04-16T11:00:00Z",
                        "mergeCommit": {"oid": sha_null},
                        "headRefName": "factory/owner-policy",
                        "baseRefName": "main",
                        "body": "",
                    },
                    {
                        "number": 78,
                        "url": "https://github.com/K0V4C/Erwin/pull/78",
                        "state": "MERGED",
                        "mergedAt": "2026-04-16T11:05:00Z",
                        "mergeCommit": {"oid": sha_claim},
                        "headRefName": "factory/claimed-job",
                        "baseRefName": "main",
                        "body": "Closes #77",
                    },
                ],
            )
            env = {"PATH": f"{fake_bin}{os.pathsep}{os.environ.get('PATH', '')}"}
            res = run_script("job", "--repo", str(repo), "reconcile", env=env)
            self.assertEqual(res.returncode, 0, res.stderr)
            out = json.loads(res.stdout)
            self.assertEqual(sorted(r["id"] for r in out["reconciled"]), ["claimed-job", "owner-policy"])

            wal_after = json.loads(wal_path.read_text(encoding="utf-8"))
            self.assertEqual(wal_after["phase"], "released")

    def test_reconcile_does_not_mutate_open_pr_or_spec_approval_fresh_branch(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            repo, _ = _setup_repo_with_origin(root)
            env_git = clean_git_env()
            subprocess.run(["git", "-C", str(repo), "branch", "factory/fresh-spec", "main"], check=True, env=env_git)

            _write_job(
                repo,
                {
                    "id": "active-pr",
                    "title": "Open PR job",
                    "issue": None,
                    "stage": "review",
                    "round": 1,
                    "branch": "factory/active-pr",
                    "worktree": str(root / "wt" / "active-pr"),
                    "pr_url": "https://github.com/K0V4C/Erwin/pull/90",
                    "pr_number": 90,
                    "created_at": "2026-04-16T10:00:00+00:00",
                    "updated_at": "2026-04-16T10:10:00+00:00",
                    "stage_spans": [{"stage": "review", "round": 1, "started_at": "2026-04-16T10:00:00+00:00", "ended_at": None}],
                    "history": [],
                },
            )
            _write_job(
                repo,
                {
                    "id": "fresh-spec",
                    "title": "Fresh spec approval",
                    "issue": None,
                    "stage": "spec-approval",
                    "round": 1,
                    "branch": "factory/fresh-spec",
                    "worktree": str(root / "wt" / "fresh-spec"),
                    "pr_url": None,
                    "pr_number": None,
                    "created_at": "2026-04-16T10:00:00+00:00",
                    "updated_at": "2026-04-16T10:10:00+00:00",
                    "stage_spans": [],
                    "history": [],
                },
            )

            fake_bin = root / "fake-bin"
            _write_fake_gh(
                fake_bin,
                [
                    {
                        "number": 90,
                        "url": "https://github.com/K0V4C/Erwin/pull/90",
                        "state": "OPEN",
                        "mergedAt": None,
                        "mergeCommit": None,
                        "headRefName": "factory/active-pr",
                        "baseRefName": "main",
                        "body": "",
                    }
                ],
            )
            env = {"PATH": f"{fake_bin}{os.pathsep}{os.environ.get('PATH', '')}"}
            res = run_script("job", "--repo", str(repo), "reconcile", env=env)
            self.assertEqual(res.returncode, 0, res.stderr)
            out = json.loads(res.stdout)
            self.assertEqual(out["reconciled"], [])

            j_active = json.loads((repo / "factory" / "jobs" / "active-pr" / "job.json").read_text(encoding="utf-8"))
            j_spec = json.loads((repo / "factory" / "jobs" / "fresh-spec" / "job.json").read_text(encoding="utf-8"))
            self.assertEqual(j_active["stage"], "review")
            self.assertEqual(j_spec["stage"], "spec-approval")

    def test_reconcile_offline_git_merge_commit_and_squash_fallback(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            repo, _ = _setup_repo_with_origin(root)
            env_git = clean_git_env()

            # 1) Real merge commit for job-a
            subprocess.run(["git", "-C", str(repo), "checkout", "-b", "factory/job-a"], check=True, capture_output=True, env=env_git)
            (repo / "a.txt").write_text("hello\n", encoding="utf-8")
            subprocess.run(["git", "-C", str(repo), "add", "a.txt"], check=True, env=env_git)
            subprocess.run(["git", "-C", str(repo), "commit", "-m", "feat: job a"], check=True, capture_output=True, env=env_git)
            subprocess.run(["git", "-C", str(repo), "checkout", "main"], check=True, capture_output=True, env=env_git)
            subprocess.run(
                [
                    "git", "-C", str(repo), "merge", "--no-ff", "factory/job-a",
                    "-m", "Merge pull request #77 from K0V4C/factory/job-a",
                ],
                check=True,
                capture_output=True,
                env=env_git,
            )

            # 2) Real squash commit for job-b
            (repo / "b.txt").write_text("world\n", encoding="utf-8")
            subprocess.run(["git", "-C", str(repo), "add", "b.txt"], check=True, env=env_git)
            subprocess.run(["git", "-C", str(repo), "commit", "-m", "feat: foo (#78)"], check=True, capture_output=True, env=env_git)
            subprocess.run(["git", "-C", str(repo), "push", "origin", "main"], check=True, capture_output=True, env=env_git)

            _write_job(
                repo,
                {
                    "id": "job-a",
                    "title": "Job A",
                    "issue": None,
                    "stage": "needs-human",
                    "round": 1,
                    "branch": "factory/job-a",
                    "worktree": str(root / "wt" / "job-a"),
                    "pr_url": None,
                    "pr_number": None,
                    "created_at": "2020-01-01T00:00:00+00:00",
                    "updated_at": "2020-01-01T01:00:00+00:00",
                    "stage_spans": [{"stage": "build", "round": 1, "started_at": "2020-01-01T00:00:00+00:00", "ended_at": None}],
                    "history": [],
                },
            )
            _write_job(
                repo,
                {
                    "id": "job-b",
                    "title": "Job B",
                    "issue": None,
                    "stage": "needs-human",
                    "round": 1,
                    "branch": "factory/job-b",
                    "worktree": str(root / "wt" / "job-b"),
                    "pr_url": None,
                    "pr_number": 78,
                    "created_at": "2020-01-01T00:00:00+00:00",
                    "updated_at": "2020-01-01T01:00:00+00:00",
                    "stage_spans": [{"stage": "build", "round": 1, "started_at": "2020-01-01T00:00:00+00:00", "ended_at": None}],
                    "history": [],
                },
            )

            # Isolate PATH to a directory containing only `git` so `gh` is absent and tokens are unset.
            only_git = root / "only-git"
            only_git.mkdir()
            real_git = subprocess.check_output(["which", "git"], text=True).strip()
            (only_git / "git").symlink_to(real_git)
            env_no_gh = {"PATH": str(only_git), "GH_TOKEN": "", "GITHUB_TOKEN": ""}
            res = run_script("job", "--repo", str(repo), "reconcile", env=env_no_gh)
            self.assertEqual(res.returncode, 0, res.stderr)
            out = json.loads(res.stdout)
            self.assertTrue(out["offline_fallback"])
            self.assertEqual(sorted(r["id"] for r in out["reconciled"]), ["job-a", "job-b"])
            by_id = {r["id"]: r for r in out["reconciled"]}
            self.assertEqual(by_id["job-a"]["source"], "git_merge")
            self.assertEqual(by_id["job-a"]["pr_number"], 77)
            self.assertEqual(by_id["job-b"]["source"], "git_squash")

            # Also verify explicit --offline flag exits 0 with offline_fallback=False.
            res_off = run_script("job", "--repo", str(repo), "reconcile", "--offline", env=env_no_gh)
            self.assertEqual(res_off.returncode, 0, res_off.stderr)
            out_off = json.loads(res_off.stdout)
            self.assertFalse(out_off["offline_fallback"])
            self.assertEqual(out_off["reconciled"], [])

    def test_reconcile_dry_run_makes_no_mutations(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            repo, _ = _setup_repo_with_origin(root)
            jf = _write_job(
                repo,
                {
                    "id": "dry-job",
                    "title": "Dry run",
                    "issue": None,
                    "stage": "needs-human",
                    "round": 1,
                    "branch": "factory/dry-job",
                    "worktree": str(root / "wt" / "dry-job"),
                    "pr_url": None,
                    "pr_number": None,
                    "created_at": "2026-04-16T10:00:00+00:00",
                    "updated_at": "2026-04-16T10:10:00+00:00",
                    "stage_spans": [{"stage": "build", "round": 1, "started_at": "2026-04-16T10:00:00+00:00", "ended_at": None}],
                    "history": [],
                },
            )
            before_text = jf.read_text(encoding="utf-8")

            fake_bin = root / "fake-bin"
            _write_fake_gh(
                fake_bin,
                [
                    {
                        "number": 88,
                        "url": "https://github.com/K0V4C/Erwin/pull/88",
                        "state": "MERGED",
                        "mergedAt": "2026-04-16T12:00:00Z",
                        "mergeCommit": {"oid": "e" * 40},
                        "headRefName": "factory/dry-job",
                        "baseRefName": "main",
                        "body": "",
                    }
                ],
            )
            env = {"PATH": f"{fake_bin}{os.pathsep}{os.environ.get('PATH', '')}"}
            res = run_script("job", "--repo", str(repo), "reconcile", "--dry-run", env=env)
            self.assertEqual(res.returncode, 0, res.stderr)
            out = json.loads(res.stdout)
            self.assertTrue(out["dry_run"])
            self.assertEqual(len(out["reconciled"]), 1)
            self.assertEqual(jf.read_text(encoding="utf-8"), before_text)


if __name__ == "__main__":
    unittest.main()
