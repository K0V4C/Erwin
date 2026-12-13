"""Behavioral & subprocess-CLI tests for factory.operator (offline only)."""

from __future__ import annotations

import datetime as dt
import http.client
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from contextlib import closing
from pathlib import Path
from typing import Any

from factory.operator.config import OperatorConfig, assert_valid_interval, load_operator_config
from factory.operator.coordinator import OperatorCoordinator, check_telemetry_and_budget
from factory.operator.gates import ClaimInfo, DeterministicGateResults
from factory.operator.github_client import (
    CanonicalReadError,
    CheckRecord,
    CommentRecord,
    CommitAuthorRecord,
    IssueRecord,
    PrBundle,
    ReviewRecord,
    ShadowGitHubClient,
    SubprocessGitHubClient,
    WriteBlockedError,
)
from factory.operator.receiver import sign_payload
from factory.operator.state import (
    CapacityRecord,
    IssueDeadlineRecord,
    LocalOperatorJournal,
    SharedPrRecord,
    SlotLease,
    StallInfo,
)

REPO_ROOT = Path(__file__).resolve().parents[2]

VALID_COST_BODY = """## Cost Impact
- **Cost-Spike Risk:** `low`
- **Runtime / Compute:** None
- **Azure / Cloud:** None
- **Third-Party APIs:** None
- **Database / Storage:** Local SQLite only
- **Egress / Bandwidth:** None
- **CI / Runners:** Standard existing workflow
"""


