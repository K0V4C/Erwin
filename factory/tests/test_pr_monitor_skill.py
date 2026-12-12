from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SKILL_PATH = ROOT / ".github" / "skills" / "pr-monitor" / "SKILL.md"


def extract_snapshot_script(skill_text: str) -> str:
    match = re.search(
        r"```python\n([ \t]*# pr-monitor-snapshot:[^\n]*\n.*?)```",
        skill_text,
        re.DOTALL,
    )
    if not match:
        raise AssertionError("Step 0 # pr-monitor-snapshot python block not found in SKILL.md")
    return textwrap.dedent(match.group(1))


FAKE_GH_SCRIPT = """import json
import os
import sys
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")
fixture = json.loads(Path(os.environ["PR_MONITOR_FIXTURE"]).read_text(encoding="utf-8"))
call_log = Path(os.environ["PR_MONITOR_CALL_LOG"])
args = sys.argv[1:]
prior_calls = (
    [json.loads(line) for line in call_log.read_text(encoding="utf-8").splitlines() if line.strip()]
    if call_log.exists()
    else []
)
with call_log.open("a", encoding="utf-8") as fh:
    fh.write(json.dumps({"tool": "gh", "args": args}, ensure_ascii=False) + "\\n")

def fail(msg):
    sys.stderr.write(msg + "\\n")
    sys.exit(1)

def emit(obj):
    print(json.dumps(obj, ensure_ascii=False))
    sys.exit(0)

if args[:3] == ["api", "--paginate", "--slurp"]:
    endpoint = args[3]
    if fixture.get("fail_rest_endpoint") == endpoint:
        fail(f"simulated REST page failure on {endpoint}")
    if endpoint.endswith("/pulls?state=open&per_page=100"):
        items = fixture["prs"]
    elif endpoint.endswith("/issues?state=open&per_page=100"):
        items = fixture["issues"]
    else:
        fail(f"unexpected REST endpoint: {endpoint}")
    pages = [items[i : i + 100] for i in range(0, len(items), 100)] or [[]]
    emit(pages)

if args[:2] == ["api", "graphql"]:
    query = ""
    variables = {}
    i = 2
    while i < len(args):
        flag = args[i]
        if flag in ("-f", "-F"):
            k, v = args[i + 1].split("=", 1)
            if k == "query":
                query = v
            else:
                variables[k] = int(v) if flag == "-F" else v
            i += 2
        else:
            i += 1

    def paginate(items, cursor):
        start = int(cursor) if cursor else 0
        chunk = items[start : start + 100]
        next_idx = start + len(chunk)
        has_next = next_idx < len(items)
        return {
            "pageInfo": {
                "hasNextPage": has_next,
                "endCursor": str(next_idx) if has_next else None,
            },
            "nodes": chunk,
        }

    if "PullRequestReviewThread" in query:
        tid = variables["tid"]
        cursor = variables.get("c")
        if fixture.get("fail_thread_page_2") and cursor:
            emit({"errors": [{"message": "simulated thread page 2 failure"}]})
        comments = fixture["thread_comments"].get(tid, [])
        emit({"data": {"node": {"comments": paginate(comments, cursor)}}})

    if "object(oid:$oid)" in query:
        oid = variables["oid"]
        cursor = variables.get("c")
        checks = fixture["commit_checks"].get(oid, [])
        returned_oid = fixture.get("checks_page_2_wrong_oid") if cursor and fixture.get("checks_page_2_wrong_oid") else oid
        emit({
            "data": {
                "repository": {
                    "object": {
                        "oid": returned_oid,
                        "statusCheckRollup": {
                            "contexts": paginate(checks, cursor),
                        },
                    }
                }
            }
        })

    pr_num = str(variables["n"])
    pr_gql = fixture["pr_gql"].get(pr_num, {})
    cursor = variables.get("c")

    if "mergeStateStatus" in query:
        prior_meta_calls = sum(
            1
            for c in prior_calls
            if c["tool"] == "gh"
            and c["args"][:2] == ["api", "graphql"]
            and any(a.startswith("query=") and "mergeStateStatus" in a for a in c["args"])
            and f"n={pr_num}" in c["args"]
        )
        head_oid = pr_gql.get("head_sha", f"sha-{pr_num}")
        if prior_meta_calls >= 1 and pr_gql.get("mid_snapshot_head_sha"):
            head_oid = pr_gql["mid_snapshot_head_sha"]
        emit({
            "data": {
                "repository": {
                    "pullRequest": {
                        "mergeable": "MERGEABLE",
                        "mergeStateStatus": "CLEAN",
                        "reviewDecision": "REVIEW_REQUIRED",
                        "isDraft": False,
                        "baseRefName": "main",
                        "baseRefOid": pr_gql.get("base_sha", "base-sha-main"),
                        "headRefName": pr_gql.get("head_ref", f"feat/pr-{pr_num}"),
                        "headRefOid": head_oid,
                        "isCrossRepository": False,
                        "headRepositoryOwner": {"login": "K0V4C"},
                        "commits": {
                            "nodes": [
                                {
                                    "commit": {
                                        "oid": head_oid,
                                        "statusCheckRollup": {"state": "SUCCESS"},
                                    }
                                }
                            ]
                        },
                    }
                }
            }
        })

    if "reviews(" in query:
        if fixture.get("fail_reviews_page_2") and cursor:
            fail("simulated reviews page 2 HTTP 500")
        emit({
            "data": {"repository": {"pullRequest": {"reviews": paginate(pr_gql.get("reviews", []), cursor)}}}
        })

    if "reviewThreads(" in query:
        raw_threads = pr_gql.get("reviewThreads", [])
        threads_out = []
        for t in raw_threads:
            comments = fixture["thread_comments"].get(t["id"], [])
            threads_out.append({
                "id": t["id"],
                "isResolved": t["isResolved"],
                "comments": paginate(comments, None),
            })
        emit({
            "data": {"repository": {"pullRequest": {"reviewThreads": paginate(threads_out, cursor)}}}
        })

    if "comments(" in query:
        emit({
            "data": {"repository": {"pullRequest": {"comments": paginate(pr_gql.get("comments", []), cursor)}}}
        })

fail(f"unsupported gh args: {args}")
"""

