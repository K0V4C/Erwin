from __future__ import annotations

import json
import os
import re
import stat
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


FAKE_GH_SCRIPT = """#!__PYTHON__
import json
import os
import sys
from pathlib import Path

fixture = json.loads(Path(os.environ["PR_MONITOR_FIXTURE"]).read_text(encoding="utf-8"))
args = sys.argv[1:]

def fail(msg):
    sys.stderr.write(msg + "\\n")
    sys.exit(1)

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
    print(json.dumps(pages))
    sys.exit(0)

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
            print(json.dumps({"errors": [{"message": "simulated thread page 2 failure"}]}))
            sys.exit(0)
        comments = fixture["thread_comments"].get(tid, [])
        print(json.dumps({"data": {"node": {"comments": paginate(comments, cursor)}}}))
        sys.exit(0)

    pr_num = str(variables["n"])
    pr_gql = fixture["pr_gql"].get(pr_num, {})
    cursor = variables.get("c")

    if "mergeStateStatus" in query:
        print(json.dumps({
            "data": {
                "repository": {
                    "pullRequest": {
                        "mergeable": "MERGEABLE",
                        "mergeStateStatus": "CLEAN",
                        "reviewDecision": "REVIEW_REQUIRED",
                        "isDraft": False,
                        "baseRefName": "main",
                        "headRefOid": pr_gql.get("head_sha", f"sha-{pr_num}"),
                        "commits": {
                            "nodes": [
                                {
                                    "commit": {
                                        "oid": pr_gql.get("head_sha", f"sha-{pr_num}"),
                                        "statusCheckRollup": {"state": "SUCCESS"},
                                    }
                                }
                            ]
                        },
                    }
                }
            }
        }))
        sys.exit(0)

    if "reviews(" in query:
        if fixture.get("fail_reviews_page_2") and cursor:
            fail("simulated reviews page 2 HTTP 500")
        print(json.dumps({
            "data": {"repository": {"pullRequest": {"reviews": paginate(pr_gql.get("reviews", []), cursor)}}}
        }))
        sys.exit(0)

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
        print(json.dumps({
            "data": {"repository": {"pullRequest": {"reviewThreads": paginate(threads_out, cursor)}}}
        }))
        sys.exit(0)

    if "comments(" in query:
        print(json.dumps({
            "data": {"repository": {"pullRequest": {"comments": paginate(pr_gql.get("comments", []), cursor)}}}
        }))
        sys.exit(0)

    if "contexts(" in query:
        print(json.dumps({
            "data": {
                "repository": {
                    "pullRequest": {
                        "commits": {
                            "nodes": [
                                {
                                    "commit": {
                                        "statusCheckRollup": {
                                            "contexts": paginate(pr_gql.get("checks", []), cursor)
                                        }
                                    }
                                }
                            ]
                        }
                    }
                }
            }
        }))
        sys.exit(0)

fail(f"unsupported gh args: {args}")
"""

