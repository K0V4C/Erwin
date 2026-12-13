"""Read-only shadow observer, local WAL cursor/debounce store, and PR/issue classification."""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import re
import sqlite3
from contextlib import closing
from dataclasses import asdict, dataclass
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
    PrBundle,
    read_remote_claims,
)
from factory.operator.receiver import ReceiverPullClient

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
_COST_SECTION_HEADING_RE = re.compile(r"(?im)^##[ \t]+Cost Impact[ \t]*$")
_NEXT_H2_RE = re.compile(r"(?m)^##[ \t]+")


def _parse_iso_utc(ts: str) -> dt.datetime:
    s = ts.strip()
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    parsed = dt.datetime.fromisoformat(s)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=dt.timezone.utc)
    return parsed.astimezone(dt.timezone.utc)


def _format_iso_utc(value: dt.datetime) -> str:
    return value.astimezone(dt.timezone.utc).isoformat(timespec="seconds")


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
    outsider_comments = tuple(c.id for c in pr.comments if normalize_owner(c.author, owners) is None)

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


def _extract_cost_impact_section(raw_body: str) -> tuple[str | None, str | None]:
    """Strip non-authoritative Markdown and extract the single ## Cost Impact section."""
    cleaned = strip_non_authoritative_markdown(raw_body or "")
    matches = list(_COST_SECTION_HEADING_RE.finditer(cleaned))
    if not matches:
        return (None, "missing '## Cost Impact' section")
    if len(matches) > 1:
        return (None, "duplicate '## Cost Impact' sections")
    start = matches[0].end()
    next_h2 = _NEXT_H2_RE.search(cleaned, start)
    end = next_h2.start() if next_h2 else len(cleaned)
    return (cleaned[start:end], None)


def _strip_single_backticks(raw: str) -> str:
    s = raw.strip()
    if len(s) >= 2 and s[0] == "`" and s[-1] == "`" and "`" not in s[1:-1]:
        return s[1:-1].strip()
    return s


def parse_cost_impact(pr_body: str) -> CostImpactCheck:
    """Strictly parse only the ## Cost Impact section (plain or bold labels, exact risk value, 6 dims + AI Factory Spend)."""
    # Preserve raw text inside the section for backtick-wrapped risk values by stripping only fences/blockquotes/indented code,
    # not inline backticks inside values; out-of-section examples are ignored because we slice strictly to ## Cost Impact.
    normalized = (pr_body or "").replace("\r\n", "\n").replace("\r", "\n")
    # Remove fenced blocks, blockquotes, and indented code lines first without stripping inline backticks in values.
    kept_lines: list[str] = []
    fence_char: str | None = None
    fence_len = 0
    in_bq = False
    for line in normalized.split("\n"):
        if fence_char is not None:
            cm = re.match(r"^ {0,3}(`{3,}|~{3,})[ \t]*$", line)
            if cm and cm.group(1)[0] == fence_char and len(cm.group(1)) >= fence_len:
                fence_char = None
                fence_len = 0
            continue
        if not line.strip():
            in_bq = False
            kept_lines.append(line)
            continue
        if re.match(r"^ {0,3}>", line):
            in_bq = True
            continue
        om = re.match(r"^ {0,3}(`{3,}|~{3,})(.*)$", line)
        if om and (om.group(1)[0] == "~" or "`" not in om.group(2)):
            in_bq = False
            fence_char = om.group(1)[0]
            fence_len = len(om.group(1))
            continue
        if in_bq or re.match(r"^(?: {4,}|\t)", line):
            continue
        kept_lines.append(line)
    structural = "\n".join(kept_lines)

    matches = list(_COST_SECTION_HEADING_RE.finditer(structural))
    if not matches:
        return CostImpactCheck(False, None, False, ("missing '## Cost Impact' section",))
    if len(matches) > 1:
        return CostImpactCheck(False, None, False, ("duplicate '## Cost Impact' sections",))
    start = matches[0].end()
    next_h2 = _NEXT_H2_RE.search(structural, start)
    section = structural[start : (next_h2.start() if next_h2 else len(structural))]

    # Match plain or bold entry lines: `- **Label:** value` or `- Label: value` or `Label: value`
    entry_re = re.compile(r"(?m)^[ \t]*(?:[-*][ \t]+)?(?:\*\*([^*\n:]+):\*\*|([^*\n:]+):)[ \t]*(.*)$")
    entries: dict[str, list[str]] = {}
    for m in entry_re.finditer(section):
        label = (m.group(1) or m.group(2) or "").strip()
        value = (m.group(3) or "").strip()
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
        elif not _strip_single_backticks(vals[0]).strip():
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


