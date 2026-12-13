"""Credential-free bounded loopback webhook receiver (non-mutating cursor feed) and pull client."""

from __future__ import annotations

import hashlib
import hmac
import ipaddress
import json
import math
import os
import re
import sqlite3
import ssl
import stat
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from collections import deque
from contextlib import closing
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable, Iterable

from factory.operator.config import DEFAULT_TRUSTED_OWNERS, normalize_owner

ALLOWLISTED_EVENTS = frozenset(
    {
        "issues",
        "pull_request",
        "issue_comment",
        "pull_request_review",
        "pull_request_review_comment",
        "check_run",
        "check_suite",
        "status",
    }
)
DELIVERY_ID_RE = re.compile(r"^[A-Za-z0-9._-]{1,128}$")
SIGNATURE_RE = re.compile(r"^sha256=[0-9a-f]{64}$")
SHA_RE = re.compile(r"^[0-9a-f]{7,64}$")
DEFAULT_MAX_BODY_BYTES = 65536
DEFAULT_SOCKET_TIMEOUT = 5.0
MIN_TOKEN_LENGTH = 16


class ReceiverClientError(RuntimeError):
    """Raised on invalid URL policy, redirect, auth failure, or transport error."""


class StorageQuotaExceededError(RuntimeError):
    """Raised when SQLite storage remains above max_db_bytes after pruning."""


@dataclass(frozen=True)
class WakeEnvelope:
    wake_id: str
    delivery_id: str
    repo: str
    event: str
    action: str
    target_kind: str  # "issue" | "pr" | "commit"
    target_number: int | None
    item_id: str | None
    head_sha: str | None
    sender_login: str | None
    dedup_key: str
    received_at: str
    revision: int = 1
    seq: int = 0
    operator: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _validate_private_regular_file(path: Path) -> Path:
    p = Path(path)
    if p.is_symlink():
        raise ValueError(f"Secret/token file must not be a symlink: {p}")
    try:
        st = os.lstat(p)
    except OSError as exc:
        raise ValueError(f"Cannot stat secret/token file {p}: {exc}") from exc
    if not stat.S_ISREG(st.st_mode):
        raise ValueError(f"Secret/token path must be a regular file: {p}")
    if os.name == "posix" and (st.st_mode & 0o077) != 0:
        raise ValueError(f"Secret/token file {p} must not be group/world-accessible (chmod 600 required)")
    return p


def read_private_secret_file(path: Path) -> bytes:
    """Read raw webhook secret or bearer token from a private regular file (never argv)."""
    p = _validate_private_regular_file(path)
    data = p.read_bytes().strip()
    if not data:
        raise ValueError(f"Secret/token file is empty: {p}")
    return data


def read_private_token_file(path: Path) -> str:
    token = read_private_secret_file(path).decode("utf-8").strip()
    if len(token) < MIN_TOKEN_LENGTH:
        raise ValueError(f"Bearer token must be at least {MIN_TOKEN_LENGTH} characters")
    return token


def validate_operator_tokens(
    raw_tokens: Any,
    trusted_owners: Iterable[str] = DEFAULT_TRUSTED_OWNERS,
) -> dict[str, str]:
    """Validate non-empty trusted-owner subset with strictly distinct >=16-char tokens."""
    if not isinstance(raw_tokens, dict) or not raw_tokens:
        raise ValueError("Tokens mapping must be a non-empty JSON object")
    owners = tuple(o.strip().lstrip("@") for o in trusted_owners if o.strip())
    validated: dict[str, str] = {}
    seen_tokens: set[str] = set()
    for raw_key, raw_val in raw_tokens.items():
        canonical = normalize_owner(raw_key if isinstance(raw_key, str) else None, owners)
        if canonical is None:
            raise ValueError(f"Unknown or untrusted operator key in tokens mapping: {raw_key!r}")
        if canonical in validated:
            raise ValueError(f"Duplicate operator key in tokens mapping: {canonical!r}")
        if not isinstance(raw_val, str) or len(raw_val.strip()) < MIN_TOKEN_LENGTH:
            raise ValueError(
                f"Bearer token for {canonical!r} must be a string of at least {MIN_TOKEN_LENGTH} characters"
            )
        tok = raw_val.strip()
        if tok in seen_tokens:
            raise ValueError("Operator bearer tokens must be strictly distinct across maintainers")
        seen_tokens.add(tok)
        validated[canonical] = tok
    return validated


def load_operator_tokens_file(
    path: Path,
    trusted_owners: Iterable[str] = DEFAULT_TRUSTED_OWNERS,
) -> dict[str, str]:
    p = _validate_private_regular_file(path)
    try:
        raw = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ValueError(f"Invalid tokens JSON file {p}: {exc}") from exc
    return validate_operator_tokens(raw, trusted_owners)


def sign_payload(secret: bytes, raw_body: bytes) -> str:
    return "sha256=" + hmac.new(secret, raw_body, hashlib.sha256).hexdigest()


