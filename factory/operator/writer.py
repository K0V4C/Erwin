"""Owner-side dispatch and outbound text; never imported by the receiver."""

import json
import math
import re
import sqlite3
import subprocess
import sys
import tempfile
from contextlib import closing, contextmanager, nullcontext
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from .comments import extract_reply_targets
from .config import normalize_owner
from .gates import pin


class WriteBlockedError(RuntimeError):
    pass


class BlockedEffects:
    owner_only = False

    def __getattr__(self, name):
        if name == "prepare":
            raise AttributeError(name)
        raise WriteBlockedError(name)


@dataclass(frozen=True)
class OperatorComment:
    lead: str
    maintainer: str
    reply_target_ids: tuple = ()
    required_edits: tuple = ()
    next_action: str = ""


OPAQUE = re.compile(
    r"\b(?:IC|PRR|PRRT|PRRC)_[\w-]{4,}|\b(?:MDE|MDI|MDQ)[a-z0-9+/]{12,}|"
    r"\bRe:\s*[\w+/=-]+|\b[0-9a-f]{40,}\b|issue-\d+-[0-9a-f]{16,}|"
    r"\b[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}\b|work_id|delivery_id|<!--|```|~~~", re.I)


def render_operator_comment(spec):
    owner = normalize_owner(spec.maintainer)
    lines = (spec.lead, *spec.required_edits, spec.next_action)
    if not owner or not spec.lead.strip() or any(
            OPAQUE.search(line) or len(line.splitlines()) > 1 or "\n" in line or "\r" in line
            for line in lines):
        raise ValueError("unsafe visible comment")
    parts = [f"**{spec.lead}**"]
    if spec.required_edits:
        parts.append("**Required edits:**\n" + "\n".join("- " + edit for edit in spec.required_edits))
    if spec.next_action:
        parts.append("**Next:** " + spec.next_action)
    parts.append(f"*Posted by an AI agent on behalf of @{owner}.*")
    ids = sorted(set(spec.reply_target_ids))
    if ids:
        if not all(re.fullmatch(r"[A-Za-z0-9_+/=-]{3,128}", i) for i in ids):
            raise ValueError("invalid reply target")
        parts.append(f"<!-- erwin: Re: {', '.join(ids)} -->")
    body = "\n\n".join(parts)
    if sorted(extract_reply_targets(body)) != ids:
        raise ValueError("reply targets lost in Markdown")
    return body


def budget_ok(root, raw, day, summary=None):
    try:
        path = Path(raw["usage"]["session_db_path"]).expanduser().resolve(strict=True)
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
            tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            if not {"sessions", "assistant_usage_events"} <= tables:
                return False
        report = summary() if summary else json.loads(subprocess.run(
            [sys.executable, str(root / "factory/bin/usage"), "--db", str(path), "summary", "--format", "json"],
            cwd=root, capture_output=True, check=True, timeout=30, text=True).stdout)
        caps = [raw["budgets"]["daily_usd"], report["budgets"]["daily_usd"]]
        rows, alerts = report["by_day"], report["alerts"]
        if not isinstance(rows, list) or not isinstance(alerts, list):
            return False
        if any(a["level"] != "WARN" for a in alerts):
            return False
        amounts = {date.fromisoformat(row["date"]).isoformat(): row["estimated_usd"] for row in rows}
        return (len(amounts) == len(rows) and all(
            type(n) in (float, int) and math.isfinite(n) and n >= 0 for n in [*caps, *amounts.values()])
            and amounts.get(day, 0) < min(caps))
    except (OSError, ValueError, KeyError, TypeError, OverflowError, sqlite3.Error, subprocess.SubprocessError):
        return False


NEON = "gemini-4-neon"
LIGHT = "claude-haiku-5.5"
TERRA = "gpt-6.1-terra"
CORE = {"gemini": NEON, "sol": "gpt-6.2-sol", "haiku": LIGHT, "terra": TERRA}


def panel(raw, pr, surfaces, paths=None):
    slots = dict(CORE)
    if any(raw["review_panel"][k]["model"] != model for k, model in slots.items()):
        raise ValueError("required core panel unavailable")
    required = set(surfaces)
    if not required <= {"security", "ui"}:
        raise ValueError("unknown specialist")
    for path in pr.changed_files if paths is None else paths:
        if path.startswith(("factory/", ".github/", ".githooks/")) or re.search("auth|crypto|secret", path, re.I):
            required.add("security")
        if path.startswith(("app/lib/", "app/test/golden/")):
            required.add("ui")
    for surface in sorted(required):
        expected = {"security": TERRA} if surface == "security" else {"ui": LIGHT, "ux": "claude-sonnet-5.5"}
        for key, model in expected.items():
            if raw["surface_reviewers"][surface][key] != model:
                raise ValueError("missing specialist")
            slots[key] = model
    return slots


@contextmanager
def detached(root, pr):
    def git(directory, *args):
        return subprocess.run(["git", "-C", str(directory), *args], capture_output=True,
                              text=True, check=True, timeout=60).stdout.strip()

    parent = root.parent / "Erwin-pr-monitor-worktrees"
    parent.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=parent, prefix=f"pr-{pr.number}-{pr.head_sha[:8]}-council-") as tmp:
        path = Path(tmp) / "review"
        git(root, "merge-base", pr.base_sha, pr.head_sha)
        git(root, "worktree", "add", "--detach", str(path), pr.head_sha)
        try:
            yield path
            if git(path, "rev-parse", "HEAD") != pr.head_sha or git(path, "status", "--porcelain"):
                raise ValueError("review checkout changed")
        finally:
            git(root, "worktree", "remove", "--force", str(path))


def council(root, pr, slots, dispatch, *, path=None):
    gates, edits, questions = [], [], []
    results = {}
    with (nullcontext(path) if path else detached(root, pr)) as path:
        for slot, model in slots.items():
            result = dispatch(slot, model, "/ponytail-review" if slot == "gemini" else None,
                              path=path, pin=pin(pr))
            if (not isinstance(result, dict) or result["pin"] != pin(pr)
                    or result["slot"] != slot or result["model"] != model
                    or result["verdict"] not in ("PASS", "FAIL") or result.get("timed_out")
                    or result["cost_risk"] not in ("none", "low", "spike-risk")):
                raise ValueError("invalid council result")
            if result["cost_risk"] == "spike-risk":
                gates.append(slot)
            results[slot] = dict(model=model, verdict=result["verdict"], cost_risk=result["cost_risk"])
            for edit in result.get("edits", []):
                if not all(isinstance(edit[k], str) and edit[k].strip() for k in ("location", "impact", "fix")) \
                        or not re.fullmatch(r".+:[1-9]\d*", edit["location"]):
                    raise ValueError("incomplete required edit")
                edits.append("{location}: {impact} — {fix}".format(**edit))
            if result["verdict"] == "FAIL" and not result.get("edits"):
                gates.append(slot)
            if result.get("question"):
                questions.append(result["question"])
    return dict(pin=pin(pr), slots=results, verdict="FAIL" if edits else "PASS", human_gates=gates,
                required_edits=edits, questions=questions, accepted={}, open_required_question_ids=[])