class ObserverStore:
    """Per-observer local SQLite WAL store for cursor, last_sweep_at, debounce, and stop sentinel."""

    def __init__(self, state_dir: Path) -> None:
        self.state_dir = Path(state_dir).resolve()
        self.db_path = self.state_dir / "observer.sqlite3"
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
                    canonical_fingerprint TEXT NOT NULL
                )
                """
            )
            conn.commit()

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

    def get_last_sweep_attempt_at(self) -> str | None:
        with closing(self._connect()) as conn:
            row = conn.execute("SELECT value FROM meta WHERE key = 'last_sweep_attempt_at'").fetchone()
            return str(row["value"]) if row else None

    def record_sweep_attempt(self, ts: str) -> None:
        with closing(self._connect()) as conn:
            conn.execute(
                "INSERT INTO meta (key, value) VALUES ('last_sweep_attempt_at', ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (ts,),
            )
            conn.commit()

    def get_target_state(self, dedup_key: str) -> dict[str, Any] | None:
        with closing(self._connect()) as conn:
            row = conn.execute(
                "SELECT dedup_key, last_revision, last_head_sha, last_read_at, canonical_fingerprint "
                "FROM target_state WHERE dedup_key = ?",
                (dedup_key,),
            ).fetchone()
            return dict(row) if row else None

    def commit_progress(
        self,
        *,
        expected_after_seq: int | None = None,
        after_seq: int | None = None,
        receiver_generation: str | None = None,
        last_sweep_at: str | None = None,
        target_updates: list[dict[str, Any]] | None = None,
    ) -> None:
        """Atomically CAS-persist observer cursor, receiver generation, sweep timestamp, and target fingerprints."""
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
                for upd in target_updates or ():
                    conn.execute(
                        """
                        INSERT INTO target_state (
                            dedup_key, last_revision, last_head_sha, last_read_at, canonical_fingerprint
                        ) VALUES (?, ?, ?, ?, ?)
                        ON CONFLICT(dedup_key) DO UPDATE SET
                            last_revision = excluded.last_revision,
                            last_head_sha = excluded.last_head_sha,
                            last_read_at = excluded.last_read_at,
                            canonical_fingerprint = excluded.canonical_fingerprint
                        """,
                        (
                            upd["dedup_key"],
                            int(upd.get("last_revision", 0)),
                            upd.get("last_head_sha"),
                            upd["last_read_at"],
                            upd["canonical_fingerprint"],
                        ),
                    )
                conn.commit()
            except Exception:
                conn.rollback()
                raise

    def write_stop_sentinel(self, reason: str = "operator_stop") -> Path:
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
            lambda: read_remote_claims(config.repo_root, remote=remote, git_executable=git_executable)
        )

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

    def _classify_pr(self, pr: PrBundle, claims: dict[int, str]) -> tuple[dict[str, Any], str]:
        repo_owner = self.config.repo.split("/", 1)[0]
        trust = evaluate_trust_and_holds(
            pr,
            self.config.trusted_owners,
            expected_repo_owner=repo_owner,
        )
        ci = evaluate_ci_terminal_pass(
            pr.checks, pr.head_sha, required_names=pr.required_check_names or None
        )
        cost = parse_cost_impact(pr.body)
        rec_me = reconcile_comment_targets(pr, self.config.operator, self.config.trusted_owners)
        body_claim = extract_claim_sha(pr.body)
        linked_claim_sha = next((claims[n] for n in pr.linked_issue_numbers if n in claims), None)
        pr_author = normalize_owner(pr.author, self.config.trusted_owners)

        holds: list[str] = []
        if trust.hard_hold:
            holds.extend(trust.reasons)
        if not cost.valid:
            holds.extend(cost.reasons)
        elif cost.risk_level == "spike-risk":
            holds.append("cost_spike_risk_human_review")
        if pr.required_checks_status == "unverified_non_admin":
            holds.append("required_checks_unverified_non_admin")
        if body_claim and body_claim not in claims.values():
            holds.append("claim_marker_missing_remote_lease")

        unanswered_count = len(rec_me.unanswered_target_ids)
        short_sha = pr.head_sha[:7]

        if pr.merged or pr.state.upper() != "OPEN":
            classification = "pr_closed_or_merged"
            summary = (
                f"PR #{pr.number} ({short_sha}): state is {pr.state.lower()} (merged={pr.merged}); no action needed. "
                "Shadow only — no GitHub reply, review, or merge performed."
            )
        elif trust.hard_hold:
            classification = "hold_external_or_fork"
            summary = (
                f"PR #{pr.number} ({short_sha}): held ({trust.status.lower()}: {trust.reasons[0]}). "
                "Shadow only — no GitHub reply, review, or merge performed."
            )
        elif not cost.valid:
            classification = "hold_cost_impact_invalid"
            summary = (
                f"PR #{pr.number} ({short_sha}): held (Cost Impact invalid: {cost.reasons[0]}). "
                "Shadow only — no GitHub reply, review, or merge performed."
            )
        elif pr_author == self.config.operator and unanswered_count > 0:
            classification = "own_pr_feedback_pending"
            ci_txt = "CI green" if ci.passed else "CI pending/not green"
            q_word = "question/comment" if unanswered_count == 1 else "questions/comments"
            summary = (
                f"PR #{pr.number} ({short_sha}): {unanswered_count} unanswered {q_word} from @{self.config.peer}; "
                f"{ci_txt}. Shadow only — no GitHub reply, review, or merge performed."
            )
        elif holds:
            classification = "hold_requires_human"
            summary = (
                f"PR #{pr.number} ({short_sha}): held ({holds[0]}). "
                "Shadow only — no GitHub reply, review, or merge performed."
            )
        elif pr_author == self.config.peer and ci.passed and not pr.is_draft:
            classification = "peer_pr_ready_for_review"
            summary = (
                f"PR #{pr.number} ({short_sha}): @{self.config.peer}'s PR has green CI and is eligible for read-only peer review. "
                "Shadow only — no GitHub reply, review, or merge performed."
            )
        else:
            classification = "observed_waiting"
            ci_txt = "CI green" if ci.passed else "CI not green"
            summary = (
                f"PR #{pr.number} ({short_sha}): {ci_txt}; no immediate action needed. "
                "Shadow only — no GitHub reply, review, or merge performed."
            )

        fp = material_status_fingerprint(
            {
                "kind": "pr",
                "number": pr.number,
                "base_sha": pr.base_sha,
                "head_sha": pr.head_sha,
                "classification": classification,
                "holds": sorted(holds),
                "ci_passed": ci.passed,
                "cost_valid": cost.valid,
                "cost_risk": cost.risk_level,
                "unanswered": sorted(rec_me.unanswered_target_ids),
                "outsider_comments": list(trust.outsider_comment_ids),
                "claim": linked_claim_sha or body_claim,
            }
        )
        obs = {
            "target_kind": "pr",
            "number": pr.number,
            "head_sha": pr.head_sha,
            "classification": classification,
            "holds": holds,
            "ci_passed": ci.passed,
            "cost_impact": {
                "valid": cost.valid,
                "risk_level": cost.risk_level,
                "auto_merge_allowed": cost.auto_merge_allowed,
            },
            "unanswered_peer_count": unanswered_count,
            "outsider_comment_count": len(trust.outsider_comment_ids),
            "summary": summary,
        }
        return (obs, fp)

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

    def observe(
        self,
        *,
        pull_client: ReceiverPullClient | None = None,
        wait_seconds: float = 0.0,
        force_sweep: bool = False,
        wake_response: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Run one finite read-only shadow observation cycle (zero writes, zero receiver acks)."""
        if self.config.mode == "disabled":
            return {"enabled": False, "mode": "disabled", "observations": [], "writes": 0}

        if self.github is None:
            raise ValueError("Shadow observer requires a GitHubReadClient")

        store = self.store or ObserverStore(self.config.state_dir)
        with file_lock(store.state_dir / "observer.lock"):
            store.ensure_identity(self.config.repo, self.config.operator)
            before_seq = store.get_after_seq()
            last_sweep_at = store.get_last_sweep_at()
            last_attempt_at = store.get_last_sweep_attempt_at()
            stored_gen = store.get_receiver_generation()

            if store.is_stop_requested():
                return {
                    "mode": "shadow",
                    "enabled": self.config.enabled,
                    "operator": self.config.operator,
                    "stopped": True,
                    "writes": 0,
                    "live_queue_acked": False,
                    "observer_cursor": {"before_seq": before_seq, "after_seq": before_seq, "cursor_gap": False},
                    "sweep_ran": False,
                    "api_requests_used": 0,
                    "observations": [],
                }

            self.github.reset_tick_budget()
            now = self._now()
            now_iso = _format_iso_utc(now)

            # 1. Poll receiver feed (non-mutating GET) if configured.
            poll_data: dict[str, Any] | None = wake_response
            if poll_data is None and pull_client is not None:
                poll_data = pull_client.poll_next(after_seq=before_seq, wait_seconds=wait_seconds)

            wake = poll_data.get("wake") if isinstance(poll_data, dict) else None
            cursor_gap = bool(poll_data.get("cursor_gap")) if isinstance(poll_data, dict) else False
            latest_seq = int(poll_data.get("latest_seq", before_seq)) if isinstance(poll_data, dict) else before_seq
            rx_gen = poll_data.get("receiver_generation") if isinstance(poll_data, dict) else None
            if isinstance(rx_gen, str) and rx_gen and stored_gen is not None and rx_gen != stored_gen:
                cursor_gap = True

            # All sweeps (explicit, gap, and periodic timeout) respect both last success AND last failed attempt.
            effective_last = max(
                (t for t in (last_sweep_at, last_attempt_at) if t is not None),
                key=_parse_iso_utc,
                default=None,
            )
            should_sweep = False
            if cursor_gap or force_sweep or (wake is None and pull_client is not None):
                should_sweep = self._sweep_due(now, effective_last)

            if not should_sweep and (wake is None or cursor_gap or force_sweep):
                return {
                    "mode": "shadow",
                    "enabled": self.config.enabled,
                    "operator": self.config.operator,
                    "writes": 0,
                    "live_queue_acked": False,
                    "observer_cursor": {
                        "before_seq": before_seq,
                        "after_seq": before_seq,
                        "cursor_gap": cursor_gap,
                    },
                    "sweep_ran": False,
                    "api_requests_used": self.github.requests_used,
                    "observations": [],
                }

            # 2. Debounce check on targeted wake: NEVER consume/advance after_seq for an unverified change!
            if not should_sweep and isinstance(wake, dict):
                dedup_key = str(wake.get("dedup_key") or "")
                wake_head = wake.get("head_sha")
                prev = store.get_target_state(dedup_key) if dedup_key else None
                if prev is not None and self.config.min_target_read_interval_seconds > 0:
                    elapsed = (now - _parse_iso_utc(prev["last_read_at"])).total_seconds()
                    same_sha = (wake_head is None) or (wake_head == prev.get("last_head_sha"))
                    if elapsed < float(self.config.min_target_read_interval_seconds) and same_sha:
                        retry_after = max(1, int(self.config.min_target_read_interval_seconds - elapsed))
                        return {
                            "mode": "shadow",
                            "enabled": self.config.enabled,
                            "operator": self.config.operator,
                            "writes": 0,
                            "live_queue_acked": False,
                            "observer_cursor": {
                                "before_seq": before_seq,
                                "after_seq": before_seq,
                                "cursor_gap": False,
                            },
                            "sweep_ran": False,
                            "debounced": True,
                            "retry_after_seconds": retry_after,
                            "api_requests_used": self.github.requests_used,
                            "observations": [],
                        }

            # 3. Verify authenticated login & read-only remote claims (fail closed before advancing cursor!).
            if should_sweep:
                store.record_sweep_attempt(now_iso)
            self._verify_identity()
            claims = self._claims_reader()

            observations: list[dict[str, Any]] = []
            target_updates: list[dict[str, Any]] = []

            if should_sweep:
                pr_nums = self.github.list_open_prs()
                for num in pr_nums:
                    pr = self.github.get_pr_bundle(num)
                    obs, fp = self._classify_pr(pr, claims)
                    dkey = f"{self.config.repo}:pr:{num}"
                    prev = store.get_target_state(dkey)
                    if prev is not None and prev["canonical_fingerprint"] == fp:
                        obs = {**obs, "classification": "no_change"}
                    observations.append(obs)
                    target_updates.append(
                        {
                            "dedup_key": dkey,
                            "last_revision": prev["last_revision"] if prev else 0,
                            "last_head_sha": pr.head_sha,
                            "last_read_at": now_iso,
                            "canonical_fingerprint": fp,
                        }
                    )
                for issue in self.github.list_open_issues():
                    if issue.is_pull_request:
                        continue
                    obs, fp = self._classify_issue(issue, claims)
                    dkey = f"{self.config.repo}:issue:{issue.number}"
                    prev = store.get_target_state(dkey)
                    if prev is not None and prev["canonical_fingerprint"] == fp:
                        obs = {**obs, "classification": "no_change"}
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
                new_after_seq = latest_seq if cursor_gap else before_seq
                store.commit_progress(
                    expected_after_seq=before_seq,
                    after_seq=new_after_seq,
                    receiver_generation=rx_gen if isinstance(rx_gen, str) and rx_gen else None,
                    last_sweep_at=now_iso,
                    target_updates=target_updates,
                )
                return {
                    "mode": "shadow",
                    "enabled": self.config.enabled,
                    "operator": self.config.operator,
                    "writes": 0,
                    "live_queue_acked": False,
                    "observer_cursor": {
                        "before_seq": before_seq,
                        "after_seq": new_after_seq,
                        "cursor_gap": cursor_gap,
                    },
                    "sweep_ran": True,
                    "api_requests_used": self.github.requests_used,
                    "observations": observations,
                }

            # 4. Targeted wake processing (reads ONLY affected PR / issue / commit).
            assert isinstance(wake, dict)
            tkind = wake.get("target_kind")
            tnum = wake.get("target_number")
            tsha = wake.get("head_sha")
            dkey = str(wake.get("dedup_key") or "")
            wrev = int(wake.get("revision") or 1)
            wseq = int(wake.get("seq") or before_seq)

            if tkind == "pr" and type(tnum) is int:
                pr = self.github.get_pr_bundle(tnum)
                obs, fp = self._classify_pr(pr, claims)
                prev = store.get_target_state(dkey)
                if prev is not None and prev["canonical_fingerprint"] == fp:
                    obs = {**obs, "classification": "no_change"}
                observations.append(obs)
                target_updates.append(
                    {
                        "dedup_key": dkey or f"{self.config.repo}:pr:{tnum}",
                        "last_revision": wrev,
                        "last_head_sha": pr.head_sha,
                        "last_read_at": now_iso,
                        "canonical_fingerprint": fp,
                    }
                )
            elif tkind == "commit" and isinstance(tsha, str) and tsha:
                for num in self.github.list_prs_for_commit(tsha):
                    pr = self.github.get_pr_bundle(num)
                    obs, fp = self._classify_pr(pr, claims)
                    pr_dkey = f"{self.config.repo}:pr:{num}"
                    prev = store.get_target_state(pr_dkey)
                    if prev is not None and prev["canonical_fingerprint"] == fp:
                        obs = {**obs, "classification": "no_change"}
                    observations.append(obs)
                    target_updates.append(
                        {
                            "dedup_key": pr_dkey,
                            "last_revision": wrev,
                            "last_head_sha": pr.head_sha,
                            "last_read_at": now_iso,
                            "canonical_fingerprint": fp,
                        }
                    )
            elif tkind == "issue" and type(tnum) is int:
                issue = self.github.get_issue(tnum)
                obs, fp = self._classify_issue(issue, claims)
                prev = store.get_target_state(dkey)
                if prev is not None and prev["canonical_fingerprint"] == fp:
                    obs = {**obs, "classification": "no_change"}
                observations.append(obs)
                target_updates.append(
                    {
                        "dedup_key": dkey or f"{self.config.repo}:issue:{tnum}",
                        "last_revision": wrev,
                        "last_head_sha": None,
                        "last_read_at": now_iso,
                        "canonical_fingerprint": fp,
                    }
                )

            new_after_seq = max(before_seq, wseq)
            store.commit_progress(
                expected_after_seq=before_seq,
                after_seq=new_after_seq,
                receiver_generation=rx_gen if isinstance(rx_gen, str) and rx_gen else None,
                target_updates=target_updates,
            )
            return {
                "mode": "shadow",
                "enabled": self.config.enabled,
                "operator": self.config.operator,
                "writes": 0,
                "live_queue_acked": False,
                "observer_cursor": {
                    "before_seq": before_seq,
                    "after_seq": new_after_seq,
                    "cursor_gap": False,
                },
                "sweep_ran": False,
                "api_requests_used": self.github.requests_used,
                "observations": observations,
            }
