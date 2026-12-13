"""Phone-first operator comment rendering, guardrails, and reply reconciliation."""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field
from typing import Any, Iterable

from factory.operator.config import DEFAULT_TRUSTED_OWNERS, normalize_owner
from factory.operator.github_client import PrBundle

TARGET_ID_RE = re.compile(r"^[A-Za-z0-9_+/=-]{3,128}$")
HIDDEN_MARKER_RE = re.compile(
    r"(?m)^ {0,3}<!--\s*erwin:\s*Re:\s*([A-Za-z0-9_+/=-]{3,128}(?:\s*,\s*[A-Za-z0-9_+/=-]{3,128})*)\s*-->[ \t]*$"
)
LEGACY_MARKER_RE = re.compile(
    r"(?m)^ {0,3}Re:[ \t]+([A-Za-z0-9_+/=-]{3,128})(?=$|[\s—–:;,.)\]!])"
)

FORBIDDEN_PROSE_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("modern GitHub GraphQL node ID", re.compile(r"\b(?:IC|PRR|PRRT|PRRC)_[A-Za-z0-9_-]{4,}\b")),
    ("legacy GitHub GraphQL node ID", re.compile(r"\b(?:MDE|MDI|MDQ)[A-Za-z0-9+/]{12,}={0,2}\b")),
    ("visible Re: line prefix", re.compile(r"(?m)^\s*Re:\s*[A-Za-z0-9_+/=-]+")),
    (
        "inline visible Re: opaque ID",
        re.compile(r"(?i)\bRe:\s*(?:IC|PRR|PRRT|PRRC|MDE|MDI|MDQ|\d{6,})[A-Za-z0-9_+/=-]*"),
    ),
    ("full 40- or 64-char SHA", re.compile(r"\b[0-9a-f]{40}(?:[0-9a-f]{24})?\b")),
    ("internal job ID", re.compile(r"\bissue-\d+-[0-9a-f]{16,}\b")),
    (
        "internal UUID",
        re.compile(r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b"),
    ),
    ("internal work_id", re.compile(r"\b[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+#\d+:comment:\d+\b")),
)

# Affirmative approval phrases that are untrue unless structured evidence proves approval.
_AFFIRMATIVE_APPROVAL_RE = re.compile(
    r"(?i)(?<!not\s)(?<!isn't\s)(?<!is not\s)(?<!never\s)(?<!un)\b"
    r"(?:is\s+approved|has\s+been\s+approved|approved\s+this\s+(?:pr|pull\s+request|commit)|lgtm[,!\s]+approved)\b"
)

_FENCE_OPEN_RE = re.compile(r"^ {0,3}(`{3,}|~{3,})(.*)$")
_FENCE_CLOSE_RE = re.compile(r"^ {0,3}(`{3,}|~{3,})[ \t]*$")
_BLOCKQUOTE_OPEN_RE = re.compile(r"^ {0,3}>")
_INDENTED_CODE_RE = re.compile(r"^(?: {4,}|\t)")
_BACKTICK_RUN_RE = re.compile(r"`+")
_PARA_BREAK_RE = re.compile(r"(\n[ \t]*\n)")


@dataclass(frozen=True)
class OperatorComment:
    lead: str
    maintainer: str
    required_edits: tuple[str, ...] = ()
    optional_suggestions: tuple[str, ...] = ()
    next_actor: str | None = None
    next_action: str | None = None
    reply_target_ids: tuple[str, ...] = ()
    is_inline_reply: bool = False
    verified_approval_state: str | None = None  # "approved" | "prior_approved" | "not_approved" | "pending" | None


