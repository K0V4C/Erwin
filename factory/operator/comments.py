"""Strictly read-only reply-marker extraction, reconciliation, and material fingerprinting."""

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

_LIST_ITEM_RE = re.compile(r" {0,3}(?:[-*+]|\d{1,9}[.)])( {1,4}(?=\S)| |$)")
_DIVIDER_RE = re.compile(r" {0,3}(?:(?:- *){3,}|(?:\* *){3,}|(?:_ *){3,})$")
_FENCE_OPEN_RE = re.compile(r" {0,3}(`{3,}|~{3,})(.*)$")
_FENCE_CLOSE_RE = re.compile(r"^ *(`{3,}|~{3,}) *$")
_BLOCKQUOTE_OPEN_RE = re.compile(r"^ {0,3}>")
_INDENTED_CODE_RE = re.compile(r"^(?: {4,}|\t)")
_BACKTICK_RUN_RE = re.compile(r"`+")
_PARA_BREAK_RE = re.compile(r"(\n[ \t]*\n)")
_ATX_HEADING_RE = re.compile(r"^ {0,3}#{1,6}(?:[ \t]|$)")
_BLOCK_BREAK_RE = re.compile(r"(\n[ \t]*\n|\n(?= {0,3}(?:#{1,6}(?:[ \t]|\n|$)|(?:=+|-+)[ \t]*(?:\n|$))))")
_HTML_COMMENT_RE = re.compile(r"<!--.*?-->", re.DOTALL)
_RAW_HTML_OPEN = re.compile(r"^ {0,3}<(pre|script|style|textarea)(?=[\s>]|$)", re.I)
_HTML_BLOCK_TAG = re.compile(
    r"^ {0,3}</?(?:address|article|aside|base|basefont|blockquote|body|caption|center|col|colgroup|"
    r"dd|details|dialog|dir|div|dl|dt|fieldset|figcaption|figure|footer|form|frame|frameset|h[1-6]|"
    r"head|header|hr|html|iframe|legend|li|link|main|menu|menuitem|nav|noframes|ol|optgroup|option|"
    r"p|param|search|section|summary|table|tbody|td|tfoot|th|thead|title|tr|track|ul)(?=\s|/?>|$)",
    re.I,
)
_HTML_TAG_LINE = re.compile(r"^ {0,3}</?[A-Za-z][A-Za-z0-9-]*(?:[ \t][^<>]*)?/?>[ \t]*$")
# Non-whitespace sentinel replaces inline code spans so "`note` <!-- erwin: Re: ID -->" is never standalone.
_CODE_SPAN_SENTINEL = "\x00"


def _strip_paragraph_code_spans(para: str, *, keep_single_line: bool = False, protect_html: bool = False) -> str:
    """Match equal-length backtick runs in linear time."""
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
            span = para[start:runs[close_idx][1]]
            if protect_html:
                # Only comment syntax needs shielding. Raw tags and their terminators
                # must reach the block scanner unchanged, even between backticks.
                out.append(span.replace("<!--", "&lt;!--"))
            else:
                out.append(span if keep_single_line and "\n" not in span else _CODE_SPAN_SENTINEL)
            pos = runs[close_idx][1]
            idx = close_idx + 1
        else:
            out.append(para[start:end])
            pos = end
            idx += 1
    if pos < len(para):
        out.append(para[pos:])
    return "".join(out)


def _strip_raw_blocks(body: str, *, strip_html_comments: bool) -> str:
    """Consume complete HTML and fenced blocks before any inline backticks can pair."""
    kept_lines: list[str] = []
    fence_char: str | None = None
    fence_len = 0
    list_indents = [0]
    raw_end = None

    for line in body.split("\n"):
        expanded = line.expandtabs(4)
        indent = len(expanded) - len(expanded.lstrip(" "))
        if fence_char is not None and expanded.strip() and indent < list_indents[-1]:
            # Leaving the containing item implicitly ends its fence. Reprocess this line.
            fence_char = None
            kept_lines.append("")
        if fence_char is not None:
            close_m = _FENCE_CLOSE_RE.match(expanded)
            if close_m:
                if not 0 <= close_m.start(1) - list_indents[-1] <= 3:
                    continue
                marker = close_m.group(1)
                if marker[0] != fence_char or len(marker) < fence_len:
                    continue
                fence_char = None
                fence_len = 0
                kept_lines.append("")
            continue

        if raw_end is None:
            # Blank lines preserve the enclosing item. A dedent can return to an outer item.
            if expanded.strip():
                while list_indents[-1] > indent:
                    list_indents.pop()
                while not _DIVIDER_RE.match(expanded, list_indents[-1]):
                    item = _LIST_ITEM_RE.match(expanded, list_indents[-1])
                    if not item:
                        break
                    list_indents.append(item.end() if item.group(1) else item.end() + 1)

            if opening := _RAW_HTML_OPEN.match(line):
                raw_end = f"</{opening[1].lower()}>"
            elif strip_html_comments and re.match(r"^ {0,3}<!--", line):
                raw_end = "-->"
            elif re.match(r"^ {0,3}<\?", line):
                raw_end = "?>"
            elif re.match(r"^ {0,3}<!\[CDATA\[", line):
                raw_end = "]]>"
            elif re.match(r"^ {0,3}<![A-Za-z]", line):
                raw_end = ">"
            elif _HTML_BLOCK_TAG.match(line) or (
                (not kept_lines or not kept_lines[-1].strip()) and _HTML_TAG_LINE.match(line)
            ):
                raw_end = ""  # CommonMark HTML blocks 6 and 7 end at a blank line.
        if raw_end is not None:
            if (raw_end and raw_end in line.lower()) or (not raw_end and not line.strip()):
                raw_end = None
                kept_lines.append("")
            continue

        if open_m := _FENCE_OPEN_RE.match(expanded, list_indents[-1]):
            marker, info = open_m.groups()
            if marker[0] == "~" or "`" not in info:
                fence_char = marker[0]
                fence_len = len(marker)
                continue
        kept_lines.append(line)
    return "\n".join(kept_lines)


