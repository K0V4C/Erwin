"""Read-only shadow observer, local WAL cursor/debounce store, and PR/issue classification."""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
import re
import sqlite3
import uuid
from contextlib import closing
from dataclasses import asdict, dataclass
from functools import wraps
from pathlib import Path
from typing import Any, Callable, Iterable

from factory.operator.comments import (
    material_status_fingerprint,
    reconcile_comment_targets,
    strip_non_authoritative_markdown,
)
from factory.operator.config import (
    DEFAULT_PARKING_LABELS,
    DEFAULT_TRUSTED_OWNERS,
    OperatorConfig,
    atomic_write_json,
    file_lock,
    normalize_owner,
    utc_now,
)
from factory.operator.github_client import (
    CanonicalReadError,
    CheckRecord,
    GitHubReadClient,
    IssueRecord,
    PrBudgetExceededError,
    PrBundle,
    SubprocessGitHubReadClient,
    TickBudgetExhaustedError,
    read_remote_claims,
)
from factory.operator.receiver import (
    SHA_RE,
    ReceiverClientError,
    ReceiverPullClient,
    StorageQuotaExceededError,
    harden_new_db_files,
    prepare_private_dir,
    validate_db_files,
)

CLAIM_MARKER_RE = re.compile(r"<!--\s*erwin-claim:([0-9a-f]{40}(?:[0-9a-f]{24})?)\s*-->")
CO_AUTHOR_RE = re.compile(r"(?im)^\s*Co-authored-by:\s*(.+)$")
OFFICIAL_COPILOT_COAUTHOR = "Copilot <223556219+Copilot@users.noreply.github.com>"
_CO_AUTHOR_ADDR_RE = re.compile(r"^[^<>]+?\s*<([^<>\s@]+@[^<>\s@]+)>$")
_GH_NOREPLY_RE = re.compile(r"^(?:\d+\+)?([a-z0-9][a-z0-9-]*)@users\.noreply\.github\.com$")

TERMINAL_CHECK_RUN_PASS = frozenset({"SUCCESS", "NEUTRAL", "SKIPPED"})
TERMINAL_STATUS_PASS = frozenset({"SUCCESS"})
VALID_COST_RISKS = frozenset({"none", "low", "spike-risk"})
REQUIRED_COST_DIMENSIONS = (
    "Runtime / Compute",
    "Azure / Cloud",
    "Third-Party APIs",
    "Database / Storage",
    "Egress / Bandwidth",
    "CI / Runners",
    "AI Factory Spend",
)
_COST_SECTION_HEADING_RE = re.compile(r"(?im)^ {0,3}##[ \t]+Cost Impact[ \t]*$")
_NEXT_H1_OR_H2_RE = re.compile(r"^ {0,3}#{1,2}(?:[ \t]+|$)")
_SETEXT_UNDERLINE_RE = re.compile(r"^ {0,3}(?:=+|-+)[ \t]*$")
_NON_PARAGRAPH_RE = re.compile(r"^ {0,3}(?:#{3,6}|[-*+]|\d{1,9}[.)])(?:[ \t]|$)")
_VALID_TARGET_KINDS = frozenset({"pr", "issue", "commit"})


def _parse_iso_utc(ts: str) -> dt.datetime:
    s = ts.strip()
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    parsed = dt.datetime.fromisoformat(s)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=dt.timezone.utc)
    return parsed.astimezone(dt.timezone.utc)


def _format_iso_utc(value: dt.datetime) -> str:
    return value.astimezone(dt.timezone.utc).isoformat()


def _has_new_feedback(stored: str | None, current: set[str]) -> bool:
    try:
        previous = json.loads(stored) if stored else None
    except (ValueError, TypeError, RecursionError):
        return False
    # Older snapshots omitted answered items, so they cannot distinguish a removed answer.
    if not isinstance(previous, dict):
        return False
    previous = previous.get("peer_items")
    if not isinstance(previous, list) or not all(
        isinstance(item, str) and re.fullmatch(r"[0-9a-f]{64}", item) for item in previous
    ):
        return False
    return bool(current.difference(previous))


@dataclass(frozen=True)
class TrustDecision:
    status: str  # "TRUSTED" | "SUSPICIOUS_PR" | "HOLD_PR"
    hard_hold: bool
    reasons: tuple[str, ...] = ()
    outsider_comment_ids: tuple[str, ...] = ()


@dataclass(frozen=True)
class IssueTrustDecision:
    status: str  # "ELIGIBLE" | "SUSPICIOUS_ISSUE" | "PARKED" | "CLAIMED" | "SKIP"
    eligible: bool
    reasons: tuple[str, ...] = ()


@dataclass(frozen=True)
class CiDecision:
    passed: bool
    reasons: tuple[str, ...] = ()
    ci_green_at: str | None = None


@dataclass(frozen=True)
class CostImpactCheck:
    valid: bool
    risk_level: str | None
    auto_merge_allowed: bool
    reasons: tuple[str, ...] = ()


def extract_claim_sha(pr_body: str) -> str | None:
    match = CLAIM_MARKER_RE.search(pr_body or "")
    return match.group(1) if match else None


def _co_author_is_trusted(line: str, trusted_owners: tuple[str, ...]) -> bool:
    raw = line.strip()
    if raw == OFFICIAL_COPILOT_COAUTHOR:
        return True
    addr_match = _CO_AUTHOR_ADDR_RE.fullmatch(raw)
    if not addr_match:
        return False
    email = addr_match.group(1).strip().lower()
    noreply_match = _GH_NOREPLY_RE.fullmatch(email)
    if not noreply_match:
        return False
    return normalize_owner(noreply_match.group(1), trusted_owners) is not None


def evaluate_trust_and_holds(
    pr: PrBundle,
    trusted_owners: Iterable[str] = DEFAULT_TRUSTED_OWNERS,
    *,
    expected_repo_owner: str = "K0V4C",
) -> TrustDecision:
    """Read-only PR trust/hold classifier preserving D-005 exact Copilot & noreply human rules."""
    owners = tuple(o.strip().lstrip("@") for o in trusted_owners if o.strip())
    pr_author = normalize_owner(pr.author, owners)
    interactions = (pr.comments, pr.reviews, *(thread.comments for thread in pr.review_threads))
    outsider_comments = tuple(
        item.id for group in interactions for item in group if normalize_owner(item.author, owners) is None
    )

    if pr_author is None:
        return TrustDecision(
            status="SUSPICIOUS_PR",
            hard_hold=True,
            reasons=("PR author is missing or not a trusted owner",),
            outsider_comment_ids=outsider_comments,
        )

    hold_reasons: list[str] = []
    if pr.is_cross_repository:
        hold_reasons.append("PR is from a cross-repository fork")
    if not pr.head_repository_owner or pr.head_repository_owner.lower() != expected_repo_owner.lower():
        hold_reasons.append(f"headRepositoryOwner {pr.head_repository_owner!r} != {expected_repo_owner!r}")
    if "suspicious" in pr.labels or "external-contribution" in pr.labels:
        hold_reasons.append("PR carries prior external-risk label")

    if pr.linked_issue_refs:
        for repo_name, issue_num, issue_author in pr.linked_issue_refs:
            if normalize_owner(issue_author, owners) is None:
                hold_reasons.append(
                    f"linked closing issue {repo_name}#{issue_num} authored by non-owner {issue_author!r}"
                )
    else:
        for issue_num in pr.linked_issue_numbers:
            issue_author = pr.linked_issue_authors.get(issue_num)
            if normalize_owner(issue_author, owners) is None:
                hold_reasons.append(f"linked closing issue #{issue_num} authored by non-owner {issue_author!r}")

    if not pr.commits:
        hold_reasons.append("PR has no verifiable commits")

    for commit in pr.commits:
        if normalize_owner(commit.author_login, owners) is None:
            hold_reasons.append(f"commit {commit.sha[:8]} authored by non-owner {commit.author_login!r}")
        committer = (commit.committer_login or "").strip()
        if committer.lower() != "web-flow" and normalize_owner(committer, owners) is None:
            hold_reasons.append(f"commit {commit.sha[:8]} committed by non-owner {commit.committer_login!r}")
        for match in CO_AUTHOR_RE.finditer(commit.message or ""):
            if not _co_author_is_trusted(match.group(1), owners):
                hold_reasons.append(f"commit {commit.sha[:8]} carries non-owner Co-authored-by trailer")

    if hold_reasons:
        return TrustDecision(
            status="HOLD_PR",
            hard_hold=True,
            reasons=tuple(hold_reasons),
            outsider_comment_ids=outsider_comments,
        )
    return TrustDecision(
        status="TRUSTED",
        hard_hold=False,
        reasons=(),
        outsider_comment_ids=outsider_comments,
    )


def evaluate_issue_trust(
    issue: IssueRecord,
    trusted_owners: Iterable[str] = DEFAULT_TRUSTED_OWNERS,
    *,
    active_claimed_issues: Iterable[int] = (),
    parking_labels: Iterable[str] = DEFAULT_PARKING_LABELS,
) -> IssueTrustDecision:
    if issue.is_pull_request or issue.state.upper() != "OPEN":
        return IssueTrustDecision(status="SKIP", eligible=False, reasons=("not an open issue",))
    owners = tuple(o.strip().lstrip("@") for o in trusted_owners if o.strip())
    if normalize_owner(issue.author, owners) is None:
        return IssueTrustDecision(
            status="SUSPICIOUS_ISSUE",
            eligible=False,
            reasons=(f"issue author {issue.author!r} is missing or not a trusted owner",),
        )
    parked = [lbl for lbl in issue.labels if lbl in set(parking_labels)]
    if parked:
        return IssueTrustDecision(status="PARKED", eligible=False, reasons=(f"parked: {', '.join(parked)}",))
    if issue.number in set(active_claimed_issues):
        return IssueTrustDecision(status="CLAIMED", eligible=False, reasons=("active remote claim exists",))
    return IssueTrustDecision(status="ELIGIBLE", eligible=True)


