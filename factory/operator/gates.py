"""Pure deterministic decision gates for trust, CI, claims, same-SHA supersede, timeboxes, and merge."""

from __future__ import annotations

import datetime as dt
import re
from dataclasses import dataclass, field
from typing import Any, Callable, Iterable

from factory.operator.comments import CommentReconciliation
from factory.operator.config import (
    DEFAULT_EXTENSION_MINUTES,
    DEFAULT_PARKING_LABELS,
    DEFAULT_TIMEBOX_MINUTES,
    DEFAULT_TRUSTED_OWNERS,
    OperatorConfig,
    normalize_owner,
)
from factory.operator.github_client import CheckRecord, IssueRecord, PrBundle
from factory.operator.state import CouncilEvidence, PeerExtension, SharedPrRecord, StallInfo

CLAIM_MARKER_RE = re.compile(r"<!--\s*erwin-claim:([0-9a-f]{40}(?:[0-9a-f]{24})?)\s*-->")
CO_AUTHOR_RE = re.compile(r"(?im)^\s*Co-authored-by:\s*(.+)$")
COST_RISK_RE = re.compile(r"(?im)\*\*Cost-Spike Risk:\*\*\s*`?(none|low|spike-risk)`?")
REQUIRED_COST_DIMENSIONS = (
    "Runtime / Compute",
    "Azure / Cloud",
    "Third-Party APIs",
    "Database / Storage",
    "Egress / Bandwidth",
    "CI / Runners",
)
TERMINAL_CHECK_RUN_PASS = frozenset({"SUCCESS", "NEUTRAL", "SKIPPED"})
TERMINAL_STATUS_PASS = frozenset({"SUCCESS"})


def parse_iso_utc(ts: str) -> dt.datetime:
    s = ts.strip()
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    parsed = dt.datetime.fromisoformat(s)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=dt.timezone.utc)
    return parsed.astimezone(dt.timezone.utc)


def format_iso_utc(value: dt.datetime) -> str:
    return value.astimezone(dt.timezone.utc).isoformat(timespec="seconds")


@dataclass(frozen=True)
class ClaimInfo:
    issue_number: int
    claim_sha: str
    owner_login: str
    active: bool = True


@dataclass(frozen=True)
class TrustDecision:
    status: str  # "TRUSTED" | "SUSPICIOUS_PR" | "HOLD_PR"
    hard_hold: bool
    reasons: tuple[str, ...] = ()
    labels_to_add: tuple[str, ...] = ()
    outsider_comment_ids: tuple[str, ...] = ()


@dataclass(frozen=True)
class IssueTrustDecision:
    status: str  # "ELIGIBLE" | "SUSPICIOUS_ISSUE" | "PARKED" | "CLAIMED" | "SKIP"
    eligible: bool
    reasons: tuple[str, ...] = ()
    labels_to_add: tuple[str, ...] = ()


@dataclass(frozen=True)
class CiDecision:
    passed: bool
    reasons: tuple[str, ...] = ()
    ci_green_at: str | None = None


@dataclass(frozen=True)
class ClaimEligibility:
    writer_owner: str | None
    claim_sha: str | None
    is_factory_claimed: bool
    can_write: bool
    can_merge: bool
    can_peer_review: bool
    reasons: tuple[str, ...] = ()


@dataclass(frozen=True)
class SupersedeDecision:
    can_supersede_approve: bool
    invalidated: bool
    reasons: tuple[str, ...] = ()
    zero_empty_push: bool = False
    zero_repeat_council: bool = False


@dataclass(frozen=True)
class TimeboxDecision:
    expired: bool
    remaining_minutes: float
    action: str  # "continue" | "merge" | "park"
    stall: StallInfo | None = None
    labels_to_add: tuple[str, ...] = ()


@dataclass(frozen=True)
class CostImpactCheck:
    valid: bool
    risk_level: str | None
    auto_merge_allowed: bool
    reasons: tuple[str, ...] = ()


