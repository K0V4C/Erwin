"""Shared helpers for Erwin software factory scripts.

Provides repository resolution, deep-merged shared + local configuration
loading (factory/config.json + optional gitignored factory/config.local.json),
atomic file writes, and validation helpers.
"""

from __future__ import annotations

import copy
import datetime as dt
import errno
import hashlib
import json
import os
import re
import shutil
import signal
import subprocess
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any

JOB_ID_RE = re.compile(r"^[a-z0-9][a-z0-9._-]*$")


def utc_now() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")


MAX_CAPTURE_BYTES = 16 * 1024 * 1024
_WIN32_CREATE_SUSPENDED = 0x00000004


def _win32_create_job() -> int | None:
    if os.name != "nt":
        return None
    import ctypes

    kernel32 = ctypes.windll.kernel32
    kernel32.CreateJobObjectW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p]
    kernel32.CreateJobObjectW.restype = ctypes.c_void_p
    handle = kernel32.CreateJobObjectW(None, None)
    return int(handle) if handle else None


def _win32_assign_job(job_handle: int | None, proc: subprocess.Popen[Any]) -> bool:
    if not job_handle or os.name != "nt":
        return False
    import ctypes

    proc_handle = getattr(proc, "_handle", None)
    if not proc_handle:
        return False
    kernel32 = ctypes.windll.kernel32
    kernel32.AssignProcessToJobObject.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
    kernel32.AssignProcessToJobObject.restype = ctypes.c_int
    return bool(
        kernel32.AssignProcessToJobObject(
            ctypes.c_void_p(job_handle),
            ctypes.c_void_p(int(proc_handle)),
        )
    )


def _win32_terminate_job(job_handle: int | None) -> bool:
    if not job_handle or os.name != "nt":
        return False
    import ctypes

    kernel32 = ctypes.windll.kernel32
    kernel32.TerminateJobObject.argtypes = [ctypes.c_void_p, ctypes.c_uint]
    kernel32.TerminateJobObject.restype = ctypes.c_int
    return bool(kernel32.TerminateJobObject(ctypes.c_void_p(job_handle), 1))


def _win32_close_handle(handle: int | None) -> None:
    if not handle or os.name != "nt":
        return
    import ctypes

    kernel32 = ctypes.windll.kernel32
    kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
    kernel32.CloseHandle.restype = ctypes.c_int
    kernel32.CloseHandle(ctypes.c_void_p(handle))


