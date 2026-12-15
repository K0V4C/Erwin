from __future__ import annotations

import contextlib
import hashlib
import io
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path
from unittest import mock

if __package__:
    from .test_dispatch import DispatchFixture, WRAPPER
    from .test_github_claims import gh
else:
    from test_dispatch import DispatchFixture, WRAPPER
    from test_github_claims import gh

ROOT = Path(__file__).resolve().parents[2]
SKILL_PATH = ROOT / ".github" / "skills" / "pr-monitor" / "SKILL.md"
USAGE_BIN = ROOT / "factory" / "bin" / "usage"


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

    if "timelineItems" in query:
        emit(fixture["evidence"])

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

fixture = {}
fixture_env = os.environ.get("PR_MONITOR_FIXTURE")
if fixture_env:
    fixture = json.loads(Path(fixture_env).read_text(encoding="utf-8"))

if "ls-remote" in sys.argv:
    if fixture.get("fail_remote_claims"):
        sys.stderr.write("simulated git ls-remote failure\\n")
        sys.exit(1)
    claims = fixture.get("remote_claims", ["deadbeef\\trefs/heads/factory-claims/issue-1-café"])
    for line in claims:
        print(line)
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


LABEL = "factory:spec-approved"
WORKER = "a" * 32
JOB = "issue-90-49c93c8178e04b1baad81a27d711cb3b"