@dataclass(frozen=True)
class DeterministicGateResults:
    risk_classify_passed: bool
    checks_passed: bool
    verify_test_diff_passed: bool
    auto_merge_eligible: bool
    reasons: tuple[str, ...] = ()


@dataclass(frozen=True)
class MergeGateDecision:
    allowed: bool
    reasons: tuple[str, ...] = ()


@dataclass(frozen=True)
class ReviewerSlotSpec:
    slot: str
    agent: str
    model: str
    required_skills: tuple[str, ...] = ()


@dataclass(frozen=True)
class PanelDispatchPlan:
    spec_writer_skills: tuple[str, ...]
    builder_skills: tuple[str, ...]
    core_reviewers: tuple[ReviewerSlotSpec, ...]
    surface_reviewers: tuple[ReviewerSlotSpec, ...]


def extract_claim_sha(pr_body: str) -> str | None:
    match = CLAIM_MARKER_RE.search(pr_body or "")
    return match.group(1) if match else None


def _co_author_is_trusted(line: str, trusted_owners: tuple[str, ...]) -> bool:
    lowered = line.lower()
    for owner in trusted_owners:
        o = owner.lower()
        if o in lowered:
            return True
    return False


def evaluate_trust_and_holds(
    pr: PrBundle,
    trusted_owners: Iterable[str] = DEFAULT_TRUSTED_OWNERS,
    *,
    expected_repo_owner: str = "K0V4C",
) -> TrustDecision:
    """Classify PR trust, external holds, and non-vetoing outsider comments."""
    owners = tuple(o.strip().lstrip("@") for o in trusted_owners if o.strip())
    pr_author = normalize_owner(pr.author, owners)

    # Collect unrelated outsider comments (flagged for visibility; cannot veto owner PRs).
    outsider_comments = tuple(
        c.id for c in pr.comments if normalize_owner(c.author, owners) is None
    )

    if pr_author is None:
        return TrustDecision(
            status="SUSPICIOUS_PR",
            hard_hold=True,
            reasons=("PR author is missing or not a trusted owner",),
            labels_to_add=("suspicious", "factory:needs-human"),
            outsider_comment_ids=outsider_comments,
        )

    hold_reasons: list[str] = []

    if pr.is_cross_repository:
        hold_reasons.append("PR is from a cross-repository fork")
    if pr.head_repository_owner and pr.head_repository_owner.lower() != expected_repo_owner.lower():
        hold_reasons.append(f"headRepositoryOwner {pr.head_repository_owner!r} != {expected_repo_owner!r}")

    if "suspicious" in pr.labels or "external-contribution" in pr.labels:
        hold_reasons.append("PR carries prior external-risk label")

    for issue_num, issue_author in pr.linked_issue_authors.items():
        if normalize_owner(issue_author, owners) is None:
            hold_reasons.append(f"linked closing issue #{issue_num} authored by non-owner {issue_author!r}")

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
            labels_to_add=("factory:needs-human",),
            outsider_comment_ids=outsider_comments,
        )

    return TrustDecision(
        status="TRUSTED",
        hard_hold=False,
        reasons=(),
        labels_to_add=(),
        outsider_comment_ids=outsider_comments,
    )