FAKE_GIT_SCRIPT = """import json
import os
import sys
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")
call_log = Path(os.environ["PR_MONITOR_CALL_LOG"])
with call_log.open("a", encoding="utf-8") as fh:
    fh.write(json.dumps({"tool": "git", "args": sys.argv[1:]}, ensure_ascii=False) + "\\n")

if "ls-remote" in sys.argv:
    print("deadbeef\\trefs/heads/factory-claims/issue-1-café")
    sys.exit(0)
sys.stderr.write(f"unexpected git args: {sys.argv}\\n")
sys.exit(1)
"""


def build_base_fixture(num_issues: int = 101, num_prs: int = 1) -> dict:
    issues = [
        {
            "number": idx,
            "updated_at": f"2026-12-01T00:00:{idx % 60:02d}Z",
            "user": {"login": "K0V4C"},
            "labels": [],
            "comments": 0,
        }
        for idx in range(1, num_issues + 1)
    ]
    prs = [
        {
            "number": idx,
            "updated_at": "2026-12-01T00:00:00Z",
            "user": {"login": "K0V4C"},
            "base": {"ref": "main"},
            "head": {"ref": f"feat/pr-{idx}", "sha": f"head-sha-{idx}"},
            "draft": False,
            "labels": [],
        }
        for idx in range(1, num_prs + 1)
    ]
    pr_gql = {
        str(idx): {
            "base_sha": "base-sha-main",
            "head_ref": f"feat/pr-{idx}",
            "head_sha": f"head-sha-{idx}",
            "reviews": [],
            "comments": [],
            "reviewThreads": [],
        }
        for idx in range(1, num_prs + 1)
    }
    commit_checks = {
        f"head-sha-{idx}": [
            {
                "__typename": "CheckRun",
                "name": "ci",
                "status": "COMPLETED",
                "conclusion": "SUCCESS",
                "completedAt": "2026-12-01T00:01:00Z",
            }
        ]
        for idx in range(1, num_prs + 1)
    }
    return {
        "issues": issues,
        "prs": prs,
        "pr_gql": pr_gql,
        "commit_checks": commit_checks,
        "thread_comments": {},
    }


