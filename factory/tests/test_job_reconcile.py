import argparse
import contextlib
import hashlib
import http.client
import importlib.machinery
import importlib.util
import io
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
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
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


def _build_no_gh_env(fallback_dir: Path) -> dict[str, str]:
    """Return an env with gh removed from PATH while preserving the real git executable."""
    gh_names = ("gh", "gh.exe", "gh.cmd", "gh.bat")
    path_entries = [p for p in os.environ.get("PATH", "").split(os.pathsep) if p]
    filtered: list[str] = []
    for entry in path_entries:
        p = Path(entry)
        if any((p / name).is_file() for name in gh_names):
            continue
        filtered.append(entry)

    filtered_path = os.pathsep.join(filtered)
    if not shutil.which("git", path=filtered_path):
        real_git = shutil.which("git")
        assert real_git, "git must be available on PATH"
        fallback_dir.mkdir(parents=True, exist_ok=True)
        if os.name == "nt":
            shim = fallback_dir / "git.cmd"
            shim.write_text(f'@echo off\r\n"{real_git}" %*\r\n', encoding="utf-8")
        else:
            shim = fallback_dir / "git"
            shim.write_text(f'#!/bin/sh\nexec "{real_git}" "$@"\n', encoding="utf-8")
            shim.chmod(shim.stat().st_mode | stat.S_IEXEC)
        filtered.insert(0, str(fallback_dir))
        filtered_path = os.pathsep.join(filtered)

    return {"PATH": filtered_path, "GH_TOKEN": "", "GITHUB_TOKEN": ""}


def _is_wsl_bash_launcher(path_str: str) -> bool:
    norm = path_str.replace("/", "\\").lower()
    return norm.endswith("\\system32\\bash.exe") or "\\windowsapps\\bash.exe" in norm


def _find_bash() -> str | None:
    if os.name != "nt":
        return shutil.which("bash")

    candidates: list[Path] = []
    git_path = shutil.which("git")
    if git_path:
        git_root = Path(git_path).resolve().parent.parent
        candidates.extend([git_root / "bin" / "bash.exe", git_root / "usr" / "bin" / "bash.exe"])
    for env_var, rels in (
        ("ProgramFiles", ("Git\\bin\\bash.exe", "Git\\usr\\bin\\bash.exe")),
        ("ProgramFiles(x86)", ("Git\\bin\\bash.exe", "Git\\usr\\bin\\bash.exe")),
        ("LOCALAPPDATA", ("Programs\\Git\\bin\\bash.exe", "Programs\\Git\\usr\\bin\\bash.exe")),
    ):
        base = os.environ.get(env_var)
        if base:
            for rel in rels:
                candidates.append(Path(base) / rel)

    for cand in candidates:
        if cand.is_file():
            return str(cand)

    for entry in os.environ.get("PATH", "").split(os.pathsep):
        if not entry:
            continue
        cand = Path(entry) / "bash.exe"
        if cand.is_file() and not _is_wsl_bash_launcher(str(cand)):
            return str(cand)
    return None


def _is_pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    if os.name == "nt":
        import ctypes

        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        STILL_ACTIVE = 259
        kernel32 = ctypes.windll.kernel32
        kernel32.OpenProcess.argtypes = [ctypes.c_uint32, ctypes.c_int, ctypes.c_uint32]
        kernel32.OpenProcess.restype = ctypes.c_void_p
        kernel32.GetExitCodeProcess.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_ulong)]
        kernel32.GetExitCodeProcess.restype = ctypes.c_int
        kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
        kernel32.CloseHandle.restype = ctypes.c_int
        handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        if not handle:
            return False
        try:
            exit_code = ctypes.c_ulong()
            if not kernel32.GetExitCodeProcess(ctypes.c_void_p(handle), ctypes.byref(exit_code)):
                return False
            return exit_code.value == STILL_ACTIVE
        finally:
            kernel32.CloseHandle(ctypes.c_void_p(handle))
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True


def _wait_pid_dead(pid: int, timeout: float = 0.5) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if not _is_pid_alive(pid):
            return True
        time.sleep(0.02)
    return not _is_pid_alive(pid)


def _send_wire_request(
    port: int,
    method: str,
    path: str,
    header_pairs: list[tuple[str, str]],
) -> int:
    """Send an HTTP/1.1 request with exact wire-level header lines (including duplicates/blank Host)."""
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    try:
        conn.putrequest(method, path, skip_host=True, skip_accept_encoding=True)
        for name, value in header_pairs:
            conn.putheader(name, value)
        conn.endheaders()
        resp = conn.getresponse()
        resp.read()
        return resp.status
    finally:
        conn.close()