def evaluate_issue_trust(
    issue: IssueRecord,
    trusted_owners: Iterable[str] = DEFAULT_TRUSTED_OWNERS,
    *,
    active_claimed_issues: Iterable[int] = (),
    parking_labels: Iterable[str] = DEFAULT_PARKING_LABELS,
) -> IssueTrustDecision:
    """Verify issue author before claiming; unlabeled open owner issues are eligible."""
    if issue.is_pull_request or issue.state.upper() != "OPEN":
        return IssueTrustDecision(status="SKIP", eligible=False, reasons=("not an open issue",))

    owners = tuple(o.strip().lstrip("@") for o in trusted_owners if o.strip())
    if normalize_owner(issue.author, owners) is None:
        return IssueTrustDecision(
            status="SUSPICIOUS_ISSUE",
            eligible=False,
            reasons=(f"issue author {issue.author!r} is missing or not a trusted owner",),
            labels_to_add=("suspicious", "factory:needs-human"),
        )

    parked_set = set(parking_labels)
    present_parked = [lbl for lbl in issue.labels if lbl in parked_set]
    if present_parked:
        return IssueTrustDecision(
            status="PARKED",
            eligible=False,
            reasons=(f"issue carries parking/in-progress label(s): {', '.join(present_parked)}",),
        )

    if issue.number in set(active_claimed_issues):
        return IssueTrustDecision(
            status="CLAIMED",
            eligible=False,
            reasons=("issue already has an active remote claim",),
        )

    return IssueTrustDecision(status="ELIGIBLE", eligible=True)


def evaluate_ci_terminal_pass(
    checks: Iterable[CheckRecord],
    head_sha: str,
    required_names: Iterable[str] | None = None,
) -> CiDecision:
    """Strict terminal CI allowlist on pinned headRefOid."""
    head_checks = [c for c in checks if c.head_sha == head_sha]
    if not head_checks:
        return CiDecision(passed=False, reasons=("no CI checks recorded for pinned head SHA",))

    reasons: list[str] = []
    passing_names: set[str] = set()
    latest_completed: str | None = None

    for ch in head_checks:
        if ch.kind == "status_context":
            if (ch.conclusion or "").upper() not in TERMINAL_STATUS_PASS:
                reasons.append(f"status {ch.name!r} is {ch.conclusion!r}")
            else:
                passing_names.add(ch.name)
        else:
            if ch.status.upper() != "COMPLETED":
                reasons.append(f"check {ch.name!r} is non-terminal ({ch.status})")
            elif (ch.conclusion or "").upper() not in TERMINAL_CHECK_RUN_PASS:
                reasons.append(f"check {ch.name!r} concluded {ch.conclusion!r}")
            else:
                passing_names.add(ch.name)
        if ch.completed_at and (latest_completed is None or ch.completed_at > latest_completed):
            latest_completed = ch.completed_at

    if required_names:
        missing = sorted(set(required_names) - passing_names)
        if missing:
            reasons.append(f"missing required passing check(s): {', '.join(missing)}")

    return CiDecision(passed=len(reasons) == 0, reasons=tuple(reasons), ci_green_at=latest_completed if not reasons else None)


def evaluate_claim_and_peer_eligibility(
    pr: PrBundle,
    claims: dict[int, ClaimInfo],
    me: str,
    peer: str,
    *,
    trust: TrustDecision | None = None,
    ci: CiDecision | None = None,
    trusted_owners: Iterable[str] = DEFAULT_TRUSTED_OWNERS,
) -> ClaimEligibility:
    """Factory claim protects writer from non-claimant writes/merges while allowing read-only peer review."""
    owners = tuple(o.strip().lstrip("@") for o in trusted_owners if o.strip())
    trust_res = trust or evaluate_trust_and_holds(pr, owners)
    ci_res = ci or evaluate_ci_terminal_pass(
        pr.checks, pr.head_sha, required_names=pr.required_check_names or None
    )
    body_claim_sha = extract_claim_sha(pr.body)

    matched_claim: ClaimInfo | None = None
    for issue_num in pr.linked_issue_numbers:
        c = claims.get(issue_num)
        if c and c.active:
            matched_claim = c
            break
    if matched_claim is None and body_claim_sha:
        for c in claims.values():
            if c.active and c.claim_sha == body_claim_sha:
                matched_claim = c
                break

    if matched_claim is not None:
        writer_owner = normalize_owner(matched_claim.owner_login, owners)
        is_factory_claimed = True
        claim_sha = matched_claim.claim_sha
    else:
        writer_owner = normalize_owner(pr.author, owners)
        is_factory_claimed = False
        claim_sha = body_claim_sha

    reasons: list[str] = []
    if trust_res.hard_hold:
        reasons.extend(trust_res.reasons)
    if writer_owner is None:
        reasons.append("unverifiable writer ownership")

    can_write = (not trust_res.hard_hold) and writer_owner == me
    can_merge = can_write and not pr.is_draft

    # Non-claimant peer may perform verified read-only peer review on green CI even on factory-claimed PRs.
    can_peer_review = (
        (not trust_res.hard_hold)
        and (not pr.is_draft)
        and (not pr.is_cross_repository)
        and writer_owner == peer
        and ci_res.passed
    )
    if writer_owner == me:
        reasons.append("cannot peer-review own PR")
    elif not ci_res.passed:
        reasons.extend(ci_res.reasons)
    elif pr.is_draft:
        reasons.append("PR is draft")

    return ClaimEligibility(
        writer_owner=writer_owner,
        claim_sha=claim_sha,
        is_factory_claimed=is_factory_claimed,
        can_write=can_write,
        can_merge=can_merge,
        can_peer_review=can_peer_review,
        reasons=tuple(reasons),
    )