def _ok_usage_summary(today_usd: float = 1.0, daily_cap: float = 25.0, alerts: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    today = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d")
    return {
        "budgets": {"daily_usd": daily_cap, "project_usd": 250.0},
        "by_day": [{"date": today, "estimated_usd": today_usd}],
        "alerts": list(alerts or []),
        "totals": {"estimated_usd": today_usd},
    }


def _passing_council_result() -> dict[str, Any]:
    return {
        "reviewers": {
            "gemini": {"verdict": "PASS", "cost_spike_risk": "low"},
            "argon": {"verdict": "PASS", "cost_spike_risk": "low"},
            "sol": {"verdict": "PASS", "cost_spike_risk": "none"},
            "haiku": {"verdict": "PASS", "cost_spike_risk": "low"},
        },
        "lead": "**Approved after 4-model council verification.**",
    }


class FakeGitHubClient:
    def __init__(
        self,
        *,
        auth_login: str = "K0V4C",
        prs: dict[int, PrBundle] | None = None,
        issues: dict[int, IssueRecord] | None = None,
        commit_prs: dict[str, list[int]] | None = None,
    ) -> None:
        self.auth_login = auth_login
        self.prs: dict[int, PrBundle] = dict(prs or {})
        self.issues: dict[int, IssueRecord] = dict(issues or {})
        self.commit_prs: dict[str, list[int]] = dict(commit_prs or {})
        self.writes: list[tuple[str, Any]] = []
        self.read_pr_calls: list[int] = []
        self.list_open_prs_calls = 0
        self.list_open_issues_calls = 0

    def get_authenticated_login(self) -> str:
        return self.auth_login

    def list_open_prs(self) -> list[int]:
        self.list_open_prs_calls += 1
        return sorted(self.prs.keys())

    def list_prs_for_commit(self, head_sha: str) -> list[int]:
        return list(self.commit_prs.get(head_sha, []))

    def get_pr_bundle(self, pr_number: int) -> PrBundle:
        self.read_pr_calls.append(pr_number)
        return self.prs[pr_number]

    def list_open_issues(self) -> list[IssueRecord]:
        self.list_open_issues_calls += 1
        return [self.issues[k] for k in sorted(self.issues.keys())]

    def get_issue(self, issue_number: int) -> IssueRecord:
        return self.issues[issue_number]

    def post_pr_comment(self, pr_number: int, body: str) -> dict[str, Any]:
        self.writes.append(("post_pr_comment", pr_number, body))
        return {"id": "IC_new"}

    def reply_review_thread(self, pr_number: int, root_comment_database_id: int, body: str) -> dict[str, Any]:
        self.writes.append(("reply_review_thread", pr_number, root_comment_database_id, body))
        return {"id": "PRRC_new"}

    def submit_pr_review(self, pr_number: int, head_sha: str, event: str, body: str) -> dict[str, Any]:
        self.writes.append(("submit_pr_review", pr_number, head_sha, event, body))
        return {"id": "PRR_new"}

    def add_labels(self, number: int, labels: list[str]) -> dict[str, Any]:
        self.writes.append(("add_labels", number, list(labels)))
        return {"labels": labels}

    def remove_label(self, number: int, label: str) -> dict[str, Any]:
        self.writes.append(("remove_label", number, label))
        return {}

    def merge_pr(self, pr_number: int, head_sha: str, method: str = "merge") -> dict[str, Any]:
        self.writes.append(("merge_pr", pr_number, head_sha))
        pr = self.prs[pr_number]
        self.prs[pr_number] = PrBundle(**{**pr.__dict__, "merged": True, "merge_commit_sha": "f" * 40})
        return {"merged": True, "sha": "f" * 40}

    def close_issue(self, issue_number: int) -> dict[str, Any]:
        self.writes.append(("close_issue", issue_number))
        return {"state": "closed"}


class MemorySharedStateStore:
    def __init__(self) -> None:
        self.prs: dict[int, tuple[str, SharedPrRecord]] = {}
        self.deadlines: dict[int, tuple[str, IssueDeadlineRecord]] = {}
        self.capacity_oid: str | None = None
        self.capacity = CapacityRecord()
        self.writes = 0

    def get_pr_record(self, pr_number: int) -> tuple[str | None, SharedPrRecord | None]:
        return self.prs.get(pr_number, (None, None))

    def put_pr_record(self, record: SharedPrRecord, expected_oid: str | None) -> str:
        self.writes += 1
        oid = f"{self.writes:040x}"
        self.prs[record.pr_number] = (oid, record)
        return oid

    def delete_pr_record(self, pr_number: int, expected_oid: str) -> None:
        self.writes += 1
        self.prs.pop(pr_number, None)

    def get_issue_deadline(self, issue_number: int) -> tuple[str | None, IssueDeadlineRecord | None]:
        return self.deadlines.get(issue_number, (None, None))

    def put_issue_deadline(self, record: IssueDeadlineRecord, expected_oid: str | None) -> str:
        self.writes += 1
        oid = f"{self.writes:040x}"
        self.deadlines[record.issue_number] = (oid, record)
        return oid

    def get_capacity_record(self) -> tuple[str | None, CapacityRecord]:
        return (self.capacity_oid, self.capacity)

    def put_capacity_record(self, record: CapacityRecord, expected_oid: str | None) -> str:
        self.writes += 1
        self.capacity_oid = f"{self.writes:040x}"
        self.capacity = record
        return self.capacity_oid


def _create_valid_session_db(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(str(path))) as conn:
        conn.execute(
            "CREATE TABLE sessions (id TEXT PRIMARY KEY, repository TEXT, cwd TEXT, summary TEXT)"
        )
        conn.execute(
            """CREATE TABLE assistant_usage_events (
                id INTEGER PRIMARY KEY, session_id TEXT, turn_index INTEGER, agent_id TEXT,
                model TEXT, reasoning_effort TEXT, input_tokens INTEGER, output_tokens INTEGER,
                cache_read_tokens INTEGER, cache_write_tokens INTEGER, reasoning_tokens INTEGER,
                request_multiplier REAL, duration_ms INTEGER, created_at TEXT
            )"""
        )
        conn.commit()
    return path


def _make_live_config(tmp: Path, operator: str = "K0V4C", *, total_slots: int = 2) -> OperatorConfig:
    peer = "TeodorDjelic" if operator == "K0V4C" else "K0V4C"
    raw = json.loads((REPO_ROOT / "factory" / "config.json").read_text(encoding="utf-8"))
    return OperatorConfig(
        repo="K0V4C/Erwin",
        repo_root=REPO_ROOT,
        enabled=True,
        mode="live",
        operator=operator,
        peer=peer,
        total_worker_slots=total_slots,
        reserved_peer_review_slots=1,
        session_db_path=_create_valid_session_db(tmp / "session-store.db"),
        daily_budget_usd=25.0,
        state_dir=tmp / f"state-{operator}",
        worktree_root=tmp / "worktrees",
        raw_factory_config=raw,
    )


def _git(cwd: Path, *args: str) -> None:
    env = {**os.environ, "GIT_TERMINAL_PROMPT": "0"}
    res = subprocess.run(
        ["git", "-C", str(cwd), *args],
        text=True,
        encoding="utf-8",
        capture_output=True,
        env=env,
        check=False,
    )
    if res.returncode != 0:
        raise AssertionError(f"git {' '.join(args)} failed: {res.stderr}")


def _write_fake_gh(tmp_path: Path, state_file: Path, log_file: Path) -> Path:
    py_driver = tmp_path / "fake_gh.py"
    py_driver.write_text(
        """import json, sys
from pathlib import Path

state_path = Path(sys.argv[1])
log_path = Path(sys.argv[2])
args = sys.argv[3:]
state = json.loads(state_path.read_text(encoding="utf-8"))
with log_path.open("a", encoding="utf-8") as fh:
    fh.write(json.dumps(args) + "\\n")

def out(obj):
    print(json.dumps(obj))
    sys.exit(0)

if args == ["api", "user"]:
    out({"login": state["auth_login"]})

if args[:3] == ["api", "--paginate", "--slurp"]:
    ep = args[3]
    if "/commits/" in ep and "/pulls" in ep:
        sha = ep.split("/commits/", 1)[1].split("/pulls", 1)[0]
        out([state.get("commit_pulls", {}).get(sha, [])])
    if ep.endswith("/pulls?state=open&per_page=100"):
        out([[{"number": int(k)} for k in state.get("prs", {}).keys()]])
    if ep.endswith("/issues?state=open&per_page=100"):
        out([list(state.get("issues", {}).values())])

if args[0] == "api" and "/protection/required_status_checks" in args[1]:
    req = state.get("required_checks")
    if req is None:
        sys.stderr.write("HTTP 404: Branch not protected\\n")
        sys.exit(1)
    out({"contexts": req})

if args[0] == "api" and "/issues/" in args[1] and "-X" not in args:
    num = args[1].rsplit("/", 1)[-1]
    out(state["issues"][num])

if args[0] == "api" and "-X" in args:
    state.setdefault("writes", []).append(args)
    ep = args[1]
    body = next((a.split("=", 1)[1] for a in args if a.startswith("body=")), "")
    if "/issues/" in ep and ep.endswith("/comments"):
        pr_num = ep.split("/issues/", 1)[1].split("/comments", 1)[0]
        state["prs"][pr_num]["comments"].append({
            "id": f"IC_posted_{len(state['writes'])}",
            "databaseId": 9000 + len(state["writes"]),
            "body": body,
            "createdAt": "2026-12-13T10:15:00Z",
            "author": {"login": state["auth_login"]},
        })
    elif "/pulls/" in ep and ep.endswith("/reviews"):
        pr_num = ep.split("/pulls/", 1)[1].split("/reviews", 1)[0]
        event = next((a.split("=", 1)[1] for a in args if a.startswith("event=")), "COMMENT")
        cid = next((a.split("=", 1)[1] for a in args if a.startswith("commit_id=")), "")
        state["prs"][pr_num]["reviews"].append({
            "id": f"PRR_posted_{len(state['writes'])}",
            "state": "APPROVED" if event == "APPROVE" else event,
            "body": body,
            "submittedAt": "2026-12-13T10:20:00Z",
            "commit": {"oid": cid},
            "author": {"login": state["auth_login"]},
        })
    state_path.write_text(json.dumps(state), encoding="utf-8")
    out({"ok": True})

if args[:2] == ["api", "graphql"]:
    q = next((a.split("=", 1)[1] for a in args if a.startswith("query=")), "")
    n = next((a.split("=", 1)[1] for a in args if a.startswith("n=")), None)
    tid = next((a.split("=", 1)[1] for a in args if a.startswith("tid=")), None)
    if "PullRequestReviewThread" in q and tid:
        nodes = state.get("thread_comments", {}).get(tid, [])
        out({"data": {"node": {"comments": {"pageInfo": {"hasNextPage": False, "endCursor": None}, "nodes": nodes}}}})
    pr = state["prs"][str(n)] if n is not None else None
    if "mergeStateStatus" in q:
        meta_calls = state.get("meta_calls", 0) + 1
        state["meta_calls"] = meta_calls
        state_path.write_text(json.dumps(state), encoding="utf-8")
        head_oid = pr["drift_head_sha"] if (meta_calls > 1 and pr.get("drift_head_sha")) else pr["head_sha"]
        out({"data": {"repository": {"pullRequest": {
            "number": int(n), "title": pr["title"], "body": pr["body"], "state": "OPEN",
            "isDraft": False, "isCrossRepository": False, "baseRefName": "main",
            "baseRefOid": pr["base_sha"], "headRefName": "factory/issue-104",
            "headRefOid": head_oid, "mergeable": "MERGEABLE", "mergeStateStatus": "CLEAN",
            "reviewDecision": pr.get("review_decision", "APPROVED"),
            "createdAt": "2026-12-13T10:00:00Z", "merged": pr.get("merged", False),
            "mergeCommit": {"oid": pr.get("merge_commit_sha")} if pr.get("merge_commit_sha") else None,
            "author": {"login": pr["author"]}, "headRepositoryOwner": {"login": "K0V4C"},
            "labels": {"nodes": [{"name": l} for l in pr.get("labels", [])]},
        }}}})
    if "comments(" in q and "reviewThreads" not in q:
        out({"data": {"repository": {"pullRequest": {"comments": {
            "pageInfo": {"hasNextPage": False, "endCursor": None}, "nodes": pr.get("comments", [])
        }}}}})
    if "reviews(" in q:
        out({"data": {"repository": {"pullRequest": {"reviews": {
            "pageInfo": {"hasNextPage": False, "endCursor": None}, "nodes": pr.get("reviews", [])
        }}}}})
    if "reviewThreads(" in q:
        out({"data": {"repository": {"pullRequest": {"reviewThreads": {
            "pageInfo": {"hasNextPage": False, "endCursor": None}, "nodes": pr.get("review_threads", [])
        }}}}})
    if "commits(" in q:
        out({"data": {"repository": {"pullRequest": {"commits": {
            "pageInfo": {"hasNextPage": False, "endCursor": None}, "nodes": pr.get("commits", [])
        }}}}})
    if "closingIssuesReferences(" in q:
        out({"data": {"repository": {"pullRequest": {"closingIssuesReferences": {
            "pageInfo": {"hasNextPage": False, "endCursor": None}, "nodes": pr.get("closing_issues", [])
        }}}}})
    if "files(" in q:
        out({"data": {"repository": {"pullRequest": {"files": {
            "pageInfo": {"hasNextPage": False, "endCursor": None},
            "nodes": [{"path": p} for p in pr.get("changed_files", [])],
        }}}}})
    if "statusCheckRollup" in q:
        oid = next((a.split("=", 1)[1] for a in args if a.startswith("oid=")), "")
        checks = state.get("checks_by_oid", {}).get(oid, [])
        out({"data": {"repository": {"object": {"oid": oid, "statusCheckRollup": {"contexts": {
            "pageInfo": {"hasNextPage": False, "endCursor": None}, "nodes": checks
        }}}}}})

sys.stderr.write(f"Unhandled fake_gh args: {args}\\n")
sys.exit(1)
""",
        encoding="utf-8",
    )
    wrapper = tmp_path / ("fake_gh.cmd" if os.name == "nt" else "fake_gh.sh")
    if os.name == "nt":
        wrapper.write_text(f'@echo off\n"{sys.executable}" "{py_driver}" "{state_file}" "{log_file}" %*\n', encoding="utf-8")
    else:
        wrapper.write_text(f'#!/usr/bin/env bash\n"{sys.executable}" "{py_driver}" "{state_file}" "{log_file}" "$@"\n', encoding="utf-8")
        os.chmod(wrapper, 0o755)
    return wrapper


class TestOperatorCoordinatorAndCLI(unittest.TestCase):
    def test_disabled_by_default_cli_accepts_subcommand_flags_and_is_confirmed_noop(self) -> None:
        # Exact signed-off command order: tick --operator TeodorDjelic --once (MUST exit 0, not 2!)
        for cmd in (
            [sys.executable, "-m", "factory.operator", "tick", "--operator", "TeodorDjelic", "--once", "--repo", str(REPO_ROOT)],
            [sys.executable, "-m", "factory.operator", "--repo", str(REPO_ROOT), "--operator", "TeodorDjelic", "tick", "--once"],
        ):
            proc = subprocess.run(
                cmd,
                cwd=str(REPO_ROOT),
                text=True,
                encoding="utf-8",
                capture_output=True,
                timeout=30,
                check=False,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertEqual(
                json.loads(proc.stdout),
                {"mode": "disabled", "enabled": False, "writes": 0, "dispatches": 0, "actions": []},
            )

        with self.assertRaises(ValueError):
            assert_valid_interval(299)

    def test_shadow_mode_both_maintainers_zero_writes_and_identity_mismatch_fail_closed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            pr_expired = PrBundle(
                number=201,
                title="Expired PR",
                body=VALID_COST_BODY,
                author="K0V4C",
                state="OPEN",
                is_draft=False,
                is_cross_repository=False,
                head_repository_owner="K0V4C",
                base_ref="main",
                base_sha="a" * 40,
                head_ref="factory/issue-201",
                head_sha="b" * 40,
                mergeable="MERGEABLE",
                merge_state_status="CLEAN",
                created_at="2026-12-13T08:00:00Z",
                checks=(CheckRecord("ci", "check_run", "COMPLETED", "SUCCESS", "b" * 40, "2026-12-13T08:05:00Z"),),
                commits=(CommitAuthorRecord("b" * 40, "K0V4C", "web-flow"),),
            )
            shared = MemorySharedStateStore()
            shared.put_pr_record(
                SharedPrRecord(
                    pr_number=201,
                    writer_owner="K0V4C",
                    size_class="small",
                    admitted_at="2026-12-13T08:00:00+00:00",
                    deadline_at="2026-12-13T09:00:00+00:00",
                ),
                None,
            )
            shared.writes = 0
            now = dt.datetime(2026, 12, 13, 10, 0, tzinfo=dt.timezone.utc)

            for op in ("K0V4C", "TeodorDjelic"):
                gh = FakeGitHubClient(auth_login=op, prs={201: pr_expired})
                cfg = load_operator_config(
                    REPO_ROOT,
                    operator_login=op,
                    mode_override="shadow",
                    allow_shadow=True,
                    state_dir_override=tmp_path / f"shadow-{op}",
                )
                coord = OperatorCoordinator(
                    cfg,
                    github_client=gh,
                    shared_state=shared,
                    claims_provider=lambda: {},
                    clock=lambda: now,
                )
                res = coord.tick(once=True)
                self.assertEqual(res["mode"], "shadow")
                self.assertEqual(res["writes"], 0)
                self.assertEqual(res["git_pushes"], 0)
                self.assertEqual(res["dispatches"], 0)
                assert isinstance(coord.github, ShadowGitHubClient)
                with self.assertRaises(WriteBlockedError):
                    coord.github.post_pr_comment(201, "must fail")

            # Identity mismatch: gh api user returns TeodorDjelic while configured as K0V4C -> fail closed!
            gh_mismatch = FakeGitHubClient(auth_login="TeodorDjelic", prs={201: pr_expired})
            cfg_k = load_operator_config(
                REPO_ROOT,
                operator_login="K0V4C",
                mode_override="shadow",
                allow_shadow=True,
                state_dir_override=tmp_path / "shadow-mismatch",
            )
            coord_bad = OperatorCoordinator(cfg_k, github_client=gh_mismatch, claims_provider=lambda: {})
            with self.assertRaises(CanonicalReadError):
                coord_bad.tick(once=True)

    def test_reserved_peer_review_slot_non_starvation_and_parked_pr_never_redispatched(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            cfg = _make_live_config(tmp_path, operator="K0V4C", total_slots=2)
            shared = MemorySharedStateStore()

            builder_entered = threading.Event()
            release_builder = threading.Event()
            builder_lease = SlotLease("b-1", "K0V4C", "new_issue", "issue:500", "2026-12-13T10:00:00+00:00")
            shared.put_capacity_record(CapacityRecord(leases=(builder_lease,)), None)

            def _builder_worker() -> None:
                builder_entered.set()
                release_builder.wait(timeout=5.0)

            t = threading.Thread(target=_builder_worker, daemon=True)
            t.start()
            self.assertTrue(builder_entered.wait(timeout=5.0))
            try:
                pr_older = PrBundle(
                    number=301,
                    title="Older green PR",
                    body=VALID_COST_BODY,
                    author="TeodorDjelic",
                    state="OPEN",
                    is_draft=False,
                    is_cross_repository=False,
                    head_repository_owner="K0V4C",
                    base_ref="main",
                    base_sha="a" * 40,
                    head_ref="factory/issue-301",
                    head_sha="1" * 40,
                    mergeable="MERGEABLE",
                    merge_state_status="CLEAN",
                    created_at="2026-12-13T09:00:00Z",
                    checks=(CheckRecord("ci", "check_run", "COMPLETED", "SUCCESS", "1" * 40, "2026-12-13T09:05:00Z"),),
                    commits=(CommitAuthorRecord("1" * 40, "TeodorDjelic", "web-flow"),),
                )
                pr_parked = PrBundle(
                    **{**pr_older.__dict__, "number": 302, "head_sha": "2" * 40, "labels": ("status:blocked",)}
                )
                gh = FakeGitHubClient(auth_login="K0V4C", prs={301: pr_older, 302: pr_parked})
                reviewed_prs: list[int] = []

                class _Council:
                    def run_council(self, pr: PrBundle, worktree_path: Path, plan: Any) -> dict[str, Any]:
                        reviewed_prs.append(pr.number)
                        return _passing_council_result()

                coord = OperatorCoordinator(
                    cfg,
                    github_client=gh,
                    shared_state=shared,
                    claims_provider=lambda: {},
                    gate_results_provider=lambda _pr: DeterministicGateResults(True, True, True, True),
                    council_runner=_Council(),
                    usage_summary_fn=_ok_usage_summary,
                )
                res = coord.tick(once=True)
                self.assertEqual(reviewed_prs, [301])
                self.assertEqual(res["dispatches"], 1)
                self.assertEqual(res["writes"], 1)  # Formal APPROVE submitted

                # Parked PR #302 MUST NOT be dispatched on next sweep!
                res2 = coord.tick(once=True)
                self.assertEqual(reviewed_prs, [301])
                self.assertEqual(res2["dispatches"], 0)
            finally:
                release_builder.set()
                t.join(timeout=5.0)

    def test_live_admission_hold_on_unguarded_dispatcher_and_merge_requires_linked_issue_closed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            cfg = _make_live_config(tmp_path, operator="TeodorDjelic", total_slots=3)

            owner_issue = IssueRecord(110, "Owner unlabeled issue", "TeodorDjelic", "OPEN", (), "2026-12-13T10:00:00Z")
            pr_ready = PrBundle(
                number=110,
                title="Ready PR",
                body=VALID_COST_BODY,
                author="TeodorDjelic",
                state="OPEN",
                is_draft=False,
                is_cross_repository=False,
                head_repository_owner="K0V4C",
                base_ref="main",
                base_sha="a" * 40,
                head_ref="factory/issue-110",
                head_sha="b" * 40,
                mergeable="MERGEABLE",
                merge_state_status="CLEAN",
                review_decision="APPROVED",
                created_at="2026-12-13T10:00:00Z",
                checks=(CheckRecord("ci", "check_run", "COMPLETED", "SUCCESS", "b" * 40, "2026-12-13T10:05:00Z"),),
                reviews=(ReviewRecord("PRR_1", "K0V4C", "APPROVED", "LGTM", "b" * 40, "2026-12-13T10:06:00Z"),),
                commits=(CommitAuthorRecord("b" * 40, "TeodorDjelic", "web-flow"),),
                linked_issue_numbers=(110,),
                linked_issue_authors={110: "TeodorDjelic"},
            )
            gh = FakeGitHubClient(auth_login="TeodorDjelic", prs={110: pr_ready}, issues={110: owner_issue})
            shared = MemorySharedStateStore()
            from factory.operator.state import CouncilEvidence
            shared.put_pr_record(
                SharedPrRecord(
                    110,
                    "TeodorDjelic",
                    "small",
                    "2026-12-13T10:00:00+00:00",
                    "2026-12-13T11:00:00+00:00",
                    council_evidence=CouncilEvidence("main", "a" * 40, "b" * 40, "K0V4C", "PASS"),
                ),
                None,
            )

            class _UnguardedDispatcher:
                supports_pre_claim_author_verification = False
                called = False

                def admit_issue(self, issue_number: int) -> dict[str, Any]:
                    self.called = True
                    return {"status": "admitted"}

            unguarded = _UnguardedDispatcher()
            coord = OperatorCoordinator(
                cfg,
                github_client=gh,
                shared_state=shared,
                claims_provider=lambda: {110: ClaimInfo(110, "c" * 40, "TeodorDjelic", True)},
                gate_results_provider=lambda _pr: DeterministicGateResults(True, True, True, True),
                issue_dispatcher=unguarded,
                usage_summary_fn=_ok_usage_summary,
            )
            res = coord.tick(once=True)
            # Linked issue #110 remained OPEN after merge API returned merged=True -> MUST HOLD and retain shared state!
            self.assertTrue(
                any(a.get("action") == "hold" and a.get("hold_reason") == "merge_disposition_unconfirmed_hold" for a in res["actions"])
            )
            self.assertIsNotNone(shared.get_pr_record(110)[1])
            # Unguarded dispatcher MUST NOT be called (explicit HOLD)
            self.assertFalse(unguarded.called)

    def test_real_usage_schema_budget_guard_and_stop_sentinel(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            cfg = _make_live_config(tmp_path, operator="K0V4C")
            journal = LocalOperatorJournal(cfg.state_dir)
            now = dt.datetime(2026, 12, 13, 12, 0, tzinfo=dt.timezone.utc)

            # Missing required schema keys fails closed
            bad_schema = check_telemetry_and_budget(cfg, journal, now=now, usage_summary_fn=lambda: {"daily_usd": 1.0})
            self.assertFalse(bad_schema.ok)
            self.assertTrue(bad_schema.alert_emitted)

            # Second failure same UTC day does NOT re-emit alert
            exceeded = check_telemetry_and_budget(
                cfg,
                journal,
                now=now,
                usage_summary_fn=lambda: _ok_usage_summary(
                    today_usd=30.0,
                    daily_cap=25.0,
                    alerts=[{"level": "EXCEEDED", "scope": "daily", "current_usd": 30.0, "limit_usd": 25.0}],
                ),
            )
            self.assertFalse(exceeded.ok)
            self.assertFalse(exceeded.alert_emitted)

            # Valid schema under cap passes
            ok = check_telemetry_and_budget(cfg, journal, now=now, usage_summary_fn=lambda: _ok_usage_summary(today_usd=2.0))
            self.assertTrue(ok.ok)

    def test_end_to_end_cli_receiver_targeted_wake_handoff_and_hostile_metadata(self) -> None:
        """Full offline subprocess-CLI proof: bounded loopback receiver -> targeted wake -> lease/complete handoff -> formal review."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            bare = root / "origin.git"
            bare.mkdir()
            _git(bare, "init", "--bare")
            clone = root / "repo"
            _git(root, "clone", str(bare), str(clone))
            _git(clone, "config", "user.name", "TeodorDjelic")
            _git(clone, "config", "user.email", "teodor@localhost")
            (clone / "factory").mkdir(parents=True, exist_ok=True)
            shutil.copy2(REPO_ROOT / "factory" / "config.json", clone / "factory" / "config.json")
            # Enable live mode ONLY in isolated temporary clone's gitignored config.local.json
            (clone / "factory" / "config.local.json").write_text(
                json.dumps({"operator": {"enabled": True, "mode": "live"}}),
                encoding="utf-8",
            )
            # Copy factory/bin/usage and factory_lib.py so real usage CLI works inside temp clone
            (clone / "factory" / "bin").mkdir(parents=True, exist_ok=True)
            shutil.copy2(REPO_ROOT / "factory" / "bin" / "usage", clone / "factory" / "bin" / "usage")
            shutil.copy2(REPO_ROOT / "factory" / "bin" / "factory_lib.py", clone / "factory" / "bin" / "factory_lib.py")
            _git(clone, "add", "factory/config.json")
            _git(clone, "commit", "-m", "init")
            _git(clone, "push", "origin", "HEAD:refs/heads/main")

            session_db = _create_valid_session_db(root / "session-store.db")
            state_file = root / "gh_state.json"
            log_file = root / "gh_calls.log"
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
                "commit_pulls": {head_sha: [{"number": 104, "state": "open"}]},
                "prs": {
                    "104": {
                        "title": "Sanitize export paths",
                        "body": VALID_COST_BODY,
                        "author": "TeodorDjelic",
                        "base_sha": base_sha,
                        "head_sha": head_sha,
                        "review_decision": "REVIEW_REQUIRED",
                        "comments": [
                            {
                                "id": "IC_kwDON9x4201",
                                "databaseId": 1001,
                                "body": "Required question: does this reject Windows `..` path traversal?",
                                "createdAt": "2026-12-13T10:01:00Z",
                                "author": {"login": "K0V4C"},
                            }
                        ],
                        "reviews": [],
                        "review_threads": [],
                        "commits": [
                            {
                                "commit": {
                                    "oid": head_sha,
                                    "message": "feat: sanitize",
                                    "author": {"user": {"login": "TeodorDjelic"}},
                                    "committer": {"user": {"login": "web-flow"}},
                                }
                            }
                        ],
                        "closing_issues": [{"number": 104, "author": {"login": "TeodorDjelic"}}],
                    }
                },
                "issues": {},
            }
            state_file.write_text(json.dumps(gh_state), encoding="utf-8")
            fake_gh = _write_fake_gh(root, state_file, log_file)

            # 1. Start bounded loopback receiver CLI subprocess
            secret = b"cli-webhook-secret"
            secret_file = root / "secret.txt"
            secret_file.write_bytes(secret)
            tokens = {"K0V4C": "tok-k", "TeodorDjelic": "tok-t"}
            tokens_file = root / "tokens.json"
            tokens_file.write_text(json.dumps(tokens), encoding="utf-8")
            ready_file = root / "ready.json"

            # Create pinned trusted gate evidence JSON (pure read-only verification, never executes branch code)
            gate_dir = root / "gate-evidence"
            gate_dir.mkdir(parents=True, exist_ok=True)
            (gate_dir / f"pr-104-{head_sha}.json").write_text(
                json.dumps(
                    {
                        "repo": "K0V4C/Erwin",
                        "pr_number": 104,
                        "base_ref": "main",
                        "base_sha": base_sha,
                        "head_sha": head_sha,
                        "risk_classify": {"passed": True, "auto_merge_eligible": True},
                        "checks": {"passed": True},
                        "verify_test_diff": {"passed": True},
                    }
                ),
                encoding="utf-8",
            )

            # Private per-maintainer bearer token file (never passed via argv)
            tok_t_file = root / "tok-t.txt"
            tok_t_file.write_text(tokens["TeodorDjelic"], encoding="utf-8")

            env = {**os.environ, "PYTHONPATH": str(REPO_ROOT)}
            srv_proc = subprocess.Popen(
                [
                    sys.executable,
                    "-m",
                    "factory.operator",
                    "serve-receiver",
                    "--repo",
                    str(clone),
                    "--mode",
                    "live",
                    "--operator",
                    "TeodorDjelic",
                    "--state-dir",
                    str(root / "srv-state"),
                    "--max-requests",
                    "4",
                    "--duration-seconds",
                    "25",
                    "--secret-file",
                    str(secret_file),
                    "--tokens-file",
                    str(tokens_file),
                    "--ready-file",
                    str(ready_file),
                ],
                cwd=str(REPO_ROOT),
                env=env,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
            )
            try:
                deadline = time.monotonic() + 10.0
                while not ready_file.is_file() and time.monotonic() < deadline:
                    time.sleep(0.05)
                self.assertTrue(ready_file.is_file(), "receiver failed to write ready_file")
                bound = json.loads(ready_file.read_text(encoding="utf-8"))
                port = bound["port"]

                # 2. Start TeodorDjelic's CLI `tick --wait-seconds 8` BEFORE webhook arrives (proves bounded event wait!)
                tick_t_proc = subprocess.Popen(
                    [
                        sys.executable,
                        "-m",
                        "factory.operator",
                        "tick",
                        "--repo",
                        str(clone),
                        "--operator",
                        "TeodorDjelic",
                        "--mode",
                        "live",
                        "--state-dir",
                        str(root / "state-t"),
                        "--gh-bin",
                        str(fake_gh),
                        "--session-db",
                        str(session_db),
                        "--gate-evidence-dir",
                        str(gate_dir),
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
                time.sleep(0.25)

                # Send signed webhook for PR #104 comment while TeodorDjelic's CLI is already waiting!
                wh_body = json.dumps(
                    {
                        "action": "created",
                        "repository": {"full_name": "K0V4C/Erwin"},
                        "sender": {"login": "K0V4C"},
                        "issue": {"number": 104, "pull_request": {"url": "https://api.github.com/repos/K0V4C/Erwin/pulls/104"}},
                        "comment": {"id": 1001, "node_id": "IC_kwDON9x4201", "body": "ignored"},
                    }
                ).encode("utf-8")
                conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
                conn.request(
                    "POST",
                    "/webhook",
                    body=wh_body,
                    headers={
                        "Content-Length": str(len(wh_body)),
                        "X-Hub-Signature-256": sign_payload(secret, wh_body),
                        "X-GitHub-Delivery": "del-cli-1",
                        "X-GitHub-Event": "issue_comment",
                    },
                )
                self.assertEqual(conn.getresponse().status, 200)
                conn.close()

                t_out, t_err = tick_t_proc.communicate(timeout=20)
                self.assertEqual(tick_t_proc.returncode, 0, t_err + t_out)
                tick_t_data = json.loads(t_out)
                self.assertEqual(tick_t_data["wake_ack"]["status"], "acked")
                leased = [a for a in tick_t_data["actions"] if a.get("action") == "handoff_leased"]
                self.assertEqual(len(leased), 1)
                handoff_id = leased[0]["handoff_id"]

                # Confirm targeted wake did NOT scan open PRs or open issues!
                logged_calls = log_file.read_text(encoding="utf-8")
                self.assertNotIn("/pulls?state=open", logged_calls)
                self.assertNotIn("/issues?state=open", logged_calls)

                # 3. Complete TeodorDjelic's `own_pr_fix` handoff (pass spoofed caller target ID to prove canonical-only enforcement!)
                reply_payload = {
                    "lead": "**Yes — Windows `..` path traversal is rejected before export writes.** `FilenameSanitizerTest` covers both POSIX `/` and Windows `\\` traversal inputs on `a7c4e91`, so no code change is needed.",
                    "next_actor": "@K0V4C's operator",
                    "next_action": "will re-check this answer against the existing green council on `a7c4e91` and either approve this commit or post any remaining defect.",
                    "reply_target_ids": ["IC_kwDOSpoofedCallerTarget"],
                }
                comp_t = subprocess.run(
                    [
                        sys.executable,
                        "-m",
                        "factory.operator",
                        "complete-handoff",
                        "--repo",
                        str(clone),
                        "--operator",
                        "TeodorDjelic",
                        "--mode",
                        "live",
                        "--state-dir",
                        str(root / "state-t"),
                        "--gh-bin",
                        str(fake_gh),
                        "--session-db",
                        str(session_db),
                        "--gate-evidence-dir",
                        str(gate_dir),
                        "--handoff-id",
                        handoff_id,
                        "--result-json",
                        json.dumps(reply_payload),
                    ],
                    cwd=str(REPO_ROOT),
                    env=env,
                    text=True,
                    encoding="utf-8",
                    capture_output=True,
                    timeout=30,
                    check=False,
                )
                self.assertEqual(comp_t.returncode, 0, comp_t.stderr + comp_t.stdout)
                comp_t_data = json.loads(comp_t.stdout)
                self.assertEqual(comp_t_data["status"], "completed")
                # Must use canonical leased target IC_kwDON9x4201, NEVER caller-spoofed target!
                self.assertIn("<!-- erwin: Re: IC_kwDON9x4201 -->", comp_t_data["body"])
                self.assertNotIn("IC_kwDOSpoofedCallerTarget", comp_t_data["body"])
                self.assertIn("*Posted by an AI agent on behalf of @TeodorDjelic.*", comp_t_data["body"])

                # Double completion of the same handoff_id MUST be fenced with writes == 0!
                comp_t_dup = subprocess.run(
                    [
                        sys.executable,
                        "-m",
                        "factory.operator",
                        "complete-handoff",
                        "--repo",
                        str(clone),
                        "--operator",
                        "TeodorDjelic",
                        "--mode",
                        "live",
                        "--state-dir",
                        str(root / "state-t"),
                        "--gh-bin",
                        str(fake_gh),
                        "--session-db",
                        str(session_db),
                        "--gate-evidence-dir",
                        str(gate_dir),
                        "--handoff-id",
                        handoff_id,
                        "--result-json",
                        json.dumps(reply_payload),
                    ],
                    cwd=str(REPO_ROOT),
                    env=env,
                    text=True,
                    encoding="utf-8",
                    capture_output=True,
                    timeout=30,
                    check=False,
                )
                self.assertEqual(comp_t_dup.returncode, 0)
                self.assertEqual(json.loads(comp_t_dup.stdout)["status"], "already_finalized")
                self.assertEqual(json.loads(comp_t_dup.stdout)["writes"], 0)

                # 4. Switch gh auth to K0V4C -> targeted commit wake -> leases `peer_review` -> completes with formal APPROVE
                cur_state = json.loads(state_file.read_text(encoding="utf-8"))
                cur_state["auth_login"] = "K0V4C"
                state_file.write_text(json.dumps(cur_state), encoding="utf-8")

                commit_wake = {"target_kind": "commit", "head_sha": head_sha}
                tick_k = subprocess.run(
                    [
                        sys.executable,
                        "-m",
                        "factory.operator",
                        "tick",
                        "--repo",
                        str(clone),
                        "--operator",
                        "K0V4C",
                        "--mode",
                        "live",
                        "--state-dir",
                        str(root / "state-k"),
                        "--gh-bin",
                        str(fake_gh),
                        "--session-db",
                        str(session_db),
                        "--gate-evidence-dir",
                        str(gate_dir),
                        "--wake-json",
                        json.dumps(commit_wake),
                    ],
                    cwd=str(REPO_ROOT),
                    env=env,
                    text=True,
                    encoding="utf-8",
                    capture_output=True,
                    timeout=30,
                    check=False,
                )
                self.assertEqual(tick_k.returncode, 0, tick_k.stderr + tick_k.stdout)
                tick_k_data = json.loads(tick_k.stdout)
                peer_leased = [a for a in tick_k_data["actions"] if a.get("action") == "handoff_leased" and a.get("work_class") == "peer_review"]
                self.assertEqual(len(peer_leased), 1)

                comp_k = subprocess.run(
                    [
                        sys.executable,
                        "-m",
                        "factory.operator",
                        "complete-handoff",
                        "--repo",
                        str(clone),
                        "--operator",
                        "K0V4C",
                        "--mode",
                        "live",
                        "--state-dir",
                        str(root / "state-k"),
                        "--gh-bin",
                        str(fake_gh),
                        "--session-db",
                        str(session_db),
                        "--gate-evidence-dir",
                        str(gate_dir),
                        "--handoff-id",
                        peer_leased[0]["handoff_id"],
                        "--result-json",
                        json.dumps(_passing_council_result()),
                    ],
                    cwd=str(REPO_ROOT),
                    env=env,
                    text=True,
                    encoding="utf-8",
                    capture_output=True,
                    timeout=30,
                    check=False,
                )
                self.assertEqual(comp_k.returncode, 0, comp_k.stderr + comp_k.stdout)
                comp_k_data = json.loads(comp_k.stdout)
                self.assertEqual(comp_k_data["status"], "completed")
                self.assertEqual(comp_k_data["outcome"]["event"], "APPROVE")

                # 5. Hostile/missing metadata: mid-read SHA drift fails closed with exit 1 and 0 writes
                cur_state = json.loads(state_file.read_text(encoding="utf-8"))
                cur_state["prs"]["104"]["drift_head_sha"] = "e" * 40
                cur_state["meta_calls"] = 0
                state_file.write_text(json.dumps(cur_state), encoding="utf-8")

                drift_tick = subprocess.run(
                    [
                        sys.executable,
                        "-m",
                        "factory.operator",
                        "tick",
                        "--repo",
                        str(clone),
                        "--operator",
                        "K0V4C",
                        "--mode",
                        "live",
                        "--state-dir",
                        str(root / "state-k"),
                        "--gh-bin",
                        str(fake_gh),
                        "--session-db",
                        str(session_db),
                        "--wake-json",
                        json.dumps({"target_kind": "pr", "target_number": 104}),
                    ],
                    cwd=str(REPO_ROOT),
                    env=env,
                    text=True,
                    encoding="utf-8",
                    capture_output=True,
                    timeout=30,
                    check=False,
                )
                self.assertEqual(drift_tick.returncode, 1)
                self.assertEqual(json.loads(drift_tick.stdout)["writes"], 0)
            finally:
                srv_proc.terminate()
                try:
                    srv_proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    srv_proc.kill()
                    srv_proc.wait(timeout=5)
                if srv_proc.stdout:
                    srv_proc.stdout.close()
                if srv_proc.stderr:
                    srv_proc.stderr.close()

    def test_crash_after_post_reply_reconciliation_and_strict_boolean_opt_in(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            # 1. Strict boolean opt-in: string "false" MUST raise ValueError, and enabled=True without --mode stays disabled!
            fake_repo = root / "cfg-repo"
            (fake_repo / "factory").mkdir(parents=True, exist_ok=True)
            shutil.copy2(REPO_ROOT / "factory" / "config.json", fake_repo / "factory" / "config.json")
            (fake_repo / "factory" / "config.local.json").write_text(
                json.dumps({"operator": {"enabled": "false", "mode": "live"}}),
                encoding="utf-8",
            )
            with self.assertRaises(ValueError):
                load_operator_config(fake_repo, operator_login="K0V4C", mode_override="live")

            (fake_repo / "factory" / "config.local.json").write_text(
                json.dumps({"operator": {"enabled": True, "mode": "live"}}),
                encoding="utf-8",
            )
            default_cfg = load_operator_config(fake_repo, operator_login="K0V4C", mode_override=None)
            self.assertEqual(default_cfg.mode, "disabled")

            # 2. Crash-after-POST reconciliation: reply already exists in canonical GitHub -> complete_handoff writes 0!
            cfg = _make_live_config(root, operator="TeodorDjelic", total_slots=3)
            pr_before = PrBundle(
                number=505,
                title="Crash recovery PR",
                body=VALID_COST_BODY,
                author="TeodorDjelic",
                state="OPEN",
                is_draft=False,
                is_cross_repository=False,
                head_repository_owner="K0V4C",
                base_ref="main",
                base_sha="a" * 40,
                head_ref="factory/issue-505",
                head_sha="b" * 40,
                mergeable="MERGEABLE",
                merge_state_status="CLEAN",
                created_at="2026-12-13T10:00:00Z",
                comments=(
                    CommentRecord("IC_kwDOQ505", 1, "K0V4C", "Required question: safe?", "2026-12-13T10:01:00Z"),
                ),
                checks=(CheckRecord("ci", "check_run", "COMPLETED", "SUCCESS", "b" * 40, "2026-12-13T10:02:00Z"),),
                commits=(CommitAuthorRecord("b" * 40, "TeodorDjelic", "web-flow"),),
            )
            gh = FakeGitHubClient(auth_login="TeodorDjelic", prs={505: pr_before})
            shared = MemorySharedStateStore()
            coord = OperatorCoordinator(
                cfg,
                github_client=gh,
                shared_state=shared,
                claims_provider=lambda: {},
                usage_summary_fn=_ok_usage_summary,
            )
            tick_res = coord.tick(once=True)
            leased = [a for a in tick_res["actions"] if a.get("action") == "handoff_leased"][0]

            # Simulate crash right after POST succeeded on GitHub (canonical PR now contains the reply!)
            gh.prs[505] = PrBundle(
                **{
                    **pr_before.__dict__,
                    "comments": (
                        *pr_before.comments,
                        CommentRecord(
                            "IC_kwDOAns505",
                            2,
                            "TeodorDjelic",
                            "**Yes.**\n\n<!-- erwin: Re: IC_kwDOQ505 -->",
                            "2026-12-13T10:03:00Z",
                        ),
                    ),
                }
            )
            rec_out = coord.complete_handoff(leased["handoff_id"], {"lead": "**Yes.**"})
            self.assertEqual(rec_out["status"], "reconciled_already_answered")
            self.assertEqual(rec_out["writes"], 0)
            self.assertEqual(gh.writes, [])


if __name__ == "__main__":
    unittest.main()
