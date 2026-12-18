import argparse
import contextlib
import importlib.machinery
import importlib.util
import io
import json
import os
import subprocess
import tempfile
import unittest
import urllib.parse
from pathlib import Path
from unittest import mock


ROOT = Path(__file__).resolve().parents[2]
loader = importlib.machinery.SourceFileLoader("github_bridge", str(ROOT / "factory" / "bin" / "github"))
gh = importlib.util.module_from_spec(importlib.util.spec_from_loader(loader.name, loader))
loader.exec_module(gh)
CFG = {"repo": "factory/test"}


def issue(number, *labels):
    return {"number": number, "title": f"issue {number}", "state": "open", "labels": [{"name": s} for s in labels]}


class QueueTests(unittest.TestCase):
    def scan(self, transport, responses):
        requests = []

        def page(url):
            page_number = int(urllib.parse.parse_qs(urllib.parse.urlsplit(url).query)["page"][0])
            requests.append(page_number)
            self.assertEqual(page_number, len(requests))
            self.assertIn("labels=factory", url)
            reply = responses[page_number - 1]
            if isinstance(reply, BaseException):
                raise reply
            return reply

        def cli(args):
            self.assertEqual(args[:2], ["api", "--include"])
            data, link = page(args[-1])
            return f"HTTP/2.0 200 OK\r\nLink: {link}\r\n\r\n{json.dumps(data)}"

        def rest(method, url, *, headers):
            self.assertEqual((method, headers), ("GET", True))
            return page(url)

        out = io.StringIO()
        with mock.patch.object(gh.shutil, "which", return_value="gh" if transport == "gh" else None), \
                mock.patch.object(gh, "run_gh", side_effect=cli), mock.patch.object(gh, "api_request", side_effect=rest), \
                mock.patch.object(gh, "busy_issues", return_value=set(range(1, 52))), contextlib.redirect_stdout(out):
            gh.cmd_queue(ROOT, CFG, argparse.Namespace(label=None, labeled_only=True, limit=1))
        return json.loads(out.getvalue()), requests

    def test_fifo_skips_earlier_claims_exclusions_prs_and_duplicates_before_limit(self):
        first = [issue(i, "factory") for i in range(1, 51)]
        second = [issue(50, "factory"), issue(51, "factory"), issue(52, "Factory", "factory:in-progress"),
                  {**issue(53, "factory"), "pull_request": {}}, issue(54), issue(56, "factory"), issue(55, "Factory")]
        link = '<https://api.github.com/repositories/123/issues?page=2>; rel="next"'
        for transport in ("gh", "rest"):
            with self.subTest(transport=transport):
                result, requests = self.scan(transport, [(first, link), (second, "")])
                self.assertEqual([i["number"] for i in result], [55])
                self.assertEqual(requests, [1, 2])

    def test_incomplete_or_repeated_pages_never_become_idle(self):
        first = [issue(1, "factory")]
        url = "https://api.github.com/repos/factory/test/issues?page="
        next_page = f'<{url}2>; rel="next"'
        invalid = [[(first, f'<{url}1>; rel="next"')], [(first, next_page), (first, "")],
                   [(first, next_page), SystemExit("403")],
                   [(first, next_page + f', <{url}3>; rel="last"'), ([issue(2, "factory")], "")]]
        for transport in ("gh", "rest"):
            for pages in invalid:
                with self.subTest(transport=transport, pages=pages), self.assertRaises(SystemExit):
                    self.scan(transport, pages)
            self.assertEqual(self.scan(transport, [([], "")])[0], [])

    def test_disposition_is_not_ineligibility(self):
        for labels in [(), ("factory:in-progress",), ("factory:needs-human",), ("factory:spec-review",)]:
            item = issue(1, *labels)
            self.assertFalse(gh.eligible(CFG, item, "missing"))
            self.assertFalse(gh.disposed(CFG, item))
        self.assertTrue(gh.disposed(CFG, issue(1, "factory:parked")))
        self.assertTrue(gh.disposed(CFG, {**issue(1), "state": "closed"}))