def evaluate_ci_terminal_pass(
    checks: Iterable[CheckRecord],
    head_sha: str,
    required_names: Iterable[str] | None = None,
) -> CiDecision:
    head_checks = [c for c in checks if c.head_sha == head_sha]
    if not head_checks:
        return CiDecision(passed=False, reasons=("no CI checks recorded for pinned head SHA",))

    reasons: list[str] = []
    success_names: set[str] = set()
    has_success = False
    latest_completed: str | None = None
    for ch in head_checks:
        if ch.kind == "status_context":
            if (ch.conclusion or "").upper() not in TERMINAL_STATUS_PASS:
                reasons.append(f"status {ch.name!r} is {ch.conclusion!r}")
            else:
                has_success = True
                success_names.add(ch.name)
        elif ch.kind == "check_run":
            conclusion = (ch.conclusion or "").upper()
            if ch.status.upper() != "COMPLETED":
                reasons.append(f"check {ch.name!r} is non-terminal ({ch.status})")
            elif conclusion not in TERMINAL_CHECK_RUN_PASS:
                reasons.append(f"check {ch.name!r} concluded {ch.conclusion!r}")
            elif conclusion == "SUCCESS":
                has_success = True
                success_names.add(ch.name)
        else:
            reasons.append(f"unknown check kind {ch.kind!r} for {ch.name!r}")
        if ch.completed_at and (latest_completed is None or ch.completed_at > latest_completed):
            latest_completed = ch.completed_at

    if not has_success:
        reasons.append("no check concluded SUCCESS (all SKIPPED/NEUTRAL cannot read green)")

    if required_names:
        missing = sorted(set(required_names) - success_names)
        if missing:
            reasons.append(f"missing required SUCCESS check(s): {', '.join(missing)}")

    return CiDecision(
        passed=len(reasons) == 0,
        reasons=tuple(reasons),
        ci_green_at=latest_completed if not reasons else None,
    )


def _strip_single_backticks(raw: str) -> str:
    s = raw.strip()
    if len(s) >= 2 and s[0] == "`" and s[-1] == "`" and "`" not in s[1:-1]:
        return s[1:-1].strip()
    return s


def _cost_section(text: str) -> str:
    """Stop before an ATX heading or the whole paragraph titled by a Setext underline."""
    lines = text.split("\n")
    paragraph = None
    for index, line in enumerate(lines):
        if _NEXT_H1_OR_H2_RE.match(line):
            return "\n".join(lines[:index])
        if _SETEXT_UNDERLINE_RE.match(line):
            if paragraph is not None:
                return "\n".join(lines[:paragraph])
            continue
        if not line.strip() or _NON_PARAGRAPH_RE.match(line):
            paragraph = None
        elif paragraph is None:
            paragraph = index
    return text


def parse_cost_impact(pr_body: str) -> CostImpactCheck:
    """Strictly parse only the visible ## Cost Impact section (plain or bold labels, exact risk value, 6 dims + AI Factory Spend)."""
    # Keep backticked field values, never declarations quoted across multiple lines.
    structural = strip_non_authoritative_markdown(
        pr_body or "",
        keep_single_line=True,
        strip_html_comments=True,
    )

    matches = list(_COST_SECTION_HEADING_RE.finditer(structural))
    if not matches:
        return CostImpactCheck(False, None, False, ("missing '## Cost Impact' section",))
    if len(matches) > 1:
        return CostImpactCheck(False, None, False, ("duplicate '## Cost Impact' sections",))
    section = _cost_section(structural[matches[0].end():])

    # Match plain or bold entry lines: `- **Label:** value`, `- **Label**: value`, or `- Label: value`
    entry_re = re.compile(
        r"(?m)^[ \t]*(?:[-*][ \t]+)?(?:\*\*([^*\n:]+):\*\*|\*\*([^*\n:]+)\*\*:|([^*\n:]+):)[ \t]*(.*)$"
    )
    entries: dict[str, list[str]] = {}
    for m in entry_re.finditer(section):
        label = (m.group(1) or m.group(2) or m.group(3) or "").strip()
        value = (m.group(4) or "").strip()
        entries.setdefault(label.lower(), []).append(value)

    risk_vals = entries.get("cost-spike risk", [])
    if len(risk_vals) != 1:
        return CostImpactCheck(
            False,
            None,
            False,
            (f"expected exactly 1 Cost-Spike Risk declaration in ## Cost Impact, found {len(risk_vals)}",),
        )

    risk_clean = _strip_single_backticks(risk_vals[0]).lower()
    if risk_clean not in VALID_COST_RISKS:
        return CostImpactCheck(
            False,
            None,
            False,
            (f"invalid Cost-Spike Risk value {risk_vals[0]!r}; must be exact none, low, or spike-risk",),
        )

    reasons: list[str] = []
    for dim in REQUIRED_COST_DIMENSIONS:
        vals = entries.get(dim.lower(), [])
        if not vals:
            reasons.append(f"missing Cost Impact dimension: {dim}")
        elif len(vals) > 1:
            reasons.append(f"duplicate Cost Impact dimension: {dim}")
        elif not _strip_single_backticks(vals[0].replace("\x00", "")).strip():
            reasons.append(f"blank Cost Impact dimension: {dim}")

    if reasons:
        return CostImpactCheck(False, risk_clean, False, tuple(reasons))

    if risk_clean == "spike-risk":
        return CostImpactCheck(
            True,
            risk_clean,
            False,
            ("Cost-Spike Risk is spike-risk; mandatory human review required",),
        )
    return CostImpactCheck(True, risk_clean, True)


_UNSET: Any = object()
_STOP_ABORTED_SENTINEL: Any = object()
DEFAULT_OBSERVER_MAX_TARGET_ROWS = 1024
DEFAULT_OBSERVER_MAX_DB_BYTES = 16_777_216


def _retry_after_reclaim(write):
    @wraps(write)
    def bounded_write(self, *args, **kwargs):
        try:
            return write(self, *args, **kwargs)
        except StorageQuotaExceededError:
            if not self._reclaim_flushed():
                raise
        return write(self, *args, **kwargs)

    return bounded_write