def verify_signature(secret: bytes, raw_body: bytes, header_value: str | None) -> bool:
    if not secret or not isinstance(header_value, str):
        return False
    candidate = header_value.strip()
    if not SIGNATURE_RE.fullmatch(candidate):
        return False
    return hmac.compare_digest(sign_payload(secret, raw_body), candidate)


def _positive_int(value: Any) -> int | None:
    return value if type(value) is int and value > 0 else None


def _clean_id(value: Any) -> str | None:
    if type(value) is int and value > 0:
        return str(value)
    if isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9_+/=-]{1,128}", value.strip()):
        return value.strip()
    return None


def _clean_sha(value: Any) -> str | None:
    if isinstance(value, str):
        cleaned = value.strip().lower()
        if SHA_RE.fullmatch(cleaned):
            return cleaned
    return None


def _clean_login(value: Any) -> str | None:
    if isinstance(value, str):
        cleaned = value.strip()
        if re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9-]{0,38}(?:\[bot\])?", cleaned):
            return cleaned
    return None


def _extract_routing_metadata(
    event: str,
    payload: dict[str, Any],
    repo: str,
    delivery_id: str,
) -> WakeEnvelope:
    """Extract strictly typed routing IDs; never touch body, title, or diff_hunk."""
    action = str(payload.get("action") or event).strip()[:64]
    sender = payload.get("sender") if isinstance(payload.get("sender"), dict) else {}
    sender_login = _clean_login(sender.get("login"))

    target_kind = "commit"
    target_number: int | None = None
    item_id: str | None = None
    head_sha: str | None = None

    if event == "pull_request":
        pr = payload.get("pull_request") if isinstance(payload.get("pull_request"), dict) else {}
        target_kind = "pr"
        target_number = _positive_int(pr.get("number")) or _positive_int(payload.get("number"))
        item_id = _clean_id(pr.get("node_id") or pr.get("id"))
        head = pr.get("head") if isinstance(pr.get("head"), dict) else {}
        head_sha = _clean_sha(head.get("sha"))
    elif event in {"pull_request_review", "pull_request_review_comment"}:
        pr = payload.get("pull_request") if isinstance(payload.get("pull_request"), dict) else {}
        target_kind = "pr"
        target_number = _positive_int(pr.get("number"))
        head = pr.get("head") if isinstance(pr.get("head"), dict) else {}
        head_sha = _clean_sha(head.get("sha"))
        obj_key = "review" if event == "pull_request_review" else "comment"
        obj = payload.get(obj_key) if isinstance(payload.get(obj_key), dict) else {}
        item_id = _clean_id(obj.get("node_id") or obj.get("id"))
    elif event == "issue_comment":
        issue = payload.get("issue") if isinstance(payload.get("issue"), dict) else {}
        comment = payload.get("comment") if isinstance(payload.get("comment"), dict) else {}
        target_kind = "pr" if isinstance(issue.get("pull_request"), dict) else "issue"
        target_number = _positive_int(issue.get("number"))
        item_id = _clean_id(comment.get("node_id") or comment.get("id"))
    elif event == "issues":
        issue = payload.get("issue") if isinstance(payload.get("issue"), dict) else {}
        target_kind = "issue"
        target_number = _positive_int(issue.get("number"))
        item_id = _clean_id(issue.get("node_id") or issue.get("id"))
    elif event == "check_run":
        cr = payload.get("check_run") if isinstance(payload.get("check_run"), dict) else {}
        prs = cr.get("pull_requests") if isinstance(cr.get("pull_requests"), list) else []
        first_pr = prs[0] if prs and isinstance(prs[0], dict) else {}
        pr_num = _positive_int(first_pr.get("number"))
        target_kind = "pr" if pr_num else "commit"
        target_number = pr_num
        item_id = _clean_id(cr.get("id"))
        head_sha = _clean_sha(cr.get("head_sha"))
    elif event == "check_suite":
        cs = payload.get("check_suite") if isinstance(payload.get("check_suite"), dict) else {}
        prs = cs.get("pull_requests") if isinstance(cs.get("pull_requests"), list) else []
        first_pr = prs[0] if prs and isinstance(prs[0], dict) else {}
        pr_num = _positive_int(first_pr.get("number"))
        target_kind = "pr" if pr_num else "commit"
        target_number = pr_num
        item_id = _clean_id(cs.get("id"))
        head_sha = _clean_sha(cs.get("head_sha"))
    elif event == "status":
        target_kind = "commit"
        head_sha = _clean_sha(payload.get("sha"))
        item_id = _clean_id(payload.get("id"))

    target_token = str(target_number) if target_number is not None else (head_sha or "unknown")
    dedup_key = f"{repo}:{target_kind}:{target_token}"
    wake_id = hashlib.sha256(f"{repo}:{target_kind}:{target_token}".encode("utf-8")).hexdigest()[:24]
    return WakeEnvelope(
        wake_id=wake_id,
        delivery_id=delivery_id,
        repo=repo,
        event=event,
        action=action,
        target_kind=target_kind,
        target_number=target_number,
        item_id=item_id,
        head_sha=head_sha,
        sender_login=sender_login,
        dedup_key=dedup_key,
        received_at=utc_now_iso(),
        revision=1,
    )


