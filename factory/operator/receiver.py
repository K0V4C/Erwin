"""Credential-free webhook receiver, SQLite WAL wake queue, and authenticated pull client."""

from __future__ import annotations

import hashlib
import hmac
import ipaddress
import json
import re
import sqlite3
import ssl
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from contextlib import closing
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Iterable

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


class ReceiverClientError(RuntimeError):
    """Raised on invalid URL policy, redirect, auth failure, or transport error."""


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
    operator: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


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
    """SQLite WAL durable delivery + per-operator coalescing wake queue."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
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
                CREATE TABLE IF NOT EXISTS deliveries (
                    delivery_id TEXT PRIMARY KEY,
                    repo TEXT NOT NULL,
                    event TEXT NOT NULL,
                    action TEXT NOT NULL,
                    dedup_key TEXT NOT NULL,
                    received_at TEXT NOT NULL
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
                    revision INTEGER NOT NULL,
                    acked_revision INTEGER NOT NULL DEFAULT 0,
                    status TEXT NOT NULL CHECK (status IN ('pending', 'acked')),
                    PRIMARY KEY (operator, dedup_key),
                    UNIQUE (operator, wake_id)
                )
                """
            )
            conn.commit()

    def enqueue_delivery(
        self,
        envelope: WakeEnvelope,
        operators: Iterable[str],
    ) -> tuple[str, list[dict[str, Any]]]:
        """Persist delivery + wake rows inside BEGIN IMMEDIATE before HTTP 200."""
        op_list = [o.strip() for o in operators if o.strip()]
        if not op_list:
            raise ValueError("At least one operator is required to enqueue wakes.")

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

                conn.execute(
                    """
                    INSERT INTO deliveries (delivery_id, repo, event, action, dedup_key, received_at)
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (
                        envelope.delivery_id,
                        envelope.repo,
                        envelope.event,
                        envelope.action,
                        envelope.dedup_key,
                        envelope.received_at,
                    ),
                )

                enqueued: list[dict[str, Any]] = []
                for op in op_list:
                    op_wake_id = hashlib.sha256(
                        f"{op}:{envelope.dedup_key}".encode("utf-8")
                    ).hexdigest()[:24]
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
                                received_at, revision, acked_revision, status
                            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, 0, 'pending')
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
                            ),
                        )
                    else:
                        # Bump dirty revision whether pending (coalesce) or previously acked (re-wake).
                        revision = int(row["revision"]) + 1
                        conn.execute(
                            """
                            UPDATE wake_queue
                            SET delivery_id = ?, event = ?, action = ?, target_kind = ?,
                                target_number = ?, item_id = ?, head_sha = ?, sender_login = ?,
                                received_at = ?, revision = ?, status = 'pending'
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
                                revision,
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
                        }
                    )
                conn.commit()
                return ("accepted", enqueued)
            except Exception:
                conn.rollback()
                raise

    def next_wake(self, operator: str) -> dict[str, Any] | None:
        with closing(self._connect()) as conn:
            row = conn.execute(
                """
                SELECT operator, wake_id, delivery_id, repo, event, action,
                       target_kind, target_number, item_id, head_sha, sender_login,
                       dedup_key, received_at, revision
                FROM wake_queue
                WHERE operator = ? AND status = 'pending'
                ORDER BY received_at ASC, wake_id ASC
                LIMIT 1
                """,
                (operator,),
            ).fetchone()
            return dict(row) if row is not None else None

    def ack_wake(
        self,
        operator: str,
        wake_id: str,
        *,
        revision: int,
    ) -> tuple[int, dict[str, Any]]:
        """Ack a wake strictly scoped to operator; requires exact revision so newer events are never swallowed."""
        if type(revision) is not int or revision < 1:
            return (400, {"status": "rejected", "reason": "exact_revision_required"})
        with closing(self._connect()) as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                row = conn.execute(
                    "SELECT operator, revision, acked_revision, status FROM wake_queue WHERE wake_id = ?",
                    (wake_id,),
                ).fetchone()
                if row is None:
                    conn.commit()
                    return (404, {"status": "not_found", "wake_id": wake_id})
                if row["operator"] != operator:
                    conn.commit()
                    return (403, {"status": "forbidden", "wake_id": wake_id})

                current_rev = int(row["revision"])
                if revision != current_rev:
                    if revision < current_rev:
                        conn.execute(
                            "UPDATE wake_queue SET acked_revision = MAX(acked_revision, ?) WHERE operator = ? AND wake_id = ?",
                            (revision, operator, wake_id),
                        )
                        conn.commit()
                        return (
                            200,
                            {
                                "status": "stale_revision_preserved",
                                "wake_id": wake_id,
                                "acked_revision": revision,
                                "current_revision": current_rev,
                            },
                        )
                    conn.commit()
                    return (
                        409,
                        {
                            "status": "revision_mismatch",
                            "wake_id": wake_id,
                            "provided_revision": revision,
                            "current_revision": current_rev,
                        },
                    )

                conn.execute(
                    """
                    UPDATE wake_queue
                    SET acked_revision = ?, status = 'acked'
                    WHERE operator = ? AND wake_id = ?
                    """,
                    (current_rev, operator, wake_id),
                )
                conn.commit()
                return (200, {"status": "acked", "wake_id": wake_id, "revision": current_rev})
            except Exception:
                conn.rollback()
                raise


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
    """Credential-free concurrent webhook receiver and bounded-wait authenticated wake pull server."""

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
        max_body_bytes: int = DEFAULT_MAX_BODY_BYTES,
        socket_timeout: float = DEFAULT_SOCKET_TIMEOUT,
        max_requests: int | None = None,
        enabled: bool = False,
        allow_non_loopback: bool = False,
    ) -> None:
        if not _is_numeric_loopback(host) and not (enabled and allow_non_loopback):
            raise ValueError(
                f"Refusing non-loopback bind host {host!r} without explicit enabled=True and allow_non_loopback=True."
            )
        if not operator_tokens:
            raise ValueError("operator_tokens must map at least one maintainer to a bearer token.")

        self.store = store
        self.webhook_secret = webhook_secret
        self.expected_repo = expected_repo
        self.operator_tokens = dict(operator_tokens)
        self.max_body_bytes = max_body_bytes
        self.socket_timeout = socket_timeout
        self.max_requests = max_requests
        self.handled_requests = 0
        self._req_lock = threading.Lock()
        self._wake_cond = threading.Condition()
        self._stopping = False

        super().__init__((host, port), _ReceiverHandler)
        self.timeout = 0.5

    def record_request(self) -> int:
        with self._req_lock:
            self.handled_requests += 1
            return self.handled_requests

    def notify_wakes(self) -> None:
        with self._wake_cond:
            self._wake_cond.notify_all()

    def wait_for_wake(self, operator: str, wait_seconds: float) -> dict[str, Any] | None:
        wake = self.store.next_wake(operator)
        if wake is not None or wait_seconds <= 0:
            return wake
        deadline = time.monotonic() + min(wait_seconds, 30.0)
        with self._wake_cond:
            while not self._stopping:
                wake = self.store.next_wake(operator)
                if wake is not None:
                    return wake
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return None
                self._wake_cond.wait(timeout=remaining)
        return self.store.next_wake(operator)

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
        self.server.record_request()
        parsed = urllib.parse.urlparse(self.path)
        if parsed.path != "/wakes/next":
            self._send_json(404, {"status": "not_found"})
            return
        operator = _authenticate_bearer(
            self.headers.get("Authorization"),
            self.server.operator_tokens,
        )
        if operator is None:
            self._send_json(401, {"status": "unauthorized"})
            return
        qs = urllib.parse.parse_qs(parsed.query)
        wait_seconds = 0.0
        if "wait_seconds" in qs and qs["wait_seconds"]:
            try:
                wait_seconds = float(qs["wait_seconds"][0])
            except ValueError:
                self._send_json(400, {"status": "rejected", "reason": "invalid_wait_seconds"})
                return
            if wait_seconds < 0 or wait_seconds > 30.0:
                self._send_json(400, {"status": "rejected", "reason": "wait_seconds_out_of_range"})
                return
            self.request.settimeout(max(self.server.socket_timeout, wait_seconds + 5.0))
        wake = self.server.wait_for_wake(operator, wait_seconds)
        self._send_json(200, {"status": "ok", "wake": wake})

    def do_POST(self) -> None:  # noqa: N802
        self.server.record_request()
        parsed = urllib.parse.urlparse(self.path)

        if parsed.path == "/webhook":
            err_status, raw_body = self._read_exact_body()
            if err_status is not None:
                self._send_json(err_status, {"status": "rejected", "reason": f"http_{err_status}"})
                return
            hdrs = {k: v for k, v in self.headers.items()}
            status, payload, envelope = validate_webhook_delivery(
                hdrs,
                raw_body,
                secret=self.server.webhook_secret,
                expected_repo=self.server.expected_repo,
                max_body_bytes=self.server.max_body_bytes,
            )
            if status != 200 or envelope is None:
                self._send_json(status, payload)
                return
            outcome, enqueued = self.server.store.enqueue_delivery(
                envelope,
                self.server.operator_tokens.keys(),
            )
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
            return

        ack_match = re.fullmatch(r"/wakes/([A-Za-z0-9_-]{4,64})/ack", parsed.path)
        if ack_match:
            operator = _authenticate_bearer(
                self.headers.get("Authorization"),
                self.server.operator_tokens,
            )
            if operator is None:
                self._send_json(401, {"status": "unauthorized"})
                return
            err_status, raw_body = self._read_exact_body()
            if err_status is not None or not raw_body:
                self._send_json(400, {"status": "rejected", "reason": "exact_revision_required"})
                return
            try:
                body_obj = json.loads(raw_body.decode("utf-8"))
            except (UnicodeDecodeError, ValueError):
                self._send_json(400, {"status": "rejected", "reason": "invalid_json"})
                return
            rev = body_obj.get("revision") if isinstance(body_obj, dict) else None
            if type(rev) is not int or rev < 1:
                self._send_json(400, {"status": "rejected", "reason": "exact_revision_required"})
                return
            wake_id = ack_match.group(1)
            status, result = self.server.store.ack_wake(operator, wake_id, revision=rev)
            self._send_json(status, result)
            return

        self._send_json(404, {"status": "not_found"})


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
    """Owner-side authenticated pull client enforcing TLS/loopback and no-redirect."""

    def __init__(
        self,
        base_url: str,
        bearer_token: str,
        *,
        timeout_seconds: float = DEFAULT_SOCKET_TIMEOUT,
    ) -> None:
        self.base_url = validate_pull_base_url(base_url)
        if not bearer_token.strip():
            raise ValueError("bearer_token must be non-empty")
        self.bearer_token = bearer_token.strip()
        self.timeout_seconds = timeout_seconds
        self._ssl_context = ssl.create_default_context()
        self._opener = urllib.request.build_opener(
            _NoRedirectHandler(),
            urllib.request.HTTPSHandler(context=self._ssl_context),
        )

    def _request_json(
        self,
        method: str,
        path: str,
        body: dict[str, Any] | None = None,
        *,
        timeout_override: float | None = None,
    ) -> dict[str, Any]:
        url = f"{self.base_url}{path}"
        data = json.dumps(body).encode("utf-8") if body is not None else None
        headers = {
            "Authorization": f"Bearer {self.bearer_token}",
            "Accept": "application/json",
        }
        if data is not None:
            headers["Content-Type"] = "application/json"
            headers["Content-Length"] = str(len(data))
        elif method == "POST":
            headers["Content-Length"] = "0"

        req = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            with self._opener.open(req, timeout=timeout_override or self.timeout_seconds) as resp:
                raw = resp.read().decode("utf-8")
                return json.loads(raw) if raw else {}
        except urllib.error.HTTPError as exc:
            if 300 <= exc.code < 400:
                raise ReceiverClientError(f"HTTP redirects are forbidden (status {exc.code})") from exc
            raise ReceiverClientError(f"Receiver returned HTTP {exc.code}") from exc
        except urllib.error.URLError as exc:
            raise ReceiverClientError(f"Receiver connection failed: {exc.reason}") from exc

    def poll_next(self, *, wait_seconds: float = 0.0) -> dict[str, Any] | None:
        if wait_seconds < 0 or wait_seconds > 30.0:
            raise ValueError("wait_seconds must be within [0, 30]")
        path = f"/wakes/next?wait_seconds={wait_seconds:g}" if wait_seconds > 0 else "/wakes/next"
        timeout = max(self.timeout_seconds, wait_seconds + 5.0) if wait_seconds > 0 else self.timeout_seconds
        res = self._request_json("GET", path, timeout_override=timeout)
        wake = res.get("wake")
        return wake if isinstance(wake, dict) else None

    def ack(self, wake_id: str, *, revision: int) -> dict[str, Any]:
        if type(revision) is not int or revision < 1:
            raise ValueError("ack requires exact positive integer revision")
        return self._request_json("POST", f"/wakes/{wake_id}/ack", {"revision": revision})