def _strip_paragraph_code_spans(para: str) -> str:
    """Linear-time O(n) CommonMark code-span stripper for one paragraph (no per-tick rescan)."""
    runs = [(m.start(), m.end(), m.end() - m.start()) for m in _BACKTICK_RUN_RE.finditer(para)]
    if len(runs) < 2:
        return para

    by_len: dict[int, list[int]] = {}
    for idx, (_, _, length) in enumerate(runs):
        by_len.setdefault(length, []).append(idx)
    ptrs = {length: 0 for length in by_len}

    out: list[str] = []
    pos = 0
    idx = 0
    total = len(runs)
    while idx < total:
        start, end, length = runs[idx]
        if start > pos:
            out.append(para[pos:start])
        indices = by_len[length]
        p = ptrs[length]
        while p < len(indices) and indices[p] <= idx:
            p += 1
        ptrs[length] = p
        if p < len(indices):
            close_idx = indices[p]
            pos = runs[close_idx][1]
            idx = close_idx + 1
        else:
            out.append(para[start:end])
            pos = end
            idx += 1
    if pos < len(para):
        out.append(para[pos:])
    return "".join(out)


def strip_non_authoritative_markdown(body: str) -> str:
    """Normalize CRLF and strip fenced blocks (matching char/len or EOF), indented code, blockquotes, and code spans."""
    normalized = body.replace("\r\n", "\n").replace("\r", "\n")
    kept_lines: list[str] = []
    fence_char: str | None = None
    fence_len = 0

    for line in normalized.split("\n"):
        if fence_char is not None:
            close_m = _FENCE_CLOSE_RE.match(line)
            if close_m and close_m.group(1)[0] == fence_char and len(close_m.group(1)) >= fence_len:
                fence_char = None
                fence_len = 0
            continue

        open_m = _FENCE_OPEN_RE.match(line)
        if open_m:
            marker, info = open_m.group(1), open_m.group(2)
            # CommonMark: backtick fence info strings cannot contain backticks (otherwise it is an inline code span).
            if marker[0] == "~" or "`" not in info:
                fence_char = marker[0]
                fence_len = len(marker)
                continue

        if _BLOCKQUOTE_OPEN_RE.match(line) or _INDENTED_CODE_RE.match(line):
            continue
        kept_lines.append(line)

    joined = "\n".join(kept_lines)
    parts = _PARA_BREAK_RE.split(joined)
    return "".join(
        part if i % 2 == 1 else _strip_paragraph_code_spans(part)
        for i, part in enumerate(parts)
    )


def extract_reply_targets(raw_body: str) -> list[str]:
    """Extract hidden <!-- erwin: Re: ... --> and legacy visible Re: <id> targets."""
    if not raw_body:
        return []
    cleaned = strip_non_authoritative_markdown(raw_body)
    found: list[str] = []
    seen: set[str] = set()

    for match in HIDDEN_MARKER_RE.finditer(cleaned):
        for raw_id in match.group(1).split(","):
            target_id = raw_id.strip()
            if TARGET_ID_RE.fullmatch(target_id) and target_id not in seen:
                seen.add(target_id)
                found.append(target_id)

    for match in LEGACY_MARKER_RE.finditer(cleaned):
        target_id = match.group(1).strip()
        if TARGET_ID_RE.fullmatch(target_id) and target_id not in seen:
            seen.add(target_id)
            found.append(target_id)

    return found


def _validate_prose(prose: str, verified_approval_state: str | None) -> None:
    for label, pattern in FORBIDDEN_PROSE_PATTERNS:
        match = pattern.search(prose)
        if match:
            raise ValueError(f"Operator comment prose contains forbidden {label}: {match.group(0)!r}")

    if verified_approval_state not in {"approved", "prior_approved", None}:
        if _AFFIRMATIVE_APPROVAL_RE.search(prose):
            raise ValueError(
                f"Truth-in-status violation: prose claims approval while verified_approval_state={verified_approval_state!r}"
            )


