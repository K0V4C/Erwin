"""Pure coordination decisions. Canonical read policy stays in the observer."""

import hashlib
import json
import re
from dataclasses import asdict, replace
from datetime import datetime

from .comments import extract_reply_targets, reconcile_comment_targets, strip_non_authoritative_markdown
from .config import normalize_owner, resolve_me_and_peer
from .github_client import OID_RE
from .observer import CLAIM_MARKER_RE, evaluate_ci_terminal_pass, evaluate_trust_and_holds, parse_cost_impact
from .state import SharedPrRecord


MINUTES = {"small": 60, "medium": 150, "large": 240}
EXTENSION = {"small": 15, "medium": 30, "large": 60}
HOLDS = frozenset({"factory:needs-human", "factory:parked", "status:blocked"})


def pin(pr):
    return [pr.base_ref, pr.base_sha, pr.head_sha]


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def ownership(pr, claims, verify_claim):
    """Never infer the claimant from the marker, branch name, or PR creator."""
    if (pr.state != "OPEN" or pr.merged or evaluate_trust_and_holds(pr).hard_hold
            or not pr.base_ref or not pr.head_ref or not OID_RE.fullmatch(pr.head_sha)
            or not OID_RE.fullmatch(pr.base_sha) or not pr.commits
            or pr.commits[-1].sha != pr.head_sha):
        return None
    markers = CLAIM_MARKER_RE.findall(pr.body)
    if any(repo != "K0V4C/Erwin" for repo, _, _ in pr.linked_issue_refs):
        return None
    linked = set(pr.linked_issue_numbers)
    if not markers and "erwin-claim" not in pr.body and not linked.intersection(claims):
        if pr.head_ref.startswith("factory/"):
            return None
        return normalize_owner(pr.author), None, None
    if len(markers) != 1 or pr.body.count("erwin-claim") != 1 or len(linked) != 1:
        return None
    issue = next(iter(linked))
    if claims.get(issue) != markers[0]:
        return None
    owner = normalize_owner(verify_claim(issue, markers[0], pr.head_ref))
    if owner and owner == normalize_owner(pr.author):
        return owner, markers[0], issue
    return None


def admission(now, size):
    return dict(admitted_at=now, size_class=size, deadline_at=now + MINUTES[size] * 60)


def size_class(labels, default):
    return next((s for s in MINUTES if f"size:{s}" in labels), default)


def bind(pr, identity, clock):
    owner, sha, issue = identity
    return SharedPrRecord(pr.number, owner, sha, issue, initial_head=pr.head_sha, **clock)


def extend(record, pr, actor, now):
    peer = resolve_me_and_peer(record.writer_owner)[1]
    progress = None
    if record.initial_head != pr.head_sha and any(c.sha == record.initial_head for c in pr.commits):
        progress = "commit"
    for check in pr.checks:
        if (check.head_sha == pr.head_sha and check.conclusion == "SUCCESS" and check.completed_at
                and evaluate_ci_terminal_pass([check], pr.head_sha).passed):
            completed = datetime.fromisoformat(check.completed_at.replace("Z", "+00:00"))
            if completed.tzinfo and record.admitted_at < completed.timestamp() <= now:
                progress = "check"
    evidence = record.council_evidence or {}
    if (evidence.get("pin") == pin(pr) and evidence.get("reviewer") == peer
            and record.admitted_at <= evidence.get("recorded_at", -1) <= now
            and any(r.id == evidence.get("review_id") and r.commit_id == pr.head_sha
                    and normalize_owner(r.author) == peer and r.state != "DISMISSED" for r in pr.reviews)):
        progress = "review"
    if (actor != peer or record.peer_extension or record.stall or now >= record.deadline_at
            or pr.number != record.number or not progress):
        raise ValueError("requires independent peer, verified progress and unused extension")
    minutes = EXTENSION[record.size_class]
    return replace(record, deadline_at=record.deadline_at + minutes * 60,
                   peer_extension=dict(granted_by=actor, granted_at=now, minutes=minutes,
                                       head=pr.head_sha, progress=progress))


def green(pr):
    return (not pr.is_draft and pr.required_checks_status == "verified"
            and evaluate_ci_terminal_pass(pr.checks, pr.head_sha, pr.required_check_names).passed)