def validate_webhook_delivery(
    headers: dict[str, str],
    raw_body: bytes,
    *,
    secret: bytes,
    expected_repo: str,
    max_body_bytes: int = DEFAULT_MAX_BODY_BYTES,
) -> tuple[int, dict[str, Any], WakeEnvelope | None]:
    """Fail-closed webhook validation before JSON parsing where required."""
    if len(raw_body) > max_body_bytes:
        return (413, {"status": "rejected", "reason": "payload_too_large"}, None)

    lowered = {k.lower(): v for k, v in headers.items()}
    if not verify_signature(secret, raw_body, lowered.get("x-hub-signature-256")):
        return (401, {"status": "rejected", "reason": "invalid_signature"}, None)

    delivery_id = (lowered.get("x-github-delivery") or "").strip()
    if not DELIVERY_ID_RE.fullmatch(delivery_id):
        return (400, {"status": "rejected", "reason": "invalid_delivery_id"}, None)

    event = (lowered.get("x-github-event") or "").strip()
    if event not in ALLOWLISTED_EVENTS:
        return (202, {"status": "ignored", "reason": "event_not_allowlisted", "event": event}, None)

    try:
        payload = json.loads(raw_body.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        return (400, {"status": "rejected", "reason": "invalid_json"}, None)

    if not isinstance(payload, dict):
        return (400, {"status": "rejected", "reason": "payload_must_be_object"}, None)

    repo_obj = payload.get("repository")
    repo_name = repo_obj.get("full_name") if isinstance(repo_obj, dict) else None
    if repo_name != expected_repo:
        return (403, {"status": "rejected", "reason": "untrusted_repository"}, None)

    envelope = _extract_routing_metadata(event, payload, expected_repo, delivery_id)
    return (200, {"status": "accepted"}, envelope)


class WebhookReceiverStore:
    """SQLite WAL durable delivery + per-operator monotonic non-mutating wake feed with quotas."""

    def __init__(
        self,
        db_path: Path,
        *,
        max_deliveries: int = 5000,
        max_wake_targets_per_operator: int = 256,
        delivery_ttl_seconds: int = 86400,
        max_db_bytes: int = 16_777_216,
        now_fn: Callable[[], float] | None = None,
    ) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.max_deliveries = max_deliveries
        self.max_wake_targets_per_operator = max_wake_targets_per_operator
        self.delivery_ttl_seconds = delivery_ttl_seconds
        self.max_db_bytes = max_db_bytes
        self._now_fn = now_fn or time.time
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=10.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=FULL")
        return conn

    def _db_total_bytes(self) -> int:
        total = 0
        for suffix in ("", "-wal", "-shm"):
            p = Path(str(self.db_path) + suffix)
            if p.is_file():
                total += p.stat().st_size
        return total

    def _projected_db_bytes(self, conn: sqlite3.Connection) -> int:
        """Account for uncommitted transaction page growth plus on-disk DB/WAL/SHM bytes."""
        page_count = int(conn.execute("PRAGMA page_count").fetchone()[0])
        page_size = int(conn.execute("PRAGMA page_size").fetchone()[0])
        logical_main = page_count * page_size
        main_size = self.db_path.stat().st_size if self.db_path.is_file() else 0
        wal_path = Path(f"{self.db_path}-wal")
        shm_path = Path(f"{self.db_path}-shm")
        wal_size = wal_path.stat().st_size if wal_path.is_file() else 0
        shm_size = shm_path.stat().st_size if shm_path.is_file() else 0
        return max(main_size, logical_main) + wal_size + shm_size

    def _reclaim_space(self, conn: sqlite3.Connection) -> None:
        """Truncate WAL and compact freed pages outside a transaction so pruning recovers quota."""
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        if self._projected_db_bytes(conn) > self.max_db_bytes:
            try:
                conn.execute("VACUUM")
            except sqlite3.OperationalError:
                pass
            conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")

    def _init_db(self) -> None:
        with closing(sqlite3.connect(str(self.db_path), timeout=10.0)) as conn:
            conn.row_factory = sqlite3.Row
            if int(conn.execute("PRAGMA page_count").fetchone()[0]) == 0:
                conn.execute("PRAGMA auto_vacuum=FULL")
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA synchronous=FULL")
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS deliveries (
                    delivery_id TEXT PRIMARY KEY,
                    repo TEXT NOT NULL,
                    event TEXT NOT NULL,
                    action TEXT NOT NULL,
                    dedup_key TEXT NOT NULL,
                    received_at TEXT NOT NULL,
                    received_epoch REAL NOT NULL
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS operator_meta (
                    operator TEXT PRIMARY KEY,
                    latest_seq INTEGER NOT NULL DEFAULT 0,
                    min_available_seq INTEGER NOT NULL DEFAULT 0
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS wake_queue (
                    operator TEXT NOT NULL,
                    dedup_key TEXT NOT NULL,
                    wake_id TEXT NOT NULL,
                    delivery_id TEXT NOT NULL,
                    repo TEXT NOT NULL,
                    event TEXT NOT NULL,
                    action TEXT NOT NULL,
                    target_kind TEXT NOT NULL,
                    target_number INTEGER,
                    item_id TEXT,
                    head_sha TEXT,
                    sender_login TEXT,
                    received_at TEXT NOT NULL,
                    received_epoch REAL NOT NULL,
                    revision INTEGER NOT NULL,
                    seq INTEGER NOT NULL,
                    PRIMARY KEY (operator, dedup_key),
                    UNIQUE (operator, wake_id)
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS store_meta (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                )
                """
            )
            gen_row = conn.execute("SELECT value FROM store_meta WHERE key = 'receiver_generation'").fetchone()
            if gen_row is None:
                self.generation_id = uuid.uuid4().hex
                conn.execute(
                    "INSERT INTO store_meta (key, value) VALUES ('receiver_generation', ?)",
                    (self.generation_id,),
                )
            else:
                self.generation_id = str(gen_row["value"])
            conn.commit()

    def _prune_locked(self, conn: sqlite3.Connection, now_epoch: float, operators: Iterable[str]) -> bool:
        cutoff = now_epoch - float(self.delivery_ttl_seconds)
        deleted = 0
        deleted += conn.execute("DELETE FROM deliveries WHERE received_epoch < ?", (cutoff,)).rowcount or 0
        deleted += (
            conn.execute(
                """
                DELETE FROM deliveries
                WHERE delivery_id NOT IN (
                    SELECT delivery_id FROM deliveries
                    ORDER BY received_epoch DESC, rowid DESC
                    LIMIT ?
                )
                """,
                (self.max_deliveries,),
            ).rowcount
            or 0
        )

        for op in operators:
            cur_ttl = conn.execute(
                "DELETE FROM wake_queue WHERE operator = ? AND received_epoch < ?",
                (op, cutoff),
            )
            cur_cap = conn.execute(
                """
                DELETE FROM wake_queue
                WHERE operator = ? AND dedup_key NOT IN (
                    SELECT dedup_key FROM wake_queue
                    WHERE operator = ?
                    ORDER BY seq DESC
                    LIMIT ?
                )
                """,
                (op, op, self.max_wake_targets_per_operator),
            )
            op_deleted = (cur_ttl.rowcount or 0) + (cur_cap.rowcount or 0)
            deleted += op_deleted
            if op_deleted > 0:
                meta = conn.execute(
                    "SELECT latest_seq, min_available_seq FROM operator_meta WHERE operator = ?",
                    (op,),
                ).fetchone()
                latest_seq = int(meta["latest_seq"]) if meta else 0
                prev_min = int(meta["min_available_seq"]) if meta else 0
                min_row = conn.execute(
                    "SELECT MIN(seq) AS m FROM wake_queue WHERE operator = ?",
                    (op,),
                ).fetchone()
                new_min = int(min_row["m"]) if (min_row and min_row["m"] is not None) else (latest_seq + 1)
                conn.execute(
                    "UPDATE operator_meta SET min_available_seq = ? WHERE operator = ?",
                    (max(prev_min, new_min), op),
                )
        return deleted > 0

    def enqueue_delivery(
        self,
        envelope: WakeEnvelope,
        operators: Iterable[str],
    ) -> tuple[str, list[dict[str, Any]]]:
        """Persist delivery + monotonic wake rows inside BEGIN IMMEDIATE before HTTP 200."""
        op_list = [o.strip() for o in operators if o.strip()]
        if not op_list:
            raise ValueError("At least one operator is required to enqueue wakes.")

        now_epoch = float(self._now_fn())
        with closing(self._connect()) as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                existing = conn.execute(
                    "SELECT delivery_id FROM deliveries WHERE delivery_id = ?",
                    (envelope.delivery_id,),
                ).fetchone()
                if existing is not None:
                    conn.commit()
                    return ("duplicate", [])

                pruned = self._prune_locked(conn, now_epoch, op_list)
                if pruned or self._projected_db_bytes(conn) > self.max_db_bytes:
                    # Commit pruning before reclaiming so expired/capped rows are durably freed on disk.
                    conn.commit()
                    self._reclaim_space(conn)
                    conn.execute("BEGIN IMMEDIATE")
                    existing = conn.execute(
                        "SELECT delivery_id FROM deliveries WHERE delivery_id = ?",
                        (envelope.delivery_id,),
                    ).fetchone()
                    if existing is not None:
                        conn.commit()
                        return ("duplicate", [])

                if self._projected_db_bytes(conn) > self.max_db_bytes:
                    conn.rollback()
                    raise StorageQuotaExceededError(
                        f"Receiver DB exceeds max_db_bytes ({self.max_db_bytes}) after pruning"
                    )

                conn.execute(
                    """
                    INSERT INTO deliveries (
                        delivery_id, repo, event, action, dedup_key, received_at, received_epoch
                    ) VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        envelope.delivery_id,
                        envelope.repo,
                        envelope.event,
                        envelope.action,
                        envelope.dedup_key,
                        envelope.received_at,
                        now_epoch,
                    ),
                )

                enqueued: list[dict[str, Any]] = []
                for op in op_list:
                    meta = conn.execute(
                        "SELECT latest_seq, min_available_seq FROM operator_meta WHERE operator = ?",
                        (op,),
                    ).fetchone()
                    next_seq = (int(meta["latest_seq"]) + 1) if meta else 1
                    min_avail = int(meta["min_available_seq"]) if (meta and int(meta["min_available_seq"]) > 0) else 1
                    conn.execute(
                        """
                        INSERT INTO operator_meta (operator, latest_seq, min_available_seq)
                        VALUES (?, ?, ?)
                        ON CONFLICT(operator) DO UPDATE SET
                            latest_seq = excluded.latest_seq,
                            min_available_seq = CASE
                                WHEN operator_meta.min_available_seq = 0 THEN 1
                                ELSE operator_meta.min_available_seq
                            END
                        """,
                        (op, next_seq, min_avail),
                    )

                    op_wake_id = hashlib.sha256(f"{op}:{envelope.dedup_key}".encode("utf-8")).hexdigest()[:24]
                    row = conn.execute(
                        "SELECT revision FROM wake_queue WHERE operator = ? AND dedup_key = ?",
                        (op, envelope.dedup_key),
                    ).fetchone()
                    if row is None:
                        revision = 1
                        conn.execute(
                            """
                            INSERT INTO wake_queue (
                                operator, dedup_key, wake_id, delivery_id, repo, event, action,
                                target_kind, target_number, item_id, head_sha, sender_login,
                                received_at, received_epoch, revision, seq
                            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?)
                            """,
                            (
                                op,
                                envelope.dedup_key,
                                op_wake_id,
                                envelope.delivery_id,
                                envelope.repo,
                                envelope.event,
                                envelope.action,
                                envelope.target_kind,
                                envelope.target_number,
                                envelope.item_id,
                                envelope.head_sha,
                                envelope.sender_login,
                                envelope.received_at,
                                now_epoch,
                                next_seq,
                            ),
                        )
                    else:
                        revision = int(row["revision"]) + 1
                        conn.execute(
                            """
                            UPDATE wake_queue
                            SET delivery_id = ?, event = ?, action = ?, target_kind = ?,
                                target_number = ?, item_id = ?, head_sha = ?, sender_login = ?,
                                received_at = ?, received_epoch = ?, revision = ?, seq = ?
                            WHERE operator = ? AND dedup_key = ?
                            """,
                            (
                                envelope.delivery_id,
                                envelope.event,
                                envelope.action,
                                envelope.target_kind,
                                envelope.target_number,
                                envelope.item_id,
                                envelope.head_sha,
                                envelope.sender_login,
                                envelope.received_at,
                                now_epoch,
                                revision,
                                next_seq,
                                op,
                                envelope.dedup_key,
                            ),
                        )
                    enqueued.append(
                        {
                            "operator": op,
                            "wake_id": op_wake_id,
                            "dedup_key": envelope.dedup_key,
                            "revision": revision,
                            "seq": next_seq,
                        }
                    )

                self._prune_locked(conn, now_epoch, op_list)
                # Post-insert DB quota check BEFORE commit: account for uncommitted transaction page growth.
                if self._projected_db_bytes(conn) > self.max_db_bytes:
                    conn.rollback()
                    raise StorageQuotaExceededError(
                        f"Receiver DB exceeds max_db_bytes ({self.max_db_bytes}) after enqueue"
                    )
                conn.commit()
                return ("accepted", enqueued)
            except Exception:
                conn.rollback()
                raise

    def read_next_wake(self, operator: str, *, after_seq: int = 0) -> dict[str, Any]:
        """Non-mutating cursor read returning oldest wake with seq > after_seq plus watermarks."""
        if type(after_seq) is not int or after_seq < 0:
            raise ValueError("after_seq must be a non-negative integer")
        with closing(self._connect()) as conn:
            meta = conn.execute(
                "SELECT latest_seq, min_available_seq FROM operator_meta WHERE operator = ?",
                (operator,),
            ).fetchone()
            latest_seq = int(meta["latest_seq"]) if meta else 0
            min_available_seq = int(meta["min_available_seq"]) if meta else 0

            cursor_gap = False
            if after_seq > 0:
                if after_seq > latest_seq or (min_available_seq > 0 and after_seq < min_available_seq - 1):
                    cursor_gap = True

            wake: dict[str, Any] | None = None
            if not cursor_gap:
                row = conn.execute(
                    """
                    SELECT operator, wake_id, delivery_id, repo, event, action,
                           target_kind, target_number, item_id, head_sha, sender_login,
                           dedup_key, received_at, revision, seq
                    FROM wake_queue
                    WHERE operator = ? AND seq > ?
                    ORDER BY seq ASC
                    LIMIT 1
                    """,
                    (operator, after_seq),
                ).fetchone()
                if row is not None:
                    wake = dict(row)

            return {
                "status": "ok",
                "receiver_generation": self.generation_id,
                "wake": wake,
                "min_available_seq": min_available_seq,
                "latest_seq": latest_seq,
                "cursor_gap": cursor_gap,
            }

    def snapshot_feed(self) -> list[dict[str, Any]]:
        """Read-only snapshot of logical wake_queue rows (for immutability proofs)."""
        with closing(self._connect()) as conn:
            rows = conn.execute("SELECT * FROM wake_queue ORDER BY operator ASC, seq ASC").fetchall()
            return [dict(r) for r in rows]


def _is_numeric_loopback(host: str) -> bool:
    try:
        addr = ipaddress.ip_address(host.strip("[]"))
    except ValueError:
        return False
    return addr in (ipaddress.IPv4Address("127.0.0.1"), ipaddress.IPv6Address("::1"))


def _authenticate_bearer(
    auth_header: str | None,
    operator_tokens: dict[str, str],
) -> str | None:
    if not isinstance(auth_header, str) or not auth_header.startswith("Bearer "):
        return None
    candidate = auth_header[len("Bearer ") :].strip()
    if not candidate:
        return None
    matched: str | None = None
    for operator, expected in operator_tokens.items():
        if expected and hmac.compare_digest(candidate, expected):
            matched = operator
    return matched


class ReceiverHTTPServer(ThreadingHTTPServer):
    """Bounded-concurrency, credential-free loopback receiver with non-mutating cursor waits."""

    allow_reuse_address = True
    daemon_threads = True

    def __init__(
        self,
        *,
        host: str = "127.0.0.1",
        port: int = 0,
        store: WebhookReceiverStore,
        webhook_secret: bytes,
        expected_repo: str,
        operator_tokens: dict[str, str],
        trusted_owners: Iterable[str] = DEFAULT_TRUSTED_OWNERS,
        max_body_bytes: int = DEFAULT_MAX_BODY_BYTES,
        max_concurrent_connections: int = 8,
        socket_timeout: float = DEFAULT_SOCKET_TIMEOUT,
        max_requests: int | None = None,
        rejected_rate_limit: int = 20,
        rejected_window_seconds: float = 10.0,
    ) -> None:
        if not _is_numeric_loopback(host):
            raise ValueError(
                f"Slice 1 receiver is strictly loopback-only (127.0.0.1 / ::1); refusing bind host {host!r}."
            )
        if type(port) is not int or port < 0 or port > 65535:
            raise ValueError(f"port must be an integer in 0..65535, got {port!r}")
        if max_requests is not None and (type(max_requests) is not int or max_requests < 1):
            raise ValueError(f"max_requests must be a positive integer, got {max_requests!r}")
        self.operator_tokens = validate_operator_tokens(operator_tokens, trusted_owners)
        if not webhook_secret:
            raise ValueError("webhook_secret must be non-empty")

        self.store = store
        self.webhook_secret = webhook_secret
        self.expected_repo = expected_repo
        self.max_body_bytes = max_body_bytes
        self.max_concurrent_connections = max(2, int(max_concurrent_connections))
        self.socket_timeout = socket_timeout
        self.max_requests = max_requests
        self.handled_requests = 0
        self.rejected_requests = 0
        self._rejected_rate_limit = max(1, int(rejected_rate_limit))
        self._rejected_window_seconds = float(rejected_window_seconds)
        self._rejected_timestamps: deque[float] = deque()
        self._req_lock = threading.Lock()
        self._conn_sem = threading.BoundedSemaphore(self.max_concurrent_connections)
        # Reserve at least 1 slot for POST /webhook so waiting readers cannot starve deliveries.
        self._waiter_sem = threading.BoundedSemaphore(max(1, self.max_concurrent_connections - 1))
        self._wake_cond = threading.Condition()
        self._stopping = False

        super().__init__((host, port), _ReceiverHandler)
        self.timeout = 0.25

    def process_request(self, request, client_address) -> None:
        if not self._conn_sem.acquire(blocking=False):
            try:
                body = b'{"reason":"too_many_connections","status":"busy"}'
                resp = (
                    b"HTTP/1.1 503 Service Unavailable\r\n"
                    b"Content-Type: application/json; charset=utf-8\r\n"
                    + f"Content-Length: {len(body)}\r\nConnection: close\r\n\r\n".encode("ascii")
                    + body
                )
                request.sendall(resp)
            except OSError:
                pass
            finally:
                self.shutdown_request(request)
            return
        super().process_request(request, client_address)

    def process_request_thread(self, request, client_address) -> None:
        try:
            super().process_request_thread(request, client_address)
        finally:
            self._conn_sem.release()

    def record_success_request(self) -> int:
        with self._req_lock:
            self.handled_requests += 1
            return self.handled_requests

    def record_rejected_request(self) -> bool:
        """Track rejected traffic separately (never counts toward max_requests); returns True if rate-limited."""
        now = time.monotonic()
        with self._req_lock:
            self.rejected_requests += 1
            while self._rejected_timestamps and (now - self._rejected_timestamps[0]) > self._rejected_window_seconds:
                self._rejected_timestamps.popleft()
            if len(self._rejected_timestamps) >= self._rejected_rate_limit:
                return True
            self._rejected_timestamps.append(now)
            return False

    def notify_wakes(self) -> None:
        with self._wake_cond:
            self._wake_cond.notify_all()

    def wait_for_wake(self, operator: str, after_seq: int, wait_seconds: float) -> dict[str, Any]:
        res = self.store.read_next_wake(operator, after_seq=after_seq)
        if res["wake"] is not None or res["cursor_gap"] or wait_seconds <= 0:
            return res
        if not self._waiter_sem.acquire(blocking=False):
            return res
        try:
            deadline = time.monotonic() + min(wait_seconds, 30.0)
            with self._wake_cond:
                while not self._stopping:
                    res = self.store.read_next_wake(operator, after_seq=after_seq)
                    if res["wake"] is not None or res["cursor_gap"]:
                        return res
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        return res
                    self._wake_cond.wait(timeout=remaining)
            return self.store.read_next_wake(operator, after_seq=after_seq)
        finally:
            self._waiter_sem.release()

    def shutdown(self) -> None:
        with self._wake_cond:
            self._stopping = True
            self._wake_cond.notify_all()
        super().shutdown()

    def serve_bounded(self, *, duration_seconds: float | None = None) -> int:
        deadline = time.monotonic() + duration_seconds if duration_seconds is not None else None
        try:
            while True:
                with self._req_lock:
                    count = self.handled_requests
                if self.max_requests is not None and count >= self.max_requests:
                    return count
                if deadline is not None and time.monotonic() >= deadline:
                    return count
                self.handle_request()
        finally:
            with self._wake_cond:
                self._stopping = True
                self._wake_cond.notify_all()


class _ReceiverHandler(BaseHTTPRequestHandler):
    server: ReceiverHTTPServer

    def setup(self) -> None:
        super().setup()
        self.request.settimeout(self.server.socket_timeout)

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        return

    def _send_json(self, status: int, body: dict[str, Any]) -> None:
        encoded = json.dumps(body, sort_keys=True).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(encoded)))
        self.end_headers()
        self.wfile.write(encoded)

    def _reject(self, status: int, payload: dict[str, Any]) -> None:
        if self.server.record_rejected_request():
            self._send_json(429, {"status": "rejected", "reason": "rejected_traffic_rate_limited"})
            return
        self._send_json(status, payload)

    def _read_exact_body(self) -> tuple[int | None, bytes]:
        raw_len = self.headers.get("Content-Length")
        if raw_len is None:
            return (411, b"")
        try:
            length = int(raw_len.strip())
        except ValueError:
            return (400, b"")
        if length < 0:
            return (400, b"")
        if length > self.server.max_body_bytes:
            return (413, b"")
        if length == 0:
            return (None, b"")
        data = self.rfile.read(length)
        if len(data) != length:
            return (400, b"")
        return (None, data)

    def do_GET(self) -> None:  # noqa: N802
        parsed = urllib.parse.urlparse(self.path)
        if parsed.path != "/wakes/next":
            self._reject(404, {"status": "not_found"})
            return
        operator = _authenticate_bearer(
            self.headers.get("Authorization"),
            self.server.operator_tokens,
        )
        if operator is None:
            self._reject(401, {"status": "unauthorized"})
            return

        qs = urllib.parse.parse_qs(parsed.query)
        if "operator" in qs and qs["operator"]:
            req_op = qs["operator"][0].strip()
            if req_op.lower() != operator.lower():
                self._reject(403, {"status": "forbidden", "reason": "cross_owner_access_denied"})
                return

        after_seq = 0
        if "after_seq" in qs and qs["after_seq"]:
            try:
                after_seq = int(qs["after_seq"][0])
            except ValueError:
                self._reject(400, {"status": "rejected", "reason": "invalid_after_seq"})
                return
            if after_seq < 0:
                self._reject(400, {"status": "rejected", "reason": "invalid_after_seq"})
                return

        wait_seconds = 0.0
        if "wait_seconds" in qs and qs["wait_seconds"]:
            try:
                wait_seconds = float(qs["wait_seconds"][0])
            except ValueError:
                self._reject(400, {"status": "rejected", "reason": "invalid_wait_seconds"})
                return
            if not math.isfinite(wait_seconds) or wait_seconds < 0 or wait_seconds > 30.0:
                self._reject(400, {"status": "rejected", "reason": "wait_seconds_out_of_range"})
                return
            self.request.settimeout(max(self.server.socket_timeout, wait_seconds + 5.0))

        self.server.record_success_request()
        result = self.server.wait_for_wake(operator, after_seq, wait_seconds)
        self._send_json(200, result)

    def do_POST(self) -> None:  # noqa: N802
        parsed = urllib.parse.urlparse(self.path)
        if parsed.path != "/webhook":
            # Slice 1 intentionally has NO mutating /wakes/.../ack endpoint.
            self._reject(404, {"status": "not_found"})
            return

        err_status, raw_body = self._read_exact_body()
        if err_status is not None:
            self._reject(err_status, {"status": "rejected", "reason": f"http_{err_status}"})
            return

        hdrs = {k: v for k, v in self.headers.items()}
        status, payload, envelope = validate_webhook_delivery(
            hdrs,
            raw_body,
            secret=self.server.webhook_secret,
            expected_repo=self.server.expected_repo,
            max_body_bytes=self.server.max_body_bytes,
        )
        if status == 202:
            self.server.record_success_request()
            self._send_json(202, payload)
            return
        if status != 200 or envelope is None:
            self._reject(status, payload)
            return

        try:
            outcome, enqueued = self.server.store.enqueue_delivery(
                envelope,
                self.server.operator_tokens.keys(),
            )
        except StorageQuotaExceededError as exc:
            self._send_json(507, {"status": "quota_exceeded", "reason": str(exc)})
            return

        self.server.record_success_request()
        if outcome == "accepted":
            self.server.notify_wakes()
        self._send_json(
            200,
            {
                "status": outcome,
                "delivery_id": envelope.delivery_id,
                "enqueued": len(enqueued),
            },
        )


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise ReceiverClientError(f"HTTP redirects are forbidden (status {code})")