class PrMonitorSkillTests(unittest.TestCase):
    def setUp(self) -> None:
        self.skill_text = SKILL_PATH.read_text(encoding="utf-8")
        self.snapshot_script = extract_snapshot_script(self.skill_text)
        self.temp_dir = tempfile.TemporaryDirectory(dir=Path(__file__).parent)
        self.addCleanup(self.temp_dir.cleanup)
        self.work_dir = Path(self.temp_dir.name)
        self.gh_stub = self.work_dir / "gh_stub.py"
        self.git_stub = self.work_dir / "git_stub.py"
        self.gh_stub.write_text(FAKE_GH_SCRIPT, encoding="utf-8")
        self.git_stub.write_text(FAKE_GIT_SCRIPT, encoding="utf-8")
        self.call_log = self.work_dir / "calls.jsonl"

    def _run_snapshot(
        self, fixture: dict, state_file: Path | None = None, extra_env: dict[str, str] | None = None
    ) -> tuple[subprocess.CompletedProcess[str], list[dict]]:
        fixture_path = self.work_dir / "fixture.json"
        fixture_path.write_text(json.dumps(fixture, ensure_ascii=False), encoding="utf-8")
        if self.call_log.exists():
            self.call_log.unlink()
        env = {k: v for k, v in os.environ.items() if k.upper() != "PATH"}
        env["PATH"] = ""
        env["PR_MONITOR_FIXTURE"] = str(fixture_path)
        env["PR_MONITOR_CALL_LOG"] = str(self.call_log)
        env["PR_MONITOR_GH_CMD"] = json.dumps([sys.executable, str(self.gh_stub)])
        env["PR_MONITOR_GIT_CMD"] = json.dumps([sys.executable, str(self.git_stub)])
        if extra_env:
            env.update(extra_env)
        cmd = [sys.executable, "-", str(self.work_dir)]
        if state_file is not None:
            cmd.extend(["--state-file", str(state_file)])
        res = subprocess.run(
            cmd,
            input=self.snapshot_script,
            text=True,
            encoding="utf-8",
            capture_output=True,
            env=env,
            check=False,
        )
        calls = (
            [json.loads(line) for line in self.call_log.read_text(encoding="utf-8").splitlines() if line.strip()]
            if self.call_log.exists()
            else []
        )
        return res, calls

    def test_snapshot_detects_change_when_only_issue_101_changes_and_persists_state(self) -> None:
        state_path = self.work_dir / "nested-state" / "state.json"
        fixture = build_base_fixture(num_issues=101, num_prs=1)
        fixture["issues"][0]["labels"] = [{"name": "café-🚀"}]
        res_before, calls_before = self._run_snapshot(
            fixture, state_file=state_path, extra_env={"LC_ALL": "C", "LANG": "C", "PYTHONUTF8": "0"}
        )
        self.assertEqual(res_before.returncode, 0, msg=res_before.stderr)
        digest_before = res_before.stdout.strip()
        self.assertEqual(len(digest_before), 64)
        self.assertEqual(json.loads(state_path.read_text(encoding="utf-8"))["last_snapshot_hash"], digest_before)

        gh_calls = [c["args"] for c in calls_before if c["tool"] == "gh"]
        git_calls = [c["args"] for c in calls_before if c["tool"] == "git"]
        self.assertIn(["api", "--paginate", "--slurp", "repos/K0V4C/Erwin/pulls?state=open&per_page=100"], gh_calls)
        self.assertIn(["api", "--paginate", "--slurp", "repos/K0V4C/Erwin/issues?state=open&per_page=100"], gh_calls)
        gql_queries = [
            args[3].split("=", 1)[1]
            for args in gh_calls
            if args[:2] == ["api", "graphql"] and len(args) > 3 and args[3].startswith("query=")
        ]
        # Q_PR_META (initial + post-pagination check), Q_PR_REVIEWS, Q_PR_COMMENTS, Q_PR_THREADS, Q_COMMIT_CHECKS
        self.assertEqual(len(gql_queries), 6)
        self.assertTrue(all("\n" in q for q in gql_queries), "multiline GraphQL queries must be preserved verbatim")
        self.assertEqual(len(git_calls), 1)
        self.assertIn("ls-remote", git_calls[0])

        fixture["issues"][100]["user"] = {"login": "external-user"}
        fixture["issues"][100]["updated_at"] = "2026-12-02T00:00:00Z"
        res_after, _ = self._run_snapshot(fixture, state_file=state_path)
        self.assertEqual(res_after.returncode, 0, msg=res_after.stderr)
        digest_after = res_after.stdout.strip()
        self.assertEqual(len(digest_after), 64)
        self.assertNotEqual(digest_before, digest_after)
        self.assertEqual(json.loads(state_path.read_text(encoding="utf-8"))["last_snapshot_hash"], digest_after)

    def test_snapshot_detects_change_on_pr_101(self) -> None:
        fixture = build_base_fixture(num_issues=2, num_prs=101)
        res_base, calls_base = self._run_snapshot(fixture)
        self.assertEqual(res_base.returncode, 0, msg=res_base.stderr)
        digest_base = res_base.stdout.strip()
        self.assertTrue(
            any("n=101" in c["args"] for c in calls_base if c["tool"] == "gh"),
            "stub must receive GraphQL queries for PR #101",
        )

        new_sha = "head-sha-101-updated"
        fixture["prs"][100]["head"]["sha"] = new_sha
        fixture["pr_gql"]["101"]["head_sha"] = new_sha
        fixture["commit_checks"][new_sha] = fixture["commit_checks"]["head-sha-101"]
        res_pr_changed, _ = self._run_snapshot(fixture)
        self.assertEqual(res_pr_changed.returncode, 0, msg=res_pr_changed.stderr)
        self.assertNotEqual(digest_base, res_pr_changed.stdout.strip())

    def test_snapshot_paginates_nested_comments_reviews_top_comments_and_pinned_checks(self) -> None:
        fixture = build_base_fixture(num_issues=2, num_prs=1)
        fixture["pr_gql"]["1"]["reviews"] = [
            {
                "id": f"PRR_{i}",
                "state": "COMMENTED",
                "submittedAt": "2026-12-01T00:00:00Z",
                "updatedAt": "2026-12-01T00:00:00Z",
                "author": {"login": "TeodorDjelic"},
                "commit": {"oid": "head-sha-1"},
            }
            for i in range(1, 102)
        ]
        fixture["pr_gql"]["1"]["comments"] = [
            {
                "id": f"IC_{i}",
                "updatedAt": "2026-12-01T00:00:00Z",
                "author": {"login": "TeodorDjelic"},
            }
            for i in range(1, 102)
        ]
        fixture["pr_gql"]["1"]["reviewThreads"] = [
            {"id": f"PRRT_{i}", "isResolved": False} for i in range(1, 102)
        ]
        fixture["thread_comments"]["PRRT_1"] = [
            {"databaseId": 1000 + i, "updatedAt": "2026-12-01T00:00:00Z", "author": {"login": "TeodorDjelic"}}
            for i in range(1, 102)
        ]
        fixture["thread_comments"]["PRRT_101"] = [
            {"databaseId": 9101, "updatedAt": "2026-12-01T00:00:00Z", "author": {"login": "TeodorDjelic"}}
        ]
        fixture["commit_checks"]["head-sha-1"] = [
            {
                "__typename": "CheckRun",
                "name": f"check-{i}",
                "status": "COMPLETED",
                "conclusion": "SUCCESS",
                "completedAt": "2026-12-01T00:01:00Z",
            }
            for i in range(1, 102)
        ]

        res_base, calls_base = self._run_snapshot(fixture)
        self.assertEqual(res_base.returncode, 0, msg=res_base.stderr)
        digest_base = res_base.stdout.strip()
        self.assertTrue(any("c=100" in c["args"] and "tid=PRRT_1" in c["args"] for c in calls_base))
        self.assertTrue(any("c=100" in c["args"] and "oid=head-sha-1" in c["args"] for c in calls_base))
        # reviews, top-level comments, and outer reviewThreads each fetch page 2 (c=100) for n=1
        self.assertEqual(sum(1 for c in calls_base if "c=100" in c["args"] and "n=1" in c["args"]), 3)

        fixture["thread_comments"]["PRRT_1"][100]["updatedAt"] = "2026-12-03T12:00:00Z"
        res_thread_changed, _ = self._run_snapshot(fixture)
        self.assertEqual(res_thread_changed.returncode, 0, msg=res_thread_changed.stderr)
        digest_thread_changed = res_thread_changed.stdout.strip()
        self.assertNotEqual(digest_base, digest_thread_changed)

        fixture["pr_gql"]["1"]["reviewThreads"][100]["isResolved"] = True
        res_thread_101_changed, _ = self._run_snapshot(fixture)
        self.assertEqual(res_thread_101_changed.returncode, 0, msg=res_thread_101_changed.stderr)
        digest_thread_101_changed = res_thread_101_changed.stdout.strip()
        self.assertNotEqual(digest_thread_changed, digest_thread_101_changed)

        fixture["pr_gql"]["1"]["reviews"][100]["state"] = "APPROVED"
        res_review_changed, _ = self._run_snapshot(fixture)
        self.assertEqual(res_review_changed.returncode, 0, msg=res_review_changed.stderr)
        digest_review_changed = res_review_changed.stdout.strip()
        self.assertNotEqual(digest_thread_101_changed, digest_review_changed)

        fixture["pr_gql"]["1"]["comments"][100]["updatedAt"] = "2026-12-04T09:00:00Z"
        res_top_comment_changed, _ = self._run_snapshot(fixture)
        self.assertEqual(res_top_comment_changed.returncode, 0, msg=res_top_comment_changed.stderr)
        digest_top_comment_changed = res_top_comment_changed.stdout.strip()
        self.assertNotEqual(digest_review_changed, digest_top_comment_changed)

        fixture["commit_checks"]["head-sha-1"][100]["conclusion"] = "FAILURE"
        res_check_changed, _ = self._run_snapshot(fixture)
        self.assertEqual(res_check_changed.returncode, 0, msg=res_check_changed.stderr)
        self.assertNotEqual(digest_top_comment_changed, res_check_changed.stdout.strip())

    def test_snapshot_fails_closed_without_persisting_state_on_errors(self) -> None:
        state_path = self.work_dir / "state.json"
        prior_hash = "0" * 64
        state_path.write_text(json.dumps({"last_snapshot_hash": prior_hash}), encoding="utf-8")

        fixture_mismatch = build_base_fixture(num_issues=2, num_prs=1)
        fixture_mismatch["prs"][0]["head"]["sha"] = "head-sha-1-moved"
        res_mismatch, calls_mismatch = self._run_snapshot(fixture_mismatch, state_file=state_path)
        self.assertNotEqual(res_mismatch.returncode, 0)
        self.assertEqual(res_mismatch.stdout.strip(), "")
        self.assertGreater(len(calls_mismatch), 0)
        self.assertEqual(json.loads(state_path.read_text(encoding="utf-8"))["last_snapshot_hash"], prior_hash)

        fixture_mid_push = build_base_fixture(num_issues=2, num_prs=1)
        fixture_mid_push["pr_gql"]["1"]["reviews"] = [
            {
                "id": f"PRR_{i}",
                "state": "COMMENTED",
                "submittedAt": "2026-12-01T00:00:00Z",
                "updatedAt": "2026-12-01T00:00:00Z",
                "author": {"login": "TeodorDjelic"},
                "commit": {"oid": "head-sha-1"},
            }
            for i in range(1, 102)
        ]
        fixture_mid_push["pr_gql"]["1"]["mid_snapshot_head_sha"] = "head-sha-1-pushed-mid-pagination"
        res_mid_push, calls_mid_push = self._run_snapshot(fixture_mid_push, state_file=state_path)
        self.assertNotEqual(res_mid_push.returncode, 0)
        self.assertEqual(res_mid_push.stdout.strip(), "")
        self.assertTrue(any("c=100" in c["args"] and "n=1" in c["args"] for c in calls_mid_push))
        self.assertEqual(json.loads(state_path.read_text(encoding="utf-8"))["last_snapshot_hash"], prior_hash)

        fixture_checks_oid = build_base_fixture(num_issues=2, num_prs=1)
        fixture_checks_oid["commit_checks"]["head-sha-1"] = [
            {
                "__typename": "CheckRun",
                "name": f"check-{i}",
                "status": "COMPLETED",
                "conclusion": "SUCCESS",
                "completedAt": "2026-12-01T00:01:00Z",
            }
            for i in range(1, 102)
        ]
        fixture_checks_oid["checks_page_2_wrong_oid"] = "different-commit-oid"
        res_checks_oid, calls_checks_oid = self._run_snapshot(fixture_checks_oid, state_file=state_path)
        self.assertNotEqual(res_checks_oid.returncode, 0)
        self.assertEqual(res_checks_oid.stdout.strip(), "")
        self.assertTrue(any("c=100" in c["args"] and "oid=head-sha-1" in c["args"] for c in calls_checks_oid))
        self.assertEqual(json.loads(state_path.read_text(encoding="utf-8"))["last_snapshot_hash"], prior_hash)

        fixture_rest = build_base_fixture(num_issues=101, num_prs=1)
        fixture_rest["fail_rest_endpoint"] = "repos/K0V4C/Erwin/issues?state=open&per_page=100"
        res_rest, calls_rest = self._run_snapshot(fixture_rest, state_file=state_path)
        self.assertNotEqual(res_rest.returncode, 0)
        self.assertEqual(res_rest.stdout.strip(), "")
        self.assertTrue(any("issues?state=open&per_page=100" in " ".join(c["args"]) for c in calls_rest))
        self.assertEqual(json.loads(state_path.read_text(encoding="utf-8"))["last_snapshot_hash"], prior_hash)

        fixture_reviews = build_base_fixture(num_issues=2, num_prs=1)
        fixture_reviews["pr_gql"]["1"]["reviews"] = [
            {
                "id": f"PRR_{i}",
                "state": "COMMENTED",
                "submittedAt": "2026-12-01T00:00:00Z",
                "updatedAt": "2026-12-01T00:00:00Z",
                "author": {"login": "TeodorDjelic"},
                "commit": {"oid": "head-sha-1"},
            }
            for i in range(1, 102)
        ]
        fixture_reviews["fail_reviews_page_2"] = True
        res_reviews, calls_reviews = self._run_snapshot(fixture_reviews, state_file=state_path)
        self.assertNotEqual(res_reviews.returncode, 0)
        self.assertEqual(res_reviews.stdout.strip(), "")
        self.assertTrue(any("c=100" in c["args"] for c in calls_reviews))
        self.assertEqual(json.loads(state_path.read_text(encoding="utf-8"))["last_snapshot_hash"], prior_hash)

        fixture_thread = build_base_fixture(num_issues=2, num_prs=1)
        fixture_thread["pr_gql"]["1"]["reviewThreads"] = [{"id": "PRRT_1", "isResolved": False}]
        fixture_thread["thread_comments"]["PRRT_1"] = [
            {"databaseId": i, "updatedAt": "2026-12-01T00:00:00Z", "author": {"login": "TeodorDjelic"}}
            for i in range(1, 102)
        ]
        fixture_thread["fail_thread_page_2"] = True
        res_thread, calls_thread = self._run_snapshot(fixture_thread, state_file=state_path)
        self.assertNotEqual(res_thread.returncode, 0)
        self.assertEqual(res_thread.stdout.strip(), "")
        self.assertTrue(any("tid=PRRT_1" in c["args"] and "c=100" in c["args"] for c in calls_thread))
        self.assertEqual(json.loads(state_path.read_text(encoding="utf-8"))["last_snapshot_hash"], prior_hash)


if __name__ == "__main__":
    unittest.main()
