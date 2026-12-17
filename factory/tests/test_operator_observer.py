"""Offline behavioral & full-CLI lifecycle tests for factory.operator.observer (Slice 1 read-only)."""

from __future__ import annotations

import datetime as dt
import http.client
import io
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from textwrap import indent
from typing import Any
from unittest import mock

from factory.operator.comments import reconcile_comment_targets
from factory.operator.config import OperatorConfig, assert_valid_interval, load_operator_config
from factory.operator.github_client import (
    CanonicalReadError,
    CheckRecord,
    CommentRecord,
    CommitAuthorRecord,
    IssueRecord,
    PrBundle,
    ReviewRecord,
    ReviewThreadComment,
    ReviewThreadRecord,
    SubprocessGitHubReadClient,
    TickBudgetExhaustedError,
    read_remote_claims,
)
from factory.operator.observer import (
    ObserverStore,
    ShadowObserver,
    evaluate_ci_terminal_pass,
    evaluate_trust_and_holds,
    parse_cost_impact,
)
from factory.operator.receiver import (
    ReceiverClientError,
    ReceiverHTTPServer,
    ReceiverPullClient,
    StorageQuotaExceededError,
    WebhookReceiverStore,
    sign_payload,
    validate_private_dir,
    validate_webhook_delivery,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
TOK_K = "tok-kovac-secret-12345678"
TOK_T = "tok-teodor-secret-87654321"

BOLD_COST_BODY = """## Summary
- Clean read-only change

## Cost Impact
- **Cost-Spike Risk:** `low`
- **Runtime / Compute:** None
- **Azure / Cloud:** None
- **Third-Party APIs:** None
- **Database / Storage:** Local SQLite only
- **Egress / Bandwidth:** None
- **CI / Runners:** Standard existing workflow
- **AI Factory Spend:** Tracked via usage summary
"""

PLAIN_COST_BODY = """## Cost Impact
- Cost-Spike Risk: none
- Runtime / Compute: None
- Azure / Cloud: None
- Third-Party APIs: None
- Database / Storage: Local SQLite WAL
- Egress / Bandwidth: None
- CI / Runners: Existing workflows
- AI Factory Spend: Tracked automatically
"""


def _write_readonly_stub_gh(tmp_path: Path, state_file: Path, log_file: Path) -> Path:
    py_driver = tmp_path / "stub_gh.py"
    py_driver.write_text(
        """import json, sys
from pathlib import Path

state_path = Path(sys.argv[1])
log_path = Path(sys.argv[2])
args = sys.argv[3:]
with log_path.open("a", encoding="utf-8") as fh:
    fh.write(json.dumps(args) + "\\n")

# Hermetic read-only guard: fail IMMEDIATELY on any write HTTP verb!
for i, tok in enumerate(args):
    if tok in ("-X", "--method") and i + 1 < len(args) and args[i + 1].upper() != "GET":
        sys.stderr.write(f"FORBIDDEN WRITE CALL: {args}\\n")
        sys.exit(99)

state = json.loads(state_path.read_text(encoding="utf-8"))

def out(obj):
    print(json.dumps(obj))
    sys.exit(0)

if args == ["api", "user"]:
    out({"login": state["auth_login"]})

if args[0] == "api" and "/rules/branches/" in args[1]:
    if state.get("rules_error"):
        sys.stderr.write(state["rules_error"])
        sys.exit(1)
    page = int(next(a[5:] for a in args if a.startswith("page=")))
    rules = state.get("rules", [])
    out(rules[(page-1)*100:page*100])

if args[0] == "api" and "/protection/required_status_checks" in args[1]:
    req_err = state.get("required_checks_error")
    if req_err is not None:
        sys.stderr.write(req_err + "\\n")
        sys.exit(1)
    if "required_checks_raw" in state:
        out(state["required_checks_raw"])
    req = state.get("required_checks")
    if req is None:
        sys.stderr.write("HTTP 404: Branch not protected\\n")
        sys.exit(1)
    out({"contexts": req})

if args[0] == "api" and "/branches/" in args[1] and "/protection/" not in args[1]:
    br_err = state.get("branch_meta_error")
    if br_err is not None:
        sys.stderr.write(br_err + "\\n")
        sys.exit(1)
    if "branch_meta" in state:
        out(state["branch_meta"])
    sys.stderr.write("HTTP 404: Branch not found\\n")
    sys.exit(1)

if args[0] == "api" and args[1].startswith("repos/") and args[1].endswith("/pulls") and "/commits/" not in args[1]:
    out([{"number": int(k)} for k in state.get("prs", {}).keys()])

if args[0] == "api" and args[1].startswith("repos/") and args[1].endswith("/issues"):
    out(list(state.get("issues", {}).values()))

if args[0] == "api" and "/issues/" in args[1]:
    num = args[1].rsplit("/", 1)[-1]
    out(state["issues"][num])

if args[0] == "api" and "/commits/" in args[1] and "/pulls" in args[1]:
    sha = args[1].split("/commits/", 1)[1].split("/pulls", 1)[0]
    out(state.get("commit_pulls", {}).get(sha, []))

if args[:2] == ["api", "graphql"]:
    q = next((a.split("=", 1)[1] for a in args if a.startswith("query=")), "")
    n = next((a.split("=", 1)[1] for a in args if a.startswith("n=")), None)
    cursor = next((a.split("=", 1)[1] for a in args if a.startswith("c=")), None)
    pr = state["prs"][str(n)] if n is not None else None

    def feedback(nodes):
        for node in nodes:
            if "lastEditedAt" not in q:
                node.pop("lastEditedAt", None)
            if "databaseId:fullDatabaseId" not in q:
                node.pop("databaseId", None)
        return nodes

    if "mergeStateStatus" in q:
        if pr.get("return_null_pr"):
            out({"data": {"repository": {"pullRequest": None}}})
        calls = state.get("meta_calls", 0) + 1
        state["meta_calls"] = calls
        state_path.write_text(json.dumps(state), encoding="utf-8")
        base_ref = pr.get("drift_base_ref", "main") if calls > 1 else "main"
        body_val = pr.get("drift_body", pr["body"]) if calls > 1 else pr["body"]
        head_owner = pr.get("head_owner", "K0V4C")
        all_labels = pr.get("labels", [])
        first_chunk = all_labels[:50]
        lbl_has_next = len(all_labels) > 50
        label_nodes = pr["raw_label_nodes"] if "raw_label_nodes" in pr else [{"name": l} for l in first_chunk]
        metadata = {
            "number": int(n), "title": pr["title"], "body": body_val, "state": "OPEN",
            "isDraft": pr.get("is_draft", False), "isCrossRepository": False, "baseRefName": base_ref,
            "baseRefOid": pr["base_sha"], "headRefName": "factory/issue-104",
            "headRefOid": pr["head_sha"], "mergeable": "MERGEABLE", "mergeStateStatus": "CLEAN",
            "reviewDecision": pr.get("review_decision", "REVIEW_REQUIRED"),
            "createdAt": "2026-12-13T10:00:00Z", "merged": False, "mergeCommit": None,
            "author": {"login": pr["author"]},
            "headRepositoryOwner": {"login": head_owner} if head_owner is not None else None,
            "labels": {
                "pageInfo": {"hasNextPage": lbl_has_next, "endCursor": "50" if lbl_has_next else None},
                "nodes": label_nodes,
            },
        }
        metadata.update(pr.get("override_meta", {}))
        metadata.pop(pr.get("omit_meta"), None)
        out({"data": {"repository": {"pullRequest": metadata}}})

    if "labels(first:100" in q:
        all_labels = pr.get("labels", [])
        start = int(cursor) if cursor else 0
        chunk = all_labels[start : start + 50]
        has_next = (start + len(chunk)) < len(all_labels)
        out({"data": {"repository": {"pullRequest": {"labels": {
            "pageInfo": {"hasNextPage": has_next, "endCursor": str(start + len(chunk)) if has_next else None},
            "nodes": [{"name": l} for l in chunk],
        }}}}})

    if "on PullRequestReviewThread" in q:
        out({"data": {"node": {"comments": {
            "pageInfo": {"hasNextPage": False, "endCursor": None},
            "nodes": feedback(state["thread_page"]),
        }}}})

    if "comments(" in q and "reviewThreads" not in q:
        out({"data": {"repository": {"pullRequest": {"comments": {
            "pageInfo": {"hasNextPage": pr.get("bad_has_next", False), "endCursor": None},
            "nodes": feedback(pr.get("comments", [])),
        }}}}})

    if "reviews(" in q:
        out({"data": {"repository": {"pullRequest": {"reviews": {
            "pageInfo": {"hasNextPage": False, "endCursor": None}, "nodes": feedback(pr.get("reviews", [])),
        }}}}})

    if "reviewThreads(" in q:
        for thread in pr.get("review_threads", []):
            feedback(thread["comments"]["nodes"])
        out({"data": {"repository": {"pullRequest": {"reviewThreads": {
            "pageInfo": {"hasNextPage": False, "endCursor": None}, "nodes": pr.get("review_threads", []),
        }}}}})

    if "commits(" in q:
        out({"data": {"repository": {"pullRequest": {"commits": {
            "pageInfo": {"hasNextPage": False, "endCursor": None}, "nodes": pr.get("commits", []),
        }}}}})

    if "closingIssuesReferences(" in q:
        out({"data": {"repository": {"pullRequest": {"closingIssuesReferences": {
            "pageInfo": {"hasNextPage": False, "endCursor": None}, "nodes": pr.get("closing_issues", []),
        }}}}})

    if "statusCheckRollup" in q:
        oid = next((a.split("=", 1)[1] for a in args if a.startswith("oid=")), "")
        if oid in set(state.get("null_object_oids", [])):
            out({"data": {"repository": {"object": None}}})
        if state.get("null_rollup"):
            out({"data": {"repository": {"object": {"oid": oid, "statusCheckRollup": None}}}})
        checks = state.get("checks_by_oid", {}).get(oid, [])
        out({"data": {"repository": {"object": {"oid": oid, "statusCheckRollup": {"contexts": {
            "pageInfo": {"hasNextPage": False, "endCursor": None}, "nodes": checks,
        }}}}}})

sys.stderr.write(f"Unhandled stub_gh args: {args}\\n")
sys.exit(1)
""",
        encoding="utf-8",
    )
    wrapper = tmp_path / ("stub_gh.cmd" if os.name == "nt" else "stub_gh.sh")
    if os.name == "nt":
        wrapper.write_text(f'@echo off\n"{sys.executable}" "{py_driver}" "{state_file}" "{log_file}" %*\n', encoding="utf-8")
    else:
        wrapper.write_text(f'#!/usr/bin/env bash\n"{sys.executable}" "{py_driver}" "{state_file}" "{log_file}" "$@"\n', encoding="utf-8")
        os.chmod(wrapper, 0o755)
    return wrapper


def _claim_git_env(root: Path) -> dict[str, str]:
    # Real local endpoint validation, but only the stub below ever reads remote refs.
    directory = root / "fixture.git"
    subprocess.run(["git", "init", "--bare", str(directory)], capture_output=True, check=True)
    subprocess.run(["git", "--git-dir", str(directory), "config", "--local", "remote.origin.url",
                    "https://github.com/fixture/fork.git"], capture_output=True, check=True)
    return {
        "GIT_DIR": str(directory), "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "remote.origin.pushurl",
        "GIT_CONFIG_VALUE_0": "https://github.com/K0V4C/Erwin.git",
    }


def _write_readonly_stub_git(tmp_path: Path, log_file: Path, *, fail: bool = False) -> Path:
    py_driver = tmp_path / ("stub_git_fail.py" if fail else "stub_git.py")
    py_driver.write_text(
        f"""import json, sys
from pathlib import Path
args = sys.argv[1:]
with Path({str(log_file)!r}).open("a", encoding="utf-8") as fh:
    fh.write(json.dumps(args) + "\\n")
if "ls-remote" not in args:
    sys.stderr.write(f"FORBIDDEN GIT CALL: {{args}}\\n")
    sys.exit(99)
if {fail!r}:
    sys.stderr.write("simulated ls-remote failure\\n")
    sys.exit(1)
sys.exit(0)
""",
        encoding="utf-8",
    )
    wrapper = tmp_path / (("stub_git_fail" if fail else "stub_git") + (".cmd" if os.name == "nt" else ".sh"))
    if os.name == "nt":
        wrapper.write_text(f'@echo off\n"{sys.executable}" "{py_driver}" %*\n', encoding="utf-8")
    else:
        wrapper.write_text(f'#!/usr/bin/env bash\n"{sys.executable}" "{py_driver}" "$@"\n', encoding="utf-8")
        os.chmod(wrapper, 0o755)
    return wrapper


def _make_pr(**overrides) -> PrBundle:
    defaults = dict(
        number=104,
        title="Sanitize export paths",
        body=BOLD_COST_BODY,
        author="TeodorDjelic",
        state="OPEN",
        is_draft=False,
        is_cross_repository=False,
        head_repository_owner="K0V4C",
        base_ref="main",
        base_sha="a" * 40,
        head_ref="factory/issue-104",
        head_sha="b" * 40,
        mergeable="MERGEABLE",
        merge_state_status="CLEAN",
        created_at="2026-12-13T10:00:00Z",
        checks=(CheckRecord("factory-checks", "check_run", "COMPLETED", "SUCCESS", "b" * 40, "2026-12-13T10:05:00Z"),),
        commits=(CommitAuthorRecord("b" * 40, "TeodorDjelic", "web-flow", "feat: sanitize"),),
        linked_issue_numbers=(104,),
        linked_issue_authors={104: "TeodorDjelic"},
    )
    defaults.update(overrides)
    return PrBundle(**defaults)


class _FakeReadClient:
    def __init__(self, *, auth_login: str, prs: dict[int, PrBundle] | None = None, issues: dict[int, IssueRecord] | None = None) -> None:
        self.auth_login = auth_login
        self.prs = dict(prs or {})
        self.issues = dict(issues or {})
        self._req = 0

    @property
    def requests_used(self) -> int:
        return self._req

    def reset_tick_budget(self) -> None:
        self._req = 0

    def get_authenticated_login(self) -> str:
        self._req += 1
        return self.auth_login

    def list_open_prs(self) -> list[int]:
        self._req += 1
        return sorted(self.prs.keys())

    def list_prs_for_commit(self, head_sha: str) -> list[int]:
        self._req += 1
        return [n for n, p in self.prs.items() if p.head_sha == head_sha]

    def get_pr_bundle(self, pr_number: int) -> PrBundle:
        self._req += 1
        return self.prs[pr_number]

    def list_open_issues(self) -> list[IssueRecord]:
        self._req += 1
        return [self.issues[k] for k in sorted(self.issues.keys())]

    def get_issue(self, issue_number: int) -> IssueRecord:
        self._req += 1
        return self.issues[issue_number]


class TestCanonicalShadowReads(unittest.TestCase):
    """Restart the observer against the real read client and hermetic gh/git executables."""

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory(dir=Path.home() if os.name == "nt" else None)
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.cfg = OperatorConfig(
            mode="shadow", state_dir=root / "observer", repo_root=REPO_ROOT, min_target_read_interval_seconds=0,
        )
        self.now = dt.datetime(2026, 12, 14, tzinfo=dt.timezone.utc)
        self.sha = "b" * 40
        self.pr = {
            "title": "Offline PR", "author": self.cfg.peer, "body": BOLD_COST_BODY,
            "base_sha": "a" * 40, "head_sha": self.sha,
            "commits": [{"commit": {
                "oid": self.sha, "message": "change", "author": {"user": {"login": self.cfg.peer}},
                "committer": {"user": {"login": "web-flow"}},
            }}],
        }
        self.checks = [{"__typename": "CheckRun", "name": "build", "status": "COMPLETED", "conclusion": "SUCCESS"}]
        self.state = {
            "auth_login": self.cfg.operator, "prs": {"104": self.pr},
            "required_checks": ["build"], "checks_by_oid": {self.sha: self.checks},
        }
        self.state_file = root / "state.json"
        self.log = root / "calls.jsonl"
        self.git = _write_readonly_stub_git(root, self.log)
        self.git_env = _claim_git_env(root)
        self.client = SubprocessGitHubReadClient(
            self.cfg.repo, gh_executable=str(_write_readonly_stub_gh(root, self.state_file, self.log)),
        )

    def tick(self, seq, *, wait=0, idle=False):
        self.state_file.write_text(json.dumps(self.state), encoding="utf-8")
        observer = ShadowObserver(self.cfg, github_client=self.client, git_executable=str(self.git), clock=lambda: self.now)

        def poll(**kwargs):
            self.now += dt.timedelta(seconds=wait)
            return {
                "operator": self.cfg.operator, "receiver_generation": "test", "cursor_gap": False,
                "latest_seq": seq, "min_available_seq": 1 if seq else 0,
                "wake": None if idle or not seq else {
                    "operator": self.cfg.operator, "repo": self.cfg.repo, "dedup_key": f"{self.cfg.repo}:pr:104",
                    "seq": seq, "revision": seq, "target_kind": "pr", "target_number": 104, "head_sha": self.sha,
                },
            }

        pull = mock.Mock(spec=ReceiverPullClient)
        pull.poll_next.side_effect = poll
        with mock.patch.dict(os.environ, self.git_env):
            return observer.observe(pull_client=pull, wait_seconds=wait)

    def test_claim_lookup_uses_validated_push_endpoint_not_fetch_fork(self):
        with mock.patch.dict(os.environ, self.git_env):
            read_remote_claims(REPO_ROOT, git_executable=str(self.git))
            call = json.loads(self.log.read_text().strip())
            self.assertEqual(call[call.index("--refs") + 1], self.git_env["GIT_CONFIG_VALUE_0"])
            for override in (
                {"GIT_CONFIG_VALUE_0": "https://github.com/not/erwin.git"},
                {"GIT_CONFIG_COUNT": "2", "GIT_CONFIG_KEY_1": "remote.origin.pushurl",
                 "GIT_CONFIG_VALUE_1": "https://github.com/second/fork.git"},
            ):
                with self.subTest(override=override), mock.patch.dict(os.environ, override):
                    with self.assertRaises(CanonicalReadError):
                        read_remote_claims(REPO_ROOT, git_executable=str(self.git))
            self.assertEqual(len(self.log.read_text().splitlines()), 1)

    def test_closed_and_merged_pr_skip_deleted_base_and_advance(self):
        self.state["required_checks_error"] = "HTTP 404: Not Found"
        for seq, state in enumerate(("CLOSED", "MERGED"), 1):
            self.pr["override_meta"] = {"state": state, "merged": state == "MERGED", "baseRefName": "deleted"}
            result = self.tick(seq)
            self.assertEqual(result["observer_cursor"]["after_seq"], seq)
            self.assertEqual(result["api_requests_used"], 3)
            self.assertEqual(result["observations"][0]["classification"], "pr_closed_or_merged")
            self.assertIn(state.lower(), result["observations"][0]["summary"])
        self.assertNotIn("/branches/", self.log.read_text())
        self.assertNotIn("commits(first:", self.log.read_text())

    def comment(self, cid, minute, body, *, mine=False):
        return {
            "id": cid, "body": body, "author": {"login": self.cfg.operator if mine else self.cfg.peer},
            "createdAt": f"2026-12-14T00:{minute:02}:00Z", "lastEditedAt": None,
        }

    def thread(self, nodes, *, more=False):
        self.pr["author"] = self.cfg.operator
        self.pr["review_threads"] = [{
            "id": "PRRT_thread", "isResolved": False, "isOutdated": False, "path": "a.py", "line": 1,
            "comments": {"nodes": nodes, "pageInfo": {"hasNextPage": more, "endCursor": "next" if more else None}},
        }]

    def test_answered_top_level_edit_reopens_until_a_later_reply(self):
        self.pr["author"] = self.cfg.operator
        peer = self.comment("IC_peer", 1, "Question?")
        self.pr["comments"] = [peer, self.comment("IC_reply", 2, "<!-- erwin: Re: IC_peer -->", mine=True)]
        self.assertEqual(self.tick(1)["observations"][0]["unanswered_peer_count"], 0)
        peer.update(body="Additional question?", lastEditedAt="2026-12-14T00:03:00Z")
        edited = self.tick(2)["observations"][0]
        self.assertEqual(edited["classification"], "own_pr_feedback_pending")
        self.assertIn("new feedback", edited["summary"])
        self.pr["comments"].append(self.comment("IC_reply2", 4, "Re: IC_peer", mine=True))
        self.assertEqual(self.tick(3)["observations"][0]["unanswered_peer_count"], 0)
        del peer["lastEditedAt"]
        with self.assertRaises(CanonicalReadError):
            self.tick(4)
        self.assertEqual(ObserverStore(self.cfg.state_dir).get_after_seq(), 3)

    def test_removing_our_answers_reopens_without_new_peer_activity(self):
        peer = self.comment("IC_peer", 1, "Question?")
        self.pr["comments"] = [peer, self.comment("IC_reply", 2, "<!-- erwin: Re: IC_peer -->", mine=True)]
        nodes = [dict(self.comment("PRRC_root", 1, "Inline?"), databaseId=123),
                 dict(self.comment("PRRC_reply", 2, "Done", mine=True), databaseId=124)]
        self.thread(nodes)
        self.assertEqual(self.tick(1)["observations"][0]["unanswered_peer_count"], 0)
        self.pr["comments"].pop()
        nodes.pop()
        reopened = self.tick(2)["observations"][0]
        self.assertEqual(reopened["classification"], "own_pr_feedback_pending")
        self.assertEqual(reopened["unanswered_peer_count"], 2)
        self.assertNotIn("new feedback", reopened["summary"])
        peer.update(body="A new question?", lastEditedAt="2026-12-14T00:03:00Z")
        self.assertIn("new feedback", self.tick(3)["observations"][0]["summary"])

    def test_embedded_first_pages_count_against_query_limit(self):
        self.client.max_pages_per_query = 1
        for connection, expected_reads in (("labels", 1), ("thread", 5)):
            with self.subTest(connection=connection):
                if connection == "labels":
                    self.pr["labels"] = [f"label{i}" for i in range(50)] + ["later-label"]
                else:
                    self.pr["labels"] = []
                    self.thread([dict(self.comment("PRRC_root", 1, "Question?"), databaseId=123)], more=True)
                    self.state["thread_page"] = [dict(self.comment("PRRC_reply", 2, "Done", mine=True), databaseId=124)]
                self.state_file.write_text(json.dumps(self.state), encoding="utf-8")
                self.client.reset_tick_budget()
                start = len(self.log.read_text().splitlines()) if self.log.exists() else 0
                with self.assertRaisesRegex(CanonicalReadError, "max_pages_per_query"):
                    self.client.get_pr_bundle(104)
                calls = self.log.read_text().splitlines()[start:]
                self.assertEqual(len(calls), expected_reads)
                self.assertEqual(self.client.requests_used, expected_reads)
                self.assertFalse(any('"c=' in call for call in calls))

    def test_cap_two_reads_later_label_and_inline_comment(self):
        self.client.max_pages_per_query = 2
        self.pr["labels"] = [f"label{i}" for i in range(50)] + ["later-label"]
        self.thread([dict(self.comment("PRRC_root", 1, "Question?"), databaseId=123)], more=True)
        self.state["thread_page"] = [dict(self.comment("PRRC_reply", 2, "Done", mine=True), databaseId=124)]
        self.state_file.write_text(json.dumps(self.state), encoding="utf-8")
        bundle = self.client.get_pr_bundle(104)
        self.assertIn("later-label", bundle.labels)
        self.assertEqual(len(bundle.labels), 51)
        self.assertEqual([c.database_id for c in bundle.review_threads[0].comments], [123, 124])
        calls = [json.loads(line) for line in self.log.read_text().splitlines()]
        self.assertEqual(sum("c=50" in call for call in calls), 2)  # Both metadata snapshots.
        self.assertEqual(sum("c=next" in call for call in calls), 1)
        self.assertEqual(self.client.requests_used, len(calls))

    def test_answered_inline_edit_reopens_and_retains_numeric_root_across_pages(self):
        root = dict(self.comment("PRRC_root", 1, "Question?"), databaseId="4294967301")
        self.thread([root], more=True)
        self.state["thread_page"] = [dict(self.comment("PRRC_answer", 2, "Done", mine=True), databaseId=4294967302)]
        self.assertEqual(self.tick(1)["observations"][0]["unanswered_peer_count"], 0)
        root.update(body="What about Windows?", lastEditedAt="2026-12-14T00:03:00Z")
        edited = self.tick(2)["observations"][0]
        self.assertEqual(edited["classification"], "own_pr_feedback_pending")
        self.assertIn("new feedback", edited["summary"])
        self.assertNotIn("4294967301", json.dumps(edited))
        bundle = self.client.get_pr_bundle(104)
        target = reconcile_comment_targets(bundle, self.cfg.operator).targets[0]
        self.assertEqual(target.root_comment_database_id, 4294967301)
        self.assertEqual(target.latest_peer_comment_id, "PRRC_root")
        self.assertEqual(bundle.review_threads[0].comments[1].database_id, 4294967302)
        self.state["thread_page"].append(dict(self.comment("PRRC_done", 4, "Covered", mine=True), databaseId=22))
        self.assertEqual(self.tick(3)["observations"][0]["unanswered_peer_count"], 0)
        root["databaseId"] = True
        with self.assertRaises(CanonicalReadError):
            self.tick(4)

    def test_deleting_inline_followup_is_material_but_only_edits_and_additions_alert(self):
        root = dict(self.comment("PRRC_root", 1, "First?"), databaseId=10)
        nodes = [root, dict(self.comment("PRRC_second", 2, "Second?"), databaseId=11)]
        self.thread(nodes)
        self.assertEqual(self.tick(1)["observations"][0]["unanswered_peer_count"], 1)
        nodes.pop()
        removed = self.tick(2)["observations"][0]
        self.assertEqual(removed["classification"], "own_pr_feedback_pending")
        self.assertNotIn("new feedback", removed["summary"])
        root.update(body="Revised?", lastEditedAt="2026-12-14T00:03:00Z")
        self.assertIn("new feedback", self.tick(3)["observations"][0]["summary"])
        nodes.append(dict(self.comment("PRRC_third", 4, "Revised?"), databaseId=12))
        self.assertIn("new feedback", self.tick(4)["observations"][0]["summary"])
        self.assertEqual(self.tick(5)["observations"][0]["classification"], "no_change")

    def test_effective_required_checks_union_and_inaccessible_rules(self):
        required = {"context": "policy"}
        rule = {"type": "required_status_checks", "parameters": {"required_status_checks": [required]}}
        self.state["rules"] = [{"type": "deletion"}] * 100 + [rule]
        missing = self.tick(1)
        self.assertFalse(missing["observations"][0]["ci_passed"])
        self.assertNotEqual(missing["observations"][0]["classification"], "peer_pr_ready_for_review")
        self.assertEqual(missing["api_requests_used"], 12)  # login, full PR, second rules page
        self.checks.append(dict(self.checks[0], name="policy"))
        self.assertEqual(self.tick(2)["observations"][0]["classification"], "peer_pr_ready_for_review")
        build = self.checks.pop(0)
        self.assertFalse(self.tick(3)["observations"][0]["ci_passed"])
        self.checks[:] = [build]
        del self.state["required_checks"]  # No classic protection; the active rules still apply.
        self.assertFalse(self.tick(4)["observations"][0]["ci_passed"])
        self.checks.append(dict(build, name="policy"))
        required["integration_id"] = 123
        pinned = self.tick(5)["observations"][0]
        self.assertFalse(pinned["ci_passed"])
        self.assertIn("required_checks_unverified_rules", pinned["holds"])
        del required["integration_id"]
        self.assertTrue(self.tick(6)["observations"][0]["ci_passed"])
        self.state["rules_error"] = "HTTP 403: Forbidden"
        denied = self.tick(7)["observations"][0]
        self.assertFalse(denied["ci_passed"])
        self.assertIn("required_checks_unverified_rules", denied["holds"])
        self.state["rules_error"] = "HTTP 403: API rate limit exceeded"
        with self.assertRaises(CanonicalReadError):
            self.tick(8)
        self.assertEqual(ObserverStore(self.cfg.state_dir).get_after_seq(), 7)

    def test_rules_lookup_cannot_bypass_pr_tick_or_page_limits(self):
        self.client.max_requests_per_pr = 9
        with self.assertRaisesRegex(CanonicalReadError, "max_requests_per_pr"):
            self.tick(1)
        self.assertEqual(self.client.requests_used, 10)  # login + 9 PR reads
        self.client.max_requests_per_pr = 30
        self.client.max_requests_per_tick = 10
        with self.assertRaises(TickBudgetExhaustedError):
            self.tick(1)
        self.assertEqual(self.client.requests_used, 10)
        self.client.max_requests_per_tick = 120
        self.client.max_pages_per_query = 1
        self.state["rules"] = [{"type": "deletion"}] * 100
        with self.assertRaisesRegex(CanonicalReadError, "max_pages_per_query"):
            self.tick(1)
        self.state["rules"] = [{"type": "required_status_checks", "parameters": {}}]
        with self.assertRaisesRegex(CanonicalReadError, "branch rules"):
            self.tick(1)
        self.assertEqual(ObserverStore(self.cfg.state_dir).get_after_seq(), 0)

    def test_per_pr_limit_defers_only_oversized_bundle_across_restarts(self):
        self.cfg = replace(self.cfg, min_target_read_interval_seconds=15, max_requests_per_tick=13, max_requests_per_pr=10)
        self.client.max_requests_per_pr = 10
        self.client.max_requests_per_tick = 13
        self.state["prs"]["105"] = dict(self.pr)
        self.pr["labels"] = [f"label-{i}" for i in range(51)]
        self.state["issues"] = {"106": {
            "number": 106, "title": "eligible", "state": "open", "labels": [],
            "user": {"login": self.cfg.operator}, "created_at": "2026-12-13T00:00:00Z",
        }}
        store = ObserverStore(self.cfg.state_dir)
        first = self.tick(0)
        self.assertLessEqual(first["api_requests_used"], 13)
        self.assertTrue(first["sweep_partial"])
        self.assertEqual(first["observations"][0]["classification"], "pr_deferred")
        self.assertEqual(first["observations"][0]["holds"], ["canonical_read_budget"])
        self.assertIn(104, store.deferred_prs())
        self.assertFalse(first["observations"][0]["ci_passed"])
        self.assertIsNone(store.get_target_state(f"{self.cfg.repo}:pr:104"))
        self.assertIsNone(store.get_last_sweep_at())
        self.assertEqual(store.get_pending_sweep()["pr_index"], 1)
        second = self.tick(0)
        self.assertLessEqual(second["api_requests_used"], 13)
        self.assertEqual([o["number"] for o in second["observations"]], [105, 106])
        self.assertIsNone(store.get_pending_sweep())
        self.assertIsNotNone(store.get_last_sweep_at())
        self.assertEqual(self.tick(0)["api_requests_used"], 0)
        self.now += dt.timedelta(seconds=15)
        deferred = self.tick(0)
        self.assertFalse(deferred["sweep_ran"])
        self.assertEqual(deferred["observations"][0]["classification"], "pr_deferred")
        self.assertIsNone(store.get_target_state(f"{self.cfg.repo}:pr:104"))
        self.assertEqual(self.tick(0)["api_requests_used"], 0)
        self.now += dt.timedelta(seconds=15)
        self.pr["labels"] = []
        retried = self.tick(0)
        self.assertEqual([o["number"] for o in retried["observations"]], [104])
        self.assertEqual(retried["observations"][0]["classification"], "peer_pr_ready_for_review")
        self.assertIsNotNone(store.get_target_state(f"{self.cfg.repo}:pr:104"))
        self.assertEqual(store.deferred_prs(), {})
        self.assertEqual(store.get_after_seq(), 0)
        self.now += dt.timedelta(seconds=15)
        self.assertEqual(self.tick(0)["api_requests_used"], 0)

    def test_first_target_starts_timeout_interval_once_across_restarts(self):
        self.assertFalse(self.tick(1)["sweep_ran"])
        calls = self.log.read_bytes()
        self.assertFalse(self.tick(1, idle=True)["sweep_ran"])
        self.assertEqual(self.log.read_bytes(), calls)
        self.now += dt.timedelta(seconds=120)
        self.assertEqual(self.tick(2)["observer_cursor"]["after_seq"], 2)
        calls = self.log.read_bytes()
        self.now += dt.timedelta(seconds=179)
        self.assertEqual(self.tick(2, idle=True)["api_requests_used"], 0)
        self.assertEqual(self.log.read_bytes(), calls)
        self.assertIsNone(ObserverStore(self.cfg.state_dir).get_last_sweep_at())
        self.now += dt.timedelta(seconds=1)
        due = self.tick(2, idle=True)
        self.assertTrue(due["sweep_ran"])
        self.assertEqual(due["observations"][0]["classification"], "no_change")
        calls = self.log.read_bytes()
        self.assertFalse(self.tick(2, idle=True)["sweep_ran"])
        self.assertEqual(self.log.read_bytes(), calls)

    def test_slow_success_debounces_from_completion_and_rechecks_after_poll(self):
        self.cfg = replace(self.cfg, min_target_read_interval_seconds=15)
        read = self.client.get_pr_bundle

        def slow_read(number):
            bundle = read(number)
            self.now += dt.timedelta(seconds=301)
            return bundle

        for sweep, interval in ((False, 15), (True, 300)):
            with self.subTest(sweep=sweep):
                self.cfg = replace(self.cfg, state_dir=self.cfg.state_dir.parent / str(sweep))
                with mock.patch.object(self.client, "get_pr_bundle", slow_read):
                    first = self.tick(0 if sweep else 1)
                self.assertEqual(first["sweep_ran"], sweep)
                before = self.log.read_bytes()
                seq = 0 if sweep else 2
                self.now += dt.timedelta(seconds=interval - 1)
                self.assertEqual(self.tick(seq)["api_requests_used"], 0)
                self.assertEqual(self.log.read_bytes(), before)
                after = self.tick(seq, wait=1)
                self.assertGreater(after["api_requests_used"], 0)
                self.assertEqual(after["sweep_ran"], sweep)
                self.assertEqual(after["observer_cursor"]["after_seq"], seq)

    def test_multiline_code_cost_example_is_not_a_disclosure(self):
        heading, entries = PLAIN_COST_BODY.split("\n", 1)
        self.pr["body"] = f"{heading}\nExample: ``\n{entries}``"
        example = self.tick(1)["observations"][0]
        self.assertEqual(example["classification"], "hold_cost_impact_invalid")
        self.assertFalse(example["cost_impact"]["valid"])
        self.pr["body"] = PLAIN_COST_BODY.replace("none", "`none`").replace("None", "`None`")
        actual = self.tick(2)["observations"][0]
        self.assertTrue(actual["cost_impact"]["valid"])
        self.assertEqual(actual["classification"], "peer_pr_ready_for_review")


class TestOperatorObserverSlice1(unittest.TestCase):
    def setUp(self) -> None:
        if os.name == "nt":
            # AppData can grant other principals full control above the default TEMP.
            self.enterContext(mock.patch.object(tempfile, "tempdir", str(Path.home())))

    def test_default_off_noop_across_all_subcommands_and_rejects_live_mode(self) -> None:
        for sub in (
            ["status", "--operator", "TeodorDjelic"],
            ["observe", "--operator", "TeodorDjelic", "--once"],
            ["serve-receiver", "--operator", "TeodorDjelic"],
            ["stop", "--operator", "TeodorDjelic"],
        ):
            proc = subprocess.run(
                [sys.executable, "-m", "factory.operator", *sub, "--repo", str(REPO_ROOT)],
                cwd=str(REPO_ROOT),
                text=True,
                encoding="utf-8",
                capture_output=True,
                timeout=30,
                check=False,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr + proc.stdout)
            self.assertEqual(
                json.loads(proc.stdout),
                {"enabled": False, "mode": "disabled", "observations": [], "writes": 0},
            )

        # --mode live cleanly rejected with structured JSON and exit 2
        live_proc = subprocess.run(
            [sys.executable, "-m", "factory.operator", "observe", "--operator", "K0V4C", "--mode", "live", "--repo", str(REPO_ROOT)],
            cwd=str(REPO_ROOT),
            text=True,
            encoding="utf-8",
            capture_output=True,
            timeout=30,
            check=False,
        )
        self.assertEqual(live_proc.returncode, 2)
        self.assertEqual(json.loads(live_proc.stdout)["status"], "error")

        with self.assertRaises(ValueError):
            assert_valid_interval(299)

    def test_stop_rejects_wrong_owner_or_repository_without_writing_sentinel(self):
        from factory.operator import cli

        with tempfile.TemporaryDirectory() as tmp:
            for name, repo, operator in (("other", "other/repo", "K0V4C"), ("peer", "K0V4C/Erwin", "TeodorDjelic"),
                                         ("own", "K0V4C/Erwin", "K0V4C")):
                with self.subTest(name=name), mock.patch("sys.stdout", new_callable=io.StringIO) as out:
                    store = ObserverStore(Path(tmp) / name)
                    store.ensure_identity(repo, operator)
                    code = cli.main(["stop", "--mode", "shadow", "--allow-shadow", "--operator", "K0V4C",
                                     "--state-dir", str(store.state_dir), "--repo", str(REPO_ROOT)])
                    self.assertEqual(code, 0 if name == "own" else 2)
                    self.assertEqual(json.loads(out.getvalue())["status"], "stop_requested" if name == "own" else "error")
                    self.assertEqual(store.is_stop_requested(), name == "own")
                    store.ensure_identity(repo, operator)

    def test_outsider_reviews_and_inline_comments_are_non_veto_signals(self):
        cfg = OperatorConfig(mode="shadow")
        observer = ShadowObserver(cfg, github_client=_FakeReadClient(auth_login=cfg.operator))
        review = ReviewRecord("PRR_external", "third", "CHANGES_REQUESTED", "why?", None, "1")
        thread = ReviewThreadRecord("PRRT_1", False, False, "a.py", 1, (
            ReviewThreadComment("PRRC_external", 10, "other", "why?", "2"),
        ))
        pr = _make_pr(reviews=(review,), review_threads=(thread,))
        trust = evaluate_trust_and_holds(pr)
        self.assertEqual(trust.outsider_comment_ids, ("PRR_external", "PRRC_external"))
        self.assertFalse(trust.hard_hold)
        obs, fp, _ = observer._classify_pr(pr, {})
        self.assertEqual(obs["outsider_comment_count"], 2)
        self.assertEqual(obs["classification"], "peer_pr_ready_for_review")
        self.assertNotEqual(fp, observer._classify_pr(_make_pr(), {})[1])

    def test_claim_marker_matches_only_verified_local_closing_issue(self):
        cfg = OperatorConfig(mode="shadow")
        observer = ShadowObserver(cfg, github_client=_FakeReadClient(auth_login=cfg.operator))
        sha = "c" * 40
        pr = _make_pr(body=BOLD_COST_BODY + f"\n<!-- erwin-claim:{sha} -->",
                      linked_issue_refs=((cfg.repo, 100, cfg.peer), ("other/repo", 101, cfg.peer)))
        for claims in ({101: sha}, {100: "b" * 40, 101: sha}, {}):
            with self.subTest(claims=claims):
                obs, _, _ = observer._classify_pr(pr, claims)
                self.assertIn("claim_marker_missing_remote_lease", obs["holds"])
                self.assertEqual(obs["classification"], "hold_requires_human")
        matched = observer._classify_pr(pr, {100: sha})[0]
        self.assertEqual(matched["classification"], "peer_pr_ready_for_review")

    def test_own_new_feedback_remains_visible_with_invalid_cost(self):
        cfg = OperatorConfig(mode="shadow")
        observer = ShadowObserver(cfg, github_client=_FakeReadClient(auth_login=cfg.operator))
        own = _make_pr(author=cfg.operator, body="missing disclosure")
        initial, _, previous = observer._classify_pr(own, {})
        self.assertEqual(initial["classification"], "hold_cost_impact_invalid")
        question = CommentRecord("IC_peer", 1, cfg.peer, "Required question?", "1")
        current = replace(own, comments=(question,))
        obs, _, _ = observer._classify_pr(current, {}, prev_feedback_fp=previous)
        self.assertEqual(obs["classification"], "own_pr_feedback_pending")
        self.assertIn("new feedback", obs["summary"])
        self.assertFalse(obs["cost_impact"]["valid"])
        self.assertTrue(obs["holds"])
        self.assertEqual(observer._classify_pr(replace(current, is_cross_repository=True), {})[0]["classification"],
                         "hold_external_or_fork")

    def test_thread_resolution_and_reopening_are_material_across_restarts(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = OperatorConfig(mode="shadow", state_dir=Path(tmp) / "state", min_target_read_interval_seconds=0)
            gh = _FakeReadClient(auth_login=cfg.operator)
            peer = ReviewThreadComment("PRRC_1", 1, cfg.peer, "Question?", "1")
            answer = ReviewThreadComment("PRRC_2", 2, cfg.operator, "Answered", "2")
            thread = ReviewThreadRecord("PRRT_1", False, False, "a.py", 1, (peer,))
            for seq, (replies, resolved, counts) in enumerate((
                ((peer,), False, (1, 0, 0)), ((peer, answer), False, (0, 1, 0)),
                ((peer, answer), True, (0, 0, 1)), ((peer, answer), False, (0, 1, 0)),
            ), 1):
                gh.prs[104] = _make_pr(author=cfg.operator, review_threads=(
                    replace(thread, comments=replies, is_resolved=resolved),
                ))
                observer = ShadowObserver(cfg, github_client=gh, claims_reader=lambda: {})
                result = observer.observe(wake_response={"latest_seq": seq, "wake": {
                    "target_kind": "pr", "target_number": 104, "seq": seq, "revision": seq,
                }})
                obs = result["observations"][0]
                self.assertNotEqual(obs["classification"], "no_change")
                self.assertEqual(tuple(obs[k] for k in (
                    "open_thread_count", "awaiting_acceptance_thread_count", "resolved_thread_count",
                )), counts)
                self.assertNotIn("PRRT_1", obs["summary"])

    def test_preflight_regressions_config_debounce_ci_closed_pr_and_state_dir_binding(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            # (1) Exact owner config: no silent fallback when escalation.owners has != 2 entries
            bad_repo = root / "bad-owners"
            (bad_repo / "factory").mkdir(parents=True, exist_ok=True)
            raw_cfg = json.loads((REPO_ROOT / "factory" / "config.json").read_text(encoding="utf-8"))
            raw_cfg["escalation"]["owners"] = ["@K0V4C"]
            (bad_repo / "factory" / "config.json").write_text(json.dumps(raw_cfg), encoding="utf-8")
            with self.assertRaises(ValueError):
                load_operator_config(bad_repo, operator_login="K0V4C", mode_override="shadow", allow_shadow=True)
            raw_cfg["escalation"] = None
            (bad_repo / "factory" / "config.json").write_text(json.dumps(raw_cfg), encoding="utf-8")
            proc = subprocess.run([sys.executable, "-m", "factory.operator", "status", "--repo", str(bad_repo)],
                                  capture_output=True, text=True, timeout=10)
            self.assertEqual(proc.returncode, 2)
            self.assertIn("escalation", json.loads(proc.stdout)["reason"])
            self.assertNotIn("Traceback", proc.stderr)

            # (1) --allow-non-loopback must not exist on CLI
            bad_flag = subprocess.run(
                [sys.executable, "-m", "factory.operator", "serve-receiver", "--allow-non-loopback"],
                cwd=str(REPO_ROOT), text=True, encoding="utf-8", capture_output=True, timeout=15, check=False,
            )
            self.assertEqual(bad_flag.returncode, 2)

            # (2) Debounce MUST NOT consume an unverified same-SHA revision; restart after interval sees new comment!
            t0 = dt.datetime(2026, 12, 13, 10, 0, 0, tzinfo=dt.timezone.utc)
            now_box = [t0]
            state_dir = root / "obs-debounce"
            cfg = OperatorConfig(
                repo="K0V4C/Erwin", repo_root=REPO_ROOT, enabled=False, mode="shadow",
                operator="TeodorDjelic", peer="K0V4C", state_dir=state_dir,
                min_target_read_interval_seconds=15, reconcile_interval_seconds=300,
            )
            pr_v1 = _make_pr(comments=())
            gh = _FakeReadClient(auth_login="TeodorDjelic", prs={104: pr_v1})
            store = ObserverStore(state_dir)
            obs = ShadowObserver(cfg, github_client=gh, store=store, claims_reader=lambda: {}, clock=lambda: now_box[0])

            w1 = {"receiver_generation": "gen-1", "wake": {"target_kind": "pr", "target_number": 104, "head_sha": "b" * 40, "dedup_key": "K0V4C/Erwin:pr:104", "revision": 1, "seq": 1}, "latest_seq": 1, "cursor_gap": False}
            obs.observe(wake_response=w1)
            self.assertEqual(store.get_after_seq(), 1)

            # New comment arrives on SAME head_sha 5s later (debounced!) -> cursor MUST stay at 1 (not consumed!)
            now_box[0] = t0 + dt.timedelta(seconds=5)
            gh.prs[104] = _make_pr(comments=(CommentRecord("IC_kwDONew", 55, "K0V4C", "Required question: safe?", "2026-12-13T10:00:05Z"),))
            w2 = {"receiver_generation": "gen-1", "wake": {"target_kind": "pr", "target_number": 104, "head_sha": "b" * 40, "dedup_key": "K0V4C/Erwin:pr:104", "revision": 2, "seq": 2}, "latest_seq": 2, "cursor_gap": False}
            r_deb = obs.observe(wake_response=w2)
            self.assertTrue(r_deb.get("debounced"))
            self.assertEqual(store.get_after_seq(), 1)  # NOT consumed!

            # After debounce interval + restart, same wake is read and reports the new comment!
            now_box[0] = t0 + dt.timedelta(seconds=20)
            obs_restarted = ShadowObserver(cfg, github_client=gh, store=ObserverStore(state_dir), claims_reader=lambda: {}, clock=lambda: now_box[0])
            r_after = obs_restarted.observe(wake_response=w2)
            self.assertEqual(store.get_after_seq(), 2)
            self.assertEqual(r_after["observations"][0]["classification"], "own_pr_feedback_pending")

            # (2) Reusing state_dir with a different operator fails closed!
            cfg_other = OperatorConfig(
                repo="K0V4C/Erwin", repo_root=REPO_ROOT, enabled=False, mode="shadow",
                operator="K0V4C", peer="TeodorDjelic", state_dir=state_dir,
            )
            obs_wrong = ShadowObserver(cfg_other, github_client=_FakeReadClient(auth_login="K0V4C"), store=ObserverStore(state_dir))
            with self.assertRaises(ValueError):
                obs_wrong.observe(wake_response={"receiver_generation": "gen-1", "wake": None, "latest_seq": 2, "cursor_gap": False})

            # (3) CI cannot read green for all-SKIPPED/NEUTRAL or unknown kind, and required checks must be SUCCESS
            self.assertFalse(evaluate_ci_terminal_pass([CheckRecord("c1", "check_run", "COMPLETED", "SKIPPED", "b" * 40)], "b" * 40).passed)
            self.assertFalse(evaluate_ci_terminal_pass([CheckRecord("c1", "unknown_kind", "COMPLETED", "SUCCESS", "b" * 40)], "b" * 40).passed)
            self.assertFalse(
                evaluate_ci_terminal_pass(
                    [CheckRecord("req", "check_run", "COMPLETED", "SKIPPED", "b" * 40), CheckRecord("opt", "check_run", "COMPLETED", "SUCCESS", "b" * 40)],
                    "b" * 40,
                    required_names=["req"],
                ).passed
            )

            # (3) Closed PR must NOT be classified as peer_pr_ready_for_review
            closed_pr = _make_pr(author="K0V4C", state="CLOSED")
            obs_closed, _, _ = obs._classify_pr(closed_pr, {})
            self.assertEqual(obs_closed["classification"], "pr_closed_or_merged")

    def test_end_to_end_cli_loopback_two_readers_and_inflight_builder_zero_side_effects(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            head_sha = "b" * 40
            base_sha = "a" * 40
            gh_state: dict[str, Any] = {
                "auth_login": "TeodorDjelic",
                "required_checks": ["factory-checks"],
                "checks_by_oid": {
                    head_sha: [
                        {
                            "__typename": "CheckRun",
                            "name": "factory-checks",
                            "status": "COMPLETED",
                            "conclusion": "SUCCESS",
                            "completedAt": "2026-12-13T10:05:00Z",
                        }
                    ]
                },
                "prs": {
                    "104": {
                        "title": "Sanitize export paths",
                        "body": BOLD_COST_BODY,
                        "author": "TeodorDjelic",
                        "base_sha": base_sha,
                        "head_sha": head_sha,
                        "labels": [f"lbl-{i}" for i in range(55)],  # >50 labels pagination proof!
                        "comments": [
                            {
                                "id": "IC_kwDON9x4201",
                                "databaseId": 1001,
                                "body": "Required question: does this reject Windows `..` path traversal?",
                                "createdAt": "2026-12-13T10:01:00Z",
                                "lastEditedAt": None,
                                "author": {"login": "K0V4C"},
                            }
                        ],
                        "reviews": [],
                        "review_threads": [],
                        "commits": [
                            {
                                "commit": {
                                    "oid": head_sha,
                                    "message": "feat: sanitize\n\nCo-authored-by: Copilot <223556219+Copilot@users.noreply.github.com>",
                                    "author": {"user": {"login": "TeodorDjelic"}},
                                    "committer": {"user": {"login": "web-flow"}},
                                }
                            }
                        ],
                        "closing_issues": [
                            {
                                "number": 104,
                                "repository": {"nameWithOwner": "K0V4C/Erwin"},
                                "author": {"login": "TeodorDjelic"},
                            }
                        ],
                    }
                },
                "issues": {},
            }
            state_file = root / "gh_state.json"
            gh_log = root / "gh_calls.log"
            git_log = root / "git_calls.log"
            state_file.write_text(json.dumps(gh_state), encoding="utf-8")
            stub_gh = _write_readonly_stub_gh(root, state_file, gh_log)
            stub_git = _write_readonly_stub_git(root, git_log)

            secret = b"slice1-webhook-secret"
            secret_file = root / "webhook.secret"
            secret_file.write_bytes(secret)
            tokens_file = root / "tokens.json"
            tokens_file.write_text(json.dumps({"K0V4C": TOK_K, "TeodorDjelic": TOK_T}), encoding="utf-8")
            tok_t_file = root / "teodor.tok"
            tok_t_file.write_text(TOK_T, encoding="utf-8")
            tok_k_file = root / "kovac.tok"
            tok_k_file.write_text(TOK_K, encoding="utf-8")
            if os.name == "posix":
                for f in (secret_file, tokens_file, tok_t_file, tok_k_file):
                    os.chmod(f, 0o600)

            rx_db = root / "rx.sqlite3"
            env = {**os.environ, **_claim_git_env(root), "PYTHONPATH": str(REPO_ROOT)}

            # Start independent in-flight builder holding synchronization barrier (no sleep race!)
            builder_entered = threading.Event()
            release_builder = threading.Event()
            builder_done = threading.Event()

            def _builder() -> None:
                builder_entered.set()
                release_builder.wait(timeout=60.0)
                builder_done.set()

            bt = threading.Thread(target=_builder, daemon=True)
            bt.start()
            self.assertTrue(builder_entered.wait(timeout=5.0))

            # Run real loopback ReceiverHTTPServer with deterministic wait-entry barrier (zero sleep race!).
            wait_entered = threading.Event()
            rx_store = WebhookReceiverStore(rx_db)
            srv = ReceiverHTTPServer(
                host="127.0.0.1",
                port=0,
                store=rx_store,
                webhook_secret=secret,
                expected_repo="K0V4C/Erwin",
                operator_tokens={"K0V4C": TOK_K, "TeodorDjelic": TOK_T},
                on_wait_enter=lambda op: wait_entered.set() if op == "TeodorDjelic" else None,
            )
            port = srv.server_address[1]
            srv_thread = threading.Thread(target=srv.serve_forever, daemon=True)
            srv_thread.start()
            obs_t_proc: subprocess.Popen[str] | None = None
            try:
                # Start waiting Reader 1 (TeodorDjelic) BEFORE webhook delivery arrives!
                obs_t_proc = subprocess.Popen(
                    [
                        sys.executable,
                        "-m",
                        "factory.operator",
                        "observe",
                        "--repo",
                        str(REPO_ROOT),
                        "--mode",
                        "shadow",
                        "--allow-shadow",
                        "--operator",
                        "TeodorDjelic",
                        "--state-dir",
                        str(root / "obs-t"),
                        "--gh-bin",
                        str(stub_gh),
                        "--git-bin",
                        str(stub_git),
                        "--receiver-url",
                        f"http://127.0.0.1:{port}",
                        "--receiver-token-file",
                        str(tok_t_file),
                        "--wait-seconds",
                        "8",
                    ],
                    cwd=str(REPO_ROOT),
                    env=env,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    text=True,
                    encoding="utf-8",
                )
                # Deterministic barrier: wait until receiver actually enters wait_for_wake!
                self.assertTrue(wait_entered.wait(timeout=10.0), "Observer did not enter receiver long-poll wait")

                # Deliver signed webhook while builder barrier is still held!
                wh_body = json.dumps(
                    {
                        "action": "created",
                        "repository": {"full_name": "K0V4C/Erwin"},
                        "sender": {"login": "K0V4C"},
                        "issue": {"number": 104, "pull_request": {"url": "https://api.github.com/repos/K0V4C/Erwin/pulls/104"}},
                        "comment": {"id": 1001, "node_id": "IC_kwDON9x4201", "body": "ignored"},
                    }
                ).encode("utf-8")
                with closing(http.client.HTTPConnection("127.0.0.1", port, timeout=5)) as conn:
                    conn.request(
                        "POST",
                        "/webhook",
                        body=wh_body,
                        headers={
                            "Content-Length": str(len(wh_body)),
                            "X-Hub-Signature-256": sign_payload(secret, wh_body),
                            "X-GitHub-Delivery": "del-slice1-1",
                            "X-GitHub-Event": "issue_comment",
                        },
                    )
                    self.assertEqual(conn.getresponse().status, 200)
                snap_before_read = rx_store.snapshot_feed()
                self.assertEqual(len(snap_before_read), 2)

                t_out, t_err = obs_t_proc.communicate(timeout=20)
                self.assertEqual(obs_t_proc.returncode, 0, t_err + t_out)
                t_data = json.loads(t_out)
                self.assertEqual(t_data["mode"], "shadow")
                self.assertEqual(t_data["writes"], 0)
                self.assertFalse(t_data["live_queue_acked"])
                self.assertEqual(t_data["observer_cursor"], {"before_seq": 0, "after_seq": 1, "cursor_gap": False})
                self.assertEqual(len(t_data["observations"]), 1)
                obs = t_data["observations"][0]
                self.assertEqual(obs["classification"], "own_pr_feedback_pending")
                self.assertNotIn("IC_kwDON9x4201", obs["summary"])
                self.assertIn("Shadow only", obs["summary"])

                # Receiver feed immutability proof: logical feed is identical before and after observation!
                self.assertEqual(rx_store.snapshot_feed(), snap_before_read)

                # Invocation two is an empty poll, not an implicit full read of the same PR.
                calls = (gh_log.read_bytes(), git_log.read_bytes())
                obs_t_idle = subprocess.run(
                    [
                        sys.executable,
                        "-m",
                        "factory.operator",
                        "observe",
                        "--repo",
                        str(REPO_ROOT),
                        "--mode",
                        "shadow",
                        "--allow-shadow",
                        "--operator",
                        "TeodorDjelic",
                        "--state-dir",
                        str(root / "obs-t"),
                        "--gh-bin",
                        str(stub_gh),
                        "--git-bin",
                        str(stub_git),
                        "--receiver-url",
                        f"http://127.0.0.1:{port}",
                        "--receiver-token-file",
                        str(tok_t_file),
                    ],
                    cwd=str(REPO_ROOT),
                    env=env,
                    text=True,
                    encoding="utf-8",
                    capture_output=True,
                    timeout=20,
                    check=False,
                )
                self.assertEqual(obs_t_idle.returncode, 0, obs_t_idle.stderr + obs_t_idle.stdout)
                idle_data = json.loads(obs_t_idle.stdout)
                self.assertFalse(idle_data["sweep_ran"])
                self.assertEqual(idle_data["api_requests_used"], 0)
                self.assertEqual((gh_log.read_bytes(), git_log.read_bytes()), calls)

                # Explicit recovery remains available immediately after a targeted read.
                obs_t_sweep = subprocess.run(
                    [*obs_t_idle.args, "--sweep"], cwd=str(REPO_ROOT), env=env,
                    text=True, encoding="utf-8", capture_output=True, timeout=20, check=False,
                )
                self.assertEqual(obs_t_sweep.returncode, 0, obs_t_sweep.stderr + obs_t_sweep.stdout)
                sweep_data = json.loads(obs_t_sweep.stdout)
                self.assertTrue(sweep_data["sweep_ran"])
                self.assertEqual(sweep_data["observations"][0]["classification"], "no_change")
                self.assertIn("no change since last observation", sweep_data["observations"][0]["summary"])

                # Immediate no-event restart with same state_dir MUST make ZERO gh calls!
                gh_calls_after_sweep = len(gh_log.read_text(encoding="utf-8").splitlines())
                obs_t_restart = subprocess.run(
                    [
                        sys.executable,
                        "-m",
                        "factory.operator",
                        "observe",
                        "--repo",
                        str(REPO_ROOT),
                        "--mode",
                        "shadow",
                        "--allow-shadow",
                        "--operator",
                        "TeodorDjelic",
                        "--state-dir",
                        str(root / "obs-t"),
                        "--gh-bin",
                        str(stub_gh),
                        "--git-bin",
                        str(stub_git),
                        "--receiver-url",
                        f"http://127.0.0.1:{port}",
                        "--receiver-token-file",
                        str(tok_t_file),
                    ],
                    cwd=str(REPO_ROOT),
                    env=env,
                    text=True,
                    encoding="utf-8",
                    capture_output=True,
                    timeout=20,
                    check=False,
                )
                self.assertEqual(obs_t_restart.returncode, 0, obs_t_restart.stderr + obs_t_restart.stdout)
                restart_data = json.loads(obs_t_restart.stdout)
                self.assertFalse(restart_data["sweep_ran"])
                self.assertEqual(restart_data["api_requests_used"], 0)
                self.assertEqual(len(gh_log.read_text(encoding="utf-8").splitlines()), gh_calls_after_sweep)

                # Second independent reader (K0V4C) still sees the exact same delivery!
                cur_gh = json.loads(state_file.read_text(encoding="utf-8"))
                cur_gh["auth_login"] = "K0V4C"
                state_file.write_text(json.dumps(cur_gh), encoding="utf-8")
                obs_k = subprocess.run(
                    [
                        sys.executable,
                        "-m",
                        "factory.operator",
                        "observe",
                        "--repo",
                        str(REPO_ROOT),
                        "--mode",
                        "shadow",
                        "--allow-shadow",
                        "--operator",
                        "K0V4C",
                        "--state-dir",
                        str(root / "obs-k"),
                        "--gh-bin",
                        str(stub_gh),
                        "--git-bin",
                        str(stub_git),
                        "--receiver-url",
                        f"http://127.0.0.1:{port}",
                        "--receiver-token-file",
                        str(tok_k_file),
                    ],
                    cwd=str(REPO_ROOT),
                    env=env,
                    text=True,
                    encoding="utf-8",
                    capture_output=True,
                    timeout=20,
                    check=False,
                )
                self.assertEqual(obs_k.returncode, 0, obs_k.stderr + obs_k.stdout)
                k_data = json.loads(obs_k.stdout)
                self.assertEqual(k_data["observations"][0]["classification"], "peer_pr_ready_for_review")
                self.assertEqual(rx_store.snapshot_feed(), snap_before_read)

                # Builder barrier still held throughout and finishes cleanly after release!
                self.assertFalse(builder_done.is_set())
                release_builder.set()
                bt.join(timeout=5.0)
                self.assertTrue(builder_done.is_set())
            finally:
                release_builder.set()
                if obs_t_proc is not None:
                    if obs_t_proc.poll() is None:
                        obs_t_proc.terminate()
                        try:
                            obs_t_proc.wait(timeout=5)
                        except subprocess.TimeoutExpired:
                            obs_t_proc.kill()
                            obs_t_proc.wait(timeout=5)
                    if obs_t_proc.stdout is not None:
                        obs_t_proc.stdout.close()
                    if obs_t_proc.stderr is not None:
                        obs_t_proc.stderr.close()
                srv.shutdown()
                srv.server_close()
                srv_thread.join(timeout=5)
                bt.join(timeout=5)

    def test_scheduled_sweep_runs_during_backlog_without_consuming_wake(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = OperatorConfig(mode="shadow", state_dir=Path(tmp) / "obs")
            gh = _FakeReadClient(auth_login=cfg.operator, prs={101: _make_pr(number=101)})
            now = dt.datetime(2026, 12, 13, tzinfo=dt.timezone.utc)

            def tick(seq):
                observer = ShadowObserver(cfg, github_client=gh, claims_reader=lambda: {}, clock=lambda: now)
                return observer.observe(wake_response={"receiver_generation": "g", "latest_seq": seq + 10, "wake": {
                    "target_kind": "pr", "target_number": 101, "dedup_key": f"{cfg.repo}:pr:101",
                    "seq": seq, "revision": seq,
                }})

            self.assertFalse(tick(1)["sweep_ran"])
            gh.prs[102] = _make_pr(number=102)
            now += dt.timedelta(seconds=299)
            self.assertFalse(tick(2)["sweep_ran"])
            now += dt.timedelta(seconds=1)
            due = tick(3)
            self.assertTrue(due["sweep_ran"])
            self.assertEqual(due["observer_cursor"]["after_seq"], 2)
            self.assertEqual([obs["number"] for obs in due["observations"]], [101, 102])
            now += dt.timedelta(seconds=15)
            targeted = tick(3)
            self.assertFalse(targeted["sweep_ran"])
            self.assertEqual(targeted["observer_cursor"]["after_seq"], 3)

    def test_gap_sweep_checks_missing_tracked_pr_and_preserves_unverified_close(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = OperatorConfig(mode="shadow", state_dir=Path(tmp) / "state", max_requests_per_tick=3)
            gh = _FakeReadClient(auth_login=cfg.operator, prs={n: _make_pr(number=n) for n in (101, 102, 103)})
            gh.list_open_prs = mock.Mock(return_value=[103])
            gh.get_pr_bundle = mock.Mock(wraps=gh.get_pr_bundle)
            feed = {"receiver_generation": "g", "operator": cfg.operator, "latest_seq": 1, "min_available_seq": 1,
                    "cursor_gap": False, "wake": {"operator": cfg.operator, "repo": cfg.repo, "target_kind": "pr",
                    "target_number": 101, "dedup_key": f"{cfg.repo}:pr:101", "seq": 1, "revision": 1}}
            pull = mock.Mock(spec=ReceiverPullClient)
            retained = dict(feed, latest_seq=3, min_available_seq=3, wake=dict(
                feed["wake"], target_number=102, dedup_key=f"{cfg.repo}:pr:102", seq=3))

            def tick():
                return ShadowObserver(cfg, github_client=gh, claims_reader=lambda: {}).observe(pull_client=pull)

            pull.poll_next.return_value = feed
            self.assertEqual(tick()["observer_cursor"]["after_seq"], 1)
            gh.prs[101] = replace(gh.prs[101], state="MERGED", merged=True)
            gh.prs[102] = replace(gh.prs[102], state="CLOSED")
            gap = dict(feed, latest_seq=3, min_available_seq=3, cursor_gap=True, wake=None)
            pull.poll_next.side_effect = lambda after_seq, **kw: gap if after_seq < 2 else retained
            first = tick()
            self.assertTrue(first["sweep_partial"])
            self.assertEqual(first["observer_cursor"]["after_seq"], 1)
            finished = tick()
            self.assertFalse(finished["sweep_partial"])
            self.assertEqual(finished["observer_cursor"]["after_seq"], 2)
            seen = {o["number"]: o["classification"] for o in first["observations"] + finished["observations"]}
            self.assertEqual(seen[101], "pr_closed_or_merged")
            self.assertNotIn(102, seen)
            close = tick()
            self.assertEqual(close["observer_cursor"]["after_seq"], 3)
            self.assertEqual(close["observations"][0]["classification"], "pr_closed_or_merged")
            self.assertEqual([c.args[0] for c in gh.get_pr_bundle.call_args_list], [101, 103, 101, 102])
            self.assertEqual(ObserverStore(cfg.state_dir).tracked_prs(cfg.repo), [103])

    def test_too_large_for_fresh_tick_does_not_pin_sweep_or_commit(self):
        for commit in (False, True):
            with self.subTest(commit=commit), tempfile.TemporaryDirectory() as tmp:
                cfg = OperatorConfig(mode="shadow", state_dir=Path(tmp) / "obs", max_requests_per_tick=4)
                gh = _FakeReadClient(auth_login=cfg.operator, prs={n: _make_pr(number=n) for n in (101, 102)})
                now = dt.datetime(2026, 12, 14, tzinfo=dt.timezone.utc)
                sha = "b" * 40
                key = f"{cfg.repo}:commit:{sha}"
                feed = {"receiver_generation": "g", "cursor_gap": not commit, "latest_seq": 1, "wake": None if not commit else {
                    "target_kind": "commit", "head_sha": sha, "revision": 1, "seq": 1, "dedup_key": key,
                }}
                store = ObserverStore(cfg.state_dir)
                calls = []
                original = gh.get_pr_bundle

                def read(number):
                    calls.append(number)
                    if number == 101:
                        gh._req = cfg.max_requests_per_tick
                        raise TickBudgetExhaustedError("exceeds even a fresh tick")
                    return original(number)

                def tick(*, auto_flush=True):
                    return ShadowObserver(cfg, github_client=gh, claims_reader=lambda: {}, clock=lambda: now).observe(
                        wake_response=feed, auto_flush=auto_flush,
                    )

                with mock.patch.object(gh, "get_pr_bundle", read):
                    partial = "fanout_partial" if commit else "sweep_partial"
                    self.assertTrue(tick()[partial])
                    deferred = tick(auto_flush=False)
                    self.assertTrue(deferred[partial])
                    self.assertEqual(deferred["observations"][0]["classification"], "pr_deferred")
                    self.assertEqual(store.get_after_seq(), 0)
                    self.assertIsNone(store.get_target_state(f"{cfg.repo}:pr:101"))
                    # Coordination receives no work for an unverified PR. CLI output still replays it.
                    self.assertEqual(store.get_unflushed_runs()[0][1], [])
                    resumed = tick()
                    self.assertEqual(resumed["replayed_observations"], deferred["observations"])
                    self.assertEqual(resumed["observations"][-1]["number"], 102)
                    self.assertEqual(calls, [101, 101, 102])
                    self.assertEqual(store.get_after_seq(), 1)
                    self.assertIsNone(store.get_target_state(key))
                # New PR work takes priority over the idle retry.
                feed = {"receiver_generation": "g", "latest_seq": 2, "wake": {
                    "target_kind": "pr", "target_number": 103, "revision": 1, "seq": 2,
                    "dedup_key": f"{cfg.repo}:pr:103",
                }}
                gh.prs[103] = _make_pr(number=103)
                now += dt.timedelta(seconds=16)
                self.assertEqual(tick()["observations"][0]["number"], 103)
                feed = {"receiver_generation": "g", "wake": None, "latest_seq": 2}
                self.assertEqual(tick()["observations"][0]["number"], 101)
                self.assertEqual(store.get_after_seq(), 2)
                self.assertEqual(store.deferred_prs(), {})

    def test_pending_sweep_failure_cooldown_allows_unrelated_target_without_cursor_rewind(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = OperatorConfig(mode="shadow", state_dir=Path(tmp) / "obs")
            gh = _FakeReadClient(auth_login=cfg.operator, prs={n: _make_pr(number=n) for n in (101, 102)})
            now = dt.datetime(2026, 12, 14, tzinfo=dt.timezone.utc)
            store = ObserverStore(cfg.state_dir)

            def tick(**kwargs):
                return ShadowObserver(cfg, github_client=gh, claims_reader=lambda: {}, clock=lambda: now).observe(**kwargs)

            with mock.patch.object(gh, "get_pr_bundle", side_effect=[gh.prs[101], CanonicalReadError("fixture")]):
                with self.assertRaises(CanonicalReadError):
                    tick(force_sweep=True)
            self.assertEqual(store.get_pending_sweep()["pr_index"], 1)
            gh.prs[103] = _make_pr(number=103)
            targeted = tick(wake_response={"latest_seq": 1, "wake": {
                "target_kind": "pr", "target_number": 103, "revision": 1, "seq": 1,
            }})
            self.assertFalse(targeted["sweep_ran"])
            self.assertEqual(targeted["observations"][-1]["number"], 103)
            self.assertEqual(store.get_after_seq(), 1)
            now += dt.timedelta(seconds=300)
            resumed = tick(force_sweep=True)
            self.assertEqual([o["number"] for o in resumed["observations"]], [102])
            self.assertEqual(store.get_after_seq(), 1)

    def test_non_prefix_ttl_expiry_signals_gap_and_recovers_before_timeout(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cfg = OperatorConfig(mode="shadow", state_dir=root / "observer")
            gh = _FakeReadClient(auth_login=cfg.operator, prs={n: _make_pr(number=n) for n in (101, 102, 103)})
            epoch = 100
            rx = WebhookReceiverStore(root / "rx.sqlite3", delivery_ttl_seconds=60, now_fn=lambda: epoch)

            def enqueue(number):
                raw = json.dumps({"repository": {"full_name": cfg.repo}, "number": number}).encode()
                status, _, envelope = validate_webhook_delivery(
                    {"X-GitHub-Delivery": f"delivery-{number}", "X-GitHub-Event": "pull_request",
                     "X-Hub-Signature-256": sign_payload(b"fixture", raw)},
                    raw, secret=b"fixture", expected_repo=cfg.repo,
                )
                self.assertEqual(status, 200)
                self.assertEqual(rx.enqueue_delivery(envelope, [cfg.operator])[0], "accepted")

            pull = mock.Mock(spec=ReceiverPullClient)
            pull.poll_next.side_effect = lambda operator, after_seq, wait_seconds: rx.read_next_wake(
                operator, after_seq=after_seq
            )

            def tick():
                return ShadowObserver(cfg, github_client=gh, claims_reader=lambda: {}).observe(pull_client=pull)

            enqueue(101)
            self.assertEqual(tick()["observer_cursor"]["after_seq"], 1)
            epoch = 50
            enqueue(102)
            self.assertEqual(rx.read_next_wake(cfg.operator, after_seq=1)["wake"]["seq"], 2)
            epoch = 120
            enqueue(103)
            rx = WebhookReceiverStore(rx.db_path, delivery_ttl_seconds=60, now_fn=lambda: epoch)
            snapshot = rx.snapshot_feed()
            self.assertEqual([row["seq"] for row in snapshot], [1, 3])
            gap = rx.read_next_wake(cfg.operator, after_seq=1)
            self.assertTrue(gap["cursor_gap"])
            self.assertIsNone(gap["wake"])
            self.assertTrue(rx.read_next_wake(cfg.operator, after_seq=0)["cursor_gap"])
            self.assertEqual(rx.read_next_wake(cfg.operator, after_seq=2)["wake"]["seq"], 3)
            recovered = tick()
            self.assertTrue(recovered["sweep_ran"])
            self.assertEqual(recovered["observer_cursor"], {"before_seq": 1, "after_seq": 3, "cursor_gap": True})
            self.assertEqual([o["number"] for o in recovered["observations"]], [101, 102, 103])
            self.assertEqual(tick()["api_requests_used"], 0)
            self.assertEqual(rx.snapshot_feed(), snapshot)

    def test_debounce_finite_sweep_cursor_gap_and_stop_preserves_cursor(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            t0 = dt.datetime(2026, 12, 13, 10, 0, 0, tzinfo=dt.timezone.utc)
            now_box = [t0]
            cfg = OperatorConfig(
                repo="K0V4C/Erwin",
                repo_root=REPO_ROOT,
                enabled=False,
                mode="shadow",
                operator="TeodorDjelic",
                peer="K0V4C",
                state_dir=Path(tmp) / "obs",
                min_target_read_interval_seconds=15,
                reconcile_interval_seconds=300,
            )
            gh = _FakeReadClient(
                auth_login="TeodorDjelic",
                prs={104: _make_pr()},
                issues={200: IssueRecord(200, "External", "outsider", "OPEN", (), "2026-12-13T10:00:00Z")},
            )
            store = ObserverStore(cfg.state_dir)
            obs = ShadowObserver(cfg, github_client=gh, store=store, claims_reader=lambda: {}, clock=lambda: now_box[0])

            # 1. Targeted wake seq=1 reads PR #104
            w1 = {"wake": {"target_kind": "pr", "target_number": 104, "head_sha": "b" * 40, "dedup_key": "K0V4C/Erwin:pr:104", "revision": 1, "seq": 1}, "latest_seq": 1, "cursor_gap": False}
            r1 = obs.observe(wake_response=w1)
            self.assertEqual(r1["observer_cursor"]["after_seq"], 1)
            self.assertGreater(r1["api_requests_used"], 0)

            # 2. Repeat wake 5s later on same SHA -> debounced with ZERO gh calls and cursor stays at 1 until verified!
            now_box[0] = t0 + dt.timedelta(seconds=5)
            w2 = {"wake": {"target_kind": "pr", "target_number": 104, "head_sha": "b" * 40, "dedup_key": "K0V4C/Erwin:pr:104", "revision": 2, "seq": 2}, "latest_seq": 2, "cursor_gap": False}
            r2 = obs.observe(wake_response=w2)
            self.assertTrue(r2.get("debounced"))
            self.assertEqual(r2["api_requests_used"], 0)
            self.assertEqual(r2["observer_cursor"]["after_seq"], 1)
            self.assertEqual(store.get_after_seq(), 1)

            # After debounce interval + restart, deferred same-SHA wake is verified and advances cursor once to 2.
            now_box[0] = t0 + dt.timedelta(seconds=20)
            obs = ShadowObserver(
                cfg,
                github_client=gh,
                store=ObserverStore(cfg.state_dir),
                claims_reader=lambda: {},
                clock=lambda: now_box[0],
            )
            r2_after = obs.observe(wake_response=w2)
            self.assertFalse(r2_after.get("debounced", False))
            self.assertGreater(r2_after["api_requests_used"], 0)
            self.assertEqual(r2_after["observer_cursor"]["after_seq"], 2)
            self.assertEqual(store.get_after_seq(), 2)

            # 3. cursor_gap=True triggers exactly one finite sweep and resyncs cursor to latest_seq
            r3 = obs.observe(wake_response={"wake": None, "latest_seq": 10, "cursor_gap": True})
            self.assertTrue(r3["sweep_ran"])
            self.assertEqual(store.get_after_seq(), 10)
            self.assertTrue(any(o["classification"] == "suspicious_issue" for o in r3["observations"]))

            # 4. Sub-300s force_sweep does NOT spin another sweep; >=300s runs one finite sweep
            now_box[0] = t0 + dt.timedelta(seconds=100)
            r4 = obs.observe(force_sweep=True)
            self.assertFalse(r4["sweep_ran"])
            self.assertEqual(r4["api_requests_used"], 0)

            now_box[0] = t0 + dt.timedelta(seconds=325)
            r5 = obs.observe(force_sweep=True)
            self.assertTrue(r5["sweep_ran"])

            # 5. Active stop sentinel preserves cursor and last_sweep_at with zero reads
            prev_sweep = store.get_last_sweep_at()
            store.write_stop_sentinel("test_stop")
            r_stop = obs.observe(wake_response={"wake": None, "latest_seq": 99, "cursor_gap": True})
            self.assertTrue(r_stop.get("stopped"))
            self.assertEqual(store.get_after_seq(), 10)
            self.assertEqual(store.get_last_sweep_at(), prev_sweep)

    def test_failed_explicit_and_gap_sweeps_honor_cooldown_without_consuming_pending_work(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            t0 = dt.datetime(2026, 12, 13, 10, 0, 0, tzinfo=dt.timezone.utc)
            now_box = [t0]
            should_fail = [False]

            def _claims() -> dict[int, str]:
                if should_fail[0]:
                    raise CanonicalReadError("transient claims failure")
                return {}

            cfg = OperatorConfig(
                repo="K0V4C/Erwin",
                repo_root=REPO_ROOT,
                enabled=False,
                mode="shadow",
                operator="TeodorDjelic",
                peer="K0V4C",
                state_dir=Path(tmp) / "obs",
                reconcile_interval_seconds=300,
            )
            gh = _FakeReadClient(auth_login="TeodorDjelic", prs={104: _make_pr()})
            store = ObserverStore(cfg.state_dir)
            obs = ShadowObserver(cfg, github_client=gh, store=store, claims_reader=_claims, clock=lambda: now_box[0])

            # Seed cursor=1 and receiver_generation="gen-1" via a normal wake.
            w1 = {
                "receiver_generation": "gen-1",
                "wake": {"target_kind": "pr", "target_number": 104, "head_sha": "b" * 40, "dedup_key": "K0V4C/Erwin:pr:104", "revision": 1, "seq": 1},
                "latest_seq": 1,
                "cursor_gap": False,
            }
            obs.observe(wake_response=w1)
            self.assertEqual(store.get_after_seq(), 1)
            self.assertEqual(store.get_receiver_generation(), "gen-1")

            pending_wake = {
                "receiver_generation": "gen-1",
                "wake": {"target_kind": "pr", "target_number": 104, "head_sha": "c" * 40, "dedup_key": "K0V4C/Erwin:pr:104", "revision": 2, "seq": 2},
                "latest_seq": 2,
                "cursor_gap": False,
            }

            # 1. Failed explicit sweep records attempt, honors cooldown, and never consumes pending wake.
            should_fail[0] = True
            now_box[0] = t0 + dt.timedelta(seconds=30)
            with self.assertRaises(CanonicalReadError):
                obs.observe(force_sweep=True, wake_response=pending_wake)
            self.assertEqual(store.get_after_seq(), 1)
            self.assertIsNone(store.get_last_sweep_at())

            now_box[0] = t0 + dt.timedelta(seconds=60)
            r_cool = obs.observe(force_sweep=True, wake_response=pending_wake)
            self.assertFalse(r_cool["sweep_ran"])
            self.assertEqual(r_cool["api_requests_used"], 0)
            self.assertEqual(store.get_after_seq(), 1)

            # 2. After cooldown expires, a failed gap sweep (generation change + pending wake) also honors cooldown
            # without advancing cursor or overwriting receiver_generation.
            gap_with_wake = {
                "receiver_generation": "gen-2",
                "wake": {"target_kind": "pr", "target_number": 104, "head_sha": "c" * 40, "dedup_key": "K0V4C/Erwin:pr:104", "revision": 2, "seq": 2},
                "latest_seq": 5,
                "cursor_gap": False,
            }
            now_box[0] = t0 + dt.timedelta(seconds=340)
            with self.assertRaises(CanonicalReadError):
                obs.observe(wake_response=gap_with_wake)
            self.assertEqual(store.get_after_seq(), 1)
            self.assertEqual(store.get_receiver_generation(), "gen-1")

            now_box[0] = t0 + dt.timedelta(seconds=360)
            r_gap_cool = obs.observe(wake_response=gap_with_wake)
            self.assertFalse(r_gap_cool["sweep_ran"])
            self.assertTrue(r_gap_cool["observer_cursor"]["cursor_gap"])
            self.assertEqual(r_gap_cool["api_requests_used"], 0)
            self.assertEqual(store.get_after_seq(), 1)
            self.assertEqual(store.get_receiver_generation(), "gen-1")

            # 3. Once cooldown elapses and fault clears, gap sweep succeeds and resyncs cursor + generation.
            should_fail[0] = False
            now_box[0] = t0 + dt.timedelta(seconds=650)
            r_gap_ok = obs.observe(wake_response=gap_with_wake)
            self.assertTrue(r_gap_ok["sweep_ran"])
            self.assertEqual(store.get_after_seq(), 5)
            self.assertEqual(store.get_receiver_generation(), "gen-2")

    def test_null_rollup_pagination_metadata_drift_and_budget_caps_fail_closed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            state_file = root / "s.json"
            log_file = root / "l.log"
            head_sha = "b" * 40
            base_state: dict[str, Any] = {
                "auth_login": "K0V4C",
                "null_rollup": True,
                "prs": {
                    "104": {
                        "title": "t",
                        "body": BOLD_COST_BODY,
                        "author": "TeodorDjelic",
                        "base_sha": "a" * 40,
                        "head_sha": head_sha,
                        "labels": ["a"],
                        "commits": [{"commit": {"oid": head_sha, "message": "m", "author": {"user": {"login": "TeodorDjelic"}}, "committer": {"user": {"login": "web-flow"}}}}],
                    }
                },
            }
            state_file.write_text(json.dumps(base_state), encoding="utf-8")
            stub_gh = _write_readonly_stub_gh(root, state_file, log_file)

            # 1. statusCheckRollup: null handled cleanly as empty checks () (never AttributeError!)
            client = SubprocessGitHubReadClient("K0V4C/Erwin", gh_executable=str(stub_gh))
            bundle = client.get_pr_bundle(104)
            self.assertEqual(bundle.checks, ())

            for change in (
                {"override_meta": {"number": 105}},
                {"override_meta": {"state": "UNKNOWN"}},
                {"override_meta": {"baseRefName": " "}},
                {"override_meta": {"headRepositoryOwner": {}}},
                *({"omit_meta": key} for key in ("number", "state", "baseRefName", "headRepositoryOwner")),
            ):
                with self.subTest(change=change):
                    invalid = json.loads(json.dumps(base_state))
                    invalid["prs"]["104"].update(change)
                    state_file.write_text(json.dumps(invalid), encoding="utf-8")
                    with self.assertRaisesRegex(CanonicalReadError, "Incomplete PR metadata"):
                        client.get_pr_bundle(104)

            # 2. Mid-read baseRefName drift fails closed
            drift_state = json.loads(json.dumps(base_state))
            drift_state["prs"]["104"]["drift_base_ref"] = "release"
            state_file.write_text(json.dumps(drift_state), encoding="utf-8")
            with self.assertRaises(CanonicalReadError):
                client.get_pr_bundle(104)

            # 3. Missing headRepositoryOwner and empty commits produce per-PR hard holds (not whole-sweep abort)!
            no_owner = json.loads(json.dumps(base_state))
            no_owner["prs"]["104"]["head_owner"] = None
            no_owner["prs"]["104"]["commits"] = []
            no_owner["prs"]["105"] = json.loads(json.dumps(base_state["prs"]["104"]))
            state_file.write_text(json.dumps(no_owner), encoding="utf-8")
            bundle_no_owner = client.get_pr_bundle(104)
            self.assertIsNone(bundle_no_owner.head_repository_owner)
            self.assertEqual(bundle_no_owner.commits, ())
            trust_no_owner = evaluate_trust_and_holds(bundle_no_owner)
            self.assertTrue(trust_no_owner.hard_hold)
            self.assertEqual(trust_no_owner.status, "HOLD_PR")

            # Sweep across [104 (null owner/empty commits), 105 (good PR)] completes, holds #104, and observes #105!
            cfg_sw = OperatorConfig(
                repo="K0V4C/Erwin", repo_root=REPO_ROOT, enabled=False, mode="shadow",
                operator="K0V4C", peer="TeodorDjelic", state_dir=root / "obs-null-owner",
            )
            obs_sw = ShadowObserver(cfg_sw, github_client=client, claims_reader=lambda: {})
            sw_res = obs_sw.observe(force_sweep=True)
            self.assertTrue(sw_res["sweep_ran"])
            by_num = {o["number"]: o for o in sw_res["observations"]}
            self.assertEqual(by_num[104]["classification"], "hold_external_or_fork")
            self.assertNotEqual(by_num[105]["classification"], "hold_external_or_fork")

            # 4. Null feedback author (deleted account) + opaque node IDs (no 32-bit databaseId) succeed!
            null_author = json.loads(json.dumps(base_state))
            null_author["prs"]["104"]["comments"] = [
                {"id": "IC_kwDO64BitOk", "body": "deleted user note", "createdAt": "2026-12-13T10:01:00Z", "lastEditedAt": None, "author": None}
            ]
            null_author["prs"]["104"]["review_threads"] = [
                {
                    "id": "PRRT_1",
                    "isResolved": False,
                    "isOutdated": False,
                    "path": "a.py",
                    "line": 1,
                    "comments": {
                        "pageInfo": {"hasNextPage": False, "endCursor": None},
                        "nodes": [{"id": "PRRC_64", "body": "hi", "createdAt": "2026-12-13T10:01:00Z", "lastEditedAt": None, "author": None}],
                    },
                }
            ]
            state_file.write_text(json.dumps(null_author), encoding="utf-8")
            bundle_na = client.get_pr_bundle(104)
            self.assertIsNone(bundle_na.comments[0].author)
            self.assertIsNone(bundle_na.review_threads[0].comments[0].author)

            # 5. Nullable GraphQL parent ("pullRequest": null) raises CanonicalReadError (never AttributeError)!
            null_pr = json.loads(json.dumps(base_state))
            null_pr["prs"]["104"]["return_null_pr"] = True
            state_file.write_text(json.dumps(null_pr), encoding="utf-8")
            with self.assertRaises(CanonicalReadError):
                client.get_pr_bundle(104)

            # 6. Missing boolean isDraft fails closed!
            bad_draft = json.loads(json.dumps(base_state))
            bad_draft["prs"]["104"]["is_draft"] = None
            state_file.write_text(json.dumps(bad_draft), encoding="utf-8")
            with self.assertRaises(CanonicalReadError):
                client.get_pr_bundle(104)

            # 7. Missing nested reviewThreads.comments.pageInfo.hasNextPage fails closed!
            bad_nested = json.loads(json.dumps(base_state))
            bad_nested["prs"]["104"]["review_threads"] = [
                {
                    "id": "PRRT_bad",
                    "isResolved": False,
                    "isOutdated": False,
                    "path": "a.py",
                    "line": 1,
                    "comments": {"pageInfo": {}, "nodes": []},
                }
            ]
            state_file.write_text(json.dumps(bad_nested), encoding="utf-8")
            with self.assertRaises(CanonicalReadError):
                client.get_pr_bundle(104)

            # 8. Non-boolean hasNextPage fails closed
            bad_page = json.loads(json.dumps(base_state))
            bad_page["prs"]["104"]["bad_has_next"] = "false"
            state_file.write_text(json.dumps(bad_page), encoding="utf-8")
            with self.assertRaises(CanonicalReadError):
                client.get_pr_bundle(104)

            # 9. GraphQL mutation rejected defensively
            with self.assertRaises(CanonicalReadError):
                client._graphql("mutation { addComment(input:{}) { clientMutationId } }")

            # 10. Request budget cap fails closed
            state_file.write_text(json.dumps(base_state), encoding="utf-8")
            tight = SubprocessGitHubReadClient("K0V4C/Erwin", gh_executable=str(stub_gh), max_requests_per_pr=2)
            with self.assertRaises(CanonicalReadError):
                tight.get_pr_bundle(104)

            # 11. Failing git ls-remote subprocess raises CanonicalReadError and preserves cursor!
            git_fail_log = root / "git_fail.log"
            stub_git_fail = _write_readonly_stub_git(root, git_fail_log, fail=True)
            with mock.patch.dict(os.environ, _claim_git_env(root)), self.assertRaises(CanonicalReadError):
                read_remote_claims(REPO_ROOT, git_executable=str(stub_git_fail))

    def test_inline_reply_order_cannot_resolve_a_tied_peer_edit(self):
        cfg = OperatorConfig(mode="shadow", operator="TeodorDjelic", peer="K0V4C")
        observer = ShadowObserver(cfg, github_client=_FakeReadClient(auth_login=cfg.operator))
        start = "2026-12-14T10:00:00Z"
        tied = "2026-12-14T10:00:01Z"
        later = "2026-12-14T10:00:02Z"
        for edited, replied, answered in ((tied, tied, False), (None, tied, True), (tied, later, True)):
            with self.subTest(edited=edited, replied=replied):
                thread = ReviewThreadRecord("PRRT_thread", False, False, "a.py", 1, (
                    ReviewThreadComment("PRRC_A", 1, cfg.peer, "First?", start, last_edited_at=edited),
                    ReviewThreadComment("PRRC_B", 2, cfg.peer, "Second?", tied),
                    ReviewThreadComment("PRRC_reply", 3, cfg.operator, "Done", replied),
                ))
                pr = _make_pr(review_threads=(thread,))
                target = reconcile_comment_targets(pr, cfg.operator).targets[0]
                self.assertEqual(target.answered, answered)
                obs, _, _ = observer._classify_pr(pr, {})
                self.assertEqual(obs["unanswered_peer_count"], 0 if answered else 1)
                self.assertEqual(obs["classification"] == "own_pr_feedback_pending", not answered)

    def test_list_continuation_fences_bound_cost_evidence(self):
        start = "- Example:\n\n    ~~~markdown\n"
        end = "    ~~~\n"
        example = start + indent(PLAIN_COST_BODY, "  ") + end
        self.assertFalse(parse_cost_impact(example).valid)
        self.assertTrue(parse_cost_impact(example + PLAIN_COST_BODY).valid)
        continuation = "- Example:\n  ~~~text\n  sample\n    ~~~\n\n"
        self.assertTrue(parse_cost_impact(continuation + PLAIN_COST_BODY).valid)

    def test_nested_list_fence_closes_relative_to_item_not_opener(self):
        start = "1. Outer\n   - Inner\n\n        ```md\n     sample\n"
        self.assertTrue(parse_cost_impact(start + "     ```\n\n" + PLAIN_COST_BODY).valid)
        self.assertTrue(parse_cost_impact(start + "        ```\n\n" + PLAIN_COST_BODY).valid)
        # A too-deep marker is literal inside the item; a real dedent ends the item itself.
        self.assertFalse(parse_cost_impact(start + "         ```\n\n" + indent(PLAIN_COST_BODY, "     ")).valid)
        self.assertTrue(parse_cost_impact(start + "         ```\n\n" + PLAIN_COST_BODY).valid)

    def test_four_space_fence_cannot_expose_cost_evidence(self):
        for fence in ("~~~", "```"):
            with self.subTest(fence=fence):
                example = f"{fence}markdown\n    {fence}\n"
                self.assertFalse(parse_cost_impact(example + PLAIN_COST_BODY + fence + "\n").valid)
                self.assertTrue(parse_cost_impact(example + "   " + fence + "\n" + PLAIN_COST_BODY).valid)
                self.assertTrue(parse_cost_impact(f"- {fence}md\n     {fence}\n" + PLAIN_COST_BODY).valid)
                self.assertFalse(parse_cost_impact(f"- {fence}md\n      {fence}\n" + indent(PLAIN_COST_BODY, "  ")).valid)
                self.assertTrue(parse_cost_impact(f"- {fence}md\n      {fence}\n" + PLAIN_COST_BODY).valid)

    def test_inline_comment_suffix_cannot_become_a_cost_heading(self):
        note = "Editor note <!--\n-->"
        self.assertFalse(parse_cost_impact(note + " " + PLAIN_COST_BODY).valid)
        self.assertTrue(parse_cost_impact(note + "\n" + PLAIN_COST_BODY).valid)

    def test_indented_comment_opener_is_code_not_a_hidden_disclosure(self):
        self.assertTrue(parse_cost_impact("Example:\n\n    <!--\n\n" + PLAIN_COST_BODY).valid)
        self.assertFalse(parse_cost_impact("<!--\n" + PLAIN_COST_BODY + "    -->\n").valid)
        self.assertTrue(parse_cost_impact("<!--\n    -->\n" + PLAIN_COST_BODY).valid)

    def test_block_comment_interrupts_backticks_before_inline_matching(self):
        hidden = "Example `\n<!--\n`\n\n" + PLAIN_COST_BODY + "-->\n"
        self.assertFalse(parse_cost_impact(hidden).valid)
        self.assertTrue(parse_cost_impact(hidden + BOLD_COST_BODY).valid)
        quoted = "Example `<!--`\n\n" + PLAIN_COST_BODY
        self.assertTrue(parse_cost_impact(quoted).valid)
        self.assertFalse(parse_cost_impact(quoted + "- Cost-Spike Risk: spike-risk\n").valid)

    def test_block_openers_interrupt_inline_spans_even_without_a_closer(self):
        for opening, closing in (("<!--", ""), ("<pre>", "</pre>\n"), ("   <PRE>", "</PRE>\n")):
            with self.subTest(opening=opening):
                hidden = f"Example `\n{opening}\n`\n\n{PLAIN_COST_BODY}{closing}"
                self.assertFalse(parse_cost_impact(hidden).valid)
                if closing:
                    self.assertTrue(parse_cost_impact(hidden + BOLD_COST_BODY).valid)
        self.assertFalse(parse_cost_impact("Literal ``\n<!--\n``.\n\n" + BOLD_COST_BODY).valid)

    def test_inline_html_and_autolinks_do_not_interrupt_quoted_cost_examples(self):
        example = PLAIN_COST_BODY.replace("- Cost-Spike Risk: none", "Example: `\n<https://example.org>\nCost-Spike Risk: none\n`")
        self.assertFalse(parse_cost_impact(example).valid)
        self.assertTrue(parse_cost_impact("Example ``\n<span> <!--\n``.\n\n" + PLAIN_COST_BODY).valid)

    def test_raw_block_backticks_cannot_pair_with_visible_quoted_comment(self):
        for opening, closing in (("<pre>", "</pre>"), ("<script>", "</script>"),
                                 ("<!--", "-->"), ("```text", "```")):
            with self.subTest(opening=opening):
                example = f"\n{opening}\nBacktick: `\n{closing}\nUse `<!--` here.\n\n"
                conflict = PLAIN_COST_BODY + example + "- Cost-Spike Risk: spike-risk\n"
                self.assertFalse(parse_cost_impact(conflict).valid)
                self.assertTrue(parse_cost_impact(example + PLAIN_COST_BODY).valid)

    def test_block_comment_closing_line_cannot_supply_cost_evidence(self):
        for note in ("<!-- Editor note\n-->", "<!-- Editor note -->", "   <!-- note\n    -->"):
            with self.subTest(note=note):
                self.assertFalse(parse_cost_impact(note + " " + PLAIN_COST_BODY).valid)
                self.assertTrue(parse_cost_impact(note + "\n" + PLAIN_COST_BODY).valid)
                self.assertTrue(parse_cost_impact(PLAIN_COST_BODY + note + " - Cost-Spike Risk: spike-risk\n").valid)

    def test_setext_heading_ends_cost_section_before_its_title(self):
        fields = PLAIN_COST_BODY.split("\n", 1)[1]
        for underline in ("-------", "=======", "   ---  ", "="):
            with self.subTest(underline=underline):
                next_section = f"Example\n{underline}\n\n"
                self.assertFalse(parse_cost_impact("## Cost Impact\n\n" + next_section + fields).valid)
                valid = PLAIN_COST_BODY + "\n" + next_section + "- Cost-Spike Risk: spike-risk\n"
                self.assertTrue(parse_cost_impact(valid).valid)
        # Without a preceding paragraph the dashes are a thematic break, not a heading.
        self.assertTrue(parse_cost_impact("## Cost Impact\n\n---\n\n" + fields).valid)
        self.assertFalse(parse_cost_impact(PLAIN_COST_BODY + "---\n- Cost-Spike Risk: spike-risk\n").valid)

    def test_raw_pre_terminator_ignores_backticks(self):
        self.assertTrue(parse_cost_impact("<pre>\nExample `</pre>`\n\n" + PLAIN_COST_BODY).valid)

    def test_unquoted_heading_ends_lazy_quote_and_cost_section(self):
        fields = PLAIN_COST_BODY.split("\n", 1)[1]
        self.assertFalse(parse_cost_impact("## Cost Impact\n> Note\n  ## Example\n\n" + fields).valid)

    def test_indented_cost_headings_and_section_boundaries(self):
        fields = PLAIN_COST_BODY.split("\n", 1)[1]
        for spaces in range(4):
            indent = " " * spaces
            with self.subTest(spaces=spaces):
                self.assertTrue(parse_cost_impact(indent + PLAIN_COST_BODY).valid)
            for heading in ("# Example", "## Example"):
                with self.subTest(spaces=spaces, heading=heading):
                    self.assertFalse(parse_cost_impact(f"## Cost Impact\n\n{indent}{heading}\n{fields}").valid)
        self.assertFalse(parse_cost_impact("    " + PLAIN_COST_BODY).valid)

    def test_raw_html_blocks_cannot_supply_a_cost_disclosure(self):
        for opening, closing in (
            ("<div>", "</div>"), ("<DETAILS open>", "</DETAILS>"), ("  <table>", "</table>"),
            ("<custom-element>", "</custom-element>"), ("<?example", "?>"),
            ("<![CDATA[", "]]>"), ("<!DOCTYPE", ">"),
        ):
            with self.subTest(opening=opening):
                example = f"{opening}\n{PLAIN_COST_BODY}{closing}\n"
                self.assertFalse(parse_cost_impact(example).valid)
                visible = parse_cost_impact(example + "\n" + BOLD_COST_BODY)
                self.assertTrue(visible.valid)
                self.assertEqual(visible.risk_level, "low")
        self.assertFalse(parse_cost_impact("<div>\n</div>\n" + PLAIN_COST_BODY).valid)
        self.assertTrue(parse_cost_impact("<div>\n\n" + PLAIN_COST_BODY + "\n</div>").valid)

    def test_quoted_comment_syntax_preserves_real_disclosures_and_conflicts(self):
        for quote in ("Use `<!--` for comments.", "Use ``a ` <!-- example``.", "Literal ``\nexample <!--\n``."):
            with self.subTest(quote=quote):
                self.assertTrue(parse_cost_impact(quote + "\n\n" + BOLD_COST_BODY).valid)
                duplicate = BOLD_COST_BODY + quote + "\n- Cost-Spike Risk: spike-risk\n"
                self.assertFalse(parse_cost_impact(duplicate).valid)
                actual = quote + " <!-- real comment\n- Cost-Spike Risk: spike-risk\n    -->"
                self.assertTrue(parse_cost_impact(BOLD_COST_BODY + actual).valid)
        self.assertFalse(parse_cost_impact("Use `<!--` here. <!-- actual\n" + PLAIN_COST_BODY + "-->").valid)

    def test_trust_d005_copilot_and_fixed_cost_impact_parser(self) -> None:
        copilot = "Co-authored-by: Copilot <223556219+Copilot@users.noreply.github.com>"
        # Exact Copilot trailer with verified owner author/committer -> TRUSTED
        self.assertFalse(
            evaluate_trust_and_holds(
                _make_pr(commits=(CommitAuthorRecord("b" * 40, "TeodorDjelic", "TeodorDjelic", f"x\n\n{copilot}"),))
            ).hard_hold
        )
        # Substring human lookalike -> HOLD_PR
        self.assertTrue(
            evaluate_trust_and_holds(
                _make_pr(commits=(CommitAuthorRecord("b" * 40, "TeodorDjelic", "web-flow", "x\n\nCo-authored-by: fake-K0V4C <evil@example.com>"),))
            ).hard_hold
        )
        # Unrelated outsider comment does NOT veto owner PR
        t_out = evaluate_trust_and_holds(
            _make_pr(comments=(CommentRecord("IC_1", 1, "random-user", "hi", "2026-12-13T10:01:00Z"),))
        )
        self.assertFalse(t_out.hard_hold)
        self.assertEqual(t_out.outsider_comment_ids, ("IC_1",))

        # Fixed parse_cost_impact (Panel Defect 2): bold + plain formats pass; conflicts, 'lowest', out-of-section, missing AI Factory Spend fail!
        self.assertTrue(parse_cost_impact(BOLD_COST_BODY).auto_merge_allowed)
        self.assertTrue(parse_cost_impact(PLAIN_COST_BODY).auto_merge_allowed)
        self.assertFalse(parse_cost_impact(BOLD_COST_BODY.replace("`low`", "`lowest`")).valid)
        self.assertFalse(parse_cost_impact(BOLD_COST_BODY.replace("`low`", "`spike-risk`")).auto_merge_allowed)
        self.assertTrue(parse_cost_impact(BOLD_COST_BODY.replace("`low`", "`spike-risk`")).valid)
        self.assertFalse(parse_cost_impact(BOLD_COST_BODY + "\n- Cost-Spike Risk: none\n").valid)
        self.assertFalse(parse_cost_impact("\n".join(l for l in BOLD_COST_BODY.splitlines() if "AI Factory Spend" not in l)).valid)
        # Out-of-section example ignored; missing ## Cost Impact fails
        self.assertFalse(parse_cost_impact("## Summary\n- **Cost-Spike Risk:** `none`\n").valid)
        # Hidden HTML comment Cost Impact section must be rejected!
        self.assertFalse(parse_cost_impact(f"<!--\n{BOLD_COST_BODY}\n-->").valid)
        # Level-1 heading terminates ## Cost Impact so fields after `# Other` cannot fill missing entries!
        split_h1 = (
            "## Cost Impact\n"
            "- **Cost-Spike Risk:** `none`\n"
            "- **Runtime / Compute:** None\n"
            "# Other Section\n"
            "- **Azure / Cloud:** None\n"
            "- **Third-Party APIs:** None\n"
            "- **Database / Storage:** None\n"
            "- **Egress / Bandwidth:** None\n"
            "- **CI / Runners:** None\n"
            "- **AI Factory Spend:** Tracked\n"
        )
        self.assertFalse(parse_cost_impact(split_h1).valid)
        # Bold label with colon outside bold (`- **Cost-Spike Risk**: low`) accepted!
        self.assertTrue(parse_cost_impact(BOLD_COST_BODY.replace("**Cost-Spike Risk:**", "**Cost-Spike Risk**:")).valid)

    def test_cross_repo_closing_issues_same_thread_second_reply_and_no_change_summary(self) -> None:
        # 1. Cross-repo closing issue: trusted other/repo#104 MUST NOT overwrite outsider K0V4C/Erwin#104 in either order!
        for refs in (
            (("K0V4C/Erwin", 104, "outsider"), ("other/repo", 104, "K0V4C")),
            (("other/repo", 104, "K0V4C"), ("K0V4C/Erwin", 104, "outsider")),
        ):
            pr_mixed = _make_pr(linked_issue_refs=refs)
            td = evaluate_trust_and_holds(pr_mixed)
            self.assertTrue(td.hard_hold)
            self.assertEqual(td.status, "HOLD_PR")

        # 2. Two same-head peer comments on one inline thread across restart: 2nd comment MUST NOT be no_change!
        with tempfile.TemporaryDirectory() as tmp:
            t0 = dt.datetime(2026, 12, 13, 10, 0, 0, tzinfo=dt.timezone.utc)
            now_box = [t0]
            cfg = OperatorConfig(
                repo="K0V4C/Erwin", repo_root=REPO_ROOT, enabled=False, mode="shadow",
                operator="TeodorDjelic", peer="K0V4C", state_dir=Path(tmp) / "obs-thread",
                min_target_read_interval_seconds=0,
            )
            t1 = ReviewThreadRecord(
                id="PRRT_kwDOSame", is_resolved=False, is_outdated=False, path="a.py", line=10,
                comments=(ReviewThreadComment("PRRC_1", None, "K0V4C", "First?", "2026-12-13T10:01:00Z"),),
            )
            # Start with CI pending + 1 unanswered peer comment.
            gh = _FakeReadClient(auth_login="TeodorDjelic", prs={104: _make_pr(checks=(), review_threads=(t1,))})
            obs = ShadowObserver(cfg, github_client=gh, claims_reader=lambda: {}, clock=lambda: now_box[0])

            w1 = {"operator": "TeodorDjelic", "wake": {"target_kind": "pr", "target_number": 104, "head_sha": "b" * 40, "dedup_key": "K0V4C/Erwin:pr:104", "revision": 1, "seq": 1}, "latest_seq": 1, "cursor_gap": False}
            r1 = obs.observe(wake_response=w1)
            self.assertEqual(r1["observations"][0]["classification"], "own_pr_feedback_pending")
            self.assertNotIn("PRRC_1", r1["observations"][0]["summary"])
            self.assertNotIn("new feedback", r1["observations"][0]["summary"])

            # CI-only change (CI turns green, exact same unanswered comment PRRC_1) -> MUST NOT claim "new feedback"!
            gh.prs[104] = _make_pr(review_threads=(t1,))
            w_ci = {"operator": "TeodorDjelic", "wake": {"target_kind": "pr", "target_number": 104, "head_sha": "b" * 40, "dedup_key": "K0V4C/Erwin:pr:104", "revision": 2, "seq": 2}, "latest_seq": 2, "cursor_gap": False}
            r_ci = obs.observe(wake_response=w_ci)
            self.assertEqual(r_ci["observations"][0]["classification"], "own_pr_feedback_pending")
            self.assertIn("CI green", r_ci["observations"][0]["summary"])
            self.assertNotIn("new feedback", r_ci["observations"][0]["summary"])

            # Unchanged redelivery -> clean no_change summary (NOT stale unanswered alert text!)
            w2 = {"operator": "TeodorDjelic", "wake": {"target_kind": "pr", "target_number": 104, "head_sha": "b" * 40, "dedup_key": "K0V4C/Erwin:pr:104", "revision": 3, "seq": 3}, "latest_seq": 3, "cursor_gap": False}
            r2 = obs.observe(wake_response=w2)
            self.assertEqual(r2["observations"][0]["classification"], "no_change")
            self.assertIn("no change since last observation", r2["observations"][0]["summary"])
            self.assertNotIn("unanswered", r2["observations"][0]["summary"])

            # Second peer comment on the SAME already-unanswered inline thread -> detected as NEW feedback in human summary!
            t2 = ReviewThreadRecord(
                id="PRRT_kwDOSame", is_resolved=False, is_outdated=False, path="a.py", line=10,
                comments=(
                    ReviewThreadComment("PRRC_1", None, "K0V4C", "First?", "2026-12-13T10:01:00Z"),
                    ReviewThreadComment("PRRC_2", None, "K0V4C", "Second follow-up?", "2026-12-13T10:02:00Z"),
                ),
            )
            gh.prs[104] = _make_pr(review_threads=(t2,))
            obs_restarted = ShadowObserver(cfg, github_client=gh, claims_reader=lambda: {}, clock=lambda: now_box[0])
            w3 = {"operator": "TeodorDjelic", "wake": {"target_kind": "pr", "target_number": 104, "head_sha": "b" * 40, "dedup_key": "K0V4C/Erwin:pr:104", "revision": 4, "seq": 4}, "latest_seq": 4, "cursor_gap": False}
            r3 = obs_restarted.observe(wake_response=w3)
            self.assertEqual(r3["observations"][0]["classification"], "own_pr_feedback_pending")
            self.assertIn("new feedback", r3["observations"][0]["summary"])
            self.assertIn("since last observation", r3["observations"][0]["summary"])
            self.assertNotIn("PRRC_2", r3["observations"][0]["summary"])

            other = replace(t1, id="PRRT_other", comments=(replace(t1.comments[0], id="PRRC_other"),))
            gh.prs[104] = _make_pr(review_threads=(t2, other))
            both = obs_restarted.observe(wake_response=dict(w3, latest_seq=5, wake=dict(w3["wake"], seq=5, revision=5)))
            self.assertEqual(both["observations"][0]["unanswered_peer_count"], 2)
            answer = ReviewThreadComment("PRRC_answer", "PRRC_other", "TeodorDjelic", "Done", "2026-12-13T10:03:00Z")
            gh.prs[104] = _make_pr(review_threads=(t2, replace(other, comments=other.comments + (answer,))))
            restarted = ShadowObserver(cfg, github_client=gh, claims_reader=lambda: {}, clock=lambda: now_box[0])
            one = restarted.observe(wake_response=dict(w3, latest_seq=6, wake=dict(w3["wake"], seq=6, revision=6)))
            self.assertEqual(one["observations"][0]["unanswered_peer_count"], 1)
            self.assertNotIn("new feedback", one["observations"][0]["summary"])
            third = replace(t1, id="PRRT_third", comments=(replace(t1.comments[0], id="PRRC_third"),))
            top = CommentRecord("IC_top", 1, "K0V4C", "Original?", t1.comments[0].created_at)
            edited = replace(third, comments=(replace(third.comments[0], body="Edited inline?"),))
            for seq, (thread, comments) in enumerate((
                (third, ()), (edited, ()), (edited, (top,)), (edited, (replace(top, body="Edited top?"),)),
            ), start=7):
                gh.prs[104] = _make_pr(review_threads=(t2, thread), comments=comments)
                fresh = restarted.observe(wake_response=dict(w3, latest_seq=seq, wake=dict(w3["wake"], seq=seq, revision=seq)))
                self.assertIn("new feedback", fresh["observations"][0]["summary"])
            for unusable in ("[", "[{}]", '{"items":[{}]}', json.dumps(["a" * 64])):
                result, _, _ = restarted._classify_pr(gh.prs[104], {}, prev_feedback_fp=unusable)
                self.assertNotIn("new feedback", result["summary"])

        # Indented closing `-->` on HTML-commented Cost Impact section must still be rejected!
        indented_comment_cost = f"<!--\n{BOLD_COST_BODY}\n    -->\n"
        self.assertFalse(parse_cost_impact(indented_comment_cost).valid)
        self.assertFalse(parse_cost_impact(f"<PRE class='example'>\n{BOLD_COST_BODY}\n</pre>").valid)
        self.assertTrue(parse_cost_impact(f"<pre>\n{BOLD_COST_BODY}\n</pre>\n{BOLD_COST_BODY}").valid)

    def test_resumable_sweep_commit_debounce_failure_cooldown_owner_mismatch_midrun_stop_and_crash_replay(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            t0 = dt.datetime(2026, 12, 13, 10, 0, 0, tzinfo=dt.timezone.utc)
            now_box = [t0]

            # 1. Resumable bounded recovery sweep across >1 tick (12 open PRs with max_requests_per_tick=6)!
            prs_12 = {100 + i: _make_pr(number=100 + i, head_sha=f"{i:040x}") for i in range(12)}
            cfg_sw = OperatorConfig(
                repo="K0V4C/Erwin", repo_root=REPO_ROOT, enabled=False, mode="shadow",
                operator="TeodorDjelic", peer="K0V4C", state_dir=root / "obs-resumable",
                max_requests_per_tick=6, reconcile_interval_seconds=300,
            )
            gh_sw = _FakeReadClient(auth_login="TeodorDjelic", prs=prs_12)
            store_sw = ObserverStore(cfg_sw.state_dir)
            obs_sw = ShadowObserver(cfg_sw, github_client=gh_sw, store=store_sw, claims_reader=lambda: {}, clock=lambda: now_box[0])

            gap_resp = {"operator": "TeodorDjelic", "wake": None, "latest_seq": 50, "cursor_gap": True}
            seen_prs: list[int] = []
            ticks = 0
            while ticks < 10:
                ticks += 1
                res = obs_sw.observe(wake_response=gap_resp)
                self.assertTrue(res["sweep_ran"])
                seen_prs.extend(o["number"] for o in res["observations"] if o["target_kind"] == "pr")
                if not res.get("sweep_partial"):
                    break
                # Cursor MUST NOT advance until the entire sweep completes!
                self.assertEqual(store_sw.get_after_seq(), 0)
            self.assertEqual(sorted(seen_prs), sorted(prs_12.keys()))
            self.assertEqual(len(seen_prs), 12)  # Zero repeated PR reads!
            self.assertEqual(store_sw.get_after_seq(), 50)

            # 2. Commit-wake debounce & failed-target cooldown (zero API calls on immediate repeats)!
            cfg_cb = OperatorConfig(
                repo="K0V4C/Erwin", repo_root=REPO_ROOT, enabled=False, mode="shadow",
                operator="TeodorDjelic", peer="K0V4C", state_dir=root / "obs-commit",
                min_target_read_interval_seconds=15,
            )
            sha_c = "d" * 40
            gh_cb = _FakeReadClient(auth_login="TeodorDjelic", prs={104: _make_pr(head_sha=sha_c)})
            store_cb = ObserverStore(cfg_cb.state_dir)
            obs_cb = ShadowObserver(cfg_cb, github_client=gh_cb, store=store_cb, claims_reader=lambda: {}, clock=lambda: now_box[0])

            cw1 = {"operator": "TeodorDjelic", "wake": {"target_kind": "commit", "target_number": None, "head_sha": sha_c, "dedup_key": f"K0V4C/Erwin:commit:{sha_c}", "revision": 1, "seq": 1}, "latest_seq": 1, "cursor_gap": False}
            r_c1 = obs_cb.observe(wake_response=cw1)
            self.assertGreater(r_c1["api_requests_used"], 0)
            self.assertEqual(store_cb.get_after_seq(), 1)

            # Second commit wake 3s later -> debounced with ZERO API calls!
            now_box[0] = t0 + dt.timedelta(seconds=3)
            cw2 = {"operator": "TeodorDjelic", "wake": {"target_kind": "commit", "target_number": None, "head_sha": sha_c, "dedup_key": f"K0V4C/Erwin:commit:{sha_c}", "revision": 2, "seq": 2}, "latest_seq": 2, "cursor_gap": False}
            r_c2 = obs_cb.observe(wake_response=cw2)
            self.assertTrue(r_c2.get("debounced"))
            self.assertEqual(r_c2["api_requests_used"], 0)
            self.assertEqual(store_cb.get_after_seq(), 1)

            # Failed targeted wake -> records cooldown without consuming wake; immediate retry spends ZERO API calls!
            def _fail_pr(_num: int) -> PrBundle:
                raise CanonicalReadError("transient 502")

            gh_cb.get_pr_bundle = _fail_pr  # type: ignore[method-assign]
            fw = {"operator": "TeodorDjelic", "wake": {"target_kind": "pr", "target_number": 999, "head_sha": "e" * 40, "dedup_key": "K0V4C/Erwin:pr:999", "revision": 1, "seq": 3}, "latest_seq": 3, "cursor_gap": False}
            with self.assertRaises(CanonicalReadError):
                obs_cb.observe(wake_response=fw)
            self.assertEqual(store_cb.get_after_seq(), 1)

            now_box[0] = t0 + dt.timedelta(seconds=6)
            r_f_cool = obs_cb.observe(wake_response=fw)
            self.assertTrue(r_f_cool.get("debounced"))
            self.assertEqual(r_f_cool["api_requests_used"], 0)
            self.assertEqual(store_cb.get_after_seq(), 1)

            # 3. Token/owner mismatch & malformed wake envelope fail closed with ZERO gh calls and preserved cursor!
            gh_cb.reset_tick_budget()
            with self.assertRaises(ReceiverClientError):
                obs_cb.observe(wake_response={"operator": "K0V4C", "wake": None, "latest_seq": 5, "cursor_gap": False})
            self.assertEqual(gh_cb.requests_used, 0)
            self.assertEqual(store_cb.get_after_seq(), 1)

            with self.assertRaises(ReceiverClientError):
                obs_cb.observe(wake_response={"operator": "TeodorDjelic", "wake": {"target_kind": "commit", "head_sha": "../bad", "revision": 1, "seq": 2}, "latest_seq": 2, "cursor_gap": False})
            self.assertEqual(gh_cb.requests_used, 0)
            self.assertEqual(store_cb.get_after_seq(), 1)

            # 4. Mid-run stop barrier + one-shot resume!
            cfg_stop = OperatorConfig(
                repo="K0V4C/Erwin", repo_root=REPO_ROOT, enabled=False, mode="shadow",
                operator="TeodorDjelic", peer="K0V4C", state_dir=root / "obs-midstop",
            )
            store_stop = ObserverStore(cfg_stop.state_dir)
            gh_stop = _FakeReadClient(auth_login="TeodorDjelic", prs={104: _make_pr()})
            orig_get_pr = gh_stop.get_pr_bundle
            stop_injected = [False]

            def _get_pr_with_midrun_stop(num: int) -> PrBundle:
                if not stop_injected[0]:
                    stop_injected[0] = True
                    store_stop.write_stop_sentinel("mid_cycle_stop")
                return orig_get_pr(num)

            gh_stop.get_pr_bundle = _get_pr_with_midrun_stop  # type: ignore[method-assign]
            obs_stop = ShadowObserver(cfg_stop, github_client=gh_stop, store=store_stop, claims_reader=lambda: {}, clock=lambda: now_box[0])
            w_stop = {"operator": "TeodorDjelic", "wake": {"target_kind": "pr", "target_number": 104, "head_sha": "b" * 40, "dedup_key": "K0V4C/Erwin:pr:104", "revision": 1, "seq": 1}, "latest_seq": 1, "cursor_gap": False}
            r_mid = obs_stop.observe(wake_response=w_stop)
            self.assertTrue(r_mid.get("stopped"))
            self.assertEqual(store_stop.get_after_seq(), 0)
            # One-shot sentinel cleared -> next observe() resumes and commits cleanly!
            self.assertFalse(store_stop.is_stop_requested())
            r_resume = obs_stop.observe(wake_response=w_stop)
            self.assertFalse(r_resume.get("stopped", False))
            self.assertEqual(store_stop.get_after_seq(), 1)

            # 5. Post-commit crash replay (crash after commit_progress before stdout flush)!
            cfg_cr = OperatorConfig(
                repo="K0V4C/Erwin", repo_root=REPO_ROOT, enabled=False, mode="shadow",
                operator="TeodorDjelic", peer="K0V4C", state_dir=root / "obs-crash",
            )
            store_cr = ObserverStore(cfg_cr.state_dir)
            gh_cr = _FakeReadClient(auth_login="TeodorDjelic", prs={104: _make_pr()})
            obs_cr = ShadowObserver(cfg_cr, github_client=gh_cr, store=store_cr, claims_reader=lambda: {}, clock=lambda: now_box[0])
            # Simulate crash before ack_flushed_runs() by passing auto_flush=False and not calling ack_flushed_runs().
            obs_cr.observe(wake_response=w_stop, auto_flush=False)
            self.assertEqual(store_cr.get_after_seq(), 1)
            # Restart with no new wake -> replays the unflushed observation!
            obs_cr2 = ShadowObserver(cfg_cr, github_client=gh_cr, store=ObserverStore(cfg_cr.state_dir), claims_reader=lambda: {}, clock=lambda: now_box[0])
            r_replay = obs_cr2.observe(wake_response={"operator": "TeodorDjelic", "wake": None, "latest_seq": 1, "cursor_gap": False})
            self.assertEqual(len(r_replay.get("replayed_observations", [])), 1)
            self.assertEqual(r_replay["observations"][0]["number"], 104)
            # Subsequent run after auto_flush has zero duplicate replays!
            r_after_flush = obs_cr2.observe(wake_response={"operator": "TeodorDjelic", "wake": None, "latest_seq": 1, "cursor_gap": False})
            self.assertEqual(r_after_flush["observations"], [])

    def test_resumable_sweep_pins_watermark_restarts_on_reset_and_checkpoints_mid_bundle_budget(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            t0 = dt.datetime(2026, 12, 13, 10, 0, 0, tzinfo=dt.timezone.utc)
            now_box = [t0]

            # 1. Moving watermark during multi-tick sweep MUST NOT extend target_after_seq (so new wake for PR #101 is not skipped)!
            prs_4 = {101 + i: _make_pr(number=101 + i, head_sha=f"{i + 1:040x}") for i in range(4)}
            cfg_wm = OperatorConfig(
                repo="K0V4C/Erwin", repo_root=REPO_ROOT, enabled=False, mode="shadow",
                operator="TeodorDjelic", peer="K0V4C", state_dir=root / "obs-wm",
                max_requests_per_tick=4, reconcile_interval_seconds=300,
            )
            gh_wm = _FakeReadClient(auth_login="TeodorDjelic", prs=prs_4)
            store_wm = ObserverStore(cfg_wm.state_dir)
            obs_wm = ShadowObserver(cfg_wm, github_client=gh_wm, store=store_wm, claims_reader=lambda: {}, clock=lambda: now_box[0])

            # Tick 1 starts sweep at latest_seq=50, gen-1 -> scans PR 101 & 102, checkpoints without advancing after_seq.
            r1 = obs_wm.observe(wake_response={"operator": "TeodorDjelic", "receiver_generation": "gen-1", "wake": None, "latest_seq": 50, "cursor_gap": True})
            self.assertTrue(r1.get("sweep_partial"))
            self.assertEqual(store_wm.get_after_seq(), 0)

            # Before tick 2, seq=51 arrives for already-scanned PR #101 (latest_seq moves 50 -> 51).
            r2 = obs_wm.observe(wake_response={"operator": "TeodorDjelic", "receiver_generation": "gen-1", "wake": None, "latest_seq": 51, "cursor_gap": True})
            if r2.get("sweep_partial"):
                r2 = obs_wm.observe(wake_response={"operator": "TeodorDjelic", "receiver_generation": "gen-1", "wake": None, "latest_seq": 51, "cursor_gap": True})
            self.assertFalse(r2.get("sweep_partial", False))
            # Watermark stayed pinned at 50 (NOT 51!), so seq=51 remains pending and is never silently skipped!
            self.assertEqual(store_wm.get_after_seq(), 50)
            self.assertEqual(store_wm.get_receiver_generation(), "gen-1")

            # 2. Receiver generation reset mid-sweep restarts from PR 0 and commits the new generation's watermark!
            now_box[0] = t0 + dt.timedelta(seconds=310)
            r_gen1 = obs_wm.observe(wake_response={"operator": "TeodorDjelic", "receiver_generation": "gen-1", "wake": None, "latest_seq": 60, "cursor_gap": True})
            self.assertTrue(r_gen1.get("sweep_partial"))
            # Receiver resets to gen-2 with latest_seq=3 -> sweep restarts from PR #101!
            r_gen2 = obs_wm.observe(wake_response={"operator": "TeodorDjelic", "receiver_generation": "gen-2", "wake": None, "latest_seq": 3, "cursor_gap": True})
            self.assertEqual([o["number"] for o in r_gen2["observations"] if o["target_kind"] == "pr"][0], 101)
            while r_gen2.get("sweep_partial"):
                r_gen2 = obs_wm.observe(wake_response={"operator": "TeodorDjelic", "receiver_generation": "gen-2", "wake": None, "latest_seq": 3, "cursor_gap": True})
            self.assertEqual(store_wm.get_after_seq(), 3)
            self.assertEqual(store_wm.get_receiver_generation(), "gen-2")

            # 3. Mid-bundle TickBudgetExhaustedError with realistic paginated costs preserves completed PRs and retries unfinished PR!
            class _PaginatedCostClient:
                def __init__(self, max_tick: int) -> None:
                    self.max_tick = max_tick
                    self._used = 0
                    self.completed_prs: list[int] = []
                    self.pr_costs = {101: 11, 102: 12, 103: 11}
                    self.issues_cost = 3

                @property
                def requests_used(self) -> int:
                    return self._used

                def reset_tick_budget(self) -> None:
                    self._used = 0

                def _spend(self, n: int) -> None:
                    for _ in range(n):
                        if self._used >= self.max_tick:
                            raise TickBudgetExhaustedError(f"Exceeded max_requests_per_tick ({self.max_tick})")
                        self._used += 1

                def get_authenticated_login(self) -> str:
                    self._spend(1)
                    return "TeodorDjelic"

                def list_open_prs(self) -> list[int]:
                    self._spend(1)
                    return [101, 102, 103]

                def list_prs_for_commit(self, head_sha: str) -> list[int]:
                    self._spend(1)
                    return []

                def get_pr_bundle(self, pr_number: int) -> PrBundle:
                    self._spend(self.pr_costs[pr_number])
                    self.completed_prs.append(pr_number)
                    return _make_pr(number=pr_number, head_sha=f"{pr_number:040x}")

                def list_open_issues(self) -> list[IssueRecord]:
                    self._spend(self.issues_cost)
                    return []

                def get_issue(self, issue_number: int) -> IssueRecord:
                    self._spend(1)
                    return IssueRecord(issue_number, "t", "TeodorDjelic", "OPEN", (), "2026-12-13T10:00:00Z")

            cfg_pg = OperatorConfig(
                repo="K0V4C/Erwin", repo_root=REPO_ROOT, enabled=False, mode="shadow",
                operator="TeodorDjelic", peer="K0V4C", state_dir=root / "obs-paginated",
                max_requests_per_tick=20, reconcile_interval_seconds=300,
            )
            gh_pg = _PaginatedCostClient(max_tick=20)
            store_pg = ObserverStore(cfg_pg.state_dir)
            obs_pg = ShadowObserver(cfg_pg, github_client=gh_pg, store=store_pg, claims_reader=lambda: {}, clock=lambda: now_box[0])
            gap_pg = {"operator": "TeodorDjelic", "receiver_generation": "gen-p", "wake": None, "latest_seq": 25, "cursor_gap": True}

            # Tick 1: user(1)+list(1)+PR101(11)=13, then PR102(12) exhausts budget mid-bundle -> PR101 MUST be checkpointed!
            t1_res = obs_pg.observe(wake_response=gap_pg)
            self.assertTrue(t1_res.get("sweep_partial"))
            self.assertEqual([o["number"] for o in t1_res["observations"]], [101])
            self.assertEqual(store_pg.get_after_seq(), 0)
            self.assertEqual(store_pg.get_pending_sweep()["pr_index"], 1)

            # Tick 2: user(1)+PR102(12)=13, then PR103(11) exhausts budget mid-bundle -> PR102 checkpointed (PR101 NOT repeated)!
            t2_res = obs_pg.observe(wake_response=gap_pg)
            self.assertTrue(t2_res.get("sweep_partial"))
            self.assertEqual([o["number"] for o in t2_res["observations"]], [102])
            self.assertEqual(store_pg.get_after_seq(), 0)

            # Tick 3: user(1)+PR103(11)+issues(3)=15 <= 20 -> sweep finishes and commits watermark 25!
            t3_res = obs_pg.observe(wake_response=gap_pg)
            self.assertFalse(t3_res.get("sweep_partial", False))
            self.assertEqual([o["number"] for o in t3_res["observations"]], [103])
            self.assertEqual(gh_pg.completed_prs, [101, 102, 103])
            self.assertEqual(store_pg.get_after_seq(), 25)

            # 4. Pre-existing unsafe state_dir is rejected fail-closed WITHOUT mutating its permissions!
            unsafe_dir = root / "unsafe_obs_dir"
            unsafe_dir.mkdir()
            if os.name == "posix":
                os.chmod(unsafe_dir, 0o755)
            elif os.name == "nt":
                subprocess.run(["icacls", str(unsafe_dir), "/grant", "*S-1-1-0:(R)"], check=True, capture_output=True)
            with self.assertRaises(ValueError):
                ObserverStore(unsafe_dir)
            with self.assertRaises(ValueError):
                validate_private_dir(unsafe_dir)

    def test_closure_group1_resumable_commit_fanout_across_restart_and_later_wakes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            t0 = dt.datetime(2026, 12, 14, 0, 0, 0, tzinfo=dt.timezone.utc)
            sha_multi = "f" * 40

            class _CommitFanoutClient:
                updated = False

                def __init__(self, max_tick: int) -> None:
                    self.max_tick = max_tick
                    self._used = 0
                    self.read_prs: list[int] = []

                @property
                def requests_used(self) -> int:
                    return self._used

                def reset_tick_budget(self) -> None:
                    self._used = 0

                def _spend(self, n: int) -> None:
                    for _ in range(n):
                        if self._used >= self.max_tick:
                            raise TickBudgetExhaustedError(f"Exceeded max_requests_per_tick ({self.max_tick})")
                        self._used += 1

                def get_authenticated_login(self) -> str:
                    self._spend(1)
                    return "TeodorDjelic"

                def list_open_prs(self) -> list[int]:
                    self._spend(1)
                    return [201, 202, 203, 204, 205]

                def list_prs_for_commit(self, head_sha: str) -> list[int]:
                    self._spend(1)
                    if self.updated:
                        return [201, 202, 203, 204, 206]
                    return [201, 202, 203, 204] if head_sha == sha_multi else []

                def get_pr_bundle(self, pr_number: int) -> PrBundle:
                    self._spend(11)
                    self.read_prs.append(pr_number)
                    if self.updated and pr_number == 201:
                        return _make_pr(number=201, head_sha=sha_multi, checks=())
                    sha = "e" * 40 if pr_number == 205 else sha_multi
                    check = CheckRecord("factory-checks", "check_run", "COMPLETED", "SUCCESS", sha, "2026-12-14T00:00:00Z")
                    return _make_pr(number=pr_number, head_sha=sha, checks=(check,))

                def list_open_issues(self) -> list[IssueRecord]:
                    self._spend(1)
                    return []

                def get_issue(self, issue_number: int) -> IssueRecord:
                    self._spend(1)
                    return IssueRecord(issue_number, "t", "TeodorDjelic", "OPEN", (), "2026-12-14T00:00:00Z")

            cfg = OperatorConfig(
                repo="K0V4C/Erwin", repo_root=REPO_ROOT, enabled=False, mode="shadow",
                operator="TeodorDjelic", peer="K0V4C", state_dir=root / "obs-fanout",
                max_requests_per_tick=25, min_target_read_interval_seconds=15,
            )
            gh = _CommitFanoutClient(max_tick=25)
            commit_wake = {
                "operator": "TeodorDjelic",
                "receiver_generation": "gen-f",
                "wake": {
                    "operator": "TeodorDjelic",
                    "repo": "K0V4C/Erwin",
                    "target_kind": "commit",
                    "target_number": None,
                    "head_sha": sha_multi,
                    "dedup_key": f"K0V4C/Erwin:commit:{sha_multi}",
                    "revision": 1,
                    "seq": 1,
                },
                "min_available_seq": 1,
                "latest_seq": 2,
                "cursor_gap": False,
            }

            # Tick 1: user(1)+list_prs(1)+PR201(11)+PR202(11)=24, PR203 exhausts budget mid-bundle -> checkpoints 201 & 202!
            obs1 = ShadowObserver(cfg, github_client=gh, claims_reader=lambda: {}, clock=lambda: t0)
            r1 = obs1.observe(wake_response=commit_wake)
            self.assertTrue(r1.get("fanout_partial"))
            self.assertEqual([o["number"] for o in r1["observations"]], [201, 202])
            self.assertEqual(ObserverStore(cfg.state_dir).get_after_seq(), 0)

            # Restart with fresh ObserverStore & ShadowObserver: resumes from PR 203 without re-reading 201 or 202!
            obs2 = ShadowObserver(cfg, github_client=gh, claims_reader=lambda: {}, clock=lambda: t0)
            r2 = obs2.observe(wake_response=commit_wake)
            self.assertFalse(r2.get("fanout_partial", False))
            self.assertEqual([o["number"] for o in r2["observations"]], [203, 204])
            self.assertEqual(gh.read_prs, [201, 202, 203, 204])
            self.assertEqual(ObserverStore(cfg.state_dir).get_after_seq(), 1)

            # Later delivery (seq=2) now flows through cleanly!
            later_wake = {
                "operator": "TeodorDjelic",
                "receiver_generation": "gen-f",
                "wake": {
                    "operator": "TeodorDjelic",
                    "repo": "K0V4C/Erwin",
                    "target_kind": "pr",
                    "target_number": 205,
                    "head_sha": "e" * 40,
                    "dedup_key": "K0V4C/Erwin:pr:205",
                    "revision": 1,
                    "seq": 2,
                },
                "min_available_seq": 1,
                "latest_seq": 2,
                "cursor_gap": False,
            }
            r3 = obs2.observe(wake_response=later_wake)
            self.assertEqual([o["number"] for o in r3["observations"]], [205])
            self.assertEqual(ObserverStore(cfg.state_dir).get_after_seq(), 2)

            for reset in (False, True):
                with self.subTest(reset=reset):
                    local = replace(cfg, state_dir=root / f"interleaved-{reset}")
                    gh = _CommitFanoutClient(max_tick=25)

                    def restart(feed):
                        observer = ShadowObserver(local, github_client=gh, claims_reader=lambda: {}, clock=lambda: t0)
                        return observer.observe(wake_response=feed)

                    self.assertTrue(restart(commit_wake)["fanout_partial"])
                    if reset:
                        fresh = restart(dict(commit_wake, receiver_generation="replacement"))
                        self.assertTrue(fresh["fanout_partial"])
                        self.assertEqual(gh.read_prs, [201, 202, 201, 202])
                        self.assertEqual(ObserverStore(local.state_dir).get_after_seq(), 0)
                    else:
                        restart(dict(later_wake, latest_seq=3))
                        self.assertEqual(ObserverStore(local.state_dir).get_after_seq(), 2)
                        coalesced = dict(commit_wake["wake"], revision=2, seq=3)
                        gh.updated = True
                        replacement = dict(commit_wake, latest_seq=3, wake=coalesced)
                        restart(replacement)
                        self.assertEqual(gh.read_prs, [201, 202, 205, 203, 204])
                        self.assertEqual(ObserverStore(local.state_dir).get_after_seq(), 2)
                        first = restart(replacement)
                        self.assertTrue(first["fanout_partial"])
                        self.assertFalse(first["observations"][0]["ci_passed"])
                        self.assertNotEqual(first["observations"][0]["classification"], "no_change")
                        self.assertTrue(restart(replacement)["fanout_partial"])
                        self.assertEqual(ObserverStore(local.state_dir).get_after_seq(), 2)
                        self.assertEqual(restart(replacement)["observations"][0]["number"], 206)
                        self.assertEqual(gh.read_prs[5:], [201, 202, 203, 204, 206])
                        self.assertEqual(ObserverStore(local.state_dir).get_after_seq(), 3)

    def test_closure_group2_canonical_throttle_malformed_body_drift_early_hold_and_contradictory_feed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            state_file = root / "g2.json"
            log_file = root / "g2.log"
            head_sha = "b" * 40
            missing_head = "9" * 40
            base_state: dict[str, Any] = {
                "auth_login": "K0V4C",
                "null_rollup": True,
                "prs": {
                    "104": {
                        "title": "t",
                        "body": BOLD_COST_BODY,
                        "author": "TeodorDjelic",
                        "base_sha": "a" * 40,
                        "head_sha": head_sha,
                        "labels": ["a"],
                        "commits": [{"commit": {"oid": head_sha, "message": "m", "author": {"user": {"login": "TeodorDjelic"}}, "committer": {"user": {"login": "web-flow"}}}}],
                    }
                },
                "issues": {},
                "commit_pulls": {},
            }
            state_file.write_text(json.dumps(base_state), encoding="utf-8")
            stub_gh = _write_readonly_stub_gh(root, state_file, log_file)
            client = SubprocessGitHubReadClient("K0V4C/Erwin", gh_executable=str(stub_gh))

            # 1. Rate-limit 403 on required_status_checks raises CanonicalReadError (NOT unverified_non_admin);
            #    malformed 2xx [] raises CanonicalReadError; confirmed non-admin still returns unverified_non_admin.
            rl_state = json.loads(json.dumps(base_state))
            rl_state["required_checks_error"] = "HTTP 403: API rate limit exceeded"
            state_file.write_text(json.dumps(rl_state), encoding="utf-8")
            with self.assertRaises(CanonicalReadError):
                client.get_pr_bundle(104)

            bad_2xx = json.loads(json.dumps(base_state))
            bad_2xx["required_checks_raw"] = []
            state_file.write_text(json.dumps(bad_2xx), encoding="utf-8")
            with self.assertRaises(CanonicalReadError):
                client.get_pr_bundle(104)

            non_admin = json.loads(json.dumps(base_state))
            non_admin["required_checks_error"] = "HTTP 403: Must have admin rights to Repository."
            state_file.write_text(json.dumps(non_admin), encoding="utf-8")
            self.assertEqual(client.get_pr_bundle(104).required_checks_status, "unverified_non_admin")

            # 1b. Generic 404 on /branches/main/protection/required_status_checks (ordinary non-admin GitHub response):
            #     falls back to /branches/main (counted in request budget!), returns unverified_non_admin on protected=true,
            #     holds peer PR (never falsely ready), still reports own-PR feedback, and fails closed on nonexistent/throttled/malformed branch!
            generic_404 = json.loads(json.dumps(base_state))
            generic_404["required_checks_error"] = "gh: Not Found (HTTP 404)"
            generic_404["branch_meta"] = {
                "name": "main",
                "protected": True,
                "protection": {"required_status_checks": {"checks": [], "contexts": [], "enforcement_level": "off"}},
            }
            generic_404["prs"]["104"]["comments"] = [
                {"id": "IC_kwDOFeedback", "body": "Required question: check this?", "createdAt": "2026-12-13T10:01:00Z", "lastEditedAt": None, "author": {"login": "K0V4C"}}
            ]
            state_file.write_text(json.dumps(generic_404), encoding="utf-8")
            client.reset_tick_budget()
            bundle_404 = client.get_pr_bundle(104)
            self.assertEqual(bundle_404.required_checks_status, "unverified_non_admin")
            # Fallback call to /branches/main is counted in request accounting (10 requests instead of 9).
            self.assertEqual(client.requests_used, 10)
            # Peer PR is held (never falsely ready), while own PR still reports pending feedback!
            cfg_peer = OperatorConfig(repo="K0V4C/Erwin", repo_root=REPO_ROOT, enabled=False, mode="shadow", operator="K0V4C", peer="TeodorDjelic", state_dir=root / "obs-404-peer")
            obs_peer_res, _, _ = ShadowObserver(cfg_peer, github_client=client)._classify_pr(
                _make_pr(author="TeodorDjelic", required_checks_status="unverified_non_admin"), {}
            )
            self.assertEqual(obs_peer_res["classification"], "hold_requires_human")
            self.assertIn("required_checks_unverified_non_admin", obs_peer_res["holds"])
            self.assertFalse(obs_peer_res["ci_passed"])
            self.assertIn("required checks unverified", obs_peer_res["summary"])
            cfg_own = OperatorConfig(repo="K0V4C/Erwin", repo_root=REPO_ROOT, enabled=False, mode="shadow", operator="TeodorDjelic", peer="K0V4C", state_dir=root / "obs-404-own")
            obs_own_res, _, _ = ShadowObserver(cfg_own, github_client=client)._classify_pr(bundle_404, {})
            self.assertEqual(obs_own_res["classification"], "own_pr_feedback_pending")
            self.assertFalse(obs_own_res["ci_passed"])
            self.assertIn("required checks unverified", obs_own_res["summary"])

            # Nonexistent branch (fallback /branches/main also 404) -> CanonicalReadError!
            missing_br = json.loads(json.dumps(generic_404))
            del missing_br["branch_meta"]
            state_file.write_text(json.dumps(missing_br), encoding="utf-8")
            with self.assertRaises(CanonicalReadError):
                client.get_pr_bundle(104)

            # Malformed branch metadata (missing boolean protected) -> CanonicalReadError!
            bad_br = json.loads(json.dumps(generic_404))
            bad_br["branch_meta"] = {"name": "main"}
            state_file.write_text(json.dumps(bad_br), encoding="utf-8")
            with self.assertRaises(CanonicalReadError):
                client.get_pr_bundle(104)

            # Throttled fallback -> CanonicalReadError!
            rl_br = json.loads(json.dumps(generic_404))
            rl_br["branch_meta_error"] = "HTTP 403: API rate limit exceeded"
            state_file.write_text(json.dumps(rl_br), encoding="utf-8")
            with self.assertRaises(CanonicalReadError):
                client.get_pr_bundle(104)

            # 2. Malformed commit-to-PR state, missing issue state/labels, and nameless PR label fail closed!
            bad_cp = json.loads(json.dumps(base_state))
            bad_cp["commit_pulls"] = {head_sha: [{"number": 104}]}  # missing state
            state_file.write_text(json.dumps(bad_cp), encoding="utf-8")
            with self.assertRaises(CanonicalReadError):
                client.list_prs_for_commit(head_sha)

            bad_iss = json.loads(json.dumps(base_state))
            bad_iss["issues"] = {"200": {"number": 200, "title": "x", "user": {"login": "K0V4C"}}}  # missing state & labels
            state_file.write_text(json.dumps(bad_iss), encoding="utf-8")
            with self.assertRaises(CanonicalReadError):
                client.list_open_issues()

            bad_lbl = json.loads(json.dumps(base_state))
            bad_lbl["prs"]["104"]["raw_label_nodes"] = [{"name": ""}]
            state_file.write_text(json.dumps(bad_lbl), encoding="utf-8")
            with self.assertRaises(CanonicalReadError):
                client.get_pr_bundle(104)

            # 3. Same-head PR body drift (`low` -> `spike-risk`) caught by post-pagination drift check!
            body_drift = json.loads(json.dumps(base_state))
            body_drift["prs"]["104"]["drift_body"] = BOLD_COST_BODY.replace("`low`", "`spike-risk`")
            state_file.write_text(json.dumps(body_drift), encoding="utf-8")
            with self.assertRaises(CanonicalReadError):
                client.get_pr_bundle(104)

            # 4. Early isolated ownership hold: PR #104 has null headRepositoryOwner AND unavailable head object
            #    (repository.object == null), yet sweep immediately holds #104 and still observes healthy PR #105!
            early_hold = json.loads(json.dumps(base_state))
            early_hold["null_object_oids"] = [missing_head]
            early_hold["prs"]["104"]["head_owner"] = None
            early_hold["prs"]["104"]["head_sha"] = missing_head
            early_hold["prs"]["105"] = json.loads(json.dumps(base_state["prs"]["104"]))
            state_file.write_text(json.dumps(early_hold), encoding="utf-8")
            cfg_eh = OperatorConfig(
                repo="K0V4C/Erwin", repo_root=REPO_ROOT, enabled=False, mode="shadow",
                operator="K0V4C", peer="TeodorDjelic", state_dir=root / "obs-early-hold",
            )
            obs_eh = ShadowObserver(cfg_eh, github_client=client, claims_reader=lambda: {})
            eh_res = obs_eh.observe(force_sweep=True)
            by_num = {o["number"]: o for o in eh_res["observations"]}
            self.assertEqual(by_num[104]["classification"], "hold_external_or_fork")
            self.assertNotEqual(by_num[105]["classification"], "hold_external_or_fork")

            # 5. Contradictory receiver poll data rejected before any GitHub call or cursor advance!
            cfg_feed = OperatorConfig(
                repo="K0V4C/Erwin", repo_root=REPO_ROOT, enabled=False, mode="shadow",
                operator="TeodorDjelic", peer="K0V4C", state_dir=root / "obs-feed",
            )
            gh_fake = _FakeReadClient(auth_login="TeodorDjelic", prs={104: _make_pr()})
            obs_feed = ShadowObserver(cfg_feed, github_client=gh_fake, claims_reader=lambda: {})
            for gap in (False, True):
                with self.subTest(gap=gap), self.assertRaises(ReceiverClientError):
                    obs_feed.observe(wake_response={
                        "operator": "TeodorDjelic", "receiver_generation": "g1",
                        "wake": None, "min_available_seq": 1, "latest_seq": 2, "cursor_gap": gap,
                    })
            # Contradictory: min_available_seq=5 with before_seq=0 but cursor_gap=False
            with self.assertRaises(ReceiverClientError):
                obs_feed.observe(
                    wake_response={
                        "operator": "TeodorDjelic",
                        "receiver_generation": "g1",
                        "wake": None,
                        "min_available_seq": 5,
                        "latest_seq": 8,
                        "cursor_gap": False,
                    }
                )
            # Contradictory: arbitrary dedup_key not matching repo:kind:target
            with self.assertRaises(ReceiverClientError):
                obs_feed.observe(
                    wake_response={
                        "operator": "TeodorDjelic",
                        "receiver_generation": "g1",
                        "wake": {
                            "operator": "TeodorDjelic",
                            "repo": "K0V4C/Erwin",
                            "target_kind": "pr",
                            "target_number": 104,
                            "head_sha": head_sha,
                            "dedup_key": "other/repo:pr:999",
                            "revision": 1,
                            "seq": 1,
                        },
                        "min_available_seq": 1,
                        "latest_seq": 1,
                        "cursor_gap": False,
                    }
                )
            self.assertEqual(gh_fake.requests_used, 0)
            self.assertEqual(ObserverStore(cfg_feed.state_dir).get_after_seq(), 0)

    def test_peer_versions_above_3000_still_detect_new_comments_without_storing_text(self):
        cfg = OperatorConfig(mode="shadow", operator="TeodorDjelic", peer="K0V4C")
        observer = ShadowObserver(cfg, github_client=_FakeReadClient(auth_login=cfg.operator))
        threads = tuple(
            ReviewThreadRecord(
                f"PRRT_{i}", False, False, "a.py", 1,
                tuple(ReviewThreadComment(f"PRRC_{i}_{j}", None, cfg.peer, "private text", "2026-12-13T01:00:00Z")
                      for j in range(100)),
            )
            for i in range(31)
        )
        pr = _make_pr(review_threads=threads)
        _, _, baseline = observer._classify_pr(pr, {})
        self.assertIsNotNone(baseline)
        self.assertNotIn("private text", baseline)
        self.assertNotIn("PRRC_", baseline)
        new = CommentRecord("IC_extra", 55, cfg.peer, "Question?", "2026-12-13T01:05:00Z")
        obs, _, _ = observer._classify_pr(replace(pr, comments=(new,)), {}, prev_feedback_fp=baseline)
        self.assertIn("new feedback", obs["summary"])

    def test_canonical_error_checkpoints_completed_prefix_with_cooldown_and_replay(self):
        for phase in ("fanout", "sweep", "issues"):
            with self.subTest(phase=phase), tempfile.TemporaryDirectory() as tmp:
                cfg = OperatorConfig(mode="shadow", state_dir=Path(tmp) / "state")
                gh = _FakeReadClient(auth_login=cfg.operator, prs={n: _make_pr(number=n) for n in (1, 2)})
                store = ObserverStore(cfg.state_dir)
                now = dt.datetime(2026, 12, 14, tzinfo=dt.timezone.utc)
                claims = mock.Mock(return_value={})
                key = f"{cfg.repo}:commit:{'b' * 40}"
                sweep = phase != "fanout"
                feed = {"receiver_generation": "g", "cursor_gap": sweep, "latest_seq": 1, "wake": None if sweep else {
                    "target_kind": "commit", "head_sha": "b" * 40, "revision": 1, "seq": 1, "dedup_key": key,
                }}

                def tick():
                    return ShadowObserver(cfg, github_client=gh, claims_reader=claims, clock=lambda: now).observe(wake_response=feed)

                reads = []
                read = gh.get_pr_bundle

                def read_pr(number):
                    reads.append(number)
                    if phase != "issues" and reads == [1, 2]:
                        fail()
                    return read(number)

                def fail():
                    nonlocal now
                    now += dt.timedelta(seconds=301)
                    raise CanonicalReadError("transient fixture failure")

                gh.get_pr_bundle = read_pr
                with mock.patch.object(gh, "list_open_issues", fail), self.assertRaisesRegex(CanonicalReadError, "transient"):
                    tick()
                completed = [1, 2] if phase == "issues" else [1]
                pending = store.get_pending_sweep() if sweep else store.get_pending_commit(key)
                self.assertIsNotNone(pending)
                self.assertEqual(pending["pr_index"], len(completed))
                self.assertEqual(store.get_after_seq(), 0)
                self.assertIsNone(store.get_last_sweep_at())
                self.assertEqual([o["number"] for o in store.get_unflushed_runs()[0][1]], completed)
                claims.reset_mock()
                now += dt.timedelta(seconds=(300 if sweep else 15) - 1)
                paused = tick()
                self.assertEqual(paused["api_requests_used"], 0)
                claims.assert_not_called()
                self.assertEqual([o["number"] for o in paused["replayed_observations"]], completed)
                self.assertEqual(store.get_unflushed_runs(), [])
                self.assertEqual(store.get_after_seq(), 0)
                self.assertIsNone(store.get_last_sweep_at())
                now += dt.timedelta(seconds=1)
                resumed = tick()
                self.assertEqual(reads, [1, 2] if phase == "issues" else [1, 2, 2])
                self.assertEqual([o["number"] for o in resumed["observations"]], [] if phase == "issues" else [2])
                self.assertEqual(store.get_after_seq(), 1)
                self.assertIsNone(store.get_pending_sweep())
                self.assertIsNone(store.get_pending_commit(key))
                self.assertIsNone(store.get_last_sweep_attempt_at())
                self.assertIsNone(store.get_target_failure(key))

    def test_partial_failure_cooldown_survives_restart(self) -> None:
        for sweep in (True, False):
            with self.subTest(sweep=sweep), tempfile.TemporaryDirectory() as tmp:
                cfg = OperatorConfig(repo="K0V4C/Erwin", repo_root=REPO_ROOT, enabled=False, mode="shadow",
                                     operator="TeodorDjelic", peer="K0V4C", state_dir=Path(tmp) / "state",
                                     max_requests_per_tick=3)
                gh = _FakeReadClient(auth_login=cfg.operator, prs={i: _make_pr(number=i) for i in (1, 2)})
                now = dt.datetime(2026, 12, 13, tzinfo=dt.timezone.utc)
                claims = mock.Mock(return_value={})
                feed = {"receiver_generation": "g", "cursor_gap": sweep, "latest_seq": 1, "wake": None if sweep else {
                    "target_kind": "commit", "head_sha": "b" * 40, "revision": 1, "seq": 1,
                    "dedup_key": f"{cfg.repo}:commit:{'b' * 40}",
                }}

                def tick():
                    return ShadowObserver(cfg, github_client=gh, claims_reader=claims, clock=lambda: now).observe(wake_response=feed)

                def fail(number):
                    nonlocal now
                    if not sweep:
                        now += dt.timedelta(seconds=20)
                    raise CanonicalReadError("offline failure")

                self.assertTrue(tick()["sweep_partial" if sweep else "fanout_partial"])
                with mock.patch.object(gh, "get_pr_bundle", fail), self.assertRaises(CanonicalReadError):
                    tick()
                claims.reset_mock()
                self.assertEqual(tick()["api_requests_used"], 0)
                claims.assert_not_called()
                self.assertEqual(ObserverStore(cfg.state_dir).get_after_seq(), 0)
                now += dt.timedelta(seconds=300 if sweep else 15)
                self.assertEqual(tick()["observations"][0]["number"], 2)
                self.assertEqual(ObserverStore(cfg.state_dir).get_after_seq(), 1)

    def test_flush_quota_and_cli_error_channels(self) -> None:
        from factory.operator import cli

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            store = ObserverStore(root / "state")
            store.commit_progress(observations_to_persist=[{"summary": "keep"}])
            cfg = OperatorConfig(repo="K0V4C/Erwin", repo_root=REPO_ROOT, enabled=False, mode="shadow",
                                 operator="TeodorDjelic", peer="K0V4C", state_dir=store.state_dir, max_db_bytes=1)
            observer = ShadowObserver(cfg, github_client=_FakeReadClient(auth_login=cfg.operator))
            with closing(store._connect()) as reader:
                reader.execute("BEGIN")
                reader.execute("SELECT * FROM meta").fetchall()
                store.ensure_identity(cfg.repo, cfg.operator)
                observer.observe(auto_flush=False, wake_response={"wake": None, "latest_seq": 0})
                with self.assertRaises(StorageQuotaExceededError):
                    observer.ack_flushed_runs()
            self.assertEqual(len(store.get_unflushed_runs()), 1)
            args = ["--mode", "shadow", "--allow-shadow", "--operator", cfg.operator, "--state-dir", str(store.state_dir)]
            with (mock.patch("sys.stdout", new_callable=io.StringIO) as out,
                  mock.patch("sys.stderr", new_callable=io.StringIO) as err,
                  mock.patch.object(ShadowObserver, "ack_flushed_runs", side_effect=StorageQuotaExceededError("full"))):
                self.assertEqual(cli.main(["observe", *args]), 2)
                self.assertEqual(json.loads(out.getvalue())["writes"], 0)
                self.assertEqual(json.loads(err.getvalue())["reason"], "full")
            with (mock.patch("sys.stdout", new_callable=io.StringIO) as out,
                  mock.patch.object(cli, "read_private_secret_file", return_value=b"fixture"),
                  mock.patch.object(cli, "load_operator_tokens_file", return_value={"K0V4C": "only-for-test-0001"})):
                self.assertEqual(cli.main(["serve-receiver", *args, "--secret-file", "unused", "--tokens-file", "unused",
                                           "--ready-file", str(root), "--duration-seconds", "0.1"]), 2)
                self.assertEqual(json.loads(out.getvalue())["status"], "error")

    def test_pre_full_store_upgrade_retains_pending_work_and_replay(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = ObserverStore(Path(tmp) / "obs")
            replay = store.commit_progress(after_seq=7, observations_to_persist=[{"summary": "keep"}])
            pending = {"dedup_key": "repo:commit:abc", "rx_gen": "g", "pr_index": 2}
            with closing(store._connect()) as conn:
                conn.execute("PRAGMA auto_vacuum=NONE")
                conn.execute("VACUUM")
                conn.execute("INSERT INTO meta VALUES ('pending_commit', ?)", (json.dumps(pending),))
                conn.commit()
            reopened = ObserverStore(store.state_dir)
            with closing(reopened._connect()) as conn:
                self.assertEqual(conn.execute("PRAGMA auto_vacuum").fetchone()[0], 1)
            self.assertEqual(reopened.get_pending_commit(pending["dedup_key"]), pending)
            self.assertEqual(reopened.get_after_seq(), 7)
            self.assertEqual(reopened.get_unflushed_runs(), [(replay, [{"summary": "keep"}])])

    def test_observer_pinned_reader_quota_and_flushed_reclamation(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(StorageQuotaExceededError):
                ObserverStore(Path(tmp) / "obs", max_db_bytes=1)
            self.assertLessEqual(sum(p.stat().st_size for p in (Path(tmp) / "obs").glob("observer.sqlite3*")), 1)
            store = ObserverStore(Path(tmp) / "obs")
            old = store.commit_progress(after_seq=1, observations_to_persist=[{"summary": "a" * 160000}])
            store.mark_runs_flushed([old])
            keep = store.commit_progress(after_seq=2, observations_to_persist=[{"summary": "keep"}])
            with closing(store._connect()) as reader:
                self.assertEqual(reader.execute("PRAGMA auto_vacuum").fetchone()[0], 1)
                reader.execute("BEGIN")
                reader.execute("SELECT * FROM meta").fetchall()
                store.record_sweep_attempt("first")
                store.max_db_bytes = store._projected_db_bytes(reader) + 1
                for write in (
                    lambda: store.mark_runs_flushed([keep]),
                    lambda: store.record_sweep_attempt("second"),
                    lambda: store.record_target_failure("test", "second"),
                    lambda: store.ensure_identity("repo", "owner"),
                    lambda: store.commit_progress(after_seq=3),
                ):
                    with self.assertRaises(StorageQuotaExceededError):
                        write()
                    physical = sum(p.stat().st_size for p in store.state_dir.glob("observer.sqlite3*"))
                    self.assertLessEqual(physical, store.max_db_bytes)
                self.assertEqual(store.get_after_seq(), 2)
                self.assertEqual(store.get_last_sweep_attempt_at(), "first")
                self.assertIsNone(store.get_target_failure("test"))
                self.assertEqual(store.get_unflushed_runs(), [(keep, [{"summary": "keep"}])])

            before = store.db_path.stat().st_size
            with closing(store._connect()) as conn:
                store.max_db_bytes = store._projected_db_bytes(conn, committing=True) + 8192
            store.commit_progress(after_seq=3, observations_to_persist=[{"summary": "b" * 50000}])
            self.assertLess(store.db_path.stat().st_size, before)
            self.assertEqual(store.get_after_seq(), 3)
            self.assertEqual(store.get_unflushed_runs()[0], (keep, [{"summary": "keep"}]))

    def test_closure_group3_atomic_stop_commit_startup_sidecar_and_bounded_observer_storage(self) -> None:
        from factory.operator.observer import _STOP_ABORTED_SENTINEL

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            # 1. Atomic stop_commit.lock: stop written right before commit_progress aborts commit cleanly without advancing cursor!
            store = ObserverStore(root / "obs-atomic-stop")
            store.write_stop_sentinel("boundary_stop")
            res = store.commit_progress(
                expected_after_seq=0,
                after_seq=5,
                last_sweep_at="2026-12-14T00:00:00+00:00",
                abort_if_stop_requested=True,
            )
            self.assertIs(res, _STOP_ABORTED_SENTINEL)
            self.assertEqual(store.get_after_seq(), 0)
            self.assertIsNone(store.get_last_sweep_at())
            self.assertFalse(store.is_stop_requested())

            # 2. CLI `stop` on unsafe existing state_dir returns structured JSON exit 2 (never a traceback)!
            unsafe_dir = root / "unsafe_stop_dir"
            unsafe_dir.mkdir()
            if os.name == "posix":
                os.chmod(unsafe_dir, 0o755)
            elif os.name == "nt":
                subprocess.run(["icacls", str(unsafe_dir), "/grant", "*S-1-1-0:(R)"], check=True, capture_output=True)
            stop_proc = subprocess.run(
                [
                    sys.executable, "-m", "factory.operator", "stop",
                    "--repo", str(REPO_ROOT), "--mode", "shadow", "--allow-shadow",
                    "--operator", "TeodorDjelic", "--state-dir", str(unsafe_dir),
                ],
                cwd=str(REPO_ROOT), text=True, encoding="utf-8", capture_output=True, timeout=15, check=False,
            )
            self.assertEqual(stop_proc.returncode, 2)
            self.assertEqual(json.loads(stop_proc.stdout)["status"], "error")

            # 3. Concurrent ObserverStore startup (`stop`) while observer opens/closes WAL connections on Windows!
            race_dir = root / "obs-wal-startup"
            base_store = ObserverStore(race_dir)
            stop_flag = threading.Event()
            race_errors: list[Exception] = []

            def _writer_loop() -> None:
                seq = 0
                while not stop_flag.is_set() and seq < 20:
                    try:
                        base_store.commit_progress(expected_after_seq=seq, after_seq=seq + 1)
                        seq += 1
                    except Exception as exc:  # pragma: no cover
                        race_errors.append(exc)
                        return

            wt = threading.Thread(target=_writer_loop, daemon=True)
            wt.start()
            try:
                for _ in range(15):
                    ObserverStore(race_dir).is_stop_requested()
            finally:
                stop_flag.set()
                wt.join(timeout=5)
            self.assertEqual(race_errors, [])

            # 4. Bounded observer SQLite storage: caps target_state rows & fails closed on max_db_bytes while preserving unflushed runs!
            bounded = ObserverStore(root / "obs-bounded", max_target_rows=3)
            bounded.commit_progress(
                expected_after_seq=0,
                after_seq=1,
                target_updates=[
                    {
                        "dedup_key": f"K0V4C/Erwin:pr:{100 + i}",
                        "last_revision": 1,
                        "last_head_sha": "a" * 40,
                        "last_read_at": f"2026-12-14T00:0{i}:00+00:00",
                        "canonical_fingerprint": f"fp-{i}",
                    }
                    for i in range(6)
                ],
                observations_to_persist=[{"target_kind": "pr", "number": 105, "summary": "keep-unflushed"}],
            )
            # Pruned to max_target_rows=3 while keeping the unflushed observation intact!
            kept = sum(1 for i in range(6) if bounded.get_target_state(f"K0V4C/Erwin:pr:{100 + i}") is not None)
            self.assertEqual(kept, 3)
            self.assertEqual(len(bounded.get_unflushed_runs()), 1)

            # Exceeding max_db_bytes fails closed with StorageQuotaExceededError AND preserves unflushed observations!
            tiny = ObserverStore(root / "obs-bounded", max_db_bytes=1, max_target_rows=3)
            with self.assertRaises(StorageQuotaExceededError):
                tiny.commit_progress(expected_after_seq=1, after_seq=2)
            self.assertEqual(tiny.get_after_seq(), 1)
            self.assertEqual(len(tiny.get_unflushed_runs()), 1)


if __name__ == "__main__":
    unittest.main()