def evaluate_same_sha_supersede(
    pr: PrBundle,
    shared_record: SharedPrRecord | None,
    reconciliation: CommentReconciliation,
    ci: CiDecision,
    question_eval: Callable[[PrBundle, CouncilEvidence, CommentReconciliation], bool],
) -> SupersedeDecision:
    """Allow PEER to supersede prior review -> APPROVE on exact same (base_ref, base_sha, head_sha)."""
    if shared_record is None or shared_record.council_evidence is None:
        return SupersedeDecision(
            can_supersede_approve=False,
            invalidated=False,
            reasons=("no recorded council_evidence",),
        )

    ev = shared_record.council_evidence
    if (ev.base_ref, ev.base_sha, ev.head_sha) != (pr.base_ref, pr.base_sha, pr.head_sha):
        return SupersedeDecision(
            can_supersede_approve=False,
            invalidated=True,
            reasons=("head_sha or base_sha changed; prior council evidence invalidated",),
        )

    if not ci.passed:
        return SupersedeDecision(
            can_supersede_approve=False,
            invalidated=False,
            reasons=("CI is not green on pinned head_sha",),
        )

    if ev.verdict != "PASS" or ev.required_edits or ev.human_gates:
        return SupersedeDecision(
            can_supersede_approve=False,
            invalidated=False,
            reasons=("recorded council evidence did not pass cleanly without required edits or human gates",),
        )

    if not ev.open_required_question_ids:
        return SupersedeDecision(
            can_supersede_approve=False,
            invalidated=False,
            reasons=("no open required questions to supersede",),
        )

    missing_answers = [
        qid for qid in ev.open_required_question_ids if qid not in reconciliation.answered_target_ids
    ]
    if missing_answers:
        return SupersedeDecision(
            can_supersede_approve=False,
            invalidated=False,
            reasons=(f"unanswered required question(s): {', '.join(missing_answers)}",),
        )

    if not question_eval(pr, ev, reconciliation):
        return SupersedeDecision(
            can_supersede_approve=False,
            invalidated=False,
            reasons=("question evaluator did not accept the answer as resolving open required questions",),
        )

    return SupersedeDecision(
        can_supersede_approve=True,
        invalidated=False,
        reasons=("all open required questions resolved on unchanged SHA with valid council evidence",),
        zero_empty_push=True,
        zero_repeat_council=True,
    )


def compute_initial_deadline(
    admitted_at: str,
    size_class: str,
    timebox_minutes: dict[str, int] | None = None,
) -> str:
    table = timebox_minutes or DEFAULT_TIMEBOX_MINUTES
    if size_class not in table:
        raise ValueError(f"Unknown size_class {size_class!r}; expected one of {sorted(table)}")
    start = parse_iso_utc(admitted_at)
    return format_iso_utc(start + dt.timedelta(minutes=table[size_class]))