def _win32_resume_process_threads(pid: int) -> bool:
    if os.name != "nt":
        return True
    import ctypes

    th32cs_snapthread = 0x00000004
    thread_suspend_resume = 0x0002
    invalid_handle = ctypes.c_void_p(-1).value
    resume_failed = 0xFFFFFFFF

    class _ThreadEntry32(ctypes.Structure):
        _fields_ = [
            ("dwSize", ctypes.c_uint32),
            ("cntUsage", ctypes.c_uint32),
            ("th32ThreadID", ctypes.c_uint32),
            ("th32OwnerProcessID", ctypes.c_uint32),
            ("tpBasePri", ctypes.c_long),
            ("tpDeltaPri", ctypes.c_long),
            ("dwFlags", ctypes.c_uint32),
        ]

    kernel32 = ctypes.windll.kernel32
    kernel32.CreateToolhelp32Snapshot.argtypes = [ctypes.c_uint32, ctypes.c_uint32]
    kernel32.CreateToolhelp32Snapshot.restype = ctypes.c_void_p
    kernel32.Thread32First.argtypes = [ctypes.c_void_p, ctypes.POINTER(_ThreadEntry32)]
    kernel32.Thread32First.restype = ctypes.c_int
    kernel32.Thread32Next.argtypes = [ctypes.c_void_p, ctypes.POINTER(_ThreadEntry32)]
    kernel32.Thread32Next.restype = ctypes.c_int
    kernel32.OpenThread.argtypes = [ctypes.c_uint32, ctypes.c_int, ctypes.c_uint32]
    kernel32.OpenThread.restype = ctypes.c_void_p
    kernel32.ResumeThread.argtypes = [ctypes.c_void_p]
    kernel32.ResumeThread.restype = ctypes.c_uint32
    kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
    kernel32.CloseHandle.restype = ctypes.c_int

    snap = kernel32.CreateToolhelp32Snapshot(th32cs_snapthread, 0)
    if not snap or snap == invalid_handle:
        return False
    resumed = 0
    try:
        entry = _ThreadEntry32()
        entry.dwSize = ctypes.sizeof(_ThreadEntry32)
        ok = bool(kernel32.Thread32First(ctypes.c_void_p(snap), ctypes.byref(entry)))
        while ok:
            if entry.th32OwnerProcessID == pid:
                hthread = kernel32.OpenThread(thread_suspend_resume, 0, entry.th32ThreadID)
                if hthread:
                    try:
                        if kernel32.ResumeThread(ctypes.c_void_p(hthread)) != resume_failed:
                            resumed += 1
                    finally:
                        kernel32.CloseHandle(ctypes.c_void_p(hthread))
            entry.dwSize = ctypes.sizeof(_ThreadEntry32)
            ok = bool(kernel32.Thread32Next(ctypes.c_void_p(snap), ctypes.byref(entry)))
    finally:
        kernel32.CloseHandle(ctypes.c_void_p(snap))
    return resumed > 0


def _win32_read_independent_snapshot(fd: int, snapshot_size: int) -> bytes | None:
    if os.name != "nt":
        return None
    import ctypes
    import msvcrt

    generic_read = 0x80000000
    file_share_all = 0x00000001 | 0x00000002 | 0x00000004
    invalid_handle = ctypes.c_void_p(-1).value

    kernel32 = ctypes.windll.kernel32
    kernel32.ReOpenFile.argtypes = [ctypes.c_void_p, ctypes.c_uint32, ctypes.c_uint32, ctypes.c_uint32]
    kernel32.ReOpenFile.restype = ctypes.c_void_p
    kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
    kernel32.CloseHandle.restype = ctypes.c_int

    orig_handle = msvcrt.get_osfhandle(fd)
    reopened = kernel32.ReOpenFile(ctypes.c_void_p(orig_handle), generic_read, file_share_all, 0)
    if not reopened or reopened == invalid_handle:
        return None
    try:
        read_fd = msvcrt.open_osfhandle(reopened, os.O_RDONLY | getattr(os, "O_BINARY", 0))
    except OSError:
        kernel32.CloseHandle(ctypes.c_void_p(reopened))
        return None
    try:
        chunks: list[bytes] = []
        remaining = snapshot_size
        while remaining > 0:
            chunk = os.read(read_fd, min(65536, remaining))
            if not chunk:
                break
            chunks.append(chunk)
            remaining -= len(chunk)
        return b"".join(chunks)
    finally:
        os.close(read_fd)


def _read_capture_snapshot(capture_file: Any) -> str:
    """Read a bounded snapshot via an independent offset/handle so surviving descendants cannot race seeks."""
    fd = capture_file.fileno()
    snapshot_size = min(MAX_CAPTURE_BYTES, max(0, os.fstat(fd).st_size))
    if snapshot_size == 0:
        return ""
    if hasattr(os, "pread"):
        chunks: list[bytes] = []
        offset = 0
        while offset < snapshot_size:
            chunk = os.pread(fd, min(65536, snapshot_size - offset), offset)
            if not chunk:
                break
            chunks.append(chunk)
            offset += len(chunk)
        raw = b"".join(chunks)
    else:
        raw = _win32_read_independent_snapshot(fd, snapshot_size)
        if raw is None:
            raise OSError("Failed to read independent capture snapshot")
    return raw.decode("utf-8", errors="replace").replace("\r\n", "\n")


