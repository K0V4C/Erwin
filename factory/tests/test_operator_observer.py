"""Offline behavioral & full-CLI lifecycle tests for factory.operator.observer (Slice 1 read-only)."""

from __future__ import annotations

import datetime as dt
import http.client
import json
import os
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
from factory.operator.github_client import (
    CanonicalReadError,
    CheckRecord,
    CommentRecord,
    CommitAuthorRecord,
    IssueRecord,
    PrBundle,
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
    WebhookReceiverStore,
    sign_payload,
    validate_private_dir,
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

if args[0] == "api" and "/protection/required_status_checks" in args[1]:
    req = state.get("required_checks")
    if req is None:
        sys.stderr.write("HTTP 404: Branch not protected\\n")
        sys.exit(1)
    out({"contexts": req})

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

    if "mergeStateStatus" in q:
        if pr.get("return_null_pr"):
            out({"data": {"repository": {"pullRequest": None}}})
        calls = state.get("meta_calls", 0) + 1
        state["meta_calls"] = calls
        state_path.write_text(json.dumps(state), encoding="utf-8")
        base_ref = pr.get("drift_base_ref", "main") if calls > 1 else "main"
        head_owner = pr.get("head_owner", "K0V4C")
        all_labels = pr.get("labels", [])
        first_chunk = all_labels[:50]
        lbl_has_next = len(all_labels) > 50
        out({"data": {"repository": {"pullRequest": {
            "number": int(n), "title": pr["title"], "body": pr["body"], "state": "OPEN",
            "isDraft": pr.get("is_draft", False), "isCrossRepository": False, "baseRefName": base_ref,
            "baseRefOid": pr["base_sha"], "headRefName": "factory/issue-104",
            "headRefOid": pr["head_sha"], "mergeable": "MERGEABLE", "mergeStateStatus": "CLEAN",
            "reviewDecision": pr.get("review_decision", "REVIEW_REQUIRED"),
            "createdAt": "2026-12-13T10:00:00Z", "merged": False, "mergeCommit": None,
            "author": {"login": pr["author"]},
            "headRepositoryOwner": {"login": head_owner} if head_owner is not None else None,
            "labels": {
                "pageInfo": {"hasNextPage": lbl_has_next, "endCursor": "50" if lbl_has_next else None},
                "nodes": [{"name": l} for l in first_chunk],
            },
        }}}})

    if "labels(first:100" in q:
        all_labels = pr.get("labels", [])
        start = int(cursor) if cursor else 0
        chunk = all_labels[start : start + 50]
        has_next = (start + len(chunk)) < len(all_labels)
        out({"data": {"repository": {"pullRequest": {"labels": {
            "pageInfo": {"hasNextPage": has_next, "endCursor": str(start + len(chunk)) if has_next else None},
            "nodes": [{"name": l} for l in chunk],
        }}}}})

    if "comments(" in q and "reviewThreads" not in q:
        out({"data": {"repository": {"pullRequest": {"comments": {
            "pageInfo": {"hasNextPage": pr.get("bad_has_next", False), "endCursor": None},
            "nodes": pr.get("comments", []),
        }}}}})

    if "reviews(" in q:
        out({"data": {"repository": {"pullRequest": {"reviews": {
            "pageInfo": {"hasNextPage": False, "endCursor": None}, "nodes": pr.get("reviews", []),
        }}}}})

    if "reviewThreads(" in q:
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


class TestOperatorObserverSlice1(unittest.TestCase):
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
            obs_closed, _ = obs._classify_pr(closed_pr, {})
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
            env = {**os.environ, "PYTHONPATH": str(REPO_ROOT)}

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

                # First empty poll triggers initial due sweep (since last_sweep_at was None), emitting clean no_change!
                obs_t_sweep = subprocess.run(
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
                {"id": "IC_kwDO64BitOk", "body": "deleted user note", "createdAt": "2026-12-13T10:01:00Z", "author": None}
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
                        "nodes": [{"id": "PRRC_64", "body": "hi", "createdAt": "2026-12-13T10:01:00Z", "author": None}],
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
            with self.assertRaises(CanonicalReadError):
                read_remote_claims(REPO_ROOT, git_executable=str(stub_git_fail))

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
            gh = _FakeReadClient(auth_login="TeodorDjelic", prs={104: _make_pr(review_threads=(t1,))})
            obs = ShadowObserver(cfg, github_client=gh, claims_reader=lambda: {}, clock=lambda: now_box[0])

            w1 = {"operator": "TeodorDjelic", "wake": {"target_kind": "pr", "target_number": 104, "head_sha": "b" * 40, "dedup_key": "K0V4C/Erwin:pr:104", "revision": 1, "seq": 1}, "latest_seq": 1, "cursor_gap": False}
            r1 = obs.observe(wake_response=w1)
            self.assertEqual(r1["observations"][0]["classification"], "own_pr_feedback_pending")
            self.assertNotIn("PRRC_1", r1["observations"][0]["summary"])

            # Unchanged redelivery -> clean no_change summary (NOT stale unanswered alert text!)
            w2 = {"operator": "TeodorDjelic", "wake": {"target_kind": "pr", "target_number": 104, "head_sha": "b" * 40, "dedup_key": "K0V4C/Erwin:pr:104", "revision": 2, "seq": 2}, "latest_seq": 2, "cursor_gap": False}
            r2 = obs.observe(wake_response=w2)
            self.assertEqual(r2["observations"][0]["classification"], "no_change")
            self.assertIn("no change since last observation", r2["observations"][0]["summary"])
            self.assertNotIn("unanswered", r2["observations"][0]["summary"])

            # Second peer comment on the SAME already-unanswered inline thread -> detected as new feedback!
            t2 = ReviewThreadRecord(
                id="PRRT_kwDOSame", is_resolved=False, is_outdated=False, path="a.py", line=10,
                comments=(
                    ReviewThreadComment("PRRC_1", None, "K0V4C", "First?", "2026-12-13T10:01:00Z"),
                    ReviewThreadComment("PRRC_2", None, "K0V4C", "Second follow-up?", "2026-12-13T10:02:00Z"),
                ),
            )
            gh.prs[104] = _make_pr(review_threads=(t2,))
            obs_restarted = ShadowObserver(cfg, github_client=gh, claims_reader=lambda: {}, clock=lambda: now_box[0])
            w3 = {"operator": "TeodorDjelic", "wake": {"target_kind": "pr", "target_number": 104, "head_sha": "b" * 40, "dedup_key": "K0V4C/Erwin:pr:104", "revision": 3, "seq": 3}, "latest_seq": 3, "cursor_gap": False}
            r3 = obs_restarted.observe(wake_response=w3)
            self.assertEqual(r3["observations"][0]["classification"], "own_pr_feedback_pending")
            self.assertNotIn("PRRC_2", r3["observations"][0]["summary"])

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


if __name__ == "__main__":
    unittest.main()
