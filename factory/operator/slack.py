"""Public PR working context. Authored summaries are data, never authority."""

import http.client
import json
import random
import re
import subprocess
import time
from functools import lru_cache
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlencode

from .config import file_lock, resolve_me_and_peer
from .gates import HOLDS, digest
from .github_client import _feedback_time
from .host import verified_push_event
from .receiver import read_private_token_file
from .state import Journal


EVENT = "erwin_pr_v1"
TEXT = {
    "finding": "Changes requested. Please address the blocking edits in the GitHub review.",
    "question": "Please check the required question in the GitHub review.",
    "fixed": "Fix pushed. Please independently verify the new commit after CI.",
    "local": "The data stays on this device. Please verify the storage path.",
    "tested": "Covered by regression tests. Please verify the assertions.",
    "manual": "I need maintainer input before proceeding. Please check the feedback on GitHub.",
    "approved": "Independent review passed. Formal approval recorded on GitHub.",
    "hold": "Review recorded. Owner decision or further verification required.",
}
ANSWERS = {"local", "tested", "answer", "manual"}
DEFAULT_ANSWERS = {
    "It stays on this computer.", "Stored locally.", "Only local data is used.", "Local only.",
    "No data is sent over the network.", "The operation is read only.",
    "The existing regression test covers this case.", "The change does not affect stored data.",
}
TS = re.compile(r"[0-9]{1,12}\.[0-9]{6}")
SENSITIVE = re.compile(
    r"(?i)\b(?:password|passwd|token|bearer|secret|credentials?|authorization|api[ _-]?key|"
    r"private[ _-]?key|traceback|xox[a-z]-|gh[pousr]_|github_pat_|sk-|AKIA|ssh-|https?:|www\.|"
    r"def \w+\(|select .+ from )|[a-z0-9_-]{24,}|\d{9,}|\b\w+\.\w{2,}\b"
)


def validate_summary(text):
    if text is None:
        return None
    if (not isinstance(text, str) or not 1 <= len(text) <= 240 or text != text.strip()
            or not re.fullmatch(r"""[\w .,?!:;'"’()–—-]+""", text)
            or not any(c.isalpha() for c in text) or SENSITIVE.search(text) or "():" in text):
        raise ValueError("unsafe public summary")
    return text


def public_candidate(request, slot, result):
    candidate = dict(actor=request["actor"], number=request["number"], token=request["token"],
                pin=request["pin"], slot=slot, targets=request["targets"], target=result.get("target"),
                sha=result.get("sha", request["pin"][2]), public_summary=validate_summary(result["public_summary"]))
    if "discussion" in result:
        candidate["discussion"] = result["discussion"]
    return candidate


def fix_candidate(request, result):
    if (not isinstance(result.get("evidence"), str) or not result["evidence"].strip()
            or result["target"] not in request["targets"]):
        raise ValueError("missing independent reproduction")
    return dict(actor=request["actor"], number=request["number"], token=request["token"],
                pin=request["pin"], branch=request["branch"], targets=request["targets"],
                evidence=result["evidence"])


def binding(number, writer, branch, pin):
    return digest(["K0V4C/Erwin", number, writer, branch, pin])


def topic(number, writer, branch, pin, reservation, kind, text):
    version = binding(number, writer, branch, pin)
    return event(number, kind, pin[2], digest([version, reservation]), version=version,
                 public_summary=text, discussion=True)