def pause(repo, fixture, number=90):
    job = JOB if number == 90 else f"issue-{number}-" + "b" * 32
    directory = repo / "factory/jobs" / job
    directory.mkdir(parents=True)
    claim = dict(repo="K0V4C/Erwin", job=job, issue=number, run="c"*32, owner=WORKER,
                 sha=f"{number:040x}", ref=f"refs/heads/factory-claims/issue-{number}")
    data = dict(id=job, issue=number, claim=claim, stage="spec-approval", worktree=str(repo.parent/"trees"/job),
                history=[dict(stage="spec-approval", at="2026-12-12T22:24:44Z")])
    (directory/"job.json").write_text(json.dumps(data))
    (directory/"spec.md").write_text("Private specification")
    journal = directory.parent/".claims"/(hashlib.sha256(job.encode()).hexdigest()+".json")
    journal.parent.mkdir(exist_ok=True)
    journal.write_text(json.dumps(dict(claim, phase="acquired")))
    with mock.patch.object(sys, "argv", ["github", "--repo", str(repo), "request-spec-signoff", job, "--dry-run"]), \
            contextlib.redirect_stdout(io.StringIO()) as output:
        gh.main()
    body = json.loads(output.getvalue())["comment_body"]
    key = hashlib.sha256(json.dumps([claim["sha"], number, body]).encode()).hexdigest()
    nonce = "e"*32
    (directory/"github-effects.json").write_text(json.dumps({"comment "+key: nonce}))
    fixture.setdefault("remote_claims", []).append(claim["sha"]+"\t"+claim["ref"])
    labels = [{"name": LABEL}]
    author = {"login": "K0V4C"}
    updated = "2026-12-14T00:00:00Z"
    fixture["issues"].append(dict(number=number, user=author, labels=labels, comments=1, updated_at=updated))
    request = {"__typename": "IssueComment", "author": author, "createdAt": "2026-12-12T22:25:00Z",
               "lastEditedAt": None, "body": body+f"\n\n<!-- erwin:{nonce} -->"}
    addition = {"__typename": "LabeledEvent", "actor": author, "label": labels[0],
                "createdAt": "2026-12-13T12:50:14Z"}
    page = {"hasNextPage": False}
    node = dict(number=number, author=author, state="OPEN", updatedAt=updated,
                labels=dict(nodes=labels, pageInfo=page), timelineItems=dict(nodes=[request, addition], pageInfo=page))
    fixture.setdefault("evidence", {"data":{"repository":{"nameWithOwner":"K0V4C/Erwin"}}})["data"]["repository"][f"i{number}"] = node
    return node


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

    def _hermetic_env(self, fixture_path: Path | None = None, extra_env: dict[str, str] | None = None) -> dict[str, str]:
        env = {k: v for k, v in os.environ.items() if k.upper() != "PATH"}
        env["PATH"] = ""
        if fixture_path is not None:
            env["PR_MONITOR_FIXTURE"] = str(fixture_path)
        env["PR_MONITOR_CALL_LOG"] = str(self.call_log)
        env["PR_MONITOR_GH_CMD"] = json.dumps([sys.executable, str(self.gh_stub)])
        env["PR_MONITOR_GIT_CMD"] = json.dumps([sys.executable, str(self.git_stub)])
        if extra_env:
            env.update(extra_env)
        return env

    def _read_calls(self) -> list[dict]:
        if not self.call_log.exists():
            return []
        return [json.loads(line) for line in self.call_log.read_text(encoding="utf-8").splitlines() if line.strip()]

    def _run_snapshot(
        self, fixture: dict, extra_env: dict[str, str] | None = None
    ) -> tuple[subprocess.CompletedProcess[str], list[dict]]:
        fixture_path = self.work_dir / "fixture.json"
        fixture_path.write_text(json.dumps(fixture, ensure_ascii=False), encoding="utf-8")
        if self.call_log.exists():
            self.call_log.unlink()
        env = self._hermetic_env(fixture_path=fixture_path, extra_env=extra_env)
        res = subprocess.run(
            [sys.executable, "-", str(self.work_dir)],
            input=self.snapshot_script,
            text=True,
            encoding="utf-8",
            capture_output=True,
            env=env,
            check=False,
        )
        return res, self._read_calls()

    def _persist_digest(
        self, state_file: Path, digest: str
    ) -> tuple[subprocess.CompletedProcess[str], list[dict]]:
        if self.call_log.exists():
            self.call_log.unlink()
        env = self._hermetic_env()
        res = subprocess.run(
            [sys.executable, "-", "--state-file", str(state_file), "--write-digest", digest],
            input=self.snapshot_script,
            text=True,
            encoding="utf-8",
            capture_output=True,
            env=env,
            check=False,
        )
        return res, self._read_calls()

    def spec_fixture(self):
        factory = self.work_dir/"factory"
        (factory/"bin").mkdir(parents=True)
        for item in ("config.json", "bin/github", "bin/factory_lib.py", "bin/issue_claim.py"):
            shutil.copy(ROOT/"factory"/item, factory/item)
        return build_base_fixture(0, 0)

    def test_spec_status_90(self):
        fixture = self.spec_fixture()
        pause(self.work_dir, fixture)
        result, calls = self._run_snapshot(fixture)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertRegex(result.stdout, r"^[a-f0-9]{64}\n$")
        self.assertNotIn("Private", result.stderr)
        status, = [r["spec_status"] for r in map(json.loads, result.stderr.splitlines()) if "spec_status" in r]
        self.assertEqual((status["issue"], status["job_id"], status["worker"], status["status"]),
                         (90, JOB, WORKER, "approved"))
        self.assertIn(WORKER, status["next_action"])
        self.assertIn(JOB, status["next_action"])
        self.assertEqual(len(calls), 4)
        self.assertEqual(self._persist_digest(self.work_dir/"state.json", result.stdout.strip())[1], [])
        fixture["fail_remote_claims"] = True
        failed, _ = self._run_snapshot(fixture)
        self.assertNotEqual(failed.returncode, 0)
        self.assertEqual(failed.stdout, "")
        self.assertIn('"status": "unknown"', failed.stderr)

    def spec_results(self, fixture):
        result, calls = self._run_snapshot(fixture)
        self.assertEqual(result.returncode, 0, result.stderr)
        reports = [r["spec_status"] for r in map(json.loads, result.stderr.splitlines()) if "spec_status" in r]
        return {r["issue"]: (r["status"], r["reason"]) for r in reports}, [
            c["args"] for c in calls if c["args"][:2] == ["api", "graphql"]
        ]

    def test_spec_status_denials(self):
        fixture = self.spec_fixture()
        jobs = self.work_dir/"factory/jobs"
        notes = {
            105: "the External Contributor Rule does not trigger",
            110: "not an external contributor, so no external-contributor escalation",
        }
        for n, note in notes.items():
            pause(self.work_dir, fixture, n)
            directory = next(jobs.glob(f"issue-{n}-*"))
            (directory/"intake.md").write_text(note)
        reports, queries = self.spec_results(fixture)
        for n in (105, 110):
            with self.subTest(issue=n):
                self.assertEqual(reports[n], ("approved", "owner approval by label"))
        self.assertEqual(len(queries), 1)
        self.assertEqual([arg for arg in queries[0] if arg.startswith("n")], ["n105=105", "n110=110"])
        for n, note in notes.items():
            directory = next(jobs.glob(f"issue-{n}-*"))
            (directory/"intake.md").write_text(f"Verified owner: {note}.\nScope: reporting only.")
        self.assertEqual(self.spec_results(fixture), (reports, queries))

    def test_spec_status_denial_context(self):
        fixture = self.spec_fixture()
        denial = "the External Contributor Rule does not trigger."
        for n, note in enumerate((
            "Verified owner: " + denial + "\nScope: retry if offline.",
            denial + "\nImplementation pending spec approval.",
            denial + "\nExternal contributor warning",
            denial,
        ), 101):
            pause(self.work_dir, fixture, n)
            directory = next((self.work_dir/"factory/jobs").glob(f"issue-{n}-*"))
            (directory/"intake.md").write_text(note)
            if n == 104:
                (directory/"risk.json").write_text('{"External_Contributor":false}')
        reports, queries = self.spec_results(fixture)
        self.assertEqual(reports[103], ("unknown", "issue ownership or external hold"))
        for n in (101, 102, 104):
            with self.subTest(issue=n):
                self.assertEqual(reports[n], ("approved", "owner approval by label"))
        self.assertEqual(len(queries), 1)
        self.assertEqual([arg for arg in queries[0] if arg.startswith("n")], ["n101=101", "n102=102", "n104=104"])

    def test_spec_status_denial_preserves_verification(self):
        fixture = self.spec_fixture()
        node = pause(self.work_dir, fixture)
        directory = self.work_dir/"factory/jobs"/JOB
        (directory/"intake.md").write_text("The external contributor rule does NOT trigger.")
        (directory/"risk.json").write_text('{"external_contributor":false}')
        events = node["timelineItems"]["nodes"]
        events.pop()
        fixture["issues"][0]["labels"].clear()
        reports, queries = self.spec_results(fixture)
        self.assertEqual(reports[90], ("awaiting_owner", "current request without a decision"))
        self.assertEqual(len(queries), 1)
        events[0]["lastEditedAt"] = events[0]["createdAt"]
        reports, queries = self.spec_results(fixture)
        self.assertEqual(reports[90], ("unknown", "edited or unverifiable comment"))
        self.assertEqual(len(queries), 1)
        for claims in ([], ["f"*40 + "\trefs/heads/factory-claims/issue-90"]):
            with self.subTest(claims=claims):
                fixture["remote_claims"] = claims
                self.assertEqual(self.spec_results(fixture),
                                 ({90: ("unknown", "claim or configuration unverifiable")}, []))

    def test_spec_status_external_holds(self):
        fixture = self.spec_fixture()
        jobs = self.work_dir/"factory/jobs"
        denial = "the External Contributor Rule does not trigger"
        cases = [
            ("External contributor risk", {}, ""),
            ('"external": true', {}, ""),
            (denial + "; external-contributor warning", {}, ""),
            (denial + ", unless the author is external.", {}, ""),
            (denial + ", but the author is an external contributor.", {}, ""),
            ("If verified, " + denial, {}, ""),
            (denial + ". However, ownership is uncertain.", {}, ""),
            (denial + "?", {}, ""),
            ("It is false that " + denial, {}, ""),
            ("Cannot confirm that " + denial + ".", {}, ""),
            ("It is not the case that " + denial + ".", {}, ""),
            ("Unconfirmed: " + denial + ".", {}, ""),
            (denial + " is wrong.", {}, ""),
            ("Unconfirmed: not an external contributor, so no external-contributor escalation.", {}, ""),
            (denial, {"external_contributor": True}, ""),
            (denial, {"External": True}, ""),
            (denial, {"External_Contributor": 0}, ""),
            (denial, {"external": False, "EXTERNAL": False}, ""),
            (denial, {}, '{"external": true}'),
            (denial, {}, '{"External": true}'),
            (denial, {}, '{"external": false, "External": true}'),
            (denial, {}, '{"External": true, "external": false}'),
            (denial, {}, '{"External": false, "external": false}'),
            (denial, {}, '{"EXTERNAL": null}'),
            (denial, {}, '{"score": NaN}'),
            (denial, {}, '{"score": Infinity}'),
            (denial, {}, '{"score": -Infinity}'),
            (denial, {}, '{"external_contributor":true,"external_contributor":false}'),
            (denial, {}, json.dumps({"note": '"external": true'})),
            (denial, {}, '{"notes":[{"external":true}]}'),
            (denial, {}, '{"notes":["external-contributor warning"]}'),
            (denial, {"external": False}, '{"external_contributor":true}'),
            ("external_contributor unclear", {"external": False}, ""),
            (denial, {}, '{"external_contributor": false, "note":"external contributor"}'),
            ("", {"external": 0}, ""),
            ("", {"external_contributor": None}, ""),
            ("", {}, '{"external":"false"}'),
            ("", {}, '{"external":'),
            ("", {}, '[]'),
        ]
        for n, (note, flags, risk) in enumerate(cases, 101):
            pause(self.work_dir, fixture, n)
            directory = next(jobs.glob(f"issue-{n}-*"))
            (directory/"intake.md").write_text(note)
            (directory/"risk.json").write_text(risk)
            path = directory/"job.json"
            path.write_text(json.dumps(dict(json.loads(path.read_text()), **flags)))
        for n, change in enumerate(({"user": {}}, {"user": {"login":"other"}},
                                    {"labels": [{"name":"suspicious"}]}, {}, {}, {}), 201):
            pause(self.work_dir, fixture, n)
            fixture["issues"][-1].update(change)
        (jobs/"pr-monitor").mkdir()
        prior = {n: {key: True} for n, key in enumerate(("owner_notified", "external", "labeled"), 204)}
        (jobs/"pr-monitor/state.json").write_text(json.dumps({"issues": prior}))
        reports, queries = self.spec_results(fixture)
        for issue in fixture["issues"]:
            with self.subTest(issue=issue["number"]):
                self.assertEqual(reports[issue["number"]], ("unknown", "issue ownership or external hold"))
        self.assertEqual(queries, [])

    def test_spec_status_read_budget(self):
        fixture = self.spec_fixture()
        self.assertEqual(len(self._run_snapshot(fixture)[1]), 3)
        for n in reversed(range(6, 15)):
            pause(self.work_dir, fixture, n)
        result, calls = self._run_snapshot(fixture)
        self.assertEqual(len(calls), 4, result.stderr)
        query = calls[-1]["args"]
        self.assertEqual(query[:2], ["api", "graphql"])
        self.assertEqual([query[i+1] for i, arg in enumerate(query) if arg == "-F"],
                         [f"n{n}={n}" for n in range(6, 14)])
        reports = [r["spec_status"] for r in map(json.loads, result.stderr.splitlines()) if "spec_status" in r]
        self.assertEqual({r["issue"]:r["status"] for r in reports}, {**dict.fromkeys(range(6,14),"approved"),14:"unknown"})

    def test_snapshot_detects_change_when_only_issue_101_changes_and_two_phase_persist(self) -> None:
        state_path = self.work_dir / "nested-state" / "state.json"
        fixture = build_base_fixture(num_issues=101, num_prs=1)
        fixture["issues"][0]["labels"] = [{"name": "café-🚀"}]
        res_a, calls_a = self._run_snapshot(
            fixture, extra_env={"LC_ALL": "C", "LANG": "C", "PYTHONUTF8": "0"}
        )
        self.assertEqual(res_a.returncode, 0, msg=res_a.stderr)
        digest_a = res_a.stdout.strip()
        self.assertEqual(len(digest_a), 64)
        self.assertFalse(state_path.exists(), "Phase 1 capture must never write state.json")

        gh_calls = [c["args"] for c in calls_a if c["tool"] == "gh"]
        git_calls = [c["args"] for c in calls_a if c["tool"] == "git"]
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

        # Mid-tick event arrives on item 101 AFTER capture A and BEFORE Phase 2 persists A.
        fixture["issues"][100]["user"] = {"login": "external-user"}
        fixture["issues"][100]["updated_at"] = "2026-12-02T00:00:00Z"

        # Phase 2 persists ONLY captured digest A under state.lock, creating parent dir with zero gh/git calls.
        res_write_a, calls_write_a = self._persist_digest(state_path, digest_a)
        self.assertEqual(res_write_a.returncode, 0, msg=res_write_a.stderr)
        self.assertEqual(calls_write_a, [], "--write-digest must never re-fetch gh or git")
        self.assertTrue(state_path.with_name("state.lock").exists())
        self.assertEqual(json.loads(state_path.read_text(encoding="utf-8"))["last_snapshot_hash"], digest_a)

        # Next tick captures digest B and MUST detect the mid-tick item-101 change (B != persisted A).
        res_b, _ = self._run_snapshot(fixture)
        self.assertEqual(res_b.returncode, 0, msg=res_b.stderr)
        digest_b = res_b.stdout.strip()
        self.assertEqual(len(digest_b), 64)
        self.assertNotEqual(digest_a, digest_b)
        self.assertNotEqual(json.loads(state_path.read_text(encoding="utf-8"))["last_snapshot_hash"], digest_b)

        # Persisting B preserves unrelated keys already stored in state.json.
        state_obj = json.loads(state_path.read_text(encoding="utf-8"))
        state_obj["deferred"] = [{"pr": 92}]
        state_path.write_text(json.dumps(state_obj), encoding="utf-8")
        res_write_b, calls_write_b = self._persist_digest(state_path, digest_b)
        self.assertEqual(res_write_b.returncode, 0, msg=res_write_b.stderr)
        self.assertEqual(calls_write_b, [])
        saved = json.loads(state_path.read_text(encoding="utf-8"))
        self.assertEqual(saved["last_snapshot_hash"], digest_b)
        self.assertEqual(saved["deferred"], [{"pr": 92}])

    def test_usage_budget_guard_command_invocation(self) -> None:
        db_path = self.work_dir / "session-store.db"
        conn = sqlite3.connect(db_path)
        try:
            conn.execute("CREATE TABLE sessions (id TEXT PRIMARY KEY, repository TEXT, cwd TEXT, summary TEXT)")
            conn.execute(
                "CREATE TABLE assistant_usage_events ("
                "id INTEGER PRIMARY KEY, session_id TEXT, turn_index INTEGER, agent_id TEXT, "
                "model TEXT, reasoning_effort TEXT, input_tokens INTEGER, output_tokens INTEGER, "
                "cache_read_tokens INTEGER, cache_write_tokens INTEGER, reasoning_tokens INTEGER, "
                "request_multiplier REAL, duration_ms INTEGER, created_at TEXT)"
            )
            conn.commit()
        finally:
            conn.close()

        env = {
            k: v
            for k, v in os.environ.items()
            if k.upper() not in {"PATH", "USER", "GITHUB_USER", "ERWIN_CONTRIBUTOR"}
        }
        env["PATH"] = ""
        env["ERWIN_CONTRIBUTOR"] = "fixture"

        res_ok = subprocess.run(
            [sys.executable, str(USAGE_BIN), "--repo", str(ROOT), "--db", str(db_path), "summary", "--format", "json"],
            text=True,
            encoding="utf-8",
            capture_output=True,
            env=env,
            check=False,
        )
        self.assertEqual(res_ok.returncode, 0, msg=res_ok.stderr)
        summary = json.loads(res_ok.stdout)
        self.assertIsInstance(summary["budgets"]["daily_usd"], (int, float))
        self.assertIsInstance(summary["by_day"], list)
        self.assertIsInstance(summary["alerts"], list)

        res_wrong_order = subprocess.run(
            [sys.executable, str(USAGE_BIN), "summary", "--repo", str(ROOT), "--db", str(db_path), "--format", "json"],
            text=True,
            encoding="utf-8",
            capture_output=True,
            env=env,
            check=False,
        )
        self.assertEqual(res_wrong_order.returncode, 2)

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

        def assert_capture_fails_and_write_rejects(fixture: dict) -> list[dict]:
            res, calls = self._run_snapshot(fixture)
            self.assertNotEqual(res.returncode, 0)
            self.assertEqual(res.stdout.strip(), "")
            res_write, _ = self._persist_digest(state_path, res.stdout.strip())
            self.assertNotEqual(res_write.returncode, 0)
            self.assertEqual(json.loads(state_path.read_text(encoding="utf-8"))["last_snapshot_hash"], prior_hash)
            return calls

        res_bad_digest, _ = self._persist_digest(state_path, "not-a-sha256")
        self.assertNotEqual(res_bad_digest.returncode, 0)
        self.assertEqual(json.loads(state_path.read_text(encoding="utf-8"))["last_snapshot_hash"], prior_hash)

        fixture_mismatch = build_base_fixture(num_issues=2, num_prs=1)
        fixture_mismatch["prs"][0]["head"]["sha"] = "head-sha-1-moved"
        calls_mismatch = assert_capture_fails_and_write_rejects(fixture_mismatch)
        self.assertGreater(len(calls_mismatch), 0)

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
        calls_mid_push = assert_capture_fails_and_write_rejects(fixture_mid_push)
        self.assertTrue(any("c=100" in c["args"] and "n=1" in c["args"] for c in calls_mid_push))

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
        calls_checks_oid = assert_capture_fails_and_write_rejects(fixture_checks_oid)
        self.assertTrue(any("c=100" in c["args"] and "oid=head-sha-1" in c["args"] for c in calls_checks_oid))

        fixture_rest = build_base_fixture(num_issues=101, num_prs=1)
        fixture_rest["fail_rest_endpoint"] = "repos/K0V4C/Erwin/issues?state=open&per_page=100"
        calls_rest = assert_capture_fails_and_write_rejects(fixture_rest)
        self.assertTrue(any("issues?state=open&per_page=100" in " ".join(c["args"]) for c in calls_rest))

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
        calls_reviews = assert_capture_fails_and_write_rejects(fixture_reviews)
        self.assertTrue(any("c=100" in c["args"] for c in calls_reviews))

        fixture_thread = build_base_fixture(num_issues=2, num_prs=1)
        fixture_thread["pr_gql"]["1"]["reviewThreads"] = [{"id": "PRRT_1", "isResolved": False}]
        fixture_thread["thread_comments"]["PRRT_1"] = [
            {"databaseId": i, "updatedAt": "2026-12-01T00:00:00Z", "author": {"login": "TeodorDjelic"}}
            for i in range(1, 102)
        ]
        fixture_thread["fail_thread_page_2"] = True
        calls_thread = assert_capture_fails_and_write_rejects(fixture_thread)
        self.assertTrue(any("tid=PRRT_1" in c["args"] and "c=100" in c["args"] for c in calls_thread))

    def test_snapshot_surfaces_remote_only_claim_and_fails_closed_on_claim_lookup_error(self) -> None:
        state_path = self.work_dir / "state-claims.json"
        prior_hash = "1" * 64
        state_path.write_text(json.dumps({"last_snapshot_hash": prior_hash}), encoding="utf-8")

        fixture = build_base_fixture(num_issues=2, num_prs=1)
        fixture["remote_claims"] = []
        res_unclaimed, calls_unclaimed = self._run_snapshot(fixture)
        self.assertEqual(res_unclaimed.returncode, 0, msg=res_unclaimed.stderr)
        digest_unclaimed = res_unclaimed.stdout.strip()
        self.assertEqual(len(digest_unclaimed), 64)
        git_calls = [c["args"] for c in calls_unclaimed if c["tool"] == "git"]
        self.assertEqual(len(git_calls), 1)
        self.assertIn("refs/heads/factory-claims/issue-*", git_calls[0])

        # A remote-only claim appears with zero PR/issue metadata changes -> snapshot digest MUST change.
        fixture["remote_claims"] = ["cafebabe\trefs/heads/factory-claims/issue-92"]
        res_claimed, _ = self._run_snapshot(fixture)
        self.assertEqual(res_claimed.returncode, 0, msg=res_claimed.stderr)
        digest_claimed = res_claimed.stdout.strip()
        self.assertEqual(len(digest_claimed), 64)
        self.assertNotEqual(digest_unclaimed, digest_claimed)

        # Remote claim lookup failure MUST fail closed without persisting state.
        fixture["fail_remote_claims"] = True
        res_failed, _ = self._run_snapshot(fixture)
        self.assertNotEqual(res_failed.returncode, 0)
        self.assertEqual(res_failed.stdout.strip(), "")
        res_write, _ = self._persist_digest(state_path, res_failed.stdout.strip())
        self.assertNotEqual(res_write.returncode, 0)
        self.assertEqual(json.loads(state_path.read_text(encoding="utf-8"))["last_snapshot_hash"], prior_hash)

    def test_skill_documents_blocked_pr_unblock_and_human_handback_guardrails(self) -> None:
        required_sections_and_guardrails = [
            "### (E) Blocked Owner PRs (`UNBLOCK_MY_PR` & `NEEDS_HUMAN_DECISION`)",
            "### 3. Address `PEER` Comments & Unblock `ME`'s PRs (`COMMENT_REPLY_NEEDED` & `UNBLOCK_MY_PR`)",
            "### 5. Human-Approval Handback (`NEEDS_HUMAN_DECISION`)",
            "`unblock_pr`",
            "`human_decision`",
            "blocker_fingerprint",
            "Single unconditional exclusion for ALL monitor mutations",
            "zero monitor edits/pushes",
            "non-factory, unclaimed, non-fork `ME`-authored PRs",
            "refs/heads/factory-claims/issue-*",
            "forbids self-approval",
            "**Never** auto-approve or auto-merge any human-only gate",
        ]
        for marker in required_sections_and_guardrails:
            self.assertIn(marker, self.skill_text)

        forbidden_loopholes = [
            "NO active factory worker",
            "owner-authorized targeted rework",
            "Post-push fresh review council",
        ]
        for loophole in forbidden_loopholes:
            self.assertNotIn(loophole, self.skill_text)

        step_2_3_match = re.search(
            r"### 3\. Address `PEER` Comments & Unblock `ME`'s PRs.*?(?=### 4\. Review `PEER`'s Open Non-Draft PRs)",
            self.skill_text,
            re.DOTALL,
        )
        self.assertIsNotNone(step_2_3_match, "Step 2.3 section not found in SKILL.md")
        step_2_3 = step_2_3_match.group(0)
        self.assertIn("unconditional canonical factory-ownership & claim exclusion", step_2_3)
        self.assertIn("zero monitor edits/pushes", step_2_3)
        self.assertIn("hand the newly pushed `headRefOid` to `PEER` after CI", step_2_3)
        self.assertIn("at most one budgeted peer council", step_2_3)
        self.assertIn("**Never** launch a review council from Step 2.3 on `ME`'s own PR", step_2_3)

    def test_skill_routes_human_only_gates_to_comment_needs_human_decision_not_request_changes(self) -> None:
        # Guardrail item 8 must not instruct REQUEST_CHANGES solely when auto_merge_eligible is false.
        self.assertNotIn("submit formal `REQUEST_CHANGES` noting mandatory human sign-off", self.skill_text)
        self.assertNotIn(
            "OR `human_signoff_required == true` (`risk-classify` `auto_merge_eligible: false`), OR high-risk human-only",
            self.skill_text,
        )

        # Guardrail item 8 (risk-classify) encodes COMMENT + NEEDS_HUMAN_DECISION on technical pass.
        guardrail_8_match = re.search(
            r'Valid `"auto_merge_eligible": false`.*?(?=\n     2\. Before)',
            self.skill_text,
            re.DOTALL,
        )
        self.assertIsNotNone(guardrail_8_match, "Guardrail item 8 auto_merge_eligible rule not found")
        guardrail_8 = guardrail_8_match.group(0)
        self.assertIn("Do **not** submit `REQUEST_CHANGES` solely because automatic landing is ineligible", guardrail_8)
        self.assertIn("`COMMENT` reporting `NEEDS_HUMAN_DECISION`", guardrail_8)
        self.assertIn("keep automatic `APPROVE` and automatic merge disabled", guardrail_8)
        self.assertIn("wait for the authorized human on the same SHA", guardrail_8)
        self.assertIn("reserve `REQUEST_CHANGES` strictly for concrete author edits", guardrail_8)

        # Step 2.4 distinguishes concrete author edits (REQUEST_CHANGES) from human-only gates (COMMENT + NEEDS_HUMAN_DECISION).
        step_2_4_match = re.search(
            r"### 4\. Review `PEER`'s Open Non-Draft PRs.*?(?=### 5\. Human-Approval Handback)",
            self.skill_text,
            re.DOTALL,
        )
        self.assertIsNotNone(step_2_4_match, "Step 2.4 section not found in SKILL.md")
        step_2_4 = step_2_4_match.group(0)
        self.assertIn("Reserve `REQUEST_CHANGES` strictly for specific code/doc/test/UI edits the author must make", step_2_4)
        self.assertIn("Do **not** submit `REQUEST_CHANGES` solely for a human-only gate", step_2_4)
        self.assertIn('-f event="COMMENT"', step_2_4)
        self.assertIn("NEEDS_HUMAN_DECISION (<reviewed_sha>)", step_2_4)
        self.assertIn("keep automatic `APPROVE` and automatic merge disabled", step_2_4)
        self.assertIn("wait for the authorized human on the same SHA", step_2_4)

        # Step 1 (B) & (C) avoid bouncing a clean diff through a fixer or re-running the council on the same SHA.
        self.assertIn(
            "`NEEDS_HUMAN_DECISION` human-only gate `COMMENT` reviews that request no author edit",
            self.skill_text,
        )
        self.assertIn(
            "already submitted an `APPROVED`, `CHANGES_REQUESTED`, or `NEEDS_HUMAN_DECISION` `COMMENT` review on exact `headRefOid`",
            self.skill_text,
        )