def informational(body):
    text = strip_non_authoritative_markdown(body).strip().strip("*").lower()
    if re.search(r"\brequired (question|edit)|\bmust fix\b|(?<!non-)\bblocking:", text):
        return False
    return bool(re.match(r"^(optional|nit|non-blocking)\b", text)
                or re.fullmatch(r"(thanks|thank you|ack|lgtm|looks good)[.! ]*", text))


def requires_rework(pr, writer, pending):
    peer = resolve_me_and_peer(writer)[1]

    def edit(comment):
        text = strip_non_authoritative_markdown(comment.body)
        return normalize_owner(comment.author) == peer and not informational(text) and bool(
            re.search(r"(?i)\b(?:required edits?|must fix|blocking|blocker)\b", text))

    if any(c.id in pending and (getattr(c, "state", None) == "CHANGES_REQUESTED" or edit(c))
           for c in (*pr.reviews, *pr.comments)):
        return True
    return any(t.id in pending and any(edit(c) for c in t.comments) for t in pr.review_threads)


def decision_inputs(pr, writer):
    """Exclude chatter only; pins, attribution, holds, checks and decisions remain authoritative."""
    peer = resolve_me_and_peer(writer)[1]

    def relevant(comment):
        owner = normalize_owner(comment.author)
        return owner == writer or (owner == peer and not informational(comment.body))

    threads = []
    for thread in pr.review_threads:
        comments = tuple(c for c in thread.comments if relevant(c))
        if comments:
            threads.append(replace(thread, comments=comments))
    return replace(pr, comments=tuple(c for c in pr.comments if relevant(c)),
                   reviews=tuple(r for r in pr.reviews if r.state != "COMMENTED" or relevant(r)),
                   review_threads=tuple(threads), labels=tuple(l for l in pr.labels if l != "suspicious_comment"))


def blocking_threads(pr, writer, accepted=()):
    peer = resolve_me_and_peer(writer)[1]
    blocking = {}
    for thread in pr.review_threads:
        for comment in thread.comments:
            if normalize_owner(comment.author) != peer:
                continue
            text = strip_non_authoritative_markdown(comment.body).strip().strip("*").lower()
            if informational(comment.body):
                continue
            question = ("?" in text or "required question" in text) and not re.search(
                r"\brequired edits?\b|\bmust fix\b|\bblocking\b", text)
            if (question and thread.id in accepted) or (not question and thread.is_resolved):
                continue
            blocking[thread.id] = thread.comments[0].database_id
    return blocking


def snapshot(pr, writer):
    return digest([asdict(decision_inputs(pr, writer)), blocking_threads(pr, writer)])


def feedback(pr, writer, responses=None, *, updated=None):
    """Keep answers bound to actual text, including edits to an existing GitHub ID."""
    items = {c.id: c for c in (*pr.comments, *pr.reviews)}
    roots = {}
    for thread in pr.review_threads:
        if thread.comments:
            roots[thread.id] = thread.comments[0].database_id
        items.update((c.id, c) for c in thread.comments)
    pending, answers = {}, {}
    decision = active_review(pr, resolve_me_and_peer(writer)[1])
    threads = blocking_threads(pr, writer)
    inputs = decision_inputs(pr, writer)
    marked = {}
    for reply in (*inputs.comments, *inputs.reviews):
        if normalize_owner(reply.author) == writer:
            for key in extract_reply_targets(reply.body):
                marked.setdefault(key, []).append(reply)
    inline = {thread.id: thread.comments for thread in inputs.review_threads}
    for target in reconcile_comment_targets(inputs, writer).targets:
        question = items[target.latest_peer_comment_id]
        if getattr(question, "state", None) != "CHANGES_REQUESTED" and informational(question.body):
            continue
        if target.kind != "thread" and target.blocker_status == "none":
            text = strip_non_authoritative_markdown(question.body)
            if not re.search(
                    r"(?im)^\s*(?:\*\*)?(?:blocking|blocker|required edits?|must fix)\b", text):
                continue
        key = target.target_id
        context = [asdict(question), target.content_digest, roots.get(key)]
        if updated is not None:
            updated[key] = (digest(context), question.last_edited_at or target.created_at)
        if target.kind == "thread" and key not in threads:
            continue
        if target.kind == "review" and (question.state == "DISMISSED" or
                (question.state == "CHANGES_REQUESTED" and question != decision)):
            continue
        if not target.answered:
            version = digest(context)
            receipt = (responses or {}).get(key)
            if (not receipt or receipt["kind"] not in ("fixed", "tested", "local", "answer")
                    or receipt["version"] != version or receipt["pin"] != pin(pr)):
                pending[key] = version
            elif not (receipt["kind"] == "fixed" and getattr(question, "state", None) == "CHANGES_REQUESTED"
                      and question.commit_id == receipt["previous"] != pr.head_sha):
                answers[key] = digest(receipt)
        else:
            # An acknowledgment proves a reply exists, not that later corrections are accepted.
            if target.kind == "thread":
                rows = inline[key]
                first = next(i for i, row in enumerate(rows) if row.id == target.answered_by_id)
                replies = [row for row in rows[first:] if normalize_owner(row.author) == writer]
            else:
                after = max(target.created_at, question.last_edited_at or "")
                replies = [row for row in marked[key]
                           if (row.created_at if hasattr(row, "created_at") else row.submitted_at) > after]
            answers[key] = digest([context, [asdict(row) for row in replies]])
    return pending, answers