def grant_peer_extension(
    record: SharedPrRecord,
    grantor: str,
    now: dt.datetime,
    progress_evidence: str,
    *,
    extension_minutes: dict[str, int] | None = None,
    trusted_owners: Iterable[str] = DEFAULT_TRUSTED_OWNERS,
) -> tuple[SharedPrRecord | None, str | None, bool]:
    """Grant at most ONE independent peer extension with demonstrated progress.

    Returns (updated_record_or_None, error_reason_or_None, needs_human).
    """
    owners = tuple(o.strip().lstrip("@") for o in trusted_owners if o.strip())
    canonical_grantor = normalize_owner(grantor, owners)
    if canonical_grantor is None:
        return (None, "grantor is not a trusted owner", True)
    if canonical_grantor == normalize_owner(record.writer_owner, owners):
        return (None, "writer cannot self-grant a timebox extension", False)
    if record.peer_extension is not None:
        return (None, "single peer extension already used; human owner sign-off required", True)
    if not progress_evidence or not progress_evidence.strip():
        return (None, "demonstrated progress evidence is required for a peer extension", False)

    table = extension_minutes or DEFAULT_EXTENSION_MINUTES
    if record.size_class not in table:
        return (None, f"unknown size_class {record.size_class!r}", True)

    add_mins = table[record.size_class]
    new_deadline = format_iso_utc(parse_iso_utc(record.deadline_at) + dt.timedelta(minutes=add_mins))
    ext = PeerExtension(
        granted_by=canonical_grantor,
        granted_at=format_iso_utc(now),
        minutes=add_mins,
        progress_evidence=progress_evidence.strip(),
    )
    updated = SharedPrRecord(
        pr_number=record.pr_number,
        writer_owner=record.writer_owner,
        size_class=record.size_class,
        admitted_at=record.admitted_at,
        deadline_at=new_deadline,
        claim_sha=record.claim_sha,
        issue_number=record.issue_number,
        peer_extension=ext,
        council_evidence=record.council_evidence,
        stall=record.stall,
        merge_intent=record.merge_intent,
        schema_version=record.schema_version,
    )
    return (updated, None, False)


def evaluate_timebox(
    record: SharedPrRecord,
    now: dt.datetime,
    merge_gates_pass: bool,
    *,
    blocked_label: str = "status:blocked",
    stall_category: str = "timebox_expired",
    next_action: str = "propose recovery or smaller follow-up slice",
) -> TimeboxDecision:
    """Evaluate admission-anchored deadline (never reset on push/restart)."""
    deadline = parse_iso_utc(record.deadline_at)
    now_utc = now.astimezone(dt.timezone.utc)
    remaining = (deadline - now_utc).total_seconds() / 60.0

    if now_utc < deadline:
        return TimeboxDecision(expired=False, remaining_minutes=remaining, action="continue")

    if merge_gates_pass:
        return TimeboxDecision(expired=True, remaining_minutes=remaining, action="merge")

    stall = StallInfo(
        blocked_since=format_iso_utc(now_utc),
        reason=f"Admission timebox expired ({record.size_class}); merge gates not satisfied",
        category=stall_category,
        next_action=next_action,
        responsible_party=record.writer_owner,
    )
    return TimeboxDecision(
        expired=True,
        remaining_minutes=remaining,
        action="park",
        stall=stall,
        labels_to_add=(blocked_label,),
    )


