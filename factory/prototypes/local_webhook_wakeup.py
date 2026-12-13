#!/usr/bin/env python3
"""Local-only loopback webhook wakeup prototype (stdlib only)."""

from __future__ import annotations

import argparse
import hashlib
import hmac
import ipaddress
import json
import os
import re
import secrets
import sqlite3
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any

DEFAULT_FIXTURE = Path(__file__).resolve().parent / "fixtures" / "local_prs.json"
DEFAULT_TIMEOUT_SECONDS = 30.0
DEFAULT_MAX_REQUESTS = 16
DEFAULT_MAX_BODY_BYTES = 65536
REQUEST_SOCKET_TIMEOUT = 5.0
EXIT_TIMEOUT = 124
EXIT_REQUEST_LIMIT = 125
DELIVERY_ID_RE = re.compile(r"^[A-Za-z0-9._-]{1,128}$")


@dataclass(frozen=True)
class TrustedPr:
    pr_number: int
    owner: str
    branch: str
    head_sha: str
    evidence: dict[str, Any]


@dataclass(frozen=True)
class TrustedFixture:
    repo: str
    maintainers: dict[str, str]  # lower -> canonical login
    prs: dict[int, TrustedPr]

    def canonical_maintainer(self, login: str) -> str | None:
        if not isinstance(login, str):
            return None
        return self.maintainers.get(login.strip().lower())


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def load_fixture(path: Path) -> TrustedFixture:
    raw = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError("Fixture root must be a JSON object")

    repo = raw.get("repo")
    maintainers_raw = raw.get("maintainers")
    prs_raw = raw.get("prs")
    if not isinstance(repo, str) or "/" not in repo:
        raise ValueError("Fixture must define repo as 'owner/name'")
    if not isinstance(maintainers_raw, list) or len(maintainers_raw) < 2:
        raise ValueError("Fixture must define at least two maintainers")
    if not isinstance(prs_raw, dict) or not prs_raw:
        raise ValueError("Fixture must define at least one PR")

    maintainers: dict[str, str] = {}
    for entry in maintainers_raw:
        if not isinstance(entry, str) or not entry.strip():
            raise ValueError("Fixture maintainer entries must be non-empty strings")
        canonical = entry.strip()
        maintainers[canonical.lower()] = canonical

    prs: dict[int, TrustedPr] = {}
    for key, entry in prs_raw.items():
        if not isinstance(entry, dict):
            raise ValueError(f"Fixture PR {key!r} must be an object")
        pr_number = int(key)
        if pr_number <= 0:
            raise ValueError(f"Fixture PR number must be positive: {key!r}")
        owner = maintainers.get(str(entry.get("owner", "")).strip().lower())
        if owner is None:
            raise ValueError(f"Fixture PR {pr_number} owner must be in maintainers")
        branch = str(entry.get("branch", "")).strip()
        head_sha = str(entry.get("head_sha", "")).strip()
        evidence = entry.get("evidence")
        if not branch or not head_sha or not isinstance(evidence, dict):
            raise ValueError(f"Fixture PR {pr_number} requires branch, head_sha, and evidence")
        prs[pr_number] = TrustedPr(
            pr_number=pr_number,
            owner=owner,
            branch=branch,
            head_sha=head_sha,
            evidence=evidence,
        )

    return TrustedFixture(repo=repo, maintainers=maintainers, prs=prs)


def is_positive_int(value: Any) -> bool:
    return type(value) is int and value > 0


def sign_payload(secret: bytes, raw_body: bytes) -> str:
    digest = hmac.new(secret, raw_body, hashlib.sha256).hexdigest()
    return f"sha256={digest}"


def verify_signature(secret: bytes, raw_body: bytes, header_value: str | None) -> bool:
    if not header_value or not header_value.startswith("sha256="):
        return False
    expected = sign_payload(secret, raw_body)
    return hmac.compare_digest(expected, header_value.strip())


def make_work_id(repo: str, pr_number: int, comment_id: int) -> str:
    return f"{repo}#{pr_number}:comment:{comment_id}"


