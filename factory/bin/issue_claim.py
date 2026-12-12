"""Write-ahead journal and Git lease protocol for issue-backed jobs."""

import datetime as dt
import hashlib
import json
import os
import re
import subprocess
import sys
import time
import uuid
from contextlib import nullcontext
from pathlib import Path

from factory_lib import atomic_write_json, file_lock, utc_now, validate_job_id


LIMIT = 3
OID = re.compile(r"(?:[0-9a-f]{40}|[0-9a-f]{64})\Z")


class AdmissionOutcome(SystemExit):
    def __init__(self, code, message):
        super().__init__(message)
        self.exit_code = code


def job_key(job_id):
    return hashlib.sha256(validate_job_id(job_id).encode()).hexdigest()


def journal(repo, job_id):
    return repo / "factory" / "jobs" / ".claims" / (job_key(job_id) + ".json")


def admission_lock(repo, job_id, *, timeout=60):
    return file_lock(journal(repo, job_id).with_suffix(".lock"), timeout=timeout)


def effect_lock(repo, job_id, *, timeout=60):
    return file_lock(repo / "factory" / "jobs" / validate_job_id(job_id) / "github.lock", timeout=timeout)


def read_record(repo, job_id):
    path = journal(repo, job_id)
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else None


def recovery_path(repo, sha):
    if not OID.fullmatch(sha):
        raise SystemExit("Invalid recovery SHA.")
    return journal(repo, "recovery").parent / "manual" / (sha + ".json")


def record(repo, attempt, **updates):
    attempt.update(updates)
    path = (recovery_path(repo, attempt["sha"]) if attempt.get("foreign_recovery")
            else journal(repo, attempt["job"]))
    atomic_write_json(path, attempt)


def git(repo, *args, input=None, check=True):
    env = {**os.environ, "GIT_TERMINAL_PROMPT": "0"}
    if "commit-tree" in args:
        for role in ("AUTHOR", "COMMITTER"):
            env[f"GIT_{role}_NAME"] = "Erwin Factory"
            env[f"GIT_{role}_EMAIL"] = "factory@localhost"
    result = subprocess.run(["git", "-C", str(repo), *args], input=input, text=True,
                            env=env, capture_output=True, timeout=60)
    if check and result.returncode:
        raise SystemExit(result.stderr.strip() or f"git {args[0]} failed ({result.returncode})")
    return result


def bridge(repo, *args):
    try:
        result = subprocess.run([sys.executable, str(Path(__file__).with_name("github")),
                                 "--repo", str(repo), *map(str, args)], text=True,
                                capture_output=True, timeout=60)
    except subprocess.TimeoutExpired:
        raise SystemExit(f"GitHub {args[0]} timed out; reconcile before retry.")
    if result.returncode:
        raise SystemExit(result.stderr.strip() or f"GitHub {args[0]} failed.")
    try:
        return json.loads(result.stdout)
    except ValueError:
        raise SystemExit(f"Invalid GitHub {args[0]} response.")


def endpoint(repo, cfg):
    slug = cfg["repo"]
    if not re.fullmatch(r"[a-zA-Z0-9_-]+/[a-zA-Z0-9_.-]+", slug):
        raise SystemExit("Expected GitHub owner/repository.")
    canonical = f"https://github.com/{slug}.git"
    urls = git(repo, "remote", "get-url", "--push", "--all", "origin").stdout.splitlines()
    equivalents = {git(repo, "ls-remote", "--get-url", canonical).stdout.strip(),
                   canonical.removesuffix(".git"), f"git@github.com:{slug}.git",
                   f"git@github.com:{slug}", f"ssh://git@github.com/{slug}.git"}
    if len(urls) != 1 or urls[0] not in equivalents or urls[0].startswith("-"):
        raise SystemExit("origin must push to the configured issue repository.")
    remote = urls[0]
    # Git applies insteadOf / pushInsteadOf even to an explicit URL argument.
    # Refuse a second rewrite: the observed endpoint must be the one receiving the lease.
    rewrites = git(repo, "config", "--null", "--get-regexp", r"^url\..*\.(insteadof|pushinsteadof)$", check=False)
    if rewrites.returncode not in {0, 1}:
        raise SystemExit("Cannot read URL rewrite configuration.")
    for pair in filter(None, rewrites.stdout.split("\0")):
        if remote.startswith(pair.partition("\n")[2]):
            raise SystemExit("Claim URL has a second rewrite; cannot confirm identical read/push endpoint.")
    return remote