def parse_cost_impact(pr_body: str) -> CostImpactCheck:
    """Validate single Cost-Spike Risk declaration and all 6 required operational dimensions."""
    body = pr_body or ""
    if "## Cost Impact" not in body:
        return CostImpactCheck(
            valid=False,
            risk_level=None,
            auto_merge_allowed=False,
            reasons=("missing '## Cost Impact' section",),
        )

    matches = COST_RISK_RE.findall(body)
    if len(matches) != 1:
        return CostImpactCheck(
            valid=False,
            risk_level=None,
            auto_merge_allowed=False,
            reasons=(f"expected exactly 1 Cost-Spike Risk declaration, found {len(matches)}",),
        )

    risk_level = matches[0].lower()
    missing_dims: list[str] = []
    for dim in REQUIRED_COST_DIMENSIONS:
        pattern = re.compile(rf"(?im)\*\*{re.escape(dim)}:\*\*\s*(\S.+)")
        if not pattern.search(body):
            missing_dims.append(dim)

    if missing_dims:
        return CostImpactCheck(
            valid=False,
            risk_level=risk_level,
            auto_merge_allowed=False,
            reasons=(f"missing or blank Cost Impact dimension(s): {', '.join(missing_dims)}",),
        )

    if risk_level == "spike-risk":
        return CostImpactCheck(
            valid=True,
            risk_level=risk_level,
            auto_merge_allowed=False,
            reasons=("Cost-Spike Risk is spike-risk; automatic merge prohibited",),
        )

    return CostImpactCheck(valid=True, risk_level=risk_level, auto_merge_allowed=True)


def evaluate_merge_gate(
    pr: PrBundle,
    shared_record: SharedPrRecord | None,
    gate_results: DeterministicGateResults,
    me: str,
    peer: str,
    claims: dict[int, ClaimInfo],
    reconciliation: CommentReconciliation,
    *,
    trust: TrustDecision | None = None,
    ci: CiDecision | None = None,
    trusted_owners: Iterable[str] = DEFAULT_TRUSTED_OWNERS,
) -> MergeGateDecision:
    """Live revalidation of all 8 merge gate requirements (a)-(h)."""
    owners = tuple(o.strip().lstrip("@") for o in trusted_owners if o.strip())
    trust_res = trust or evaluate_trust_and_holds(pr, owners)
    ci_res = ci or evaluate_ci_terminal_pass(
        pr.checks, pr.head_sha, required_names=pr.required_check_names or None
    )
    claim_res = evaluate_claim_and_peer_eligibility(
        pr, claims, me, peer, trust=trust_res, ci=ci_res, trusted_owners=owners
    )
    cost_res = parse_cost_impact(pr.body)

    reasons: list[str] = []

    # (a) Active ownership / claimant-only
    if not claim_res.can_merge:
        reasons.append(f"claimant-only merge check failed (writer_owner={claim_res.writer_owner!r}, me={me!r})")

    # (b) Exact baseRefName + base_sha + headRefOid
    if not pr.base_ref or not pr.base_sha or not pr.head_sha:
        reasons.append("missing base_ref, base_sha, or head_sha")
    if shared_record and shared_record.council_evidence:
        ev = shared_record.council_evidence
        if (ev.base_ref, ev.base_sha, ev.head_sha) != (pr.base_ref, pr.base_sha, pr.head_sha):
            reasons.append("shared council_evidence base/head SHA does not match live PR")
        if ev.human_gates:
            reasons.append(f"human-only gate(s) present: {', '.join(ev.human_gates)}")

    # (c) Canonical strict terminal CI allowlist on pinned headRefOid
    if not ci_res.passed:
        reasons.extend(ci_res.reasons)

    # (d) Exact-head PEER APPROVED review (latest decisive review from peer on head_sha) + GraphQL reviewDecision
    if pr.review_decision and pr.review_decision.upper() != "APPROVED":
        reasons.append(f"GraphQL reviewDecision is {pr.review_decision!r}, not APPROVED")
    peer_reviews_on_head = [
        r for r in pr.reviews
        if normalize_owner(r.author, owners) == peer and r.commit_id == pr.head_sha
        and r.state in {"APPROVED", "CHANGES_REQUESTED"}
    ]
    peer_reviews_on_head.sort(key=lambda r: r.submitted_at)
    if not peer_reviews_on_head or peer_reviews_on_head[-1].state != "APPROVED":
        reasons.append(f"missing exact-head APPROVED review from peer {peer!r} on {pr.head_sha[:8]}")
    latest_approval_ts = peer_reviews_on_head[-1].submitted_at if peer_reviews_on_head else ""

    # (e) Zero active change requests, unresolved blocking threads, required questions, or post-approval questions
    for owner in owners:
        owner_decisive = [
            r for r in pr.reviews
            if normalize_owner(r.author, owners) == owner and r.state in {"APPROVED", "CHANGES_REQUESTED"}
        ]
        owner_decisive.sort(key=lambda r: r.submitted_at)
        if owner_decisive and owner_decisive[-1].state == "CHANGES_REQUESTED":
            reasons.append(f"active CHANGES_REQUESTED from {owner}")

    unresolved_threads = [t.id for t in pr.review_threads if not t.is_resolved]
    if unresolved_threads:
        reasons.append(f"unresolved review thread(s): {len(unresolved_threads)}")

    if reconciliation.open_blocker_ids:
        reasons.append(f"open blocking comment/question(s): {len(reconciliation.open_blocker_ids)}")

    # Post-approval peer questions block merge even when an earlier approval exists on head_sha.
    if latest_approval_ts:
        for target in reconciliation.targets:
            if target.author == peer and target.created_at > latest_approval_ts and not target.answered:
                reasons.append("unanswered post-approval peer comment/question")
                break

    # (f) Deterministic trusted risk-classify, checks.sh, verify-test-diff, auto_merge_eligible
    if not gate_results.risk_classify_passed:
        reasons.append("risk-classify did not pass")
    if not gate_results.checks_passed:
        reasons.append("checks.sh did not pass")
    if not gate_results.verify_test_diff_passed:
        reasons.append("verify-test-diff did not pass")
    if not gate_results.auto_merge_eligible:
        reasons.append("PR is not auto_merge_eligible")

    # (g) Valid Cost-Spike Risk: none | low with required dimensions
    if not cost_res.auto_merge_allowed:
        reasons.extend(cost_res.reasons)

    # (h) Zero external/fork holds, MERGEABLE, CLEAN
    if trust_res.hard_hold:
        reasons.extend(trust_res.reasons)
    if pr.mergeable.upper() != "MERGEABLE":
        reasons.append(f"PR mergeable={pr.mergeable!r}")
    if pr.merge_state_status.upper() != "CLEAN":
        reasons.append(f"PR mergeStateStatus={pr.merge_state_status!r}")

    return MergeGateDecision(allowed=len(reasons) == 0, reasons=tuple(reasons))


