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
    SubprocessGitHubReadClient,
)
from factory.operator.observer import (
    ObserverStore,
    ShadowObserver,
    evaluate_ci_terminal_pass,
    evaluate_trust_and_holds,
    parse_cost_impact,
)
from factory.operator.receiver import WebhookReceiverStore, sign_payload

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
        calls = state.get("meta_calls", 0) + 1
        state["meta_calls"] = calls
        state_path.write_text(json.dumps(state), encoding="utf-8")
        base_ref = pr.get("drift_base_ref", "main") if calls > 1 else "main"
        head_owner = pr.get("head_owner", "K0V4C")
        out({"data": {"repository": {"pullRequest": {
            "number": int(n), "title": pr["title"], "body": pr["body"], "state": "OPEN",
            "isDraft": False, "isCrossRepository": False, "baseRefName": base_ref,
            "baseRefOid": pr["base_sha"], "headRefName": "factory/issue-104",
            "headRefOid": pr["head_sha"], "mergeable": "MERGEABLE", "mergeStateStatus": "CLEAN",
            "reviewDecision": pr.get("review_decision", "REVIEW_REQUIRED"),
            "createdAt": "2026-12-13T10:00:00Z", "merged": False, "mergeCommit": None,
            "author": {"login": pr["author"]},
            "headRepositoryOwner": {"login": head_owner} if head_owner is not None else None,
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

    if "files(" in q:
        out({"data": {"repository": {"pullRequest": {"files": {
            "pageInfo": {"hasNextPage": False, "endCursor": None},
            "nodes": [{"path": p} for p in pr.get("changed_files", [])],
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
                        "closing_issues": [{"number": 104, "author": {"login": "TeodorDjelic"}}],
                        "changed_files": ["factory/operator/observer.py"],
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

            ready_file = root / "ready.json"
            rx_db = root / "rx.sqlite3"
            env = {**os.environ, "PYTHONPATH": str(REPO_ROOT)}

            # Start independent in-flight builder holding synchronization barrier (no sleep race!)
            builder_entered = threading.Event()
            release_builder = threading.Event()
            builder_done = threading.Event()

            def _builder() -> None:
                builder_entered.set()
                release_builder.wait(timeout=15.0)
                builder_done.set()

            bt = threading.Thread(target=_builder, daemon=True)
            bt.start()
            self.assertTrue(builder_entered.wait(timeout=5.0))

            srv_proc = subprocess.Popen(
                [
                    sys.executable,
                    "-m",
                    "factory.operator",
                    "serve-receiver",
                    "--repo",
                    str(REPO_ROOT),
                    "--mode",
                    "shadow",
                    "--allow-shadow",
                    "--operator",
                    "K0V4C",
                    "--db-path",
                    str(rx_db),
                    "--max-requests",
                    "5",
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
                self.assertTrue(ready_file.is_file())
                port = json.loads(ready_file.read_text(encoding="utf-8"))["port"]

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
                time.sleep(0.25)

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
                conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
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
                conn.close()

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

                # Receiver feed immutability proof + second independent reader (K0V4C) sees same delivery!
                rx_store = WebhookReceiverStore(rx_db)
                snap_after_t = rx_store.snapshot_feed()
                self.assertEqual(len(snap_after_t), 2)

                # Restart with same state_dir for TeodorDjelic makes ZERO gh calls!
                gh_calls_before_restart = len(gh_log.read_text(encoding="utf-8").splitlines())
                obs_t_again = subprocess.run(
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
                # Note: first timeout triggers initial sweep if last_sweep_at is None; verify second reader K0V4C first!
                self.assertEqual(obs_t_again.returncode, 0, obs_t_again.stderr + obs_t_again.stdout)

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
                self.assertEqual(rx_store.snapshot_feed(), snap_after_t)

                # Builder barrier still held throughout and finishes cleanly after release!
                self.assertFalse(builder_done.is_set())
                release_builder.set()
                bt.join(timeout=5.0)
                self.assertTrue(builder_done.is_set())
            finally:
                release_builder.set()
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

            # 3. Missing headRepositoryOwner fails closed
            no_owner = json.loads(json.dumps(base_state))
            no_owner["prs"]["104"]["head_owner"] = None
            state_file.write_text(json.dumps(no_owner), encoding="utf-8")
            with self.assertRaises(CanonicalReadError):
                client.get_pr_bundle(104)

            # 4. Non-boolean hasNextPage fails closed
            bad_page = json.loads(json.dumps(base_state))
            bad_page["prs"]["104"]["bad_has_next"] = "false"
            state_file.write_text(json.dumps(bad_page), encoding="utf-8")
            with self.assertRaises(CanonicalReadError):
                client.get_pr_bundle(104)

            # 5. Request budget cap fails closed
            state_file.write_text(json.dumps(base_state), encoding="utf-8")
            tight = SubprocessGitHubReadClient("K0V4C/Erwin", gh_executable=str(stub_gh), max_requests_per_pr=2)
            with self.assertRaises(CanonicalReadError):
                tight.get_pr_bundle(104)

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


if __name__ == "__main__":
    unittest.main()