def _write_cross_platform_shim(bin_dir: Path, name: str, script: Path | None = None) -> None:
    """Write an extensionless #!/bin/sh shim (plus .cmd on Windows) for Git Bash & Python PATH resolution."""
    bin_dir.mkdir(parents=True, exist_ok=True)
    py_posix = Path(sys.executable).as_posix()
    sh_path = bin_dir / name
    if script is not None:
        sh_body = f'#!/bin/sh\nexec "{py_posix}" "{script.as_posix()}" "$@"\n'
        cmd_body = f'@echo off\r\n"{sys.executable}" "{script}" %*\r\n'
    else:
        sh_body = f'#!/bin/sh\nexec "{py_posix}" "$@"\n'
        cmd_body = f'@echo off\r\n"{sys.executable}" %*\r\n'
    sh_path.write_text(sh_body, encoding="utf-8", newline="\n")
    sh_path.chmod(sh_path.stat().st_mode | stat.S_IEXEC)
    if os.name == "nt":
        (bin_dir / f"{name}.cmd").write_text(cmd_body, encoding="utf-8")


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

            # Remove gh from PATH while preserving real git, and unset GitHub tokens.
            env_no_gh = _build_no_gh_env(root / "only-git")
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
            stale_iso = "2026-04-16T09:00:00+00:00"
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
            # Simulate a managed merge that already wrote merge_sha after >120s (old updated_at)
            # before `job transition ... merged` runs.
            _write_job(
                repo,
                {
                    "id": "active-managed-merge",
                    "title": "Active managed merge after long wait",
                    "issue": None,
                    "stage": "merging",
                    "round": 1,
                    "branch": "factory/active-managed-merge",
                    "worktree": str(root / "wt" / "active-managed-merge"),
                    "pr_url": "https://github.com/K0V4C/Erwin/pull/87",
                    "pr_number": 87,
                    "merge_sha": "b" * 40,
                    "created_at": stale_iso,
                    "updated_at": stale_iso,
                    "stage_spans": [{"stage": "merging", "round": 1, "started_at": stale_iso, "ended_at": None}],
                    "history": [],
                },
            )
            _write_job(
                repo,
                {
                    "id": "merging-job",
                    "title": "Stale externally merged job",
                    "issue": 88,
                    "claim": claim_ident,
                    "stage": "merging",
                    "round": 1,
                    "branch": "factory/merging-job",
                    "worktree": str(root / "wt" / "merging-job"),
                    "pr_url": "https://github.com/K0V4C/Erwin/pull/88",
                    "pr_number": 88,
                    "created_at": stale_iso,
                    "updated_at": stale_iso,
                    "stage_spans": [{"stage": "merging", "round": 1, "started_at": stale_iso, "ended_at": None}],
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
                        "number": 87,
                        "url": "https://github.com/K0V4C/Erwin/pull/87",
                        "state": "MERGED",
                        "mergedAt": now_iso,
                        "mergeCommit": {"oid": "b" * 40},
                        "headRefName": "factory/active-managed-merge",
                        "baseRefName": "main",
                        "body": "",
                    },
                    {
                        "number": 88,
                        "url": "https://github.com/K0V4C/Erwin/pull/88",
                        "state": "MERGED",
                        "mergedAt": now_iso,
                        "mergeCommit": {"oid": "a" * 40},
                        "headRefName": "factory/merging-job",
                        "baseRefName": "main",
                        "body": "Closes #88",
                    },
                ],
            )
            env = {"PATH": f"{fake_bin}{os.pathsep}{os.environ.get('PATH', '')}"}

            # 1) --automatic ALWAYS defers merging jobs regardless of updated_at age
            res_auto = run_script("job", "--repo", str(repo), "reconcile", "--automatic", "--no-release-claims", env=env)
            self.assertEqual(res_auto.returncode, 0, res_auto.stderr)
            out_auto = json.loads(res_auto.stdout)
            self.assertEqual(out_auto["reconciled"], [])
            skipped_auto = {s["id"]: s["reason"] for s in out_auto["skipped"]}
            self.assertEqual(skipped_auto["active-managed-merge"], "managed_merge_deferred_to_cli")
            self.assertEqual(skipped_auto["merging-job"], "managed_merge_deferred_to_cli")

            # 1b) Managed merge finalization (`job transition ... merged`) still succeeds cleanly afterward
            res_tr = run_script("job", "--repo", str(repo), "transition", "active-managed-merge", "merged", env=env)
            self.assertEqual(res_tr.returncode, 0, res_tr.stderr)
            active_after = json.loads(
                (repo / "factory" / "jobs" / "active-managed-merge" / "job.json").read_text(encoding="utf-8")
            )
            self.assertEqual(active_after["stage"], "merged")
            self.assertNotIn("reconciled_externally", active_after)

            # 2) Explicit CLI reconcile recovers stale merging job and records claim_released=False with --no-release-claims
            res_man = run_script("job", "--repo", str(repo), "reconcile", "--no-release-claims", env=env)
            self.assertEqual(res_man.returncode, 0, res_man.stderr)
            out_man = json.loads(res_man.stdout)
            self.assertEqual([r["id"] for r in out_man["reconciled"]], ["merging-job"])
            jdata = json.loads((repo / "factory" / "jobs" / "merging-job" / "job.json").read_text(encoding="utf-8"))
            self.assertEqual(jdata["stage"], "merged")
            self.assertIs(jdata["claim_released"], False)
            self.assertEqual(json.loads(wal_path.read_text(encoding="utf-8"))["phase"], "acquired")

            # 3) Subsequent online CLI reconcile retries claim cleanup on already-merged job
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
            _write_job(
                repo,
                {
                    "id": "dash-merging-deferred",
                    "title": "Dashboard defers merging",
                    "issue": None,
                    "stage": "merging",
                    "round": 1,
                    "branch": "factory/dash-merging-deferred",
                    "worktree": str(root / "wt" / "dash-merging-deferred"),
                    "pr_url": "https://github.com/K0V4C/Erwin/pull/92",
                    "pr_number": 92,
                    "created_at": "2026-04-16T09:00:00+00:00",
                    "updated_at": "2026-04-16T09:00:00+00:00",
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
                    },
                    {
                        "number": 92,
                        "url": "https://github.com/K0V4C/Erwin/pull/92",
                        "state": "MERGED",
                        "mergedAt": "2026-04-16T12:01:00Z",
                        "mergeCommit": {"oid": "f" * 40},
                        "headRefName": "factory/dash-merging-deferred",
                        "baseRefName": "main",
                        "body": "",
                    },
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
                # 0) Unmarked GET /api/state AND marked cross-origin/empty-header GET /api/state stay strictly read-only
                for ro_hdrs in (
                    {},
                    {"X-Erwin-Dashboard": "1", "Origin": "https://evil.example"},
                    {"X-Erwin-Dashboard": "1", "Origin": ""},
                    {"X-Erwin-Dashboard": "1", "Origin": "   "},
                    {"X-Erwin-Dashboard": "1", "Referer": ""},
                    {"X-Erwin-Dashboard": "1", "Referer": "   "},
                    {"X-Erwin-Dashboard": "1", "Sec-Fetch-Site": "cross-site"},
                    {"X-Erwin-Dashboard": "1", "Sec-Fetch-Site": ""},
                    {"X-Erwin-Dashboard": "1", "Origin": f"https://127.0.0.1:{port}"},
                ):
                    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
                    conn.request("GET", "/api/state", headers=ro_hdrs)
                    resp = conn.getresponse()
                    resp.read()
                    self.assertEqual(resp.status, 200)
                    conn.close()
                    state_rec = dash_mod._get_repo_state(repo)
                    self.assertIsNone(
                        state_rec["last_started_at"],
                        f"GET /api/state with {ro_hdrs} must not start reconcile",
                    )

                # 1) Unmarked POST (missing X-Erwin-Dashboard) rejected with 403
                conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
                conn.request("POST", "/api/reconcile", headers={"Content-Length": "0"})
                resp = conn.getresponse()
                resp.read()
                self.assertEqual(resp.status, 403)
                conn.close()

                # 2) Foreign Origin rejected with 403 even with marker
                conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
                conn.request(
                    "POST",
                    "/api/reconcile",
                    headers={"X-Erwin-Dashboard": "1", "Origin": "https://evil.example", "Content-Length": "0"},
                )
                resp = conn.getresponse()
                resp.read()
                self.assertEqual(resp.status, 403)
                conn.close()

                # 3) Cross-site Sec-Fetch-Site rejected with 403
                conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
                conn.request(
                    "POST",
                    "/api/reconcile",
                    headers={"X-Erwin-Dashboard": "1", "Sec-Fetch-Site": "cross-site", "Content-Length": "0"},
                )
                resp = conn.getresponse()
                resp.read()
                self.assertEqual(resp.status, 403)
                conn.close()

                # 4) Malformed, present-but-empty, or tuple-mismatched Origin / Host / Referer rejected cleanly with 403 (no 500)
                for bad_hdrs in (
                    {"X-Erwin-Dashboard": "1", "Origin": "", "Content-Length": "0"},
                    {"X-Erwin-Dashboard": "1", "Origin": "   ", "Content-Length": "0"},
                    {"X-Erwin-Dashboard": "1", "Referer": "", "Content-Length": "0"},
                    {"X-Erwin-Dashboard": "1", "Referer": "   ", "Content-Length": "0"},
                    {"X-Erwin-Dashboard": "1", "Sec-Fetch-Site": "", "Content-Length": "0"},
                    {"X-Erwin-Dashboard": "1", "Origin": "http://[::1:bad", "Content-Length": "0"},
                    {"X-Erwin-Dashboard": "1", "Origin": "null", "Content-Length": "0"},
                    {"X-Erwin-Dashboard": "1", "Origin": f"https://127.0.0.1:{port}", "Content-Length": "0"},
                    {"X-Erwin-Dashboard": "1", "Origin": f"http://127.0.0.1:{port}/", "Content-Length": "0"},
                    {"X-Erwin-Dashboard": "1", "Origin": f"http://127.0.0.1:{port}/path", "Content-Length": "0"},
                    {"X-Erwin-Dashboard": "1", "Origin": f"http://user:pass@127.0.0.1:{port}", "Content-Length": "0"},
                    {"X-Erwin-Dashboard": "1", "Origin": f"http://127.0.0.1:{port}?x=1", "Content-Length": "0"},
                    {"X-Erwin-Dashboard": "1", "Origin": f"http://127.0.0.1:{port}#frag", "Content-Length": "0"},
                    {"X-Erwin-Dashboard": "1", "Origin": f"http://127.0.0.1:{port + 1}", "Content-Length": "0"},
                    {"X-Erwin-Dashboard": "1", "Host": "127.0.0.1:badport", "Content-Length": "0"},
                    {"X-Erwin-Dashboard": "1", "Host": f"127.0.0.1:{port + 1}", "Content-Length": "0"},
                    {"X-Erwin-Dashboard": "1", "Host": f"evil.example:{port}", "Content-Length": "0"},
                    {"X-Erwin-Dashboard": "1", "Host": f"127.0.0.1:{port}/x", "Content-Length": "0"},
                    {"X-Erwin-Dashboard": "1", "Referer": "https://evil.example/page", "Content-Length": "0"},
                    {"X-Erwin-Dashboard": "1", "Referer": f"https://127.0.0.1:{port}/page", "Content-Length": "0"},
                    {"X-Erwin-Dashboard": "1", "Referer": f"http://user@127.0.0.1:{port}/page", "Content-Length": "0"},
                    {"X-Erwin-Dashboard": "1", "Referer": f"http://127.0.0.1:{port + 1}/page", "Content-Length": "0"},
                ):
                    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
                    conn.request("POST", "/api/reconcile", headers=bad_hdrs)
                    resp = conn.getresponse()
                    resp.read()
                    self.assertEqual(resp.status, 403, f"Expected 403 for {bad_hdrs}")
                    conn.close()
                    self.assertIsNone(
                        dash_mod._get_repo_state(repo)["last_started_at"],
                        f"Rejected POST {bad_hdrs} must not trigger reconcile",
                    )

                # 4b) Wire-level duplicate, empty, whitespace, and missing/blank Host headers for ALL FIVE headers
                valid_host = f"127.0.0.1:{port}"
                valid_origin = f"http://127.0.0.1:{port}"
                valid_referer = f"http://127.0.0.1:{port}/dashboard"
                wire_cases: list[tuple[str, list[tuple[str, str]]]] = [
                    ("missing Host", [("X-Erwin-Dashboard", "1")]),
                    ("blank Host", [("Host", ""), ("X-Erwin-Dashboard", "1")]),
                    ("whitespace Host", [("Host", "   "), ("X-Erwin-Dashboard", "1")]),
                    ("duplicate valid Host", [("Host", valid_host), ("Host", valid_host), ("X-Erwin-Dashboard", "1")]),
                    ("duplicate valid+evil Host", [("Host", valid_host), ("Host", f"evil.example:{port}"), ("X-Erwin-Dashboard", "1")]),
                    ("empty Origin", [("Host", valid_host), ("X-Erwin-Dashboard", "1"), ("Origin", "")]),
                    ("whitespace Origin", [("Host", valid_host), ("X-Erwin-Dashboard", "1"), ("Origin", "   ")]),
                    ("duplicate valid Origin", [("Host", valid_host), ("X-Erwin-Dashboard", "1"), ("Origin", valid_origin), ("Origin", valid_origin)]),
                    ("duplicate valid+evil Origin", [("Host", valid_host), ("X-Erwin-Dashboard", "1"), ("Origin", valid_origin), ("Origin", "https://evil.example")]),
                    ("empty Referer", [("Host", valid_host), ("X-Erwin-Dashboard", "1"), ("Referer", "")]),
                    ("whitespace Referer", [("Host", valid_host), ("X-Erwin-Dashboard", "1"), ("Referer", "   ")]),
                    ("duplicate valid Referer", [("Host", valid_host), ("X-Erwin-Dashboard", "1"), ("Referer", valid_referer), ("Referer", valid_referer)]),
                    ("duplicate valid+evil Referer", [("Host", valid_host), ("X-Erwin-Dashboard", "1"), ("Referer", valid_referer), ("Referer", "https://evil.example/x")]),
                    ("empty Sec-Fetch-Site", [("Host", valid_host), ("X-Erwin-Dashboard", "1"), ("Sec-Fetch-Site", "")]),
                    ("whitespace Sec-Fetch-Site", [("Host", valid_host), ("X-Erwin-Dashboard", "1"), ("Sec-Fetch-Site", "   ")]),
                    ("duplicate same-origin Sec-Fetch-Site", [("Host", valid_host), ("X-Erwin-Dashboard", "1"), ("Sec-Fetch-Site", "same-origin"), ("Sec-Fetch-Site", "same-origin")]),
                    ("duplicate same-origin+cross-site Sec-Fetch-Site", [("Host", valid_host), ("X-Erwin-Dashboard", "1"), ("Sec-Fetch-Site", "same-origin"), ("Sec-Fetch-Site", "cross-site")]),
                    ("empty X-Erwin-Dashboard", [("Host", valid_host), ("X-Erwin-Dashboard", "")]),
                    ("whitespace X-Erwin-Dashboard", [("Host", valid_host), ("X-Erwin-Dashboard", "   ")]),
                    ("duplicate X-Erwin-Dashboard 1+1", [("Host", valid_host), ("X-Erwin-Dashboard", "1"), ("X-Erwin-Dashboard", "1")]),
                    ("duplicate X-Erwin-Dashboard 1+0", [("Host", valid_host), ("X-Erwin-Dashboard", "1"), ("X-Erwin-Dashboard", "0")]),
                ]
                for label, hdr_pairs in wire_cases:
                    get_status = _send_wire_request(port, "GET", "/api/state", hdr_pairs)
                    self.assertEqual(get_status, 200, f"Wire GET /api/state ({label}) should remain read-only 200")
                    self.assertIsNone(
                        dash_mod._get_repo_state(repo)["last_started_at"],
                        f"Wire GET /api/state ({label}) must not start reconcile",
                    )
                    post_status = _send_wire_request(port, "POST", "/api/reconcile", [*hdr_pairs, ("Content-Length", "0")])
                    self.assertEqual(post_status, 403, f"Wire POST /api/reconcile ({label}) must return 403")
                    self.assertIsNone(
                        dash_mod._get_repo_state(repo)["last_started_at"],
                        f"Wire POST /api/reconcile ({label}) must not start reconcile",
                    )

                # 5) Wire-level malformed, blank, signed, duplicate Content-Length and blank/chunked Transfer-Encoding rejected with 400
                base_valid_hdrs = [("Host", valid_host), ("X-Erwin-Dashboard", "1")]
                bad_body_wire_cases: list[tuple[str, list[tuple[str, str]]]] = [
                    ("blank Content-Length", [*base_valid_hdrs, ("Content-Length", "")]),
                    ("whitespace Content-Length", [*base_valid_hdrs, ("Content-Length", "   ")]),
                    ("plus-signed Content-Length", [*base_valid_hdrs, ("Content-Length", "+0")]),
                    ("minus-zero Content-Length", [*base_valid_hdrs, ("Content-Length", "-0")]),
                    ("negative Content-Length", [*base_valid_hdrs, ("Content-Length", "-1")]),
                    ("underscore Content-Length", [*base_valid_hdrs, ("Content-Length", "0_0")]),
                    ("alpha Content-Length", [*base_valid_hdrs, ("Content-Length", "abc")]),
                    ("duplicate Content-Length", [*base_valid_hdrs, ("Content-Length", "0"), ("Content-Length", "0")]),
                    ("blank Transfer-Encoding", [*base_valid_hdrs, ("Transfer-Encoding", "")]),
                    ("whitespace Transfer-Encoding", [*base_valid_hdrs, ("Transfer-Encoding", "   ")]),
                    ("chunked Transfer-Encoding", [*base_valid_hdrs, ("Transfer-Encoding", "chunked")]),
                ]
                for label, hdr_pairs in bad_body_wire_cases:
                    bad_status = _send_wire_request(port, "POST", "/api/reconcile", hdr_pairs)
                    self.assertEqual(bad_status, 400, f"Wire POST /api/reconcile ({label}) must return 400")
                    self.assertIsNone(
                        dash_mod._get_repo_state(repo)["last_started_at"],
                        f"Wire POST /api/reconcile ({label}) must not start reconcile",
                    )

                # 6) Non-empty body (including >4300-digit Content-Length) rejected with 413 and zero reconcile starts
                overlimit_status = _send_wire_request(
                    port,
                    "POST",
                    "/api/reconcile",
                    [*base_valid_hdrs, ("Content-Length", "9" * 5000)],
                )
                self.assertEqual(overlimit_status, 413, "Wire POST with 5000-digit Content-Length must return 413")
                self.assertIsNone(
                    dash_mod._get_repo_state(repo)["last_started_at"],
                    "Wire POST with 5000-digit Content-Length must not start reconcile",
                )

                conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
                conn.request(
                    "POST",
                    "/api/reconcile",
                    body=b"hello",
                    headers={"X-Erwin-Dashboard": "1", "Content-Length": "5"},
                )
                resp = conn.getresponse()
                resp.read()
                self.assertEqual(resp.status, 413)
                conn.close()

                # Job must still be unmutated after all rejected requests
                j_before = json.loads((repo / "factory" / "jobs" / "dash-merge" / "job.json").read_text(encoding="utf-8"))
                self.assertEqual(j_before["stage"], "needs-human")

                # 7) Valid marked same-origin POST (with normal Referer path) reconciles dash-merge and defers merging job
                conn = http.client.HTTPConnection("127.0.0.1", port, timeout=15)
                conn.request(
                    "POST",
                    "/api/reconcile",
                    headers={
                        "X-Erwin-Dashboard": "1",
                        "Origin": f"http://127.0.0.1:{port}",
                        "Referer": f"http://127.0.0.1:{port}/dashboard?view=board",
                        "Content-Length": "0",
                    },
                )
                resp = conn.getresponse()
                body1 = json.loads(resp.read().decode("utf-8"))
                self.assertEqual(resp.status, 200)
                self.assertEqual([r["id"] for r in body1["reconciled"]], ["dash-merge"])
                skipped_map = {s["id"]: s["reason"] for s in body1["skipped"]}
                self.assertEqual(skipped_map.get("dash-merging-deferred"), "managed_merge_deferred_to_cli")
                conn.close()

                j_after = json.loads((repo / "factory" / "jobs" / "dash-merge" / "job.json").read_text(encoding="utf-8"))
                self.assertEqual(j_after["stage"], "merged")
                j_merging = json.loads(
                    (repo / "factory" / "jobs" / "dash-merging-deferred" / "job.json").read_text(encoding="utf-8")
                )
                self.assertEqual(j_merging["stage"], "merging")

                # 8) Immediate second POST hits server-side cooldown
                conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
                conn.request(
                    "POST",
                    "/api/reconcile",
                    headers={
                        "X-Erwin-Dashboard": "1",
                        "Origin": f"http://127.0.0.1:{port}",
                        "Content-Length": "0",
                    },
                )
                resp = conn.getresponse()
                body2 = json.loads(resp.read().decode("utf-8"))
                self.assertEqual(resp.status, 200)
                self.assertTrue(body2.get("throttled"))
                conn.close()

                # 9) Barrier-held marked same-origin GET /api/state returns BEFORE the reconcile child finishes
                barrier_dir = root / "barrier-bin"
                barrier_dir.mkdir(parents=True, exist_ok=True)
                started_flag = barrier_dir / "started.flag"
                release_flag = barrier_dir / "release.flag"
                barrier_script = barrier_dir / "fake_gh.py"
                barrier_script.write_text(
                    f"""import json, sys, time
from pathlib import Path
Path({str(started_flag)!r}).write_text("started", encoding="utf-8")
deadline = time.monotonic() + 10.0
while not Path({str(release_flag)!r}).exists() and time.monotonic() < deadline:
    time.sleep(0.05)
print("[]")
""",
                    encoding="utf-8",
                )
                if os.name == "nt":
                    bshim = barrier_dir / "gh.cmd"
                    bshim.write_text(f'@echo off\r\n"{sys.executable}" "{barrier_script}" %*\r\n', encoding="utf-8")
                else:
                    bshim = barrier_dir / "gh"
                    bshim.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{barrier_script}" "$@"\n', encoding="utf-8")
                    bshim.chmod(bshim.stat().st_mode | stat.S_IEXEC)

                os.environ["PATH"] = f"{barrier_dir}{os.pathsep}{old_path}"
                with dash_mod._reconcile_lock:
                    dash_mod._get_repo_state(repo)["last_started_at"] = None
                t0 = time.monotonic()
                conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
                conn.request(
                    "GET",
                    "/api/state",
                    headers={
                        "X-Erwin-Dashboard": "1",
                        "Origin": f"http://127.0.0.1:{port}",
                        "Sec-Fetch-Site": "same-origin",
                    },
                )
                resp = conn.getresponse()
                resp.read()
                elapsed = time.monotonic() - t0
                self.assertEqual(resp.status, 200)
                self.assertLess(elapsed, 2.0, f"Marked GET /api/state blocked for {elapsed:.2f}s")
                conn.close()

                # Wait until child reaches the barrier; prove HTTP returned while child is still running!
                wait_until = time.monotonic() + 5.0
                while not started_flag.exists() and time.monotonic() < wait_until:
                    time.sleep(0.02)
                self.assertTrue(started_flag.exists(), "Background reconcile child never started")
                state_rec = dash_mod._get_repo_state(repo)
                done_ev = state_rec["done_event"]
                self.assertIsNotNone(done_ev)
                self.assertTrue(state_rec["in_flight"], "Reconcile child should still be held at barrier")
                self.assertFalse(done_ev.is_set(), "Reconcile child finished before barrier was released")

                release_flag.write_text("go", encoding="utf-8")
                self.assertTrue(done_ev.wait(timeout=10), "Background reconcile child did not finish after barrier release")
            finally:
                os.environ["PATH"] = old_path
                server.shutdown()
                server.server_close()

    def test_reconcile_by_number_fallback_requires_configured_base_branch(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            repo, _ = _setup_repo_with_origin(root)
            env_git = clean_git_env()

            # Create competing matching local Git merge evidence on main for factory/retargeted-job
            # to prove authoritative PR identity mismatch blocks local Git fallback!
            subprocess.run(["git", "-C", str(repo), "checkout", "-b", "factory/retargeted-job"], check=True, capture_output=True, env=env_git)
            (repo / "retarget.txt").write_text("merged locally\n", encoding="utf-8")
            subprocess.run(["git", "-C", str(repo), "add", "retarget.txt"], check=True, env=env_git)
            subprocess.run(["git", "-C", str(repo), "commit", "-m", "feat: retargeted"], check=True, capture_output=True, env=env_git)
            subprocess.run(["git", "-C", str(repo), "checkout", "main"], check=True, capture_output=True, env=env_git)
            subprocess.run(
                ["git", "-C", str(repo), "merge", "--no-ff", "factory/retargeted-job", "-m", "Merge branch 'factory/retargeted-job'"],
                check=True,
                capture_output=True,
                env=env_git,
            )
            subprocess.run(["git", "-C", str(repo), "push", "origin", "main"], check=True, capture_output=True, env=env_git)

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
                    "created_at": "2020-01-01T10:00:00+00:00",
                    "updated_at": "2020-01-01T10:10:00+00:00",
                    "stage_spans": [{"stage": "build", "round": 1, "started_at": "2020-01-01T10:00:00+00:00", "ended_at": None}],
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
            self.assertEqual(skipped_by_id["retargeted-job"]["reason"], "pr_identity_mismatch")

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

    def test_post_merge_hook_local_main_and_lock_contention(self) -> None:
        """Execute the actual .githooks/post-merge script under lock contention, local-main merge, and slow Git without GNU timeout."""
        bash_bin = _find_bash()
        self.assertIsNotNone(
            bash_bin,
            "bash is required to execute behavioral .githooks/post-merge tests",
        )

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            repo, _ = _setup_repo_with_origin(root)
            env_git = clean_git_env()

            # Copy actual reconcile scripts and .githooks/post-merge into the temp repo (remove prompt-guard to keep test offline/hermetic).
            (repo / "factory" / "bin").mkdir(parents=True, exist_ok=True)
            pg_path = repo / "factory" / "bin" / "prompt-guard"
            if pg_path.exists():
                pg_path.unlink()
            for name in ("job", "factory_lib.py", "issue_claim.py"):
                shutil.copy2(REPO_ROOT / "factory" / "bin" / name, repo / "factory" / "bin" / name)
            hook_dst = repo / ".githooks" / "post-merge"
            hook_dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(REPO_ROOT / ".githooks" / "post-merge", hook_dst)

            # Advance local main via local git merge WITHOUT pushing to origin (origin/main stays stale!)
            subprocess.run(["git", "-C", str(repo), "checkout", "-b", "factory/local-hook-job"], check=True, capture_output=True, env=env_git)
            (repo / "hook_merge.txt").write_text("local merge\n", encoding="utf-8")
            subprocess.run(["git", "-C", str(repo), "add", "hook_merge.txt"], check=True, env=env_git)
            subprocess.run(["git", "-C", str(repo), "commit", "-m", "feat: local hook job"], check=True, capture_output=True, env=env_git)
            subprocess.run(["git", "-C", str(repo), "checkout", "main"], check=True, capture_output=True, env=env_git)
            subprocess.run(
                ["git", "-C", str(repo), "merge", "--no-ff", "factory/local-hook-job", "-m", "Merge pull request #401 from K0V4C/factory/local-hook-job"],
                check=True,
                capture_output=True,
                env=env_git,
            )

            _write_job(
                repo,
                {
                    "id": "local-hook-job",
                    "title": "Local hook job",
                    "issue": None,
                    "stage": "needs-human",
                    "round": 1,
                    "branch": "factory/local-hook-job",
                    "worktree": str(root / "wt" / "local-hook-job"),
                    "pr_url": None,
                    "pr_number": 401,
                    "created_at": "2020-01-01T00:00:00+00:00",
                    "updated_at": "2020-01-01T01:00:00+00:00",
                    "stage_spans": [{"stage": "build", "round": 1, "started_at": "2020-01-01T00:00:00+00:00", "ended_at": None}],
                    "history": [],
                },
            )

            import issue_claim

            # (a) Under lock contention, the actual post-merge hook returns promptly without blocking or mutating.
            t0 = time.monotonic()
            with issue_claim.admission_lock(repo, "local-hook-job"):
                res_locked = subprocess.run(
                    [bash_bin, str(hook_dst)],
                    cwd=str(repo),
                    text=True,
                    capture_output=True,
                    env=env_git,
                    check=False,
                )
            elapsed = time.monotonic() - t0
            self.assertEqual(res_locked.returncode, 0, res_locked.stderr)
            self.assertLess(elapsed, 4.0, f"post-merge hook stalled for {elapsed:.2f}s under lock contention")
            j_still = json.loads((repo / "factory" / "jobs" / "local-hook-job" / "job.json").read_text(encoding="utf-8"))
            self.assertEqual(j_still["stage"], "needs-human")

            # (b) With slow Git AND without GNU `timeout` on PATH, the actual post-merge hook still finishes within its portable wall-clock bound.
            real_git = shutil.which("git")
            assert real_git
            no_timeout_bin = root / "no-timeout-bin"
            no_timeout_bin.mkdir(parents=True, exist_ok=True)
            slow_git_marker = no_timeout_bin / "slow_git.invoked"
            slow_git_py = no_timeout_bin / "slow_git.py"
            slow_git_py.write_text(
                f"""import subprocess, sys, time
from pathlib import Path
args = sys.argv[1:]
if "log" in args or "--git-common-dir" in args:
    Path({str(slow_git_marker)!r}).write_text("invoked\\n", encoding="utf-8")
    time.sleep(10.0)
res = subprocess.run([{real_git!r}, *args])
sys.exit(res.returncode)
""",
                encoding="utf-8",
            )
            _write_cross_platform_shim(no_timeout_bin, "git", slow_git_py)
            _write_cross_platform_shim(no_timeout_bin, "python3")
            no_timeout_path = str(no_timeout_bin)
            self.assertIsNone(shutil.which("timeout", path=no_timeout_path))
            slow_env = {**env_git, "PATH": no_timeout_path}
            t_slow = time.monotonic()
            res_slow = subprocess.run(
                [bash_bin, str(hook_dst)],
                cwd=str(repo),
                text=True,
                capture_output=True,
                env=slow_env,
                check=False,
            )
            elapsed_slow = time.monotonic() - t_slow
            self.assertEqual(res_slow.returncode, 0, res_slow.stderr)
            self.assertTrue(
                slow_git_marker.is_file(),
                "slow_git.py shim was never invoked by post-merge hook",
            )
            self.assertLess(
                elapsed_slow,
                5.5,
                f"post-merge hook without GNU timeout stalled for {elapsed_slow:.2f}s on slow Git",
            )

            # (c) With lock released and normal Git (stale origin/main), the actual post-merge hook reconciles using local main!
            res_hook = subprocess.run(
                [bash_bin, str(hook_dst)],
                cwd=str(repo),
                text=True,
                capture_output=True,
                env=env_git,
                check=False,
            )
            self.assertEqual(res_hook.returncode, 0, res_hook.stderr)
            j_merged = json.loads((repo / "factory" / "jobs" / "local-hook-job" / "job.json").read_text(encoding="utf-8"))
            self.assertEqual(j_merged["stage"], "merged")
            self.assertTrue(j_merged.get("reconciled_externally"))

    def test_reconcile_slow_claim_and_combined_git_lock_deadlines(self) -> None:
        """Enforce one elapsed-time budget across slow claim cleanup, combined rev-parse + lock waits, and bare repo resolution."""
        real_git = shutil.which("git")
        assert real_git

        def _make_git_shim(bin_dir: Path, delay_check_expr: str, sleep_secs: float) -> None:
            bin_dir.mkdir(parents=True, exist_ok=True)
            py_file = bin_dir / "shim_git.py"
            py_file.write_text(
                f"""import subprocess, sys, time
args = sys.argv[1:]
if {delay_check_expr}:
    time.sleep({sleep_secs!r})
res = subprocess.run([{real_git!r}, *args])
sys.exit(res.returncode)
""",
                encoding="utf-8",
            )
            if os.name == "nt":
                (bin_dir / "git.cmd").write_text(
                    f'@echo off\r\n"{sys.executable}" "{py_file}" %*\r\n', encoding="utf-8"
                )
            else:
                shim = bin_dir / "git"
                shim.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{py_file}" "$@"\n', encoding="utf-8")
                shim.chmod(shim.stat().st_mode | stat.S_IEXEC)

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            repo, origin = _setup_repo_with_origin(root)

            # (a) Slow claim cleanup (`ls-remote` sleeps 3s) bounded by --deadline-seconds 1 -> valid JSON + safe retry
            claim_ident, claim_sha, wal_path = _create_remote_claim(
                repo, origin, "slow-claim-job", 420, owner="3" * 32, run="3" * 32
            )
            _write_job(
                repo,
                {
                    "id": "slow-claim-job",
                    "title": "Slow claim cleanup job",
                    "issue": 420,
                    "claim": claim_ident,
                    "stage": "needs-human",
                    "round": 1,
                    "branch": "factory/slow-claim-job",
                    "worktree": str(root / "wt" / "slow-claim-job"),
                    "pr_url": "https://github.com/K0V4C/Erwin/pull/420",
                    "pr_number": 420,
                    "created_at": "2026-04-16T10:00:00+00:00",
                    "updated_at": "2026-04-16T10:10:00+00:00",
                    "stage_spans": [{"stage": "build", "round": 1, "started_at": "2026-04-16T10:00:00+00:00", "ended_at": None}],
                    "history": [],
                },
            )
            fake_bin = root / "fake-bin-claim"
            _write_fake_gh(
                fake_bin,
                [
                    {
                        "number": 420,
                        "url": "https://github.com/K0V4C/Erwin/pull/420",
                        "state": "MERGED",
                        "mergedAt": "2026-04-16T12:00:00Z",
                        "mergeCommit": {"oid": "a" * 40},
                        "headRefName": "factory/slow-claim-job",
                        "baseRefName": "main",
                        "body": "Closes #420",
                    }
                ],
                issues_payload={420: {"number": 420, "state": "closed", "labels": []}},
            )
            _make_git_shim(fake_bin, "'ls-remote' in args and '--refs' in args", 3.5)
            env_slow_claim = {"PATH": f"{fake_bin}{os.pathsep}{os.environ.get('PATH', '')}"}
            t0 = time.monotonic()
            res1 = run_script("job", "--repo", str(repo), "reconcile", "--deadline-seconds", "1", env=env_slow_claim)
            elapsed1 = time.monotonic() - t0
            self.assertEqual(res1.returncode, 0, res1.stderr)
            self.assertLess(elapsed1, 3.0, f"Slow claim cleanup exceeded deadline ({elapsed1:.2f}s)")
            out1 = json.loads(res1.stdout)
            self.assertEqual([r["id"] for r in out1["reconciled"]], ["slow-claim-job"])
            self.assertEqual(out1["claims_released"], [])
            self.assertTrue(
                any("claim cleanup deferred" in err for err in out1["errors"]),
                f"Expected deferred claim error, got {out1['errors']}",
            )
            # Remote claim & WAL remain intact for safe retry
            self.assertEqual(_remote_claim_sha(origin, 420), claim_sha)
            self.assertEqual(json.loads(wal_path.read_text(encoding="utf-8"))["phase"], "acquired")

            # Safe retry with normal fast git releases the claim cleanly
            fast_gh_bin = root / "fast-gh-bin"
            _write_fake_gh(
                fast_gh_bin,
                [],
                issues_payload={420: {"number": 420, "state": "closed", "labels": []}},
            )
            env_fast = {"PATH": f"{fast_gh_bin}{os.pathsep}{os.environ.get('PATH', '')}"}
            res_retry = run_script("job", "--repo", str(repo), "reconcile", env=env_fast)
            self.assertEqual(res_retry.returncode, 0, res_retry.stderr)
            out_retry = json.loads(res_retry.stdout)
            self.assertEqual(out_retry["claims_released"], ["slow-claim-job"])
            self.assertIsNone(_remote_claim_sha(origin, 420))
            self.assertEqual(json.loads(wal_path.read_text(encoding="utf-8"))["phase"], "released")
            job_after = json.loads((repo / "factory" / "jobs" / "slow-claim-job" / "job.json").read_text(encoding="utf-8"))
            self.assertTrue(job_after.get("claim_released"))

            # (b) Combined slow `rev-parse --git-common-dir` (0.8s) + contended capacity_lock share ONE 1.5s budget
            _write_job(
                repo,
                {
                    "id": "lock-budget-job",
                    "title": "Combined lock budget",
                    "issue": None,
                    "stage": "needs-human",
                    "round": 1,
                    "branch": "factory/lock-budget-job",
                    "worktree": str(root / "wt" / "lock-budget-job"),
                    "pr_url": None,
                    "pr_number": None,
                    "created_at": "2026-04-16T10:00:00+00:00",
                    "updated_at": "2026-04-16T10:10:00+00:00",
                    "stage_spans": [],
                    "history": [],
                },
            )
            slow_rev_bin = root / "slow-rev-bin"
            _make_git_shim(slow_rev_bin, "'--git-common-dir' in args", 0.8)
            env_slow_rev = {"PATH": f"{slow_rev_bin}{os.pathsep}{os.environ.get('PATH', '')}"}
            import factory_lib

            t_lock = time.monotonic()
            with factory_lib.capacity_lock(repo):
                res_lock = run_script(
                    "job", "--repo", str(repo), "reconcile", "--offline", "--deadline-seconds", "1.5",
                    env=env_slow_rev,
                )
            elapsed_lock = time.monotonic() - t_lock
            self.assertEqual(res_lock.returncode, 0, res_lock.stderr)
            self.assertLess(elapsed_lock, 2.15, f"Combined rev-parse + lock wait exceeded budget ({elapsed_lock:.2f}s)")
            out_lock = json.loads(res_lock.stdout)
            skipped_lock = {s["id"]: s["reason"] for s in out_lock["skipped"]}
            self.assertEqual(skipped_lock.get("lock-budget-job"), "deadline_exceeded")
            self.assertTrue(out_lock["errors"])

            # (c) Bare `job reconcile` (without --repo) bounds `rev-parse --show-toplevel` within its deadline and prints valid JSON
            slow_top_bin = root / "slow-top-bin"
            _make_git_shim(slow_top_bin, "'--show-toplevel' in args", 3.5)
            env_slow_top = {**os.environ, "PATH": f"{slow_top_bin}{os.pathsep}{os.environ.get('PATH', '')}"}
            t_top = time.monotonic()
            res_top = subprocess.run(
                [sys.executable, str(REPO_ROOT / "factory" / "bin" / "job"), "reconcile", "--offline", "--deadline-seconds", "1"],
                cwd=str(repo),
                env=env_slow_top,
                text=True,
                capture_output=True,
                check=False,
            )
            elapsed_top = time.monotonic() - t_top
            self.assertEqual(res_top.returncode, 0, res_top.stderr)
            self.assertLess(elapsed_top, 3.0, f"Bare job reconcile repo resolution exceeded deadline ({elapsed_top:.2f}s)")
            out_top = json.loads(res_top.stdout)
            self.assertEqual(out_top["checked"], 0)
            self.assertTrue(out_top["offline_fallback"])
            self.assertTrue(any("resolving repository" in e for e in out_top["errors"]), out_top["errors"])

    def test_real_github_merge_pr_then_automatic_reconcile_then_transition_merged(self) -> None:
        """Run real `github merge-pr` -> automatic reconcile -> `job transition ... merged` with a valid claim."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            repo, origin = _setup_repo_with_origin(root)
            env_git = clean_git_env()

            job_id = "real-managed-merge"
            branch = f"factory/{job_id}"
            wt = root / "wt" / job_id
            wt.parent.mkdir(parents=True, exist_ok=True)
            subprocess.run(
                ["git", "-C", str(repo), "worktree", "add", "-b", branch, str(wt), "main"],
                check=True,
                capture_output=True,
                env=env_git,
            )
            (wt / "feature.txt").write_text("managed merge change\n", encoding="utf-8")
            subprocess.run(["git", "-C", str(wt), "add", "feature.txt"], check=True, env=env_git)
            subprocess.run(["git", "-C", str(wt), "commit", "-m", "feat: managed merge"], check=True, capture_output=True, env=env_git)
            head_sha = subprocess.check_output(
                ["git", "-C", str(wt), "rev-parse", "--verify", f"refs/heads/{branch}"],
                text=True,
                env=env_git,
            ).strip()

            claim_ident, claim_sha, wal_path = _create_remote_claim(
                repo, origin, job_id, 410, owner="4" * 32, run="4" * 32
            )
            merge_sha = "c" * 40
            stale_iso = "2020-01-01T00:00:00+00:00"
            _write_job(
                repo,
                {
                    "id": job_id,
                    "title": "Real managed merge with claim",
                    "issue": 410,
                    "claim": claim_ident,
                    "stage": "merging",
                    "round": 1,
                    "branch": branch,
                    "worktree": str(wt),
                    "pr_url": "https://github.com/K0V4C/Erwin/pull/410",
                    "pr_number": 410,
                    "created_at": stale_iso,
                    "updated_at": stale_iso,
                    "stage_spans": [{"stage": "merging", "round": 1, "started_at": stale_iso, "ended_at": None}],
                    "history": [],
                },
            )

            # Stateful fake `gh` handling REST PR get/merge, issue get/close, and `gh pr list`.
            fake_bin = root / "fake-gh-managed"
            fake_bin.mkdir(parents=True, exist_ok=True)
            state_file = fake_bin / "gh_state.json"
            state_file.write_text(
                json.dumps({"merged": False, "issue_state": "open", "merge_calls": 0, "close_calls": 0}),
                encoding="utf-8",
            )
            gh_py = fake_bin / "fake_gh.py"
            gh_py.write_text(
                f"""import json, sys
from pathlib import Path
args = sys.argv[1:]
sf = Path({str(state_file)!r})
st = json.loads(sf.read_text(encoding="utf-8"))
body = "Closes #410\\n<!-- erwin-claim:{claim_sha} -->"

if args[:2] == ["pr", "list"]:
    pr_item = {{
        "number": 410,
        "url": "https://github.com/K0V4C/Erwin/pull/410",
        "state": "MERGED" if st["merged"] else "OPEN",
        "mergedAt": "2026-04-16T12:00:00Z" if st["merged"] else None,
        "mergeCommit": {{"oid": {merge_sha!r}}} if st["merged"] else None,
        "headRefName": {branch!r},
        "baseRefName": "main",
        "body": body,
    }}
    print(json.dumps([pr_item]))
    sys.exit(0)

if args[:1] == ["api"]:
    method = "GET"
    if "--method" in args:
        method = args[args.index("--method") + 1]
    path = next(a for a in args[1:] if a.startswith("/repos/"))
    if path == "/repos/K0V4C/Erwin/pulls/410" and method == "GET":
        print(json.dumps({{
            "number": 410,
            "html_url": "https://github.com/K0V4C/Erwin/pull/410",
            "state": "closed" if st["merged"] else "open",
            "merged": st["merged"],
            "merge_commit_sha": {merge_sha!r} if st["merged"] else None,
            "head": {{"ref": {branch!r}, "sha": {head_sha!r}, "repo": {{"full_name": "K0V4C/Erwin"}}}},
            "base": {{"ref": "main", "repo": {{"full_name": "K0V4C/Erwin"}}}},
            "body": body,
        }}))
        sys.exit(0)
    if path == "/repos/K0V4C/Erwin/pulls/410/merge" and method == "PUT":
        st["merged"] = True
        st["merge_calls"] += 1
        sf.write_text(json.dumps(st), encoding="utf-8")
        print(json.dumps({{"merged": True, "sha": {merge_sha!r}}}))
        sys.exit(0)
    if path == "/repos/K0V4C/Erwin/issues/410" and method == "GET":
        print(json.dumps({{"number": 410, "state": st["issue_state"], "labels": []}}))
        sys.exit(0)
    if path == "/repos/K0V4C/Erwin/issues/410" and method == "PATCH":
        st["issue_state"] = "closed"
        st["close_calls"] += 1
        sf.write_text(json.dumps(st), encoding="utf-8")
        print(json.dumps({{"number": 410, "state": "closed", "labels": []}}))
        sys.exit(0)
sys.exit(1)
""",
                encoding="utf-8",
            )
            if os.name == "nt":
                (fake_bin / "gh.cmd").write_text(f'@echo off\r\n"{sys.executable}" "{gh_py}" %*\r\n', encoding="utf-8")
            else:
                gshim = fake_bin / "gh"
                gshim.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{gh_py}" "$@"\n', encoding="utf-8")
                gshim.chmod(gshim.stat().st_mode | stat.S_IEXEC)

            env = {"PATH": f"{fake_bin}{os.pathsep}{os.environ.get('PATH', '')}"}

            # 1) Real `github merge-pr` verifies claim, merges PR, writes merge_sha, and closes issue #410
            res_merge = run_script("github", "--repo", str(repo), "merge-pr", job_id, env=env)
            self.assertEqual(res_merge.returncode, 0, res_merge.stderr)
            merge_out = json.loads(res_merge.stdout)
            self.assertTrue(merge_out["merged"])
            self.assertEqual(merge_out["merge_sha"], merge_sha)
            self.assertEqual(_remote_claim_sha(origin, 410), claim_sha)
            st_after_merge = json.loads(state_file.read_text(encoding="utf-8"))
            self.assertEqual(st_after_merge["merge_calls"], 1)
            self.assertEqual(st_after_merge["close_calls"], 1)

            # 2) Automatic reconcile runs between `merge-pr` and `transition ... merged` -> MUST defer `merging` job!
            res_auto = run_script(
                "job", "--repo", str(repo), "reconcile", "--automatic", "--no-release-claims",
                env=env,
            )
            self.assertEqual(res_auto.returncode, 0, res_auto.stderr)
            out_auto = json.loads(res_auto.stdout)
            self.assertEqual(out_auto["reconciled"], [])
            self.assertEqual(
                {s["id"]: s["reason"] for s in out_auto["skipped"]}.get(job_id),
                "managed_merge_deferred_to_cli",
            )
            job_mid = json.loads((repo / "factory" / "jobs" / job_id / "job.json").read_text(encoding="utf-8"))
            self.assertEqual(job_mid["stage"], "merging")
            self.assertEqual(_remote_claim_sha(origin, 410), claim_sha)

            # 3) Real `job transition ... merged` runs durable-claim verify, merge-status, disposition check, and claim release!
            res_tr = run_script("job", "--repo", str(repo), "transition", job_id, "merged", env=env)
            self.assertEqual(res_tr.returncode, 0, res_tr.stderr)
            job_final = json.loads((repo / "factory" / "jobs" / job_id / "job.json").read_text(encoding="utf-8"))
            self.assertEqual(job_final["stage"], "merged")
            self.assertNotIn("reconciled_externally", job_final)
            self.assertIsNone(_remote_claim_sha(origin, 410))
            self.assertEqual(json.loads(wal_path.read_text(encoding="utf-8"))["phase"], "released")

    def test_reconcile_more_than_five_missing_prs_advances_cursor_fairly(self) -> None:
        """With >5 missing PRs where the first 5 stay unresolved, bulk reconcile surfaces deferred recovery and reaches the 6th on the next pass."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            repo, _ = _setup_repo_with_origin(root)

            prs_payload: list[dict] = []
            for idx in range(1, 7):
                pr_num = 500 + idx
                jid = f"missing-pr-{idx}"
                _write_job(
                    repo,
                    {
                        "id": jid,
                        "title": f"Missing PR {idx}",
                        "issue": None,
                        "stage": "needs-human",
                        "round": 1,
                        "branch": f"factory/{jid}",
                        "worktree": str(root / "wt" / jid),
                        "pr_url": f"https://github.com/K0V4C/Erwin/pull/{pr_num}",
                        "pr_number": pr_num,
                        "created_at": "2026-04-16T10:00:00+00:00",
                        "updated_at": "2026-04-16T10:10:00+00:00",
                        "stage_spans": [{"stage": "build", "round": 1, "started_at": "2026-04-16T10:00:00+00:00", "ended_at": None}],
                        "history": [],
                    },
                )
                prs_payload.append(
                    {
                        "number": pr_num,
                        "url": f"https://github.com/K0V4C/Erwin/pull/{pr_num}",
                        "state": "MERGED",
                        "mergedAt": f"2026-04-16T12:0{idx}:00Z",
                        "mergeCommit": {"oid": f"{idx}" * 40},
                        "headRefName": f"factory/{jid}",
                        # First 5 target a different base (never reconcile); 6th targets main!
                        "baseRefName": "main" if idx == 6 else "release/1.0",
                        "body": "",
                    }
                )

            fake_bin = root / "fake-bin-cap"
            _write_fake_gh(fake_bin, prs_payload, list_prs_payload=[])
            env = {"PATH": f"{fake_bin}{os.pathsep}{os.environ.get('PATH', '')}"}

            # Pass 1: looks up 501..505 (all mismatch), defers 506 with explicit job ID + CLI recovery hint
            res1 = run_script("job", "--repo", str(repo), "reconcile", env=env)
            self.assertEqual(res1.returncode, 0, res1.stderr)
            out1 = json.loads(res1.stdout)
            self.assertEqual(out1["reconciled"], [])
            skipped1 = {s["id"]: s for s in out1["skipped"]}
            for idx in range(1, 6):
                self.assertEqual(skipped1[f"missing-pr-{idx}"]["reason"], "pr_identity_mismatch")
            self.assertEqual(skipped1["missing-pr-6"]["reason"], "targeted_lookup_deferred")
            self.assertEqual(skipped1["missing-pr-6"]["recovery"], "./factory/bin/job reconcile missing-pr-6")
            self.assertEqual(
                out1["deferred_targeted_lookups"],
                [{"id": "missing-pr-6", "pr_number": 506, "recovery": "./factory/bin/job reconcile missing-pr-6"}],
            )
            self.assertTrue(any("targeted PR lookup cap (5) reached" in e for e in out1["errors"]))

            # Pass 2: fair cursor advances past 505 and looks up 506 -> reconciles missing-pr-6!
            res2 = run_script("job", "--repo", str(repo), "reconcile", env=env)
            self.assertEqual(res2.returncode, 0, res2.stderr)
            out2 = json.loads(res2.stdout)
            self.assertEqual([r["id"] for r in out2["reconciled"]], ["missing-pr-6"])
            j6 = json.loads((repo / "factory" / "jobs" / "missing-pr-6" / "job.json").read_text(encoding="utf-8"))
            self.assertEqual(j6["stage"], "merged")
            for idx in range(1, 6):
                j_other = json.loads((repo / "factory" / "jobs" / f"missing-pr-{idx}" / "job.json").read_text(encoding="utf-8"))
                self.assertEqual(j_other["stage"], "needs-human")

    def test_post_merge_hook_enforces_wrapper_timeout_when_job_hangs(self) -> None:
        """Prove .githooks/post-merge terminates a SIGTERM-ignoring hanging job within 3.0s+0.5s AND bounds hanging python3 probes."""
        bash_bin = _find_bash()
        self.assertIsNotNone(bash_bin, "bash is required to execute .githooks/post-merge")
        real_git = shutil.which("git")
        assert real_git

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            repo, _ = _setup_repo_with_origin(root)
            env_git = clean_git_env()

            (repo / "factory" / "bin").mkdir(parents=True, exist_ok=True)
            pg_path = repo / "factory" / "bin" / "prompt-guard"
            if pg_path.exists():
                pg_path.unlink()

            started_marker = root / "hook_job_started.flag"
            finished_marker = root / "hook_job_finished.flag"
            job_pid_file = root / "hook_job.pid"
            hanging_job = repo / "factory" / "bin" / "job"
            hanging_job.write_text(
                f"""#!/usr/bin/env python3
import os, signal, time
from pathlib import Path
if hasattr(signal, "SIGTERM"):
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
Path({str(job_pid_file)!r}).write_text(str(os.getpid()), encoding="utf-8")
Path({str(started_marker)!r}).write_text("started\\n", encoding="utf-8")
time.sleep(10.0)
Path({str(finished_marker)!r}).write_text("finished\\n", encoding="utf-8")
""",
                encoding="utf-8",
                newline="\n",
            )
            hanging_job.chmod(hanging_job.stat().st_mode | stat.S_IEXEC)

            hook_dst = repo / ".githooks" / "post-merge"
            hook_dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(REPO_ROOT / ".githooks" / "post-merge", hook_dst)

            # (a) PATH without GNU timeout, with a failing python3 stub and working python shim:
            # hook must kill the SIGTERM-ignoring hanging job within 3.0s + single 0.5s grace.
            hook_bin = root / "hook-bin"
            hook_bin.mkdir(parents=True, exist_ok=True)
            git_pass_py = hook_bin / "git_pass.py"
            git_pass_py.write_text(
                f"import subprocess, sys\nsys.exit(subprocess.run([{real_git!r}, *sys.argv[1:]]).returncode)\n",
                encoding="utf-8",
            )
            _write_cross_platform_shim(hook_bin, "git", git_pass_py)

            bad_py3 = hook_bin / "python3"
            bad_py3.write_text("#!/bin/sh\nexit 1\n", encoding="utf-8", newline="\n")
            bad_py3.chmod(bad_py3.stat().st_mode | stat.S_IEXEC)
            if os.name == "nt":
                (hook_bin / "python3.cmd").write_text("@echo off\r\nexit /b 1\r\n", encoding="utf-8")
            _write_cross_platform_shim(hook_bin, "python")

            self.assertIsNone(shutil.which("timeout", path=str(hook_bin)))
            hook_env = {**env_git, "PATH": str(hook_bin)}
            t0 = time.monotonic()
            res = subprocess.run(
                [bash_bin, str(hook_dst)],
                cwd=str(repo),
                text=True,
                capture_output=True,
                env=hook_env,
                check=False,
            )
            elapsed = time.monotonic() - t0
            self.assertEqual(res.returncode, 0, res.stderr)
            self.assertTrue(started_marker.is_file(), "post-merge hook did not launch factory/bin/job")
            self.assertFalse(finished_marker.is_file(), "hanging job was NOT terminated by post-merge wrapper")
            self.assertTrue(job_pid_file.is_file(), "hanging job did not record its PID")
            job_pid = int(job_pid_file.read_text(encoding="utf-8").strip())
            self.assertTrue(
                _wait_pid_dead(job_pid, timeout=0.5),
                f"hanging job PID {job_pid} is still alive after post-merge returned",
            )
            self.assertGreaterEqual(elapsed, 2.5, f"hook returned unexpectedly early ({elapsed:.2f}s)")
            self.assertLess(elapsed, 4.5, f"post-merge wrapper exceeded 3.0s+0.5s cap ({elapsed:.2f}s)")

            # (b) Hanging python3 probe stub (sleeps 10s) must time out quickly (~1s), be killed,
            # and fall back cleanly to working `python` to invoke factory/bin/job.
            fast_job_marker = root / "fast_job_ran.flag"
            hanging_job.write_text(
                f"""#!/usr/bin/env python3
from pathlib import Path
Path({str(fast_job_marker)!r}).write_text("ran\\n", encoding="utf-8")
""",
                encoding="utf-8",
                newline="\n",
            )
            hanging_job.chmod(hanging_job.stat().st_mode | stat.S_IEXEC)

            probe_bin = root / "probe-bin"
            probe_bin.mkdir(parents=True, exist_ok=True)
            _write_cross_platform_shim(probe_bin, "git", git_pass_py)
            _write_cross_platform_shim(probe_bin, "python")
            probe_pid_file = root / "hanging_probe.pid"
            hang_probe_py = probe_bin / "hang_probe.py"
            hang_probe_py.write_text(
                f"""import os, time
from pathlib import Path
Path({str(probe_pid_file)!r}).write_text(str(os.getpid()), encoding="utf-8")
time.sleep(10.0)
""",
                encoding="utf-8",
            )
            _write_cross_platform_shim(probe_bin, "python3", hang_probe_py)

            t_probe = time.monotonic()
            res_probe = subprocess.run(
                [bash_bin, str(hook_dst)],
                cwd=str(repo),
                text=True,
                capture_output=True,
                env={**env_git, "PATH": str(probe_bin)},
                check=False,
            )
            elapsed_probe = time.monotonic() - t_probe
            self.assertEqual(res_probe.returncode, 0, res_probe.stderr)
            self.assertTrue(fast_job_marker.is_file(), "post-merge did not fall back to working python after hanging python3 probe")
            self.assertLess(elapsed_probe, 2.5, f"hanging python3 probe stalled post-merge for {elapsed_probe:.2f}s")
            self.assertTrue(probe_pid_file.is_file(), "hanging python3 probe stub was never invoked")
            probe_pid = int(probe_pid_file.read_text(encoding="utf-8").strip())
            self.assertTrue(
                _wait_pid_dead(probe_pid, timeout=0.5),
                f"hanging python3 probe PID {probe_pid} is still alive after fallback",
            )

            # (b2) Delayed-PID hanging python3 probe must share a single 1s deadline (not two separate 1s waits)
            fast_job_marker.unlink(missing_ok=True)
            delayed_pid_file = root / "delayed_probe.pid"
            delayed_probe_py = probe_bin / "delayed_probe.py"
            delayed_probe_py.write_text(
                f"""import os, time
from pathlib import Path
time.sleep(0.55)
Path({str(delayed_pid_file)!r}).write_text(str(os.getpid()), encoding="utf-8")
time.sleep(10.0)
""",
                encoding="utf-8",
            )
            _write_cross_platform_shim(probe_bin, "python3", delayed_probe_py)
            t_delayed = time.monotonic()
            res_delayed = subprocess.run(
                [bash_bin, str(hook_dst)],
                cwd=str(repo),
                text=True,
                capture_output=True,
                env={**env_git, "PATH": str(probe_bin)},
                check=False,
            )
            elapsed_delayed = time.monotonic() - t_delayed
            self.assertEqual(res_delayed.returncode, 0, res_delayed.stderr)
            self.assertTrue(
                fast_job_marker.is_file(),
                "post-merge did not fall back to working python after delayed-PID hanging python3 probe",
            )
            self.assertLess(
                elapsed_delayed,
                1.65,
                f"delayed-PID probe used dual timeout instead of a single 1s deadline ({elapsed_delayed:.2f}s)",
            )
            self.assertTrue(delayed_pid_file.is_file(), "delayed-PID python3 probe stub did not write PID")
            delayed_pid = int(delayed_pid_file.read_text(encoding="utf-8").strip())
            self.assertTrue(
                _wait_pid_dead(delayed_pid, timeout=0.5),
                f"delayed-PID probe PID {delayed_pid} is still alive after fallback",
            )

            # (c) POSIX: direct job child exits promptly on SIGTERM while a same-process-group grandchild
            # ignores SIGTERM; post-merge must still SIGKILL the process group within its 0.5s grace budget.
            if os.name == "posix":
                gc_pid_file = root / "sigterm_gc.pid"
                gc_job_script = f"""#!/usr/bin/env python3
import os, signal, subprocess, sys, time
from pathlib import Path
gc = subprocess.Popen([
    sys.executable, "-c",
    "import os, signal, time; from pathlib import Path; "
    "signal.signal(signal.SIGTERM, signal.SIG_IGN); "
    "Path({str(gc_pid_file)!r}).write_text(str(os.getpid()), encoding='utf-8'); "
    "time.sleep(10.0)",
])
signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
time.sleep(10.0)
"""
                hanging_job.write_text(gc_job_script, encoding="utf-8", newline="\n")
                hanging_job.chmod(hanging_job.stat().st_mode | stat.S_IEXEC)
                t_gc = time.monotonic()
                res_gc = subprocess.run(
                    [bash_bin, str(hook_dst)],
                    cwd=str(repo),
                    text=True,
                    capture_output=True,
                    env=hook_env,
                    check=False,
                )
                elapsed_gc = time.monotonic() - t_gc
                try:
                    self.assertEqual(res_gc.returncode, 0, res_gc.stderr)
                    self.assertTrue(gc_pid_file.is_file(), "same-group grandchild did not record its PID")
                    gc_pid = int(gc_pid_file.read_text(encoding="utf-8").strip())
                    self.assertTrue(
                        _wait_pid_dead(gc_pid, timeout=0.5),
                        f"SIGTERM-ignoring same-group grandchild PID {gc_pid} survived post-merge cleanup",
                    )
                    self.assertLess(elapsed_gc, 4.5, f"post-merge group-SIGKILL cleanup exceeded cap ({elapsed_gc:.2f}s)")
                finally:
                    if gc_pid_file.is_file():
                        gc_pid = int(gc_pid_file.read_text(encoding="utf-8").strip())
                        if _is_pid_alive(gc_pid):
                            try:
                                os.kill(gc_pid, 9)
                            except OSError:
                                pass

    def test_reconcile_trickling_rest_total_deadline_preserves_offline_fallback(self) -> None:
        """Trickling REST responses (1 byte / 0.08s) must hit the total deadline and preserve the offline Git fallback reserve."""
        stop_trickle = threading.Event()
        trickle_hits = {"count": 0}

        class TricklingHandler(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args) -> None:
                return

            def do_GET(self) -> None:
                trickle_hits["count"] += 1
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", "500")
                self.end_headers()
                try:
                    for _ in range(60):
                        if stop_trickle.is_set():
                            break
                        self.wfile.write(b" ")
                        self.wfile.flush()
                        time.sleep(0.08)
                except OSError:
                    pass

        server = ThreadingHTTPServer(("127.0.0.1", 0), TricklingHandler)
        port = server.server_address[1]
        srv_thread = threading.Thread(target=server.serve_forever, daemon=True)
        srv_thread.start()

        job_mod = _load_script_module("job")
        try:
            # 1) Direct _github_rest_get total-deadline check against trickling server
            t_direct = time.monotonic()
            with self.assertRaises(TimeoutError):
                job_mod._github_rest_get(
                    f"http://127.0.0.1:{port}/repos/K0V4C/Erwin/pulls",
                    "fake-token",
                    deadline_mono=time.monotonic() + 0.45,
                )
            direct_elapsed = time.monotonic() - t_direct
            self.assertLess(direct_elapsed, 1.1, f"Trickling REST overran total deadline ({direct_elapsed:.2f}s)")

            # 2) End-to-end cmd_reconcile: trickling REST times out at net_deadline and offline Git fallback reconciles the merge
            with tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                repo, _ = _setup_repo_with_origin(root)
                env_git = clean_git_env()

                subprocess.run(["git", "-C", str(repo), "checkout", "-b", "factory/trickle-fallback"], check=True, capture_output=True, env=env_git)
                (repo / "trickle.txt").write_text("merged locally\n", encoding="utf-8")
                subprocess.run(["git", "-C", str(repo), "add", "trickle.txt"], check=True, env=env_git)
                subprocess.run(["git", "-C", str(repo), "commit", "-m", "feat: trickle fallback"], check=True, capture_output=True, env=env_git)
                subprocess.run(["git", "-C", str(repo), "checkout", "main"], check=True, capture_output=True, env=env_git)
                subprocess.run(
                    ["git", "-C", str(repo), "merge", "--no-ff", "factory/trickle-fallback", "-m", "Merge pull request #777 from K0V4C/factory/trickle-fallback"],
                    check=True,
                    capture_output=True,
                    env=env_git,
                )
                subprocess.run(["git", "-C", str(repo), "push", "origin", "main"], check=True, capture_output=True, env=env_git)

                _write_job(
                    repo,
                    {
                        "id": "trickle-fallback",
                        "title": "Trickling REST fallback job",
                        "issue": None,
                        "stage": "needs-human",
                        "round": 1,
                        "branch": "factory/trickle-fallback",
                        "worktree": str(root / "wt" / "trickle-fallback"),
                        "pr_url": None,
                        "pr_number": 777,
                        "created_at": "2020-01-01T00:00:00+00:00",
                        "updated_at": "2020-01-01T01:00:00+00:00",
                        "stage_spans": [{"stage": "build", "round": 1, "started_at": "2020-01-01T00:00:00+00:00", "ended_at": None}],
                        "history": [],
                    },
                )

                no_gh = _build_no_gh_env(root / "git-only")
                old_env = {k: os.environ.get(k) for k in ("PATH", "GH_TOKEN", "GITHUB_TOKEN")}
                old_base = job_mod.GITHUB_API_BASE
                os.environ["PATH"] = no_gh["PATH"]
                os.environ["GH_TOKEN"] = "fake-rest-token"
                os.environ["GITHUB_TOKEN"] = ""
                job_mod.GITHUB_API_BASE = f"http://127.0.0.1:{port}"
                try:
                    cfg = job_mod.load_config(repo)
                    t_rec = time.monotonic()
                    rec_args = argparse.Namespace(
                        job_id=None,
                        offline=False,
                        dry_run=False,
                        no_release_claims=True,
                        automatic=False,
                        non_blocking=False,
                        prefer_local_base=False,
                        deadline_seconds=1.5,
                        _deadline_mono=t_rec + 1.5,
                    )
                    buf = io.StringIO()
                    with contextlib.redirect_stdout(buf):
                        job_mod.cmd_reconcile(repo, cfg, rec_args)
                    rec_elapsed = time.monotonic() - t_rec
                finally:
                    job_mod.GITHUB_API_BASE = old_base
                    for k, v in old_env.items():
                        if v is None:
                            os.environ.pop(k, None)
                        else:
                            os.environ[k] = v

                out = json.loads(buf.getvalue())
                self.assertGreaterEqual(trickle_hits["count"], 2)
                self.assertTrue(out["offline_fallback"], f"Expected offline fallback after trickling REST: {out}")
                self.assertEqual([r["id"] for r in out["reconciled"]], ["trickle-fallback"])
                self.assertLess(rec_elapsed, 1.9, f"Trickling REST consumed offline fallback reserve ({rec_elapsed:.2f}s)")
                j_after = json.loads((repo / "factory" / "jobs" / "trickle-fallback" / "job.json").read_text(encoding="utf-8"))
                self.assertEqual(j_after["stage"], "merged")
        finally:
            stop_trickle.set()
            server.shutdown()
            server.server_close()

    def test_reconcile_chunked_trickling_rest_deadline_preserves_offline_fallback(self) -> None:
        """Chunked-transfer trickling REST responses must actively cancel blocked reads and preserve offline fallback."""
        stop_trickle = threading.Event()
        client_disconnected = threading.Event()
        chunked_hits = {"count": 0}

        class ChunkedTricklingHandler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, format: str, *args) -> None:
                return

            def do_GET(self) -> None:
                chunked_hits["count"] += 1
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Transfer-Encoding", "chunked")
                self.end_headers()
                try:
                    # Trickle an unfinished chunk-size header (no CRLF) across the caller's deadline
                    # so HTTPResponse.read1() stays blocked across expiry and requires active socket shutdown.
                    trickle_end = time.monotonic() + 4.0
                    while not stop_trickle.is_set() and time.monotonic() < trickle_end:
                        self.wfile.write(b"0")
                        self.wfile.flush()
                        stop_trickle.wait(timeout=0.05)
                except OSError:
                    client_disconnected.set()

        server = ThreadingHTTPServer(("127.0.0.1", 0), ChunkedTricklingHandler)
        port = server.server_address[1]
        srv_thread = threading.Thread(target=server.serve_forever, daemon=True)
        srv_thread.start()

        job_mod = _load_script_module("job")
        try:
            # 1) Direct _github_rest_get returns strictly within the REST deadline while blocked inside read1()
            #    and actively disconnects the client before the 4s fixture finishes trickling.
            client_disconnected.clear()
            t_direct = time.monotonic()
            with self.assertRaises(TimeoutError):
                job_mod._github_rest_get(
                    f"http://127.0.0.1:{port}/repos/K0V4C/Erwin/pulls",
                    "fake-token",
                    deadline_mono=time.monotonic() + 0.35,
                )
            direct_elapsed = time.monotonic() - t_direct
            self.assertLess(direct_elapsed, 0.85, f"Chunked trickling REST blocked deadline thread ({direct_elapsed:.2f}s)")
            self.assertTrue(
                client_disconnected.wait(timeout=1.0),
                "Server fixture did not observe active client disconnect before trickle completion",
            )

            # 2) End-to-end cmd_reconcile: chunked trickling REST times out on net_deadline and offline Git fallback succeeds
            with tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                repo, _ = _setup_repo_with_origin(root)
                env_git = clean_git_env()

                subprocess.run(["git", "-C", str(repo), "checkout", "-b", "factory/chunked-fallback"], check=True, capture_output=True, env=env_git)
                (repo / "chunked.txt").write_text("merged locally\n", encoding="utf-8")
                subprocess.run(["git", "-C", str(repo), "add", "chunked.txt"], check=True, env=env_git)
                subprocess.run(["git", "-C", str(repo), "commit", "-m", "feat: chunked fallback"], check=True, capture_output=True, env=env_git)
                subprocess.run(["git", "-C", str(repo), "checkout", "main"], check=True, capture_output=True, env=env_git)
                subprocess.run(
                    ["git", "-C", str(repo), "merge", "--no-ff", "factory/chunked-fallback", "-m", "Merge pull request #778 from K0V4C/factory/chunked-fallback"],
                    check=True,
                    capture_output=True,
                    env=env_git,
                )
                subprocess.run(["git", "-C", str(repo), "push", "origin", "main"], check=True, capture_output=True, env=env_git)

                _write_job(
                    repo,
                    {
                        "id": "chunked-fallback",
                        "title": "Chunked trickling REST fallback job",
                        "issue": None,
                        "stage": "needs-human",
                        "round": 1,
                        "branch": "factory/chunked-fallback",
                        "worktree": str(root / "wt" / "chunked-fallback"),
                        "pr_url": None,
                        "pr_number": 778,
                        "created_at": "2020-01-01T00:00:00+00:00",
                        "updated_at": "2020-01-01T01:00:00+00:00",
                        "stage_spans": [{"stage": "build", "round": 1, "started_at": "2020-01-01T00:00:00+00:00", "ended_at": None}],
                        "history": [],
                    },
                )

                no_gh = _build_no_gh_env(root / "git-only")
                old_env = {k: os.environ.get(k) for k in ("PATH", "GH_TOKEN", "GITHUB_TOKEN")}
                old_base = job_mod.GITHUB_API_BASE
                os.environ["PATH"] = no_gh["PATH"]
                os.environ["GH_TOKEN"] = "fake-rest-token"
                os.environ["GITHUB_TOKEN"] = ""
                job_mod.GITHUB_API_BASE = f"http://127.0.0.1:{port}"
                try:
                    cfg = job_mod.load_config(repo)
                    t_rec = time.monotonic()
                    rec_args = argparse.Namespace(
                        job_id=None,
                        offline=False,
                        dry_run=False,
                        no_release_claims=True,
                        automatic=False,
                        non_blocking=False,
                        prefer_local_base=False,
                        deadline_seconds=1.5,
                        _deadline_mono=t_rec + 1.5,
                    )
                    buf = io.StringIO()
                    with contextlib.redirect_stdout(buf):
                        job_mod.cmd_reconcile(repo, cfg, rec_args)
                    rec_elapsed = time.monotonic() - t_rec
                finally:
                    job_mod.GITHUB_API_BASE = old_base
                    for k, v in old_env.items():
                        if v is None:
                            os.environ.pop(k, None)
                        else:
                            os.environ[k] = v

                out = json.loads(buf.getvalue())
                self.assertGreaterEqual(chunked_hits["count"], 2)
                self.assertTrue(out["offline_fallback"], f"Expected offline fallback after chunked trickling REST: {out}")
                self.assertEqual([r["id"] for r in out["reconciled"]], ["chunked-fallback"])
                self.assertLess(rec_elapsed, 1.9, f"Chunked trickling REST consumed offline fallback reserve ({rec_elapsed:.2f}s)")
                j_after = json.loads((repo / "factory" / "jobs" / "chunked-fallback" / "job.json").read_text(encoding="utf-8"))
                self.assertEqual(j_after["stage"], "merged")
        finally:
            stop_trickle.set()
            server.shutdown()
            server.server_close()

    def test_reconcile_truncated_chunked_rest_incomplete_read_falls_back_offline(self) -> None:
        """Truncated chunked REST responses (http.client.IncompleteRead) must fall back cleanly to offline Git reconciliation."""
        mode = {"list_ok": False}

        class TruncatedChunkedHandler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, format: str, *args) -> None:
                return

            def do_GET(self) -> None:
                if mode["list_ok"] and "/pulls?" in self.path:
                    body = b"[]"
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Transfer-Encoding", "chunked")
                self.end_headers()
                try:
                    # Advertise a 16-byte chunk, send only 1 byte, then close to trigger http.client.IncompleteRead.
                    self.wfile.write(b"10\r\n[")
                    self.wfile.flush()
                except OSError:
                    pass
                self.close_connection = True

        server = ThreadingHTTPServer(("127.0.0.1", 0), TruncatedChunkedHandler)
        port = server.server_address[1]
        srv_thread = threading.Thread(target=server.serve_forever, daemon=True)
        srv_thread.start()

        job_mod = _load_script_module("job")
        try:
            # 1) Direct _github_rest_get raises http.client.IncompleteRead
            with self.assertRaises(http.client.IncompleteRead):
                job_mod._github_rest_get(
                    f"http://127.0.0.1:{port}/repos/K0V4C/Erwin/pulls",
                    "fake-token",
                    deadline_mono=time.monotonic() + 2.0,
                )

            with tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                repo, _ = _setup_repo_with_origin(root)
                env_git = clean_git_env()

                subprocess.run(["git", "-C", str(repo), "checkout", "-b", "factory/trunc-chunked"], check=True, capture_output=True, env=env_git)
                (repo / "trunc.txt").write_text("merged locally\n", encoding="utf-8")
                subprocess.run(["git", "-C", str(repo), "add", "trunc.txt"], check=True, env=env_git)
                subprocess.run(["git", "-C", str(repo), "commit", "-m", "feat: truncated chunked"], check=True, capture_output=True, env=env_git)
                subprocess.run(["git", "-C", str(repo), "checkout", "main"], check=True, capture_output=True, env=env_git)
                subprocess.run(
                    ["git", "-C", str(repo), "merge", "--no-ff", "factory/trunc-chunked", "-m", "Merge pull request #779 from K0V4C/factory/trunc-chunked"],
                    check=True,
                    capture_output=True,
                    env=env_git,
                )
                subprocess.run(["git", "-C", str(repo), "push", "origin", "main"], check=True, capture_output=True, env=env_git)

                _write_job(
                    repo,
                    {
                        "id": "trunc-chunked",
                        "title": "Truncated chunked REST fallback job",
                        "issue": None,
                        "stage": "needs-human",
                        "round": 1,
                        "branch": "factory/trunc-chunked",
                        "worktree": str(root / "wt" / "trunc-chunked"),
                        "pr_url": None,
                        "pr_number": 779,
                        "created_at": "2020-01-01T00:00:00+00:00",
                        "updated_at": "2020-01-01T01:00:00+00:00",
                        "stage_spans": [{"stage": "build", "round": 1, "started_at": "2020-01-01T00:00:00+00:00", "ended_at": None}],
                        "history": [],
                    },
                )

                no_gh = _build_no_gh_env(root / "git-only")
                old_env = {k: os.environ.get(k) for k in ("PATH", "GH_TOKEN", "GITHUB_TOKEN")}
                old_base = job_mod.GITHUB_API_BASE
                os.environ["PATH"] = no_gh["PATH"]
                os.environ["GH_TOKEN"] = "fake-rest-token"
                os.environ["GITHUB_TOKEN"] = ""
                job_mod.GITHUB_API_BASE = f"http://127.0.0.1:{port}"
                try:
                    cfg = job_mod.load_config(repo)
                    # 2a) Truncated chunked response on targeted PR lookup is caught cleanly without crashing
                    mode["list_ok"] = True
                    targeted_errors: list[str] = []
                    by_b, by_n, off_fb, _last_pr, _def = job_mod._fetch_github_prs(
                        cfg,
                        {779},
                        net_deadline_mono=time.monotonic() + 3.0,
                        errors=targeted_errors,
                    )
                    self.assertFalse(off_fb)
                    self.assertEqual(by_b, {})
                    self.assertEqual(by_n, {})
                    self.assertTrue(
                        any("PR #779 failed" in e for e in targeted_errors),
                        f"Expected targeted REST error for truncated PR #779: {targeted_errors}",
                    )

                    # 2b) Truncated chunked response on list endpoint preserves local Git offline fallback
                    mode["list_ok"] = False
                    t_rec = time.monotonic()
                    rec_args = argparse.Namespace(
                        job_id=None,
                        offline=False,
                        dry_run=False,
                        no_release_claims=True,
                        automatic=False,
                        non_blocking=False,
                        prefer_local_base=False,
                        deadline_seconds=3.0,
                        _deadline_mono=t_rec + 3.0,
                    )
                    buf = io.StringIO()
                    with contextlib.redirect_stdout(buf):
                        job_mod.cmd_reconcile(repo, cfg, rec_args)
                finally:
                    job_mod.GITHUB_API_BASE = old_base
                    for k, v in old_env.items():
                        if v is None:
                            os.environ.pop(k, None)
                        else:
                            os.environ[k] = v

                out = json.loads(buf.getvalue())
                self.assertTrue(out["offline_fallback"], f"Expected offline fallback after IncompleteRead: {out}")
                self.assertTrue(any("GitHub REST error:" in e for e in out["errors"]), out["errors"])
                self.assertEqual([r["id"] for r in out["reconciled"]], ["trunc-chunked"])
                j_after = json.loads((repo / "factory" / "jobs" / "trunc-chunked" / "job.json").read_text(encoding="utf-8"))
                self.assertEqual(j_after["stage"], "merged")
        finally:
            server.shutdown()
            server.server_close()

    def test_run_bounded_subprocess_does_not_hang_on_descendant_pipes(self) -> None:
        """run_bounded_subprocess must return promptly with intact snapshot reads and kill timed-out grandchildren."""
        import factory_lib

        # (a) Direct child writes output, spawns a surviving grandchild explicitly inheriting and actively writing
        # to stdout/stderr, waits for grandchild readiness, and exits 0; independent snapshot reads must not hang or clobber output.
        with tempfile.TemporaryDirectory() as tmp:
            gc_pid_file = Path(tmp) / "gc.pid"
            gc_ready_file = Path(tmp) / "gc.ready"
            gc_noise = (
                "import os, sys, time\n"
                "from pathlib import Path\n"
                f"Path({str(gc_pid_file)!r}).write_text(str(os.getpid()), encoding='utf-8')\n"
                "sys.stdout.write('gc-noise\\n')\n"
                "sys.stdout.flush()\n"
                "sys.stderr.write('gc-err\\n')\n"
                "sys.stderr.flush()\n"
                f"Path({str(gc_ready_file)!r}).write_text('ready', encoding='utf-8')\n"
                "end = time.monotonic() + 10.0\n"
                "while time.monotonic() < end:\n"
                "    sys.stdout.write('gc-noise\\n')\n"
                "    sys.stdout.flush()\n"
                "    sys.stderr.write('gc-err\\n')\n"
                "    sys.stderr.flush()\n"
                "    time.sleep(0.01)\n"
            )
            exit_code = (
                "import subprocess, sys, time\n"
                "from pathlib import Path\n"
                "print('parent-done', flush=True)\n"
                f"subprocess.Popen([sys.executable, '-c', {gc_noise!r}], stdout=None, stderr=None)\n"
                "deadline = time.monotonic() + 2.0\n"
                f"ready = Path({str(gc_ready_file)!r})\n"
                "while not ready.is_file() and time.monotonic() < deadline:\n"
                "    time.sleep(0.01)\n"
            )
            t_exit = time.monotonic()
            res = factory_lib.run_bounded_subprocess([sys.executable, "-c", exit_code], timeout=3.0)
            elapsed_exit = time.monotonic() - t_exit
            try:
                self.assertEqual(res.returncode, 0)
                self.assertTrue(gc_ready_file.is_file(), "grandchild writer did not reach active write loop")
                self.assertTrue(
                    res.stdout.startswith("parent-done\n"),
                    f"Expected parent output intact at start of capture snapshot, got: {res.stdout[:80]!r}",
                )
                self.assertIn("gc-noise\n", res.stdout)
                self.assertIn("gc-err\n", res.stderr)
                self.assertLess(
                    elapsed_exit,
                    2.0,
                    f"run_bounded_subprocess stalled after exited parent left surviving active writer ({elapsed_exit:.2f}s)",
                )
                gc_pid = int(gc_pid_file.read_text(encoding="utf-8").strip())
                self.assertTrue(_is_pid_alive(gc_pid), "grandchild writer should still be active when snapshot completes")
            finally:
                if gc_pid_file.is_file():
                    gc_pid = int(gc_pid_file.read_text(encoding="utf-8").strip())
                    if _is_pid_alive(gc_pid):
                        if os.name == "nt":
                            subprocess.run(
                                ["taskkill", "/PID", str(gc_pid), "/T", "/F"],
                                stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL,
                                check=False,
                            )
                        else:
                            try:
                                os.kill(gc_pid, 9)
                            except OSError:
                                pass

        # (b) Direct child spawns a 10s-sleeping grandchild inheriting stdout/stderr and itself hangs past timeout:
        # must raise TimeoutExpired within the shared deadline AND actually kill the grandchild process.
        with tempfile.TemporaryDirectory() as tmp:
            gc_pid_file_b = Path(tmp) / "gc_timeout.pid"
            hang_code = (
                "import subprocess, sys, time; "
                "p = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(10.0)'], stdout=None, stderr=None); "
                f"f = open({str(gc_pid_file_b)!r}, 'w'); f.write(str(p.pid)); f.flush(); f.close(); "
                "time.sleep(10.0)"
            )
            t0 = time.monotonic()
            with self.assertRaises(subprocess.TimeoutExpired):
                factory_lib.run_bounded_subprocess([sys.executable, "-c", hang_code], timeout=0.35)
            elapsed = time.monotonic() - t0
            try:
                self.assertLess(elapsed, 0.85, f"run_bounded_subprocess stalled on descendant handles ({elapsed:.2f}s)")
                self.assertTrue(gc_pid_file_b.is_file(), "timed-out parent did not record grandchild PID")
                gc_pid_b = int(gc_pid_file_b.read_text(encoding="utf-8").strip())
                self.assertTrue(
                    _wait_pid_dead(gc_pid_b, timeout=0.5),
                    f"timed-out grandchild PID {gc_pid_b} survived run_bounded_subprocess timeout cleanup",
                )
            finally:
                if gc_pid_file_b.is_file():
                    gc_pid_b = int(gc_pid_file_b.read_text(encoding="utf-8").strip())
                    if _is_pid_alive(gc_pid_b):
                        if os.name == "nt":
                            subprocess.run(
                                ["taskkill", "/PID", str(gc_pid_b), "/T", "/F"],
                                stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL,
                                check=False,
                            )
                        else:
                            try:
                                os.kill(gc_pid_b, 9)
                            except OSError:
                                pass

    def test_reconcile_isolates_malformed_and_non_dict_wal_in_bulk_scans(self) -> None:
        """Corrupt or non-dict claim WALs must be reported per job without aborting healthy jobs in --offline or --no-release-claims scans."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            repo, origin = _setup_repo_with_origin(root)
            env_git = clean_git_env()

            # Create two reconciled-merged jobs whose claim WAL files are malformed JSON and non-dict JSON.
            claim_a, _, wal_a = _create_remote_claim(
                repo, origin, "corrupt-json-wal", 701, owner="a" * 32, run="a" * 32, push_remote=False
            )
            wal_a.write_text("{broken json", encoding="utf-8")
            _write_job(
                repo,
                {
                    "id": "corrupt-json-wal",
                    "title": "Job with corrupt JSON WAL",
                    "issue": 701,
                    "claim": claim_a,
                    "claim_released": False,
                    "stage": "merged",
                    "reconciled_externally": True,
                    "round": 1,
                    "branch": "factory/corrupt-json-wal",
                    "worktree": str(root / "wt" / "corrupt-json-wal"),
                    "pr_url": "https://github.com/K0V4C/Erwin/pull/701",
                    "pr_number": 701,
                    "created_at": "2026-04-16T10:00:00+00:00",
                    "updated_at": "2026-04-16T10:10:00+00:00",
                    "stage_spans": [],
                    "history": [],
                },
            )

            claim_b, _, wal_b = _create_remote_claim(
                repo, origin, "nondict-wal", 702, owner="b" * 32, run="b" * 32, push_remote=False
            )
            wal_b.write_text('["not-a-dict"]', encoding="utf-8")
            _write_job(
                repo,
                {
                    "id": "nondict-wal",
                    "title": "Job with non-dict WAL",
                    "issue": 702,
                    "claim": claim_b,
                    "claim_released": False,
                    "stage": "merged",
                    "reconciled_externally": True,
                    "round": 1,
                    "branch": "factory/nondict-wal",
                    "worktree": str(root / "wt" / "nondict-wal"),
                    "pr_url": "https://github.com/K0V4C/Erwin/pull/702",
                    "pr_number": 702,
                    "created_at": "2026-04-16T10:00:00+00:00",
                    "updated_at": "2026-04-16T10:10:00+00:00",
                    "stage_spans": [],
                    "history": [],
                },
            )

            claim_c, _, wal_c = _create_remote_claim(
                repo, origin, "dir-wal", 705, owner="c" * 32, run="c" * 32, push_remote=False
            )
            wal_c.unlink()
            wal_c.mkdir()
            _write_job(
                repo,
                {
                    "id": "dir-wal",
                    "title": "Job with directory at WAL path",
                    "issue": 705,
                    "claim": claim_c,
                    "claim_released": False,
                    "stage": "merged",
                    "reconciled_externally": True,
                    "round": 1,
                    "branch": "factory/dir-wal",
                    "worktree": str(root / "wt" / "dir-wal"),
                    "pr_url": "https://github.com/K0V4C/Erwin/pull/705",
                    "pr_number": 705,
                    "created_at": "2026-04-16T10:00:00+00:00",
                    "updated_at": "2026-04-16T10:10:00+00:00",
                    "stage_spans": [],
                    "history": [],
                },
            )

            wal_d: Path | None = None
            check_perm_wal = os.name == "posix" and hasattr(os, "geteuid") and os.geteuid() != 0
            if check_perm_wal:
                claim_d, _, wal_d = _create_remote_claim(
                    repo, origin, "unreadable-wal", 706, owner="d" * 32, run="d" * 32, push_remote=False
                )
                wal_d.chmod(0o000)
                _write_job(
                    repo,
                    {
                        "id": "unreadable-wal",
                        "title": "Job with chmod 000 WAL",
                        "issue": 706,
                        "claim": claim_d,
                        "claim_released": False,
                        "stage": "merged",
                        "reconciled_externally": True,
                        "round": 1,
                        "branch": "factory/unreadable-wal",
                        "worktree": str(root / "wt" / "unreadable-wal"),
                        "pr_url": "https://github.com/K0V4C/Erwin/pull/706",
                        "pr_number": 706,
                        "created_at": "2026-04-16T10:00:00+00:00",
                        "updated_at": "2026-04-16T10:10:00+00:00",
                        "stage_spans": [],
                        "history": [],
                    },
                )

            expected_bad_wals = ["corrupt-json-wal", "nondict-wal", "dir-wal"]
            if check_perm_wal:
                expected_bad_wals.append("unreadable-wal")

            # Healthy job 1: merged locally on main for --offline scan
            subprocess.run(["git", "-C", str(repo), "checkout", "-b", "factory/healthy-offline-job"], check=True, capture_output=True, env=env_git)
            (repo / "healthy_offline.txt").write_text("ok\n", encoding="utf-8")
            subprocess.run(["git", "-C", str(repo), "add", "healthy_offline.txt"], check=True, env=env_git)
            subprocess.run(["git", "-C", str(repo), "commit", "-m", "feat: healthy offline"], check=True, capture_output=True, env=env_git)
            subprocess.run(["git", "-C", str(repo), "checkout", "main"], check=True, capture_output=True, env=env_git)
            subprocess.run(
                ["git", "-C", str(repo), "merge", "--no-ff", "factory/healthy-offline-job", "-m", "Merge pull request #703 from K0V4C/factory/healthy-offline-job"],
                check=True,
                capture_output=True,
                env=env_git,
            )
            subprocess.run(["git", "-C", str(repo), "push", "origin", "main"], check=True, capture_output=True, env=env_git)
            _write_job(
                repo,
                {
                    "id": "healthy-offline-job",
                    "title": "Healthy offline merge",
                    "issue": None,
                    "stage": "needs-human",
                    "round": 1,
                    "branch": "factory/healthy-offline-job",
                    "worktree": str(root / "wt" / "healthy-offline-job"),
                    "pr_url": None,
                    "pr_number": 703,
                    "created_at": "2020-01-01T00:00:00+00:00",
                    "updated_at": "2020-01-01T01:00:00+00:00",
                    "stage_spans": [{"stage": "build", "round": 1, "started_at": "2020-01-01T00:00:00+00:00", "ended_at": None}],
                    "history": [],
                },
            )

            # Healthy job 2: merged via GitHub PR for --no-release-claims scan
            _write_job(
                repo,
                {
                    "id": "healthy-online-job",
                    "title": "Healthy online no-release-claims merge",
                    "issue": None,
                    "stage": "needs-human",
                    "round": 1,
                    "branch": "factory/healthy-online-job",
                    "worktree": str(root / "wt" / "healthy-online-job"),
                    "pr_url": "https://github.com/K0V4C/Erwin/pull/704",
                    "pr_number": 704,
                    "created_at": "2026-04-16T10:00:00+00:00",
                    "updated_at": "2026-04-16T10:10:00+00:00",
                    "stage_spans": [{"stage": "build", "round": 1, "started_at": "2026-04-16T10:00:00+00:00", "ended_at": None}],
                    "history": [],
                },
            )

            try:
                # Pass 1: bulk --offline scan isolates corrupt/non-regular/unreadable WALs and reconciles healthy-offline-job
                res_off = run_script("job", "--repo", str(repo), "reconcile", "--offline")
                self.assertEqual(res_off.returncode, 0, res_off.stderr)
                out_off = json.loads(res_off.stdout)
                self.assertEqual([r["id"] for r in out_off["reconciled"]], ["healthy-offline-job"])
                skipped_off = {s["id"]: s["reason"] for s in out_off["skipped"]}
                for bad_id in expected_bad_wals:
                    self.assertEqual(skipped_off.get(bad_id), "claim_wal_unreadable", out_off["skipped"])
                    self.assertTrue(any(f"{bad_id}:" in e and "WAL" in e for e in out_off["errors"]), out_off["errors"])
                j_off = json.loads((repo / "factory" / "jobs" / "healthy-offline-job" / "job.json").read_text(encoding="utf-8"))
                self.assertEqual(j_off["stage"], "merged")

                # Pass 2: bulk --no-release-claims online scan isolates bad WALs and reconciles healthy-online-job
                fake_bin = root / "fake-bin-wal"
                _write_fake_gh(
                    fake_bin,
                    [
                        {
                            "number": 704,
                            "url": "https://github.com/K0V4C/Erwin/pull/704",
                            "state": "MERGED",
                            "mergedAt": "2026-04-16T12:00:00Z",
                            "mergeCommit": {"oid": "8" * 40},
                            "headRefName": "factory/healthy-online-job",
                            "baseRefName": "main",
                            "body": "",
                        }
                    ],
                )
                env_online = {"PATH": f"{fake_bin}{os.pathsep}{os.environ.get('PATH', '')}"}
                res_nr = run_script("job", "--repo", str(repo), "reconcile", "--no-release-claims", env=env_online)
                self.assertEqual(res_nr.returncode, 0, res_nr.stderr)
                out_nr = json.loads(res_nr.stdout)
                self.assertEqual([r["id"] for r in out_nr["reconciled"]], ["healthy-online-job"])
                skipped_nr = {s["id"]: s["reason"] for s in out_nr["skipped"]}
                for bad_id in expected_bad_wals:
                    self.assertEqual(skipped_nr.get(bad_id), "claim_wal_unreadable", out_nr["skipped"])
                    self.assertTrue(any(f"{bad_id}:" in e and "WAL" in e for e in out_nr["errors"]), out_nr["errors"])
                j_on = json.loads((repo / "factory" / "jobs" / "healthy-online-job" / "job.json").read_text(encoding="utf-8"))
                self.assertEqual(j_on["stage"], "merged")

                # Pass 3: single-job reconcile on corrupt, directory, and unreadable WAL jobs reports cleanly without crashing
                for single_bad in expected_bad_wals:
                    res_single = run_script("job", "--repo", str(repo), "reconcile", single_bad, "--offline")
                    self.assertEqual(res_single.returncode, 0, res_single.stderr)
                    out_single = json.loads(res_single.stdout)
                    self.assertEqual(
                        out_single["skipped"],
                        [{"id": single_bad, "reason": "claim_wal_unreadable", "stage": "merged"}],
                    )
                    self.assertTrue(
                        any(f"{single_bad}:" in e and "WAL" in e for e in out_single["errors"]),
                        out_single["errors"],
                    )
            finally:
                if wal_d is not None and wal_d.exists():
                    wal_d.chmod(0o644)

    def test_reconcile_repairs_deferred_claim_released_metadata_without_remote_calls(self) -> None:
        """If capacity_lock times out after remote claim release, the next reconcile repairs claim_released=True locally with zero remote calls."""
        real_git = shutil.which("git")
        assert real_git

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            repo, origin = _setup_repo_with_origin(root)
            claim_ident, _claim_sha, wal_path = _create_remote_claim(
                repo, origin, "deferred-meta-job", 612, owner="6" * 32, run="6" * 32
            )
            _write_job(
                repo,
                {
                    "id": "deferred-meta-job",
                    "title": "Deferred claim metadata catch-up",
                    "issue": 612,
                    "claim": claim_ident,
                    "stage": "needs-human",
                    "round": 1,
                    "branch": "factory/deferred-meta-job",
                    "worktree": str(root / "wt" / "deferred-meta-job"),
                    "pr_url": "https://github.com/K0V4C/Erwin/pull/612",
                    "pr_number": 612,
                    "created_at": "2026-04-16T10:00:00+00:00",
                    "updated_at": "2026-04-16T10:10:00+00:00",
                    "stage_spans": [{"stage": "build", "round": 1, "started_at": "2026-04-16T10:00:00+00:00", "ended_at": None}],
                    "history": [],
                },
            )

            # Pass 1: initial capacity_lock & remote release succeed, then the 2nd `--git-common-dir` call
            # (post-release capacity_lock to persist claim_released=True) sleeps past the deadline.
            pass1_bin = root / "pass1-bin"
            _write_fake_gh(
                pass1_bin,
                [
                    {
                        "number": 612,
                        "url": "https://github.com/K0V4C/Erwin/pull/612",
                        "state": "MERGED",
                        "mergedAt": "2026-04-16T12:00:00Z",
                        "mergeCommit": {"oid": "7" * 40},
                        "headRefName": "factory/deferred-meta-job",
                        "baseRefName": "main",
                        "body": "Closes #612",
                    }
                ],
                issues_payload={612: {"number": 612, "state": "closed", "labels": []}},
            )
            count_file = pass1_bin / "common_dir_calls.txt"
            pass1_git_py = pass1_bin / "pass1_git.py"
            pass1_git_py.write_text(
                f"""import subprocess, sys, time