def build_panel_dispatch_plan(
    cfg: OperatorConfig | dict[str, Any],
    surfaces: Iterable[str] = (),
) -> PanelDispatchPlan:
    """Build mandatory /ponytail + 4-reviewer-plus-specialist plan; fail closed if any slot is omitted."""
    raw = cfg.raw_factory_config if isinstance(cfg, OperatorConfig) else cfg
    panel = raw.get("review_panel")
    if not isinstance(panel, dict):
        raise ValueError("Missing review_panel configuration; refusing to dispatch incomplete council.")

    # Exactly 4 core slots: gemini (Neon + /ponytail-review), sol, haiku, and terra/argon.
    fourth_key = "terra" if "terra" in panel else ("argon" if "argon" in panel else None)
    required_keys = ("gemini", "sol", "haiku", fourth_key)
    if fourth_key is None:
        raise ValueError("Missing 4th core reviewer slot ('terra' or 'argon') in review_panel.")

    core_specs: list[ReviewerSlotSpec] = []
    for key in required_keys:
        assert key is not None
        slot_cfg = panel.get(key)
        if not isinstance(slot_cfg, dict) or not slot_cfg.get("model"):
            raise ValueError(f"Required core reviewer slot {key!r} is missing or has no model.")
        skills = ("ponytail-review",) if key == "gemini" else ()
        core_specs.append(
            ReviewerSlotSpec(
                slot=key,
                agent=str(slot_cfg.get("agent") or "reviewer-code"),
                model=str(slot_cfg["model"]),
                required_skills=skills,
            )
        )

    if len(core_specs) != 4:
        raise ValueError(f"Core review panel must contain exactly 4 reviewers, got {len(core_specs)}.")

    surface_cfg = raw.get("surface_reviewers", {}) if isinstance(raw.get("surface_reviewers"), dict) else {}
    surface_specs: list[ReviewerSlotSpec] = []
    for surface in sorted(set(s.strip().lower() for s in surfaces if s.strip())):
        if surface == "ui":
            ui_map = surface_cfg.get("ui")
            if not isinstance(ui_map, dict) or not ui_map.get("ui") or not ui_map.get("ux"):
                raise ValueError("Missing required 'ui' and 'ux' specialist models for ui surface.")
            surface_specs.append(ReviewerSlotSpec(slot="ui", agent="reviewer-ui", model=str(ui_map["ui"])))
            surface_specs.append(ReviewerSlotSpec(slot="ux", agent="reviewer-ux", model=str(ui_map["ux"])))
        elif surface == "security":
            sec_map = surface_cfg.get("security")
            if not isinstance(sec_map, dict) or not sec_map.get("security"):
                raise ValueError("Missing required 'security' specialist model for security surface.")
            surface_specs.append(
                ReviewerSlotSpec(slot="security", agent="reviewer-security", model=str(sec_map["security"]))
            )

    return PanelDispatchPlan(
        spec_writer_skills=("ponytail",),
        builder_skills=("ponytail",),
        core_reviewers=tuple(core_specs),
        surface_reviewers=tuple(surface_specs),
    )


