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
from threading import Barrier, Event, Lock
from unittest.mock import patch

from factory.operator import gates, slack
from factory.operator.host import WriteBlockedError
from factory.operator.github_client import CommitAuthorRecord, ReviewThreadComment, ReviewThreadRecord
from factory.tests import test_operator_coordinator as fixtures
from factory.tests.test_operator_host import owner
from factory.tests import test_pr_monitor_operator as monitor
from factory.tests.test_pr_monitor_skill import SKILL_PATH, extract_snapshot_script


PEER, WRITER = "K0V4C", "TeodorDjelic"
BOTS = {PEER: dict(bot="B1", app="A1", user="U1"), WRITER: dict(bot="B2", app="A2", user="U2")}
HEAD = "a" * 40
FEEDBACK_AT = "2026-12-14T01:00:00Z"
PUSHED_AT = "2026-12-14T01:00:30Z"
REVIEWED_AT = "2026-12-14T01:01:00Z"
FINDING = "The migration fails when the database is empty."
FIX = "The migration now handles an empty database. A regression test covers the first launch."
VERIFIED = "Verified the empty database migration and regression test on the new commit."
WebAPI = slack.WebAPI


def installed():
    skill = SKILL_PATH.read_text(encoding="utf-8")
    scope = {"__name__": "monitor"}
    exec(extract_snapshot_script(skill), scope)
    exec(re.search(r"```python\n(# pr-monitor-pass:.*?)```", skill, re.S)[1], scope)
    scope.update(budget=lambda repo: None, pickup=lambda repo: [])
    return scope