def event(number, kind, sha, target, previous=None, version=None, answer=None, target_sha=None,
          public_summary=None, discussion=False):
    previous = sha if previous is None else previous
    version = target if version is None else version
    if (type(number) is not int or number <= 0 or kind not in TEXT.keys() | {"answer"}
            or not all(re.fullmatch("[0-9a-f]{40}", value) for value in (sha, previous))
            or not all(re.fullmatch("[0-9a-f]{64}", v) for v in (target, version))
            or (kind == "fixed") != (previous != sha)):
        raise ValueError("invalid PR event")
    item = dict(number=number, kind=kind, sha=sha, previous=previous, target=target, version=version)
    if discussion is not False:
        if (discussion is not True or kind not in {"question", "finding", "answer", "fixed", "hold"}
                or not public_summary or target_sha is not None):
            raise ValueError("invalid discussion")
        item["discussion"] = True
    if target_sha is not None and target_sha != previous:
        if kind not in ANSWERS | {"fixed"} or not re.fullmatch("[0-9a-f]{40}", target_sha):
            raise ValueError("invalid feedback commit")
        item["target_sha"] = target_sha
    if public_summary is not None:
        if answer is not None or kind == "manual":
            raise ValueError("conflicting public summaries")
        item["public_summary"] = validate_summary(public_summary)
    elif kind == "answer":
        if answer not in DEFAULT_ANSWERS:
            raise ValueError("public answer requires maintainer input")
        item["answer"] = answer
    elif answer is not None:
        raise ValueError("unexpected answer")
    return item


def summary(item):
    text = item.get("public_summary") or item.get("answer") or TEXT[item["kind"]]
    return f"PR #{item['number']} · {item['sha'][:10]} — {text}"


def payload(item):
    fields = item.copy()
    if "public_summary" in fields:
        fields["summary_hash"] = digest(fields.pop("public_summary"))
    elif "answer" in fields:
        fields["answer_hash"] = digest(fields.pop("answer"))
    return fields


def legacy_targets(pr, reviewer, *, historical=False):
    """Snapshot IDs and edit versions, including the latest peer entry per inline thread."""
    def authored(row):
        return (row.get("author") or {}).get("login") == reviewer

    rows = [r for r in pr["reviews"] if authored(r) and r["state"] in (
        "CHANGES_REQUESTED", "COMMENTED", "APPROVED")]
    rows.extend(c for c in pr.get("comments", []) if authored(c))
    for thread in pr.get("reviewThreads", []):
        if thread.get("isResolved") and not historical:
            continue
        latest = next((c for c in reversed(thread["comments"]) if authored(c)), None)
        if latest:
            rows.append(latest)
    return {digest(str(r.get("databaseId") or r["id"])): r for r in rows}


def feedback_commit(target):
    if "databaseId" in target:
        return (target.get("originalCommit") or {}).get("oid")
    if "state" in target:
        return (target.get("commit") or {}).get("oid")
    return None


def matches_target(msg, target):
    if not target or not target.get("updatedAt") or digest(target["updatedAt"]) != msg["version"]:
        return False
    if "databaseId" not in target and "state" not in target:
        return "target_sha" not in msg  # Top-level issue comments have no commit.
    return feedback_commit(target) == msg.get("target_sha", msg["previous"])


def formal_decision(review, head):
    if review["state"] in ("APPROVED", "CHANGES_REQUESTED"):
        return True
    return review["state"] == "COMMENTED" and re.fullmatch(
        rf"NEEDS_HUMAN_DECISION \({head}\): technical council PASSED; automatic approval and merge "
        r"remain disabled pending authorized human sign-off for .+\.", review.get("body", "").strip())


def ordered_fix(updated, pushed, reviewed=None):
    def instant(value):
        if not isinstance(value, str) or not re.fullmatch(
                r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]{1,6})?"
                r"(?:Z|[+-](?:[01][0-9]|2[0-3]):[0-5][0-9])", value):
            raise ValueError("invalid timestamp")
        return _feedback_time({"time": value}, "time")

    try:
        stamp = instant(pushed)
        return instant(updated) < stamp and (reviewed is None or stamp < instant(reviewed))
    except (RuntimeError, ValueError):
        return False


def verified_fix(api, pr, msg, target, review=None):
    try:
        push = verified_push_event(api, "refs/heads/" + pr["head_ref"], msg["previous"], msg["sha"], pr["author"])
        if not push:
            return False
        return ordered_fix(target["updatedAt"], push["created_at"],
                           None if review is None else review.get("submittedAt") or "")
    except (KeyError, TypeError, AttributeError, RuntimeError):
        return False


