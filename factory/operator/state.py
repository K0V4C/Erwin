"""Coordination only: shared Git leases and private local intent journal."""

import json
import os
import sqlite3
import subprocess
import uuid
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path

from .github_client import CanonicalReadError, OID_RE
from .receiver import ensure_private_file, prepare_private_dir, validate_private_file, validate_private_sidecar_if_present


class Conflict(RuntimeError):
    pass


@dataclass(frozen=True)
class SharedPrRecord:
    number: int
    writer_owner: str
    claim_sha: str | None
    issue_number: int | None
    admitted_at: int
    deadline_at: int
    size_class: str
    initial_head: str
    peer_extension: dict | None = None
    council_evidence: dict | None = None
    stall: dict | None = None
    merge_intent: dict | None = None
    responses: dict | None = None


class GitRefSharedStateStore:
    """JSON commit messages on dedicated refs; never update the checkout."""

    def __init__(self, root, remote="origin"):
        self.root = root
        self.remote = remote

    def git(self, *args, text=None):
        return subprocess.run(
            ["git", "-C", str(self.root), *args], input=text, text=True, encoding="utf-8",
            capture_output=True, timeout=60, check=True,
            env={**os.environ, "GIT_TERMINAL_PROMPT": "0"},
        ).stdout.strip()

    @staticmethod
    def ref(key):
        if key != "capacity":
            kind, number = key.split("-")
            if kind not in ("pr", "issue") or not number.isdecimal() or int(number) < 1:
                raise ValueError("invalid coordination key")
        return "refs/heads/factory-operator/" + key

    def read(self, key):
        ref = self.ref(key)
        row = self.git("ls-remote", "--refs", self.remote, ref)
        if not row:
            return None, None
        oid, name = row.split()
        if name != ref or not OID_RE.fullmatch(oid):
            raise ValueError("invalid state ref")
        self.git("fetch", "--no-tags", "--no-write-fetch-head", self.remote, ref)
        data = json.loads(self.git("show", "-s", "--format=%s", oid))
        if not isinstance(data, dict):
            raise ValueError("invalid coordination state")
        return oid, data

    def cas(self, key, expected, value):
        ref = self.ref(key)
        if expected is not None and not OID_RE.fullmatch(expected):
            raise ValueError("invalid lease")
        oid = ""
        if value is not None:
            tree = self.git("mktree", text="")
            parent = ["-p", expected] if expected else []
            # Unique commits prevent two identical concurrent writes both reporting success.
            oid = self.git("-c", "user.name=Operator", "-c", "user.email=operator@localhost",
                           "commit-tree", tree, *parent, "-m", json.dumps(value),
                           "-m", uuid.uuid4().hex)
        try:
            # Like issue_claim: only empty-tree metadata leases, never a source branch.
            self.git("push", "--no-verify", "--no-mirror", "--no-follow-tags", "--recurse-submodules=no",
                     f"--force-with-lease={ref}:{expected or ''}", self.remote, f"{oid}:{ref}")
        except subprocess.CalledProcessError as exc:
            raise Conflict(key) from exc
        return oid


def matching_admission(store, issue, sha, branch):
    _, admission = store.read(f"issue-{issue}")
    if (not admission or admission.get("claim_sha") != sha or not admission.get("run")
            or not admission.get("job") or branch != "factory/" + admission["job"]):
        return None
    return admission


def claim_matches(admission, branch, claim):
    return (isinstance(claim, dict) and claim.get("head") == branch and claim.get("job") == admission["job"]
            and bool(claim.get("run")) and claim["run"] == admission.get("run"))


class SharedSnapshots:
    """Shadow reads metadata commits by exact OID, without fetching into the writer's Git store."""

    def __init__(self, cfg, reads, remote="origin", git="git"):
        self.cfg, self.reads, self.remote, self.git = cfg, reads, remote, git

    def commit(self, oid):
        if not OID_RE.fullmatch(oid):
            raise CanonicalReadError("invalid metadata SHA")
        row = self.reads._run_gh_json(["api", f"repos/{self.cfg.repo}/git/commits/{oid}"])
        if not isinstance(row, dict) or row.get("sha") != oid or not isinstance(row.get("message"), str):
            raise CanonicalReadError("metadata identity mismatch")
        data = json.loads(row["message"].split("\n", 1)[0])
        if not isinstance(data, dict):
            raise CanonicalReadError("invalid metadata")
        return data

    def read(self, key):
        ref = GitRefSharedStateStore.ref(key)
        row = subprocess.run([self.git, "-C", str(self.cfg.repo_root), "ls-remote", "--refs", self.remote, ref],
                             text=True, capture_output=True, check=True, timeout=60,
                             env={**os.environ, "GIT_TERMINAL_PROMPT": "0"}).stdout.split()
        if not row:
            return None, None
        if len(row) != 2 or row[1] != ref:
            raise CanonicalReadError("invalid snapshot ref")
        return row[0], self.commit(row[0])

    def verify_claim(self, issue, sha, branch):
        admission = matching_admission(self, issue, sha, branch)
        if not admission:
            return None
        claim = self.commit(sha)
        if (claim.get("repo") == self.cfg.repo and claim.get("issue") == issue
                and claim_matches(admission, branch, claim)):
            return admission["writer_owner"]
        return None


class Journal:
    def __init__(self, directory: Path):
        prepare_private_dir(directory)
        self.path = directory / "state.sqlite3"
        with closing(self.connect()) as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.execute("CREATE TABLE IF NOT EXISTS entries (key TEXT PRIMARY KEY, value TEXT NOT NULL)")

    def connect(self):
        if not os.path.lexists(self.path):
            self.path.touch(mode=0o600, exist_ok=False)
            ensure_private_file(self.path)
        validate_private_file(self.path)
        for suffix in ("-wal", "-shm", "-journal"):
            validate_private_sidecar_if_present(Path(str(self.path) + suffix))
        db = sqlite3.connect(self.path, isolation_level=None)
        db.execute("PRAGMA synchronous=FULL")
        db.execute("PRAGMA max_page_count=4096")
        return db

    def get(self, key, default=None):
        with closing(self.connect()) as db:
            row = db.execute("SELECT value FROM entries WHERE key=?", (key,)).fetchone()
            return json.loads(row[0]) if row else default

    def put(self, key, value):
        with closing(self.connect()) as db:
            if value is None:
                db.execute("DELETE FROM entries WHERE key=?", (key,))
            else:
                db.execute("INSERT OR REPLACE INTO entries VALUES (?,?)", (key, json.dumps(value)))

    def acknowledge(self, token):
        with closing(self.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            added = db.execute("INSERT OR IGNORE INTO entries VALUES (?, 'true')", ("ack:" + token,))
            db.execute("DELETE FROM entries WHERE key=?", ("delivery:" + token,))
            return added.rowcount == 1

    def redeliver(self, old_token, intent, delivery):
        """Replace proven non-launch custody and its delivery in one durable transaction."""
        with closing(self.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("INSERT INTO entries VALUES (?,?)", ("intent:" + intent["token"], json.dumps(intent)))
            db.execute("INSERT INTO entries VALUES (?,?)", ("delivery:" + intent["token"], json.dumps(delivery)))
            db.execute("DELETE FROM entries WHERE key=?", ("intent:" + old_token,))

    def pending(self):
        with closing(self.connect()) as db:
            return [(k, json.loads(v)) for k, v in db.execute(
                "SELECT key,value FROM entries WHERE key LIKE 'intent:%'")]