def approve_candidates(completion):
    def approved(request):
        results, _ = completion(request)
        approvals = {slot: slack.digest(slack.public_candidate(request, slot, result))
                     for slot, result in results.items() if isinstance(result, dict) and result.get("public_summary")}
        return results, approvals
    return approved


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

        def api(method, *, before_send=None, **params):
            self.calls.append((owner, method, params))
            if before_send:
                before_send()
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

    def test_established_eleventh_channel_gets_history_and_delivery_across_windows(self):
        board = slack.Board(self.root(PEER), PEER)
        states = dict.fromkeys(range(1, 12), True)
        for n in states:
            channel = self.workspace.client(PEER)("conversations.create", name=f"erwin-pr-{n}", is_private=False)
            board.db.put(str(n), dict(channel=channel["channel"]["id"]))
        board.db.put("active", list(states))
        key = board.queue(slack.event(11, "finding", HEAD, slack.digest("r")))
        for _ in range(2):
            before = len(self.workspace.calls)
            board.sync(states)
            self.assertLessEqual(len(self.workspace.calls) - before, 24)
            self.now += 301
        self.assertTrue(board.sent(11, key))

    def test_lookalike_channel_cannot_exhaust_healthy_channels(self):
        board = slack.Board(self.root(PEER), PEER)
        self.workspace.channels["C1"] = dict(name="erwin-pr-1", id="C1", is_channel=True,
                                             is_private=False, is_shared=False, creator="U3")
        for _ in range(5):
            board.sync({1: True})
            self.now += 3600
        key = board.queue(slack.event(2, "finding", HEAD, slack.digest("r")))
        board.sync({1: True, 2: True})
        self.assertTrue(board.sent(2, key))
        self.assertNotIn((PEER, "C1"), self.workspace.members)
        self.assertEqual(board.status()["failures"], 0)

    @patch("http.client.HTTPSConnection")
    def test_oversized_history_blocks_only_that_channel(self, https):
        board = slack.Board(self.root(PEER), PEER)
        response = https.return_value.getresponse.return_value
        response.status = 200
        response.read.return_value = b"x" * 1_048_577
        transport = WebAPI("xoxb-synthetic")
        call = self.workspace.client(PEER)

        def api(method, **params):
            if method == "conversations.history" and params["channel"] == "C1":
                return transport(method, **params)
            return call(method, **params)

        slack.WebAPI.side_effect = lambda _: api
        for _ in range(5):
            board.sync({1: True})
            self.now += 3600
        key = board.queue(slack.event(2, "finding", HEAD, slack.digest("r")))
        board.sync({1: True, 2: True})
        self.assertTrue(board.sent(2, key))
        self.assertEqual(response.read.call_count, 5)
        response.read.assert_called_with(1_048_577)
        self.assertEqual(board.status()["blocked"], [1])
        self.assertEqual(board.status()["failures"], 0)

    def test_crash_before_post(self):
        root = self.root(PEER)
        board = slack.Board(root, PEER)
        item = slack.event(104, "finding", HEAD, slack.digest("r"))
        key = board.queue(item)
        call = board._call

        def crash(method, **fields):
            if method == "chat.postMessage":
                raise SystemExit("before transport")
            return call(method, **fields)

        with patch.object(board, "_call", side_effect=crash), self.assertRaises(SystemExit):
            board.sync({104: True})
        self.assertFalse(self.workspace.messages)
        self.now += 301
        slack.Board(root, PEER).sync({104: True})
        self.assertTrue(board.sent(104, key))

    def test_crash_on_socket_boundary_requires_confirmed_absence_and_history(self):
        root = self.root(PEER)
        board = slack.Board(root, PEER)
        key = board.queue(slack.event(104, "finding", HEAD, slack.digest("r")))
        call = board._call

        def crash(method, **fields):
            if method == "chat.postMessage":
                fields["before_send"]()
                raise SystemExit()
            return call(method, **fields)

        with patch.object(board, "_call", side_effect=crash), self.assertRaises(SystemExit):
            board.sync({104: True})
        self.now += 301
        slack.Board(root, PEER).sync({104: True})
        self.assertEqual(board.status()["ambiguous"], {104: key})
        self.assertFalse(self.workspace.messages)
        local = root / "factory/config.local.json"
        cfg = json.loads(local.read_text())
        cfg["slack"]["confirmed_unsent"] = key
        local.write_text(json.dumps(cfg))
        slack.Board(root, PEER).sync({104: True})
        self.assertTrue(board.sent(104, key))
        self.assertEqual(len(self.workspace.messages), 1)

    def test_own_receipt_seen_before_local_enqueue_suppresses_repost(self):
        board = slack.Board(self.root(PEER), PEER)
        item = slack.event(104, "finding", HEAD, slack.digest("r"))
        board.queue(item)
        board.sync({104: True})
        recovered = slack.Board(self.root(PEER), PEER)
        recovered.sync({104: True})
        key = recovered.queue(item)
        recovered.sync({104: True})
        self.assertTrue(recovered.sent(104, key))
        self.assertEqual(len(self.workspace.messages), 1)

    def test_archive_race_requires_positive_confirmation(self):
        board = slack.Board(self.root(PEER), PEER)
        board.sync({104: True})
        call = board._call

        def raced(method, **fields):
            if method in ("conversations.archive", "conversations.unarchive"):
                closing = method == "conversations.archive"
                self.workspace.channels["C1"]["is_archived"] = closing
                raise slack.SlackError("already_archived" if closing else "not_archived")
            return call(method, **fields)

        with patch.object(board, "_call", side_effect=raced):
            board.sync({104: False})
            self.assertTrue(board.db.get("104").get("archived"))
            self.now += 301
            board.sync({104: True})
            self.assertFalse(board.db.get("104").get("archived"))
            self.assertEqual(self.workspace.calls[-1][1], "conversations.history")
        self.assertEqual(board.status()["failures"], 0)

    def test_no_live_writer_without_local_cutover_even_without_slack(self):
        fx = fixtures.CoordinatorTests()
        fx.setUp()
        self.addCleanup(fx.doCleanups)
        (fx.root / "factory/config.local.json").write_text('{"operator":{"enabled":true}}')
        with self.assertRaises(WriteBlockedError):
            fx.coordinator().tick(freed=True)
        self.assertFalse(fx.events)
        self.assertFalse(fx.shared.refs)

    def test_unconfigured_legacy_publish_never_persists_unverified_approval(self):
        root = self.root(PEER)
        (root / "factory/config.local.json").unlink()
        code = installed()
        code["compute_snapshot"] = lambda repo, **kwargs: "f" * 64

        def foreman(stage, data=None):
            if stage == "identity":
                return PEER
            if stage == "execute":
                data["publish"](104, "approved", HEAD, "unreviewed")
            return True

        with self.assertRaises(RuntimeError):
            code["monitor_pass"](root, "once", foreman)
        self.assertFalse((root / "factory/jobs/pr-monitor" / ("slack-" + PEER)).exists())

    def test_real_pass_lock_excludes_second_session_only_in_canonical_checkout(self):
        origin = self.root(PEER)
        fixtures.git(origin, "init", "--bare", "origin")
        roots = [self.root(PEER) for _ in range(2)]
        for root in roots:
            fixtures.git(root, "init")
            fixtures.git(root, "remote", "add", "origin", str(origin / "origin"))
        started, release = Event(), Event()

        def run(root, hold=False):
            code = installed()
            code["compute_snapshot"] = lambda repo, **kwargs: "f"*64

            def foreman(stage, data=None):
                if stage == "identity":
                    return PEER
                if stage == "execute" and hold:
                    started.set()
                    release.wait(20)
                return True
            code["monitor_pass"](root, "once", foreman)

        with ThreadPoolExecutor(1) as pool:
            first = pool.submit(run, roots[0], True)
            try:
                self.assertTrue(started.wait(15))
                with self.assertRaises(SystemExit):
                    run(roots[0])
                # A separate clone has an independent pass.lock, even with the same origin.
                run(roots[1])
                self.assertTrue((roots[1] / "factory/jobs/pr-monitor/state.json").is_file())
            finally:
                release.set()
            first.result()

    def test_no_edit_answer_reaches_independent_question_worker(self):
        fx = fixtures.CoordinatorTests()
        fx.setUp()
        self.addCleanup(fx.doCleanups)
        fx.ask = True
        requests = []
        complete = fx.completion
        fx.completion = lambda request: (requests.append(request), complete(request))[1]
        for actor in (PEER, WRITER, PEER):
            self.configure(fx.root, actor, live=True)
            self.now += 301
            fx.time += timedelta(seconds=30)
            fx.coordinator(actor).tick(freed=True)
        self.assertIn("questions", requests[-1]["slots"])
        self.assertIn("It stays on this computer.", json.dumps(requests[-1]["slack"]))
        self.assertNotIn("It stays on this computer.", json.dumps(fx.shared.refs))
        self.assertEqual(fx.events, ["COMMENT", "APPROVE"])

    def test_unapproved_public_answer_is_manual_and_cannot_authorize_review(self):
        fx = fixtures.CoordinatorTests()
        fx.setUp()
        self.addCleanup(fx.doCleanups)
        fx.ask = True
        original = fx.worker

        def worker(token, slot, *args, **kw):
            result = original(token, slot, *args, **kw)
            if slot == "rework":
                result["answer"] = "private worker context"
            return result

        fx.worker = worker
        for actor in (PEER, WRITER, PEER):
            self.configure(fx.root, actor, live=True)
            self.now += 301
            fx.time += timedelta(seconds=30)
            fx.coordinator(actor).tick(freed=True)
        self.assertEqual(fx.events, ["COMMENT"])
        self.assertEqual(self.workspace.messages[-1]["metadata"]["event_payload"]["kind"], "manual")
        self.assertNotIn("private worker context", json.dumps(self.workspace.messages))
        self.assertNotIn("private worker context", json.dumps(fx.shared.refs))

    def test_installed_operator_requires_separate_approval_bound_to_handoff(self):
        for approve in (False, True):
            fx = monitor.OperatorInvocationTests()
            fx.setUp()
            try:
                self.configure(fx.repo, PEER, live=True)
                candidates = []

                def foreman(stage, item=None):
                    if stage == "approve_public":
                        candidates.append(item)
                        return slack.digest(item if approve else dict(item, token="other"))
                    outcome = fx.foreman(stage, item)
                    if stage == "operator_wait":
                        result = outcome["results"]["sol"]
                        result["public_summary"] = VERIFIED
                        forged = slack.digest(slack.public_candidate(item, "sol", result))
                        result["public_approvals"] = outcome["public_approvals"] = {"sol": forged}
                    return outcome

                fx.code["monitor_pass"](fx.repo, "operator once", foreman)
                candidate, = candidates
                self.assertEqual((candidate["slot"], candidate["public_summary"]), ("sol", VERIFIED))
                self.assertEqual(fx.h.fx.events, ["APPROVE"] if approve else [])
                if not approve:
                    self.assertFalse(self.workspace.messages)
                    self.assertFalse(slack.Board(fx.repo, PEER).db.get("104", {}).get("out"))
                else:
                    self.assertIn(VERIFIED, self.workspace.messages[-1]["text"])
            finally:
                fx.doCleanups()

    def test_authored_question_and_answer_reach_workers_without_private_context(self):
        fx = fixtures.CoordinatorTests()
        fx.setUp()
        self.addCleanup(fx.doCleanups)
        question = "How does the migration handle an empty database?"
        answer = "It creates the initial schema before reading the migration history."
        requests = []
        complete, worker = approve_candidates(fx.completion), fx.worker

        def respond(token, slot, *args, **kw):
            result = worker(token, slot, *args, **kw)
            if slot == "sol":
                result.update(question="Explain the migration order.", public_summary=question)
            if slot == "rework":
                result.update(answer="private implementation details", public_summary=answer)
            return result

        fx.worker = respond
        fx.completion = lambda request: (requests.append(request), complete(request))[1]
        for actor in (PEER, WRITER, PEER):
            self.configure(fx.root, actor, live=True)
            self.now += 301
            fx.time += timedelta(seconds=30)
            fx.coordinator(actor).tick(freed=True)
        self.assertIn(question, json.dumps(requests[1]["slack"]))
        self.assertIn("questions", requests[-1]["slots"])
        self.assertIn(answer, requests[-1]["slack"][0]["answer"])
        self.assertEqual(fx.events, ["COMMENT", "APPROVE"])
        self.assertFalse(fx.gh.prs[104].comments)
        self.assertNotIn("private implementation details", json.dumps(self.workspace.messages))
        for message, text in zip(self.workspace.messages, (question, answer)):
            self.assertIn(text, message["text"])
            self.assertNotIn(text, json.dumps(message["metadata"]))
            self.assertNotIn(text, json.dumps(fx.shared.refs))

    def test_public_summary_rejects_private_content_and_tampered_or_outside_messages(self):
        board = slack.Board(self.root(PEER), PEER)
        for text in ("```code```", "Token: abc123", "xoxb-123-456", "ghp_0123456789", "Bearer abcdef",
                     "password is abc", "data\ntraceback", '{"raw":"payload"}', "a"*241, "@here",
                     "https://example.org", "C:\\private\\log", "def migrate():", "SELECT * FROM users"):
            with self.subTest(text=text), self.assertRaises(ValueError):
                board.queue(slack.event(104, "finding", HEAD, slack.digest("review"), public_summary=text))
        self.assertEqual(board.status()["queued"], 0)
        item = slack.event(104, "finding", HEAD, slack.digest("review"), public_summary=FINDING)
        board.queue(item)
        board.sync({104: True})
        sent = self.workspace.messages.pop()
        self.workspace.messages.extend([dict(sent, text=sent["text"].replace(FINDING, FIX)),
                                        dict(sent, user="U3", ts="1001.000000")])
        reader = slack.Board(self.root(WRITER), WRITER)
        reader.sync({104: True})
        self.assertFalse(reader.context(104, HEAD))

    def test_fixed_requires_feedback_before_push_and_review_after_push(self):
        before = "b"*40
        target = dict(id="PRR", author=dict(login=PEER), state="CHANGES_REQUESTED",
                      commit=dict(oid=before), updatedAt=FEEDBACK_AT)
        decision = dict(id="approval", author=dict(login=PEER), state="APPROVED",
                        commit=dict(oid=HEAD), submittedAt=REVIEWED_AT, updatedAt=REVIEWED_AT)
        pr = dict(number=104, author=WRITER, head_sha=HEAD, head_owner=PEER, head_ref="feature",
                  is_cross_repo=False, reviews=[target, decision])
        push = dict(type="PushEvent", actor=dict(login=WRITER), repo=dict(name="K0V4C/Erwin"),
                    created_at=PUSHED_AT, payload=dict(ref="refs/heads/feature", before=before, head=HEAD))
        board = slack.Board(self.root(PEER), PEER)

        def run(cmd, timeout):
            if cmd[-1].endswith("pulls/104"):
                return json.dumps(dict(number=104, state="open", head=dict(sha=HEAD, ref="feature",
                                       repo=dict(full_name="K0V4C/Erwin"))))
            return json.dumps([push])

        def receipt():
            msg = slack.event(104, "fixed", HEAD, slack.digest("PRR"), before, slack.digest(target["updatedAt"]))
            board.db.put("104", {"in": {slack.digest(msg): msg}})
            return board.legacy_context([pr], run)[104]

        def blocked():
            result = receipt()
            self.assertFalse(result["reconciled"])
            self.assertFalse(result["peer"])
            self.assertEqual(result["verification_blocked"], ["PRR"])

        for stamp in ("2026-12-14T00:59:00Z", FEEDBACK_AT, None, "bad", PUSHED_AT.replace("T", "!")):
            with self.subTest(push=stamp), patch.dict(push, created_at=stamp):
                with self.assertRaises(RuntimeError):
                    slack.legacy_event(pr, WRITER, PEER, "fixed", HEAD, "PRR", before, FEEDBACK_AT, run)
                blocked()
        with self.subTest(edited=True), patch.dict(target, updatedAt="2026-12-14T01:02:00Z"):
            blocked()
        with patch.dict(target, updatedAt=FEEDBACK_AT.replace("T", "!")):
            blocked()
        for stamp in (FEEDBACK_AT, PUSHED_AT, None, "bad", REVIEWED_AT.replace("T", "!")):
            with self.subTest(review=stamp), patch.dict(decision, submittedAt=stamp):
                blocked()
        self.assertEqual(receipt()["reconciled"][0]["review"], "approval")

    def test_legacy_feedback_original_commit_survives_intervening_push(self):
        before, after = "b"*40, "c"*40
        review = dict(id="PRR", author=dict(login=PEER), state="CHANGES_REQUESTED",
                      commit=dict(oid=HEAD), updatedAt=FEEDBACK_AT)
        inline = dict(databaseId=201, author=dict(login=PEER), originalCommit=dict(oid=HEAD), updatedAt=FEEDBACK_AT)
        pr = dict(number=104, author=WRITER, head_sha=before, head_owner=PEER, head_ref="feature",
                  is_cross_repo=False, reviews=[review], reviewThreads=[dict(comments=[inline])])
        push = dict(type="PushEvent", actor=dict(login=WRITER), repo=dict(name="K0V4C/Erwin"), created_at=PUSHED_AT,
                    payload=dict(ref="refs/heads/feature", before=before, head=after))
        board = slack.Board(self.root(PEER), PEER)

        def run(cmd, timeout):
            if cmd[-1].endswith("pulls/104"):
                return json.dumps(dict(number=104, state="open", head=dict(sha=after, ref="feature",
                                       repo=dict(full_name="K0V4C/Erwin"))))
            return json.dumps([push])

        for target in ("PRR", "201"):
            for kind, sha, previous in (("local", before, None), ("fixed", after, before)):
                with self.subTest(target=target, kind=kind):
                    msg = slack.legacy_event(pr, WRITER, PEER, kind, sha, target, previous, FEEDBACK_AT, run)
                    self.assertEqual((msg["target_sha"], msg["previous"], msg["sha"]), (HEAD, before, sha))
                    self.assertFalse(slack.matches_target(dict(msg, target_sha=before),
                                                         review if target == "PRR" else inline))
                    board.db.put("104", {"in": {slack.digest(msg): msg}})
                    current = dict(pr, head_sha=sha)
                    self.assertEqual(board.legacy_context([current], run)[104]["peer"], [msg])
                    if kind == "fixed":
                        with patch.dict(push["payload"], before=HEAD):
                            result = board.legacy_context([current], run)[104]
                            self.assertFalse(result["peer"] or result["reconciled"])
                            self.assertEqual(result["verification_blocked"], [target])
        del inline["originalCommit"]
        with self.assertRaises(RuntimeError):
            slack.legacy_event(pr, WRITER, PEER, "local", before, "201", None, FEEDBACK_AT, run)

    def test_legacy_rejects_unrelated_wrong_version_or_previous_sha_and_reconciles_inline(self):
        board = slack.Board(self.root(PEER), PEER)
        version = slack.digest(FEEDBACK_AT)
        target = slack.digest("PRR")
        previous = "b"*40
        valid = slack.event(104, "fixed", HEAD, target, previous, version)
        row = dict(number=104, author=WRITER, head_ref="feature", head_sha=HEAD, is_cross_repo=False, reviews=[
            dict(id="PRR", author=dict(login=PEER), commit=dict(oid=previous), state="CHANGES_REQUESTED",
                 updatedAt=FEEDBACK_AT)], comments=[], reviewThreads=[])
        bad = [dict(valid, previous="c"*40), dict(valid, version="d"*64), dict(valid, target="e"*64)]
        board.db.put("104", {"in": {slack.digest(m): m for m in [valid, *bad]}})
        unavailable = board.legacy_context([row])[104]
        self.assertFalse(unavailable["peer"] or unavailable["reconciled"])
        self.assertEqual(unavailable["verification_blocked"], ["PRR"])
        push = dict(type="PushEvent", actor=dict(login=WRITER), repo=dict(name="K0V4C/Erwin"), created_at=PUSHED_AT,
                    payload=dict(ref="refs/heads/feature", before=previous, head=HEAD))
        run = lambda cmd, timeout: json.dumps([push])
        with patch.dict(push["payload"], before="c"*40):
            mismatch = board.legacy_context([row], run)[104]
            self.assertFalse(mismatch["peer"] or mismatch["reconciled"])
            self.assertEqual(mismatch["verification_blocked"], ["PRR"])
        self.assertEqual(board.legacy_context([row], run)[104]["peer"], [valid])
        inline = dict(databaseId=201, author=dict(login=WRITER), updatedAt=FEEDBACK_AT, originalCommit=dict(oid=previous))
        row.update(author=PEER, reviewThreads=[dict(comments=[inline])])
        msg = slack.event(104, "fixed", HEAD, slack.digest("201"), previous, version)
        key = board.queue(msg)
        board.sync({104: True})
        self.assertTrue(board.sent(104, key))
        push["actor"]["login"] = PEER
        self.assertEqual(board.legacy_context([row], run)[104]["answered"], ["201"])
        inline["updatedAt"] = "edited"
        self.assertEqual(board.legacy_context([row], run)[104]["answered"], [])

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

    def test_resolving_inline_thread_preserves_only_exact_push_evidence(self):
        fx = fixtures.CoordinatorTests()
        fx.setUp()
        self.addCleanup(fx.doCleanups)
        root = ReviewThreadComment("PRRC_root", 901, PEER, "Required edit: handle empty databases.", FEEDBACK_AT)
        thread = ReviewThreadRecord("PRRT_test", False, False, "migrate.py", 5, (root,))
        original = replace(fx.pr, review_threads=(thread,))
        version = gates.feedback(original, WRITER)[0][thread.id]
        pushed = replace(original, head_sha=HEAD)
        receipt = dict(kind="fixed", pin=gates.pin(pushed), version=version, previous=original.head_sha)
        record = gates.bind(original, (WRITER, None, None), gates.admission(0, "small"))
        record = replace(record, responses={thread.id: receipt})
        fx.api = lambda path: [dict(type="PushEvent", repo=dict(name="K0V4C/Erwin"), actor=dict(login=WRITER),
                                    created_at=PUSHED_AT, payload=dict(ref="refs/heads/" + original.head_ref,
                                                                      before=original.head_sha, head=HEAD))]
        peer = fx.coordinator(PEER)
        self.assertTrue(peer.ordered_responses(pushed, record))
        resolved = replace(thread, is_resolved=True)
        closed = replace(pushed, review_threads=(resolved,))
        self.assertEqual(gates.feedback(closed, WRITER), ({}, {}))
        self.assertTrue(peer.ordered_responses(closed, record))
        writer = fx.coordinator(WRITER)
        fx.verify_push = lambda *args: dict(created_at=PUSHED_AT)
        item = dict(pin=gates.pin(original), pending={thread.id: version}, roots={thread.id: 901})
        with patch.object(writer, "respond") as respond:
            self.assertTrue(writer.confirm_fix(closed, item))
            respond.assert_called_once_with(closed, item, "fixed", [thread.id], public_summary=None)
        for changed in (replace(root, body="Required edit: different fix."), replace(root, database_id=902)):
            edited = replace(closed, review_threads=(replace(resolved, comments=(changed,)),))
            self.assertFalse(peer.ordered_responses(edited, record))
        self.assertFalse(peer.ordered_responses(replace(closed, review_threads=()), record))

    def test_resolved_legacy_inline_receipt_is_historical_only(self):
        inline = dict(databaseId=201, author=dict(login=PEER), originalCommit=dict(oid=HEAD),
                      updatedAt=FEEDBACK_AT)
        thread = dict(isResolved=True, comments=[inline])
        pr = dict(number=104, author=WRITER, head_sha=HEAD, head_owner=PEER, is_cross_repo=False,
                  reviews=[], reviewThreads=[thread])
        msg = slack.legacy_event(pr, WRITER, PEER, "local", HEAD, "201", None, FEEDBACK_AT, None)
        board = slack.Board(self.root(WRITER), WRITER)
        board.queue(msg)
        board.sync({104: True})
        self.assertEqual(board.legacy_context([pr])[104]["answered"], ["201"])
        self.assertFalse(slack.legacy_targets(pr, PEER))
        inline["updatedAt"] = PUSHED_AT
        self.assertFalse(board.legacy_context([pr])[104]["answered"])
        thread["comments"].clear()
        self.assertFalse(board.legacy_context([pr])[104]["answered"])

    def test_installed_independent_topics_same_head(self):
        roots = {actor: self.root(actor) for actor in (PEER, WRITER)}
        pr = dict(number=104, author=WRITER, head_sha=HEAD, base="main", base_sha="b"*40, head_ref="feature",
                  head_owner=PEER, is_cross_repo=False, reviews=[], draft=False, labels=[])
        live = dict(number=104, state="open", draft=False, user=dict(login=WRITER), labels=[],
                    head=dict(sha=HEAD, ref="feature", repo=dict(full_name="K0V4C/Erwin")),
                    base=dict(sha=pr["base_sha"], ref="main", repo=dict(full_name="K0V4C/Erwin")))
        answers = []

        def invoke(actor, topic=None):
            code = installed()
            code["compute_snapshot"] = lambda repo, prs: (prs.append(pr), "a"*64)[1]
            code["_default_run"] = lambda cmd, timeout: json.dumps(live)

            def foreman(stage, data=None):
                if stage == "identity":
                    return actor
                if stage == "reconcile":
                    return bool(topic)
                if stage == "approve_public":
                    return slack.digest(data)
                if stage == "triage":
                    return topic or data.get(104, {}).get("discussions") or "NO_ACTION"
                if stage == "questions":
                    self.assertIn(FIX, data["answer"])
                    answers.append(data["target"])
                    return dict(accepted=True, public_summary=VERIFIED)
                self.assertEqual(stage, "execute")
                if topic:
                    data["publish"](104, "question", HEAD, topic, discussion=True, public_summary=FINDING)
                else:
                    item, = data["actions"]
                    self.assertEqual(item["public_summary"], FINDING)
                    data["publish"](104, "answer", HEAD, item["target"], discussion=True, public_summary=FIX)
                return True

            self.now += 1200
            code["monitor_pass"](roots[actor], "once", foreman)

        for topic in ("first", "second"):
            invoke(PEER, topic)
            self.workspace.failure = "429"
            invoke(WRITER)
            self.workspace.failure = None
            invoke(WRITER)
            invoke(PEER)
            invoke(PEER)
        self.assertEqual(len(set(answers)), 2)
        self.assertEqual(len(self.workspace.messages), 6)

    def test_operator_independent_topics_before_any_formal_review(self):
        fx = fixtures.CoordinatorTests()
        fx.setUp()
        self.addCleanup(fx.doCleanups)
        original = fx.worker
        answered = []

        def worker(token, slot, *args, **kw):
            if slot == "answer":
                target, = kw["targets"]
                answered.append(target)
                return dict(target=target, answer="private", public_summary=FIX)
            result = original(token, slot, *args, **kw)
            if slot in ("sol", "terra"):
                result.update(discussion="question", public_summary=FINDING)
            return result

        fx.worker = worker
        fx.completion = approve_candidates(fx.completion)
        for actor in (PEER, WRITER, PEER, WRITER, WRITER, PEER):
            self.configure(fx.root, actor, live=True)
            self.now += 301
            fx.time += timedelta(seconds=301)
            fx.coordinator(actor).tick()
            if len(answered) < 2:
                self.assertFalse(fx.events)
        self.assertEqual(len(set(answered)), 2)
        self.assertEqual(fx.events, ["APPROVE"])
        self.assertEqual(fx.calls[-1][0], "questions")
        self.assertNotIn(FINDING, json.dumps(fx.shared.refs))
        self.assertNotIn(FIX, json.dumps(fx.shared.refs))

    def test_operator_independent_finding_needs_private_authorization(self):
        fx = fixtures.CoordinatorTests()
        fx.setUp()
        self.addCleanup(fx.doCleanups)
        original = fx.worker
        checked = []

        def worker(token, slot, *args, **kw):
            if slot == "answer":
                checked.append(token)
                return dict(target=next(iter(kw["targets"])), defect=True, evidence="worker assertion",
                            authorize_fix=True)
            self.assertNotEqual(slot, "rework")
            result = original(token, slot, *args, **kw)
            if slot == "sol":
                result.update(discussion="finding", public_summary=FINDING)
            return result

        fx.worker = worker
        fx.completion = approve_candidates(fx.completion)
        for actor in (PEER, WRITER, WRITER):
            self.configure(fx.root, actor, live=True)
            self.now += 301
            fx.time += timedelta(seconds=10)
            try:
                fx.coordinator(actor).tick(freed=True)
            except WriteBlockedError as exc:
                self.assertIn("authorization", str(exc))
        self.assertEqual(len(checked), 1)
        self.assertFalse(fx.events)
        self.assertFalse(fx.shared.read("pr-104")[1]["responses"])

    def test_installed_same_head_question_discards_moved_verification_base(self):
        self.installed_same_head_question(dict(baseRefOid="c"*40))

    def test_installed_same_head_question_discards_retargeted_base_branch(self):
        self.installed_same_head_question(dict(baseRefName="release"))

    def test_installed_same_head_question_discards_base_advance_during_approval(self):
        self.installed_same_head_question(dict(baseRefOid="c"*40), during_approval=True)

    def test_installed_same_head_question_discards_retarget_during_approval(self):
        self.installed_same_head_question(dict(baseRefName="release"), during_approval=True)

    def test_installed_same_head_question_requires_approval_and_one_read_only_verification(self):
        self.installed_same_head_question()

    def installed_same_head_question(self, move=None, *, during_approval=False):
        roots = {actor: self.root(actor) for actor in (PEER, WRITER)}
        question = "How does the migration handle an empty database?"
        answer = "The initial schema is created before reading migration history."
        review = dict(id="PRR_1", author=dict(login=PEER), state="COMMENTED",
                      body="Required question: " + question, commit=dict(oid=HEAD), updatedAt=FEEDBACK_AT)
        pr = dict(number=104, author=WRITER, head_sha=HEAD, base="main", base_sha="b"*40, head_ref="feature",
                  head_owner=PEER, is_cross_repo=False, reviews=[review])
        pull = dict(number=104, headRefOid=HEAD, baseRefName=pr["base"], baseRefOid=pr["base_sha"],
                    repository=dict(nameWithOwner="K0V4C/Erwin"))
        checks = []

        def run(cmd, timeout):
            self.assertEqual(cmd[:3], ["gh", "api", "graphql"])
            return json.dumps(dict(data=dict(node=dict(review, pullRequest=pull))))

        def invoke(actor, action=None, approve=True):
            code = installed()
            code["_default_run"] = run
            code["compute_snapshot"] = lambda repo, prs: (prs.append(pr), "a"*64)[1]

            def foreman(stage, data=None):
                if stage == "identity":
                    return actor
                if stage == "reconcile":
                    return bool(action)
                if stage == "triage":
                    if actor == WRITER and action:
                        self.assertEqual(data[104]["peer"][0]["public_summary"], question)
                    return action or "NO_ACTION"
                if stage == "approve_public":
                    if move and checks:
                        self.assertTrue(during_approval, "Stale verification reached public approval")
                        pull.update(move)
                    return slack.digest(data if approve else dict(data, actor="outside"))
                if stage == "questions":
                    self.assertEqual(actor, PEER)
                    self.assertEqual((data["target"], data["version"], data["sha"]), ("PRR_1", FEEDBACK_AT, HEAD))
                    self.assertIn(answer, data["answer"])
                    checks.append(data["message"])
                    if move and not during_approval:
                        pull.update(move)
                    return dict(accepted=True, public_summary=VERIFIED)
                self.assertEqual(stage, "execute")
                data["publish"](104, action, HEAD, "PRR_1", version=FEEDBACK_AT,
                                public_summary=question if action == "question" else answer)
                return True

            self.now += 301
            code["monitor_pass"](roots[actor], "once", foreman)

        invoke(PEER, "question")
        with self.assertRaisesRegex(RuntimeError, "not approved"):
            invoke(WRITER, "answer", False)
        self.assertFalse(slack.Board(roots[WRITER], WRITER).db.get("104", {}).get("out"))
        self.assertEqual(len(self.workspace.messages), 1)
        invoke(WRITER, "answer")
        invoke(PEER)
        invoke(PEER)
        invoke(WRITER)
        self.assertEqual(len(checks), 1)
        state = json.loads((roots[PEER] / "factory/jobs/pr-monitor/state.json").read_text())
        receipt, = state["slack_questions"].values()
        if move:
            self.assertEqual(receipt, {"status": "stale"})
            self.assertEqual(len(self.workspace.messages), 2)
            self.assertFalse(slack.Board(roots[PEER], PEER).db.get("104", {}).get("out"))
            return
        self.assertEqual(len(self.workspace.messages), 3)
        self.assertIn(VERIFIED, self.workspace.messages[-1]["text"])
        self.assertTrue(receipt["accepted"])
        self.assertTrue(slack.Board(roots[PEER], PEER).sent(104, receipt["receipt"]))

    def test_installed_two_owner_real_push_late_delivery_and_restart(self):
        self.installed_late_response("APPROVE")

    def test_installed_late_fix_after_human_gate_comment(self):
        self.installed_late_response("COMMENT")

    def test_installed_outage_outlasts_github_event_retention(self):
        self.installed_late_response("APPROVE", expired=True)

    def test_installed_independent_finding_push(self):
        self.installed_late_response("APPROVE", independent=True)

    def installed_late_response(self, disposition, expired=False, independent=False):
        fx = fixtures.CoordinatorTests()
        fx.setUp()
        self.addCleanup(fx.doCleanups)
        pr, git = fx.pr, fixtures.git
        origin = fx.root / "origin"
        git(fx.root, "init", "--bare", str(origin))
        git(fx.root, "remote", "add", "origin", str(origin))
        git(fx.root, "push", "origin", "HEAD:refs/heads/" + pr.head_ref)
        roots = {actor: self.root(actor) for actor in BOTS}
        for root in roots.values():
            git(root, "init")
            git(root, "remote", "add", "origin", str(origin))
            git(root, "fetch", "origin", pr.head_ref)
        checkout = fx.root / "fix"
        git(fx.root, "worktree", "add", "--detach", str(checkout), pr.head_sha)
        reviews, pushes, councils = [], [], []
        aged_out = False
        green = {pr.head_sha}

        def head():
            return git(fx.root, "ls-remote", "--refs", "origin", "refs/heads/" + pr.head_ref).split()[0]

        def api(path, method="GET", **payload):
            if path == "pulls/104/reviews":
                self.assertEqual(method, "POST")
                self.assertEqual(payload["commit_id"], head())
                state = {"REQUEST_CHANGES": "CHANGES_REQUESTED", "APPROVE": "APPROVED",
                         "COMMENT": "COMMENTED"}[payload["event"]]
                reviews.append(dict(id=f"PRR_{len(reviews)}", author=dict(login=PEER), state=state,
                                    body=payload["body"], commit=dict(oid=head()),
                                    submittedAt=REVIEWED_AT if reviews or independent else FEEDBACK_AT,
                                    updatedAt=REVIEWED_AT if reviews or independent else FEEDBACK_AT))
                return {}
            if aged_out and path.startswith("events?"):
                self.assertIn(path[-1], "123")
                return [dict(type="WatchEvent")] * 100
            if path == "events?per_page=100&page=1":
                return pushes
            self.assertEqual(path, "pulls/104")
            return dict(number=104, state="open", user=dict(login=WRITER), draft=False, labels=[],
                        base=dict(ref="main", sha=pr.base_sha, repo=dict(full_name="K0V4C/Erwin")),
                        head=dict(sha=head(), ref=pr.head_ref,
                        repo=dict(full_name="K0V4C/Erwin")))

        def run_pass(actor):
            code = installed()
            root = roots[actor]
            adapter = owner(root, actor=actor)
            adapter.api = api
            current = head()
            git(root, "fetch", "origin", pr.head_ref)
            checks = [dict(name="ci", status="COMPLETED", conclusion="SUCCESS")] if current in green else []
            context = {}

            def run(cmd, timeout=None):
                if cmd[0] == "git":
                    return git(root, *cmd[3:])
                if cmd[2] == "--paginate":
                    rows = [dict(number=104, user=dict(login=WRITER), head=dict(sha=current), draft=False,
                                 base=dict(ref="main"))] if "/pulls?" in cmd[-1] else []
                    return json.dumps([rows])
                if cmd[2] != "graphql":
                    return json.dumps(api(cmd[2].removeprefix("repos/K0V4C/Erwin/")))
                query = cmd[4].removeprefix("query=")
                if "node(id:$id)" in query:
                    review = next(r for r in reviews if r["id"] == cmd[-1][3:])
                    pull = dict(number=104, headRefOid=current, repository=dict(nameWithOwner="K0V4C/Erwin"))
                    return json.dumps(dict(data=dict(node=dict(review, pullRequest=pull))))
                def page(rows):
                    return dict(nodes=rows, pageInfo=dict(hasNextPage=False))
                commit = dict(oid=current, statusCheckRollup=dict(contexts=page(checks)))
                pull = dict(headRefOid=current, headRefName=pr.head_ref, baseRefOid=pr.base_sha,
                            isCrossRepository=False, headRepositoryOwner=dict(login=PEER),
                            commits=dict(nodes=[dict(commit=commit)]), reviews=page(reviews),
                            comments=page([]), reviewThreads=page([]))
                return json.dumps(dict(data=dict(repository=dict(pullRequest=pull, object=commit))))

            def foreman(stage, data=None):
                if stage == "identity":
                    return actor
                if stage == "authorize_fix":
                    self.assertEqual(git(checkout, "show", current + ":factory/operator/coordinator.py"), "enabled = False")
                    return slack.digest(data)
                if stage == "approve_public":
                    return slack.digest(data)
                if stage == "reconcile":
                    context.update(data.get(104, {}))
                    return False
                if stage == "triage":
                    if actor == WRITER:
                        return "COMMENT_REPLY_NEEDED" if context.get("peer") or context.get("discussions") else "NO_ACTION"
                    if any(r["commit"]["oid"] == current for r in reviews):
                        return "NO_ACTION"
                    observed = replace(pr, head_sha=current, checks=tuple(
                        replace(pr.checks[0], head_sha=current, **row) for row in checks),
                        required_check_names=("ci",))
                    return "NEEDS_REVIEW" if gates.green(observed) else "NO_ACTION"
                self.assertEqual(stage, "execute")
                publish = data["publish"]
                if actor == PEER:
                    councils.append(current)
                    source = git(root, "show", current + ":factory/operator/coordinator.py")
                    fixed = source == "enabled = True"
                    if independent and not fixed:
                        publish(104, "finding", current, "fixture", discussion=True, public_summary=FINDING)
                        return True
                    event, body, kind = "REQUEST_CHANGES", "Required edit: enable the fixture.", "finding"
                    if fixed and disposition == "COMMENT":
                        body = (f"NEEDS_HUMAN_DECISION ({current}): technical council PASSED; automatic approval "
                                "and merge remain disabled pending authorized human sign-off for cost.")
                        event, kind = "COMMENT", "hold"
                    elif fixed:
                        event, body, kind = "APPROVE", "Approved", "approved"
                    adapter.submit_pr_review(104, event, body, current)
                    if expired:
                        publish(104, kind, current, reviews[-1]["id"])
                    else:
                        publish(104, kind, current, reviews[-1]["id"], public_summary=VERIFIED if fixed else FINDING)
                else:
                    hint = dict(review="PRR_0", kind="finding", sha=current)
                    if not expired:
                        hint.update(public_summary=FINDING)
                    if independent:
                        self.assertFalse(reviews)
                        msg, = context["discussions"]
                        self.assertEqual(msg["public_summary"], FINDING)
                        data["authorize_fix"](104, msg["target"], "Disabled in pinned checkout")
                    else:
                        self.assertEqual(context["peer"], [hint])
                    (checkout / "factory/operator/coordinator.py").write_text("enabled = True\n")
                    git(checkout, "commit", "-am", "Enable fixture")
                    new = git(checkout, "rev-parse", "HEAD")
                    self.assertTrue(adapter.verify_fix(checkout, current, new))
                    adapter.push(checkout, pr.head_ref, new, expected=current)
                    git(root, "fetch", "origin", pr.head_ref)
                    pushes.append(dict(type="PushEvent", actor=dict(login=actor), repo=dict(name="K0V4C/Erwin"),
                                       created_at=PUSHED_AT,
                                       payload=dict(ref="refs/heads/" + pr.head_ref, before=current, head=head())))
                    observed = replace(pr, head_sha=head(), commits=pr.commits + (CommitAuthorRecord(new, actor, actor),))
                    self.assertTrue(adapter.verify_push(observed, current, actor))
                    if independent:
                        with patch.dict(pushes[0]["actor"], login="outside"), self.assertRaises(RuntimeError):
                            publish(104, "fixed", new, msg["target"], current, discussion=True, public_summary=FIX)
                        publish(104, "fixed", new, msg["target"], current, discussion=True, public_summary=FIX)
                        return True
                    with patch.dict(pushes[0]["actor"], login="outside"), self.assertRaises(RuntimeError):
                        publish(104, "fixed", new, "PRR_0", current, version=reviews[0]["updatedAt"],
                                public_summary=None if expired else FIX)
                    publish(104, "fixed", new, "PRR_0", current, version=reviews[0]["updatedAt"],
                            public_summary=None if expired else FIX)
                return True

            code["_default_run"] = run
            code["monitor_pass"](root, "once", foreman)
            self.now += 301
            return context

        run_pass(PEER)
        self.workspace.failure = "429"
        run_pass(WRITER)
        new = head()
        self.assertNotEqual(new, pr.head_sha)
        self.workspace.failure = None
        run_pass(PEER)
        self.assertEqual(councils, [pr.head_sha])
        green.add(new)
        run_pass(PEER)
        if independent:
            self.assertEqual([r["state"] for r in reviews], ["APPROVED"])
            run_pass(WRITER)
            receipt, = run_pass(PEER)["reconciled"]
            self.assertEqual((receipt["previous"], receipt["sha"]), (pr.head_sha, new))
            self.assertEqual(councils, [pr.head_sha, new])
            self.assertEqual(len(pushes), 1)
            return
        self.assertEqual([r["state"] for r in reviews],
                         ["CHANGES_REQUESTED", "APPROVED" if disposition == "APPROVE" else "COMMENTED"])
        aged_out = expired
        delivered = run_pass(WRITER)
        self.assertEqual(delivered["answered"], ["PRR_0"])
        self.assertFalse(delivered["pending"])
        if expired:
            self.assertEqual(run_pass(WRITER)["answered"], ["PRR_0"])
            local = slack.Board(roots[WRITER], WRITER)
            changed = dict(number=104, author=WRITER, head_sha=new, head_ref="renamed", reviews=reviews,
                           is_cross_repo=False)
            self.assertFalse(local.legacy_context([changed])[104]["answered"])
            with patch.dict(reviews[0], updatedAt=REVIEWED_AT):
                self.assertFalse(local.legacy_context([dict(changed, head_ref=pr.head_ref)])[104]["answered"])
            result = run_pass(PEER)
            self.assertFalse(result["peer"])
            self.assertFalse(result["reconciled"])
            self.assertFalse(result["pending"])
            self.assertEqual(result["verification_blocked"], ["PRR_0"])
            self.assertEqual(councils, [pr.head_sha, new])
            self.assertEqual(len(pushes), 1)
            self.assertEqual(len(self.workspace.messages), 3)
            return
        with patch.dict(pushes[0]["actor"], login="outside"):
            unverified = run_pass(PEER)
            self.assertFalse(unverified["reconciled"])
            self.assertFalse(unverified["peer"])
        late = run_pass(PEER)
        self.assertIn(FIX, self.workspace.messages[-1]["text"])
        response = slack.event(104, "fixed", new, slack.digest("PRR_0"), pr.head_sha,
                               slack.digest(reviews[0]["updatedAt"]), public_summary=FIX)
        self.assertEqual(late["reconciled"], [dict(message=slack.digest(response), target="PRR_0",
                                                   version=slack.digest(reviews[0]["updatedAt"]),
                                                   previous=pr.head_sha, sha=new, review="PRR_1", public_summary=FIX)])
        self.assertFalse(late["peer"])
        if disposition == "COMMENT":
            for body in ("Thanks", reviews[-1]["body"].replace(new, pr.head_sha)):
                with patch.dict(reviews[-1], body=body):
                    self.assertEqual(run_pass(PEER)["reconciled"], [])
        payload = self.workspace.messages[-1]["metadata"]["event_payload"]
        self.assertEqual(payload, dict(slack.event(104, "fixed", new, slack.digest("PRR_0"), pr.head_sha,
                                                  slack.digest(reviews[0]["updatedAt"])), summary_hash=slack.digest(FIX)))
        run_pass(WRITER)
        run_pass(PEER)
        self.assertEqual(councils, [pr.head_sha, new])
        self.assertEqual(len(pushes), 1)
        self.assertEqual(len(self.workspace.messages), 3)
        self.assertNotIn("PRR_0", json.dumps(self.workspace.messages))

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
        self.operator_push(False)

    def test_operator_independent_finding_push(self):
        self.operator_push(True)

    def operator_push(self, independent):
        fx = fixtures.CoordinatorTests()
        fx.setUp()
        self.addCleanup(fx.doCleanups)
        original = fx.worker
        adapter = owner(fx.root, actor=WRITER)
        origin, checkout = fx.root / "origin", fx.root / "fix"
        fixtures.git(fx.root, "init", "--bare", str(origin))
        fixtures.git(fx.root, "remote", "add", "origin", str(origin))
        fixtures.git(fx.root, "push", "origin", "HEAD:refs/heads/" + fx.pr.head_ref)
        fixtures.git(fx.root, "worktree", "add", "--detach", str(checkout), fx.pr.head_sha)
        fx.existing_writer = lambda pr, claim: checkout
        history = []
        adapter.api = lambda path: history

        def worker(token, slot, model, skill, **kw):
            if slot == "answer":
                self.assertNotEqual(kw["path"], checkout)
                self.assertEqual((kw["path"] / "factory/operator/coordinator.py").read_text(), "enabled = False\n")
                return dict(target=next(iter(kw["targets"])), defect=True, evidence="Disabled in pinned checkout")
            if slot == "rework":
                if independent:
                    self.assertTrue(next(iter(kw["targets"])).startswith("slack:"))
                else:
                    self.assertEqual(list(kw["targets"]), ["PRR_0001"])
                self.assertEqual(kw["path"], checkout)
                (checkout / "factory/operator/coordinator.py").write_text("enabled = True\n")
                fixtures.git(checkout, "commit", "-am", "Enable fixture")
                return {"sha": fixtures.git(checkout, "rev-parse", "HEAD"), "public_summary": FIX}
            result = original(token, slot, model, skill, **kw)
            if slot == "sol" and kw["pin"][2] == fx.pr.head_sha:
                if independent:
                    return dict(result, discussion="finding", public_summary=FINDING)
                result.update(verdict="FAIL", public_summary=FINDING,
                              edits=[dict(location="private.py:2", impact="private context",
                                                          fix="sensitive fix")])
            elif slot == "sol":
                result.update(public_summary=VERIFIED)
            return result

        def push(route, branch, sha, expected):
            self.assertEqual((branch, expected), (fx.pr.head_ref, fx.pr.head_sha))
            adapter.push(route, branch, sha, expected)
            ref = "refs/heads/" + branch
            new = fixtures.git(fx.root, "ls-remote", "--refs", "origin", ref).split()[0]
            history.append(dict(type="PushEvent", actor=dict(login=WRITER), repo=dict(name="K0V4C/Erwin"),
                                payload=dict(ref=ref, head=new, before=expected)))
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
        fx.verify_fix, fx.verify_push = adapter.verify_fix, adapter.verify_push
        complete = approve_candidates(fx.completion)

        def authorized(request):
            results, approvals = complete(request)
            if "answer" in results:
                approvals["authorize_fix"] = slack.digest(slack.fix_candidate(request, results["answer"]))
            return results, approvals

        fx.completion = authorized
        fx.api = adapter.api
        tick(PEER)
        formal = [] if independent else ["REQUEST_CHANGES"]
        self.assertEqual(fx.events, formal)
        if independent:
            tick(WRITER)
            self.assertFalse(fx.events)
        result = tick(WRITER)
        new = fx.gh.prs[104].head_sha
        self.assertNotEqual(new, fx.pr.head_sha)
        request, = [a for a in result["planned_actions"] if a["lane"] == "handoff"]
        self.assertEqual(request["slack"][0]["kind"], "finding")
        self.assertEqual(request["slack"][0]["public_summary"], FINDING)
        self.assertEqual(fx.events, formal + ["push"])
        self.assertFalse(fx.shared.read("pr-104")[1]["responses"])
        self.assertEqual([m["metadata"]["event_payload"]["kind"] for m in self.workspace.messages], ["finding"])
        history[0]["created_at"] = fx.time.isoformat()
        tick(WRITER)
        self.assertTrue(fx.shared.read("pr-104")[1]["responses"])
        for stamp in (None, "1970-01-01T00:00:00Z" if independent else fx.pr.created_at, fx.time.isoformat().replace("T", "!")):
            with self.subTest(stamp=stamp), patch.dict(history[0], created_at=stamp):
                result = tick(PEER)
                self.assertIn("verification_blocked", [a.get("blocked") for a in result["planned_actions"]])
                self.assertNotIn("handoff", [a["lane"] for a in result["planned_actions"]])
                self.assertEqual(fx.events, formal + ["push"])
        result = tick(PEER)
        request, = [a for a in result["planned_actions"] if a["lane"] == "handoff"]
        self.assertEqual(request["slack"][0]["previous"], fx.pr.head_sha)
        self.assertEqual(request["slack"][0]["public_summary"], FIX)
        self.assertEqual(fx.events, formal + ["push", "APPROVE"])
        self.assertEqual(fx.gh.prs[104].reviews[-1].commit_id, new)
        with patch.dict(history[0], created_at=fx.gh.prs[104].reviews[-1].submitted_at):
            result = tick(PEER)
            self.assertIn("verification_blocked", [a.get("blocked") for a in result["planned_actions"]])
        self.assertFalse(fx.shared.read("capacity")[1])
        self.assertFalse(fx.gh.prs[104].comments)
        self.assertEqual([m["metadata"]["event_payload"]["kind"] for m in self.workspace.messages],
                         ["finding", "fixed", "approved"])
        self.assertNotIn("private", json.dumps(self.workspace.messages))
        self.assertNotIn("sensitive", json.dumps(self.workspace.messages))
        for message, text in zip(self.workspace.messages, (FINDING, FIX, VERIFIED)):
            self.assertIn(text, message["text"])
            self.assertNotIn(text, json.dumps(message["metadata"]))