def legacy_event(pr, me, peer, kind, sha, target, previous, version, run, public_summary=None,
                 verification_base=None):
    n = pr["number"]
    response = kind in ANSWERS | {"fixed"}
    if (pr["author"] != (me if response else peer) or pr["is_cross_repo"] is not False
            or pr["head_owner"] != "K0V4C" or pr["head_sha"] not in (previous, sha)):
        raise RuntimeError("Unverified Slack action")
    ref = digest(str(target))
    if not response:
        query = """query($id:ID!){node(id:$id){... on PullRequestReview{
            id state updatedAt author{login} commit{oid}
            pullRequest{number baseRefName baseRefOid headRefOid repository{nameWithOwner}}}}}"""
        result = json.loads(run(["gh", "api", "graphql", "-f", f"query={query}", "-f", f"id={target}"], timeout=15))
        review = result["data"]["node"]
        pull = review["pullRequest"]
        expected = {"finding": "CHANGES_REQUESTED", "question": "COMMENTED",
                    "hold": "COMMENTED", "approved": "APPROVED"}
        if (result.get("errors") or review["id"] != target or review["state"] != expected[kind]
                or review["author"]["login"] != me or review["commit"]["oid"] != sha
                or pull["number"] != n or pull["headRefOid"] != sha
                or pull["repository"]["nameWithOwner"] != "K0V4C/Erwin"):
            raise RuntimeError("Unverified formal review")
        if version is not None and review["updatedAt"] != version:
            raise RuntimeError("Stale formal review")
        if verification_base is not None and (not all(verification_base)
                or (pull.get("baseRefName"), pull.get("baseRefOid")) != verification_base):
            return None
        version = review["updatedAt"]
        return event(n, kind, sha, ref, previous, digest(version), public_summary=public_summary)
    feedback = legacy_targets(pr, peer, historical=True).get(ref)
    item = event(n, kind, sha, ref, previous, digest(version), target_sha=feedback_commit(feedback or {}),
                 public_summary=public_summary)
    if not matches_target(item, feedback):
        raise RuntimeError("Unverified feedback version")
    if kind == "fixed":
        def api(path):
            return json.loads(run(["gh", "api", "repos/K0V4C/Erwin/" + path], timeout=15))

        current = api(f"pulls/{n}")
        head = current["head"]
        if (current["number"] != n or current["state"] != "open" or head["sha"] != sha
                or head["ref"] != pr["head_ref"] or head["repo"]["full_name"] != "K0V4C/Erwin"
                or not verified_fix(api, pr, item, feedback)):
            raise RuntimeError("Unverified push")
    return item


class SlackError(Exception):
    def __init__(self, code="unavailable", retry=0):
        super().__init__("Slack unavailable")
        self.code, self.retry = code, retry


class WebAPI:
    def __init__(self, token):
        if not re.fullmatch(r"xoxb-[A-Za-z0-9-]+", token):
            raise SlackError()
        self.token = token

    def __call__(self, method, *, before_send=None, **fields):
        read = method in ("bots.info", "conversations.list", "conversations.info", "conversations.history")
        path = "/api/" + method
        headers = {"Authorization": "Bearer " + self.token, "Content-Type": "application/json; charset=utf-8"}
        connection = http.client.HTTPSConnection("slack.com", timeout=5)
        try:
            try:
                connection.connect()
            except OSError:
                raise SlackError("not_sent") from None
            if read:
                connection.request("GET", path + "?" + urlencode(fields), headers=headers)
            else:
                body = json.dumps(fields).encode()
                if before_send:
                    before_send()
                connection.request("POST", path, body, headers)
            response = connection.getresponse()
            if response.status == 429:
                raise SlackError("ratelimited", int(response.getheader("Retry-After") or 60))
            if response.status != 200:
                raise SlackError()
            raw = response.read(1_048_577)
            if len(raw) > 1_048_576:
                raise SlackError("response_too_large")
            result = json.loads(raw)
            if result.get("ok") is not True:
                raise SlackError(result.get("error"))
            return result
        except (OSError, http.client.HTTPException, AttributeError, ValueError, RecursionError):
            raise SlackError() from None
        finally:
            connection.close()