def claim_ref(number):
    if type(number) is not int or number < 1:
        raise SystemExit("Expected positive issue number.")
    return f"refs/heads/factory-claims/issue-{number}"


def observe(repo, remote, number):
    ref = claim_ref(number)
    try:
        lines = git(repo, "ls-remote", "--refs", remote, ref).stdout.splitlines()
    except subprocess.TimeoutExpired:
        raise SystemExit("Ownership lookup timed out; do not dispatch or release.")
    if not lines:
        return None
    fields = lines[0].split()
    if len(lines) != 1 or len(fields) != 2 or not OID.fullmatch(fields[0]) or fields[1] != ref:
        raise SystemExit("Malformed claim lookup; do not dispatch or release.")
    return fields[0]


def send(repo, remote, number, expected, source):
    ref = claim_ref(number)
    if not ((not expected and OID.fullmatch(source)) or (not source and OID.fullmatch(expected))):
        raise SystemExit("Invalid claim lease.")
    try:
        result = git(repo, "push", "--no-verify", "--no-mirror", "--no-follow-tags", "--recurse-submodules=no",
                     f"--force-with-lease={ref}:{expected}", remote, f"{source}:{ref}", check=False)
    except subprocess.TimeoutExpired:
        return "push timed out"
    return (result.stderr or "push failed").strip() if result.returncode else ""


def retryable(diagnostic):
    if re.search(r"authenticat|authoriz|permission|forbidden|403|401|denied", diagnostic, re.I):
        return False
    return not diagnostic or bool(re.search(
        r"timed out|timeout|connection (reset|refused)|could not resolve|hang up|hung up|"
        r"remote end hung|early EOF|temporar|502|503|504|stale info|couldn't connect", diagnostic, re.I))


def pin_name(job):
    return "refs/worktree/erwin/pending/" + job_key(job)


def worker_id(repo):
    # Stable per checkout, including for two clones using the same GitHub login.
    path = journal(repo, "owner").parent / "worker-id"
    with file_lock(path.with_suffix(".lock")):
        if not path.exists():
            atomic_write_json(path, uuid.uuid4().hex)
        value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, str) or not re.fullmatch(r"[a-f0-9]{32}", value):
        raise SystemExit("Invalid checkout worker identifier.")
    return value


def branch_name(repo, name):
    if not isinstance(name, str) or not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_./-]*", name):
        raise SystemExit("Missing or invalid claim branch metadata; do not release.")
    git(repo, "check-ref-format", "refs/heads/" + name)
    return name


def new_record(repo, cfg, job, number, label, requeue):
    pin = pin_name(job)
    existing = git(repo, "show-ref", "--verify", "--quiet", pin, check=False)
    if existing.returncode == 0:
        sha = git(repo, "rev-parse", pin).stdout.strip()
        identity = json.loads(git(repo, "show", "-s", "--format=%B", sha).stdout)
        if (identity["repo"], identity["issue"], identity["job"]) != (cfg["repo"], number, job):
            raise SystemExit("Pinned attempt belongs to a different job/issue.")
    elif existing.returncode == 1:
        # A pseudonymous worker identifier, never a hostname, path, email or credential.
        identity = dict(repo=cfg["repo"], issue=number, job=job, run=uuid.uuid4().hex,
                        owner=worker_id(repo), created_at=utc_now(),
                        head=branch_name(repo, cfg.get("branch_prefix", "factory/") + job),
                        base=branch_name(repo, cfg.get("base_branch", "main")))
        tree = git(repo, "mktree", input="").stdout.strip()
        sha = git(repo, "-c", "commit.gpgSign=false", "commit-tree", tree, "-m",
                  json.dumps(identity)).stdout.strip()
        git(repo, "update-ref", pin, sha, "0" * len(sha))
    else:
        raise SystemExit("Cannot read local claim pin.")
    attempt = {**identity, "sha": sha, "ref": claim_ref(number), "phase": "pending",
               "label": label, "requeue": requeue, "pushes": 0, "job_write_intent": False}
    record(repo, attempt)
    return attempt