class ObserverStore:
    """Per-observer local SQLite WAL store for cursor, last_sweep_at, debounce, resumable work, and atomic stop."""

    def __init__(
        self,
        state_dir: Path,
        *,
        max_db_bytes: int = DEFAULT_OBSERVER_MAX_DB_BYTES,
        max_target_rows: int = DEFAULT_OBSERVER_MAX_TARGET_ROWS,
    ) -> None:
        self.state_dir = Path(os.path.abspath(str(state_dir)))
        self.db_path = self.state_dir / "observer.sqlite3"
        self.stop_sentinel_path = self.state_dir / "stop.sentinel"
        self.stop_commit_lock_path = self.state_dir / "stop_commit.lock"
        self.max_db_bytes = max(1, int(max_db_bytes))
        self.max_target_rows = max(1, int(max_target_rows))
        prepare_private_dir(self.state_dir)
        with file_lock(self.stop_commit_lock_path):
            existed = validate_db_files(self.db_path)
            try:
                self._init_db()
            finally:
                harden_new_db_files(self.db_path, existed)

    def _projected_db_bytes(self, conn: sqlite3.Connection, *, committing: bool = False, extra_pages: int = 0) -> int:
        page_count = int(conn.execute("PRAGMA page_count").fetchone()[0])
        page_count += extra_pages
        page_size = int(conn.execute("PRAGMA page_size").fetchone()[0])
        logical_main = page_count * page_size
        main_size = self.db_path.stat().st_size if self.db_path.is_file() else 0
        wal_path = Path(f"{self.db_path}-wal")
        shm_path = Path(f"{self.db_path}-shm")
        wal_size = wal_path.stat().st_size if wal_path.is_file() else 0
        shm_size = shm_path.stat().st_size if shm_path.is_file() else 0
        if committing:
            # With cache spill disabled each dirty page can appear at most once in this commit.
            frames = page_count + wal_size // (page_size + 24)
            wal_size += (0 if wal_size else 32) + page_count * (page_size + 24)
            # WAL-index regions hold 4062 frames in the first 32 KiB, then 4096 each.
            shm_size = max(shm_size, 32768 * (1 + (frames + 33) // 4096))
        return max(main_size, logical_main) + wal_size + shm_size

    def _prune_bounded_tables_locked(self, conn: sqlite3.Connection) -> None:
        """Bound target_state, target_failures, and flushed observation_runs while NEVER deleting unflushed runs."""
        conn.execute(
            """
            DELETE FROM target_state
            WHERE dedup_key NOT IN (
                SELECT dedup_key FROM target_state
                ORDER BY last_read_at DESC, rowid DESC
                LIMIT ?
            )
            """,
            (self.max_target_rows,),
        )
        conn.execute(
            """
            DELETE FROM target_failures
            WHERE dedup_key NOT IN (
                SELECT dedup_key FROM target_failures
                ORDER BY failed_at DESC, rowid DESC
                LIMIT ?
            )
            """,
            (self.max_target_rows,),
        )
        conn.execute(
            """
            DELETE FROM observation_runs
            WHERE flushed = 1 AND run_id NOT IN (
                SELECT run_id FROM observation_runs
                WHERE flushed = 1
                ORDER BY rowid DESC
                LIMIT 32
            )
            """
        )

    def _check_commit(self, conn: sqlite3.Connection, *, extra_pages: int = 0) -> None:
        if self._projected_db_bytes(conn, committing=True, extra_pages=extra_pages) > self.max_db_bytes:
            raise StorageQuotaExceededError(
                f"Observer DB exceeds max_db_bytes ({self.max_db_bytes}) while preserving unflushed observations"
            )

    def _reclaim_flushed(self) -> bool:
        # The failed write has rolled back. FULL auto-vacuum frees pages only at commit.
        with closing(self._connect()) as conn:
            conn.execute("PRAGMA busy_timeout=0")
            if conn.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()[0]:
                return False
            conn.execute("BEGIN IMMEDIATE")
            if conn.execute("DELETE FROM observation_runs WHERE flushed = 1").rowcount:
                self._check_commit(conn)
                conn.commit()
                conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            return True

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=10.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=FULL")
        conn.execute("PRAGMA cache_spill=OFF")
        return conn

    def _init_db(self) -> None:
        if not self.db_path.exists() or not self.db_path.stat().st_size:
            with closing(sqlite3.connect(str(self.db_path))) as new:
                # Four tables and four primary-key indexes, schema root and pointer map.
                self._check_commit(new, extra_pages=10)
                new.execute("PRAGMA auto_vacuum=FULL")
        with closing(self._connect()) as conn:
            if conn.execute("PRAGMA auto_vacuum").fetchone()[0] != 1:
                # Reserve the new pointer-map pages before upgrading pre-FULL stores.
                pages = conn.execute("PRAGMA page_count").fetchone()[0]
                page_size = conn.execute("PRAGMA page_size").fetchone()[0]
                self._check_commit(conn, extra_pages=1 + pages // (page_size // 5))
                conn.execute("PRAGMA auto_vacuum=FULL")
                conn.execute("VACUUM")
            conn.execute("BEGIN IMMEDIATE")
            schema = conn.execute("PRAGMA schema_version").fetchone()[0]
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
                CREATE TABLE IF NOT EXISTS target_state (
                    dedup_key TEXT PRIMARY KEY,
                    last_revision INTEGER NOT NULL DEFAULT 0,
                    last_head_sha TEXT,
                    last_read_at TEXT NOT NULL,
                    canonical_fingerprint TEXT NOT NULL,
                    last_feedback_fingerprint TEXT,
                    pr_closed INTEGER NOT NULL DEFAULT 0
                )
                """
            )
            cols = {str(r["name"]) for r in conn.execute("PRAGMA table_info(target_state)").fetchall()}
            if "last_feedback_fingerprint" not in cols:
                conn.execute("ALTER TABLE target_state ADD COLUMN last_feedback_fingerprint TEXT")
            if "pr_closed" not in cols:
                conn.execute("ALTER TABLE target_state ADD COLUMN pr_closed INTEGER NOT NULL DEFAULT 0")
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS target_failures (
                    dedup_key TEXT PRIMARY KEY,
                    failed_at TEXT NOT NULL
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS observation_runs (
                    run_id TEXT PRIMARY KEY,
                    committed_at TEXT NOT NULL,
                    after_seq INTEGER NOT NULL,
                    observations_json TEXT NOT NULL,
                    flushed INTEGER NOT NULL DEFAULT 0
                )
                """
            )
            legacy = conn.execute("SELECT value FROM meta WHERE key = 'pending_commit'").fetchone()
            if legacy:
                key = json.loads(legacy["value"])["dedup_key"]
                conn.execute("UPDATE meta SET key = ? WHERE key = 'pending_commit'", ("pending_commit:" + key,))
            if legacy or schema != conn.execute("PRAGMA schema_version").fetchone()[0]:
                self._check_commit(conn)
            conn.commit()

    @_retry_after_reclaim
    def ensure_identity(self, repo: str, operator: str) -> None:
        """Bind state_dir strictly to (repo, operator) so cross-owner/cross-repo reuse fails closed."""
        with closing(self._connect()) as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                r_row = conn.execute("SELECT value FROM meta WHERE key = 'bound_repo'").fetchone()
                o_row = conn.execute("SELECT value FROM meta WHERE key = 'bound_operator'").fetchone()
                if r_row is None and o_row is None:
                    conn.execute("INSERT INTO meta (key, value) VALUES ('bound_repo', ?)", (repo,))
                    conn.execute("INSERT INTO meta (key, value) VALUES ('bound_operator', ?)", (operator,))
                    self._check_commit(conn)
                    conn.commit()
                    return
                bound_repo = str(r_row["value"]) if r_row else ""
                bound_op = str(o_row["value"]) if o_row else ""
                conn.commit()
                if (bound_repo, bound_op) != (repo, operator):
                    raise ValueError(
                        f"Observer state_dir {self.state_dir} is bound to ({bound_repo!r}, {bound_op!r}), "
                        f"refusing reuse for ({repo!r}, {operator!r})"
                    )
            except Exception:
                conn.rollback()
                raise

    def get_after_seq(self) -> int:
        with closing(self._connect()) as conn:
            row = conn.execute("SELECT value FROM meta WHERE key = 'after_seq'").fetchone()
            return int(row["value"]) if row else 0

    def get_receiver_generation(self) -> str | None:
        with closing(self._connect()) as conn:
            row = conn.execute("SELECT value FROM meta WHERE key = 'receiver_generation'").fetchone()
            return str(row["value"]) if row else None

    def get_last_sweep_at(self) -> str | None:
        with closing(self._connect()) as conn:
            row = conn.execute("SELECT value FROM meta WHERE key = 'last_sweep_at'").fetchone()
            return str(row["value"]) if row else None

    def get_first_target_at(self) -> str | None:
        with closing(self._connect()) as conn:
            row = conn.execute("SELECT value FROM meta WHERE key = 'first_target_at'").fetchone()
            return str(row["value"]) if row else None

    def get_last_sweep_attempt_at(self) -> str | None:
        with closing(self._connect()) as conn:
            row = conn.execute("SELECT value FROM meta WHERE key = 'last_sweep_attempt_at'").fetchone()
            return str(row["value"]) if row else None

    def record_sweep_attempt(self, ts: str) -> None:
        self.commit_progress(sweep_failure_at=ts)

    def get_target_state(self, dedup_key: str) -> dict[str, Any] | None:
        with closing(self._connect()) as conn:
            row = conn.execute(
                "SELECT dedup_key, last_revision, last_head_sha, last_read_at, "
                "canonical_fingerprint, last_feedback_fingerprint, pr_closed "
                "FROM target_state WHERE dedup_key = ?",
                (dedup_key,),
            ).fetchone()
            return dict(row) if row else None

    def tracked_prs(self, repo: str) -> list[int]:
        prefix = f"{repo}:pr:"
        with closing(self._connect()) as conn:
            keys = conn.execute("SELECT dedup_key FROM target_state WHERE pr_closed = 0 ORDER BY rowid")
            return [int(key[len(prefix):]) for (key,) in keys if key.startswith(prefix)]

    def deferred_prs(self) -> dict[int, str]:
        with closing(self._connect()) as conn:
            rows = conn.execute(
                "SELECT dedup_key, failed_at FROM target_failures WHERE dedup_key GLOB 'deferred:*' "
                "ORDER BY failed_at, rowid"
            )
            return {int(key.split(':')[1]): ts for key, ts in rows}

    def get_pending_sweep(self) -> dict[str, Any] | None:
        with closing(self._connect()) as conn:
            row = conn.execute("SELECT value FROM meta WHERE key = 'pending_sweep'").fetchone()
            if not row:
                return None
            try:
                parsed = json.loads(str(row["value"]))
            except ValueError:
                return None
            return parsed if isinstance(parsed, dict) else None

    def get_pending_commit(self, dedup_key: str) -> dict[str, Any] | None:
        with closing(self._connect()) as conn:
            row = conn.execute("SELECT value FROM meta WHERE key = ?", ("pending_commit:" + dedup_key,)).fetchone()
            if not row:
                return None
            try:
                parsed = json.loads(str(row["value"]))
            except ValueError:
                return None
            return parsed if isinstance(parsed, dict) else None

    def get_target_failure(self, dedup_key: str) -> str | None:
        with closing(self._connect()) as conn:
            row = conn.execute(
                "SELECT failed_at FROM target_failures WHERE dedup_key = ?",
                (dedup_key,),
            ).fetchone()
            return str(row["failed_at"]) if row else None

    def record_target_failure(self, dedup_key: str, failed_at: str) -> None:
        if dedup_key:
            self.commit_progress(target_failure=(dedup_key, failed_at))

    def get_unflushed_runs(self, *, include_deferred: bool = False) -> list[tuple[str, list[dict[str, Any]]]]:
        """Return routable observations by default; shadow output also replays unverified holds."""
        with closing(self._connect()) as conn:
            rows = conn.execute(
                "SELECT run_id, observations_json FROM observation_runs WHERE flushed = 0 ORDER BY rowid ASC"
            ).fetchall()
            out: list[tuple[str, list[dict[str, Any]]]] = []
            for r in rows:
                try:
                    obs = json.loads(str(r["observations_json"]))
                except ValueError:
                    obs = []
                if isinstance(obs, list):
                    if not include_deferred:
                        obs = [row for row in obs if row.get("classification") != "pr_deferred"]
                    out.append((str(r["run_id"]), obs))
            return out

    def mark_runs_flushed(self, run_ids: Iterable[str]) -> None:
        ids = [rid for rid in run_ids if rid]
        if not ids:
            return
        self._mark_runs_flushed(ids)

    @_retry_after_reclaim
    def _mark_runs_flushed(self, ids: list[str]) -> None:
        with closing(self._connect()) as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                for rid in ids:
                    conn.execute("UPDATE observation_runs SET flushed = 1 WHERE run_id = ?", (rid,))
                self._prune_bounded_tables_locked(conn)
                self._check_commit(conn)
                conn.commit()
            except Exception:
                conn.rollback()
                raise

    @_retry_after_reclaim
    def commit_progress(
        self,
        *,
        expected_after_seq: int | None = None,
        after_seq: int | None = None,
        receiver_generation: str | None = None,
        last_sweep_at: str | None = None,
        target_updates: list[dict[str, Any]] | None = None,
        pending_sweep: Any = _UNSET,
        pending_commit: Any = _UNSET,
        sweep_failure_at: str | None = None,
        target_failure: tuple[str, str] | None = None,
        clear_failure_keys: tuple[str, ...] = (),
        observations_to_persist: list[dict[str, Any]] | None = None,
        committed_at: str | None = None,
        abort_if_stop_requested: bool = False,
    ) -> Any:
        """Atomically coordinate with stop_commit.lock and CAS-persist cursor, checkpoints, fingerprints, and observations.

        When abort_if_stop_requested=True and a stop sentinel is present under stop_commit.lock, clears the
        one-shot sentinel and returns _STOP_ABORTED_SENTINEL without committing any progress.
        """
        run_id: str | None = None
        existed = validate_db_files(self.db_path)
        with file_lock(self.stop_commit_lock_path):
            if abort_if_stop_requested and self.is_stop_requested():
                self.clear_stop_sentinel()
                return _STOP_ABORTED_SENTINEL
            with closing(self._connect()) as conn:
                conn.execute("BEGIN IMMEDIATE")
                try:
                    cur_row = conn.execute("SELECT value FROM meta WHERE key = 'after_seq'").fetchone()
                    cur_seq = int(cur_row["value"]) if cur_row else 0
                    if expected_after_seq is not None and cur_seq != expected_after_seq:
                        raise RuntimeError(
                            f"Observer cursor CAS conflict (expected {expected_after_seq}, found {cur_seq})"
                        )
                    if after_seq is not None:
                        conn.execute(
                            "INSERT INTO meta (key, value) VALUES ('after_seq', ?) "
                            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                            (str(after_seq),),
                        )
                        if after_seq > cur_seq and last_sweep_at is None and committed_at is not None:
                            conn.execute(
                                "INSERT OR IGNORE INTO meta (key, value) VALUES ('first_target_at', ?)",
                                (committed_at,),
                            )
                    if receiver_generation is not None:
                        conn.execute(
                            "INSERT INTO meta (key, value) VALUES ('receiver_generation', ?) "
                            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                            (receiver_generation,),
                        )
                    if last_sweep_at is not None:
                        conn.execute(
                            "INSERT INTO meta (key, value) VALUES ('last_sweep_at', ?) "
                            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                            (last_sweep_at,),
                        )
                    if sweep_failure_at is not None:
                        conn.execute(
                            "INSERT INTO meta (key, value) VALUES ('last_sweep_attempt_at', ?) "
                            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                            (sweep_failure_at,),
                        )
                    elif pending_sweep is not _UNSET:
                        conn.execute("DELETE FROM meta WHERE key = 'last_sweep_attempt_at'")
                    if pending_sweep is not _UNSET:
                        if pending_sweep is None:
                            conn.execute("DELETE FROM meta WHERE key = 'pending_sweep'")
                        else:
                            conn.execute(
                                "INSERT INTO meta (key, value) VALUES ('pending_sweep', ?) "
                                "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                                (json.dumps(pending_sweep, sort_keys=True),),
                            )
                    if pending_commit is not _UNSET:
                        if pending_commit is None:
                            conn.execute("DELETE FROM meta WHERE key GLOB 'pending_commit:*'")
                        elif isinstance(pending_commit, str):
                            conn.execute("DELETE FROM meta WHERE key = ?", ("pending_commit:" + pending_commit,))
                        else:
                            conn.execute(
                                "INSERT INTO meta (key, value) VALUES (?, ?) "
                                "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                                ("pending_commit:" + pending_commit["dedup_key"], json.dumps(pending_commit, sort_keys=True)),
                            )
                    for upd in target_updates or ():
                        if "pr_number" in upd:
                            conn.execute("DELETE FROM target_failures WHERE dedup_key = ?", (f"deferred:{upd['pr_number']}",))
                        conn.execute(
                            """
                            INSERT INTO target_state (
                                dedup_key, last_revision, last_head_sha, last_read_at,
                                canonical_fingerprint, last_feedback_fingerprint, pr_closed
                            ) VALUES (?, ?, ?, ?, ?, ?, ?)
                            ON CONFLICT(dedup_key) DO UPDATE SET
                                last_revision = excluded.last_revision,
                                last_head_sha = excluded.last_head_sha,
                                last_read_at = excluded.last_read_at,
                                canonical_fingerprint = excluded.canonical_fingerprint,
                                last_feedback_fingerprint = excluded.last_feedback_fingerprint,
                                pr_closed = excluded.pr_closed
                            """,
                            (
                                upd["dedup_key"],
                                int(upd.get("last_revision", 0)),
                                upd.get("last_head_sha"),
                                upd["last_read_at"],
                                upd["canonical_fingerprint"],
                                upd.get("last_feedback_fingerprint"),
                                upd.get("pr_closed", False),
                            ),
                        )
                    for fkey in clear_failure_keys:
                        if fkey:
                            conn.execute("DELETE FROM target_failures WHERE dedup_key = ?", (fkey,))
                    if target_failure is not None:
                        conn.execute(
                            "INSERT INTO target_failures (dedup_key, failed_at) VALUES (?, ?) "
                            "ON CONFLICT(dedup_key) DO UPDATE SET failed_at = excluded.failed_at",
                            target_failure,
                        )
                    if observations_to_persist:
                        for obs in observations_to_persist:
                            if obs.get("classification") == "pr_deferred":
                                conn.execute(
                                    "INSERT OR REPLACE INTO target_failures (dedup_key, failed_at) VALUES (?, ?)",
                                    (f"deferred:{obs['number']}", committed_at),
                                )
                        run_id = uuid.uuid4().hex
                        eff_seq = after_seq if after_seq is not None else cur_seq
                        conn.execute(
                            """
                            INSERT INTO observation_runs (
                                run_id, committed_at, after_seq, observations_json, flushed
                            ) VALUES (?, ?, ?, ?, 0)
                            """,
                            (
                                run_id,
                                committed_at or utc_now(),
                                eff_seq,
                                json.dumps(observations_to_persist, sort_keys=True),
                            ),
                        )
                    self._prune_bounded_tables_locked(conn)
                    self._check_commit(conn)
                    conn.commit()
                except Exception:
                    conn.rollback()
                    raise
        harden_new_db_files(self.db_path, existed)
        return run_id

    def write_stop_sentinel(self, reason: str = "operator_stop") -> Path:
        # Acquire only the short stop_commit.lock (never observer.lock) so stop is atomic with final commit
        # without blocking behind long-running polls or canonical GitHub reads.
        with file_lock(self.stop_commit_lock_path):
            atomic_write_json(self.stop_sentinel_path, {"stop": True, "reason": reason, "requested_at": utc_now()})
        return self.stop_sentinel_path

    def is_stop_requested(self) -> bool:
        return self.stop_sentinel_path.is_file()

    def clear_stop_sentinel(self) -> None:
        if self.stop_sentinel_path.is_file():
            self.stop_sentinel_path.unlink()


class ShadowObserver:
    """Strictly read-only shadow observer (zero GitHub/Git writes, zero receiver acks)."""

    def __init__(
        self,
        config: OperatorConfig,
        *,
        github_client: GitHubReadClient | None = None,
        store: ObserverStore | None = None,
        claims_reader: Callable[[], dict[int, str]] | None = None,
        clock: Callable[[], dt.datetime] | None = None,
        remote: str = "origin",
        git_executable: str = "git",
    ) -> None:
        self.config = config
        self._clock = clock or (lambda: dt.datetime.now(dt.timezone.utc))
        self.github = github_client
        self.store = store
        self._claims_reader = claims_reader or (
            lambda: read_remote_claims(config.repo_root, remote=remote, git_executable=git_executable, repo=config.repo)
        )
        self._pending_flush_run_ids: list[str] = []

    def ack_flushed_runs(self) -> None:
        """Mark observations from the last observe() call as durably flushed to stdout."""
        if not self._pending_flush_run_ids:
            return
        store = self.store or ObserverStore(self.config.state_dir, max_db_bytes=self.config.max_db_bytes)
        store.mark_runs_flushed(self._pending_flush_run_ids)
        self._pending_flush_run_ids = []

    def _now(self) -> dt.datetime:
        return self._clock().astimezone(dt.timezone.utc)

    def _verify_identity(self) -> str:
        assert self.github is not None
        live_login = self.github.get_authenticated_login()
        canonical = normalize_owner(live_login, self.config.trusted_owners)
        if canonical is None or canonical != self.config.operator:
            raise CanonicalReadError(
                f"Authenticated GitHub login {live_login!r} does not match configured operator {self.config.operator!r}"
            )
        return canonical

    def _classify_pr(
        self,
        pr: PrBundle,
        claims: dict[int, str],
        *,
        prev_feedback_fp: str | None = None,
    ) -> tuple[dict[str, Any], str, str | None]:
        repo_owner = self.config.repo.split("/", 1)[0]
        trust = evaluate_trust_and_holds(
            pr,
            self.config.trusted_owners,
            expected_repo_owner=repo_owner,
        )
        ci = evaluate_ci_terminal_pass(
            pr.checks, pr.head_sha, required_names=pr.required_check_names or None
        )
        unverified = pr.required_checks_status not in ("verified", "unprotected")
        ci_passed = ci.passed and not unverified
        cost = parse_cost_impact(pr.body)
        rec_me = reconcile_comment_targets(pr, self.config.operator, self.config.trusted_owners)
        body_claim = extract_claim_sha(pr.body)
        if pr.linked_issue_refs:
            local_linked = [
                num for repo_name, num, _ in pr.linked_issue_refs if repo_name.lower() == self.config.repo.lower()
            ]
        else:
            local_linked = list(pr.linked_issue_numbers)
        linked_claims = {n: claims[n] for n in local_linked if n in claims}
        pr_author = normalize_owner(pr.author, self.config.trusted_owners)

        holds: list[str] = []
        if trust.hard_hold:
            holds.extend(trust.reasons)
        if not cost.valid:
            holds.extend(cost.reasons)
        elif cost.risk_level == "spike-risk":
            holds.append("cost_spike_risk_human_review")
        if unverified:
            holds.append(f"required_checks_{pr.required_checks_status}")
        if body_claim and body_claim not in linked_claims.values():
            holds.append("claim_marker_missing_remote_lease")

        unanswered_count = len(rec_me.unanswered_target_ids)
        short_sha = pr.head_sha[:7]

        if pr.merged or pr.state.upper() != "OPEN":
            classification = "pr_closed_or_merged"
        elif trust.hard_hold:
            classification = "hold_external_or_fork"
        elif pr_author == self.config.operator and unanswered_count > 0:
            classification = "own_pr_feedback_pending"
        elif not cost.valid:
            classification = "hold_cost_impact_invalid"
        elif holds:
            classification = "hold_requires_human"
        elif pr_author == self.config.peer and ci_passed and not pr.is_draft:
            classification = "peer_pr_ready_for_review"
        else:
            classification = "observed_waiting"

        # Removing our answer reopens the question without creating a new peer version.
        all_versions: set[str] = set()
        unanswered: set[str] = set()
        for target in rec_me.targets:
            for version in target.peer_versions or (f"{target.target_id}:{target.content_digest}",):
                digest = hashlib.sha256(f"{target.target_id}:{version}".encode()).hexdigest()
                all_versions.add(digest)
                if not target.answered:
                    unanswered.add(digest)
        feedback_fp = json.dumps({"peer_items": sorted(all_versions)}, separators=(",", ":"))

        thread_ids = {t.target_id for t in rec_me.targets if t.kind == "thread"}
        open_threads = thread_ids & rec_me.open_blocker_ids
        awaiting_threads = thread_ids & rec_me.awaiting_peer_acceptance_ids
        resolved_threads = thread_ids - open_threads - awaiting_threads
        fp = material_status_fingerprint(
            {
                "kind": "pr",
                "number": pr.number,
                "state": pr.state,
                "merged": pr.merged,
                "base_sha": pr.base_sha,
                "head_sha": pr.head_sha,
                "classification": classification,
                "holds": sorted(holds),
                "ci_passed": ci_passed,
                "cost_valid": cost.valid,
                "cost_risk": cost.risk_level,
                "unanswered": sorted(unanswered),
                "outsider_comments": list(trust.outsider_comment_ids),
                "claim": body_claim,
                "linked_claims": linked_claims,
                "open_threads": sorted(open_threads),
                "awaiting_threads": sorted(awaiting_threads),
                "resolved_threads": sorted(resolved_threads),
            }
        )

        if classification == "pr_closed_or_merged":
            summary = (
                f"PR #{pr.number} ({short_sha}): state is {pr.state.lower()} (merged={pr.merged}); no action needed. "
                "Shadow only — no GitHub reply, review, or merge performed."
            )
        elif classification == "hold_external_or_fork":
            summary = (
                f"PR #{pr.number} ({short_sha}): held ({trust.status.lower()}: {trust.reasons[0]}). "
                "Shadow only — no GitHub reply, review, or merge performed."
            )
        elif classification == "hold_cost_impact_invalid":
            summary = (
                f"PR #{pr.number} ({short_sha}): held (Cost Impact invalid: {cost.reasons[0]}). "
                "Shadow only — no GitHub reply, review, or merge performed."
            )
        elif classification == "own_pr_feedback_pending":
            ci_txt = "required checks unverified" if unverified else ("CI green" if ci_passed else "CI pending/not green")
            q_word = "question/comment" if unanswered_count == 1 else "questions/comments"
            if _has_new_feedback(prev_feedback_fp, unanswered):
                summary = (
                    f"PR #{pr.number} ({short_sha}): new feedback from @{self.config.peer} since last observation "
                    f"({unanswered_count} unanswered {q_word}); {ci_txt}. "
                    "Shadow only — no GitHub reply, review, or merge performed."
                )
            else:
                summary = (
                    f"PR #{pr.number} ({short_sha}): {unanswered_count} unanswered {q_word} from @{self.config.peer}; "
                    f"{ci_txt}. Shadow only — no GitHub reply, review, or merge performed."
                )
        elif classification == "hold_requires_human":
            summary = (
                f"PR #{pr.number} ({short_sha}): held ({'required checks unverified' if unverified else holds[0]}). "
                "Shadow only — no GitHub reply, review, or merge performed."
            )
        elif classification == "peer_pr_ready_for_review":
            summary = (
                f"PR #{pr.number} ({short_sha}): @{self.config.peer}'s PR has green CI and is eligible for read-only peer review. "
                "Shadow only — no GitHub reply, review, or merge performed."
            )
        else:
            ci_txt = "CI green" if ci_passed else "CI not green"
            summary = (
                f"PR #{pr.number} ({short_sha}): {ci_txt}; no immediate action needed. "
                "Shadow only — no GitHub reply, review, or merge performed."
            )
        if thread_ids:
            summary += (
                f" Peer threads: {len(open_threads)} open, {len(awaiting_threads)} awaiting acceptance,"
                f" {len(resolved_threads)} resolved."
            )
        obs = {
            "target_kind": "pr",
            "number": pr.number,
            "head_sha": pr.head_sha,
            "classification": classification,
            "holds": holds,
            "ci_passed": ci_passed,
            "cost_impact": {
                "valid": cost.valid,
                "risk_level": cost.risk_level,
                "auto_merge_allowed": cost.auto_merge_allowed,
            },
            "unanswered_peer_count": unanswered_count,
            "open_thread_count": len(open_threads),
            "awaiting_acceptance_thread_count": len(awaiting_threads),
            "resolved_thread_count": len(resolved_threads),
            "outsider_comment_count": len(trust.outsider_comment_ids),
            "summary": summary,
        }
        return (obs, fp, feedback_fp)

    def _observe_pr(
        self, store: ObserverStore, pr: PrBundle, claims: dict[int, str], revision: int | None = None,
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        key = f"{self.config.repo}:pr:{pr.number}"
        previous = store.get_target_state(key) or {}
        obs, fp, feedback = self._classify_pr(
            pr, claims, prev_feedback_fp=previous.get("last_feedback_fingerprint"),
        )
        if previous.get("canonical_fingerprint") == fp:
            obs = self._make_no_change_obs(obs)
        return obs, {
            "dedup_key": key,
            "pr_number": pr.number,
            "pr_closed": pr.merged or pr.state.upper() != "OPEN",
            "last_revision": previous.get("last_revision", 0) if revision is None else revision,
            "last_head_sha": pr.head_sha,
            "last_read_at": _format_iso_utc(self._now()),
            "canonical_fingerprint": fp,
            "last_feedback_fingerprint": feedback,
        }

    def _classify_issue(self, issue: IssueRecord, claims: dict[int, str]) -> tuple[dict[str, Any], str]:
        dec = evaluate_issue_trust(
            issue,
            self.config.trusted_owners,
            active_claimed_issues=claims.keys(),
            parking_labels=self.config.parking_labels,
        )
        if dec.status == "SUSPICIOUS_ISSUE":
            classification = "suspicious_issue"
            summary = (
                f"Issue #{issue.number}: non-owner author; flagged for owner review. "
                "Shadow only — no GitHub reply, review, or merge performed."
            )
        elif dec.eligible:
            classification = "eligible_owner_issue"
            summary = (
                f"Issue #{issue.number}: open owner issue eligible for future intake. "
                "Shadow only — no GitHub reply, review, or merge performed."
            )
        else:
            classification = f"issue_{dec.status.lower()}"
            summary = (
                f"Issue #{issue.number}: {dec.status.lower()}. "
                "Shadow only — no GitHub reply, review, or merge performed."
            )
        fp = material_status_fingerprint(
            {"kind": "issue", "number": issue.number, "classification": classification, "labels": list(issue.labels)}
        )
        obs = {
            "target_kind": "issue",
            "number": issue.number,
            "head_sha": None,
            "classification": classification,
            "holds": list(dec.reasons) if dec.status == "SUSPICIOUS_ISSUE" else [],
            "ci_passed": None,
            "cost_impact": None,
            "unanswered_peer_count": 0,
            "summary": summary,
        }
        return (obs, fp)

    def _sweep_due(self, now: dt.datetime, last_sweep_at: str | None) -> bool:
        if last_sweep_at is None:
            return True
        elapsed = (now - _parse_iso_utc(last_sweep_at)).total_seconds()
        return elapsed >= float(self.config.reconcile_interval_seconds)

    @staticmethod
    def _deferred_pr(number: int) -> dict[str, Any]:
        return {
            "target_kind": "pr", "number": number, "head_sha": None,
            "classification": "pr_deferred", "holds": ["canonical_read_budget"],
            "ci_passed": False, "cost_impact": None, "unanswered_peer_count": 0,
            "summary": f"PR #{number}: not verified within the read budget; deferred. Shadow only.",
        }

    @staticmethod
    def _make_no_change_obs(obs: dict[str, Any]) -> dict[str, Any]:
        kind = obs["target_kind"]
        num = obs["number"]
        head_sha = obs.get("head_sha")
        if kind == "pr":
            short_sha = str(head_sha)[:7] if head_sha else "unknown"
            summary = (
                f"PR #{num} ({short_sha}): no change since last observation. "
                "Shadow only — no GitHub reply, review, or merge performed."
            )
        else:
            summary = (
                f"Issue #{num}: no change since last observation. "
                "Shadow only — no GitHub reply, review, or merge performed."
            )
        return {
            "target_kind": kind,
            "number": num,
            "head_sha": head_sha,
            "classification": "no_change",
            "holds": [],
            "ci_passed": obs.get("ci_passed"),
            "cost_impact": obs.get("cost_impact"),
            "unanswered_peer_count": 0,
            **{key: value for key, value in obs.items() if key.endswith("_thread_count")},
            "summary": summary,
        }

    def _validate_poll_data(
        self,
        poll_data: Any,
        *,
        require_operator: bool,
        before_seq: int,
    ) -> tuple[dict[str, Any] | None, bool, int, str | None]:
        """Fail-closed validation of receiver response shape, owner binding, watermarks, gap invariants, and wake fields."""
        if not isinstance(poll_data, dict):
            raise ReceiverClientError("Malformed receiver response: expected JSON object")

        if require_operator or "operator" in poll_data:
            rx_op = normalize_owner(poll_data.get("operator"), self.config.trusted_owners)
            if rx_op != self.config.operator:
                raise ReceiverClientError(
                    f"Receiver token owner {poll_data.get('operator')!r} does not match configured operator {self.config.operator!r}"
                )

        if require_operator:
            for req_key in ("receiver_generation", "latest_seq", "min_available_seq", "cursor_gap", "wake"):
                if req_key not in poll_data:
                    raise ReceiverClientError(f"Incomplete receiver response: missing {req_key!r}")

        if "latest_seq" in poll_data:
            raw_latest = poll_data["latest_seq"]
            if type(raw_latest) is not int or raw_latest < 0:
                raise ReceiverClientError(f"Malformed receiver latest_seq: {raw_latest!r}")
            latest_seq = raw_latest
        else:
            latest_seq = before_seq

        min_avail: int | None = None
        if "min_available_seq" in poll_data and poll_data["min_available_seq"] is not None:
            raw_min = poll_data["min_available_seq"]
            if type(raw_min) is not int or raw_min < 0 or raw_min > latest_seq + 1:
                raise ReceiverClientError(f"Malformed receiver min_available_seq: {raw_min!r}")
            if latest_seq == 0 and raw_min != 0:
                raise ReceiverClientError(f"Contradictory receiver watermarks: latest_seq=0 with min_available_seq={raw_min}")
            if latest_seq > 0 and raw_min == 0:
                raise ReceiverClientError(f"Contradictory receiver watermarks: latest_seq={latest_seq} with min_available_seq=0")
            min_avail = raw_min
        elif require_operator:
            raise ReceiverClientError("Missing receiver min_available_seq")

        if "cursor_gap" in poll_data:
            if type(poll_data["cursor_gap"]) is not bool:
                raise ReceiverClientError(f"Malformed receiver cursor_gap: {poll_data['cursor_gap']!r}")
            cursor_gap = poll_data["cursor_gap"]
        else:
            cursor_gap = False

        rx_gen = poll_data.get("receiver_generation")
        if require_operator and (not isinstance(rx_gen, str) or not rx_gen.strip()):
            raise ReceiverClientError(f"Missing or malformed receiver_generation: {rx_gen!r}")
        if rx_gen is not None and (not isinstance(rx_gen, str) or not rx_gen.strip()):
            raise ReceiverClientError(f"Malformed receiver_generation: {rx_gen!r}")

        wake = poll_data.get("wake")
        if cursor_gap and wake is not None:
            raise ReceiverClientError("Contradictory receiver response: cursor_gap=True with non-null wake")

        if min_avail is not None:
            expected_gap = (
                min_avail > 1
                if before_seq == 0
                else (before_seq > latest_seq or (min_avail > 0 and before_seq < min_avail - 1))
            )
            if expected_gap != cursor_gap:
                raise ReceiverClientError(
                    f"Contradictory receiver response: cursor_gap={cursor_gap} disagrees with watermarks "
                    f"(before_seq={before_seq}, min_available_seq={min_avail}, latest_seq={latest_seq})"
                )
        if not cursor_gap and wake is None and before_seq < latest_seq:
            raise ReceiverClientError("Contradictory receiver response: missing retained wake")

        if wake is not None:
            if not isinstance(wake, dict):
                raise ReceiverClientError("Malformed receiver wake: expected object or null")
            if require_operator:
                for w_key in ("operator", "repo", "dedup_key"):
                    if not isinstance(wake.get(w_key), str) or not wake[w_key].strip():
                        raise ReceiverClientError(f"Incomplete receiver wake: missing {w_key!r}")
            if wake.get("operator") is not None:
                w_op = normalize_owner(wake.get("operator"), self.config.trusted_owners)
                if w_op != self.config.operator:
                    raise ReceiverClientError(
                        f"Receiver wake operator {wake.get('operator')!r} does not match {self.config.operator!r}"
                    )
            if wake.get("repo") is not None and wake.get("repo") != self.config.repo:
                raise ReceiverClientError(
                    f"Receiver wake repo {wake.get('repo')!r} does not match {self.config.repo!r}"
                )
            tkind = wake.get("target_kind")
            if tkind not in _VALID_TARGET_KINDS:
                raise ReceiverClientError(f"Unsupported receiver wake target_kind: {tkind!r}")
            wseq = wake.get("seq")
            if type(wseq) is not int or wseq < 1 or wseq <= before_seq or ("latest_seq" in poll_data and wseq > latest_seq):
                raise ReceiverClientError(f"Invalid receiver wake seq: {wseq!r} (before_seq={before_seq}, latest_seq={latest_seq})")
            if min_avail is not None and min_avail > 0 and wseq < min_avail:
                raise ReceiverClientError(f"Contradictory receiver wake seq {wseq} < min_available_seq {min_avail}")
            wrev = wake.get("revision")
            if type(wrev) is not int or wrev < 1:
                raise ReceiverClientError(f"Invalid receiver wake revision: {wrev!r}")
            tnum = wake.get("target_number")
            tsha = wake.get("head_sha")
            if tsha is not None and (not isinstance(tsha, str) or not SHA_RE.fullmatch(tsha.strip().lower())):
                raise ReceiverClientError(f"Invalid receiver wake head_sha: {tsha!r}")
            if tkind in {"pr", "issue"} and (type(tnum) is not int or tnum < 1):
                raise ReceiverClientError(f"Invalid receiver wake target_number for {tkind}: {tnum!r}")
            if tkind == "commit" and (not isinstance(tsha, str) or not SHA_RE.fullmatch(tsha.strip().lower())):
                raise ReceiverClientError(f"Missing or invalid head_sha for commit wake: {tsha!r}")
            expected_dkey = f"{self.config.repo}:{tkind}:{tnum if tnum is not None else tsha}"
            if wake.get("dedup_key") is not None and wake.get("dedup_key") != expected_dkey:
                raise ReceiverClientError(
                    f"Contradictory receiver wake dedup_key {wake.get('dedup_key')!r} != {expected_dkey!r}"
                )

        return (wake, cursor_gap, latest_seq, rx_gen)

    def _base_result(
        self,
        *,
        before_seq: int,
        after_seq: int,
        cursor_gap: bool,
        sweep_ran: bool,
        observations: list[dict[str, Any]],
        replayed_observations: list[dict[str, Any]],
        **extra: Any,
    ) -> dict[str, Any]:
        merged_obs = [*replayed_observations, *observations]
        out: dict[str, Any] = {
            "mode": "shadow",
            "enabled": self.config.enabled,
            "operator": self.config.operator,
            "writes": 0,
            "live_queue_acked": False,
            "observer_cursor": {
                "before_seq": before_seq,
                "after_seq": after_seq,
                "cursor_gap": cursor_gap,
            },
            "sweep_ran": sweep_ran,
            "api_requests_used": self.github.requests_used if self.github else 0,
            "observations": merged_obs,
        }
        if replayed_observations:
            out["replayed_observations"] = replayed_observations
        out.update(extra)
        return out

    def _check_stop_one_shot(
        self,
        store: ObserverStore,
        *,
        before_seq: int,
        replayed_observations: list[dict[str, Any]],
    ) -> dict[str, Any] | None:
        if not store.is_stop_requested():
            return None
        # Clear one-shot stop sentinel so a subsequent observe() resumes cleanly without manual deletion.
        store.clear_stop_sentinel()
        return self._base_result(
            before_seq=before_seq,
            after_seq=before_seq,
            cursor_gap=False,
            sweep_ran=False,
            observations=[],
            replayed_observations=replayed_observations,
            stopped=True,
        )

    def observe(
        self,
        *,
        pull_client: ReceiverPullClient | None = None,
        wait_seconds: float = 0.0,
        force_sweep: bool = False,
        wake_response: dict[str, Any] | None = None,
        auto_flush: bool = True,
    ) -> dict[str, Any]:
        """Run one finite read-only shadow observation cycle (zero writes, zero receiver acks)."""
        if self.config.mode == "disabled":
            return {"enabled": False, "mode": "disabled", "observations": [], "writes": 0}

        if self.github is None:
            raise ValueError("Shadow observer requires a GitHubReadClient")

        self._pending_flush_run_ids = []
        store = self.store or ObserverStore(self.config.state_dir, max_db_bytes=self.config.max_db_bytes)
        with file_lock(store.state_dir / "observer.lock"):
            store.ensure_identity(self.config.repo, self.config.operator)
            before_seq = store.get_after_seq()
            last_sweep_at = store.get_last_sweep_at()
            last_attempt_at = store.get_last_sweep_attempt_at()
            stored_gen = store.get_receiver_generation()
            pending_sweep = store.get_pending_sweep()

            unflushed = store.get_unflushed_runs(include_deferred=True)
            replayed_run_ids = [rid for rid, _ in unflushed]
            replayed_obs = [item for _, items in unflushed for item in items]

            def _finalize(result: dict[str, Any], new_run_id: str | None = None) -> dict[str, Any]:
                all_ids = [*replayed_run_ids, *([new_run_id] if new_run_id else [])]
                if auto_flush:
                    store.mark_runs_flushed(all_ids)
                    self._pending_flush_run_ids = []
                else:
                    self._pending_flush_run_ids = all_ids
                return result

            stopped_res = self._check_stop_one_shot(
                store, before_seq=before_seq, replayed_observations=replayed_obs
            )
            if stopped_res is not None:
                return _finalize(stopped_res)

            self.github.reset_tick_budget()

            # 1. Poll receiver feed (non-mutating GET, owner-bound) if configured.
            poll_data: dict[str, Any] | None = wake_response
            polled_from_client = False
            if poll_data is None and pull_client is not None:
                poll_data = pull_client.poll_next(
                    after_seq=before_seq,
                    wait_seconds=wait_seconds,
                    operator=self.config.operator,
                )
                polled_from_client = True

            # Recheck stop sentinel immediately after long-poll wait!
            stopped_res = self._check_stop_one_shot(
                store, before_seq=before_seq, replayed_observations=replayed_obs
            )
            if stopped_res is not None:
                return _finalize(stopped_res)

            wake: dict[str, Any] | None = None
            cursor_gap = False
            latest_seq = before_seq
            rx_gen: str | None = None
            if poll_data is not None:
                wake, cursor_gap, latest_seq, rx_gen = self._validate_poll_data(
                    poll_data,
                    require_operator=polled_from_client,
                    before_seq=before_seq,
                )
            if isinstance(rx_gen, str) and rx_gen and stored_gen is not None and rx_gen != stored_gen:
                cursor_gap = True

            # Determine whether a sweep should start or resume.
            now = self._now()
            resuming_sweep = False
            if pending_sweep is not None:
                # Restart sweep from scratch if receiver generation changed or watermark moved backward (reset).
                ps_gen = pending_sweep.get("target_rx_gen")
                ps_target_seq = int(pending_sweep.get("target_after_seq", before_seq))
                gen_changed = (
                    isinstance(rx_gen, str)
                    and bool(rx_gen)
                    and isinstance(ps_gen, str)
                    and bool(ps_gen)
                    and rx_gen != ps_gen
                )
                seq_rewound = poll_data is not None and latest_seq < ps_target_seq
                if gen_changed or seq_rewound:
                    pending_sweep = None
                    cursor_gap = True
                else:
                    # A successful checkpoint atomically clears any earlier failure.
                    resuming_sweep = self._sweep_due(now, last_attempt_at)

            baseline = last_sweep_at
            if not baseline and not cursor_gap and not force_sweep:
                baseline = store.get_first_target_at()
            scheduled = (pull_client is not None and wake is None) or (wake is not None and baseline is not None)
            should_sweep = resuming_sweep or (
                (cursor_gap or force_sweep or scheduled)
                and self._sweep_due(now, baseline) and self._sweep_due(now, last_attempt_at)
            )

            # Retry one outstanding budget hold on an idle tick, never ahead of a queued wake.
            retry_pr = None
            if not should_sweep and not wake and not (cursor_gap or force_sweep or pending_sweep):
                for num, failed in store.deferred_prs().items():
                    if (now - _parse_iso_utc(failed)).total_seconds() >= self.config.min_target_read_interval_seconds:
                        retry_pr = num
                        wake = {"target_kind": "pr", "target_number": num, "seq": before_seq, "revision": 0,
                                "dedup_key": f"{self.config.repo}:pr:{num}"}
                        break

            if not should_sweep and (wake is None or cursor_gap or force_sweep):
                return _finalize(
                    self._base_result(
                        before_seq=before_seq,
                        after_seq=before_seq,
                        cursor_gap=cursor_gap,
                        sweep_ran=False,
                        observations=[],
                        replayed_observations=replayed_obs,
                    )
                )

            # 2. Debounce & failure-cooldown check on targeted wake: NEVER consume/advance after_seq!
            pending_commit = None
            if not should_sweep and isinstance(wake, dict):
                dedup_key = str(wake.get("dedup_key") or "")
                wake_head = wake.get("head_sha")
                if wake.get("target_kind") == "commit":
                    saved = store.get_pending_commit(dedup_key or f"{self.config.repo}:commit:{wake_head}")
                    if (
                        saved and rx_gen and saved.get("rx_gen") == rx_gen
                        and saved.get("head_sha") == wake_head
                        and saved["seq"] <= wake["seq"]
                        and saved["revision"] <= wake["revision"]
                    ):
                        pending_commit = saved
                if self.config.min_target_read_interval_seconds > 0 and dedup_key:
                    prev = None if pending_commit or retry_pr else store.get_target_state(dedup_key)
                    if prev is not None:
                        elapsed = (now - _parse_iso_utc(prev["last_read_at"])).total_seconds()
                        same_sha = (wake_head is None) or (wake_head == prev.get("last_head_sha"))
                        if elapsed < float(self.config.min_target_read_interval_seconds) and same_sha:
                            retry_after = max(1, int(self.config.min_target_read_interval_seconds - elapsed))
                            return _finalize(
                                self._base_result(
                                    before_seq=before_seq,
                                    after_seq=before_seq,
                                    cursor_gap=False,
                                    sweep_ran=False,
                                    observations=[],
                                    replayed_observations=replayed_obs,
                                    debounced=True,
                                    retry_after_seconds=retry_after,
                                )
                            )
                    last_fail = store.get_target_failure(dedup_key)
                    if last_fail is not None:
                        fail_elapsed = (now - _parse_iso_utc(last_fail)).total_seconds()
                        if fail_elapsed < float(self.config.min_target_read_interval_seconds):
                            retry_after = max(1, int(self.config.min_target_read_interval_seconds - fail_elapsed))
                            return _finalize(
                                self._base_result(
                                    before_seq=before_seq,
                                    after_seq=before_seq,
                                    cursor_gap=False,
                                    sweep_ran=False,
                                    observations=[],
                                    replayed_observations=replayed_obs,
                                    debounced=True,
                                    retry_after_seconds=retry_after,
                                )
                            )

            # 3. Bounded resumable recovery sweep path.
            if should_sweep:
                # A gap certifies only the lost prefix. Peek once, without waiting, before
                # spending the canonical read budget; later arrivals must stay queued.
                retained = None
                floor = poll_data.get("min_available_seq") if poll_data else None
                if cursor_gap and floor is not None:
                    floor = max(0, floor - 1)
                    if polled_from_client and not resuming_sweep and floor < latest_seq:
                        page = pull_client.poll_next(operator=self.config.operator, after_seq=floor, wait_seconds=0)
                        item, _, _, generation = self._validate_poll_data(page, require_operator=True, before_seq=floor)
                        if generation == rx_gen and item and item["seq"] <= latest_seq:
                            retained = item
                try:
                    self._verify_identity()
                    claims = self._claims_reader()

                    if resuming_sweep and pending_sweep is not None:
                        pr_nums = [int(n) for n in pending_sweep.get("pr_nums", [])]
                        pr_index = int(pending_sweep.get("pr_index", 0))
                        # Pin the exact watermark and generation captured at sweep start so new wakes
                        # arriving mid-sweep for already-scanned PRs are NEVER skipped!
                        target_after_seq = int(pending_sweep.get("target_after_seq", before_seq))
                        target_rx_gen = pending_sweep.get("target_rx_gen")
                        sweep_cursor_gap = bool(pending_sweep.get("cursor_gap"))
                        if not sweep_cursor_gap:
                            target_after_seq = before_seq
                        elif cursor_gap and floor is not None:
                            target_after_seq = min(target_after_seq, floor)
                    else:
                        pr_nums = self.github.list_open_prs()
                        # A PR missing from the open list may have closed while its webhook was lost.
                        pr_nums = list(dict.fromkeys([*pr_nums, *store.tracked_prs(self.config.repo), *store.deferred_prs()]))
                        pr_index = 0
                        target_after_seq = before_seq
                        if cursor_gap:
                            target_after_seq = floor if floor is not None else latest_seq
                        target_rx_gen = (
                            rx_gen
                            if isinstance(rx_gen, str) and rx_gen
                            else stored_gen
                        )
                        sweep_cursor_gap = cursor_gap
                except CanonicalReadError:
                    store.record_sweep_attempt(_format_iso_utc(self._now()))
                    raise

                observations: list[dict[str, Any]] = []
                target_updates: list[dict[str, Any]] = []
                processed_this_tick = 0

                def _checkpoint_partial_sweep(failure: CanonicalReadError | None = None) -> dict[str, Any]:
                    now_iso = _format_iso_utc(self._now())
                    checkpoint = {
                        "pr_nums": pr_nums,
                        "pr_index": pr_index,
                        "target_after_seq": target_after_seq,
                        "target_rx_gen": target_rx_gen,
                        "cursor_gap": sweep_cursor_gap,
                        "updated_at": now_iso,
                    }
                    run_id_inner = store.commit_progress(
                        expected_after_seq=before_seq,
                        target_updates=target_updates,
                        pending_sweep=checkpoint,
                        sweep_failure_at=now_iso if failure else None,
                        observations_to_persist=observations,
                        committed_at=now_iso,
                        abort_if_stop_requested=True,
                    )
                    if run_id_inner is _STOP_ABORTED_SENTINEL:
                        return _finalize(
                            self._base_result(
                                before_seq=before_seq,
                                after_seq=before_seq,
                                cursor_gap=False,
                                sweep_ran=False,
                                observations=[],
                                replayed_observations=replayed_obs,
                                stopped=True,
                            )
                        )
                    if failure:
                        # The caller gets an error, not output. Leave completed observations for replay.
                        raise failure
                    return _finalize(
                        self._base_result(
                            before_seq=before_seq,
                            after_seq=before_seq,
                            cursor_gap=sweep_cursor_gap,
                            sweep_ran=True,
                            observations=observations,
                            replayed_observations=replayed_obs,
                            sweep_partial=True,
                            sweep_remaining_prs=max(0, len(pr_nums) - pr_index),
                        ),
                        new_run_id=run_id_inner,
                    )

                while pr_index < len(pr_nums):
                    stopped_res = self._check_stop_one_shot(
                        store, before_seq=before_seq, replayed_observations=replayed_obs
                    )
                    if stopped_res is not None:
                        return _finalize(stopped_res)

                    remaining_budget = self.config.max_requests_per_tick - self.github.requests_used
                    if remaining_budget < 1:
                        if processed_this_tick or not resuming_sweep:
                            return _checkpoint_partial_sweep()
                        store.record_sweep_attempt(_format_iso_utc(self._now()))
                        raise TickBudgetExhaustedError(
                            f"Tick request budget ({self.config.max_requests_per_tick}) too small to read PR #{pr_nums[pr_index]}"
                        )

                    num = pr_nums[pr_index]
                    try:
                        pr = self.github.get_pr_bundle(num)
                    except (TickBudgetExhaustedError, PrBudgetExceededError) as exc:
                        # A tick shared with other reads is not evidence that this PR cannot fit.
                        if isinstance(exc, TickBudgetExhaustedError) and (processed_this_tick or not resuming_sweep):
                            return _checkpoint_partial_sweep()
                        observations.append(self._deferred_pr(num))
                        pr_index += 1
                        processed_this_tick += 1
                        continue
                    except CanonicalReadError as exc:
                        if processed_this_tick:
                            return _checkpoint_partial_sweep(exc)
                        store.record_sweep_attempt(_format_iso_utc(self._now()))
                        raise
                    obs, update = self._observe_pr(store, pr, claims)
                    observations.append(obs)
                    target_updates.append(update)
                    pr_index += 1
                    processed_this_tick += 1

                # Issues phase: checkpoint completed PRs if budget is exhausted before or mid-pagination!
                if self.github.requests_used + 1 > self.config.max_requests_per_tick and processed_this_tick > 0:
                    return _checkpoint_partial_sweep()

                try:
                    open_issues = self.github.list_open_issues()
                except TickBudgetExhaustedError:
                    if processed_this_tick > 0:
                        return _checkpoint_partial_sweep()
                    store.record_sweep_attempt(_format_iso_utc(self._now()))
                    raise
                except CanonicalReadError as exc:
                    if processed_this_tick:
                        return _checkpoint_partial_sweep(exc)
                    store.record_sweep_attempt(_format_iso_utc(self._now()))
                    raise
                now_iso = _format_iso_utc(self._now())
                for issue in open_issues:
                    if issue.is_pull_request:
                        continue
                    obs, fp = self._classify_issue(issue, claims)
                    dkey = f"{self.config.repo}:issue:{issue.number}"
                    prev = store.get_target_state(dkey)
                    if prev is not None and prev["canonical_fingerprint"] == fp:
                        obs = self._make_no_change_obs(obs)
                    observations.append(obs)
                    target_updates.append(
                        {
                            "dedup_key": dkey,
                            "last_revision": prev["last_revision"] if prev else 0,
                            "last_head_sha": None,
                            "last_read_at": now_iso,
                            "canonical_fingerprint": fp,
                        }
                    )

                if retained and any(update["dedup_key"] == retained["dedup_key"] for update in target_updates):
                    target_after_seq = retained["seq"]

                # Atomically check stop + commit sweep progress under stop_commit.lock!
                completed_at = _format_iso_utc(self._now())
                run_id = store.commit_progress(
                    expected_after_seq=before_seq,
                    after_seq=target_after_seq,
                    receiver_generation=target_rx_gen if isinstance(target_rx_gen, str) and target_rx_gen else None,
                    last_sweep_at=completed_at,
                    target_updates=target_updates,
                    pending_sweep=None,
                    pending_commit=None if sweep_cursor_gap else _UNSET,
                    observations_to_persist=observations,
                    committed_at=completed_at,
                    abort_if_stop_requested=True,
                )
                if run_id is _STOP_ABORTED_SENTINEL:
                    return _finalize(
                        self._base_result(
                            before_seq=before_seq,
                            after_seq=before_seq,
                            cursor_gap=False,
                            sweep_ran=False,
                            observations=[],
                            replayed_observations=replayed_obs,
                            stopped=True,
                        )
                    )
                return _finalize(
                    self._base_result(
                        before_seq=before_seq,
                        after_seq=target_after_seq,
                        cursor_gap=sweep_cursor_gap,
                        sweep_ran=True,
                        observations=observations,
                        replayed_observations=replayed_obs,
                        sweep_partial=False,
                    ),
                    new_run_id=run_id,
                )

            # 4. Targeted wake processing (reads ONLY affected PR / issue / commit; commit fan-out is resumable!).
            assert isinstance(wake, dict)
            tkind = wake["target_kind"]
            tnum = wake.get("target_number")
            tsha = wake.get("head_sha")
            dkey = str(wake.get("dedup_key") or "")
            wrev = int(wake["revision"])
            wseq = int(wake["seq"])
            effective_dkey = dkey or (
                f"{self.config.repo}:{tkind}:{tnum if tnum is not None else tsha}"
            )

            observations = []
            target_updates = []
            try:
                self._verify_identity()
                claims = self._claims_reader()

                if tkind == "pr":
                    assert type(tnum) is int
                    try:
                        pr = self.github.get_pr_bundle(tnum)
                    except (PrBudgetExceededError, TickBudgetExhaustedError):
                        if retry_pr is None and tnum not in store.deferred_prs():
                            raise
                        observations.append(self._deferred_pr(tnum))
                        pr = None
                    if pr is not None:
                        obs, update = self._observe_pr(store, pr, claims, None if retry_pr else wrev)
                        observations.append(obs)
                        target_updates.append(update)
                elif tkind == "commit":
                    assert isinstance(tsha, str) and tsha
                    if pending_commit is not None:
                        # Finish the pinned revision, not the delivery that replaced it.
                        wseq = pending_commit["seq"]
                        wrev = pending_commit["revision"]
                        pr_nums = [int(n) for n in pending_commit.get("pr_nums", [])]
                        pr_index = int(pending_commit.get("pr_index", 0))
                        pr_fps = [str(x) for x in pending_commit.get("pr_fps", [])]
                    else:
                        pr_nums = self.github.list_prs_for_commit(tsha)
                        pr_index = 0
                        pr_fps = []

                    min_pr_cost = 9 if isinstance(self.github, SubprocessGitHubReadClient) else 1
                    processed_this_tick = 0

                    def _checkpoint_partial_commit(failure: CanonicalReadError | None = None) -> dict[str, Any]:
                        now_iso = _format_iso_utc(self._now())
                        checkpoint = {
                            "dedup_key": effective_dkey,
                            "head_sha": tsha,
                            "seq": wseq,
                            "revision": wrev,
                            "rx_gen": rx_gen,
                            "pr_nums": pr_nums,
                            "pr_index": pr_index,
                            "pr_fps": pr_fps,
                            "updated_at": now_iso,
                        }
                        run_id_inner = store.commit_progress(
                            expected_after_seq=before_seq,
                            target_updates=target_updates,
                            pending_commit=checkpoint,
                            clear_failure_keys=() if failure else (effective_dkey,),
                            target_failure=(effective_dkey, now_iso) if failure else None,
                            observations_to_persist=observations,
                            committed_at=now_iso,
                            abort_if_stop_requested=True,
                        )
                        if run_id_inner is _STOP_ABORTED_SENTINEL:
                            return _finalize(
                                self._base_result(
                                    before_seq=before_seq,
                                    after_seq=before_seq,
                                    cursor_gap=False,
                                    sweep_ran=False,
                                    observations=[],
                                    replayed_observations=replayed_obs,
                                    stopped=True,
                                )
                            )
                        if failure:
                            raise failure
                        return _finalize(
                            self._base_result(
                                before_seq=before_seq,
                                after_seq=before_seq,
                                cursor_gap=False,
                                sweep_ran=False,
                                observations=observations,
                                replayed_observations=replayed_obs,
                                fanout_partial=True,
                                fanout_remaining_prs=max(0, len(pr_nums) - pr_index),
                            ),
                            new_run_id=run_id_inner,
                        )

                    while pr_index < len(pr_nums):
                        stopped_res = self._check_stop_one_shot(
                            store, before_seq=before_seq, replayed_observations=replayed_obs
                        )
                        if stopped_res is not None:
                            return _finalize(stopped_res)
                        remaining_budget = self.config.max_requests_per_tick - self.github.requests_used
                        if remaining_budget < min_pr_cost and processed_this_tick > 0:
                            return _checkpoint_partial_commit()
                        num = pr_nums[pr_index]
                        try:
                            pr = self.github.get_pr_bundle(num)
                        except (PrBudgetExceededError, TickBudgetExhaustedError) as exc:
                            if isinstance(exc, TickBudgetExhaustedError) and (processed_this_tick or not pending_commit):
                                return _checkpoint_partial_commit()
                            observations.append(self._deferred_pr(num))
                            pr_index += 1
                            processed_this_tick += 1
                            continue
                        obs, update = self._observe_pr(store, pr, claims, wrev)
                        observations.append(obs)
                        pr_fps.append(f"{num}:{update['canonical_fingerprint']}")
                        target_updates.append(update)
                        pr_index += 1
                        processed_this_tick += 1

                    if (wseq, wrev) != (wake["seq"], wake["revision"]):
                        # Leave the replacement queued for a fresh association list and full PR reads.
                        wseq = before_seq
                    elif len(pr_fps) == len(pr_nums):
                        target_updates.append({
                            "dedup_key": effective_dkey,
                            "last_revision": wrev,
                            "last_head_sha": tsha,
                            "last_read_at": _format_iso_utc(self._now()),
                            "canonical_fingerprint": hashlib.sha256(",".join(sorted(pr_fps)).encode()).hexdigest()[:24],
                        })
                elif tkind == "issue":
                    assert type(tnum) is int
                    issue = self.github.get_issue(tnum)
                    obs, fp = self._classify_issue(issue, claims)
                    prev = store.get_target_state(effective_dkey)
                    if prev is not None and prev["canonical_fingerprint"] == fp:
                        obs = self._make_no_change_obs(obs)
                    observations.append(obs)
                    target_updates.append(
                        {
                            "dedup_key": effective_dkey,
                            "last_revision": wrev,
                            "last_head_sha": None,
                            "last_read_at": _format_iso_utc(self._now()),
                            "canonical_fingerprint": fp,
                        }
                    )
            except CanonicalReadError as exc:
                if tkind == "commit" and observations:
                    return _checkpoint_partial_commit(exc)
                failure_key = f"deferred:{retry_pr}" if retry_pr else effective_dkey
                store.record_target_failure(failure_key, _format_iso_utc(self._now()))
                raise

            # Atomically check stop + commit targeted progress under stop_commit.lock!
            new_after_seq = max(before_seq, wseq)
            run_id = store.commit_progress(
                expected_after_seq=before_seq,
                after_seq=new_after_seq,
                receiver_generation=rx_gen if isinstance(rx_gen, str) and rx_gen else None,
                target_updates=target_updates,
                pending_commit=effective_dkey if tkind == "commit" else _UNSET,
                clear_failure_keys=(effective_dkey,),
                observations_to_persist=observations,
                committed_at=_format_iso_utc(self._now()),
                abort_if_stop_requested=True,
            )
            if run_id is _STOP_ABORTED_SENTINEL:
                return _finalize(
                    self._base_result(
                        before_seq=before_seq,
                        after_seq=before_seq,
                        cursor_gap=False,
                        sweep_ran=False,
                        observations=[],
                        replayed_observations=replayed_obs,
                        stopped=True,
                    )
                )
            return _finalize(
                self._base_result(
                    before_seq=before_seq,
                    after_seq=new_after_seq,
                    cursor_gap=False,
                    sweep_ran=False,
                    observations=observations,
                    replayed_observations=replayed_obs,
                ),
                new_run_id=run_id,
            )
