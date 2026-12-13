"""Cross-PC Git CAS shared state store and per-maintainer local SQLite WAL journal."""

from __future__ import annotations

import json
import os
import re
import sqlite3
import subprocess
from contextlib import closing
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Protocol

from factory.operator.config import atomic_write_json, utc_now
from factory.operator.github_client import WriteBlockedError

OID_RE = re.compile(r"^[0-9a-f]{40}(?:[0-9a-f]{24})?$")
CAPACITY_REF = "refs/heads/factory-operator/capacity"


class SharedStateConflictError(RuntimeError):
    """Raised when a Git compare-and-swap update fails due to concurrent modification."""


@dataclass(frozen=True)
class PeerExtension:
    granted_by: str
    granted_at: str
    minutes: int
    progress_evidence: str


@dataclass(frozen=True)
class CouncilEvidence:
    base_ref: str
    base_sha: str
    head_sha: str
    reviewer: str
    verdict: str  # "PASS" | "FAIL"
    open_required_question_ids: tuple[str, ...] = ()
    required_edits: tuple[str, ...] = ()
    human_gates: tuple[str, ...] = ()
    recorded_at: str = ""


@dataclass(frozen=True)
class StallInfo:
    blocked_since: str
    reason: str
    category: str  # "timebox_expired" | "intentional_hold" | "product_dependency" | "human_gate"
    next_action: str
    responsible_party: str


@dataclass(frozen=True)
class MergeIntent:
    operator: str
    head_sha: str
    base_sha: str
    recorded_at: str
    confirmed: bool = False
    merge_commit_sha: str | None = None


@dataclass(frozen=True)
class SharedPrRecord:
    pr_number: int
    writer_owner: str
    size_class: str  # "small" | "medium" | "large"
    admitted_at: str
    deadline_at: str
    claim_sha: str | None = None
    issue_number: int | None = None
    peer_extension: PeerExtension | None = None
    council_evidence: CouncilEvidence | None = None
    stall: StallInfo | None = None
    merge_intent: MergeIntent | None = None
    schema_version: int = 1

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> SharedPrRecord:
        pe = PeerExtension(**data["peer_extension"]) if data.get("peer_extension") else None
        ce_raw = data.get("council_evidence")
        ce = (
            CouncilEvidence(
                base_ref=ce_raw["base_ref"],
                base_sha=ce_raw["base_sha"],
                head_sha=ce_raw["head_sha"],
                reviewer=ce_raw["reviewer"],
                verdict=ce_raw["verdict"],
                open_required_question_ids=tuple(ce_raw.get("open_required_question_ids") or ()),
                required_edits=tuple(ce_raw.get("required_edits") or ()),
                human_gates=tuple(ce_raw.get("human_gates") or ()),
                recorded_at=str(ce_raw.get("recorded_at") or ""),
            )
            if ce_raw
            else None
        )
        st = StallInfo(**data["stall"]) if data.get("stall") else None
        mi = MergeIntent(**data["merge_intent"]) if data.get("merge_intent") else None
        return cls(
            pr_number=int(data["pr_number"]),
            writer_owner=str(data["writer_owner"]),
            size_class=str(data["size_class"]),
            admitted_at=str(data["admitted_at"]),
            deadline_at=str(data["deadline_at"]),
            claim_sha=data.get("claim_sha"),
            issue_number=data.get("issue_number"),
            peer_extension=pe,
            council_evidence=ce,
            stall=st,
            merge_intent=mi,
            schema_version=int(data.get("schema_version", 1)),
        )


@dataclass(frozen=True)
class IssueDeadlineRecord:
    issue_number: int
    job_id: str
    writer_owner: str
    size_class: str
    admitted_at: str
    deadline_at: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> IssueDeadlineRecord:
        return cls(
            issue_number=int(data["issue_number"]),
            job_id=str(data["job_id"]),
            writer_owner=str(data["writer_owner"]),
            size_class=str(data["size_class"]),
            admitted_at=str(data["admitted_at"]),
            deadline_at=str(data["deadline_at"]),
        )


