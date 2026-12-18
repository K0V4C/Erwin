"""Offline Slack workspace, installed monitor pass and two independent coordinator journals."""

import json
import os
import re
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from dataclasses import replace
from datetime import timedelta
from pathlib import Path
from threading import Barrier, Lock
from unittest.mock import patch

from factory.operator import slack
from factory.operator.github_client import CommitAuthorRecord
from factory.tests import test_operator_coordinator as fixtures
from factory.tests.test_pr_monitor_skill import SKILL_PATH, extract_snapshot_script


PEER, WRITER = "K0V4C", "TeodorDjelic"
BOTS = {PEER: dict(bot="B1", app="A1", user="U1"), WRITER: dict(bot="B2", app="A2", user="U2")}
HEAD = "a" * 40


class TransportTests(unittest.TestCase):
    @patch("http.client.HTTPSConnection")
    def test_fixed_https_header_only_metadata_reads_and_no_redirect_or_error_leak(self, https):
        connection = https.return_value
        response = connection.getresponse.return_value
        response.status = 200
        response.read.return_value = b'{"ok":true,"messages":[]}'
        token = "xoxb-" + "synthetic" * 3
        client = slack.WebAPI(token)
        client("conversations.history", channel="C1", include_all_metadata="true")
        https.assert_called_once_with("slack.com", timeout=5)
        args, kwargs = connection.request.call_args
        self.assertEqual(args, ("GET", "/api/conversations.history?channel=C1&include_all_metadata=true"))
        self.assertEqual(kwargs["headers"]["Authorization"], "Bearer " + token)
        for status in (302, 429, 503):
            response.status = status
            response.getheader.return_value = "960"
            with self.assertRaises(slack.SlackError) as err:
                client("chat.postMessage", channel="C1", text="summary")
            self.assertEqual(err.exception.retry, 960 if status == 429 else 0)
            self.assertNotIn(token, str(err.exception))
        self.assertEqual(connection.request.call_count, 4)
        self.assertEqual(connection.close.call_count, 4)
        with self.assertRaises(slack.SlackError):
            slack.WebAPI("not-a-bot")


class Workspace:
    def __init__(self):
        self.channels, self.messages, self.members = {}, [], set()
        self.calls = []
        self.lock = Lock()
        self.race = self.failure = None
        self.team = "T1"

    def client(self, owner):
        pin = BOTS[owner]

        def api(method, **params):
            self.calls.append((owner, method, params))
            if method == "auth.test":
                return dict(team_id=self.team, bot_id=pin["bot"], user_id=pin["user"])
            if method == "bots.info":
                bot = next(b for b in BOTS.values() if b["bot"] == params["bot"])
                return dict(bot=dict(id=bot["bot"], user_id=bot["user"], app_id=bot["app"], deleted=False))
            if method == "conversations.list":
                rows = list(self.channels.values())
                if self.race:
                    self.race.wait(timeout=10)
                return dict(channels=rows, response_metadata=dict(next_cursor=""))
            if method == "conversations.create":
                with self.lock:
                    if any(c["name"] == params["name"] for c in self.channels.values()):
                        raise slack.SlackError("name_taken")
                    cid = "C" + str(len(self.channels) + 1)
                    self.channels[cid] = dict(id=cid, name=params["name"], is_channel=True,
                                              is_private=params["is_private"], is_shared=False,
                                              is_archived=False, creator=pin["user"])
                    self.members.add((owner, cid))
                    return dict(channel=self.channels[cid])
            cid = params["channel"]
            channel = self.channels[cid]
            if method == "conversations.info":
                return dict(channel=dict(channel, is_member=(owner, cid) in self.members))
            if method == "conversations.join":
                self.members.add((owner, cid))
                return dict(channel=channel)
            if method in ("conversations.archive", "conversations.unarchive"):
                channel["is_archived"] = method == "conversations.archive"
                return {}
            assert (owner, cid) in self.members and not channel["is_archived"]
            if method == "conversations.history":
                assert params["include_all_metadata"] == "true"
                rows = [m for m in reversed(self.messages) if m["channel"] == cid
                        and float(m["ts"]) > float(params["oldest"])]
                start = int(params.get("cursor", 0))
                cursor = str(start + 2) if len(rows) > start + 2 else ""
                return dict(messages=rows[start:start + 2], response_metadata=dict(next_cursor=cursor))
            assert method == "chat.postMessage"
            if self.failure == "429":
                raise slack.SlackError("ratelimited", 900)
            ts = f"{1000 + len(self.messages)}.000000"
            self.messages.append(dict(params, ts=ts, type="message", user=pin["user"],
                                      bot_id=pin["bot"], app_id=pin["app"], team="T1"))
            if self.failure == "lost":
                raise slack.SlackError()
            return dict(channel=cid, ts=ts)

        return api


