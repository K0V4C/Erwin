import hashlib
import http.client
import importlib.machinery
import importlib.util
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

TESTS_DIR = Path(__file__).resolve().parent
REPO_ROOT = TESTS_DIR.parent.parent
if str(TESTS_DIR) not in sys.path:
    sys.path.insert(0, str(TESTS_DIR))
if str(REPO_ROOT / "factory" / "bin") not in sys.path:
    sys.path.insert(0, str(REPO_ROOT / "factory" / "bin"))

from test_factory import clean_git_env, init_temp_repo, run_script


def _load_script_module(name: str):
    path = REPO_ROOT / "factory" / "bin" / name
    loader = importlib.machinery.SourceFileLoader(f"erwin_test_{name}_rec", str(path))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    assert spec is not None
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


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


def _write_fake_gh(
    bin_dir: Path,
    prs_payload: list[dict],
    *,
    list_prs_payload: list[dict] | None = None,
    issues_payload: dict[int, dict] | None = None,
) -> None:
    bin_dir.mkdir(parents=True, exist_ok=True)
    payload_file = bin_dir / "prs.json"
    payload_file.write_text(json.dumps(prs_payload), encoding="utf-8")
    list_file = bin_dir / "prs_list.json"
    list_file.write_text(
        json.dumps(prs_payload if list_prs_payload is None else list_prs_payload),
        encoding="utf-8",
    )
    issues_file = bin_dir / "issues.json"
    issues_file.write_text(
        json.dumps({str(k): v for k, v in (issues_payload or {}).items()}),
        encoding="utf-8",
    )
    script_file = bin_dir / "fake_gh.py"
    script_file.write_text(
        f"""import json, re, sys
from pathlib import Path
args = sys.argv[1:]
data = json.loads(Path({str(payload_file)!r}).read_text(encoding="utf-8"))
list_data = json.loads(Path({str(list_file)!r}).read_text(encoding="utf-8"))
issues = json.loads(Path({str(issues_file)!r}).read_text(encoding="utf-8"))
if args[:2] == ["pr", "list"]:
    base = args[args.index("--base") + 1] if "--base" in args else None
    out = [item for item in list_data if not base or item.get("baseRefName") == base]
    print(json.dumps(out))
    sys.exit(0)
if args[:2] == ["pr", "view"]:
    num = int(args[2])
    for item in data:
        if item.get("number") == num:
            print(json.dumps(item))
            sys.exit(0)
    sys.exit(1)
if args[:1] == ["api"]:
    path = args[-1]
    match = re.search(r"/issues/(\\d+)$", path)
    if match and match.group(1) in issues:
        print(json.dumps(issues[match.group(1)]))
        sys.exit(0)
    sys.exit(1)
sys.exit(1)
""",
        encoding="utf-8",
    )
    if os.name == "nt":
        shim = bin_dir / "gh.cmd"
        shim.write_text(f'@echo off\r\n"{sys.executable}" "{script_file}" %*\r\n', encoding="utf-8")
    else:
        shim = bin_dir / "gh"
        shim.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{script_file}" "$@"\n', encoding="utf-8")
        shim.chmod(shim.stat().st_mode | stat.S_IEXEC)


def _create_remote_claim(
    repo: Path,
    origin: Path,
    job_id: str,
    issue_num: int,
    *,
    owner: str,
    run: str,
    push_remote: bool = True,
    write_wal: bool = True,
) -> tuple[dict, str, Path]:
    env = clean_git_env()
    tree = subprocess.check_output(["git", "-C", str(repo), "mktree"], input="", text=True, env=env).strip()
    meta = {
        "repo": "K0V4C/Erwin",
        "issue": issue_num,
        "job": job_id,
        "owner": owner,
        "run": run,
    }
    sha = subprocess.check_output(
        ["git", "-C", str(repo), "-c", "commit.gpgSign=false", "commit-tree", tree, "-m", json.dumps(meta)],
        text=True,
        env=env,
    ).strip()
    ref = f"refs/heads/factory-claims/issue-{issue_num}"
    if push_remote:
        subprocess.run(
            ["git", "-C", str(repo), "push", "--force", str(origin), f"{sha}:{ref}"],
            check=True,
            capture_output=True,
            env=env,
        )
    claim_ident = {**meta, "sha": sha, "ref": ref}
    claims_dir = repo / "factory" / "jobs" / ".claims"
    claims_dir.mkdir(parents=True, exist_ok=True)
    wal_path = claims_dir / f"{hashlib.sha256(job_id.encode()).hexdigest()}.json"
    if write_wal:
        wal_path.write_text(json.dumps({**claim_ident, "phase": "acquired"}), encoding="utf-8")
    return claim_ident, sha, wal_path