@dataclass(frozen=True)
class SlotLease:
    lease_id: str
    operator: str
    work_class: str  # "peer_review" | "own_pr_fix" | "merge" | "new_issue"
    target_key: str
    acquired_at: str


@dataclass(frozen=True)
class CapacityRecord:
    leases: tuple[SlotLease, ...] = ()
    merge_holder: str | None = None
    merge_target: str | None = None
    updated_at: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "leases": [asdict(l) for l in self.leases],
            "merge_holder": self.merge_holder,
            "merge_target": self.merge_target,
            "updated_at": self.updated_at,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> CapacityRecord:
        leases = tuple(SlotLease(**entry) for entry in (data.get("leases") or []))
        return cls(
            leases=leases,
            merge_holder=data.get("merge_holder"),
            merge_target=data.get("merge_target"),
            updated_at=str(data.get("updated_at") or ""),
        )


class SharedStateStore(Protocol):
    def get_pr_record(self, pr_number: int) -> tuple[str | None, SharedPrRecord | None]: ...
    def put_pr_record(self, record: SharedPrRecord, expected_oid: str | None) -> str: ...
    def delete_pr_record(self, pr_number: int, expected_oid: str) -> None: ...
    def get_issue_deadline(self, issue_number: int) -> tuple[str | None, IssueDeadlineRecord | None]: ...
    def put_issue_deadline(self, record: IssueDeadlineRecord, expected_oid: str | None) -> str: ...
    def get_capacity_record(self) -> tuple[str | None, CapacityRecord]: ...
    def put_capacity_record(self, record: CapacityRecord, expected_oid: str | None) -> str: ...


def pr_state_ref(pr_number: int) -> str:
    if type(pr_number) is not int or pr_number < 1:
        raise ValueError(f"Invalid PR number: {pr_number!r}")
    return f"refs/heads/factory-operator/pr-{pr_number}"


def issue_deadline_ref(issue_number: int) -> str:
    if type(issue_number) is not int or issue_number < 1:
        raise ValueError(f"Invalid issue number: {issue_number!r}")
    return f"refs/heads/factory-operator/issue-{issue_number}-deadline"