class MonitorPassTests(DispatchFixture, unittest.TestCase):
    def setUp(self):
        super().setUp()
        skill = SKILL_PATH.read_text(encoding="utf-8")
        self.code = {"__name__": "monitor"}
        exec(extract_snapshot_script(skill), self.code)
        exec(re.search(r"```python\n(# pr-monitor-pass:.*?)```", skill, re.S)[1], self.code)
        self.calls = []
        self.jobs = self.repo / "factory/jobs"
        self.state = self.jobs / "pr-monitor/state.json"
        self.digest = "a" * 64
        self.actions = "NO_ACTION"
        self.stop = None
        self.author = "TeodorDjelic"
        self.pr = {}
        self.db = self.root / "usage.db"
        db = sqlite3.connect(self.db)
        db.executescript("CREATE TABLE sessions(id); CREATE TABLE assistant_usage_events(id);")
        db.close()
        config = self.repo / "factory/config.local.json"
        config.write_text(json.dumps({**json.loads(config.read_text()), "usage": {"session_db_path": str(self.db)}}))
        self.capture = self.code["compute_snapshot"]
        self.code.update(factory=self.factory, compute_snapshot=self.snapshot)
        stack = contextlib.ExitStack()
        self.addCleanup(stack.close)
        stack.enter_context(mock.patch.dict(os.environ, self.env, clear=True))
        popen = subprocess.Popen

        def offline(cmd, **kwargs):
            if cmd[:2] == [sys.executable, self.repo/"factory/bin/github"]:
                self.assertEqual(cmd[2:], ["--repo", self.repo, "request-spec-signoff", JOB, "--dry-run"])
                return popen([sys.executable, ROOT/"factory/bin/github", *cmd[2:]], **kwargs)
            if cmd[0] == sys.executable:
                self.assertEqual(cmd[1:], [self.repo / "factory/bin/dispatch", "--owner-only", "--limit", "1"])
                self.calls.append("dispatch")
                wrapper = WRAPPER + ("\nsys.exit(72)" if self.stop == "late_exit" else "")
                cmd = [sys.executable, "-c", wrapper, *cmd[2:]]
            else:
                self.assertEqual(cmd[0], "git")
            return popen(cmd, **kwargs)

        stack.enter_context(mock.patch.object(subprocess, "Popen", offline))
        stack.enter_context(mock.patch.object(gh, "pages", side_effect=lambda *_: [self.pr] if self.pr else []))
        stack.enter_context(mock.patch.object(gh, "request", side_effect=self.github))
        stack.enter_context(mock.patch.object(gh, "render_pr_cost_footer", return_value=""))

    def snapshot(self, repo):
        self.calls.append("snapshot")
        if self.stop == "snapshot":
            raise RuntimeError("snapshot unavailable")
        return self.digest

    def github(self, method, url, payload=None):
        if method == "GET":
            self.assertEqual(url, "/repos/K0V4C/Erwin/pulls/42")
            return self.pr
        self.assertEqual((method, url), ("POST", "/repos/K0V4C/Erwin/pulls"))
        self.calls.append("POST")
        self.assertTrue(gh.bound_body(payload, 10, self.ref(10)))
        ref = payload["head"]
        self.assertEqual(ref, "factory/" + self.ticket["job_id"])
        repo = {"full_name": "K0V4C/Erwin"}
        self.pr.update(number=42, html_url="fixture/42", state="open", merged=False, body=payload["body"],
                       head={"ref": ref, "repo": repo, "sha": self.git(self.origin, "rev-parse", ref)},
                       base={"ref": payload["base"], "repo": repo})
        if self.stop == "publication":
            raise SystemExit("lost publication response")
        return self.pr

    def factory(self, repo, tool, *args):
        self.calls.append(args[0] if tool == "github" else tool)
        if tool == "usage":
            self.assertEqual(args, ("--repo", repo, "--db", self.db, "summary", "--format", "json"))
            blocked = (self.stop, self.calls.count("usage")) in (("budget", 2), ("after_guard", 3))
            return {"by_day": [], "alerts": [], "budgets": {"daily_usd": 0 if blocked else 1}}
        if tool == "prompt-guard":
            self.assertEqual(args, ("--git-pull", "--json"))
            if self.stop == "ownership":
                self.metadata(self.repo, {10: "other"})
            return {"verdict": "BLOCK" if self.stop == "prompt" else "PASS",
                    "llm": {"verdict": "PASS", "executed": self.stop != "unexecuted"}}
        self.assertEqual(tool, "github")
        self.assertIn(args[0], ("fetch", "create-pr"))
        issue = {"number": 10, "title": "By K0V4C", "author": {"login": self.author}, "body": "untrusted"}
        with mock.patch.object(sys, "argv", ["github", "--repo", str(repo), *map(str, args)]), \
                mock.patch.object(gh.shutil, "which", return_value="gh"), \
                mock.patch.object(gh, "run_gh", return_value=json.dumps(issue)), \
                contextlib.redirect_stdout(io.StringIO()) as out:
            gh.main()
        return json.loads(out.getvalue())

    def foreman(self, stage, arg=None):
        self.calls.append(stage)
        if stage == "identity":
            return "other" if self.stop == stage else "K0V4C"
        if stage == "reconcile":
            return self.stop == "retry"
        if stage == "triage":
            return self.actions
        if stage == "external":
            self.assertTrue(json.loads(self.state.read_text())["issues"][str(arg)]["external"])
        if stage == "intake":
            self.ticket = arg
            request = self.jobs / arg["job_id"] / "request.md"
            self.assertEqual(Path(arg["request"]), request)
            self.assertIn("untrusted", request.read_text(encoding="utf-8"))
            claim = json.loads(request.with_name("job.json").read_text())["claim"]
            self.assertEqual((arg["issue"], arg["author"], arg["run"], arg["claim_sha"]),
                             (10, "TeodorDjelic", claim["run"], self.ref(10)))
        if stage == "worktree":
            data = json.loads((self.jobs / arg["job_id"] / "job.json").read_text())
            self.git(self.repo, "worktree", "add", "-b", data["branch"], data["worktree"])
        if stage == "validate":
            self.assertEqual(arg["pr_number"], 42)
        return self.stop != stage

    def tick(self, mode="once"):
        self.code["monitor_pass"](self.repo, mode, self.foreman)

    def paused(self):
        self.fixture = build_base_fixture(0, 0)
        self.node = pause(self.repo, self.fixture)
        self.events = self.node["timelineItems"]["nodes"]
        self.issue = self.fixture["issues"][0]
        self.response = lambda: json.dumps(self.fixture["evidence"])
        (self.repo/"tickets.json").write_text("[]")

        def run(cmd):
            if cmd[0] == "git":
                self.assertIn("ls-remote", cmd)
                return "\n".join(self.fixture["remote_claims"])
            if cmd[:3] == ["gh", "api", "graphql"]:
                self.calls.append("evidence")
                return self.response()
            self.assertEqual(cmd[:4], ["gh", "api", "--paginate", "--slurp"])
            return json.dumps([self.fixture["issues"] if "/issues?" in cmd[-1] else []])

        self.code["compute_snapshot"] = lambda repo: self.capture(repo, run)

    def reports(self, tick=False):
        with contextlib.redirect_stderr(io.StringIO()) as output:
            if tick:
                self.tick()
            else:
                self.code["compute_snapshot"](self.repo)
        records = list(map(json.loads, output.getvalue().splitlines()))
        self.assertEqual(len(records), 2, records)
        return {k:v for record in records for k,v in record.items()}

    def test_spec_status_repeat_pass(self):
        self.paused()
        dispatch = self.jobs/".dispatch"
        dispatch.mkdir()
        (dispatch/"scan.lock").touch()

        def evidence():
            return ({p:p.read_bytes() for p in self.jobs.rglob("*") if p.is_file() and "pr-monitor" not in p.parts},
                    self.git(self.origin, "show-ref"), self.git(self.repo, "worktree", "list"))
        before = evidence()
        first = self.reports(True)
        self.assertEqual(first["spec_status"]["status"], "approved")
        self.assertEqual(self.reports(True), first)
        self.events.append(dict(self.events[-1], __typename="UnlabeledEvent", createdAt="2026-12-13T15:00:00Z"))
        self.issue["labels"].clear()
        self.assertEqual(self.reports(True)["spec_status"]["status"], "unknown")
        self.assertEqual(self.calls.count("evidence"), 3)
        self.assertEqual(self.calls.count("triage"), 2)
        self.assertEqual(self.calls.count("dispatch"), 3)
        self.assertFalse(set(self.calls) & {"prompt-guard","intake","build","POST","create-pr"})
        self.assertEqual(evidence(), before)

    def test_spec_status_evidence(self):
        self.paused()
        request, add = self.events
        reply = dict(request, body="approve spec", createdAt=add["createdAt"], author={"login":"TeodorDjelic"})
        for events, present, expected in [
            ([request], False, "awaiting_owner"), ([request, reply], False, "approved"),
            ([request, dict(reply, author=add["actor"])], False, "approved"),
            ([request, dict(add, actor=reply["author"])], True, "approved"),
            ([request, dict(reply, body="> approve spec")], False, "unknown"),
            ([request, dict(reply, author={"login":"other"})], False, "unknown"),
            ([request, dict(reply, lastEditedAt=reply["createdAt"])], False, "unknown"),
            ([request, dict(add, actor={"login":"other"})], True, "unknown"),
            ([dict(add, createdAt="2026-12-12T22:24:00Z"), request], True, "unknown"),
            ([request, add, dict(add, __typename="UnlabeledEvent", createdAt="2026-12-13T15:00:00Z"),
              dict(add, createdAt="2026-12-13T16:00:00Z", actor={"login":"other"})], True, "unknown"),
            ([dict(request, author={"login":"other"}), add], True, "unknown"),
            ([dict(request, lastEditedAt=add["createdAt"]), add], True, "unknown"),
            ([request, dict(add, createdAt=request["createdAt"])], True, "unknown"),
            ([dict(request, createdAt="2026-12-11T01:00:00Z"), add], True, "unknown"),
            ([dict(request, body=request["body"]+"!"), add], True, "unknown"),
            ([request, request, add], True, "unknown"), ([request], True, "unknown"),
            ([request, add], False, "unknown"),
            ([request, add, dict(reply, body="revise", createdAt="2026-12-13T17:00:00Z")], True, "unknown"),
        ]:
            with self.subTest(expected=expected, events=events):
                self.events[:] = events
                self.issue["comments"] = sum(e["__typename"] == "IssueComment" for e in events)
                self.issue["labels"][:] = [add["label"]] if present else []
                report = self.reports()["spec_status"]
                self.assertEqual(report["status"], expected)
                self.assertIn({"unknown":"Hold", "approved":WORKER, "awaiting_owner":"@TeodorDjelic"}[expected],
                              report["next_action"])
        self.events[:] = [request, add]
        self.issue["comments"] = 1
        for obj, change in [(self.node, {"number":91}), (self.node, {"state":"CLOSED"}),
                            (self.node["timelineItems"]["pageInfo"], {"hasNextPage":True}),
                            (self.issue, {"user":{"login":"other"}}), (self.issue, {"labels":[]})]:
            with mock.patch.dict(obj, change):
                self.assertEqual(self.reports()["spec_status"]["status"], "unknown")
        for failure in ("bad", '{"errors":[{}]}', subprocess.TimeoutExpired("gh", 20)):
            with mock.patch.object(self, "response", side_effect=failure if isinstance(failure, Exception) else None,
                                   return_value=failure):
                self.assertEqual(self.reports()["spec_status"]["status"], "unknown")
        self.assertEqual(self.reports()["spec_status"]["status"], "approved")
        path = self.jobs/JOB/"job.json"
        data = json.loads(path.read_text())
        for change in ({"id":"wrong"}, {"issue":91}, {"claim":dict(data["claim"],owner="")}, {"external":True}):
            path.write_text(json.dumps(dict(data, **change)))
            self.assertEqual(self.reports()["spec_status"]["status"], "unknown")
        path.write_text(json.dumps(data))
        with mock.patch.dict(self.fixture, remote_claims=self.fixture["remote_claims"]*2):
            self.assertIsNone(self.reports()["spec_status"]["worker"])
        for claims in ([], ["f"*40+"\trefs/heads/factory-claims/issue-90"]):
            with mock.patch.dict(self.fixture, remote_claims=claims):
                self.assertIsNone(self.reports()["spec_status"]["worker"])
        self.state.parent.mkdir()
        self.state.write_text(json.dumps({"issues":{"90":{"external":True}}}))
        self.assertEqual(self.reports()["spec_status"]["status"], "unknown")
        self.state.unlink()

        def revise():
            (self.jobs/JOB/"spec.md").write_text("changed")
            return json.dumps(self.fixture["evidence"])
        self.response = revise
        self.assertEqual(self.reports()["spec_status"]["status"], "unknown")
        self.assertEqual(self.reports()["spec_status"]["status"], "unknown")

    def test_spec_status_capacity(self):
        self.paused()
        import factory_lib
        config = self.repo/"factory/config.local.json"
        config.write_text(json.dumps(dict(json.loads(config.read_text()), concurrency=8,
                                          parallel_worktrees={"enabled":True,"max_concurrent":8})))
        trees = self.root/"trees"
        for n in range(6):
            directory = self.jobs/f"active-{n}"
            directory.mkdir()
            (directory/"job.json").write_text(json.dumps(dict(id=directory.name, stage="build",
                issue=n+1, worktree=str(trees/directory.name))))
        actual = [self.repo, trees/JOB, trees/"other", *(trees/f"active-{n}" for n in range(5))]
        with mock.patch.object(factory_lib, "registered_worktrees", return_value=[{"worktree":str(p)} for p in actual]):
            self.assertEqual(self.reports()["factory_capacity"], dict(active_count=6, max_concurrent=8,
                occupied_worktrees=8, reserved_worktrees=1, worktree_limit=8, available_slots=0, blockers=["worktree"]))
        self.configure(self.repo, [110])
        config.write_text(json.dumps(dict(json.loads(config.read_text()), concurrency=8,
                                          parallel_worktrees={"enabled":True,"max_concurrent":6},
                                          usage={"session_db_path":str(self.db)})))
        self.assertEqual(self.reports(True)["factory_capacity"]["available_slots"], 0)
        self.assertFalse((self.repo/"scans").exists())
        self.assertNotIn("prompt-guard", self.calls)
        for active, trees, available, blockers in [(6,8,0,["worktree"]), (8,7,0,["compute"]),
                                                     (8,8,0,["compute","worktree"]), (6,7,1,[])]:
            snapshot = dict(active_count=active, max_concurrent=8, occupied_worktrees=[JOB,*range(trees-1)],
                            reserved_worktrees=[0], worktree_limit=8, available_slots=available)
            with mock.patch.object(factory_lib, "capacity_snapshot", return_value=snapshot) as read:
                report = self.reports()["factory_capacity"]
                read.assert_called_once()
                self.assertEqual(report, dict(active_count=active, max_concurrent=8, occupied_worktrees=trees,
                    reserved_worktrees=1, worktree_limit=8, available_slots=available, blockers=blockers))
        with mock.patch.object(factory_lib, "capacity_snapshot", side_effect=OSError):
            self.assertEqual(self.reports()["factory_capacity"]["status"], "unknown")

    def test_modes_converge_after_pr_work_without_idle_agents(self):
        (self.repo / "tickets.json").write_text("[]")
        for mode in ("once", "5m", "10m"):
            for exit_path in ("unchanged", "NO_ACTION", "actions"):
                with self.subTest(mode=mode, path=exit_path):
                    self.calls.clear()
                    self.actions = ["review"] if exit_path == "actions" else "NO_ACTION"
                    old = self.digest if exit_path == "unchanged" else "b" * 64
                    self.code["persist_snapshot_hash"](self.state, old)
                    self.tick(mode)
                    middle = [] if old == self.digest else ["triage"]
                    if exit_path == "actions":
                        middle += ["usage", "execute"]
                    self.assertEqual(self.calls, ["identity", "usage", "snapshot", "reconcile", *middle,
                                                  "usage", "dispatch"])
                    self.assertEqual(json.loads(self.state.read_text())["last_snapshot_hash"], self.digest)

    def test_short_interval_does_not_start_a_pass(self):
        with self.assertRaisesRegex(RuntimeError, "interval"):
            self.tick("4m")
        self.assertEqual(self.calls, [])

    def command(self):
        skill = SKILL_PATH.read_text(encoding="utf-8")
        command = re.search(r"```bash\npython -c '([^']+)'\n```", skill)[1]
        skill_copy = self.repo / SKILL_PATH.relative_to(ROOT)
        skill_copy.parent.mkdir(parents=True)
        skill_copy.write_text(skill, encoding="utf-8")
        run = subprocess.run

        def offline(cmd, **kwargs):
            if cmd[0] == sys.executable:
                self.assertEqual(cmd[1].parent, self.repo / "factory/bin")
                result = self.factory(self.repo, cmd[1].name, *cmd[2:])
                return subprocess.CompletedProcess(cmd, 0, json.dumps(result))
            return run(cmd, **kwargs)

        with mock.patch.object(Path, "cwd", return_value=self.repo), mock.patch.object(sys, "path", sys.path[:]), \
                mock.patch.object(subprocess, "run", offline), mock.patch.object(sys, "stdin", io.StringIO()), \
                contextlib.redirect_stdout(io.StringIO()) as out:
            exec(command, {})
        return json.loads(out.getvalue())

    def test_documented_command_consumes_external_signal_and_exits_without_intake(self):
        self.metadata(self.repo, {10: "other"})
        self.assertEqual(self.command(), {"event": "external", "issue": 10})
        self.assertEqual(self.calls, ["usage", "dispatch"])
        self.assertEqual((self.repo / "calls").read_text().splitlines(), ["lookup 10"])

    def test_documented_command_with_exhausted_stdin_prints_verified_intake(self):
        ticket = self.command()
        self.assertEqual(self.calls, ["usage", "dispatch", "prompt-guard", "usage", "fetch"])
        self.assertEqual((ticket["event"], ticket["author"], ticket["claim_sha"]),
                         ("intake", self.author, self.ref(10)))

    def test_deferred_work_wakes_unchanged_tick_and_does_not_commit_new_digest(self):
        (self.repo / "tickets.json").write_text("[]")
        self.actions = ["review"]
        self.stop = "execute"
        self.code["persist_snapshot_hash"](self.state, self.digest)
        with self.code["locked_state"](self.state) as state:
            state["deferred"] = [{"pr": 1}]
        self.tick()
        self.digest = "b" * 64
        self.tick()
        self.assertEqual(self.calls.count("execute"), 2)
        self.assertEqual(self.calls.count("dispatch"), 2)
        self.assertEqual(json.loads(self.state.read_text())["last_snapshot_hash"], "a" * 64)

    def test_failed_gates_prevent_scan(self):
        for gate in ("identity", "snapshot", "budget", "telemetry"):
            with self.subTest(gate=gate):
                self.calls.clear()
                self.stop = gate
                if gate == "telemetry":
                    self.db.unlink()
                with self.assertRaises((RuntimeError, sqlite3.Error)):
                    self.tick()
                self.assertNotIn("dispatch", self.calls)

    def test_guard_or_post_guard_budget_failure_closes_pipe_before_claim(self):
        for gate in ("prompt", "unexecuted", "after_guard"):
            with self.subTest(gate=gate):
                self.stop = gate
                self.calls.clear()
                with self.assertRaisesRegex(RuntimeError, "Prompt guard|Daily budget"):
                    self.tick()
                self.assertEqual(self.calls.count("dispatch"), 1)
                self.assertEqual(self.calls.count("prompt-guard"), 1)
                self.assertEqual(self.calls[-1], "usage" if gate == "after_guard" else "prompt-guard")
                self.assertNotIn("init", (self.repo / "calls").read_text())
                self.assertFalse(self.git(self.origin, "for-each-ref", "refs/heads/factory-claims"))

    def test_ownership_changes_during_guard_rechecked_before_init(self):
        self.stop = "ownership"
        self.tick()
        self.assertEqual(self.calls[-4:], ["dispatch", "prompt-guard", "usage", "external"])
        self.assertEqual((self.repo / "calls").read_text().splitlines(), ["lookup 10", "lookup 10"])
        self.assertFalse(self.pr)

    def test_capacity_returns_on_identical_digest_one_bound_pr_and_no_replay(self):
        self.code["persist_snapshot_hash"](self.state, self.digest)
        slot = self.jobs / "busy/job.json"
        slot.parent.mkdir()
        slot.write_text(json.dumps({"id": "busy", "stage": "build", "worktree": str(self.root / "trees/busy")}))
        self.tick()
        self.assertFalse((self.repo / "scans").exists())
        self.assertNotIn("prompt-guard", self.calls)
        slot.unlink()
        self.tick("5m")
        self.assertEqual(self.calls[self.calls.index("fetch"):],
                         ["fetch", "intake", "route", "worktree", "spec", "spec_gate", "build", "create-pr",
                          "POST", "validate", "critic", "reviews", "approval", "finish"])
        self.tick()
        self.assertNotIn("triage", self.calls)
        self.assertEqual(self.calls.count("dispatch"), 3)
        self.assertEqual(self.calls.count("prompt-guard"), 1)
        self.assertEqual(self.calls.count("intake"), 1)
        self.assertEqual(self.calls.count("POST"), 1)

    def test_external_then_owner_stops_at_signoff(self):
        (self.repo / "tickets.json").write_text('[{"number":9,"title":"spoof"},{"number":10,"title":"work"}]')
        self.metadata(self.repo, {9: "other", 10: self.author})
        self.stop = "spec_gate"
        self.tick()
        self.assertEqual(self.calls[self.calls.index("external"):],
                         ["external", "prompt-guard", "usage", "fetch", "intake", "route", "worktree",
                          "spec", "spec_gate"])
        self.assertFalse(self.pr)

    def test_lost_publication_reconciles_without_second_post_or_intake(self):
        self.stop = "publication"
        with self.assertRaisesRegex(SystemExit, "lost publication"):
            self.tick()
        self.tick()
        self.assertEqual(self.code["publish"](self.repo, self.ticket), 42)
        self.assertEqual(self.calls.count("POST"), 1)
        self.assertEqual(self.calls.count("intake"), 1)
        self.assertNotIn("validate", self.calls)

    def test_uncertain_delivery_stops_even_on_next_tick(self):
        with mock.patch.dict(os.environ, LOSE_HANDOFF="1"), self.assertRaises(RuntimeError):
            self.tick()
        with self.assertRaisesRegex(RuntimeError, "already authorized"):
            self.tick("5m")
        self.assertNotIn("intake", self.calls)
        self.assertFalse(self.pr)

    def test_nonzero_exit_even_after_done_withholds_intake(self):
        self.stop = "late_exit"
        with self.assertRaisesRegex(RuntimeError, "Incomplete dispatch"):
            self.tick()
        self.stop = None
        self.tick()
        self.assertNotIn("fetch", self.calls)
        self.assertNotIn("intake", self.calls)

    def test_unverified_fetch_stops_before_intake(self):
        self.author = "outsider"
        with self.assertRaisesRegex(RuntimeError, "Unverified fetched"):
            self.tick()
        self.assertNotIn("intake", self.calls)


if __name__ == "__main__":
    unittest.main()