from pathlib import Path
args = sys.argv[1:]
cf = Path({str(count_file)!r})
if "--git-common-dir" in args:
    n = int(cf.read_text(encoding="utf-8")) + 1 if cf.is_file() else 1
    cf.write_text(str(n), encoding="utf-8")
    if n >= 2:
        time.sleep(3.5)
res = subprocess.run([{real_git!r}, *args])
sys.exit(res.returncode)
""",
                encoding="utf-8",
            )
            _write_cross_platform_shim(pass1_bin, "git", pass1_git_py)

            env1 = {"PATH": f"{pass1_bin}{os.pathsep}{os.environ.get('PATH', '')}"}
            res1 = run_script("job", "--repo", str(repo), "reconcile", "--deadline-seconds", "1.5", env=env1)
            self.assertEqual(res1.returncode, 0, res1.stderr)
            out1 = json.loads(res1.stdout)
            self.assertEqual([r["id"] for r in out1["reconciled"]], ["deferred-meta-job"])
            self.assertEqual(out1["claims_released"], ["deferred-meta-job"])
            self.assertTrue(
                any("job.json update deferred" in err for err in out1["errors"]),
                f"Expected deferred job.json update error, got {out1['errors']}",
            )
            self.assertIsNone(_remote_claim_sha(origin, 612))
            self.assertEqual(json.loads(wal_path.read_text(encoding="utf-8"))["phase"], "released")
            j_stuck = json.loads((repo / "factory" / "jobs" / "deferred-meta-job" / "job.json").read_text(encoding="utf-8"))
            self.assertEqual(j_stuck["stage"], "merged")
            self.assertIs(j_stuck["claim_released"], False)

            # Pass 2: spy gh & git record any remote invocations; bulk reconcile must repair claim_released=True locally
            # with ZERO remote gh/git calls!
            spy_bin = root / "spy-bin"
            spy_bin.mkdir(parents=True, exist_ok=True)
            spy_log = spy_bin / "remote_calls.log"
            spy_gh_py = spy_bin / "spy_gh.py"
            spy_gh_py.write_text(
                f"""import sys