def validate_pull_base_url(base_url: str) -> str:
    parsed = urllib.parse.urlparse(base_url)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise ReceiverClientError(f"Invalid receiver URL: {base_url!r}")
    if parsed.scheme == "http" and not _is_numeric_loopback(parsed.hostname):
        raise ReceiverClientError(
            f"Plaintext http:// is allowed only for numeric loopback (127.0.0.1 / ::1), got {parsed.hostname!r}"
        )
    return base_url.rstrip("/")


class ReceiverPullClient:
    """Strictly read-only owner-side pull client (numeric loopback http or TLS https, no redirects, no ack)."""

    def __init__(
        self,
        base_url: str,
        bearer_token: str,
        *,
        timeout_seconds: float = DEFAULT_SOCKET_TIMEOUT,
    ) -> None:
        self.base_url = validate_pull_base_url(base_url)
        token = bearer_token.strip()
        if len(token) < MIN_TOKEN_LENGTH:
            raise ValueError(f"bearer_token must be at least {MIN_TOKEN_LENGTH} characters")
        self.bearer_token = token
        self.timeout_seconds = timeout_seconds
        parsed = urllib.parse.urlparse(self.base_url)
        handlers: list[Any] = [
            _NoRedirectHandler(),
            urllib.request.HTTPSHandler(context=ssl.create_default_context()),
        ]
        if parsed.hostname and _is_numeric_loopback(parsed.hostname):
            # Disable environment proxies on loopback so local traffic never leaks to a proxy.
            handlers.insert(0, urllib.request.ProxyHandler({}))
        self._opener = urllib.request.build_opener(*handlers)

    def poll_next(self, *, after_seq: int = 0, wait_seconds: float = 0.0) -> dict[str, Any]:
        if type(after_seq) is not int or after_seq < 0:
            raise ValueError("after_seq must be a non-negative integer")
        if not math.isfinite(wait_seconds) or wait_seconds < 0 or wait_seconds > 30.0:
            raise ValueError("wait_seconds must be finite and within [0, 30]")
        qs = f"after_seq={after_seq}"
        if wait_seconds > 0:
            qs += f"&wait_seconds={wait_seconds:g}"
        url = f"{self.base_url}/wakes/next?{qs}"
        headers = {
            "Authorization": f"Bearer {self.bearer_token}",
            "Accept": "application/json",
        }
        req = urllib.request.Request(url, headers=headers, method="GET")
        timeout = max(self.timeout_seconds, wait_seconds + 5.0) if wait_seconds > 0 else self.timeout_seconds
        try:
            with self._opener.open(req, timeout=timeout) as resp:
                raw = resp.read().decode("utf-8")
                data = json.loads(raw) if raw else {}
                if not isinstance(data, dict):
                    raise ReceiverClientError("Malformed receiver JSON response")
                return data
        except urllib.error.HTTPError as exc:
            if 300 <= exc.code < 400:
                raise ReceiverClientError(f"HTTP redirects are forbidden (status {exc.code})") from exc
            raise ReceiverClientError(f"Receiver returned HTTP {exc.code}") from exc
        except urllib.error.URLError as exc:
            raise ReceiverClientError(f"Receiver connection failed: {exc.reason}") from exc