def validate_formal_council_result(
    plan: PanelDispatchPlan,
    result: dict[str, Any],
) -> tuple[bool, str, tuple[str, ...], tuple[str, ...], tuple[str, ...], tuple[str, ...]]:
    """Fail-closed validation of formal council results across all required core + surface slots.

    Returns (ok, review_event, required_edits, open_required_question_ids, human_gates, reasons).
    """
    if not isinstance(result, dict):
        return (False, "COMMENT", (), (), (), ("council result must be a JSON object",))

    slot_results = result.get("reviewers")
    if not isinstance(slot_results, dict):
        return (False, "COMMENT", (), (), (), ("council result missing 'reviewers' mapping",))

    required_slots = [r.slot for r in (*plan.core_reviewers, *plan.surface_reviewers)]
    missing = [s for s in required_slots if s not in slot_results]
    if missing:
        return (False, "COMMENT", (), (), (), (f"missing required reviewer verdict(s): {', '.join(missing)}",))

    valid_verdicts = {"PASS", "APPROVE", "COMMENT", "REQUEST_CHANGES", "FAIL"}
    reasons: list[str] = []
    any_fail = False
    for slot in required_slots:
        entry = slot_results.get(slot)
        if not isinstance(entry, dict):
            reasons.append(f"malformed verdict for slot {slot!r}")
            continue
        verdict = str(entry.get("verdict") or "").upper()
        if verdict not in valid_verdicts:
            reasons.append(f"invalid verdict {verdict!r} for slot {slot!r}")
        elif verdict in {"FAIL", "REQUEST_CHANGES"}:
            any_fail = True

    if reasons:
        return (False, "COMMENT", (), (), (), tuple(reasons))

    req_edits = tuple(str(x).strip() for x in (result.get("required_edits") or ()) if str(x).strip())
    open_qs = tuple(str(x).strip() for x in (result.get("open_required_question_ids") or ()) if str(x).strip())
    human_gates = tuple(str(x).strip() for x in (result.get("human_gates") or ()) if str(x).strip())

    # Event discipline: REQUEST_CHANGES ONLY for concrete required edits; questions/human gates use COMMENT.
    if req_edits:
        event = "REQUEST_CHANGES"
    elif any_fail or open_qs or human_gates:
        event = "COMMENT"
    else:
        event = "APPROVE"

    return (True, event, req_edits, open_qs, human_gates, ())