class SlackTests(unittest.TestCase):
    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.workspace = Workspace()
        self.now = 1800000000
        self.stack.enter_context(patch.object(slack, "WebAPI", side_effect=self.workspace.client))
        self.stack.enter_context(patch.object(slack, "read_private_token_file", side_effect=lambda p: p.stem))
        self.stack.enter_context(patch.object(slack.time, "time", side_effect=lambda: self.now))

    def root(self, owner):
        tmp = self.stack.enter_context(tempfile.TemporaryDirectory(dir=Path.home() if os.name == "nt" else None))
        root = Path(tmp).resolve()
        (root / "factory").mkdir()
        self.configure(root, owner)
        return root

    @staticmethod
    def configure(root, owner, live=False):
        cfg = dict(slack=dict(team="T1", owner=owner, bots=BOTS),
                   operator=dict(enabled=live, monitor_cutover=live))
        (root / "factory/config.local.json").write_text(json.dumps(cfg))

    def test_racing_create_join_archive_and_reopen_keep_identity_and_history(self):
        owners = [slack.Board(self.root(actor), actor) for actor in BOTS]
        self.workspace.race = Barrier(2)
        with ThreadPoolExecutor(2) as pool:
            list(pool.map(lambda b: b.sync({104: True}), owners))
        self.workspace.race = None
        owners[0].queue(slack.event(104, "finding", HEAD, slack.digest("review")))
        for owner in owners:
            owner.sync({104: True})
        self.assertEqual(self.workspace.members, {(PEER, "C1"), (WRITER, "C1")})
        self.assertEqual(len(self.workspace.channels), 1)
        channel = self.workspace.channels["C1"]
        self.assertEqual(channel["name"], "erwin-pr-104")
        owners[0].sync({})
        self.assertFalse(channel["is_archived"])
        owners[1].sync({104: False})
        self.assertTrue(channel["is_archived"])
        owners[0].sync({104: True})
        self.assertFalse(channel["is_archived"])
        self.assertEqual(len(self.workspace.messages), 1)

    def test_restart_after_rate_limit_and_ambiguous_post_never_replays(self):
        root = self.root(PEER)
        item = slack.event(104, "finding", HEAD, slack.digest("review"))
        board = slack.Board(root, PEER)
        key = board.queue(item)
        self.workspace.failure = "429"
        board.sync({104: True})
        before = len(self.workspace.calls)
        self.now += 899
        slack.Board(root, PEER).sync({104: True})
        self.assertEqual(len(self.workspace.calls), before)
        self.now += 1
        self.workspace.failure = "lost"
        slack.Board(root, PEER).sync({104: True})
        self.assertFalse(board.sent(104, key))
        self.now += 1000
        self.workspace.failure = None
        restarted = slack.Board(root, PEER)
        restarted.sync({104: True})
        self.assertTrue(restarted.sent(104, key))
        self.assertFalse(restarted.context(104, HEAD))
        with ThreadPoolExecutor(2) as pool:
            list(pool.map(lambda _: (restarted.queue(item), restarted.sync({104: True})), range(2)))
        self.assertEqual(len(self.workspace.messages), 1)

    def test_call_cap_and_exhaustion_keep_outbox_until_owner_recovery(self):
        root = self.root(PEER)
        item = slack.event(104, "finding", HEAD, slack.digest("review"))
        board = slack.Board(root, PEER)
        board.queue(item)
        self.workspace.team = "WRONG"
        for _ in range(9):
            board.sync({104: True})
            self.now += 3600
        self.assertEqual(len(self.workspace.calls), 5)
        self.assertEqual(board.status()["queued"], 1)
        self.assertFalse(self.workspace.channels)
        self.workspace.team = "T1"
        local = root / "factory/config.local.json"
        cfg = json.loads(local.read_text())
        cfg["slack"]["retry_epoch"] = 1
        local.write_text(json.dumps(cfg))
        states = dict.fromkeys(range(104, 115), True)
        board.sync(states)
        board.sync(states)
        self.assertLessEqual(len(self.workspace.calls) - 5, 24)
        self.assertEqual(board.status()["queued"], 0)
        self.assertEqual(len(self.workspace.messages), 1)

    def test_reject_lookalike_channel_and_duplicate_or_wrong_app_pins(self):
        root = self.root(PEER)
        board = slack.Board(root, PEER)
        local = root / "factory/config.local.json"
        for field, bad in (("app", "A2"), ("app", "A7"), ("user", "U8"), ("bot", "B2")):
            self.configure(root, PEER)
            cfg = json.loads(local.read_text())
            cfg["slack"]["bots"][PEER][field] = bad
            local.write_text(json.dumps(cfg))
            board.sync({104: True})
            self.now += 3600
        self.assertFalse(self.workspace.channels)
        self.configure(root, PEER)
        self.workspace.channels["C1"] = dict(name="erwin-pr-104", id="C1", is_channel=True,
                                             is_private=False, is_shared=True, creator="U3")
        board.sync({104: True})
        self.assertFalse(self.workspace.members)
        self.assertEqual(self.workspace.calls[-1][1], "conversations.info")

    def test_sender_team_app_user_echo_and_public_text_never_become_instructions(self):
        author = slack.Board(self.root(PEER), PEER)
        reader = slack.Board(self.root(WRITER), WRITER)
        item = slack.event(104, "finding", HEAD, slack.digest("review"))
        author.queue(item)
        author.sync({104: True})
        valid, = self.workspace.messages
        for idx, field in enumerate(("user", "team", "bot_id", "app_id", "text", "edited", "metadata")):
            forged = dict(valid, ts=f"{1001+idx}.000000", **{field: "public chat"})
            if field != "metadata":
                forged["metadata"] = dict(valid["metadata"], event_payload=dict(item, target=slack.digest(idx)))
            self.workspace.messages.append(forged)
        for _ in range(4):
            reader = slack.Board(reader.root, WRITER)
            reader.sync({104: True})
        self.assertEqual(reader.context(104, HEAD), [item])
        self.assertEqual(reader.context(104, "b"*40), [])
        self.assertEqual(reader.db.get("104")["read"], "1007.000000")
        self.assertNotIn("public chat", json.dumps(reader.db.get("104")))
        with self.assertRaises(ValueError):
            reader.queue(dict(item, kind="post arbitrary source"))
        self.workspace.team = "T2"
        reader.queue(slack.event(104, "manual", HEAD, slack.digest("review")))
        self.now += 301
        reader.sync({104: True})
        self.assertEqual(self.workspace.calls[-1][1], "auth.test")
        self.assertEqual(len(self.workspace.messages), 8)

    def test_installed_legacy_pass_consumes_pinned_finding_once_and_queues_only_safe_reply(self):
        sender = slack.Board(self.root(PEER), PEER)
        root = self.root(WRITER)
        skill = SKILL_PATH.read_text(encoding="utf-8")
        scope = {"__name__": "monitor"}
        exec(extract_snapshot_script(skill), scope)
        exec(re.search(r"```python\n(# pr-monitor-pass:.*?)```", skill, re.S)[1], scope)
        row = dict(number=104, head_sha=HEAD, author=WRITER, is_cross_repo=False, head_owner=PEER, reviews=[
            dict(id="PRR_1", author=dict(login=PEER), commit=dict(oid=HEAD), state="CHANGES_REQUESTED")])

        def snapshot(repo, *, prs):
            prs.append(row)
            return "f" * 64

        scope.update(compute_snapshot=snapshot, budget=lambda repo: None, pickup=lambda repo: [])
        calls = []

        def foreman(stage, data=None):
            if stage == "identity":
                return WRITER
            if stage == "triage":
                hints = data.get(104, {}).get("peer")
                if hints and not calls:
                    self.assertEqual(hints, [dict(kind="finding", sha=HEAD, review="PRR_1")])
                    return ["COMMENT_REPLY_NEEDED"]
                return "NO_ACTION"
            if stage == "execute":
                calls.append(data["actions"])
                data["publish"](104, "fixed", "b"*40, "PRR_1", HEAD)
                return True

        run = scope["monitor_pass"]
        run(root, "once", foreman)
        sender.queue(slack.event(104, "finding", HEAD, slack.digest("PRR_1")))
        sender.sync({104: True})
        run(root, "5m", foreman)
        run(root, "once", foreman)
        self.assertEqual(calls, [["COMMENT_REPLY_NEEDED"]])
        self.assertEqual(len(self.workspace.messages), 2)
        self.assertNotIn("PRR_1", json.dumps(self.workspace.messages))

    def test_no_edit_outage_does_not_publish_github_chat_or_authorize_questions(self):
        fx = fixtures.CoordinatorTests()
        fx.setUp()
        self.addCleanup(fx.doCleanups)
        fx.ask = True
        original = fx.worker

        def worker(token, slot, *args, **kw):
            result = original(token, slot, *args, **kw)
            if slot == "rework":
                result.update(summary="local", answer="Private worker text")
            return result

        def tick(actor):
            self.configure(fx.root, actor, live=True)
            self.now += 1200
            fx.time += timedelta(seconds=30)
            fx.coordinator(actor).tick(freed=True)

        fx.worker = worker
        tick(PEER)
        self.workspace.failure = "429"
        tick(WRITER)
        tick(PEER)
        self.assertEqual(fx.events, ["COMMENT"])
        self.assertEqual(slack.Board(fx.root, WRITER).status()["queued"], 1)
        self.workspace.failure = None
        tick(WRITER)
        tick(PEER)
        self.assertEqual(fx.events, ["COMMENT", "APPROVE"])
        self.assertEqual([s for s, _, _ in fx.calls].count("rework"), 1)
        self.assertEqual(fx.calls[-1][0], "questions")
        self.assertFalse(fx.gh.prs[104].comments)
        self.assertNotIn("Private worker text", json.dumps(self.workspace.messages))

    def test_two_owner_council_finding_verified_push_response_and_independent_approval(self):
        fx = fixtures.CoordinatorTests()
        fx.setUp()
        self.addCleanup(fx.doCleanups)
        original = fx.worker
        new = None

        def worker(token, slot, model, skill, **kw):
            if slot == "rework":
                self.assertEqual(list(kw["targets"]), ["PRR_0001"])
                return {"sha": new}
            result = original(token, slot, model, skill, **kw)
            if slot == "sol" and kw["pin"][2] == fx.pr.head_sha:
                result.update(verdict="FAIL", edits=[dict(location="private.py:2", impact="private context",
                                                          fix="sensitive fix")])
            return result

        def push(route, branch, sha, expected):
            self.assertEqual((branch, sha, expected), (fx.pr.head_ref, new, fx.pr.head_sha))
            fx.events.append("push")
            pr = fx.gh.prs[104]
            fx.gh.prs[104] = replace(pr, head_sha=new, commits=pr.commits + (CommitAuthorRecord(new, WRITER, WRITER),),
                                     checks=(replace(pr.checks[0], head_sha=new),))

        def tick(actor):
            self.configure(fx.root, actor, live=True)
            self.now += 301
            fx.time += timedelta(seconds=30)
            return fx.coordinator(actor).tick(freed=True)

        fx.worker, fx.push = worker, push
        fx.verify_fix = lambda route, old, sha: old == fx.pr.head_sha and sha == new
        fx.verify_push = lambda pr, old, actor: actor == WRITER and pr.head_sha == new and old == fx.pr.head_sha
        tick(PEER)
        self.assertEqual(fx.events, ["REQUEST_CHANGES"])
        fixtures.git(fx.root, "commit", "--allow-empty", "-m", "verified fix")
        new = fixtures.git(fx.root, "rev-parse", "HEAD")
        result = tick(WRITER)
        request, = [a for a in result["planned_actions"] if a["lane"] == "handoff"]
        self.assertEqual(request["slack"][0]["kind"], "finding")
        self.assertEqual(fx.events, ["REQUEST_CHANGES", "push"])
        tick(WRITER)
        result = tick(PEER)
        request, = [a for a in result["planned_actions"] if a["lane"] == "handoff"]
        self.assertEqual(request["slack"][0]["previous"], fx.pr.head_sha)
        self.assertEqual(fx.events, ["REQUEST_CHANGES", "push", "APPROVE"])
        self.assertEqual(fx.gh.prs[104].reviews[-1].commit_id, new)
        self.assertFalse(fx.shared.read("capacity")[1])
        self.assertFalse(fx.gh.prs[104].comments)
        self.assertEqual([m["metadata"]["event_payload"]["kind"] for m in self.workspace.messages],
                         ["finding", "fixed", "approved"])
        self.assertNotIn("private", json.dumps(self.workspace.messages))
        self.assertNotIn("sensitive", json.dumps(self.workspace.messages))
