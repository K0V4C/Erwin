"""Admission of issue-backed jobs. Claim refs contain only an empty tree and run metadata."""

import hashlib
import json
import os
import re
import subprocess
import sys
import uuid
from contextlib import contextmanager
from pathlib import Path


@contextmanager
def admission_lock(repo, job_id):
    locks = repo / "factory" / "jobs" / ".claims"
    locks.mkdir(parents=True, exist_ok=True)
    with (locks / (job_key(job_id) + ".lock")).open("a+b") as lock:
        lock.seek(0)
        if os.name == "nt":
            import msvcrt
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield  # Closing the descriptor releases the lock, including after process death.


def job_key(job_id):
    return hashlib.sha256(job_id.encode()).hexdigest()


def git(repo, *args, input=None, check=True):
    result = subprocess.run(["git", "-C", str(repo), *args], input=input, text=True,
                            capture_output=True, timeout=60)
    if check and result.returncode:
        raise SystemExit(result.stderr.strip() or f"git {args[0]} failed ({result.returncode})")
    return result


def acquire_issue(repo, cfg, job_id, number):
    slug = cfg["repo"]
    if number <= 0 or not re.fullmatch(r"[\w.-]+/[\w.-]+", slug, re.ASCII):
        raise SystemExit("Expected a positive issue number and GitHub owner/repository.")
    # Use one explicit endpoint for both lookup and push; never arbitrate against a fork.
    canonical = f"https://github.com/{slug}.git"
    urls = git(repo, "remote", "get-url", "--push", "--all", "origin").stdout.splitlines()
    equivalents = {git(repo, "ls-remote", "--get-url", canonical).stdout.strip(),
                   canonical.removesuffix(".git"), f"git@github.com:{slug}.git",
                   f"git@github.com:{slug}", f"ssh://git@github.com/{slug}.git"}
    if len(urls) != 1 or urls[0] not in equivalents:
        raise SystemExit("origin must push to the configured issue repository.")
    remote = urls[0]
    ref = f"refs/heads/factory-claims/issue-{number}"
    # Job state is per checkout, so its recovery identity must be per worktree too.
    pin = f"refs/worktree/erwin/pending/{job_key(job_id)}"
    existing = git(repo, "show-ref", "--verify", "--quiet", pin, check=False)
    if existing.returncode == 0:
        sha = git(repo, "rev-parse", pin).stdout.strip()
        attempt = json.loads(git(repo, "show", "-s", "--format=%B", sha).stdout)
        if (attempt["repo"], attempt["issue"], attempt["job"]) != (slug, number, job_id):
            raise SystemExit("Job ID already has a pending claim for another issue.")
    elif existing.returncode == 1:
        attempt = {"repo": slug, "issue": number, "job": job_id, "run": uuid.uuid4().hex}
        tree = git(repo, "mktree", input="").stdout.strip()
        sha = git(repo, "-c", "user.name=Erwin Factory", "-c", "user.email=factory@localhost",
                  "commit-tree", tree, "-m", json.dumps(attempt)).stdout.strip()
        git(repo, "update-ref", pin, sha, "0" * len(sha))
    else:
        raise SystemExit(existing.stderr or "Could not read the pending claim.")

    def push(expected, source):
        return git(repo, "push", "--no-verify", "--no-follow-tags", "--recurse-submodules=no",
                   f"--force-with-lease={ref}:{expected}", remote, f"{source}:{ref}", check=False)

    # Even on a lost reply, only the observed remote owner determines admission.
    try:
        sent = push("", sha)
        diagnostic = sent.stderr.strip()
    except subprocess.TimeoutExpired:
        diagnostic = "push timed out"
    lookup = git(repo, "ls-remote", "--refs", remote, ref)
    if not lookup.stdout.strip():
        raise SystemExit(f"Claim not confirmed for #{number}: {diagnostic or 'ref absent'}")
    observed, name = lookup.stdout.strip().split()
    if name != ref:
        raise SystemExit(f"Unexpected claim ref: {name}")
    if observed != sha:
        git(repo, "update-ref", "-d", pin, sha)
        raise SystemExit(f"busy: issue #{number} already has another owner")

    check = subprocess.run([sys.executable, str(Path(__file__).with_name("github")),
                            "--repo", str(repo), "eligible", str(number)],
                           capture_output=True, text=True, timeout=60)
    if check.returncode:
        raise SystemExit(f"Eligibility unknown; claim retained for retry: {check.stderr.strip()}")
    eligible = json.loads(check.stdout)
    if eligible is False:
        released = push(sha, "")
        if released.returncode:
            raise SystemExit(f"Claim cleanup not confirmed: {released.stderr.strip()}")
        git(repo, "update-ref", "-d", pin, sha)
        raise SystemExit(f"Issue #{number} is no longer eligible.")
    if eligible is not True:
        raise SystemExit("Eligibility response invalid; claim retained for retry.")
    return {**attempt, "sha": sha, "ref": ref}