class GitRefSharedStateStore:
    """Compare-and-swap Git ref store (refs/heads/factory-operator/*) via --force-with-lease."""

    def __init__(self, repo_root: Path, remote: str = "origin") -> None:
        self.repo_root = Path(repo_root).resolve()
        self.remote = remote

    def _git(self, *args: str, input_text: str | None = None, check: bool = True) -> subprocess.CompletedProcess[str]:
        env = {**os.environ, "GIT_TERMINAL_PROMPT": "0"}
        if "commit-tree" in args:
            for role in ("AUTHOR", "COMMITTER"):
                env[f"GIT_{role}_NAME"] = "Erwin Operator"
                env[f"GIT_{role}_EMAIL"] = "operator@localhost"
        res = subprocess.run(
            ["git", "-C", str(self.repo_root), *args],
            input=input_text,
            text=True,
            encoding="utf-8",
            capture_output=True,
            env=env,
            timeout=60,
            check=False,
        )
        if check and res.returncode != 0:
            raise RuntimeError(res.stderr.strip() or f"git {args[0]} failed ({res.returncode})")
        return res

    def _observe_ref(self, ref: str) -> str | None:
        res = self._git("ls-remote", "--refs", self.remote, ref)
        lines = [line for line in res.stdout.splitlines() if line.strip()]
        if not lines:
            return None
        parts = lines[0].split()
        if len(lines) != 1 or len(parts) != 2 or not OID_RE.fullmatch(parts[0]) or parts[1] != ref:
            raise RuntimeError(f"Malformed ls-remote output for {ref}")
        return parts[0]

    def _read_json_ref(self, ref: str) -> tuple[str | None, dict[str, Any] | None]:
        oid = self._observe_ref(ref)
        if oid is None:
            return (None, None)
        # Fetch the commit object directly without mutating any local branch or shared FETCH_HEAD.
        self._git("fetch", "--no-tags", "--no-write-fetch-head", self.remote, ref)
        raw = self._git("show", "-s", "--format=%B", oid).stdout.strip()
        try:
            return (oid, json.loads(raw))
        except ValueError as exc:
            raise RuntimeError(f"Corrupt JSON state on {ref} ({oid})") from exc

    def _write_json_ref(self, ref: str, payload: dict[str, Any], expected_oid: str | None) -> str:
        tree = self._git("mktree", input_text="").stdout.strip()
        commit_args = ["-c", "commit.gpgSign=false", "commit-tree", tree]
        if expected_oid:
            if not OID_RE.fullmatch(expected_oid):
                raise ValueError(f"Invalid expected_oid: {expected_oid!r}")
            has_obj = self._git("cat-file", "-e", f"{expected_oid}^{{commit}}", check=False)
            if has_obj.returncode != 0:
                self._git("fetch", "--no-tags", "--no-write-fetch-head", self.remote, ref)
            commit_args.extend(["-p", expected_oid])
        commit_args.extend(["-m", json.dumps(payload, sort_keys=True)])
        new_oid = self._git(*commit_args).stdout.strip()
        lease_expected = expected_oid or ""
        push = self._git(
            "push",
            "--no-mirror",
            "--no-follow-tags",
            "--recurse-submodules=no",
            f"--force-with-lease={ref}:{lease_expected}",
            self.remote,
            f"{new_oid}:{ref}",
            check=False,
        )
        if push.returncode != 0:
            raise SharedStateConflictError(
                f"CAS conflict updating {ref} (expected={lease_expected or '<empty>'}): {push.stderr.strip()}"
            )
        return new_oid

    def _delete_ref(self, ref: str, expected_oid: str) -> None:
        if not OID_RE.fullmatch(expected_oid):
            raise ValueError(f"Invalid expected_oid: {expected_oid!r}")
        push = self._git(
            "push",
            "--no-mirror",
            "--no-follow-tags",
            "--recurse-submodules=no",
            f"--force-with-lease={ref}:{expected_oid}",
            self.remote,
            f":{ref}",
            check=False,
        )
        if push.returncode != 0:
            raise SharedStateConflictError(f"CAS conflict deleting {ref}: {push.stderr.strip()}")

    def get_pr_record(self, pr_number: int) -> tuple[str | None, SharedPrRecord | None]:
        oid, data = self._read_json_ref(pr_state_ref(pr_number))
        return (oid, SharedPrRecord.from_dict(data) if data is not None else None)

    def put_pr_record(self, record: SharedPrRecord, expected_oid: str | None) -> str:
        return self._write_json_ref(pr_state_ref(record.pr_number), record.to_dict(), expected_oid)

    def delete_pr_record(self, pr_number: int, expected_oid: str) -> None:
        self._delete_ref(pr_state_ref(pr_number), expected_oid)

    def get_issue_deadline(self, issue_number: int) -> tuple[str | None, IssueDeadlineRecord | None]:
        oid, data = self._read_json_ref(issue_deadline_ref(issue_number))
        return (oid, IssueDeadlineRecord.from_dict(data) if data is not None else None)

    def put_issue_deadline(self, record: IssueDeadlineRecord, expected_oid: str | None) -> str:
        return self._write_json_ref(issue_deadline_ref(record.issue_number), record.to_dict(), expected_oid)

    def get_capacity_record(self) -> tuple[str | None, CapacityRecord]:
        oid, data = self._read_json_ref(CAPACITY_REF)
        return (oid, CapacityRecord.from_dict(data) if data is not None else CapacityRecord())

    def put_capacity_record(self, record: CapacityRecord, expected_oid: str | None) -> str:
        return self._write_json_ref(CAPACITY_REF, record.to_dict(), expected_oid)


