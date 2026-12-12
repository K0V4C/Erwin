"""Shared helpers for Erwin software factory scripts.

Provides repository resolution, deep-merged shared + local configuration
loading (factory/config.json + optional gitignored factory/config.local.json),
atomic file writes, and validation helpers.
"""

from __future__ import annotations

import copy
import datetime as dt
import errno
import json
import os
import re
import subprocess
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any

JOB_ID_RE = re.compile(r"^[a-z0-9][a-z0-9._-]*$")


def utc_now() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")


def resolve_repo(repo_arg: str | None) -> Path:
    if repo_arg:
        return Path(repo_arg).resolve()
    res = subprocess.run(
        ["git", "rev-parse", "--show-toplevel"],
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
        os.replace(tmp_name, target)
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
                time.sleep(0.05)
        yield


def capacity_lock(repo: Path, *, timeout: float = 60):
    result = subprocess.run(
        ["git", "-C", str(repo), "rev-parse", "--path-format=absolute", "--git-common-dir"],
        text=True, capture_output=True, check=True,
    )
    return file_lock(Path(result.stdout.strip()) / "erwin-worktree.lock", timeout=timeout)