def identity(attempt):
    return {k: attempt[k] for k in ("repo", "issue", "job", "owner", "run", "sha", "ref")}


def acquire_issue(repo, cfg, job_id, number, label=None, requeue=False):
    claim_ref(number)
    remote = endpoint(repo, cfg)  # get-url uses only local configuration.
    a = read_record(repo, job_id) or new_record(repo, cfg, job_id, number, label, requeue)
    if (a["repo"], a["issue"], a["label"], a["requeue"]) != (cfg["repo"], number, label, requeue):
        raise SystemExit("Job ID already pinned to another issue, selector or requeue.")
    if a["phase"] in {"cleanup", "blocked-cleanup"} and a.get("reason") == "stale":
        cleanup(repo, remote, a)
    if a["phase"] == "released" and a.get("reason") == "stale":
        raise AdmissionOutcome(21, f"Issue #{number} is no longer eligible. Use a fresh job ID after requeue.")
    if a["phase"] not in {"pending", "acquired", "busy", "blocked-acquire"}:
        raise SystemExit(f"Claim {a['phase']}; inspect claim-status, do not restart intake.")
    observed = observe(repo, remote, number)
    while observed != a["sha"]:
        if a["phase"] == "acquired":
            quarantine(repo, a)
        if observed:
            record(repo, a, phase="busy")
            raise AdmissionOutcome(20, f"busy: issue #{number} already has another owner")
        if a["phase"] == "blocked-acquire" or a["pushes"] >= LIMIT:
            record(repo, a, phase="blocked-acquire")
            raise SystemExit("blocked-acquire: inspect claim-status and reconcile; no automatic retries.")
        if a["pushes"]:
            time.sleep(0.25 * 2 ** (a["pushes"] - 1))
        record(repo, a, pushes=a["pushes"] + 1, phase="pending")
        diagnostic = send(repo, remote, number, "", a["sha"])
        if not retryable(diagnostic):
            record(repo, a, phase="blocked-acquire")
        observed = observe(repo, remote, number)
    record(repo, a, phase="acquired")
    try:
        eligible = bridge(repo, "parked" if requeue else "eligible", number,
                          *(("--label", label) if label and not requeue else ()))
    except SystemExit as exc:
        raise SystemExit(f"Eligibility unknown; claim retained: {exc}")
    if eligible is False:
        record(repo, a, phase="cleanup", reason="stale")
        cleanup(repo, remote, a)
        raise AdmissionOutcome(21, f"Issue #{number} is no longer eligible.")
    if eligible is not True:
        raise SystemExit("Eligibility unknown; claim retained.")
    return identity(a)


def quarantine(repo, attempt):
    record(repo, attempt, phase="quarantined")
    raise SystemExit("Ownership lost; old worker quarantined. Stop it and its children.")


def job_record(repo, cfg, data):
    a = read_record(repo, data["id"])
    if not a or a["repo"] != cfg["repo"] or a["issue"] != data["issue"] or identity(a) != data.get("claim"):
        raise SystemExit("No matching durable claim; stop and reconcile this job.")
    return a


def verify_job_claim(repo, cfg, data, *, retry_unknown=False):
    if data.get("issue") is None:
        return
    a = job_record(repo, cfg, data)
    if a["phase"] != "acquired" and not (retry_unknown and a["phase"] == "verify-unknown"):
        raise SystemExit(f"Claim is {a['phase']}; no work or mutation authorized.")
    try:
        observed = observe(repo, endpoint(repo, cfg), a["issue"])
    except (SystemExit, subprocess.TimeoutExpired) as exc:
        record(repo, a, phase="verify-unknown")
        raise SystemExit(f"Ownership indeterminate; stop worker and retry job resume after restoring access: {exc}")
    if observed != a["sha"]:
        quarantine(repo, a)
    if a["phase"] == "verify-unknown":
        record(repo, a, phase="acquired")