def open_store(state_dir: Path) -> sqlite3.Connection:
    state_dir.mkdir(parents=True, exist_ok=True)
    db_path = state_dir / "wakeup.sqlite3"
    conn = sqlite3.connect(str(db_path), timeout=10.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=FULL")
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS work_items (
            work_id TEXT PRIMARY KEY,
            delivery_id TEXT NOT NULL,
            repo TEXT NOT NULL,
            event TEXT NOT NULL,
            action TEXT NOT NULL,
            pr_number INTEGER NOT NULL,
            comment_id INTEGER NOT NULL,
            operator TEXT NOT NULL,
            commenter TEXT NOT NULL,
            status TEXT NOT NULL CHECK (status IN ('pending', 'responded')),
            received_at TEXT NOT NULL,
            responded_at TEXT,
            UNIQUE (repo, pr_number, comment_id)
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS responses (
            work_id TEXT PRIMARY KEY,
            repo TEXT NOT NULL,
            pr_number INTEGER NOT NULL,
            comment_id INTEGER NOT NULL,
            operator TEXT NOT NULL,
            commenter TEXT NOT NULL,
            response_text TEXT NOT NULL,
            evidence_json TEXT NOT NULL,
            recorded_at TEXT NOT NULL,
            UNIQUE (repo, pr_number, comment_id),
            FOREIGN KEY (work_id) REFERENCES work_items(work_id)
        )
        """
    )
    conn.commit()
    return conn


def row_to_envelope(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "work_id": row["work_id"],
        "delivery_id": row["delivery_id"],
        "repo": row["repo"],
        "event": row["event"],
        "action": row["action"],
        "pr_number": row["pr_number"],
        "comment_id": row["comment_id"],
        "operator": row["operator"],
        "commenter": row["commenter"],
        "status": row["status"],
    }


def next_pending_envelope(conn: sqlite3.Connection, operator: str) -> dict[str, Any] | None:
    row = conn.execute(
        """
        SELECT work_id, delivery_id, repo, event, action, pr_number,
               comment_id, operator, commenter, status
        FROM work_items
        WHERE operator = ? AND status = 'pending'
        ORDER BY received_at ASC, work_id ASC
        LIMIT 1
        """,
        (operator,),
    ).fetchone()
    return row_to_envelope(row) if row is not None else None


def persist_work_item(
    conn: sqlite3.Connection,
    envelope: dict[str, Any],
) -> tuple[str, dict[str, Any]]:
    now = utc_now_iso()
    conn.execute("BEGIN IMMEDIATE")
    try:
        existing = conn.execute(
            """
            SELECT work_id, delivery_id, repo, event, action, pr_number,
                   comment_id, operator, commenter, status
            FROM work_items
            WHERE work_id = ?
            """,
            (envelope["work_id"],),
        ).fetchone()
        if existing is not None:
            conn.commit()
            return ("duplicate", row_to_envelope(existing))

        conn.execute(
            """
            INSERT INTO work_items (
                work_id, delivery_id, repo, event, action, pr_number,
                comment_id, operator, commenter, status, received_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'pending', ?)
            """,
            (
                envelope["work_id"],
                envelope["delivery_id"],
                envelope["repo"],
                envelope["event"],
                envelope["action"],
                envelope["pr_number"],
                envelope["comment_id"],
                envelope["operator"],
                envelope["commenter"],
                now,
            ),
        )
        conn.commit()
        return ("accepted", envelope)
    except Exception:
        conn.rollback()
        raise


def validate_delivery(
    *,
    secret: bytes,
    fixture: TrustedFixture,
    operator: str,
    headers: Any,
    raw_body: bytes,
) -> tuple[int, dict[str, Any], dict[str, Any] | None]:
    if not verify_signature(secret, raw_body, headers.get("X-Hub-Signature-256")):
        return (401, {"status": "rejected", "reason": "invalid_signature"}, None)

    delivery_id = (headers.get("X-GitHub-Delivery") or "").strip()
    if not DELIVERY_ID_RE.match(delivery_id):
        return (400, {"status": "rejected", "reason": "invalid_delivery_id"}, None)

    event = (headers.get("X-GitHub-Event") or "").strip()
    if event != "issue_comment":
        return (202, {"status": "ignored", "reason": "irrelevant_event"}, None)

    try:
        payload = json.loads(raw_body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return (400, {"status": "rejected", "reason": "invalid_json"}, None)

    if not isinstance(payload, dict):
        return (400, {"status": "rejected", "reason": "invalid_payload"}, None)

    if payload.get("action") != "created":
        return (202, {"status": "ignored", "reason": "irrelevant_action"}, None)

    repo_obj = payload.get("repository")
    repo_name = repo_obj.get("full_name") if isinstance(repo_obj, dict) else None
    if not isinstance(repo_name, str) or repo_name != fixture.repo:
        return (403, {"status": "rejected", "reason": "untrusted_repo"}, None)

    issue_obj = payload.get("issue")
    if not isinstance(issue_obj, dict) or not isinstance(issue_obj.get("pull_request"), dict):
        return (202, {"status": "ignored", "reason": "not_pull_request"}, None)

    pr_number = issue_obj.get("number")
    if not is_positive_int(pr_number) or pr_number not in fixture.prs:
        return (202, {"status": "ignored", "reason": "unknown_pr"}, None)

    comment_obj = payload.get("comment")
    comment_id = comment_obj.get("id") if isinstance(comment_obj, dict) else None
    if not is_positive_int(comment_id):
        return (400, {"status": "rejected", "reason": "invalid_comment_id"}, None)

    comment_user = comment_obj.get("user") if isinstance(comment_obj, dict) else None
    comment_login = comment_user.get("login") if isinstance(comment_user, dict) else None
    comment_author = (
        fixture.canonical_maintainer(comment_login) if isinstance(comment_login, str) else None
    )
    if comment_author is None:
        return (403, {"status": "rejected", "reason": "untrusted_comment_author"}, None)

    sender_obj = payload.get("sender")
    sender_login = sender_obj.get("login") if isinstance(sender_obj, dict) else None
    commenter = fixture.canonical_maintainer(sender_login) if isinstance(sender_login, str) else None
    if commenter is None:
        return (403, {"status": "rejected", "reason": "outsider"}, None)
    if comment_author != commenter:
        return (403, {"status": "rejected", "reason": "author_mismatch"}, None)

    trusted_pr = fixture.prs[pr_number]
    if commenter == trusted_pr.owner:
        return (202, {"status": "ignored", "reason": "self_comment"}, None)

    if trusted_pr.owner != operator:
        return (202, {"status": "ignored", "reason": "wrong_operator"}, None)

    envelope = {
        "work_id": make_work_id(fixture.repo, trusted_pr.pr_number, comment_id),
        "delivery_id": delivery_id,
        "repo": fixture.repo,
        "event": "issue_comment",
        "action": "created",
        "pr_number": trusted_pr.pr_number,
        "comment_id": comment_id,
        "operator": trusted_pr.owner,
        "commenter": commenter,
        "status": "pending",
    }
    return (200, {"status": "accepted", "work_id": envelope["work_id"]}, envelope)


class WakeupServer(HTTPServer):
    allow_reuse_address = False

    def __init__(
        self,
        *,
        secret: bytes,
        fixture: TrustedFixture,
        operator: str,
        conn: sqlite3.Connection,
        max_body_bytes: int,
    ) -> None:
        self.secret = secret
        self.fixture = fixture
        self.operator = operator
        self.conn = conn
        self.max_body_bytes = max_body_bytes
        self.wake_envelope: dict[str, Any] | None = None
        self.requests_seen = 0
        super().__init__(("127.0.0.1", 0), WakeupHandler)


class WakeupHandler(BaseHTTPRequestHandler):
    server: WakeupServer

    def log_message(self, format: str, *args: Any) -> None:
        return

    def setup(self) -> None:
        super().setup()
        self.connection.settimeout(REQUEST_SOCKET_TIMEOUT)

    def _send_json(self, code: int, body: dict[str, Any]) -> None:
        encoded = json.dumps(body).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(encoded)))
        self.end_headers()
        self.wfile.write(encoded)

    def do_GET(self) -> None:
        self.server.requests_seen += 1
        self._send_json(405, {"status": "rejected", "reason": "method_not_allowed"})

    def do_POST(self) -> None:
        self.server.requests_seen += 1
        if self.path != "/webhook":
            self._send_json(404, {"status": "rejected", "reason": "not_found"})
            return

        length_header = self.headers.get("Content-Length")
        if length_header is None:
            self._send_json(400, {"status": "rejected", "reason": "missing_content_length"})
            return
        try:
            content_length = int(length_header)
        except ValueError:
            self._send_json(400, {"status": "rejected", "reason": "invalid_content_length"})
            return
        if content_length < 0:
            self._send_json(400, {"status": "rejected", "reason": "invalid_content_length"})
            return
        if content_length > self.server.max_body_bytes:
            self._send_json(413, {"status": "rejected", "reason": "payload_too_large"})
            return

        raw_body = self.rfile.read(content_length)
        if len(raw_body) != content_length:
            self._send_json(400, {"status": "rejected", "reason": "truncated_body"})
            return

        code, response_body, envelope = validate_delivery(
            secret=self.server.secret,
            fixture=self.server.fixture,
            operator=self.server.operator,
            headers=self.headers,
            raw_body=raw_body,
        )
        if envelope is None:
            self._send_json(code, response_body)
            return

        outcome, stored = persist_work_item(self.server.conn, envelope)
        if outcome == "accepted":
            self.server.wake_envelope = stored
            self._send_json(200, {"status": "accepted", "work_id": stored["work_id"]})
            return

        if stored["status"] == "pending":
            self.server.wake_envelope = stored
            self._send_json(
                200,
                {"status": "duplicate_pending", "work_id": stored["work_id"]},
            )
            return

        self._send_json(
            200,
            {"status": "duplicate_responded", "work_id": stored["work_id"]},
        )


def write_atomic_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.parent / f".{path.name}.{os.getpid()}.tmp"
    tmp_path.write_text(text, encoding="utf-8")
    os.replace(tmp_path, path)


def prepare_secret(secret_file: Path, reuse_existing: bool) -> bytes:
    if reuse_existing and secret_file.exists():
        existing = secret_file.read_text(encoding="utf-8").strip()
        if existing:
            return existing.encode("utf-8")
    token = f"local-test-{secrets.token_hex(24)}"
    secret_file.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = secret_file.parent / f".{secret_file.name}.{os.getpid()}.tmp"
    if os.name == "posix":
        fd = os.open(str(tmp_path), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(token + "\n")
        os.chmod(tmp_path, 0o600)
    else:
        tmp_path.write_text(token + "\n", encoding="utf-8")
    os.replace(tmp_path, secret_file)
    return token.encode("utf-8")


def cmd_wait(args: argparse.Namespace) -> int:
    if args.timeout <= 0 or args.max_requests <= 0 or args.max_body_bytes <= 0:
        print("timeout, max-requests, and max-body-bytes must be positive", file=sys.stderr)
        return 2

    fixture = load_fixture(Path(args.fixture))
    operator = fixture.canonical_maintainer(args.operator)
    if operator is None:
        print(f"Unknown operator {args.operator!r} for fixture", file=sys.stderr)
        return 2

    state_dir = Path(args.state_dir)
    ready_file = Path(args.ready_file) if args.ready_file else state_dir / "listener-ready.json"
    secret_file = Path(args.secret_file) if args.secret_file else state_dir / "run-secret.txt"

    conn = open_store(state_dir)
    try:
        pending = next_pending_envelope(conn, operator)
        if pending is not None:
            print(json.dumps(pending), flush=True)
            return 0

        secret = prepare_secret(secret_file, reuse_existing=args.reuse_secret)
        server = WakeupServer(
            secret=secret,
            fixture=fixture,
            operator=operator,
            conn=conn,
            max_body_bytes=args.max_body_bytes,
        )
        port = server.server_address[1]
        ready_info = {
            "host": "127.0.0.1",
            "port": port,
            "url": f"http://127.0.0.1:{port}/webhook",
            "operator": operator,
            "pid": os.getpid(),
        }
        write_atomic_text(ready_file, json.dumps(ready_info, indent=2) + "\n")
        print(f"READY {json.dumps(ready_info)}", file=sys.stderr, flush=True)
        deadline = time.monotonic() + args.timeout

        try:
            while server.wake_envelope is None:
                if server.requests_seen >= args.max_requests:
                    print("Max request limit reached without accepted work.", file=sys.stderr)
                    return EXIT_REQUEST_LIMIT
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    print("Wait timed out without accepted work.", file=sys.stderr)
                    return EXIT_TIMEOUT
                server.timeout = remaining
                server.handle_request()
        finally:
            server.server_close()
            try:
                ready_file.unlink()
            except FileNotFoundError:
                pass

        print(json.dumps(server.wake_envelope), flush=True)
        return 0
    finally:
        conn.close()


class NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req: Any, fp: Any, code: int, msg: Any, headers: Any, newurl: str) -> None:
        raise ValueError(f"Refusing HTTP redirect ({code}) to {newurl!r}")


def assert_loopback_url(url: str) -> None:
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme != "http" or not parsed.hostname:
        raise ValueError(f"Refusing non-loopback target URL: {url!r}")
    try:
        addr = ipaddress.ip_address(parsed.hostname)
    except ValueError as exc:
        raise ValueError(f"Refusing non-numeric loopback target URL: {url!r}") from exc
    if not addr.is_loopback:
        raise ValueError(f"Refusing non-loopback target URL: {url!r}")


def cmd_send_fixture(args: argparse.Namespace) -> int:
    url = args.url
    secret_file = Path(args.secret_file) if args.secret_file else None
    if url is None:
        if not args.ready_file:
            print("Provide --ready-file or --url", file=sys.stderr)
            return 2
        ready_path = Path(args.ready_file).resolve()
        ready = json.loads(ready_path.read_text(encoding="utf-8"))
        url = ready["url"]
        if secret_file is None:
            secret_file = ready_path.parent / "run-secret.txt"

    try:
        assert_loopback_url(url)
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 2

    if secret_file is None or not secret_file.exists():
        print("Missing --secret-file for HMAC signing", file=sys.stderr)
        return 2
    secret = secret_file.read_text(encoding="utf-8").strip().encode("utf-8")

    issue: dict[str, Any] = {"number": args.pr, "title": f"Fixture PR #{args.pr}"}
    if not args.not_pr:
        issue["pull_request"] = {"url": f"https://example.invalid/pulls/{args.pr}"}

    comment: dict[str, Any] = {"id": args.comment_id, "body": args.body}
    comment_author = args.commenter if args.comment_author is None else args.comment_author
    if comment_author != "":
        comment["user"] = {"login": comment_author}

    payload = {
        "action": args.action,
        "repository": {"full_name": args.repo},
        "issue": issue,
        "comment": comment,
        "sender": {"login": args.commenter},
    }
    raw_body = json.dumps(payload).encode("utf-8")
    signature = "sha256=" + ("0" * 64) if args.bad_signature else sign_payload(secret, raw_body)
    delivery_id = args.delivery_id or f"local-{secrets.token_hex(8)}"

    request = urllib.request.Request(
        url,
        data=raw_body,
        method="POST",
        headers={
            "Content-Type": "application/json",
            "X-GitHub-Event": args.event,
            "X-GitHub-Delivery": delivery_id,
            "X-Hub-Signature-256": signature,
        },
    )
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirectHandler())
    try:
        with opener.open(request, timeout=10.0) as resp:
            status = resp.status
            body_text = resp.read().decode("utf-8")
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    except urllib.error.HTTPError as err:
        status = err.code
        body_text = err.read().decode("utf-8")

    result = {
        "http_status": status,
        "delivery_id": delivery_id,
        "response": json.loads(body_text) if body_text else {},
    }
    print(json.dumps(result), flush=True)
    return 0 if 200 <= status < 300 else 1


def record_fixture_response(
    *,
    conn: sqlite3.Connection,
    fixture: TrustedFixture,
    operator: str,
    work_id: str,
) -> dict[str, Any]:
    conn.execute("BEGIN IMMEDIATE")
    try:
        work = conn.execute(
            """
            SELECT work_id, delivery_id, repo, event, action, pr_number,
                   comment_id, operator, commenter, status
            FROM work_items
            WHERE work_id = ?
            """,
            (work_id,),
        ).fetchone()
        if work is None:
            conn.rollback()
            raise LookupError(f"Unknown work_id: {work_id}")
        if work["operator"] != operator:
            conn.rollback()
            raise PermissionError(
                f"Work item {work_id} belongs to {work['operator']}, not {operator}"
            )

        existing = conn.execute(
            """
            SELECT work_id, repo, pr_number, comment_id, operator, commenter,
                   response_text, evidence_json, recorded_at
            FROM responses
            WHERE work_id = ?
            """,
            (work_id,),
        ).fetchone()
        if existing is not None:
            conn.commit()
            return {
                "work_id": existing["work_id"],
                "repo": existing["repo"],
                "pr_number": existing["pr_number"],
                "comment_id": existing["comment_id"],
                "operator": existing["operator"],
                "commenter": existing["commenter"],
                "evidence_checked": json.loads(existing["evidence_json"]),
                "response_text": existing["response_text"],
                "recorded_at": existing["recorded_at"],
                "already_responded": True,
            }

        pr_number = work["pr_number"]
        trusted_pr = fixture.prs.get(pr_number)
        if trusted_pr is None or work["repo"] != fixture.repo or trusted_pr.owner != operator:
            conn.rollback()
            raise ValueError(f"Work item {work_id} does not match trusted fixture")

        evidence = trusted_pr.evidence
        checks_status = evidence.get("checks_status", "unknown")
        verified_fact = evidence.get("verified_fact", "")
        changed_files = evidence.get("changed_files", [])
        response_text = (
            f"@{work['commenter']} Verified local fixture evidence for "
            f"{fixture.repo}#{pr_number} ({trusted_pr.branch}@{trusted_pr.head_sha[:8]}) "
            f"in reply to comment {work['comment_id']}: "
            f"checks={checks_status}; files={len(changed_files)}; {verified_fact}"
        )
        now = utc_now_iso()
        evidence_json = json.dumps(evidence, sort_keys=True)

        conn.execute(
            """
            INSERT INTO responses (
                work_id, repo, pr_number, comment_id, operator, commenter,
                response_text, evidence_json, recorded_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                work_id,
                fixture.repo,
                pr_number,
                work["comment_id"],
                operator,
                work["commenter"],
                response_text,
                evidence_json,
                now,
            ),
        )
        conn.execute(
            "UPDATE work_items SET status = 'responded', responded_at = ? WHERE work_id = ?",
            (now, work_id),
        )
        conn.commit()
        return {
            "work_id": work_id,
            "repo": fixture.repo,
            "pr_number": pr_number,
            "comment_id": work["comment_id"],
            "operator": operator,
            "commenter": work["commenter"],
            "evidence_checked": evidence,
            "response_text": response_text,
            "recorded_at": now,
            "already_responded": False,
        }
    except Exception:
        if conn.in_transaction:
            conn.rollback()
        raise


def cmd_respond(args: argparse.Namespace) -> int:
    fixture = load_fixture(Path(args.fixture))
    operator = fixture.canonical_maintainer(args.operator)
    if operator is None:
        print(f"Unknown operator {args.operator!r} for fixture", file=sys.stderr)
        return 2

    conn = open_store(Path(args.state_dir))
    try:
        result = record_fixture_response(
            conn=conn,
            fixture=fixture,
            operator=operator,
            work_id=args.work_id,
        )
        print(json.dumps(result), flush=True)
        return 0
    except (LookupError, PermissionError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 1
    finally:
        conn.close()


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Local-only loopback webhook wakeup proof (stdlib only)."
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    wait_p = subparsers.add_parser(
        "wait",
        help="Wait for one verified loopback issue_comment.created delivery (or emit pending work).",
    )
    wait_p.add_argument("--operator", required=True, help="Local maintainer login to wake.")
    wait_p.add_argument("--state-dir", required=True, help="Directory for SQLite state and run files.")
    wait_p.add_argument("--fixture", default=str(DEFAULT_FIXTURE), help="Trusted local PR fixture JSON.")
    wait_p.add_argument("--ready-file", help="Path to write bound loopback listener metadata.")
    wait_p.add_argument("--secret-file", help="Path to write/read synthetic per-run HMAC secret.")
    wait_p.add_argument(
        "--reuse-secret",
        action="store_true",
        help="Reuse an existing non-empty secret file instead of rotating it.",
    )
    wait_p.add_argument(
        "--timeout",
        type=float,
        default=DEFAULT_TIMEOUT_SECONDS,
        help="Bounded wait lifetime in seconds.",
    )
    wait_p.add_argument(
        "--max-requests",
        type=int,
        default=DEFAULT_MAX_REQUESTS,
        help="Maximum HTTP requests accepted per wait invocation.",
    )
    wait_p.add_argument(
        "--max-body-bytes",
        type=int,
        default=DEFAULT_MAX_BODY_BYTES,
        help="Maximum HTTP request body size in bytes.",
    )
    wait_p.set_defaults(func=cmd_wait)

    send_p = subparsers.add_parser(
        "send-fixture",
        help="Send a signed synthetic issue_comment.created webhook to a local loopback listener.",
    )
    send_p.add_argument("--ready-file", help="Listener ready-file JSON emitted by wait.")
    send_p.add_argument("--url", help="Explicit loopback webhook URL (overrides --ready-file).")
    send_p.add_argument("--secret-file", help="Path to synthetic per-run HMAC secret file.")
    send_p.add_argument("--repo", default="K0V4C/Erwin", help="Repository full_name in payload.")
    send_p.add_argument("--pr", type=int, required=True, help="PR number in payload.")
    send_p.add_argument("--commenter", required=True, help="Sender login in payload.")
    send_p.add_argument(
        "--comment-author",
        default=None,
        help="Override comment.user.login (defaults to --commenter; '' omits comment.user).",
    )
    send_p.add_argument("--comment-id", type=int, required=True, help="Comment ID in payload.")
    send_p.add_argument(
        "--body",
        default="Synthetic peer review comment.",
        help="Untrusted comment body text (must never enter wake envelope).",
    )
    send_p.add_argument("--event", default="issue_comment", help="X-GitHub-Event header value.")
    send_p.add_argument("--action", default="created", help="Webhook payload action.")
    send_p.add_argument("--delivery-id", help="Explicit X-GitHub-Delivery header value.")
    send_p.add_argument(
        "--bad-signature",
        action="store_true",
        help="Send an invalid HMAC signature for negative testing.",
    )
    send_p.add_argument(
        "--not-pr",
        action="store_true",
        help="Omit issue.pull_request to simulate a plain issue comment.",
    )
    send_p.set_defaults(func=cmd_send_fixture)

    resp_p = subparsers.add_parser(
        "respond",
        help="Read trusted fixture evidence for a verified work ID and record one local response.",
    )
    resp_p.add_argument("--operator", required=True, help="Local maintainer login acting on the PR.")
    resp_p.add_argument("--work-id", required=True, help="Verified work_id from the wake envelope.")
    resp_p.add_argument("--state-dir", required=True, help="Directory containing wakeup.sqlite3.")
    resp_p.add_argument("--fixture", default=str(DEFAULT_FIXTURE), help="Trusted local PR fixture JSON.")
    resp_p.set_defaults(func=cmd_respond)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