from pathlib import Path
with Path({str(spy_log)!r}).open("a", encoding="utf-8") as fh:
    fh.write("gh " + " ".join(sys.argv[1:]) + "\\n")
sys.exit(1)
""",
                encoding="utf-8",
            )
            spy_git_py = spy_bin / "spy_git.py"
            spy_git_py.write_text(
                f"""import subprocess, sys
from pathlib import Path
args = sys.argv[1:]
if any(tok in args for tok in ("ls-remote", "push", "fetch", "remote")):
    with Path({str(spy_log)!r}).open("a", encoding="utf-8") as fh:
        fh.write("git " + " ".join(args) + "\\n")
    sys.exit(1)
res = subprocess.run([{real_git!r}, *args])
sys.exit(res.returncode)
""",
                encoding="utf-8",
            )
            _write_cross_platform_shim(spy_bin, "gh", spy_gh_py)
            _write_cross_platform_shim(spy_bin, "git", spy_git_py)

            env2 = {"PATH": f"{spy_bin}{os.pathsep}{os.environ.get('PATH', '')}"}
            res2 = run_script("job", "--repo", str(repo), "reconcile", env=env2)
            self.assertEqual(res2.returncode, 0, res2.stderr)
            out2 = json.loads(res2.stdout)
            self.assertEqual(out2["checked"], 1)
            self.assertEqual(out2["reconciled"], [])
            self.assertEqual(out2["claims_released"], [])
            self.assertEqual(out2["skipped"], [{"id": "deferred-meta-job", "reason": "claim_metadata_synced", "stage": "merged"}])
            self.assertFalse(spy_log.exists(), f"Unexpected remote calls during metadata catch-up: {spy_log.read_text() if spy_log.exists() else ''}")
            j_fixed = json.loads((repo / "factory" / "jobs" / "deferred-meta-job" / "job.json").read_text(encoding="utf-8"))
            self.assertIs(j_fixed["claim_released"], True)

            # Pass 3: already synced -> nothing left to check
            res3 = run_script("job", "--repo", str(repo), "reconcile", env=env2)
            self.assertEqual(res3.returncode, 0, res3.stderr)
            out3 = json.loads(res3.stdout)
            self.assertEqual(out3["checked"], 0)
            self.assertFalse(spy_log.exists())

    def test_reconcile_gh_whitespace_only_error_output_does_not_crash(self) -> None:
        """Whitespace-only stderr/stdout from failing gh pr list or gh pr view must fall back cleanly without IndexError."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            repo, _ = _setup_repo_with_origin(root)
            _write_job(
                repo,
                {
                    "id": "ws-gh-err",
                    "title": "Whitespace gh error fallback",
                    "issue": None,
                    "stage": "needs-human",
                    "round": 1,
                    "branch": "factory/ws-gh-err",
                    "worktree": str(root / "wt" / "ws-gh-err"),
                    "pr_url": "https://github.com/K0V4C/Erwin/pull/811",
                    "pr_number": 811,
                    "created_at": "2026-04-16T10:00:00+00:00",
                    "updated_at": "2026-04-16T10:10:00+00:00",
                    "stage_spans": [{"stage": "build", "round": 1, "started_at": "2026-04-16T10:00:00+00:00", "ended_at": None}],
                    "history": [],
                },
            )

            # Case 1: gh pr list exits non-zero with whitespace-only stderr and whitespace-only stdout
            list_bin = root / "gh-ws-list"
            list_bin.mkdir(parents=True, exist_ok=True)
            list_gh = list_bin / "fake_gh.py"
            list_gh.write_text(
                "import sys\nsys.stderr.write('   \\n\\t  \\n')\nsys.stdout.write('  \\n')\nsys.exit(1)\n",
                encoding="utf-8",
            )
            _write_cross_platform_shim(list_bin, "gh", list_gh)
            res_list = run_script(
                "job",
                "--repo",
                str(repo),
                "reconcile",
                "--no-release-claims",
                env={"PATH": f"{list_bin}{os.pathsep}{os.environ.get('PATH', '')}"},
            )
            self.assertEqual(res_list.returncode, 0, res_list.stderr)
            out_list = json.loads(res_list.stdout)
            self.assertTrue(out_list["offline_fallback"])
            self.assertIn("gh pr list failed", out_list["errors"])

            # Case 2: gh pr list returns [] and targeted gh pr view exits non-zero with whitespace-only stderr/stdout
            view_bin = root / "gh-ws-view"
            view_bin.mkdir(parents=True, exist_ok=True)
            view_gh = view_bin / "fake_gh.py"
            view_gh.write_text(
                "import sys\n"
                "args = sys.argv[1:]\n"
                "if args[:2] == ['pr', 'list']:\n"
                "    sys.stdout.write('[]')\n"
                "    sys.exit(0)\n"
                "sys.stderr.write(' \\t\\n ')\n"
                "sys.stdout.write('\\n')\n"
                "sys.exit(1)\n",
                encoding="utf-8",
            )
            _write_cross_platform_shim(view_bin, "gh", view_gh)
            res_view = run_script(
                "job",
                "--repo",
                str(repo),
                "reconcile",
                "--no-release-claims",
                env={"PATH": f"{view_bin}{os.pathsep}{os.environ.get('PATH', '')}"},
            )
            self.assertEqual(res_view.returncode, 0, res_view.stderr)
            out_view = json.loads(res_view.stdout)
            self.assertFalse(out_view["offline_fallback"])
            self.assertIn("gh pr view #811 failed: non-zero exit", out_view["errors"])

    def test_run_bounded_subprocess_windows_fencing_taskkill_budget_and_binary_snapshot(self) -> None:
        """Verify suspended-create Job Object ordering, bounded taskkill fallback, early-spawn termination, and binary snapshot safety."""
        from unittest import mock

        import factory_lib

        # (a) Suspended-create -> assign Job Object -> resume order (simulated on all platforms)
        events: list[str] = []

        class _FakeProc:
            def __init__(self, *args: object, **kwargs: object) -> None:
                flags = int(kwargs.get("creationflags", 0))
                self.pid = 4242
                self.returncode = 0
                self._handle = 9999
                events.append(f"popen:suspended={bool(flags & factory_lib._WIN32_CREATE_SUSPENDED)}")

            def wait(self, timeout: float | None = None) -> int:
                events.append("wait")
                return 0

            def poll(self) -> int:
                return 0

            def kill(self) -> None:
                events.append("kill")

        with (
            mock.patch.object(factory_lib.os, "name", "nt"),
            mock.patch.object(factory_lib, "_win32_create_job", return_value=777),
            mock.patch.object(factory_lib.subprocess, "Popen", side_effect=_FakeProc),
            mock.patch.object(
                factory_lib,
                "_win32_assign_job",
                side_effect=lambda j, p: events.append("assign") or True,
            ),
            mock.patch.object(
                factory_lib,
                "_win32_resume_process_threads",
                side_effect=lambda pid: events.append(f"resume:{pid}") or True,
            ),
            mock.patch.object(factory_lib, "_win32_close_handle"),
            mock.patch.object(factory_lib, "_read_capture_snapshot", return_value=""),
        ):
            res = factory_lib.run_bounded_subprocess(["dummy"], timeout=1.0)
            self.assertEqual(res.returncode, 0)
        self.assertEqual(events, ["popen:suspended=True", "assign", "resume:4242", "wait"])

        # (b) Windows taskkill fallback must strictly obey remaining deadline (never floored at 0.5s)
        recorded_timeouts: list[float] = []

        class _HangingFakeProc:
            pid = 5151

            def __init__(self) -> None:
                self.killed = False

            def poll(self) -> int | None:
                return None if not self.killed else 1

            def kill(self) -> None:
                self.killed = True

            def wait(self, timeout: float | None = None) -> int:
                return 1

        fake_p = _HangingFakeProc()
        with (
            mock.patch.object(factory_lib.os, "name", "nt"),
            mock.patch.object(factory_lib, "_win32_terminate_job", return_value=False),
            mock.patch.object(
                factory_lib.subprocess,
                "run",
                side_effect=lambda cmd, **kw: recorded_timeouts.append(float(kw["timeout"])),
            ),
        ):
            factory_lib._terminate_subprocess(fake_p, deadline=time.monotonic() + 0.08, win_job=None)
        self.assertEqual(len(recorded_timeouts), 1)
        self.assertLessEqual(recorded_timeouts[0], 0.09, f"taskkill timeout exceeded remaining budget: {recorded_timeouts}")
        self.assertTrue(fake_p.killed)

        # Expired deadline skips taskkill entirely and still kills direct proc
        fake_p2 = _HangingFakeProc()
        recorded_timeouts.clear()
        with (
            mock.patch.object(factory_lib.os, "name", "nt"),
            mock.patch.object(factory_lib, "_win32_terminate_job", return_value=False),
            mock.patch.object(
                factory_lib.subprocess,
                "run",
                side_effect=lambda cmd, **kw: recorded_timeouts.append(float(kw["timeout"])),
            ),
        ):
            factory_lib._terminate_subprocess(fake_p2, deadline=time.monotonic() - 0.01, win_job=None)
        self.assertEqual(recorded_timeouts, [])
        self.assertTrue(fake_p2.killed)

        # (c) Capture snapshot must never fall back to seeking shared writer offset when Win32 reopen fails
        class _NoSeekFile:
            def __init__(self, real_fh: Any) -> None:
                self._fh = real_fh
                self.seek_called = False

            def fileno(self) -> int:
                return self._fh.fileno()

            def seek(self, *args: object, **kwargs: object) -> int:
                self.seek_called = True
                return 0

            def read(self, *args: object, **kwargs: object) -> bytes:
                return b""

        with tempfile.TemporaryFile(mode="w+b") as tf:
            tf.write(b"abc\x1adef\r\n")
            tf.flush()
            wrapper = _NoSeekFile(tf)
            orig_pread = getattr(os, "pread", None)
            with (
                mock.patch.object(factory_lib, "_win32_read_independent_snapshot", return_value=None),
                mock.patch.object(factory_lib, "os", wraps=os) as mock_os,
            ):
                if orig_pread is not None:
                    delattr(mock_os, "pread")
                with self.assertRaises(OSError):
                    factory_lib._read_capture_snapshot(wrapper)
            self.assertFalse(wrapper.seek_called, "capture snapshot must not fall back to seeking shared file offset")

        # (d) Real behavioral early-spawn grandchild termination on timeout (native POSIX + native Windows Job Object)
        with tempfile.TemporaryDirectory() as tmp:
            early_pid_file = Path(tmp) / "early_gc.pid"
            early_code = (
                "import subprocess, sys, time\n"
                "from pathlib import Path\n"
                "p = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(10.0)'])\n"
                f"Path({str(early_pid_file)!r}).write_text(str(p.pid), encoding='utf-8')\n"
                "time.sleep(10.0)\n"
            )
            t0 = time.monotonic()
            with self.assertRaises(subprocess.TimeoutExpired):
                factory_lib.run_bounded_subprocess([sys.executable, "-c", early_code], timeout=0.4)
            elapsed = time.monotonic() - t0
            try:
                self.assertLess(elapsed, 0.9, f"early-spawn timeout exceeded budget ({elapsed:.2f}s)")
                self.assertTrue(early_pid_file.is_file(), "early-spawn child did not record grandchild PID")
                early_pid = int(early_pid_file.read_text(encoding="utf-8").strip())
                self.assertTrue(
                    _wait_pid_dead(early_pid, timeout=0.5),
                    f"early-spawn grandchild PID {early_pid} survived timeout cleanup",
                )
            finally:
                if early_pid_file.is_file():
                    early_pid = int(early_pid_file.read_text(encoding="utf-8").strip())
                    if _is_pid_alive(early_pid):
                        if os.name == "nt":
                            subprocess.run(
                                ["taskkill", "/PID", str(early_pid), "/T", "/F"],
                                stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL,
                                check=False,
                            )
                        else:
                            try:
                                os.kill(early_pid, 9)
                            except OSError:
                                pass

        # (e) Native Windows real taskkill fallback test (when Job Object assignment is unavailable)
        if os.name == "nt":
            with tempfile.TemporaryDirectory() as tmp:
                fb_pid_file = Path(tmp) / "fb_gc.pid"
                fb_code = (
                    "import subprocess, sys, time\n"
                    "from pathlib import Path\n"
                    "p = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(10.0)'])\n"
                    f"Path({str(fb_pid_file)!r}).write_text(str(p.pid), encoding='utf-8')\n"
                    "time.sleep(10.0)\n"
                )
                with mock.patch.object(factory_lib, "_win32_assign_job", return_value=False):
                    t_fb = time.monotonic()
                    with self.assertRaises(subprocess.TimeoutExpired):
                        factory_lib.run_bounded_subprocess([sys.executable, "-c", fb_code], timeout=0.8)
                    elapsed_fb = time.monotonic() - t_fb
                try:
                    self.assertLess(elapsed_fb, 1.3, f"Windows taskkill fallback overshot shared budget ({elapsed_fb:.2f}s)")
                    self.assertTrue(fb_pid_file.is_file())
                    fb_pid = int(fb_pid_file.read_text(encoding="utf-8").strip())
                    self.assertTrue(
                        _wait_pid_dead(fb_pid, timeout=0.5),
                        f"Windows taskkill fallback left grandchild PID {fb_pid} alive",
                    )
                finally:
                    if fb_pid_file.is_file():
                        fb_pid = int(fb_pid_file.read_text(encoding="utf-8").strip())
                        if _is_pid_alive(fb_pid):
                            subprocess.run(
                                ["taskkill", "/PID", str(fb_pid), "/T", "/F"],
                                stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL,
                                check=False,
                            )


if __name__ == "__main__":
    unittest.main()