def bind_pr_record_from_issue_deadline(
    store: SharedStateStore,
    *,
    pr_number: int,
    issue_number: int | None,
    writer_owner: str,
    default_size_class: str,
    now_iso: str,
    default_deadline_iso: str,
    claim_sha: str | None = None,
) -> tuple[str, SharedPrRecord]:
    """Bind a SharedPrRecord carrying forward any pre-PR issue admission deadline."""
    admitted_at = now_iso
    deadline_at = default_deadline_iso
    size_class = default_size_class
    if issue_number is not None:
        _, issue_dl = store.get_issue_deadline(issue_number)
        if issue_dl is not None:
            admitted_at = issue_dl.admitted_at
            deadline_at = issue_dl.deadline_at
            size_class = issue_dl.size_class

    record = SharedPrRecord(
        pr_number=pr_number,
        writer_owner=writer_owner,
        size_class=size_class,
        admitted_at=admitted_at,
        deadline_at=deadline_at,
        claim_sha=claim_sha,
        issue_number=issue_number,
    )
    oid = store.put_pr_record(record, None)
    return (oid, record)


class GitRemoteClaimsProvider:
    """Observe active refs/heads/factory-claims/issue-* leases (real issue_claim.py format) without writing FETCH_HEAD."""

    _CLAIM_REF_RE = re.compile(r"^refs/heads/factory-claims/issue-(\d+)$")

    def __init__(self, repo_root: Path, remote: str = "origin") -> None:
        self.repo_root = Path(repo_root).resolve()
        self.remote = remote

    def _git(self, *args: str) -> str:
        env = {**os.environ, "GIT_TERMINAL_PROMPT": "0"}
        res = subprocess.run(
            ["git", "-C", str(self.repo_root), *args],
            text=True,
            encoding="utf-8",
            capture_output=True,
            env=env,
            timeout=60,
            check=False,
        )
        if res.returncode != 0:
            raise RuntimeError(f"Remote claim lookup failed: {res.stderr.strip() or res.returncode}")
        return res.stdout

    def _read_local_worker_id(self) -> str | None:
        path = self.repo_root / "factory" / "jobs" / ".claims" / "worker-id"
        if not path.is_file():
            return None
        try:
            val = json.loads(path.read_text(encoding="utf-8"))
            return val if isinstance(val, str) and re.fullmatch(r"[a-f0-9]{32}", val) else None
        except (OSError, ValueError):
            return None

    def _has_local_wal_proof(self, job_id: str, expected_sha: str, expected_worker: str) -> bool:
        if not job_id or not expected_worker:
            return False
        import hashlib

        local_worker = self._read_local_worker_id()
        if local_worker is None or local_worker != expected_worker:
            return False
        key = hashlib.sha256(job_id.encode("utf-8")).hexdigest()
        wal_path = self.repo_root / "factory" / "jobs" / ".claims" / f"{key}.json"
        if not wal_path.is_file():
            return False
        try:
            wal = json.loads(wal_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return False
        return (
            isinstance(wal, dict)
            and wal.get("sha") == expected_sha
            and wal.get("owner") == expected_worker
            and wal.get("phase") == "acquired"
        )

    def __call__(self) -> dict[int, Any]:
        from factory.operator.gates import ClaimInfo

        out = self._git("ls-remote", "--refs", self.remote, "refs/heads/factory-claims/issue-*")
        claims: dict[int, Any] = {}
        for line in out.splitlines():
            if not line.strip():
                continue
            parts = line.split()
            if len(parts) != 2 or not OID_RE.fullmatch(parts[0]):
                raise RuntimeError(f"Malformed claim ref entry: {line!r}")
            oid, ref = parts
            match = self._CLAIM_REF_RE.fullmatch(ref)
            if not match:
                continue
            issue_num = int(match.group(1))
            self._git("fetch", "--no-tags", "--no-write-fetch-head", self.remote, ref)
            body = self._git("show", "-s", "--format=%B", oid).strip()
            try:
                payload = json.loads(body)
            except ValueError as exc:
                raise RuntimeError(f"Corrupt claim commit JSON on {ref} ({oid})") from exc
            if not isinstance(payload, dict):
                raise RuntimeError(f"Claim commit JSON must be an object on {ref}")
            worker_owner = str(payload.get("owner") or "").strip()
            job_id = str(payload.get("job") or "").strip()
            local_owned = self._has_local_wal_proof(job_id, oid, worker_owner)
            claims[issue_num] = ClaimInfo(
                issue_number=int(payload.get("issue") or issue_num),
                claim_sha=oid,
                repo=str(payload.get("repo") or "").strip(),
                job=job_id,
                worker_owner=worker_owner,
                head_branch=str(payload.get("head") or "").strip(),
                base_branch=str(payload.get("base") or "").strip(),
                owner_login=payload.get("owner_login") if isinstance(payload.get("owner_login"), str) else None,
                local_owned=local_owned,
                active=True,
            )
        return claims


class ReadOnlySharedStateStore:
    """Shadow/disabled wrapper delegating reads and blocking all Git CAS mutations."""

    def __init__(self, inner: SharedStateStore) -> None:
        self._inner = inner

    def get_pr_record(self, pr_number: int) -> tuple[str | None, SharedPrRecord | None]:
        return self._inner.get_pr_record(pr_number)

    def put_pr_record(self, record: SharedPrRecord, expected_oid: str | None) -> str:
        raise WriteBlockedError("SharedStateStore.put_pr_record is blocked in shadow/disabled mode.")

    def delete_pr_record(self, pr_number: int, expected_oid: str) -> None:
        raise WriteBlockedError("SharedStateStore.delete_pr_record is blocked in shadow/disabled mode.")

    def get_issue_deadline(self, issue_number: int) -> tuple[str | None, IssueDeadlineRecord | None]:
        return self._inner.get_issue_deadline(issue_number)

    def put_issue_deadline(self, record: IssueDeadlineRecord, expected_oid: str | None) -> str:
        raise WriteBlockedError("SharedStateStore.put_issue_deadline is blocked in shadow/disabled mode.")

    def get_capacity_record(self) -> tuple[str | None, CapacityRecord]:
        return self._inner.get_capacity_record()

    def put_capacity_record(self, record: CapacityRecord, expected_oid: str | None) -> str:
        raise WriteBlockedError("SharedStateStore.put_capacity_record is blocked in shadow/disabled mode.")


class LocalOperatorJournal:
    """Per-maintainer SQLite WAL crash-recovery journal and cooperative stop sentinel."""

    def __init__(self, state_dir: Path) -> None:
        self.state_dir = Path(state_dir).resolve()
        self.db_path = self.state_dir / "state.sqlite3"
        self.stop_sentinel_path = self.state_dir / "stop.sentinel"
        self.state_dir.mkdir(parents=True, exist_ok=True)
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=10.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=FULL")
        return conn

    def _init_db(self) -> None:
        with closing(self._connect()) as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS actions (
                    target_key TEXT NOT NULL,
                    action_type TEXT NOT NULL,
                    fingerprint TEXT NOT NULL,
                    status TEXT NOT NULL CHECK (status IN ('in_flight', 'done', 'escalated', 'failed')),
                    attempts INTEGER NOT NULL DEFAULT 0,
                    next_retry_at TEXT,
                    metadata_json TEXT NOT NULL DEFAULT '{}',
                    updated_at TEXT NOT NULL,
                    PRIMARY KEY (target_key, action_type, fingerprint)
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS write_ahead (
                    intent_id TEXT PRIMARY KEY,
                    pr_number INTEGER NOT NULL,
                    kind TEXT NOT NULL CHECK (kind IN ('push', 'reply', 'review', 'merge')),
                    pending_push_sha TEXT,
                    pushed_sha TEXT,
                    target_reply_ids_json TEXT NOT NULL DEFAULT '[]',
                    replied_ids_json TEXT NOT NULL DEFAULT '[]',
                    pending_review_sha TEXT,
                    pending_merge_sha TEXT,
                    status TEXT NOT NULL CHECK (status IN ('pending', 'reconciled', 'completed')),
                    updated_at TEXT NOT NULL
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS in_flight (
                    token_id TEXT PRIMARY KEY,
                    work_class TEXT NOT NULL,
                    target_key TEXT NOT NULL,
                    started_at TEXT NOT NULL
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS meta (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS handoffs (
                    handoff_id TEXT PRIMARY KEY,
                    lease_id TEXT NOT NULL,
                    work_class TEXT NOT NULL,
                    pr_number INTEGER NOT NULL,
                    base_ref TEXT NOT NULL,
                    base_sha TEXT NOT NULL,
                    head_sha TEXT NOT NULL,
                    fingerprint TEXT NOT NULL,
                    payload_json TEXT NOT NULL,
                    status TEXT NOT NULL CHECK (status IN ('leased', 'completing', 'completed', 'failed', 'expired')),
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                )
                """
            )
            conn.commit()

    def get_action(self, target_key: str, action_type: str, fingerprint: str) -> dict[str, Any] | None:
        with closing(self._connect()) as conn:
            row = conn.execute(
                """
                SELECT target_key, action_type, fingerprint, status, attempts, next_retry_at, metadata_json, updated_at
                FROM actions
                WHERE target_key = ? AND action_type = ? AND fingerprint = ?
                """,
                (target_key, action_type, fingerprint),
            ).fetchone()
            return dict(row) if row is not None else None

    def upsert_action(
        self,
        target_key: str,
        action_type: str,
        fingerprint: str,
        *,
        status: str,
        attempts: int = 1,
        next_retry_at: str | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> None:
        with closing(self._connect()) as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                conn.execute(
                    """
                    INSERT INTO actions (
                        target_key, action_type, fingerprint, status, attempts, next_retry_at, metadata_json, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(target_key, action_type, fingerprint) DO UPDATE SET
                        status = excluded.status,
                        attempts = excluded.attempts,
                        next_retry_at = excluded.next_retry_at,
                        metadata_json = excluded.metadata_json,
                        updated_at = excluded.updated_at
                    """,
                    (
                        target_key,
                        action_type,
                        fingerprint,
                        status,
                        attempts,
                        next_retry_at,
                        json.dumps(metadata or {}, sort_keys=True),
                        utc_now(),
                    ),
                )
                conn.commit()
            except Exception:
                conn.rollback()
                raise

    def record_write_ahead(
        self,
        intent_id: str,
        pr_number: int,
        kind: str,
        *,
        pending_push_sha: str | None = None,
        pushed_sha: str | None = None,
        target_reply_ids: list[str] | None = None,
        replied_ids: list[str] | None = None,
        pending_review_sha: str | None = None,
        pending_merge_sha: str | None = None,
        status: str = "pending",
    ) -> None:
        with closing(self._connect()) as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                conn.execute(
                    """
                    INSERT INTO write_ahead (
                        intent_id, pr_number, kind, pending_push_sha, pushed_sha,
                        target_reply_ids_json, replied_ids_json, pending_review_sha,
                        pending_merge_sha, status, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(intent_id) DO UPDATE SET
                        pushed_sha = excluded.pushed_sha,
                        replied_ids_json = excluded.replied_ids_json,
                        status = excluded.status,
                        updated_at = excluded.updated_at
                    """,
                    (
                        intent_id,
                        pr_number,
                        kind,
                        pending_push_sha,
                        pushed_sha,
                        json.dumps(target_reply_ids or []),
                        json.dumps(replied_ids or []),
                        pending_review_sha,
                        pending_merge_sha,
                        status,
                        utc_now(),
                    ),
                )
                conn.commit()
            except Exception:
                conn.rollback()
                raise

    def list_pending_write_ahead(self, pr_number: int | None = None) -> list[dict[str, Any]]:
        with closing(self._connect()) as conn:
            if pr_number is None:
                rows = conn.execute(
                    "SELECT * FROM write_ahead WHERE status = 'pending' ORDER BY updated_at ASC"
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM write_ahead WHERE status = 'pending' AND pr_number = ? ORDER BY updated_at ASC",
                    (pr_number,),
                ).fetchall()
            result = []
            for row in rows:
                d = dict(row)
                d["target_reply_ids"] = json.loads(d.pop("target_reply_ids_json"))
                d["replied_ids"] = json.loads(d.pop("replied_ids_json"))
                result.append(d)
            return result

    def acquire_in_flight(self, token_id: str, work_class: str, target_key: str) -> None:
        with closing(self._connect()) as conn:
            conn.execute(
                "INSERT OR REPLACE INTO in_flight (token_id, work_class, target_key, started_at) VALUES (?, ?, ?, ?)",
                (token_id, work_class, target_key, utc_now()),
            )
            conn.commit()

    def release_in_flight(self, token_id: str) -> None:
        with closing(self._connect()) as conn:
            conn.execute("DELETE FROM in_flight WHERE token_id = ?", (token_id,))
            conn.commit()

    def count_in_flight(self, work_class: str | None = None) -> int:
        with closing(self._connect()) as conn:
            if work_class is None:
                row = conn.execute("SELECT COUNT(*) AS n FROM in_flight").fetchone()
            else:
                row = conn.execute(
                    "SELECT COUNT(*) AS n FROM in_flight WHERE work_class = ?", (work_class,)
                ).fetchone()
            return int(row["n"]) if row else 0

    def get_meta(self, key: str) -> str | None:
        with closing(self._connect()) as conn:
            row = conn.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
            return str(row["value"]) if row else None

    def set_meta(self, key: str, value: str) -> None:
        with closing(self._connect()) as conn:
            conn.execute(
                "INSERT INTO meta (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (key, value),
            )
            conn.commit()

    def write_stop_sentinel(self, reason: str = "operator_stop") -> Path:
        atomic_write_json(self.stop_sentinel_path, {"stop": True, "reason": reason, "requested_at": utc_now()})
        return self.stop_sentinel_path

    def is_stop_requested(self) -> bool:
        return self.stop_sentinel_path.is_file()

    def clear_stop_sentinel(self) -> None:
        if self.stop_sentinel_path.is_file():
            self.stop_sentinel_path.unlink()

    def create_handoff(
        self,
        *,
        handoff_id: str,
        lease_id: str,
        work_class: str,
        pr_number: int,
        base_ref: str,
        base_sha: str,
        head_sha: str,
        fingerprint: str,
        payload: dict[str, Any],
    ) -> None:
        now = utc_now()
        with closing(self._connect()) as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                conn.execute(
                    """
                    INSERT INTO handoffs (
                        handoff_id, lease_id, work_class, pr_number, base_ref, base_sha,
                        head_sha, fingerprint, payload_json, status, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'leased', ?, ?)
                    """,
                    (
                        handoff_id,
                        lease_id,
                        work_class,
                        pr_number,
                        base_ref,
                        base_sha,
                        head_sha,
                        fingerprint,
                        json.dumps(payload, sort_keys=True),
                        now,
                        now,
                    ),
                )
                conn.commit()
            except Exception:
                conn.rollback()
                raise

    def get_handoff(self, handoff_id: str) -> dict[str, Any] | None:
        with closing(self._connect()) as conn:
            row = conn.execute("SELECT * FROM handoffs WHERE handoff_id = ?", (handoff_id,)).fetchone()
            if row is None:
                return None
            d = dict(row)
            d["payload"] = json.loads(d.pop("payload_json"))
            return d

    def claim_handoff_completion(self, handoff_id: str) -> dict[str, Any] | None:
        """Atomically fence handoff completion (leased -> completing) so double completion is impossible."""
        with closing(self._connect()) as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                row = conn.execute("SELECT * FROM handoffs WHERE handoff_id = ?", (handoff_id,)).fetchone()
                if row is None or row["status"] != "leased":
                    conn.commit()
                    return None
                conn.execute(
                    "UPDATE handoffs SET status = 'completing', updated_at = ? WHERE handoff_id = ? AND status = 'leased'",
                    (utc_now(), handoff_id),
                )
                conn.commit()
                d = dict(row)
                d["status"] = "completing"
                d["payload"] = json.loads(d.pop("payload_json"))
                return d
            except Exception:
                conn.rollback()
                raise

    def update_handoff_status(self, handoff_id: str, status: str) -> None:
        with closing(self._connect()) as conn:
            conn.execute(
                "UPDATE handoffs SET status = ?, updated_at = ? WHERE handoff_id = ?",
                (status, utc_now(), handoff_id),
            )
            conn.commit()