def render_operator_comment(spec: OperatorComment) -> str:
    """Render a phone-first operator comment with deterministic guardrails and hidden marker."""
    lead = spec.lead.strip()
    if not lead:
        raise ValueError("OperatorComment.lead must be non-empty.")

    maintainer = spec.maintainer.strip().lstrip("@")
    if not maintainer:
        raise ValueError("OperatorComment.maintainer must be non-empty.")

    if spec.is_inline_reply and spec.reply_target_ids:
        raise ValueError("Inline replies must not append top-level hidden Re: markers.")

    sections: list[str] = [lead]

    if spec.required_edits:
        bullets = "\n".join(f"- {item.strip()}" for item in spec.required_edits if item.strip())
        if bullets:
            sections.append(f"**Required edits:**\n{bullets}")

    if spec.optional_suggestions:
        bullets = "\n".join(f"- {item.strip()}" for item in spec.optional_suggestions if item.strip())
        if bullets:
            sections.append(f"**Optional suggestions:**\n{bullets}")

    if spec.next_actor or spec.next_action:
        if not (spec.next_actor and spec.next_action):
            raise ValueError("Both next_actor and next_action are required when specifying a handoff.")
        sections.append(f"**Next:** {spec.next_actor.strip()} {spec.next_action.strip()}")

    sections.append(f"*Posted by an AI agent on behalf of @{maintainer}.*")
    prose = "\n\n".join(sections)

    _validate_prose(prose, spec.verified_approval_state)

    if spec.reply_target_ids:
        cleaned_ids: list[str] = []
        for raw_id in spec.reply_target_ids:
            tid = raw_id.strip()
            if not TARGET_ID_RE.fullmatch(tid):
                raise ValueError(f"Invalid reply target ID: {raw_id!r}")
            cleaned_ids.append(tid)
        unique_sorted = sorted(set(cleaned_ids))
        marker = f"<!-- erwin: Re: {', '.join(unique_sorted)} -->"
        return f"{prose}\n\n{marker}"

    return prose


@dataclass(frozen=True)
class ReconciledTarget:
    target_id: str
    kind: str  # "comment" | "review" | "thread"
    author: str
    created_at: str
    answered: bool
    answered_by_id: str | None = None
    root_comment_database_id: int | None = None
    blocker_status: str = "none"  # "none" | "open_blocker" | "awaiting_peer_acceptance"


@dataclass(frozen=True)
class CommentReconciliation:
    expected_responder: str
    targets: tuple[ReconciledTarget, ...] = ()
    answered_target_ids: frozenset[str] = field(default_factory=frozenset)
    unanswered_target_ids: frozenset[str] = field(default_factory=frozenset)
    awaiting_peer_acceptance_ids: frozenset[str] = field(default_factory=frozenset)
    open_blocker_ids: frozenset[str] = field(default_factory=frozenset)


def _is_required_question(body: str) -> bool:
    lowered = strip_non_authoritative_markdown(body).lower()
    return "required question" in lowered or ("?" in lowered and "optional suggestion" not in lowered)