FAKE_GIT_SCRIPT = """#!__PYTHON__
import sys
if "ls-remote" in sys.argv:
    print("deadbeef\\trefs/heads/factory-claims/issue-1")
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
            "head": {"sha": f"head-sha-{idx}"},
            "draft": False,
            "labels": [],
        }
        for idx in range(1, num_prs + 1)
    ]
    pr_gql = {
        str(idx): {
            "head_sha": f"head-sha-{idx}",
            "reviews": [],
            "comments": [],
            "reviewThreads": [],
            "checks": [
                {"__typename": "CheckRun", "name": "ci", "status": "COMPLETED", "conclusion": "SUCCESS", "completedAt": "2026-12-01T00:01:00Z"}
            ],
        }
        for idx in range(1, num_prs + 1)
    }
    return {"issues": issues, "prs": prs, "pr_gql": pr_gql, "thread_comments": {}}


class PrMonitorSkillTests(unittest.TestCase):
    def setUp(self) -> None:
        self.skill_text = SKILL_PATH.read_text(encoding="utf-8")
        self.snapshot_script = extract_snapshot_script(self.skill_text)
        self.temp_dir = tempfile.TemporaryDirectory(dir=Path(__file__).parent)
        self.addCleanup(self.temp_dir.cleanup)
        self.work_dir = Path(self.temp_dir.name)
        self.bin_dir = self.work_dir / "bin"
        self.bin_dir.mkdir()
        self._install_stub("gh", FAKE_GH_SCRIPT)
        self._install_stub("git", FAKE_GIT_SCRIPT)

    def _install_stub(self, name: str, template: str) -> None:
        if os.name == "nt":
            py_stub = self.bin_dir / f"{name}_stub.py"
            py_stub.write_text(template.replace("__PYTHON__", sys.executable), encoding="utf-8")
            cmd_stub = self.bin_dir / f"{name}.cmd"
            cmd_stub.write_text(f'@echo off\r\n"{sys.executable}" "{py_stub}" %*\r\n', encoding="utf-8")
            return
        stub = self.bin_dir / name
        stub.write_text(template.replace("__PYTHON__", sys.executable), encoding="utf-8")
        stub.chmod(stub.stat().st_mode | stat.S_IXUSR)

    def _run_snapshot(self, fixture: dict) -> subprocess.CompletedProcess[str]:
        fixture_path = self.work_dir / "fixture.json"
        fixture_path.write_text(json.dumps(fixture), encoding="utf-8")
        env = dict(os.environ)
        env["PATH"] = f"{self.bin_dir}{os.pathsep}{env.get('PATH', '')}"
        env["PR_MONITOR_FIXTURE"] = str(fixture_path)
        return subprocess.run(
            [sys.executable, "-", str(self.work_dir)],
            input=self.snapshot_script,
            text=True,
            capture_output=True,
            env=env,
            check=False,
        )

    def test_skill_has_no_hundred_item_caps_and_keeps_council_worktree(self) -> None:
        self.assertIsNone(re.search(r"gh\s+(?:pr|issue)\s+list\b", self.skill_text))
        self.assertIn("--paginate --slurp", self.skill_text)
        self.assertIn("Do NOT remove `<gate-worktree>` before the council finishes", self.skill_text)
        self.assertIn("do NOT persist `last_snapshot_hash`", self.skill_text)

    def test_snapshot_detects_change_when_only_issue_101_changes(self) -> None:
        fixture = build_base_fixture(num_issues=101, num_prs=1)
        res_before = self._run_snapshot(fixture)
        self.assertEqual(res_before.returncode, 0, msg=res_before.stderr)
        digest_before = res_before.stdout.strip()
        self.assertEqual(len(digest_before), 64)

        fixture["issues"][100]["user"] = {"login": "external-user"}
        fixture["issues"][100]["updated_at"] = "2026-12-02T00:00:00Z"
        res_after = self._run_snapshot(fixture)
        self.assertEqual(res_after.returncode, 0, msg=res_after.stderr)
        digest_after = res_after.stdout.strip()
        self.assertEqual(len(digest_after), 64)
        self.assertNotEqual(digest_before, digest_after)

    def test_snapshot_detects_change_on_pr_101_and_nested_thread_comment_101(self) -> None:
        fixture = build_base_fixture(num_issues=2, num_prs=101)
        fixture["pr_gql"]["101"]["reviewThreads"] = [{"id": "PRRT_101", "isResolved": False}]
        fixture["thread_comments"]["PRRT_101"] = [
            {"databaseId": 1000 + i, "updatedAt": "2026-12-01T00:00:00Z", "author": {"login": "TeodorDjelic"}}
            for i in range(1, 102)
        ]

        res_base = self._run_snapshot(fixture)
        self.assertEqual(res_base.returncode, 0, msg=res_base.stderr)
        digest_base = res_base.stdout.strip()

        fixture["prs"][100]["head"]["sha"] = "head-sha-101-updated"
        res_pr_changed = self._run_snapshot(fixture)
        self.assertEqual(res_pr_changed.returncode, 0, msg=res_pr_changed.stderr)
        digest_pr_changed = res_pr_changed.stdout.strip()
        self.assertNotEqual(digest_base, digest_pr_changed)

        fixture["thread_comments"]["PRRT_101"][100]["updatedAt"] = "2026-12-03T12:00:00Z"
        res_comment_changed = self._run_snapshot(fixture)
        self.assertEqual(res_comment_changed.returncode, 0, msg=res_comment_changed.stderr)
        digest_comment_changed = res_comment_changed.stdout.strip()
        self.assertNotEqual(digest_pr_changed, digest_comment_changed)

    def test_snapshot_fails_closed_without_digest_on_page_failure(self) -> None:
        fixture = build_base_fixture(num_issues=101, num_prs=1)
        fixture["fail_rest_endpoint"] = "repos/K0V4C/Erwin/issues?state=open&per_page=100"
        res_rest_fail = self._run_snapshot(fixture)
        self.assertNotEqual(res_rest_fail.returncode, 0)
        self.assertEqual(res_rest_fail.stdout.strip(), "")

        fixture = build_base_fixture(num_issues=2, num_prs=1)
        fixture["pr_gql"]["1"]["reviewThreads"] = [{"id": "PRRT_1", "isResolved": False}]
        fixture["thread_comments"]["PRRT_1"] = [
            {"databaseId": i, "updatedAt": "2026-12-01T00:00:00Z", "author": {"login": "TeodorDjelic"}}
            for i in range(1, 102)
        ]
        fixture["fail_thread_page_2"] = True
        res_gql_fail = self._run_snapshot(fixture)
        self.assertNotEqual(res_gql_fail.returncode, 0)
        self.assertEqual(res_gql_fail.stdout.strip(), "")


if __name__ == "__main__":
    unittest.main()