def complete_cleanup(repo, a, observed):
    if a.get("foreign_recovery"):
        # A maintainer can have an unrelated local job (and pin) with the same job ID.
        record(repo, a, phase="released", replaced=bool(observed))
        return
    pin = pin_name(a["job"])
    result = git(repo, "show-ref", "--verify", "--quiet", pin, check=False)
    if result.returncode == 0:
        git(repo, "update-ref", "-d", pin, a["sha"])
    elif result.returncode != 1:
        raise SystemExit("Local pin cleanup failed; inspect before retry.")
    record(repo, a, phase="released", replaced=bool(observed))


def cleanup(repo, remote, a):
    # Intent precedes deletion. After a crash, never recreate the ref to delete it.
    number, sha = a["issue"], a["sha"]
    observed = observe(repo, remote, number)
    while observed == sha:
        count = a.get("deletes", 0)
        if count >= LIMIT or a["phase"] == "blocked-cleanup":
            record(repo, a, phase="blocked-cleanup")
            raise SystemExit("blocked-cleanup: stop and reconcile; use manual conditional release.")
        if count:
            time.sleep(0.25 * 2 ** (count - 1))
        record(repo, a, phase="cleanup", deletes=count + 1)
        diagnostic = send(repo, remote, number, sha, "")
        if not retryable(diagnostic):
            record(repo, a, phase="blocked-cleanup")
        observed = observe(repo, remote, number)
    complete_cleanup(repo, a, observed)


def release_job_claim(repo, cfg, data):
    """Release under the caller's job/effects locks. Never publish from this helper."""
    if data.get("issue") is None:
        return
    a = job_record(repo, cfg, data)
    if a["phase"] == "released":
        return
    remote = endpoint(repo, cfg)
    if a["phase"] in {"cleanup", "blocked-cleanup"}:
        observed = observe(repo, remote, a["issue"])
        if observed != a["sha"]:
            complete_cleanup(repo, a, observed)
            return
        if a["phase"] == "blocked-cleanup":
            raise SystemExit("blocked-cleanup: stop and reconcile; use manual conditional release.")
    else:
        if data["stage"] not in {"needs-info", "merged", "rejected"}:
            raise SystemExit("Refusing normal release of a non-terminal/non-parked job.")
        verify_job_claim(repo, cfg, data, retry_unknown=True)
        a = job_record(repo, cfg, data)
    count = a.get("disposition_reads", 0)
    if count >= LIMIT:
        record(repo, a, phase="blocked-disposition")
        raise SystemExit("blocked-disposition: inspect issue/PR and reconcile manually.")
    record(repo, a, disposition_reads=count + 1)
    disposed = bridge(repo, "parked" if data["stage"] == "needs-info" else "disposition", a["issue"])
    if disposed is not True:
        if count + 1 == LIMIT:
            record(repo, a, phase="blocked-disposition")
        raise SystemExit("Issue disposition not confirmed; claim retained. Reconcile issue, then cleanup.")
    record(repo, a, phase="cleanup", reason=data["stage"], disposition_reads=0)
    cleanup(repo, remote, a)