def reconcile_comment_targets(
    pr: PrBundle,
    expected_responder: str,
    trusted_owners: Iterable[str] = DEFAULT_TRUSTED_OWNERS,
) -> CommentReconciliation:
    """Reconcile answered vs unanswered peer comments, reviews, and inline threads."""
    owners = tuple(o.strip().lstrip("@") for o in trusted_owners if o.strip())
    responder = normalize_owner(expected_responder, owners)
    if responder is None:
        raise ValueError(f"expected_responder {expected_responder!r} is not a trusted owner")

    # Collect valid top-level replies authored strictly by expected_responder.
    responder_top_replies: list[tuple[str, str, list[str]]] = []
    for c in pr.comments:
        if normalize_owner(c.author, owners) == responder:
            targets = extract_reply_targets(c.body)
            if targets:
                responder_top_replies.append((c.id, c.created_at, targets))
    for r in pr.reviews:
        if normalize_owner(r.author, owners) == responder and r.body:
            targets = extract_reply_targets(r.body)
            if targets:
                responder_top_replies.append((r.id, r.submitted_at, targets))

    reconciled: list[ReconciledTarget] = []

    # 1. Top-level trusted peer comments
    for c in pr.comments:
        c_owner = normalize_owner(c.author, owners)
        if c_owner is None or c_owner == responder:
            continue
        matched_reply_id: str | None = None
        for reply_id, reply_ts, reply_targets in responder_top_replies:
            if reply_id != c.id and reply_ts > c.created_at and c.id in reply_targets:
                matched_reply_id = reply_id
                break
        is_blocker = _is_required_question(c.body)
        blocker_status = (
            "awaiting_peer_acceptance"
            if (is_blocker and matched_reply_id)
            else ("open_blocker" if is_blocker else "none")
        )
        reconciled.append(
            ReconciledTarget(
                target_id=c.id,
                kind="comment",
                author=c_owner,
                created_at=c.created_at,
                answered=matched_reply_id is not None,
                answered_by_id=matched_reply_id,
                blocker_status=blocker_status,
            )
        )

    # 2. Top-level trusted peer reviews with body or CHANGES_REQUESTED
    for r in pr.reviews:
        r_owner = normalize_owner(r.author, owners)
        if r_owner is None or r_owner == responder:
            continue
        if not r.body.strip() and r.state != "CHANGES_REQUESTED":
            continue
        matched_reply_id = None
        for reply_id, reply_ts, reply_targets in responder_top_replies:
            if reply_id != r.id and reply_ts > r.submitted_at and r.id in reply_targets:
                matched_reply_id = reply_id
                break
        is_blocker = r.state == "CHANGES_REQUESTED" or _is_required_question(r.body)
        blocker_status = (
            "awaiting_peer_acceptance"
            if (is_blocker and matched_reply_id)
            else ("open_blocker" if is_blocker else "none")
        )
        reconciled.append(
            ReconciledTarget(
                target_id=r.id,
                kind="review",
                author=r_owner,
                created_at=r.submitted_at,
                answered=matched_reply_id is not None,
                answered_by_id=matched_reply_id,
                blocker_status=blocker_status,
            )
        )

    # 3. Inline review threads (replied via root comment databaseId)
    for thread in pr.review_threads:
        if not thread.comments:
            continue
        root_db_id = thread.comments[0].database_id
        latest_peer_idx = -1
        latest_peer_ts = ""
        latest_peer_owner: str | None = None
        for idx, tc in enumerate(thread.comments):
            tc_owner = normalize_owner(tc.author, owners)
            if tc_owner is not None and tc_owner != responder:
                latest_peer_idx = idx
                latest_peer_ts = tc.created_at
                latest_peer_owner = tc_owner
        if latest_peer_idx < 0 or latest_peer_owner is None:
            continue

        matched_reply_id = None
        for idx, tc in enumerate(thread.comments):
            if normalize_owner(tc.author, owners) == responder:
                if idx > latest_peer_idx or tc.created_at > latest_peer_ts:
                    matched_reply_id = tc.id
                    break

        is_blocker = not thread.is_resolved
        blocker_status = (
            "awaiting_peer_acceptance"
            if (is_blocker and matched_reply_id)
            else ("open_blocker" if is_blocker else "none")
        )
        reconciled.append(
            ReconciledTarget(
                target_id=thread.id,
                kind="thread",
                author=latest_peer_owner,
                created_at=latest_peer_ts,
                answered=matched_reply_id is not None,
                answered_by_id=matched_reply_id,
                root_comment_database_id=root_db_id,
                blocker_status=blocker_status,
            )
        )

    answered = frozenset(t.target_id for t in reconciled if t.answered)
    unanswered = frozenset(t.target_id for t in reconciled if not t.answered)
    awaiting = frozenset(t.target_id for t in reconciled if t.blocker_status == "awaiting_peer_acceptance")
    open_blockers = frozenset(t.target_id for t in reconciled if t.blocker_status == "open_blocker")

    return CommentReconciliation(
        expected_responder=responder,
        targets=tuple(reconciled),
        answered_target_ids=answered,
        unanswered_target_ids=unanswered,
        awaiting_peer_acceptance_ids=awaiting,
        open_blocker_ids=open_blockers,
    )


def material_status_fingerprint(status: dict[str, Any]) -> str:
    """Deterministic hash of material status excluding round counts, claim mechanics, and heartbeats."""
    ignored_keys = {"round", "rounds", "claim_sha", "claim_ref", "heartbeat_at", "checked_at", "poll_count"}
    filtered = {k: v for k, v in sorted(status.items()) if k not in ignored_keys}
    canonical = json.dumps(filtered, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:24]