def active_review(pr, peer):
    decisions = [r for r in pr.reviews if normalize_owner(r.author) == peer
                 and r.state in ("CHANGES_REQUESTED", "APPROVED", "DISMISSED")]
    return max(decisions, key=lambda r: (r.submitted_at, r.state != "APPROVED"), default=None)


def clean_evidence(pr, record):
    evidence = record.council_evidence or {}
    slots = evidence.get("slots")
    return (isinstance(slots, dict) and {"gemini", "sol", "haiku", "terra"} <= slots.keys()
            and all(isinstance(result, dict) and result.get("verdict") == "PASS"
                    and result.get("cost_risk") in ("none", "low") for result in slots.values())
            and evidence.get("pin") == pin(pr)
            and evidence.get("reviewer") == resolve_me_and_peer(record.writer_owner)[1]
            and evidence.get("verdict") == "PASS" and evidence.get("human_gates") == []
            and evidence.get("required_edits") == [])


def deterministic(pr, proof):
    return (isinstance(proof, dict) and proof.get("pin") == pin(pr)
            and all(proof.get(key) is True for key in
                    ("risk_classify", "checks", "test_diff", "auto_merge_eligible"))
            and proof.get("human_gates") == [] and parse_cost_impact(pr.body).auto_merge_allowed)


def landing_candidate(pr, record, actor, identity):
    if (actor != record.writer_owner or identity != (actor, record.claim_sha, record.issue_number)
            or record.number != pr.number or record.stall or pr.base_ref != "main"
            or pr.state != "OPEN" or pr.merged or evaluate_trust_and_holds(pr).hard_hold
            or HOLDS.intersection(pr.labels)
            or pr.mergeable != "MERGEABLE" or pr.merge_state_status != "CLEAN"
            or pr.review_decision != "APPROVED" or not green(pr)
            or not parse_cost_impact(pr.body).auto_merge_allowed or not clean_evidence(pr, record)):
        return False
    review = active_review(pr, resolve_me_and_peer(actor)[1])
    evidence = record.council_evidence
    pending, answers = feedback(pr, actor, record.responses)
    for target, version in evidence.get("topics", {}).items():
        receipt = (record.responses or {}).get(target)
        if (not receipt or receipt["version"] != version or receipt["pin"] != pin(pr)
                or receipt["kind"] != "answer"):
            return False
        answers[target] = digest(receipt)
    return bool(review and review.state == "APPROVED" and review.commit_id == pr.head_sha
                and review.id == evidence.get("approval_id") and not pending
                and evidence.get("open_required_question_ids") == []
                and answers == evidence.get("accepted") and not blocking_threads(pr, actor, answers))


def can_land(pr, record, actor, identity, proof):
    return landing_candidate(pr, record, actor, identity) and deterministic(pr, proof)


def reserve(slots, token, lease):
    lane = lease["lane"]
    active = list(slots.values())
    for other in active:
        if other["target"] == lease["target"]:
            return None
        if {lane, other["lane"]} == {"build", "review"}:
            continue
        if lease.get("branch") and other.get("branch") == lease["branch"]:
            return None
    if lane in ("review", "merge") and any(s["lane"] == lane for s in active):
        return None
    if lane in ("build", "fix") and sum(s["lane"] in ("build", "fix") for s in active) >= 2:
        return None
    return {**slots, token: lease}