def inspect_claim(repo, cfg, number, *, local_only=False):
    claim_ref(number)
    remote = None if local_only else endpoint(repo, cfg)
    sha = None if local_only else observe(repo, remote, number)
    directory = journal(repo, "status").parent
    local = [json.loads(p.read_text(encoding="utf-8"))
             for sub in (directory, directory / "manual") for p in sub.glob("*.json")]
    local = [a for a in local if a.get("issue") == number and a.get("repo") == cfg["repo"]]
    owner = None
    if sha:
        git(repo, "fetch", "--no-tags", "--no-write-fetch-head", remote, claim_ref(number))
        owner = json.loads(git(repo, "show", "-s", "--format=%B", sha).stdout)
        if owner.get("repo") != cfg["repo"] or owner.get("issue") != number:
            raise SystemExit("Unexpected remote claim metadata. Do not release.")
    age = None
    if owner and owner.get("created_at"):
        age = max(0, int((dt.datetime.now(dt.timezone.utc) -
                          dt.datetime.fromisoformat(owner["created_at"])).total_seconds()))
    for a in local:
        path = repo / "factory" / "jobs" / validate_job_id(a["job"]) / "job.json"
        job = json.loads(path.read_text(encoding="utf-8")) if not a.get("foreign_recovery") and path.is_file() else {}
        a.update(stage=job.get("stage"), dispatch_intent=job.get("dispatch_intent"), teardown=job.get("teardown"))
    return dict(issue=number, remote_checked=not local_only, sha=sha, owner=owner, age_seconds=age, local=local,
                pending_cleanup=any(a["phase"] in {"cleanup", "blocked-cleanup"} for a in local),
                action="Never steal by age. Stop worker/children and disable resume; reconcile PR and issue first.")


def manual_release(repo, cfg, args):
    if not (OID.fullmatch(args.expected_sha) and args.worker_stopped and args.operations_reconciled):
        raise SystemExit("Expected exact SHA; stop worker/children, disable resume and reconcile operations first.")
    status = inspect_claim(repo, cfg, args.number)
    if status["sha"] != args.expected_sha:
        old = next((a for a in status["local"] if a["sha"] == args.expected_sha and
                    a.get("reason") == "manual" and a["phase"] in {"cleanup", "blocked-cleanup", "released"}), None)
        if old:
            with admission_lock(repo, old["job"]):
                a = (json.loads(recovery_path(repo, args.expected_sha).read_text(encoding="utf-8"))
                     if old.get("foreign_recovery") else read_record(repo, old["job"]))
                observed = observe(repo, endpoint(repo, cfg), args.number)
                if observed != args.expected_sha and a["sha"] == args.expected_sha:
                    complete_cleanup(repo, a, observed)
                    return
        raise SystemExit("Observed SHA changed or absent; no deletion.")
    job = validate_job_id(status["owner"]["job"])
    # Pending attempts have no job directory. Don't create a fake active job for recovery.
    with admission_lock(repo, job):
        a = read_record(repo, job)
        path = repo / "factory" / "jobs" / job / "job.json"
        matching = a and a["sha"] == args.expected_sha and a["issue"] == args.number
        state = json.loads(path.read_text(encoding="utf-8")) if matching and path.is_file() else None
        never_admitted = matching and not path.exists() and a.get("job_write_intent") is False
        local_evidence = matching and state and state.get("claim") == identity(a)
        if not (never_admitted or local_evidence):
            owner = status["owner"]
            head = branch_name(repo, owner.get("head"))
            base = branch_name(repo, owner.get("base"))
            if bridge(repo, "recovery-status", args.number, "--claim-sha", args.expected_sha,
                      "--head", head, "--base", base) is not True:
                raise SystemExit("Remote issue/PR settlement not proven; lost checkout takeover blocked.")
            a = dict(repo=cfg["repo"], job=job, issue=args.number, sha=args.expected_sha,
                     owner=owner["owner"], run=owner["run"], foreign_recovery=True)
            record(repo, a, phase="cleanup", deletes=0, reason="manual")
            cleanup(repo, endpoint(repo, cfg), a)
            return
        with effect_lock(repo, job) if path.is_file() else nullcontext():
            if path.is_file():
                merge = bridge(repo, "merge-status", job)
                if merge not in {"merged", "open", "closed", "none"} or (
                        (state.get("merge_intent") or state["stage"] == "merging") and merge != "merged"):
                    raise SystemExit("Indeterminate merge; takeover blocked.")
            disposition = bridge(repo, "disposition", args.number)
            if type(disposition) is not bool:
                raise SystemExit("Indeterminate issue disposition; takeover blocked.")
            record(repo, a, phase="cleanup", deletes=0, reason="manual")
            cleanup(repo, endpoint(repo, cfg), a)