class Board:
    """One local journal per GitHub owner; serialize even across monitor routes."""

    def __init__(self, root, owner):
        self.me, self.peer = resolve_me_and_peer(owner)
        self.root = root
        self.path = root / "factory/jobs/pr-monitor" / ("slack-" + self.me)
        self.lock = self.path / "board.lock"
        self.db = Journal(self.path)

    def queue(self, item, *, verified_ref=None):
        item = event(**item)
        key = digest(item)
        with file_lock(self.lock):
            row = self.db.get(str(item["number"]), {})
            if item.get("discussion"):
                for source in ("out", "receipts"):
                    for old in row.get(source, {}).values():
                        if (old.get("discussion") and old["target"] == item["target"] and old != item
                                and not (item["kind"] == "hold" and old["kind"] in ("question", "finding"))):
                            raise RuntimeError("discussion already handled")
            if verified_ref and item["kind"] == "fixed":
                # Private enqueue proof is never imported from Slack or exposed in metadata.
                row.setdefault("local_pushes", {})[key] = digest([self.me, verified_ref, key])
            if key not in row.get("sent", {}):
                row.setdefault("out", {})[key] = item
                active = self.db.get("active", [])
                if item["number"] not in active:
                    self.db.put("active", active + [item["number"]])
            self.db.put(str(item["number"]), row)
        return key

    def sent(self, number, key):
        return key in self.db.get(str(number), {}).get("sent", {})

    def status(self):
        retry = self.db.get("retry", {})
        result = dict(queued=0, ambiguous={}, blocked=[], failures=retry.get("attempt", 0),
                      retry_after=retry.get("after"))
        for n in self.db.get("active", []):
            row = self.db.get(str(n), {})
            result["queued"] += len(row.get("out", {}))
            if row.get("sending"):
                result["ambiguous"][n] = row["sending"]
            if row.get("retry"):
                result["blocked"].append(n)
        return result

    def context(self, number, sha):
        row = self.db.get(str(number), {})
        return [msg for msg in row.get("in", {}).values() if msg["sha"] == sha]

    def check_live(self, pr, sha, run):
        n = pr["number"]
        live = json.loads(run(["gh", "api", f"repos/K0V4C/Erwin/pulls/{n}"], timeout=15))
        head, base = live["head"], live["base"]
        if (pr["author"] not in (self.me, self.peer) or live["user"]["login"] != pr["author"]
                or live["number"] != n or live["state"] != "open" or live["draft"] is not False
                or pr["is_cross_repo"] is not False or pr["head_owner"] != "K0V4C"
                or head["sha"] != sha or head["ref"] != pr["head_ref"] or head["ref"].startswith("factory/")
                or [base["ref"], base["sha"]] != [pr["base"], pr["base_sha"]]
                or any(r["repo"]["full_name"] != "K0V4C/Erwin" for r in (head, base))
                or any(label["name"] in HOLDS or label["name"].startswith("factory:") for label in live["labels"])
                or "erwin-claim" in (live.get("body") or "")):
            raise RuntimeError("stale discussion")

    def discussion_event(self, pr, kind, sha, target, previous, text, run):
        n = pr["number"]
        writer = pr["author"]
        response = kind in ("answer", "fixed")
        pin = [pr["base"], pr["base_sha"], previous or sha]
        branch = pr["head_ref"]

        def api(path):
            return json.loads(run(["gh", "api", "repos/K0V4C/Erwin/" + path], timeout=15))

        self.check_live(pr, sha, run)
        if writer != (self.me if response else self.peer) or pr["head_sha"] not in (pin[2], sha):
            raise RuntimeError("stale discussion")
        if kind in ("question", "finding"):
            return topic(n, writer, branch, pin, target, kind, text)
        row = self.db.get(str(n), {})
        origin = next((m for m in row.get("in", {}).values() if m.get("discussion")
                       and m["target"] == target and m["sha"] == pin[2]), None)
        if not origin:
            raise RuntimeError("missing discussion")
        if response:
            if (origin["kind"] not in ("question", "finding")
                    or origin["version"] != binding(n, writer, branch, pin)):
                raise RuntimeError("stale discussion")
        elif (kind != "hold" or origin["kind"] != "answer"
              or row.get("receipts", {}).get(origin["version"], {}).get("target") != target):
            raise RuntimeError("unrequested verification")
        item = event(n, kind, sha, target, previous, digest(origin), public_summary=text, discussion=True)
        if kind == "fixed" and not verified_fix(api, pr, item, {"updatedAt": row["received"][digest(origin)]}):
            raise RuntimeError("unverified discussion push")
        return item

    def legacy_context(self, prs, run=None):
        @lru_cache(maxsize=3)
        def events(path):
            if run is None:
                return []
            try:
                return json.loads(run(["gh", "api", "repos/K0V4C/Erwin/" + path], timeout=15))
            except (OSError, subprocess.SubprocessError, ValueError, RuntimeError):
                return []

        context = {}
        for pr in prs:
            n, head = pr["number"], pr["head_sha"]
            if pr["author"] not in (self.me, self.peer) or pr["is_cross_repo"] is not False:
                continue
            writer = pr["author"] == self.me
            reviewer = self.peer if writer else self.me
            refs = legacy_targets(pr, reviewer, historical=True)
            active = legacy_targets(pr, reviewer)
            row = self.db.get(str(n), {})
            discussions = []
            handled = {m["target"] for source in ("receipts", "out") for m in row.get(source, {}).values()
                       if m.get("discussion") and m["kind"] in ("answer", "fixed", "hold")}
            hints, reconciled, blocked, questions = [], [], set(), []
            reviewed = next((r for r in reversed(pr["reviews"])
                             if (r.get("author") or {}).get("login") == self.me
                             and (r.get("commit") or {}).get("oid") == head
                             and formal_decision(r, head)), None)

            for msg in self.context(n, head):
                if msg.get("discussion"):
                    if (pr.get("draft") is not False or pr.get("head_owner") != "K0V4C"
                            or HOLDS.intersection(pr["labels"]) or msg["target"] in handled):
                        continue
                    version = binding(n, pr["author"], pr["head_ref"], [pr["base"], pr["base_sha"], msg["previous"]])
                    if writer and msg["kind"] in ("question", "finding") and msg["version"] == version:
                        discussions.append(msg)
                    origin = row.get("receipts", {}).get(msg["version"])
                    if (writer or not origin or not origin.get("discussion") or origin["version"] != version
                            or origin["target"] != msg["target"] or origin["sha"] != msg["previous"]):
                        continue
                    if msg["kind"] == "answer":
                        questions.append(dict(number=n, target=msg["target"], discussion=True, sha=head,
                                              base_ref=pr["base"], base=pr["base_sha"], message=digest(msg),
                                              question=summary(origin), answer=summary(msg)))
                    elif msg["kind"] == "fixed":
                        stamp = slack_time(row["sent"][msg["version"]])
                        if verified_fix(events, pr, msg, {"updatedAt": stamp}, reviewed):
                            (reconciled if reviewed else hints).append(msg)
                        else:
                            blocked.add(msg["target"])
                    continue
                target = refs.get(msg["target"])
                if not matches_target(msg, target):
                    continue
                if writer:
                    state = {"finding": "CHANGES_REQUESTED", "question": "COMMENTED"}.get(msg["kind"])
                    if state and target.get("state") == state:
                        hint = dict(kind=msg["kind"], review=target["id"], sha=head)
                        if "public_summary" in msg:
                            hint["public_summary"] = msg["public_summary"]
                        hints.append(hint)
                elif msg["kind"] in ANSWERS | {"fixed"}:
                    target_id = str(target.get("databaseId") or target["id"])
                    if msg["kind"] == "fixed" and not verified_fix(events, pr, msg, target, reviewed):
                        blocked.add(target_id)
                    elif reviewed and msg["kind"] == "fixed":
                        reconciled.append(dict(message=digest(msg), target=target_id,
                                               version=msg["version"], previous=msg["previous"], sha=head,
                                               review=reviewed["id"]))
                        if "public_summary" in msg:
                            reconciled[-1]["public_summary"] = msg["public_summary"]
                    elif (msg["kind"] in ANSWERS - {"manual"} and target.get("state") == "COMMENTED"
                          and feedback_commit(target) == head and not pr.get("draft") and not reviewed
                          and pr.get("head_owner") == "K0V4C"
                          and re.search(r"(?i)\brequired question\b", target.get("body", ""))):
                        questions.append(dict(number=n, target=target_id, version=target["updatedAt"],
                                              sha=head, base_ref=pr["base"], base=pr["base_sha"], message=digest(msg),
                                              answer=summary(msg)))
                    elif msg["target"] in active:
                        hints.append(msg)
            if discussions or hints or questions or reconciled or blocked or row.get("sent") or row.get("out"):
                answered, pending = set(), set()
                if writer:
                    for source in ("receipts", "out"):
                        for key, msg in row.get(source, {}).items():
                            target = refs.get(msg["target"])
                            if (msg["sha"] != head or msg["kind"] not in (ANSWERS - {"manual"}) | {"fixed"}
                                    or not matches_target(msg, target)):
                                continue
                            target_id = str(target.get("databaseId") or target["id"])
                            if source == "out":
                                pending.add(target_id)
                            elif (msg["kind"] != "fixed" or
                                  row.get("local_pushes", {}).get(key) == digest([self.me, pr["head_ref"], key])
                                  or verified_fix(events, pr, msg, target)):
                                answered.add(target_id)
                            else:
                                blocked.add(target_id)
                context[n] = dict(peer=hints, questions=questions, reconciled=reconciled, answered=sorted(answered),
                                  discussions=discussions,
                                  verification_blocked=sorted(blocked - answered),
                                  pending=sorted(pending - answered),
                                  sent=list(row.get("sent", {})), queued=list(row.get("out", {})))
        return context

    def _call(self, method, **fields):
        if self.window["calls"] >= 24:
            raise Limit
        self.window["calls"] += 1
        self.db.put("window", self.window)
        return self.api(method, **fields)

    def _authenticate(self, config):
        team, bots = config["team"], config["bots"]
        if (not re.fullmatch("T[A-Z0-9]+", team) or set(bots) != {self.me, self.peer}
                or config["owner"] != self.me):
            raise SlackError()
        for key, prefix in (("bot", "B"), ("app", "A"), ("user", "U")):
            ids = {bot[key] for bot in bots.values()}
            if len(ids) != 2 or not all(re.fullmatch(prefix + "[A-Z0-9]+", i) for i in ids):
                raise SlackError()
        identity = digest([team, bots])
        if self.db.get("identity", identity) != identity:
            raise SlackError()
        self.api = WebAPI(read_private_token_file(Path.home() / ".erwin/slack" / (self.me + ".token")))
        auth = self._call("auth.test")
        if (auth["team_id"], auth["bot_id"], auth["user_id"]) != (
                team, bots[self.me]["bot"], bots[self.me]["user"]):
            raise SlackError()
        for pin in bots.values():
            bot = self._call("bots.info", bot=pin["bot"])["bot"]
            if (bot["deleted"] is not False or bot["id"] != pin["bot"] or bot["app_id"] != pin["app"]
                    or bot["user_id"] != pin["user"] or bot.get("team_id", team) != team):
                raise SlackError()
        self.team, self.bots = team, bots
        self.db.put("identity", identity)

    def _channel(self, number, row):
        name = f"erwin-pr-{number}"
        if "channel" not in row:
            page = self._call("conversations.list", types="public_channel", limit=200,
                              exclude_archived="false", cursor=row.get("list", ""))
            match = next((c for c in page["channels"] if c["name"] == name), None)
            cursor = page["response_metadata"]["next_cursor"]
            if not match and cursor:
                row["list"] = cursor
                return None
            row.pop("list", None)
            if not match:
                try:
                    match = self._call("conversations.create", name=name, is_private=False)["channel"]
                except SlackError as exc:
                    if exc.code == "name_taken":
                        return None  # Another client won. Rediscover; never invent a suffix.
                    raise
            row["channel"] = match["id"]
        channel = row["channel"]
        info = self._info(channel, name)
        if info["is_archived"]:
            if not row["open"] and not row.get("out"):
                row["archived"] = True
                return None
            self._archive(number, channel, False)
        row.pop("archived", None)
        if not info.get("is_member") or info["is_archived"]:
            joined = self._call("conversations.join", channel=channel)["channel"]
            if joined["id"] != channel:
                raise SlackError()
        return channel

    def _info(self, channel, name):
        info = self._call("conversations.info", channel=channel)["channel"]
        if (not re.fullmatch("C[A-Z0-9]+", channel) or info["id"] != channel or info["name"] != name
                or info["is_channel"] is not True or info["is_private"] is not False
                or info["is_shared"] is not False or info.get("is_ext_shared") or info.get("is_org_shared")
                or info.get("context_team_id", self.team) != self.team
                or info["creator"] not in {b["user"] for b in self.bots.values()}):
            raise SlackError("invalid_channel")
        return info

    def _archive(self, number, channel, closing):
        try:
            self._call("conversations.archive" if closing else "conversations.unarchive", channel=channel)
        except SlackError as exc:
            if (exc.code != ("already_archived" if closing else "not_archived")
                    or self._info(channel, f"erwin-pr-{number}")["is_archived"] is not closing):
                raise

    def _receive(self, number, row, msg):
        if (msg.get("type") != "message" or msg.get("subtype") not in (None, "bot_message")
                or "edited" in msg or "thread_ts" in msg or msg.get("team", self.team) != self.team):
            return
        try:
            meta = msg["metadata"]
            if meta["event_type"] != EVENT:
                return
            fields = dict(meta["event_payload"])
            if "public_summary" in fields:
                return
            if "summary_hash" in fields or "answer_hash" in fields:
                key = "summary_hash" if "summary_hash" in fields else "answer_hash"
                text = msg["text"].partition(" — ")[2]
                if "answer" in fields or digest(text) != fields.pop(key):
                    return
                fields["public_summary" if key == "summary_hash" else "answer"] = text
            item = event(**fields)
            if item["number"] != number or msg["text"] != summary(item):
                return
            key = digest(item)
            for owner, pin in self.bots.items():
                profile = msg.get("bot_profile") or {}
                if (not isinstance(profile, dict) or profile.get("team_id", self.team) != self.team
                        or profile.get("app_id", pin["app"]) != pin["app"]
                        or (msg["user"], msg["bot_id"], msg.get("app_id", profile.get("app_id"))) !=
                        (pin["user"], pin["bot"], pin["app"])):
                    continue
                if owner == self.peer:
                    if item.get("discussion"):
                        row.setdefault("received", {}).setdefault(key, slack_time(msg["ts"]))
                    row.setdefault("in", {})[key] = item
                else:
                    self._delivered(row, key, msg["ts"], item)
        except (KeyError, TypeError, ValueError, AttributeError):
            return  # Untrusted public metadata is not a command or a prompt.

    @staticmethod
    def _delivered(row, key, ts, item):
        row.setdefault("sent", {})[key] = ts
        row.setdefault("receipts", {})[key] = item
        row.get("out", {}).pop(key, None)
        if row.get("sending") == key:
            row.pop("sending")

    def _sync_one(self, number, row):
        channel = self._channel(number, row)
        if not channel:
            return
        page = self._call("conversations.history", channel=channel, limit=100,
                          include_all_metadata="true", oldest=row.get("read", "0"),
                          **row.get("page", {}))
        messages = page["messages"]
        for msg in messages:
            if not TS.fullmatch(msg["ts"]):
                raise SlackError()
            row["high"] = max(row.get("high", "0"), msg["ts"], key=float)
            self._receive(number, row, msg)
        cursor = page.get("response_metadata", {}).get("next_cursor")
        if cursor or page.get("has_more"):
            row["page"] = {"cursor": cursor} if cursor else {"latest": messages[-1]["ts"]}
            return
        row.pop("page", None)
        if row.get("sending"):
            # History can lag. Only a one-use owner confirmation can clear an unknown outcome.
            if row["sending"] != self.confirmed_unsent or row.get("retried") == row["sending"]:
                return
            row["retried"] = row.pop("sending")
        if "high" in row:
            row["read"] = row.pop("high")
        if not row.get("out"):
            if not row["open"]:
                self._archive(number, channel, True)
                row["archived"] = True
            return
        if self.now < row.get("post_after", 0):
            return
        key, item = next(iter(row["out"].items()))

        def before_send():
            row.update(sending=key, post_after=self.now + 1)
            self.db.put(str(number), row)

        try:
            result = self._call("chat.postMessage", before_send=before_send,
                                channel=channel, text=summary(item), mrkdwn=False,
                                unfurl_links=False, unfurl_media=False,
                                metadata=dict(event_type=EVENT, event_payload=payload(item)))
        except SlackError as exc:
            if exc.code in ("not_sent", "ratelimited", "not_in_channel", "is_archived",
                            "missing_scope", "invalid_auth", "token_revoked", "account_inactive"):
                row.pop("sending", None)
            raise
        if result["channel"] != channel or not TS.fullmatch(result["ts"]):
            raise SlackError()
        self._delivered(row, key, result["ts"], item)

    def _retry(self, retry, epoch, exc):
        attempt = retry.get("attempt", 0) + 1
        delay = max(getattr(exc, "retry", 0), 60 * 2 ** attempt * random.uniform(.8, 1.2))
        return dict(attempt=attempt, after=self.now + delay, epoch=epoch)

    def sync(self, states):
        """Observe verified open/closed states; absence from a partial list is not closure."""
        with file_lock(self.lock):
            active = self.db.get("active", [])
            for number, opened in states.items():
                if type(number) is not int or number <= 0 or type(opened) is not bool:
                    raise ValueError("invalid PR state")
                row = self.db.get(str(number), {})
                if not opened and not row:
                    continue
                row["open"] = opened
                if opened:
                    row.pop("archived", None)
                self.db.put(str(number), row)
                if number not in active and (not row.get("archived") or row.get("out")):
                    active.append(number)
            self.db.put("active", active)
            self.now = time.time()
            retry = self.db.get("retry", {})
            if not active or self.now < retry.get("after", 0):
                return
            self.window = self.db.get("window", {})
            if self.now >= self.window.get("until", 0):
                self.window = dict(calls=0, until=self.now + 300)
            if self.window["calls"] > 19:
                return
            epoch = 0
            try:
                config = json.loads((self.root / "factory/config.local.json").read_text(encoding="utf-8"))
                if "slack" not in config:
                    return
                value = config["slack"].get("retry_epoch", 0)
                if type(value) is not int or value < 0:
                    raise SlackError()
                epoch = value
                if retry.get("epoch") != epoch:
                    retry = {}
                if retry.get("attempt", 0) >= 5:
                    return
                self._authenticate(config["slack"])
                self.confirmed_unsent = config["slack"].get("confirmed_unsent")
                for number in active.copy():
                    if number not in states:
                        continue
                    row = self.db.get(str(number))
                    local = row.get("retry", {})
                    if local.get("epoch") != epoch:
                        local = {}
                    if local.get("attempt", 0) >= 5 or self.now < local.get("after", 0):
                        continue
                    try:
                        self._sync_one(number, row)
                        row.pop("retry", None)
                    except (SlackError, ValueError, KeyError, IndexError, TypeError, AttributeError) as exc:
                        if isinstance(exc, SlackError) and exc.code in (
                                "ratelimited", "unavailable", "not_sent", "missing_scope",
                                "invalid_auth", "token_revoked", "account_inactive"):
                            raise
                        if isinstance(exc, SlackError) and exc.code == "invalid_cursor":
                            row.pop("page", None)
                            row.pop("list", None)
                        row["retry"] = self._retry(local, epoch, exc)
                    finally:
                        self.db.put(str(number), row)
                    active.remove(number)
                    if not row.get("archived"):
                        active.append(number)
                    self.db.put("active", active)
                self.db.put("retry", None)
            except Limit:
                self.db.put("retry", None)
                return
            except (SlackError, OSError, ValueError, KeyError, IndexError, TypeError, AttributeError) as exc:
                self.db.put("retry", self._retry(retry, epoch, exc))


def slack_time(ts):
    return datetime.fromtimestamp(int(ts.split(".")[0]), timezone.utc).replace(
        microsecond=int(ts.split(".")[1])).isoformat()


class Limit(Exception):
    pass
