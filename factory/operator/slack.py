"""Public PR working context. No GitHub credentials, commands or free-form text."""

import http.client
import json
import random
import re
import time
from pathlib import Path
from urllib.parse import urlencode

from .config import file_lock, resolve_me_and_peer
from .gates import digest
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
ANSWERS = {"local", "tested", "manual"}
TS = re.compile(r"[0-9]{1,12}\.[0-9]{6}")


def event(number, kind, sha, target, previous=None, version=None):
    previous = sha if previous is None else previous
    version = target if version is None else version
    if (type(number) is not int or number <= 0 or kind not in TEXT
            or not all(re.fullmatch("[0-9a-f]{40}", value) for value in (sha, previous))
            or not all(re.fullmatch("[0-9a-f]{64}", v) for v in (target, version))
            or (kind == "fixed") != (previous != sha)):
        raise ValueError("invalid PR event")
    return dict(number=number, kind=kind, sha=sha, previous=previous, target=target, version=version)


def summary(item):
    return f"PR #{item['number']} · {item['sha'][:10]} — {TEXT[item['kind']]}"


class SlackError(Exception):
    def __init__(self, code="unavailable", retry=0):
        super().__init__("Slack unavailable")
        self.code, self.retry = code, retry


class WebAPI:
    def __init__(self, token):
        if not re.fullmatch(r"xoxb-[A-Za-z0-9-]+", token):
            raise SlackError()
        self.token = token

    def __call__(self, method, **fields):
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
                connection.request("POST", path, json.dumps(fields).encode(), headers)
            response = connection.getresponse()
            if response.status == 429:
                raise SlackError("ratelimited", int(response.getheader("Retry-After") or 60))
            if response.status != 200:
                raise SlackError()
            raw = response.read(1_048_577)
            if len(raw) > 1_048_576:
                raise SlackError()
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

    def queue(self, item):
        item = event(**item)
        key = digest(item)
        with file_lock(self.lock):
            row = self.db.get(str(item["number"]), {})
            if key not in row.get("sent", {}):
                row.setdefault("out", {})[key] = item
                self.db.put(str(item["number"]), row)
                active = self.db.get("active", [])
                if item["number"] not in active:
                    self.db.put("active", active + [item["number"]])
        return key

    def sent(self, number, key):
        return key in self.db.get(str(number), {}).get("sent", {})

    def status(self):
        retry = self.db.get("retry", {})
        result = dict(queued=0, ambiguous=[], failures=retry.get("attempt", 0), retry_after=retry.get("after"))
        for n in self.db.get("active", []):
            row = self.db.get(str(n), {})
            result["queued"] += len(row.get("out", {}))
            if row.get("sending"):
                result["ambiguous"].append(n)
        return result

    def context(self, number, sha):
        row = self.db.get(str(number), {})
        return [msg for msg in row.get("in", {}).values() if msg["sha"] == sha]

    def legacy_context(self, prs):
        context = {}
        for pr in prs:
            n, head = pr["number"], pr["head_sha"]
            if pr["author"] not in (self.me, self.peer) or pr["is_cross_repo"] is not False:
                continue
            refs = {digest(r["id"]): r["id"] for r in pr["reviews"]
                    if (r.get("author") or {}).get("login") == self.peer
                    and (r.get("commit") or {}).get("oid") == head
                    and r["state"] in ("CHANGES_REQUESTED", "COMMENTED")}
            hints = []
            for msg in self.context(n, head):
                if pr["author"] == self.me:
                    if msg["kind"] in ("finding", "question") and msg["target"] in refs:
                        hints.append(dict(kind=msg["kind"], review=refs[msg["target"]], sha=head))
                elif msg["kind"] in ANSWERS | {"fixed"}:
                    hints.append(msg)
            row = self.db.get(str(n), {})
            if hints or row.get("sent") or row.get("out"):
                context[n] = dict(peer=hints, sent=list(row.get("sent", {})), queued=list(row.get("out", {})))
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
        info = self._call("conversations.info", channel=channel)["channel"]
        if (not re.fullmatch("C[A-Z0-9]+", channel) or info["id"] != channel or info["name"] != name
                or info["is_channel"] is not True or info["is_private"] is not False
                or info["is_shared"] is not False or info.get("is_ext_shared") or info.get("is_org_shared")
                or info.get("context_team_id", self.team) != self.team
                or info["creator"] not in {b["user"] for b in self.bots.values()}):
            raise SlackError()
        if info["is_archived"]:
            if not row["open"] and not row.get("out"):
                row["archived"] = True
                return None
            self._call("conversations.unarchive", channel=channel)
        row.pop("archived", None)
        if not info.get("is_member") or info["is_archived"]:
            joined = self._call("conversations.join", channel=channel)["channel"]
            if joined["id"] != channel:
                raise SlackError()
        return channel

    def _receive(self, number, row, msg):
        if (msg.get("type") != "message" or msg.get("subtype") not in (None, "bot_message")
                or "edited" in msg or "thread_ts" in msg or msg.get("team", self.team) != self.team):
            return
        try:
            meta = msg["metadata"]
            if meta["event_type"] != EVENT:
                return
            item = event(**meta["event_payload"])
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
                    row.setdefault("in", {})[key] = item
                elif key in row.get("out", {}):
                    self._delivered(row, key, msg["ts"])
        except (KeyError, TypeError, ValueError):
            return  # Untrusted public metadata is not a command or a prompt.

    @staticmethod
    def _delivered(row, key, ts):
        row.setdefault("sent", {})[key] = ts
        del row["out"][key]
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
            # An accepted POST may still be invisible. Absence is not proof of failure.
            return
        if "high" in row:
            row["read"] = row.pop("high")
        if not row.get("out"):
            if not row["open"]:
                self._call("conversations.archive", channel=channel)
                row["archived"] = True
            return
        if self.now < row.get("post_after", 0) or self.window["calls"] >= 24:
            return
        key, item = next(iter(row["out"].items()))
        row.update(sending=key, post_after=self.now + 1)
        self.db.put(str(number), row)
        try:
            result = self._call("chat.postMessage", channel=channel, text=summary(item), mrkdwn=False,
                                unfurl_links=False, unfurl_media=False,
                                metadata=dict(event_type=EVENT, event_payload=item))
        except SlackError as exc:
            if exc.code in ("not_sent", "ratelimited", "not_in_channel", "is_archived",
                            "missing_scope", "invalid_auth", "token_revoked", "account_inactive"):
                row.pop("sending")
            raise
        if result["channel"] != channel or not TS.fullmatch(result["ts"]):
            raise SlackError()
        self._delivered(row, key, result["ts"])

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
            row = None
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
                for number in active.copy():
                    if number not in states:
                        continue
                    row = self.db.get(str(number))
                    try:
                        self._sync_one(number, row)
                    finally:
                        self.db.put(str(number), row)
                        active.remove(number)
                        if not row.get("archived"):
                            active.append(number)
                        self.db.put("active", active)
                self.db.put("retry", None)
            except Limit:
                return
            except (SlackError, OSError, ValueError, KeyError, IndexError, TypeError, AttributeError) as exc:
                if row and isinstance(exc, SlackError) and exc.code == "invalid_cursor":
                    row.pop("page", None)
                    row.pop("list", None)
                    self.db.put(str(number), row)
                attempt = retry.get("attempt", 0) + 1
                delay = max(getattr(exc, "retry", 0), 60 * 2 ** attempt * random.uniform(.8, 1.2))
                self.db.put("retry", dict(attempt=attempt, after=self.now + delay, epoch=epoch))


class Limit(Exception):
    pass