class MutationTests(unittest.TestCase):
    def setUp(self):
        td = tempfile.TemporaryDirectory(dir=Path(__file__).parent)
        self.addCleanup(td.cleanup)
        self.repo = Path(td.name)
        self.job_path = self.repo / "factory" / "jobs" / "one" / "job.json"
        self.data = {"id": "one", "stage": "merging", "issue": 8, "branch": "factory/one", "claim": {"sha": "1" * 40},
                     "worktree": str(self.repo), "pr_number": 10, "title": "test"}
        gh.atomic_write_json(self.job_path, self.data)
        self.args = argparse.Namespace(job_id="one", pr_number=None, draft=False)
        self.pr = {
            "number": 10, "state": "open", "merged": False, "html_url": "https://github.com/factory/test/pull/10",
            "body": "Closes #8\n" + gh.claim_marker(self.data["claim"]["sha"]),
            "head": {"ref": "factory/one", "sha": "2" * 40, "repo": {"full_name": CFG["repo"]}},
            "base": {"ref": "main", "repo": {"full_name": CFG["repo"]}},
        }
        self.item = issue(8, "factory:in-progress")
        self.effects = []
        stack = contextlib.ExitStack()
        self.addCleanup(stack.close)
        env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
        env.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1", GIT_ALLOW_PROTOCOL="file", GIT_TERMINAL_PROMPT="0")
        stack.enter_context(mock.patch.dict(os.environ, env, clear=True))
        self.owner = stack.enter_context(mock.patch.object(gh, "verify_job_claim"))
        stack.enter_context(contextlib.redirect_stdout(io.StringIO()))

    def git(self, *args):
        return subprocess.check_output(["git", "-C", str(self.repo), *args], text=True, stderr=subprocess.PIPE,
                                       timeout=15).strip()

    def initialize_branch(self):
        self.git("init", "-b", self.data["branch"])
        self.git("-c", "user.name=Test", "-c", "user.email=test@example.com", "commit", "--allow-empty", "-m", "root")
        self.pr["head"]["sha"] = self.git("rev-parse", "HEAD")

    def service(self, method, url, payload=None):
        if (method, url) == ("GET", "/repos/factory/test/pulls/10"):
            return self.pr
        if (method, url) == ("GET", "/repos/factory/test/issues/8"):
            return self.item
        self.effects.append((method, url))
        if method == "PUT" and url.endswith("/pulls/10/merge"):
            self.assertEqual(payload["sha"], self.pr["head"]["sha"])
            self.pr.update(state="closed", merged=True, merge_commit_sha="3" * 40)
            raise SystemExit("lost merge reply")
        if method == "PATCH" and url.endswith("/issues/8"):
            self.item.update(state="closed")
            raise SystemExit("lost issue close reply")
        self.fail(f"unexpected mutation: {method} {url}")

    def test_reviewed_merge_rechecks_both_refs_after_claim_verification(self):
        self.initialize_branch()
        self.pr["base"]["sha"] = "4" * 40
        self.args.reviewed = ["main", "4" * 40, self.pr["head"]["sha"]]
        for side in ("head", "base"):
            with self.subTest(side=side):
                original = self.pr[side]["sha"]
                self.pr[side]["sha"] = "5" * 40
                with mock.patch.object(gh, "request", side_effect=self.service), \
                        self.assertRaisesRegex(SystemExit, f"reviewed {side} changed"):
                    gh.cmd_merge_pr(self.repo, CFG, self.args)
                self.pr[side]["sha"] = original

        def move_base(method, url, payload=None):
            if (self.job_path.parent / "github-effects.json").exists():
                self.pr["base"]["sha"] = "6" * 40
            return self.service(method, url, payload)

        with mock.patch.object(gh, "request", side_effect=move_base), \
                self.assertRaisesRegex(SystemExit, "reviewed diff changed"):
            gh.cmd_merge_pr(self.repo, CFG, self.args)
        self.assertEqual(self.effects, [])

    def test_reviewed_merge_recovers_after_the_base_advances(self):
        self.initialize_branch()
        self.pr["base"]["sha"] = "4" * 40
        self.args.reviewed = ["main", "4" * 40, self.pr["head"]["sha"]]
        with mock.patch.object(gh, "request", side_effect=self.service):
            with self.assertRaisesRegex(SystemExit, "lost merge reply"):
                gh.cmd_merge_pr(self.repo, CFG, self.args)
            self.pr["base"]["sha"] = self.pr["merge_commit_sha"]
            self.item["state"] = "closed"
            gh.cmd_merge_pr(self.repo, CFG, self.args)
        self.assertEqual(self.effects, [("PUT", "/repos/factory/test/pulls/10/merge")])

    def test_lost_merge_and_disposition_replies_reconcile_without_replay(self):
        self.initialize_branch()
        with mock.patch.object(gh, "request", side_effect=self.service):
            for message in ["lost merge reply", "lost issue close reply"]:
                with self.assertRaisesRegex(SystemExit, message):
                    gh.cmd_merge_pr(self.repo, CFG, self.args)
            gh.cmd_merge_pr(self.repo, CFG, self.args)
            gh.cmd_merge_status(self.repo, CFG, self.args)
        self.assertEqual(self.effects, [("PUT", "/repos/factory/test/pulls/10/merge"),
                                        ("PATCH", "/repos/factory/test/issues/8")])
        self.assertEqual(json.loads(self.job_path.read_text())["merge_sha"], self.pr["merge_commit_sha"])
        self.assertEqual(self.item["state"], "closed")

    def test_merge_intent_without_evidence_blocks_retry_and_takeover(self):
        self.initialize_branch()
        def crash(method, url, payload=None):
            if method == "PUT":
                self.effects.append(method)
                raise SystemExit("unconfirmed")
            return self.service(method, url, payload)

        with mock.patch.object(gh, "request", side_effect=crash):
            for operation, reason in [(gh.cmd_merge_pr, "unconfirmed"), (gh.cmd_merge_pr, "prior intent"),
                                      (gh.cmd_merge_status, "unconfirmed")]:
                with self.assertRaisesRegex(SystemExit, reason):
                    operation(self.repo, CFG, self.args)
        self.assertEqual(self.effects, ["PUT"])

    def test_inaccessible_issue_after_merge_blocks_disposition_with_persistent_budget(self):
        self.pr.update(merged=True, state="closed", merge_commit_sha="3" * 40)
        reads = []
        def offline(method, url, payload=None):
            if url.endswith("/issues/8"):
                reads.append(url)
                raise SystemExit("offline")
            return self.service(method, url, payload)
        with mock.patch.object(gh, "request", side_effect=offline):
            for attempt in range(4):
                with self.assertRaisesRegex(SystemExit, "offline" if attempt < 3 else "checks exhausted"):
                    gh.cmd_merge_pr(self.repo, CFG, self.args)
        self.assertEqual(len(reads), 3)
        self.assertEqual(self.effects, [])

    def test_unconfirmed_parking_reconciled_without_reposting_after_restart(self):
        self.args.number, self.args.add, self.args.remove = 8, "factory:parked", ""
        def park(method, url, payload=None):
            if method == "POST" and url.endswith("/labels"):
                self.effects.append(method)
                self.item["labels"].extend({"name": n} for n in payload["labels"])
                raise SystemExit("lost park reply")
            return self.service(method, url, payload)
        with mock.patch.object(gh, "request", side_effect=park):
            with self.assertRaisesRegex(SystemExit, "lost park reply"):
                gh.cmd_label(self.repo, CFG, self.args)
            gh.cmd_label(self.repo, CFG, self.args)
        self.assertTrue(gh.disposed(CFG, self.item))
        self.assertEqual(self.effects, ["POST"])

    def test_close_reconciles_comment_before_closing_on_both_transports(self):
        self.args.issue_number, self.args.comment = 8, "Invalid request"
        self.args.dry_run, self.args.comment_file, self.args.reason = False, None, "not_planned"
        for transport in ("gh", "rest"):
            comments, writes = [], []
            self.job_path.with_name("github-effects.json").unlink(missing_ok=True)
            self.item["state"] = "open"

            def serve(method, url, data=None):
                path = urllib.parse.urlsplit(url).path
                if method != "GET":
                    writes.append(method)
                if method == "POST" and path.endswith("/issues/8/comments"):
                    comments.append({"id": 20, "html_url": "test/20", "body": data["body"]})
                    raise SystemExit("lost comment reply")
                if method == "GET" and path.endswith("/issues/8/comments"):
                    return comments
                self.assertTrue(path.endswith("/issues/8"))
                if method == "PATCH":
                    self.item.update(data)
                return self.item

            def cli(args, *, stdin=None):
                self.assertEqual(args[0], "api")
                if "--method" in args:
                    self.assertEqual(args[4:], ["--input", "-"])
                    return json.dumps(serve(args[2], args[3], json.loads(stdin)))
                if "--include" in args:
                    return "HTTP/2.0 200 OK\n\n" + json.dumps(serve("GET", args[-1]))
                return json.dumps(serve("GET", args[-1]))

            def rest(req, timeout):
                self.assertEqual(req.get_header("Authorization"), "Bearer fake-test-token")
                body = serve(req.get_method(), req.full_url, json.loads(req.data) if req.data else None)
                response = io.BytesIO(json.dumps(body).encode())
                response.headers, response.status = {}, 200
                return response

            with self.subTest(transport=transport), mock.patch.dict(os.environ, GH_TOKEN="fake-test-token"), \
                    mock.patch.object(gh.shutil, "which", return_value="gh" if transport == "gh" else None), \
                    mock.patch.object(gh, "run_gh", side_effect=cli), mock.patch.object(gh.urllib.request, "urlopen", side_effect=rest):
                with self.assertRaisesRegex(SystemExit, "lost comment reply"):
                    gh.cmd_close(self.repo, CFG, self.args)
                gh.cmd_close(self.repo, CFG, self.args)
                gh.cmd_close(self.repo, CFG, self.args)
                self.assertEqual(writes, ["POST", "PATCH"])
                self.assertEqual(len(comments), 1)
                self.assertEqual(self.item["state"], "closed")

    def test_mutation_checks_owner_after_read_and_rejects_another_target(self):
        self.args.number, self.args.add, self.args.remove = 9, "factory:parked", ""
        with mock.patch.object(gh, "request", side_effect=self.service):
            with self.assertRaisesRegex(SystemExit, "does not match"):
                gh.cmd_label(self.repo, CFG, self.args)
            self.args.number = 8
            self.owner.side_effect = [None, SystemExit("replacement owner")]
            with self.assertRaisesRegex(SystemExit, "replacement owner"):
                gh.cmd_label(self.repo, CFG, self.args)
        self.assertEqual(self.effects, [])

    def test_other_pr_branch_and_unapproved_merge_are_not_mutated(self):
        with mock.patch.object(gh, "request", side_effect=self.service):
            self.pr["head"]["repo"]["full_name"] = "elsewhere/fork"
            with self.assertRaisesRegex(SystemExit, "head and base"):
                gh.cmd_merge_pr(self.repo, CFG, self.args)
            self.data["stage"] = "approve"
            gh.atomic_write_json(self.job_path, self.data)
            with self.assertRaisesRegex(SystemExit, "approve -> merging"):
                gh.cmd_merge_pr(self.repo, CFG, self.args)
        self.assertEqual(self.effects, [])

    def test_create_intent_without_matching_pr_does_not_repeat_publication(self):
        self.data.update(pr_number=None, stage="approve")
        gh.atomic_write_json(self.job_path, self.data)
        gh.atomic_write_json(self.job_path.with_name("github-effects.json"), {"create-pr": {"sha": "2" * 40}})
        with mock.patch.object(gh, "pages", return_value=[]), mock.patch.object(gh, "request") as network:
            with self.assertRaisesRegex(SystemExit, "prior PR creation not confirmed"):
                gh.cmd_create_pr(self.repo, CFG, self.args)
            network.assert_not_called()

    def test_foreign_recovery_needs_disposition_and_one_definitive_claim_bound_pr(self):
        args = argparse.Namespace(issue_number=8, claim_sha="1" * 40, head="factory/one", base="main")
        for state, pr_state, body, numbers, expected in [
                ("open", "closed", self.pr["body"], [10], False),
                ("closed", "open", self.pr["body"], [10], False),
                ("closed", "closed", self.pr["body"], [], False),
                ("closed", "closed", self.pr["body"], [10, 11], False),
                ("closed", "closed", self.pr["body"].replace("1" * 40, "2" * 40), [10], False),
                ("closed", "closed", self.pr["body"].replace("Closes #8", "Closes #80"), [10], False),
                ("closed", "closed", self.pr["body"], [10], True)]:
            self.item["state"] = state
            self.pr.update(state=pr_state, body=body)
            output = io.StringIO()
            with mock.patch.object(gh, "request", side_effect=self.service), contextlib.redirect_stdout(output), \
                    mock.patch.object(gh, "pages", return_value=[{"number": i} for i in numbers]):
                gh.cmd_recovery_status(self.repo, CFG, args)
            self.assertEqual(json.loads(output.getvalue()), expected)
        self.assertEqual(self.effects, [])

    def test_lost_create_reply_reuses_pr_for_exact_published_head_and_base(self):
        self.data.update(pr_number=None, stage="approve")
        gh.atomic_write_json(self.job_path, self.data)
        remote = self.repo / "origin.git"
        self.git("init", "--bare", str(remote))
        self.initialize_branch()
        def create(method, url, payload=None):
            if method == "POST":
                self.effects.append(method)
                self.assertEqual(payload["base"], "main")
                self.assertEqual(payload["head"], "factory/one")
                self.assertTrue(gh.bound_body(payload, 8, self.data["claim"]["sha"]))
                raise SystemExit("lost create reply")
            return self.service(method, url, payload)
        with mock.patch.object(gh, "pages", side_effect=[[], [self.pr]]), \
                mock.patch.object(gh, "request", side_effect=create), mock.patch.object(gh, "endpoint", return_value=str(remote)):
            with self.assertRaisesRegex(SystemExit, "lost create reply"):
                gh.cmd_create_pr(self.repo, CFG, self.args)
            gh.cmd_create_pr(self.repo, CFG, self.args)
        self.assertEqual(self.effects, ["POST"])
        self.assertEqual(json.loads(self.job_path.read_text())["pr_number"], 10)
        self.assertEqual(self.git("--git-dir", str(remote), "rev-parse", "refs/heads/factory/one"), self.pr["head"]["sha"])
        self.git("-c", "user.name=Test", "-c", "user.email=test@example.com", "commit", "--allow-empty", "-m", "fix review")
        def updated_pr(method, url, payload=None):
            self.pr["head"]["sha"] = self.git("--git-dir", str(remote), "rev-parse", "refs/heads/factory/one")
            return self.service(method, url, payload)
        with mock.patch.object(gh, "request", side_effect=updated_pr), mock.patch.object(gh, "endpoint", return_value=str(remote)):
            gh.cmd_create_pr(self.repo, CFG, self.args)
        self.assertEqual(self.pr["head"]["sha"], self.git("rev-parse", "HEAD"))
        self.assertEqual(self.effects, ["POST"])


if __name__ == "__main__":
    unittest.main()