def strip_non_authoritative_markdown(
    body: str,
    *,
    strip_code_spans: bool = True,
    keep_single_line: bool = False,
    strip_html_comments: bool = False,
) -> str:
    """Filter block examples first, then handle inline comments and code in visible paragraphs."""
    normalized = body.replace("\r\n", "\n").replace("\r", "\n")
    visible = _strip_raw_blocks(normalized, strip_html_comments=strip_html_comments)
    boundaries = _BLOCK_BREAK_RE if strip_html_comments else _PARA_BREAK_RE
    if strip_html_comments and "`" in visible and "<!--" in visible:
        visible = "".join(
            _strip_paragraph_code_spans(part, protect_html=True) if i % 2 == 0 and "<!--" in part else part
            for i, part in enumerate(boundaries.split(visible))
        )
    kept_lines: list[str] = []
    in_blockquote = False
    in_html_comment = False
    for line in visible.split("\n"):
        if strip_html_comments:
            # Indented code cannot open a comment, but may contain its closing delimiter.
            if not in_html_comment and _INDENTED_CODE_RE.match(line) and line.strip():
                continue
            if in_html_comment:
                end_idx = line.find("-->")
                if end_idx == -1:
                    continue
                # The suffix continues a paragraph; it cannot start a heading or standalone reply.
                line = _CODE_SPAN_SENTINEL + line[end_idx + 3 :]
                in_html_comment = False
            line = _HTML_COMMENT_RE.sub("", line)
            start_idx = line.find("<!--")
            if start_idx != -1:
                line = line[:start_idx]
                in_html_comment = True
                if not line.strip():
                    continue

        if not line.strip():
            in_blockquote = False
            kept_lines.append(line)
            continue

        if _BLOCKQUOTE_OPEN_RE.match(line):
            in_blockquote = True
            continue

        if _ATX_HEADING_RE.match(line):
            in_blockquote = False
        if in_blockquote:
            # Drop lazy blockquote continuation lines until a blank line or structural break.
            continue

        if _INDENTED_CODE_RE.match(line):
            continue
        kept_lines.append(line)

    joined = "\n".join(kept_lines)
    if not strip_code_spans:
        return joined
    parts = boundaries.split(joined)
    return "".join(
        part if i % 2 == 1 else _strip_paragraph_code_spans(part, keep_single_line=keep_single_line)
        for i, part in enumerate(parts)
    )