def _remote_claim_sha(origin: Path, issue_num: int) -> str | None:
    ref = f"refs/heads/factory-claims/issue-{issue_num}"
    res = subprocess.run(
        ["git", "--git-dir", str(origin), "show-ref", "--hash", ref],
        text=True,
        capture_output=True,
        check=False,
        env=clean_git_env(),
    )
    return res.stdout.strip() or None if res.returncode == 0 else None


def _write_git_only_dir(bin_dir: Path) -> None:
    bin_dir.mkdir(parents=True, exist_ok=True)
    real_git = shutil.which("git")
    assert real_git, "git must be available on PATH"
    if os.name == "nt":
        shim = bin_dir / "git.cmd"
        shim.write_text(f'@echo off\r\n"{real_git}" %*\r\n', encoding="utf-8")
    else:
        shim = bin_dir / "git"
        shim.write_text(f'#!/bin/sh\nexec "{real_git}" "$@"\n', encoding="utf-8")
        shim.chmod(shim.stat().st_mode | stat.S_IEXEC)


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
            _write_git_only_dir(only_git)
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

    def test_reconcile_rejects_wrong_base_reused_branch_and_conflicting_pr_number(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            repo, _ = _setup_repo_with_origin(root)
            env_git = clean_git_env()

            # Historical merge commit on main from 2025 (predates job created_at in 2026)
            subprocess.run(["git", "-C", str(repo), "checkout", "-b", "factory/reused-branch"], check=True, capture_output=True, env=env_git)
            (repo / "old.txt").write_text("old\n", encoding="utf-8")
            subprocess.run(["git", "-C", str(repo), "add", "old.txt"], check=True, env=env_git)
            old_env = {**env_git, "GIT_AUTHOR_DATE": "2025-01-01T00:00:00Z", "GIT_COMMITTER_DATE": "2025-01-01T00:00:00Z"}
            subprocess.run(["git", "-C", str(repo), "commit", "-m", "feat: old"], check=True, capture_output=True, env=old_env)
            subprocess.run(["git", "-C", str(repo), "checkout", "main"], check=True, capture_output=True, env=env_git)
            subprocess.run(
                ["git", "-C", str(repo), "merge", "--no-ff", "factory/reused-branch", "-m", "Merge pull request #12 from K0V4C/factory/reused-branch"],
                check=True,
                capture_output=True,
                env=old_env,
            )
            subprocess.run(["git", "-C", str(repo), "push", "origin", "main"], check=True, capture_output=True, env=env_git)

            # 1) Wrong baseRefName on recorded PR
            _write_job(
                repo,
                {
                    "id": "wrong-base",
                    "title": "Wrong base",
                    "issue": None,
                    "stage": "needs-human",
                    "round": 1,
                    "branch": "factory/wrong-base",
                    "worktree": str(root / "wt" / "wrong-base"),
                    "pr_url": "https://github.com/K0V4C/Erwin/pull/101",
                    "pr_number": 101,
                    "created_at": "2026-04-16T10:00:00+00:00",
                    "updated_at": "2026-04-16T10:10:00+00:00",
                    "stage_spans": [],
                    "history": [],
                },
            )
            # 2) Conflicting recorded pr_number (#102) when another PR (#103) merged same branch
            _write_job(
                repo,
                {
                    "id": "conflict-pr",
                    "title": "Conflicting PR",
                    "issue": None,
                    "stage": "needs-human",
                    "round": 1,
                    "branch": "factory/conflict-pr",
                    "worktree": str(root / "wt" / "conflict-pr"),
                    "pr_url": "https://github.com/K0V4C/Erwin/pull/102",
                    "pr_number": 102,
                    "created_at": "2026-04-16T10:00:00+00:00",
                    "updated_at": "2026-04-16T10:10:00+00:00",
                    "stage_spans": [],
                    "history": [],
                },
            )
            # 3) Branch-only job whose branch had a historical PR & git merge predating created_at
            _write_job(
                repo,
                {
                    "id": "reused-branch",
                    "title": "Reused branch",
                    "issue": None,
                    "stage": "needs-human",
                    "round": 1,
                    "branch": "factory/reused-branch",
                    "worktree": str(root / "wt" / "reused-branch"),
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
                        "number": 101,
                        "url": "https://github.com/K0V4C/Erwin/pull/101",
                        "state": "MERGED",
                        "mergedAt": "2026-04-16T12:00:00Z",
                        "mergeCommit": {"oid": "1" * 40},
                        "headRefName": "factory/wrong-base",
                        "baseRefName": "release/v1",
                        "body": "",
                    },
                    {
                        "number": 103,
                        "url": "https://github.com/K0V4C/Erwin/pull/103",
                        "state": "MERGED",
                        "mergedAt": "2026-04-16T12:00:00Z",
                        "mergeCommit": {"oid": "2" * 40},
                        "headRefName": "factory/conflict-pr",
                        "baseRefName": "main",
                        "body": "",
                    },
                    {
                        "number": 12,
                        "url": "https://github.com/K0V4C/Erwin/pull/12",
                        "state": "MERGED",
                        "mergedAt": "2025-01-01T00:00:00Z",
                        "mergeCommit": {"oid": "3" * 40},
                        "headRefName": "factory/reused-branch",
                        "baseRefName": "main",
                        "body": "",
                    },
                ],
            )
            env = {"PATH": f"{fake_bin}{os.pathsep}{os.environ.get('PATH', '')}"}
            res = run_script("job", "--repo", str(repo), "reconcile", env=env)
            self.assertEqual(res.returncode, 0, res.stderr)
            out = json.loads(res.stdout)
            self.assertEqual(out["reconciled"], [], out)

            # Also verify _detect_git_merge rejects invalid squash timestamps directly.
            job_mod = _load_script_module("job")
            bad_cache = {
                "initialized": True,
                "base_ref": "origin/main",
                "merges": [],
                "commits": [f"{'f' * 40}\tnot-a-timestamp\tfeat: bad (#200)"],
            }
            proof = job_mod._detect_git_merge(
                repo,
                {"base_branch": "main"},
                {"stage": "needs-human", "branch": "factory/x", "pr_number": 200, "created_at": "2026-04-16T10:00:00+00:00"},
                bad_cache,
                deadline_mono=time.monotonic() + 5.0,
            )
            self.assertIsNone(proof)

    def test_reconcile_managed_merge_deferral_and_claim_cleanup_retry(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            repo, _ = _setup_repo_with_origin(root)
            now_iso = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
            claim_sha = "d" * 40
            claim_ident = {
                "repo": "K0V4C/Erwin",
                "issue": 88,
                "job": "merging-job",
                "owner": "1" * 32,
                "run": "2" * 32,
                "sha": claim_sha,
                "ref": "refs/heads/factory-claims/issue-88",
            }
            _write_job(
                repo,
                {
                    "id": "merging-job",
                    "title": "Managed merge job",
                    "issue": 88,
                    "claim": claim_ident,
                    "stage": "merging",
                    "round": 1,
                    "branch": "factory/merging-job",
                    "worktree": str(root / "wt" / "merging-job"),
                    "pr_url": "https://github.com/K0V4C/Erwin/pull/88",
                    "pr_number": 88,
                    "created_at": "2026-04-16T10:00:00+00:00",
                    "updated_at": now_iso,
                    "stage_spans": [{"stage": "merging", "round": 1, "started_at": now_iso, "ended_at": None}],
                    "history": [],
                },
            )
            claims_dir = repo / "factory" / "jobs" / ".claims"
            claims_dir.mkdir(parents=True, exist_ok=True)
            wal_path = claims_dir / f"{hashlib.sha256(b'merging-job').hexdigest()}.json"
            wal_path.write_text(json.dumps({**claim_ident, "phase": "acquired"}), encoding="utf-8")

            fake_bin = root / "fake-bin"
            _write_fake_gh(
                fake_bin,
                [
                    {
                        "number": 88,
                        "url": "https://github.com/K0V4C/Erwin/pull/88",
                        "state": "MERGED",
                        "mergedAt": now_iso,
                        "mergeCommit": {"oid": "a" * 40},
                        "headRefName": "factory/merging-job",
                        "baseRefName": "main",
                        "body": "Closes #88",
                    }
                ],
            )
            env = {"PATH": f"{fake_bin}{os.pathsep}{os.environ.get('PATH', '')}"}

            # 1) --automatic defers recent merging job
            res_auto = run_script("job", "--repo", str(repo), "reconcile", "--automatic", "--no-release-claims", env=env)
            self.assertEqual(res_auto.returncode, 0, res_auto.stderr)
            out_auto = json.loads(res_auto.stdout)
            self.assertEqual(out_auto["reconciled"], [])
            self.assertEqual(out_auto["skipped"][0]["reason"], "managed_merge_in_progress")

            # 2) Manual reconcile with --no-release-claims transitions to merged and records claim_released=False
            res_man = run_script("job", "--repo", str(repo), "reconcile", "--no-release-claims", env=env)
            self.assertEqual(res_man.returncode, 0, res_man.stderr)
            out_man = json.loads(res_man.stdout)
            self.assertEqual(len(out_man["reconciled"]), 1)
            jdata = json.loads((repo / "factory" / "jobs" / "merging-job" / "job.json").read_text(encoding="utf-8"))
            self.assertEqual(jdata["stage"], "merged")
            self.assertIs(jdata["claim_released"], False)
            self.assertEqual(json.loads(wal_path.read_text(encoding="utf-8"))["phase"], "acquired")

            # 3) Subsequent online reconcile retries claim cleanup on already-merged job
            res_retry = run_script("job", "--repo", str(repo), "reconcile", env=env)
            self.assertEqual(res_retry.returncode, 0, res_retry.stderr)
            out_retry = json.loads(res_retry.stdout)
            self.assertTrue(any(s["reason"] == "claim_released" for s in out_retry["skipped"]), out_retry)
            self.assertEqual(out_retry["claims_released"], ["merging-job"])
            jdata_after = json.loads((repo / "factory" / "jobs" / "merging-job" / "job.json").read_text(encoding="utf-8"))
            self.assertIs(jdata_after["claim_released"], True)
            self.assertEqual(json.loads(wal_path.read_text(encoding="utf-8"))["phase"], "released")

    def test_reconcile_non_blocking_skips_contended_lock_promptly(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            repo, _ = _setup_repo_with_origin(root)
            _write_job(
                repo,
                {
                    "id": "locked-job",
                    "title": "Locked job",
                    "issue": None,
                    "stage": "needs-human",
                    "round": 1,
                    "branch": "factory/locked-job",
                    "worktree": str(root / "wt" / "locked-job"),
                    "pr_url": None,
                    "pr_number": None,
                    "created_at": "2026-04-16T10:00:00+00:00",
                    "updated_at": "2026-04-16T10:10:00+00:00",
                    "stage_spans": [],
                    "history": [],
                },
            )
            import issue_claim

            t0 = time.monotonic()
            with issue_claim.admission_lock(repo, "locked-job"):
                res = run_script(
                    "job", "--repo", str(repo), "reconcile",
                    "--offline", "--no-release-claims", "--automatic", "--non-blocking", "--deadline-seconds", "3",
                )
            elapsed = time.monotonic() - t0
            self.assertEqual(res.returncode, 0, res.stderr)
            self.assertLess(elapsed, 5.0, f"non-blocking reconcile took {elapsed:.2f}s")
            out = json.loads(res.stdout)
            self.assertEqual(out["skipped"][0]["reason"], "managed_merge_in_progress")

    def test_dashboard_reconcile_csrf_body_validation_and_cooldown(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            repo, _ = _setup_repo_with_origin(root)
            _write_job(
                repo,
                {
                    "id": "dash-merge",
                    "title": "Dashboard merge",
                    "issue": None,
                    "stage": "needs-human",
                    "round": 1,
                    "branch": "factory/dash-merge",
                    "worktree": str(root / "wt" / "dash-merge"),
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
                        "number": 91,
                        "url": "https://github.com/K0V4C/Erwin/pull/91",
                        "state": "MERGED",
                        "mergedAt": "2026-04-16T12:00:00Z",
                        "mergeCommit": {"oid": "e" * 40},
                        "headRefName": "factory/dash-merge",
                        "baseRefName": "main",
                        "body": "",
                    }
                ],
            )
            dash_mod = _load_script_module("dashboard")
            server = ThreadingHTTPServer(("127.0.0.1", 0), dash_mod.make_handler(repo, None))
            port = server.server_address[1]
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            old_path = os.environ.get("PATH", "")
            os.environ["PATH"] = f"{fake_bin}{os.pathsep}{old_path}"
            try:
                # 1) Foreign Origin rejected with 403 without reconciling
                conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
                conn.request("POST", "/api/reconcile", headers={"Origin": "https://evil.example", "Content-Length": "0"})
                resp = conn.getresponse()
                resp.read()
                self.assertEqual(resp.status, 403)
                conn.close()

                # 2) Cross-site Sec-Fetch-Site rejected with 403
                conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
                conn.request("POST", "/api/reconcile", headers={"Sec-Fetch-Site": "cross-site", "Content-Length": "0"})
                resp = conn.getresponse()
                resp.read()
                self.assertEqual(resp.status, 403)
                conn.close()

                # 3) Malformed Content-Length rejected with 400
                conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
                conn.request("POST", "/api/reconcile", headers={"Content-Length": "not-a-number"})
                resp = conn.getresponse()
                resp.read()
                self.assertEqual(resp.status, 400)
                conn.close()

                # 4) Non-empty body rejected with 413
                conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
                conn.request("POST", "/api/reconcile", body=b"hello", headers={"Content-Length": "5"})
                resp = conn.getresponse()
                resp.read()
                self.assertEqual(resp.status, 413)
                conn.close()

                # Job must still be unmutated after all rejected requests
                j_before = json.loads((repo / "factory" / "jobs" / "dash-merge" / "job.json").read_text(encoding="utf-8"))
                self.assertEqual(j_before["stage"], "needs-human")

                # 5) Valid same-origin POST reconciles the verifiable job
                conn = http.client.HTTPConnection("127.0.0.1", port, timeout=15)
                conn.request(
                    "POST",
                    "/api/reconcile",
                    headers={"Origin": f"http://127.0.0.1:{port}", "Content-Length": "0"},
                )
                resp = conn.getresponse()
                body1 = json.loads(resp.read().decode("utf-8"))
                self.assertEqual(resp.status, 200)
                self.assertEqual(len(body1["reconciled"]), 1)
                self.assertEqual(body1["reconciled"][0]["id"], "dash-merge")
                conn.close()

                j_after = json.loads((repo / "factory" / "jobs" / "dash-merge" / "job.json").read_text(encoding="utf-8"))
                self.assertEqual(j_after["stage"], "merged")

                # 6) Immediate second POST hits server-side cooldown
                conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
                conn.request(
                    "POST",
                    "/api/reconcile",
                    headers={"Origin": f"http://127.0.0.1:{port}", "Content-Length": "0"},
                )
                resp = conn.getresponse()
                body2 = json.loads(resp.read().decode("utf-8"))
                self.assertEqual(resp.status, 200)
                self.assertTrue(body2.get("throttled"))
                conn.close()
            finally:
                os.environ["PATH"] = old_path
                server.shutdown()
                server.server_close()

    def test_reconcile_by_number_fallback_requires_configured_base_branch(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            repo, _ = _setup_repo_with_origin(root)

            _write_job(
                repo,
                {
                    "id": "retargeted-job",
                    "title": "Retargeted release PR",
                    "issue": None,
                    "stage": "build",
                    "round": 1,
                    "branch": "factory/retargeted-job",
                    "worktree": str(root / "wt" / "retargeted-job"),
                    "pr_url": "https://github.com/K0V4C/Erwin/pull/95",
                    "pr_number": 95,
                    "created_at": "2026-04-16T10:00:00+00:00",
                    "updated_at": "2026-04-16T10:10:00+00:00",
                    "stage_spans": [{"stage": "build", "round": 1, "started_at": "2026-04-16T10:00:00+00:00", "ended_at": None}],
                    "history": [],
                },
            )
            _write_job(
                repo,
                {
                    "id": "older-main-pr-job",
                    "title": "Older PR merged to main outside list window",
                    "issue": None,
                    "stage": "needs-human",
                    "round": 1,
                    "branch": "factory/older-main-pr-job",
                    "worktree": str(root / "wt" / "older-main-pr-job"),
                    "pr_url": "https://github.com/K0V4C/Erwin/pull/96",
                    "pr_number": 96,
                    "created_at": "2026-04-16T10:00:00+00:00",
                    "updated_at": "2026-04-16T10:10:00+00:00",
                    "stage_spans": [{"stage": "build", "round": 1, "started_at": "2026-04-16T10:00:00+00:00", "ended_at": None}],
                    "history": [],
                },
            )

            fake_bin = root / "fake-bin"
            _write_fake_gh(
                fake_bin,
                [
                    {
                        "number": 95,
                        "url": "https://github.com/K0V4C/Erwin/pull/95",
                        "state": "MERGED",
                        "mergedAt": "2026-04-16T12:00:00Z",
                        "mergeCommit": {"oid": "f" * 40},
                        "headRefName": "factory/retargeted-job",
                        "baseRefName": "release/1.0",
                        "body": "",
                    },
                    {
                        "number": 96,
                        "url": "https://github.com/K0V4C/Erwin/pull/96",
                        "state": "MERGED",
                        "mergedAt": "2026-04-16T12:05:00Z",
                        "mergeCommit": {"oid": "1" * 40},
                        "headRefName": "factory/older-main-pr-job",
                        "baseRefName": "main",
                        "body": "",
                    },
                ],
                list_prs_payload=[],
            )
            env = {"PATH": f"{fake_bin}{os.pathsep}{os.environ.get('PATH', '')}"}
            res = run_script("job", "--repo", str(repo), "reconcile", env=env)
            self.assertEqual(res.returncode, 0, res.stderr)
            out = json.loads(res.stdout)

            self.assertEqual([r["id"] for r in out["reconciled"]], ["older-main-pr-job"])
            skipped_by_id = {s["id"]: s for s in out["skipped"]}
            self.assertEqual(skipped_by_id["retargeted-job"]["reason"], "not_merged")

            retargeted = json.loads((repo / "factory" / "jobs" / "retargeted-job" / "job.json").read_text(encoding="utf-8"))
            self.assertEqual(retargeted["stage"], "build")
            self.assertNotIn("merge_sha", retargeted)

    def test_reconcile_two_pass_claim_cleanup_retryable_and_isolated(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            repo, origin = _setup_repo_with_origin(root)

            c_disposed, sha_disposed, wal_disposed = _create_remote_claim(
                repo, origin, "reconciled-disposed", 101, owner="1" * 32, run="a" * 32
            )
            c_undisposed, sha_undisposed, wal_undisposed = _create_remote_claim(
                repo, origin, "reconciled-undisposed", 102, owner="1" * 32, run="b" * 32
            )
            c_active, sha_active, wal_active = _create_remote_claim(
                repo, origin, "active-other", 103, owner="1" * 32, run="c" * 32
            )
            c_mismatch_wal, sha_mismatch, wal_mismatch = _create_remote_claim(
                repo, origin, "reconciled-mismatch", 104, owner="1" * 32, run="d" * 32
            )
            c_mismatch_job = {**c_mismatch_wal, "run": "e" * 32}
            c_replaced, _sha_old, wal_replaced = _create_remote_claim(
                repo, origin, "reconciled-replaced", 105, owner="1" * 32, run="f" * 32, push_remote=False
            )
            _, sha_foreign, _ = _create_remote_claim(
                repo, origin, "other-worker-job", 105, owner="9" * 32, run="9" * 32, push_remote=True, write_wal=False
            )
            c_rejected, sha_rejected, wal_rejected = _create_remote_claim(
                repo, origin, "rejected-terminal", 106, owner="1" * 32, run="0" * 32
            )

            def make_job(jid: str, issue: int, stage: str, claim: dict, pr_num: int | None) -> dict:
                return {
                    "id": jid,
                    "title": jid,
                    "issue": issue,
                    "claim": claim,
                    "stage": stage,
                    "round": 1,
                    "branch": f"factory/{jid}",
                    "worktree": str(root / "wt" / jid),
                    "pr_url": f"https://github.com/K0V4C/Erwin/pull/{pr_num}" if pr_num else None,
                    "pr_number": pr_num,
                    "created_at": "2026-04-16T10:00:00+00:00",
                    "updated_at": "2026-04-16T10:10:00+00:00",
                    "stage_spans": [{"stage": stage, "round": 1, "started_at": "2026-04-16T10:00:00+00:00", "ended_at": None}],
                    "history": [],
                }

            _write_job(repo, make_job("reconciled-disposed", 101, "needs-human", c_disposed, 201))
            _write_job(repo, make_job("reconciled-undisposed", 102, "needs-human", c_undisposed, 202))
            _write_job(repo, make_job("active-other", 103, "review", c_active, 203))
            _write_job(repo, make_job("reconciled-mismatch", 104, "needs-human", c_mismatch_job, 204))
            _write_job(repo, make_job("reconciled-replaced", 105, "needs-human", c_replaced, 205))
            _write_job(repo, make_job("rejected-terminal", 106, "rejected", c_rejected, None))

            prs_payload = [
                {"number": 201, "url": "https://github.com/K0V4C/Erwin/pull/201", "state": "MERGED", "mergedAt": "2026-04-16T11:00:00Z", "mergeCommit": {"oid": "a" * 40}, "headRefName": "factory/reconciled-disposed", "baseRefName": "main", "body": "Closes #101"},
                {"number": 202, "url": "https://github.com/K0V4C/Erwin/pull/202", "state": "MERGED", "mergedAt": "2026-04-16T11:01:00Z", "mergeCommit": {"oid": "b" * 40}, "headRefName": "factory/reconciled-undisposed", "baseRefName": "main", "body": "Closes #102"},
                {"number": 203, "url": "https://github.com/K0V4C/Erwin/pull/203", "state": "OPEN", "mergedAt": None, "mergeCommit": None, "headRefName": "factory/active-other", "baseRefName": "main", "body": ""},
                {"number": 204, "url": "https://github.com/K0V4C/Erwin/pull/204", "state": "MERGED", "mergedAt": "2026-04-16T11:02:00Z", "mergeCommit": {"oid": "c" * 40}, "headRefName": "factory/reconciled-mismatch", "baseRefName": "main", "body": "Closes #104"},
                {"number": 205, "url": "https://github.com/K0V4C/Erwin/pull/205", "state": "MERGED", "mergedAt": "2026-04-16T11:03:00Z", "mergeCommit": {"oid": "d" * 40}, "headRefName": "factory/reconciled-replaced", "baseRefName": "main", "body": "Closes #105"},
            ]
            issues_pass2 = {
                101: {"number": 101, "state": "closed", "labels": []},
                102: {"number": 102, "state": "open", "labels": []},
                103: {"number": 103, "state": "closed", "labels": []},
                104: {"number": 104, "state": "closed", "labels": []},
                105: {"number": 105, "state": "closed", "labels": []},
                106: {"number": 106, "state": "closed", "labels": []},
            }

            fake_bin = root / "fake-bin"
            _write_fake_gh(fake_bin, prs_payload, issues_payload=issues_pass2)
            env = {"PATH": f"{fake_bin}{os.pathsep}{os.environ.get('PATH', '')}"}

            res1 = run_script("job", "--repo", str(repo), "reconcile", "--no-release-claims", env=env)
            self.assertEqual(res1.returncode, 0, res1.stderr)
            out1 = json.loads(res1.stdout)
            self.assertEqual(
                sorted(r["id"] for r in out1["reconciled"]),
                ["reconciled-disposed", "reconciled-mismatch", "reconciled-replaced", "reconciled-undisposed"],
            )
            self.assertEqual(out1["claims_released"], [])
            self.assertEqual(_remote_claim_sha(origin, 101), sha_disposed)
            self.assertEqual(_remote_claim_sha(origin, 102), sha_undisposed)
            self.assertEqual(_remote_claim_sha(origin, 103), sha_active)
            self.assertEqual(_remote_claim_sha(origin, 104), sha_mismatch)
            self.assertEqual(_remote_claim_sha(origin, 105), sha_foreign)
            self.assertEqual(_remote_claim_sha(origin, 106), sha_rejected)

            res2 = run_script("job", "--repo", str(repo), "reconcile", env=env)
            self.assertEqual(res2.returncode, 0, res2.stderr)
            out2 = json.loads(res2.stdout)
            self.assertEqual(out2["reconciled"], [])
            self.assertEqual(sorted(out2["claims_released"]), ["reconciled-disposed", "reconciled-replaced"])
            self.assertIsNone(_remote_claim_sha(origin, 101))
            self.assertEqual(json.loads(wal_disposed.read_text(encoding="utf-8"))["phase"], "released")
            self.assertEqual(_remote_claim_sha(origin, 105), sha_foreign)
            wal_replaced_after = json.loads(wal_replaced.read_text(encoding="utf-8"))
            self.assertEqual(wal_replaced_after["phase"], "released")
            self.assertTrue(wal_replaced_after["replaced"])
            self.assertEqual(_remote_claim_sha(origin, 102), sha_undisposed)
            self.assertEqual(_remote_claim_sha(origin, 103), sha_active)
            self.assertEqual(_remote_claim_sha(origin, 104), sha_mismatch)
            self.assertEqual(_remote_claim_sha(origin, 106), sha_rejected)

            issues_pass3 = {**issues_pass2, 102: {"number": 102, "state": "closed", "labels": []}}
            _write_fake_gh(fake_bin, prs_payload, issues_payload=issues_pass3)
            res3 = run_script("job", "--repo", str(repo), "reconcile", "reconciled-undisposed", env=env)
            self.assertEqual(res3.returncode, 0, res3.stderr)
            out3 = json.loads(res3.stdout)
            self.assertEqual(out3["claims_released"], ["reconciled-undisposed"])
            self.assertIsNone(_remote_claim_sha(origin, 102))
            self.assertEqual(json.loads(wal_undisposed.read_text(encoding="utf-8"))["phase"], "released")

            res4 = run_script("job", "--repo", str(repo), "reconcile", "reconciled-disposed", env=env)
            self.assertEqual(res4.returncode, 0, res4.stderr)
            out4 = json.loads(res4.stdout)
            self.assertEqual(out4["claims_released"], [])
            self.assertEqual(out4["skipped"][0]["reason"], "already_terminal")

    def test_reconcile_offline_no_release_then_online_cleans_up_claim(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            repo, origin = _setup_repo_with_origin(root)
            env_git = clean_git_env()

            subprocess.run(["git", "-C", str(repo), "checkout", "-b", "factory/post-merge-job"], check=True, capture_output=True, env=env_git)
            (repo / "pm.txt").write_text("merged\n", encoding="utf-8")
            subprocess.run(["git", "-C", str(repo), "add", "pm.txt"], check=True, env=env_git)
            subprocess.run(["git", "-C", str(repo), "commit", "-m", "feat: post merge job"], check=True, capture_output=True, env=env_git)
            subprocess.run(["git", "-C", str(repo), "checkout", "main"], check=True, capture_output=True, env=env_git)
            subprocess.run(
                ["git", "-C", str(repo), "merge", "--no-ff", "factory/post-merge-job", "-m", "Merge pull request #301 from K0V4C/factory/post-merge-job"],
                check=True,
                capture_output=True,
                env=env_git,
            )
            subprocess.run(["git", "-C", str(repo), "push", "origin", "main"], check=True, capture_output=True, env=env_git)

            claim_ident, claim_sha, wal_path = _create_remote_claim(
                repo, origin, "post-merge-job", 301, owner="2" * 32, run="2" * 32
            )
            _write_job(
                repo,
                {
                    "id": "post-merge-job",
                    "title": "Post merge job",
                    "issue": 301,
                    "claim": claim_ident,
                    "stage": "needs-human",
                    "round": 1,
                    "branch": "factory/post-merge-job",
                    "worktree": str(root / "wt" / "post-merge-job"),
                    "pr_url": None,
                    "pr_number": 301,
                    "created_at": "2020-01-01T00:00:00+00:00",
                    "updated_at": "2020-01-01T01:00:00+00:00",
                    "stage_spans": [{"stage": "build", "round": 1, "started_at": "2020-01-01T00:00:00+00:00", "ended_at": None}],
                    "history": [],
                },
            )

            res1 = run_script("job", "--repo", str(repo), "reconcile", "--offline", "--no-release-claims")
            self.assertEqual(res1.returncode, 0, res1.stderr)
            out1 = json.loads(res1.stdout)
            self.assertEqual([r["id"] for r in out1["reconciled"]], ["post-merge-job"])
            self.assertEqual(_remote_claim_sha(origin, 301), claim_sha)

            fake_bin = root / "fake-bin"
            _write_fake_gh(
                fake_bin,
                [],
                issues_payload={301: {"number": 301, "state": "closed", "labels": []}},
            )
            env = {"PATH": f"{fake_bin}{os.pathsep}{os.environ.get('PATH', '')}"}
            res2 = run_script("job", "--repo", str(repo), "reconcile", env=env)
            self.assertEqual(res2.returncode, 0, res2.stderr)
            out2 = json.loads(res2.stdout)
            self.assertEqual(out2["reconciled"], [])
            self.assertEqual(out2["claims_released"], ["post-merge-job"])
            self.assertIsNone(_remote_claim_sha(origin, 301))
            self.assertEqual(json.loads(wal_path.read_text(encoding="utf-8"))["phase"], "released")


if __name__ == "__main__":
    unittest.main()