def _terminate_subprocess(
    proc: subprocess.Popen[Any],
    *,
    deadline: float,
    win_job: int | None = None,
) -> None:
    """Terminate a timed-out subprocess tree within the remaining shared monotonic deadline."""
    if os.name == "posix":
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except OSError:
            try:
                proc.kill()
            except OSError:
                pass
    else:
        terminated_tree = _win32_terminate_job(win_job)
        if not terminated_tree:
            kill_rem = max(0.0, deadline - time.monotonic())
            if kill_rem > 0.02:
                try:
                    subprocess.run(
                        ["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                        timeout=min(1.5, kill_rem),
                        check=False,
                    )
                except (OSError, subprocess.TimeoutExpired):
                    pass
        if proc.poll() is None:
            try:
                proc.kill()
            except OSError:
                pass

    reap_rem = max(0.0, deadline - time.monotonic())
    if reap_rem > 0:
        try:
            proc.wait(timeout=min(0.15, reap_rem))
        except subprocess.TimeoutExpired:
            pass
    else:
        proc.poll()


def run_bounded_subprocess(
    cmd: list[str],
    *,
    timeout: float,
    env: dict[str, str] | None = None,
    cwd: str | Path | None = None,
) -> subprocess.CompletedProcess[str]:
    """Run a subprocess with a wall-clock timeout that never stalls on descendant-held handles."""
    wait_timeout = max(0.05, float(timeout))
    deadline = time.monotonic() + wait_timeout
    kwargs: dict[str, Any] = {
        "env": env,
        "cwd": str(cwd) if cwd is not None else None,
    }
    if os.name == "posix":
        kwargs["start_new_session"] = True

    # Redirect stdout/stderr to unlinked temp files rather than pipes so an exited child
    # with a surviving output-holding descendant can never block waiting for pipe EOF.
    with (
        tempfile.TemporaryFile(mode="w+b") as stdout_file,
        tempfile.TemporaryFile(mode="w+b") as stderr_file,
    ):
        win_job = _win32_create_job() if os.name == "nt" else None
        if os.name == "nt":
            creationflags = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
            if win_job is not None:
                creationflags |= _WIN32_CREATE_SUSPENDED
            kwargs["creationflags"] = creationflags
        try:
            proc = subprocess.Popen(cmd, stdout=stdout_file, stderr=stderr_file, **kwargs)
            job_assigned = _win32_assign_job(win_job, proc)
            if os.name == "nt" and win_job is not None:
                if not _win32_resume_process_threads(proc.pid):
                    try:
                        proc.kill()
                    except OSError:
                        pass
                    try:
                        proc.wait(timeout=0.5)
                    except subprocess.TimeoutExpired:
                        pass
                    raise OSError(f"Failed to resume suspended subprocess PID {proc.pid}")
            if os.name == "nt" and not job_assigned:
                kill_reserve = min(0.5, wait_timeout * 0.35) if wait_timeout > 0.1 else 0.0
            else:
                kill_reserve = min(0.15, wait_timeout * 0.15) if wait_timeout > 0.1 else 0.0
            wait_budget = max(0.01, (deadline - kill_reserve) - time.monotonic())
            try:
                proc.wait(timeout=wait_budget)
            except subprocess.TimeoutExpired as exc:
                _terminate_subprocess(
                    proc,
                    deadline=deadline,
                    win_job=(win_job if job_assigned else None),
                )
                raise subprocess.TimeoutExpired(cmd, wait_timeout) from exc
        finally:
            _win32_close_handle(win_job)

        stdout = _read_capture_snapshot(stdout_file)
        stderr = _read_capture_snapshot(stderr_file)
        return subprocess.CompletedProcess(cmd, proc.returncode, stdout, stderr)


def resolve_repo(repo_arg: str | None, *, timeout: float | None = None) -> Path:
    if repo_arg:
        return Path(repo_arg).resolve()
    git_bin = shutil.which("git") or "git"
    if timeout is not None:
        try:
            res = run_bounded_subprocess(
                [git_bin, "rev-parse", "--show-toplevel"],
                timeout=timeout,
            )
        except subprocess.TimeoutExpired as exc:
            raise SystemExit("Timed out resolving repository root") from exc
        if res.returncode != 0:
            raise subprocess.CalledProcessError(res.returncode, res.args, res.stdout, res.stderr)
        return Path(res.stdout.strip()).resolve()
    res = subprocess.run(
        [git_bin, "rev-parse", "--show-toplevel"],
        text=True,
        capture_output=True,
        check=True,
    )
    return Path(res.stdout.strip()).resolve()


def validate_job_id(job_id: str) -> str:
    if not JOB_ID_RE.match(job_id):
        raise SystemExit(
            f"Invalid job id '{job_id}'. Use lowercase letters, digits, '.', '_' or '-'."
        )
    return job_id


def deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    """Recursively merge override onto a copy of base without mutating inputs."""
    merged = copy.deepcopy(base)
    for key, val in override.items():
        if isinstance(val, dict) and isinstance(merged.get(key), dict):
            merged[key] = deep_merge(merged[key], val)
        else:
            merged[key] = copy.deepcopy(val)
    return merged


def load_config(repo: Path) -> dict[str, Any]:
    """Load shared factory/config.json merged with optional factory/config.local.json."""
    shared_path = repo / "factory" / "config.json"
    cfg: dict[str, Any] = json.loads(shared_path.read_text(encoding="utf-8"))
    local_path = repo / "factory" / "config.local.json"
    if local_path.is_file():
        local_cfg = json.loads(local_path.read_text(encoding="utf-8"))
        if isinstance(local_cfg, dict):
            cfg = deep_merge(cfg, local_cfg)
    return cfg


def resolve_step_config(cfg: dict[str, Any], step_name: str) -> dict[str, Any]:
    """Resolve model, reasoning_effort, and metadata for any pipeline step or reviewer slot."""
    steps = cfg.get("steps", {})
    if step_name in steps:
        return dict(steps[step_name])
    panel = cfg.get("review_panel", {})
    if step_name in panel:
        return dict(panel[step_name])
    if step_name.startswith("review:") and step_name.split(":", 1)[1] in panel:
        return dict(panel[step_name.split(":", 1)[1]])
    legacy_models = cfg.get("models", {})
    if step_name in legacy_models:
        return {"agent": step_name, "model": legacy_models[step_name]}
    raise SystemExit(
        f"Unknown step '{step_name}'. Known steps: {', '.join(sorted(steps))} "
        f"| review_panel: {', '.join(sorted(panel))}"
    )


def atomic_write_text(target: Path, content: str) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=target.parent, prefix=f".{target.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(content)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_name, target)
        if os.name == "posix":
            # Persist the renamed directory entry too, where directory fsync is supported.
            dir_fd = os.open(target.parent, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
            try:
                os.fsync(dir_fd)
            except OSError as exc:
                if exc.errno not in (errno.EINVAL, errno.ENOTSUP, errno.EOPNOTSUPP):
                    raise
            finally:
                os.close(dir_fd)
    except Exception:
        if os.path.exists(tmp_name):
            os.unlink(tmp_name)
        raise


def atomic_write_json(target: Path, data: Any) -> None:
    atomic_write_text(target, json.dumps(data, indent=2) + "\n")


@contextmanager
def file_lock(path: Path, *, timeout: float = 60):
    """Lock a stable file (never unlink it). The OS releases it on process exit."""
    path.parent.mkdir(parents=True, exist_ok=True)
    deadline = time.monotonic() + timeout
    with path.open("a+b") as lock:
        lock.seek(0)
        if os.name == "nt":
            import msvcrt

            def acquire():
                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            def acquire():
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)

        while True:
            try:
                acquire()
                break
            except OSError as exc:
                if exc.errno not in (errno.EACCES, errno.EAGAIN, errno.EDEADLK):
                    raise
                if time.monotonic() >= deadline:
                    raise SystemExit(f"Timed out waiting for factory lock {path.name}") from exc
                time.sleep(min(0.05, max(0.0, deadline - time.monotonic())))
        yield


def capacity_lock(
    repo: Path,
    *,
    timeout: float = 60,
    git_timeout: float | None = None,
    deadline_mono: float | None = None,
):
    git_bin = shutil.which("git") or "git"
    started = time.monotonic()
    effective_deadline: float | None = deadline_mono
    if timeout > 0:
        timeout_deadline = started + timeout
        effective_deadline = (
            min(effective_deadline, timeout_deadline)
            if effective_deadline is not None
            else timeout_deadline
        )

    if effective_deadline is not None:
        rem_before_git = effective_deadline - time.monotonic()
        if rem_before_git <= 0.02:
            raise SystemExit(f"Timed out waiting for factory lock {repo.name}")
        rev_timeout = (
            min(rem_before_git, git_timeout)
            if git_timeout is not None
            else min(rem_before_git, 10.0)
        )
    else:
        rev_timeout = git_timeout if git_timeout is not None else 2.0

    try:
        result = run_bounded_subprocess(
            [git_bin, "-C", str(repo), "rev-parse", "--path-format=absolute", "--git-common-dir"],
            timeout=rev_timeout,
        )
    except subprocess.TimeoutExpired as exc:
        raise SystemExit(f"Timed out waiting for factory lock {repo.name}") from exc
    if result.returncode != 0:
        raise subprocess.CalledProcessError(result.returncode, result.args, result.stdout, result.stderr)

    if timeout <= 0:
        if deadline_mono is not None and time.monotonic() >= deadline_mono:
            raise SystemExit(f"Timed out waiting for factory lock {repo.name}")
        lock_timeout = 0.0
    else:
        assert effective_deadline is not None
        lock_timeout = effective_deadline - time.monotonic()
        if lock_timeout <= 0:
            raise SystemExit(f"Timed out waiting for factory lock {repo.name}")

    return file_lock(Path(result.stdout.strip()) / "erwin-worktree.lock", timeout=lock_timeout)


def worktree_limit(cfg: dict) -> int:
    parallel = cfg.get("parallel_worktrees", {})
    if parallel.get("enabled") is False:
        return 1
    return max(1, int(parallel.get("max_concurrent", cfg.get("concurrency", 1))))


def registered_worktrees(repo: Path) -> list[dict]:
    git_bin = shutil.which("git") or "git"
    args = [git_bin, "-C", str(repo), "worktree", "list", "--porcelain"]
    result = subprocess.run([*args, "-z"], capture_output=True)
    separator = "\0"
    if result.returncode == 129:  # Older Git (e.g. Ubuntu 22.04) lacks worktree list -z.
        result = subprocess.run(args, capture_output=True, check=True)
        separator = "\n"
    result.check_returncode()
    return [
        {field.partition(" ")[0]: field.partition(" ")[2] for field in block.split(separator)}
        for block in os.fsdecode(result.stdout).split(separator * 2) if block
    ]


TERMINAL_STAGES: frozenset[str] = frozenset(
    {"merged", "rejected", "cancelled", "abandoned", "closed", "archived"}
)
PAUSED_STAGES: frozenset[str] = frozenset({"needs-human", "needs-info", "spec-approval"})
NON_EXECUTION_STAGES: frozenset[str] = TERMINAL_STAGES | PAUSED_STAGES
INACTIVE_STAGES: frozenset[str] = NON_EXECUTION_STAGES
INACTIVE_CLAIM_PHASES = {
    "quarantined", "released", "cleanup", "blocked-cleanup", "blocked-disposition",
    "dispatch-uncertain", "verify-unknown",
}


def normalize_stage(stage: Any) -> str:
    return str(stage or "").strip().lower()


def local_claim_phase(checkout: Path, job_id: str) -> str | None:
    key = hashlib.sha256(job_id.encode()).hexdigest()
    wal = checkout / "factory" / "jobs" / ".claims" / f"{key}.json"
    if not wal.exists():
        return None
    return json.loads(wal.read_text(encoding="utf-8"))["phase"]


def capacity_snapshot(repo: Path, cfg: dict) -> dict:
    root = (repo / cfg.get("worktree_root", "../Erwin-worktrees")).resolve()
    trees = registered_worktrees(repo)
    paths = {Path(tree["worktree"]).resolve() for tree in trees}
    actual = {p for p in paths if p.parent == root}
    reserved = set()
    owners = []
    active = []
    for checkout in sorted(paths):
        for jf in sorted((checkout / "factory" / "jobs").glob("*/job.json")):
            data = json.loads(jf.read_text(encoding="utf-8"))
            stage = normalize_stage(data.get("stage"))
            inactive = stage in INACTIVE_STAGES or (
                data.get("issue") is not None
                and local_claim_phase(checkout, data["id"]) in INACTIVE_CLAIM_PHASES
            )
            path = Path(data["worktree"]).resolve()
            issue = data.get("issue") is not None
            retiring = issue and data.get("teardown") != "done" and (
                stage in {"merged", "rejected", "needs-info"} or data.get("teardown") == "pending"
            )
            if path.parent == root:
                # Until teardown is acknowledged, retrying remove must never target a replacement.
                if retiring or (issue and not inactive):
                    reserved.add(path)
                if retiring or not inactive or (issue and path in actual and data.get("teardown") != "done"):
                    owners.append({"path": str(path), "checkout": str(checkout)})
            if inactive:
                continue
            active.append({**{k: data.get(k) for k in ("id", "stage", "round", "branch", "worktree")},
                           "checkout": str(checkout)})
    compute = max(1, int(cfg.get("concurrency", 1)))
    limit = worktree_limit(cfg)
    occupied = sorted(str(p) for p in actual | reserved)
    return {
        "max_concurrent": compute, "active_jobs": active, "active_count": len(active),
        "available_slots": max(0, min(compute - len(active), limit - len(occupied))),
        "worktree_limit": limit, "occupied_worktrees": occupied,
        "worktree_owners": owners,
        "reserved_worktrees": sorted(str(p) for p in reserved - actual),
    }


def check_worktree_owner(state: dict, repo: Path, path: Path) -> None:
    if any(Path(d["path"]) == path and Path(d["checkout"]) != repo for d in state["worktree_owners"]):
        raise SystemExit("no-slot: Another checkout has reserved this worktree")


def require_capacity(repo: Path, cfg: dict, job_id: str, *, worktree_only=False, state=None) -> None:
    """Check under capacity_lock, counting this job's existing reservation only once."""
    if state is None:
        state = capacity_snapshot(repo, cfg)
    path = (repo / cfg.get("worktree_root", "../Erwin-worktrees") / validate_job_id(job_id)).resolve()
    check_worktree_owner(state, repo, path)
    own = any(d["id"] == job_id and Path(d["checkout"]) == repo for d in state["active_jobs"])
    if not worktree_only and len(state["active_jobs"]) - int(own) >= state["max_concurrent"]:
        raise SystemExit("no-slot: Local compute limit reached")
    occupied = {Path(p) for p in state["occupied_worktrees"]}
    if not worktree_only and path in occupied and not (
        repo / "factory" / "jobs" / job_id / "job.json"
    ).is_file():
        raise SystemExit("no-slot: Existing worktree has no matching local job")
    if len(occupied - {path}) >= state["worktree_limit"]:
        raise SystemExit("no-slot: Parallel worktree limit reached")