def extract_reply_targets(raw_body: str) -> list[str]:
    """Extract standalone hidden <!-- erwin: Re: ... --> and legacy visible Re: <id> targets."""
    if not raw_body:
        return []
    cleaned = strip_non_authoritative_markdown(raw_body)
    found: list[str] = []
    seen: set[str] = set()

    comment_starts = {token.start() for token in _HTML_COMMENT_RE.finditer(cleaned)}
    for match in HIDDEN_MARKER_RE.finditer(cleaned):
        if cleaned.index("<!--", match.start()) not in comment_starts:
            continue
        for raw_id in match.group(1).split(","):
            target_id = raw_id.strip()
            if TARGET_ID_RE.fullmatch(target_id) and target_id not in seen:
                seen.add(target_id)
                found.append(target_id)

    visible = strip_non_authoritative_markdown(raw_body, strip_html_comments=True)
    for match in LEGACY_MARKER_RE.finditer(visible):
        target_id = match.group(1).strip()
        if TARGET_ID_RE.fullmatch(target_id) and target_id not in seen:
            seen.add(target_id)
            found.append(target_id)

    return found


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
    latest_peer_comment_id: str | None = None
    content_digest: str = ""
    peer_versions: tuple[str, ...] = ()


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
    """Reconcile answered vs unanswered peer comments, reviews, and inline threads (read-only)."""
    owners = tuple(o.strip().lstrip("@") for o in trusted_owners if o.strip())
    responder = normalize_owner(expected_responder, owners)
    if responder is None:
        raise ValueError(f"expected_responder {expected_responder!r} is not a trusted owner")

    replies: dict[str, list[tuple[str, str, str, int]]] = {}
    ordered = set()
    for kind, rows in (("comment", pr.comments), ("review", pr.reviews)):
        times = [row.created_at if kind == "comment" else row.submitted_at for row in rows]
        if all(times) and all(a <= b for a, b in zip(times, times[1:])):
            ordered.add(kind)
        for index, row in enumerate(rows):
            if normalize_owner(row.author, owners) != responder:
                continue
            for target in extract_reply_targets(row.body):
                replies.setdefault(target, []).append((row.id, times[index], kind, index))

    def answer(target: str, created: str, edited: str | None, kind: str, index: int) -> str | None:
        for reply_id, timestamp, source, position in replies.get(target, ()):
            if reply_id == target or not timestamp or not created:
                continue
            if timestamp > max(created, edited or ""):
                return reply_id
            # Connection order breaks creation ties only within the same list, never an edit tie.
            if not edited and timestamp == created and source == kind and kind in ordered and position > index:
                return reply_id
        return None

    reconciled: list[ReconciledTarget] = []

    for index, c in enumerate(pr.comments):
        c_owner = normalize_owner(c.author, owners)
        if c_owner is None or c_owner == responder:
            continue
        matched_reply_id = answer(c.id, c.created_at, c.last_edited_at, "comment", index)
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
                latest_peer_comment_id=c.id,
                content_digest=material_status_fingerprint({"body": c.body}),
            )
        )

    for index, r in enumerate(pr.reviews):
        r_owner = normalize_owner(r.author, owners)
        if r_owner is None or r_owner == responder:
            continue
        if not r.body.strip() and r.state != "CHANGES_REQUESTED":
            continue
        matched_reply_id = answer(r.id, r.submitted_at, r.last_edited_at, "review", index)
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
                latest_peer_comment_id=r.id,
                content_digest=material_status_fingerprint({"body": r.body, "state": r.state}),
            )
        )

    for thread in pr.review_threads:
        if not thread.comments:
            continue
        root_db_id = thread.comments[0].database_id
        latest_peer_idx = -1
        latest_peer_ts = ""
        latest_edit_ts = ""
        latest_peer_owner: str | None = None
        peer_versions = []
        for idx, tc in enumerate(thread.comments):
            tc_owner = normalize_owner(tc.author, owners)
            if tc_owner is not None and tc_owner != responder:
                latest_edit_ts = max(latest_edit_ts, tc.last_edited_at or "")
                activity = max(tc.created_at, tc.last_edited_at or "")
                if activity >= latest_peer_ts:
                    latest_peer_idx = idx
                    latest_peer_ts = activity
                    latest_peer_owner = tc_owner
                peer_versions.append(f"{tc.id}:{material_status_fingerprint({'body': tc.body})}")
        if latest_peer_idx < 0 or latest_peer_owner is None:
            continue

        matched_reply_id = None
        for idx, tc in enumerate(thread.comments):
            if normalize_owner(tc.author, owners) == responder:
                # List order breaks a creation-time tie, but cannot order a later edit.
                if tc.created_at > latest_peer_ts or (
                    tc.created_at == latest_peer_ts and idx > latest_peer_idx
                    and latest_edit_ts < latest_peer_ts
                ):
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
                created_at=thread.comments[latest_peer_idx].created_at,
                answered=matched_reply_id is not None,
                answered_by_id=matched_reply_id,
                root_comment_database_id=root_db_id,
                blocker_status=blocker_status,
                latest_peer_comment_id=thread.comments[latest_peer_idx].id,
                content_digest=material_status_fingerprint({"comments": peer_versions}),
                peer_versions=tuple(peer_versions),
            )
        )

    return CommentReconciliation(
        expected_responder=responder,
        targets=tuple(reconciled),
        answered_target_ids=frozenset(t.target_id for t in reconciled if t.answered),
        unanswered_target_ids=frozenset(t.target_id for t in reconciled if not t.answered),
        awaiting_peer_acceptance_ids=frozenset(
            t.target_id for t in reconciled if t.blocker_status == "awaiting_peer_acceptance"
        ),
        open_blocker_ids=frozenset(t.target_id for t in reconciled if t.blocker_status == "open_blocker"),
    )


def material_status_fingerprint(status: dict[str, Any]) -> str:
    """Deterministic hash of material status excluding round counts, claim mechanics, and heartbeats."""
    ignored_keys = {"round", "rounds", "claim_sha", "claim_ref", "heartbeat_at", "checked_at", "poll_count"}
    filtered = {k: v for k, v in sorted(status.items()) if k not in ignored_keys}
    canonical = json.dumps(filtered, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:24]
