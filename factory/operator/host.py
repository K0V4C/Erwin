"""Trusted main-checkout subprocess boundary. Never used by the receiver or shadow."""

import json
import os
import re
import subprocess
import sys
import threading
from pathlib import Path

from .config import normalize_owner
from .gates import pin
from .github_client import TickBudgetExhaustedError
from .receiver import read_private_secret_file
from .state import claim_matches, matching_admission
from .writer import WriteBlockedError, detached


def require(ok, reason):
    if not ok:
        raise WriteBlockedError(reason)


class WorkerFailed(RuntimeError):
    """The trusted host confirmed exit, but the result cannot authorize work."""


class LandingChanged(WriteBlockedError):
    """Canonical inputs changed before any merge request."""


class WriteNotSent(TickBudgetExhaustedError):
    """The request budget rejected the write before gh was invoked."""


def checks_command(script, path):
    if sys.platform != "win32":
        return ["bash", str(script), str(path)]
    exec_path = subprocess.check_output(["git", "--exec-path"], text=True, timeout=30).strip()
    bash = (Path(exec_path) / "../../.." / "bin" / "bash.exe").resolve()
    require(bash.is_file(), "Git for Windows Bash unavailable")
    return [str(bash), "--", script.as_posix(), path.as_posix()]


class OwnerHost:
    supports_unclaimed_landing = False

    def __init__(self, cfg, shared, reads):
        self.root, self.me, self.shared, self.reads = cfg.repo_root, cfg.operator, shared, reads
        self.bin = self.root / "factory/bin"
        self.writer_dir = cfg.state_dir / "writer"
        self.jobs, self.landings, self.reports = {}, {}, {}
        require(self.root == Path(__file__).resolve().parents[2] and cfg.repo == "K0V4C/Erwin"
                and cfg.mode == "live" and cfg.enabled is True, "owner adapter requires trusted checkout")
        require(self.git("symbolic-ref", "--short", "HEAD") == "main"
                and not self.git("status", "--porcelain", "--", "factory/bin", "factory/operator",
                                 "factory/checks.sh", "factory/config.json"), "trusted main required")
        for kind in ([], ["--push"]):
            url = self.git("remote", "get-url", *kind, "--all", "origin")
            require(re.fullmatch(r"(?:https://github\.com/|git@github\.com:|ssh://git@github\.com/)K0V4C/Erwin(?:\.git)?",
                                 url), "unexpected origin")
        require(not os.environ.get("GH_HOST") or os.environ["GH_HOST"] == "github.com", "wrong gh host")
        try:
            self.owner_only = "--owner-only" in self.run(self.command("dispatch", "--help"))
        except (WriteBlockedError, OSError, subprocess.SubprocessError):
            self.owner_only = False

    def run(self, args, *, cwd=None, body=None, timeout=60):
        result = subprocess.run(args, cwd=cwd or self.root, input=body, text=True, encoding="utf-8",
                                capture_output=True, timeout=timeout, check=False,
                                env={**os.environ, "GIT_TERMINAL_PROMPT": "0", "GH_PROMPT_DISABLED": "1"})
        require(result.returncode == 0, "owner subprocess failed")
        return result.stdout.rstrip("\r\n")

    def git(self, *args, cwd=None, timeout=60):
        return self.run(["git", *args], cwd=cwd, timeout=timeout)

    def command(self, name, *args):
        return [sys.executable, str(self.bin / name), "--repo", str(self.root), *args]

    def script(self, name, *args):
        return json.loads(self.run(self.command(name, *args), timeout=900))

    def api(self, path, method="GET", **payload):
        try:
            self.reads._consume_request()
        except TickBudgetExhaustedError as exc:
            if method == "GET":
                raise
            raise WriteNotSent(str(exc)) from exc
        command = ["gh", "api", "--hostname", "github.com", "--method", method, "repos/K0V4C/Erwin/" + path]
        if payload:
            command.extend(["--input", "-"])
        return json.loads(self.run(command, body=json.dumps(payload) if payload else None))

    def scan(self, guard, intake):
        """One JSONL scan. No issue number is selected or claimed by this host."""
        require(self.owner_only, "guarded dispatcher unavailable")
        args = self.command("dispatch", "--owner-only", "--limit", "1")
        with subprocess.Popen(args, cwd=self.root, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                              stderr=subprocess.DEVNULL, text=True, encoding="utf-8") as proc:
            timer = threading.Timer(1200, proc.kill)
            timer.start()
            guarded = started = done = False
            try:
                for line in proc.stdout:
                    event = json.loads(line)
                    kind = event["event"]
                    require(not done, "unexpected dispatch trailer")
                    if kind == "external":
                        require(type(event.get("issue")) is int and event["issue"] > 0, "invalid external issue")
                        intake(event)
                        continue
                    if kind == "guard":
                        require(not guarded and event == {"event": "guard"}, "unexpected guard")
                        guard()
                        report = self.script("prompt-guard", "--full", "--json")
                        require(report["verdict"] == report["llm"]["verdict"] == "PASS", "prompt guard failed")
                        guard(authorize=True)
                        guarded = True
                        proc.stdin.write("PASS\n")
                        proc.stdin.flush()
                    elif kind == "intake":
                        require(guarded and not started, "unauthorized intake")
                        started = True
                        intake(event)
                    elif kind == "done":
                        require(event["started"] == int(started) and
                                event["status"] == ("started" if started else "idle"), "dispatch mismatch")
                        done = True
                    else:
                        raise WriteBlockedError("dispatch failed")
                require(done and proc.wait(timeout=10) == 0, "incomplete dispatch")
            finally:
                timer.cancel()
                if proc.poll() is None:
                    proc.kill()

    def admitted(self, event):
        n, job = event["issue"], event["job_id"]
        require(re.fullmatch(fr"issue-{n}-[a-f0-9]{{32}}", job), "invalid intake job")
        status = self.script("job", "status", job)
        claim = status["claim"]
        return (status["id"] == job and status["issue"] == n and status["stage"] == "intake"
                and bool(status.get("dispatch_intent")) and claim["job"] == job and claim["issue"] == n
                and claim["sha"] == event["claim_sha"] and claim["run"] == event["run"]
                and self.local_claim(n, claim["sha"], job, event["run"]))

    def build_status(self, event):
        n, job, sha = event["issue"], event["job_id"], event["claim_sha"]
        status = self.script("job", "status", job)
        claim = status["claim"]
        require((status["id"], status["issue"], claim["sha"], claim["run"]) ==
                (job, n, sha, event["run"]), "builder identity changed")
        return status

    def build_finished(self, event):
        n, job, sha = event["issue"], event["job_id"], event["claim_sha"]
        status = self.build_status(event)
        if status["stage"] in ("merged", "rejected", "needs-info"):
            return status.get("teardown") == "done" and self.script("job", "claim-status", str(n))["sha"] != sha
        if event.get("checkpoint") and status["history"][-1]["at"] == event["checkpoint"]:
            return False
        return (status["stage"] == "merging" and bool(status.get("pr_number"))
                and self.local_claim(n, sha, job, event["run"]))

    def pause_proof(self, token, event):
        path = self.writer_dir / f"{token}.pause.json"
        if not path.exists():
            return None
        proof = json.loads(read_private_secret_file(path))
        job = self.script("job", "status", event["job_id"])
        stage = job["stage"]
        if stage not in ("spec-approval", "needs-human"):
            return None
        entry = job["history"][-1]
        expected = dict(token=token, actor=self.me, job_id=job["id"], issue=job["issue"],
                        run=job["claim"]["run"], claim_sha=job["claim"]["sha"], stage=stage,
                        at=entry["at"], exited=True)
        if (proof != expected or proof["exited"] is not True or entry["stage"] != stage
                or not all(expected[k] == event[k] for k in ("job_id", "issue", "run", "claim_sha"))
                or not self.local_claim(job["issue"], expected["claim_sha"], job["id"], expected["run"])):
            return None
        proof_id = [stage, entry["at"]]
        if job.get("pr_number") is not None:
            proof_id.append(job["pr_number"])
        return proof_id

    @staticmethod
    def acquired(status, sha, job):
        worker = status["owner"].get("owner")
        return bool(worker and any(row["job"] == job and row["sha"] == sha and row["phase"] == "acquired"
                                   and row["owner"] == worker for row in status["local"]))

    def local_claim(self, issue, sha, job, run):
        status = self.script("job", "claim-status", str(issue))
        return (status["sha"] == sha and claim_matches(dict(job=job, run=run), "factory/" + job, status["owner"])
                and self.acquired(status, sha, job))

    def worker_status(self, token):
        path = self.writer_dir / f"{token}.abandoned.json"
        if not path.exists():
            return "unknown"
        receipt = json.loads(read_private_secret_file(path))
        require(receipt == dict(token=token, actor=self.me, state="abandoned", exited=True,
                                guard_acknowledged=False) and receipt["exited"] is True
                and receipt["guard_acknowledged"] is False, "unverified abandoned worker")
        return "abandoned"

    def unlaunched(self, token, lane, target):
        path = self.writer_dir / f"{token}.unlaunched.json"
        if not os.path.lexists(path):
            return False
        proof = json.loads(read_private_secret_file(path))
        require(proof == dict(actor=self.me, token=token, lane=lane, target=target, launched=False)
                and proof["launched"] is False and not os.path.lexists(self.writer_dir / f"{token}.json"),
                "unverified pre-launch failure")
        return True

    def verify_claim(self, issue, sha, branch):
        self.jobs.pop(branch, None)
        admission = matching_admission(self.shared, issue, sha, branch)
        if not admission:
            return None
        job = admission["job"]
        owner = normalize_owner(admission["writer_owner"])
        status = self.script("job", "claim-status", str(issue))
        if status["sha"] != sha or not claim_matches(admission, branch, status["owner"]):
            return None
        if owner == self.me:
            if not self.acquired(status, sha, job):
                return None
            self.jobs[branch] = job
        return owner

    def fetch(self, pr):
        for branch, sha in ((pr.base_ref, pr.base_sha), (pr.head_ref, pr.head_sha)):
            ref = "refs/heads/" + branch
            self.git("check-ref-format", ref)
            require(self.git("ls-remote", "--refs", "origin", ref).split() == [sha, ref], "remote ref drift")
            self.git("fetch", "--no-write-fetch-head", "--no-tags", "--refmap=", "origin", ref)
            require(self.git("rev-parse", "--verify", sha + "^{commit}") == sha, "missing pin")

    def checks(self, pr):
        key = (pr.number, *pin(pr))
        if key in self.reports:
            return self.reports[key]
        with detached(self.root, pr) as path:
            names = self.git("diff", "--no-renames", "--name-only", "-z",
                             f"{pr.base_sha}...{pr.head_sha}", cwd=path)
            paths = names.removesuffix("\0").split("\0")
            require(names.endswith("\0") and all(paths) and len(paths) == len(set(paths)), "invalid pinned diff")
            args = ("--target", str(path), "--base", pr.base_sha)
            risk = self.script("risk-classify", *args)
            require(risk["base_ref"] == pr.base_sha and type(risk["files_changed"]) is int
                    and risk["files_changed"] == len(paths)
                    and type(risk["auto_merge_eligible"]) is bool, "invalid risk report")
            risk.update(paths=paths, checks=False, test_diff=False)
            try:
                self.run(checks_command(self.root / "factory/checks.sh", path), timeout=1800)
                risk["checks"] = True
                diff = self.script("verify-test-diff", *args)
                results = diff.get("results") if isinstance(diff, dict) else None
                risk["test_diff"] = bool(isinstance(results, list) and results
                                         and diff.get("base_ref") == pr.base_sha and diff.get("verdict") == "PASS"
                                         and all(isinstance(row, dict) and row.get("status") == "VERIFIED_REGRESSION_GUARD"
                                                 for row in results))
            except (WriteBlockedError, OSError, ValueError, subprocess.SubprocessError):
                # An unsuccessful gate is a human hold, never an automatic approval.
                pass
        self.reports[key] = risk
        return risk

    def proof(self, pr):
        self.fetch(pr)
        risk = self.checks(pr)
        eligible = risk["auto_merge_eligible"] and risk["computed_risk"] in ("low", "medium") \
            and risk["escalation_triggers"] == []
        surfaces = set()
        for n in pr.linked_issue_numbers:
            _, admission = self.shared.read(f"issue-{n}")
            if admission:
                # Route the superset on both PCs: claim-status does not expose remote job routing.
                surfaces.update(("security", "ui"))
                if admission["writer_owner"] == self.me:
                    job = self.script("job", "status", admission["job"])
                    require(job["claim"]["sha"] == admission["claim_sha"], "job claim changed")
                    surfaces.update(job["surfaces"])
                    eligible = eligible and job["stage"] == "merging" and job.get("pr_number") == pr.number
        job_id = self.jobs.get(pr.head_ref)
        if job_id and eligible and not self.reviewed_bridge():
            eligible = False
        self.landings[pr.number] = (pr.head_ref, pin(pr), job_id)
        holds = [] if eligible else ["risk"]
        holds.extend(name for name in ("checks", "test_diff") if not risk[name])
        return dict(pin=pin(pr), surfaces=sorted(surfaces), paths=risk["paths"], risk_classify=True,
                    checks=risk["checks"], test_diff=risk["test_diff"],
                    auto_merge_eligible=not holds, human_gates=holds)

    def flag(self, target, labels):
        self.api(f"issues/{int(target.split('-')[1])}/labels", "POST", labels=labels)

    def submit_pr_review(self, number, event, body, sha):
        self.api(f"pulls/{number}/reviews", "POST", event=event, body=body, commit_id=sha)

    def post_pr_comment(self, number, body):
        self.api(f"issues/{number}/comments", "POST", body=body)

    def reply_review_thread(self, number, root, body):
        self.api(f"pulls/{number}/comments/{int(root)}/replies", "POST", body=body)

    def existing_writer(self, pr, claim):
        if not claim:
            require(not pr.head_ref.startswith("factory/"), "unverified factory branch")
            require(f"branch refs/heads/{pr.head_ref}" not in self.git("worktree", "list", "--porcelain").splitlines(),
                    "branch already has a local writer")
            return self.root.parent / "Erwin-pr-monitor-worktrees" / f"pr-{pr.number}-{pr.head_sha[:8]}-reply"
        job = self.script("job", "status", self.jobs[pr.head_ref])
        require(job["stage"] in ("build", "validate", "gate", "critic", "review", "approve", "merging")
                and job["claim"]["sha"] == claim
                and job["branch"] == pr.head_ref and job["pr_number"] == pr.number, "not the current builder")
        return Path(job["worktree"])

    def reply_only(self, pr):
        return self.script("job", "status", self.jobs[pr.head_ref])["stage"] != "build"

    def rework_job(self, pr, record):
        job = self.jobs[pr.head_ref]
        status = self.script("job", "status", job)
        require(status["stage"] in ("build", "validate", "gate", "critic", "review", "approve", "merging")
                and status["id"] == job and status["branch"] == pr.head_ref and status["pr_number"] == pr.number
                and status["issue"] == record.issue_number and status["claim"]["sha"] == record.claim_sha
                and self.git("rev-parse", "--abbrev-ref", "HEAD", cwd=status["worktree"]) == pr.head_ref
                and self.git("rev-parse", "HEAD", cwd=status["worktree"]) == pr.head_sha
                and self.local_claim(record.issue_number, record.claim_sha, job, status["claim"]["run"]),
                "unverified factory writer")
        return dict(job_id=job, issue=record.issue_number, claim_sha=record.claim_sha,
                    run=status["claim"]["run"], path=status["worktree"],
                    checkpoint=status["history"][-1]["at"], stage=status["stage"])

    def prepare(self, token, pr, route):
        self.fetch(pr)
        claimed = pr.head_ref in self.jobs
        if route and claimed:
            require(self.git("symbolic-ref", "--short", "HEAD", cwd=route) == pr.head_ref,
                    "wrong existing branch")
            path = route
        else:
            path = route or (self.root.parent / "Erwin-pr-monitor-worktrees" /
                             f"pr-{pr.number}-{pr.head_sha[:8]}-council-{token}")
            require(not os.path.lexists(path), "checkout already reserved")
            self.git("worktree", "add", "--detach", str(path), pr.head_sha)
        require(self.git("rev-parse", "HEAD", cwd=path) == pr.head_sha
                and not self.git("status", "--porcelain", cwd=path), "dirty or stale worker checkout")
        return dict(path=str(path), temporary=not (route and claimed))

    def completion(self, request):
        result = json.loads(read_private_secret_file(Path(request["result_file"])))
        require(isinstance(result, dict) and all(result.get(k) == request[k] for k in ("token", "actor", "pin", "number"))
                and result.get("exited") is True, "unverified worker exit or wrong handoff")
        path = Path(request["path"])
        if not path.is_dir():
            raise WorkerFailed("worker exited without its pinned checkout")
        results = result.get("results")
        if result.get("failed") or not isinstance(results, dict) or set(results) != set(request["slots"]):
            raise WorkerFailed("incomplete worker results")
        expected = request["pin"][2]
        if "rework" in results:
            if not isinstance(results["rework"], dict):
                raise WorkerFailed("invalid rework receipt")
            expected = results["rework"].get("sha", expected)
        if (self.git("rev-parse", "HEAD", cwd=path) != expected
                or self.git("status", "--porcelain", cwd=path)):
            raise WorkerFailed("worker checkout drift")
        return results

    def cleanup(self, request, *, published_sha=None):
        if request["temporary"]:
            path = Path(request["path"])
            if path.exists():
                # Discard only the isolated read-only council, not unpushed writer work.
                if "rework" in request["slots"]:
                    if (self.git("status", "--porcelain", cwd=path)
                            or self.git("rev-parse", "HEAD", cwd=path) != (published_sha or request["pin"][2])):
                        return
                    self.git("worktree", "remove", str(path))
                else:
                    self.git("worktree", "remove", "--force", str(path))

    def verify_fix(self, route, old, new):
        self.git("merge-base", "--is-ancestor", old, new, cwd=route)
        paths = self.git("diff", "--no-renames", "--name-only", "-z", old, new, cwd=route)
        require(paths and not any(p.startswith(("factory/bin/", "factory/config.json", "factory/checks.sh",
                                               ".githooks/", ".github/workflows/")) for p in paths.split("\0")),
                "fix requires human approval")
        return self.git("rev-parse", "HEAD", cwd=route) == new and not self.git("status", "--porcelain", cwd=route)

    def push(self, route, branch, sha, expected):
        ref = "refs/heads/" + branch
        self.git("check-ref-format", ref)
        self.git("push", "--no-follow-tags", "--no-mirror", "--recurse-submodules=no",
                 f"--force-with-lease={ref}:{expected}", "origin", f"{sha}:{ref}", cwd=route, timeout=1800)

    def verify_push(self, pr, old, actor):
        self.git("merge-base", "--is-ancestor", old, pr.head_sha)
        ref = "refs/heads/" + pr.head_ref
        if actor != self.me or self.git("ls-remote", "--refs", "origin", ref).split() != [pr.head_sha, ref]:
            return False
        # Commit attribution alone cannot identify who pushed the ref.
        for page in range(1, 4):
            rows = self.api(f"events?per_page=100&page={page}")
            require(isinstance(rows, list), "invalid push history")
            for event in rows:
                if event["type"] != "PushEvent":
                    continue
                data = event["payload"]
                if data.get("ref") == ref and data.get("head") == pr.head_sha:
                    return (data.get("before") == old and event["actor"]["login"] == actor
                            and event["repo"]["name"] == "K0V4C/Erwin")
            if len(rows) < 100:
                break
        return False

    def reviewed_bridge(self):
        return "--reviewed" in self.run(self.command("github", "merge-pr", "--help")).split()

    def reviewed_merge(self, job, number, reviewed):
        require(self.reviewed_bridge(), "reviewed merge bridge required")
        return self.script("github", "merge-pr", job, "--pr-number", str(number), "--reviewed", *reviewed)

    def merge_pr(self, number, sha):
        branch, reviewed, job = self.landings[number]
        require(reviewed[2] == sha, "stale landing")
        if job:
            status = self.script("job", "status", job)
            require(status.get("pr_number") == number and status["stage"] == "merging"
                    and status["branch"] == branch and self.git("rev-parse", f"refs/heads/{branch}") == sha,
                    "factory landing not authorized")
            self.reviewed_merge(job, number, reviewed)
            return
        raise LandingChanged("unclaimed merge cannot pin the reviewed base at write time")

    def verify_merge(self, pr, actor):
        row = self.api(f"pulls/{pr.number}")
        return (row["number"] == pr.number and row["merged"] is True and row["head"]["sha"] == pr.head_sha
                and row["merge_commit_sha"] == pr.merge_commit_sha and row["merged_by"]["login"] == actor == self.me)

    def release_claim(self, issue, sha, number, reviewed):
        _, admission = self.shared.read(f"issue-{issue}")
        require(admission and admission["claim_sha"] == sha and admission["writer_owner"] == self.me,
                "unknown terminal claim")
        job = admission["job"]
        status = self.script("job", "status", job)
        require(status["claim"]["sha"] == sha and status["issue"] == issue
                and status["pr_number"] == number, "terminal job mismatch")
        if status["stage"] == "merging":
            if not status.get("merge_sha"):
                # The bridge's already-merged branch records its missing receipt without another PUT.
                require(self.script("github", "merge-status", job) == "merged", "unconfirmed bridge merge")
                receipt = self.reviewed_merge(job, number, reviewed)
                require(receipt["merged"] is True and receipt["pr_number"] == status["pr_number"],
                        "invalid terminal receipt")
            self.run(self.command("job", "transition", job, "merged"))
        elif status["stage"] != "merged":
            return False
        self.run(self.command("job", "cleanup", job))
        return self.script("job", "claim-status", str(issue))["sha"] is None
