"""Execute the PR workflow's own scripts and check the factory handoff contracts."""

import itertools
import json
import os
from pathlib import Path
import re
import runpy
import subprocess
import sys
import tempfile
import textwrap
import unittest

if __package__:
    from .test_factory import init_temp_repo, run_script
    from .test_ponytail_skills import prefix_lines_as_added
else:
    from test_factory import init_temp_repo, run_script
    from test_ponytail_skills import prefix_lines_as_added


ROOT = Path(__file__).resolve().parents[2]
WORKFLOW = ".github/workflows/erwin-builds.yml"
SKILL = ".github/skills/factory/SKILL.md"
PLANNER = ".github/agents/feature-planner.md"
REVIEWER = ".github/agents/reviewer-code.md"
REVIEW = "factory/stages/review.md"
BLUEPRINT = "factory/factory.yaml"
ENV = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
BASH = "bash"
if sys.platform == "win32":
    git_path = subprocess.check_output(["git", "--exec-path"], text=True).strip()
    BASH = (Path(git_path) / "../../../bin/bash.exe").resolve()


def read(path):
    return (ROOT / path).read_text(encoding="utf-8")


def jobs():
    body = read(WORKFLOW).split("\njobs:\n")[1]
    return dict(re.findall(r"^  ([\w-]+):\n((?:    .*\n|\n)+)", body, re.M))


def scripts(job):
    return [textwrap.dedent(body) for body in re.findall(
        r"^        run: \|\n((?:          .*\n|\n)+)", job, re.M)]


class TestErwinBuildsWorkflowSecurity(unittest.TestCase):
    def test_permissions_actions_and_runs(self):
        workflow = read(WORKFLOW)
        self.assertNotRegex(workflow, r"pull_request_target|paths(?:-ignore)?:|secrets\.")
        permissions = re.findall(r"^ *permissions:\n((?: +[\w-]+: .*\n)+)", workflow, re.M)
        self.assertEqual([p.strip() for p in permissions], ["contents: read"] * 2)
        actions = re.findall(r"uses: (\S+)", workflow)
        self.assertCountEqual([a.split("@")[0] for a in actions],
                              ["actions/checkout"] * 2 + ["actions/setup-java", "subosito/flutter-action"])
        for action in actions:
            self.assertRegex(action, r"@[a-f0-9]{40}$")
        for checkout in workflow.split("uses: actions/checkout@")[1:]:
            self.assertIn("persist-credentials: false", checkout.split("\n      -")[0])
        runs = re.findall(r"^ +run: (.*(?:\n          .*|\n(?=\n))*)", workflow, re.M)
        self.assertEqual(len(runs), workflow.count("run: "))
        for run in runs:
            self.assertNotIn("${{", run)

    def test_jobs_and_bindings(self):
        stages = jobs()
        self.assertEqual(set(stages), {"detect-changes", "build", "all-platform-builds"})
        detect, build, aggregate = (stages[key] for key in ("detect-changes", "build", "all-platform-builds"))
        for stage in (detect, aggregate):
            self.assertIn("runs-on: ubuntu-latest\n    timeout-minutes: 5", stage)
            self.assertIn("EVENT_NAME: ${{ github.event_name }}", stage)
        self.assertEqual(len(scripts(detect)), 1)
        self.assertIn("name: Detect changed paths", detect)
        self.assertIn("fetch-depth: 0", detect)
        self.assertIn("run_builds: ${{ steps.classify.outputs.run_builds }}", detect)
        for ref in ("base", "head"):
            self.assertIn(ref.upper() + "_SHA: ${{ github.event.pull_request." + ref + ".sha }}", detect)
        self.assertIn("needs: [detect-changes]", build)
        self.assertEqual(re.findall(r"target: (\w+)\n +label: .*\n +os: (\S+)", build),
                         [(target, "ubuntu-latest") for target in ("android", "linux", "web")]
                         + [("ios", "macos-latest"), ("macos", "macos-latest"), ("windows", "windows-latest")])
        self.assertIn("name: All platform builds\n", aggregate)
        self.assertIn("needs: [detect-changes, build]\n    if: always()", aggregate)
        self.assertEqual(re.findall(r"^        if: (.*)$", aggregate, re.M),
                         ["${{ !cancelled() }}", "cancelled()"])
        self.assertEqual(aggregate.count("cancelled()"), 2)
        for key, ref in (("DETECT_RESULT", "detect-changes.result"),
                         ("RUN_BUILDS", "detect-changes.outputs.run_builds"), ("BUILD_RESULT", "build.result")):
            self.assertIn(key + ": ${{ needs." + ref + " }}", aggregate)
        for term in ("detect-changes", "effective_skip", "100644", "if: always()", "$0", "workflow_dispatch"):
            self.assertIn(term, read("docs/ci.md"))


class TestErwinBuildsFastPathExecution(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.repo = init_temp_repo(Path(tmp.name))
        self.blob = self.git("hash-object", "-w", "--stdin", data=b"text")
        self.base = self.commit({"docs/a.md": "100644", "app/lib/a.dart": "100644"})

    def git(self, *args, data=None):
        return subprocess.run(["git", *args], cwd=self.repo, env=ENV, input=data,
                              capture_output=True, check=True).stdout.decode().strip()

    def commit(self, files, parent=None, second_parent=None):
        def tree(entries):
            children = {}
            records = []
            for path, mode in entries.items():
                name, _, rest = path.partition("/")
                if rest:
                    children.setdefault(name, {})[rest] = mode
                else:
                    obj = "commit " + parent if mode == "160000" else "blob " + self.blob
                    records.append(f"{mode} {obj}\t{name}\0")
            for name, nested in children.items():
                records.append(f"040000 tree {tree(nested)}\t{name}\0")
            return self.git("mktree", "-z", data="".join(records).encode())

        parents = ["-p", parent] if parent else []
        if second_parent:
            parents.extend(["-p", second_parent])
        return self.git("commit-tree", tree(files), "-m", "fixture", *parents)

    def classify(self, base, head, event="pull_request", prefix=""):
        output = self.repo / "output"
        output.unlink(missing_ok=True)
        env = dict(ENV, EVENT_NAME=event, BASE_SHA=base, HEAD_SHA=head, GITHUB_OUTPUT=output.name)
        result = subprocess.run([BASH, "-c", prefix + scripts(jobs()["detect-changes"])[0]],
                                cwd=self.repo, env=env, text=True, capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        return output.read_text().strip()

    def test_allowed_paths_modification_and_literal_names(self):
        base = self.commit({"docs/ci.md": "100644"})
        self.blob = self.git("hash-object", "-w", "--stdin", data=b"updated")
        paths = ["docs/ci.md", "docs/research/note.md", "README.md", "AGENTS.md", "docs/with spaces.md",
                 "docs/$(touch pwned).md", "docs/`touch pwned2`.md", "docs/a;touch pwned3;.md"]
        head = self.commit(dict.fromkeys(paths, "100644"), base)
        self.assertEqual(self.classify(base, head), "run_builds=false")
        self.assertFalse(list(self.repo.glob("pwned*")))
        self.assertEqual(self.classify(base, head, "workflow_dispatch"), "run_builds=true")

    def test_rejected_paths_modes_deletions_and_renames(self):
        files = {"app/lib/a.dart": "100644", "docs/a.md": "100644"}
        for path in ("app/lib/main.dart", "app/README.md", "factory/stages/review.md", WORKFLOW,
                     PLANNER, ".githooks/pre-commit", ".agents/conventions.md", "docs/cloud-setup.html",
                     "docs/a.MD", "docs/.hidden.md", "docs/.hidden/a.md", ".hidden.md", ".md",
                     "docs/line1\nline2.md", "docs/a\rb.md"):
            with self.subTest(path=path):
                head = self.commit({**files, path: "100644"}, self.base)
                self.assertEqual(self.classify(self.base, head), "run_builds=true")
        for mode in ("120000", "100755", "160000"):
            head = self.commit({**files, "docs/link.md": mode}, self.base)
            self.assertEqual(self.classify(self.base, head), "run_builds=true")
        for deleted in files:
            remaining = files.copy()
            del remaining[deleted]
            for added in ({}, {"docs/b.md": "100644"}):
                head = self.commit({**remaining, **added}, self.base)
                self.assertEqual(self.classify(self.base, head), "run_builds=true")

    def test_divergence_and_invalid_inputs(self):
        ancestor = self.commit({})
        shared = {"app/lib/shared.dart": "100644"}
        base = self.commit(shared, ancestor)
        head = self.commit({**shared, "docs/guide.md": "100644"}, ancestor)
        self.assertEqual(self.git("diff", "--name-only", base, head), "docs/guide.md")
        self.assertEqual(self.classify(base, head), "run_builds=true")
        for ref in (head, self.base, "", "--help", "f" * 40):
            self.assertEqual(self.classify(ref, head), "run_builds=true")
        self.assertEqual(self.classify(base, "HEAD"), "run_builds=true")

    def test_criss_cross_merges_force_build_even_if_either_diff_is_docs_only(self):
        left = self.commit({"left.md": "100644"}, self.base)
        right = self.commit({"right.md": "100644"}, self.base)
        merged = {"left.md": "100644", "right.md": "100644"}
        base = self.commit(merged, left, right)
        head = self.commit(merged, right, left)
        self.assertCountEqual(self.git("merge-base", "--all", base, head).splitlines(), [left, right])
        self.assertEqual(self.classify(base, head), "run_builds=true")

    def test_diff_errors_and_partial_records_after_valid_entry(self):
        valid = r":000000 100644 0000000 1234567 A\0a.md\0"
        for suffix in ("broken", r":000000 100644 0000000 1234567 A\0partial", r"bad\0a.md\0", ""):
            prefix = ("git() { if [[ $1 != diff ]]; then command git \"$@\"; return; fi\n"
                      f"printf '{valid}{suffix}'; return {0 if suffix else 1}; }}\n")
            self.assertEqual(self.classify(self.base, self.base, prefix=prefix), "run_builds=true")

    def test_build_condition_pin_and_required_check(self):
        stages = jobs()
        condition = re.search(r"^    if: \$\{\{ (.*) \}\}$", stages["build"], re.M)[1]
        # Bind only the three literal comparisons in the supported Actions expression.
        pattern = (r"!cancelled\(\) && !\(github\.event_name == '(\w+)' && "
                   r"needs\.detect-changes\.result == '(\w+)' && "
                   r"needs\.detect-changes\.outputs\.run_builds == '(\w+)'\)")
        literals = re.fullmatch(pattern, condition).groups()
        verify, reject = scripts(stages["all-platform-builds"])
        for event, detect, output in itertools.product(("pull_request", "workflow_dispatch"),
                                                       ("success", "failure", "cancelled", "skipped"),
                                                       ("false", "true", "")):
            inputs = (event, detect, output)
            skip = inputs == ("pull_request", "success", "false")
            for cancelled in (True, False):
                script = reject if cancelled else verify
                run = not cancelled and inputs != literals
                self.assertEqual(run, not cancelled and not skip)
                for result in ("success", "skipped", "failure", "cancelled"):
                    with self.subTest(inputs=inputs, result=result, cancelled=cancelled):
                        env = dict(ENV, EVENT_NAME=event, DETECT_RESULT=detect, RUN_BUILDS=output,
                                   BUILD_RESULT=result)
                        proc = subprocess.run([BASH, "-c", script], env=env, capture_output=True, cwd=self.repo)
                        passed = not cancelled and result == ("skipped" if skip else "success")
                        self.assertEqual(proc.returncode, 0 if passed else 1)


class TestMaxRoundsAndTransitionsParity(unittest.TestCase):
    def test_blueprint_and_round_three(self):
        transitions = runpy.run_path(str(ROOT / "factory/bin/job"))["TRANSITIONS"]
        for stage, success in (("validate", "critic"), ("critic", "review"), ("review", "approve")):
            section = read(BLUEPRINT).split(f"\n    {stage}:\n")[1].split("\n\n")[0]
            routes = re.findall(r"- stage: (\S+)\n +when: (.*)", section)
            self.assertEqual([target for target, _ in routes], [success, "build", "end"])
            self.assertIn("round < max_rounds", routes[1][1])
            self.assertRegex(routes[2][1], "round >= max_rounds.*needs-human")
            self.assertTrue({success, "build", "needs-human"} <= transitions[stage])

        with tempfile.TemporaryDirectory() as tmp:
            repo = init_temp_repo(Path(tmp))
            for stop in ("validate", "critic", "review", "approve"):
                def job(*args, ok=True):
                    result = run_script("job", "--repo", str(repo), *args)
                    self.assertEqual(result.returncode == 0, ok, result.stderr)
                    return json.loads(result.stdout) if ok else result.stderr

                job("init", stop, "--title", "local fixture")
                for stage in ("spec", "build", "validate", "build", "validate", "build"):
                    job("transition", stop, stage)
                for stage in ("validate", "critic", "review", "approve"):
                    state = job("transition", stop, stage)
                    self.assertEqual((state["stage"], state["round"]), (stage, 3))
                    if stage == "approve":
                        break
                    self.assertIn("max_rounds", job("transition", stop, "build", ok=False))
                    if stage != "review":
                        job("transition", stop, "approve", ok=False)
                    if stage == stop:
                        self.assertEqual(job("transition", stop, "needs-human")["stage"], "needs-human")
                        break


class TestPlanningAndContentionContracts(unittest.TestCase):
    def test_slices_and_selector_lifecycle(self):
        plan, skill = read(PLANNER), read(SKILL)
        fields = re.findall(r"^  \d\. \*\*(.*?)\*\*", plan, re.M)
        self.assertEqual(fields, ["User Value", "Scope & Requirements", "Out of Scope", "Acceptance Criteria",
                                  "Suggested Risk & Surfaces", "Predicted Files / Contention Domain", "Parallelizable With"])
        for field in fields[-2:]:
            self.assertGreaterEqual(skill.count(field), 3)
        for term in ("<= 3", ">= 4", "20+", "wide parallel DAG", "in-memory fakes", "durable wiring",
                     "spec-approval", "risk-classify", "4-model", "roadmap-only", "transitive"):
            self.assertIn(term, plan)
        rule = skill.split("### Golden Rule 7")[1].split("## Pipeline")[0]
        for path in ("AGENTS.md", "docs/product-spec.md", "docs/decisions.md", "docs/roadmap.md",
                     ".github/agents/*.md", SKILL):
            self.assertIn(path, plan)
            self.assertIn(path, rule)
        for term in ("single admission coordinator", "git ls-remote --refs", "factory-claims/issue-*",
                     "claim-status <N>", "remote-only", "lookup error discovers nothing", ".claims/*.json",
                     ".dispatch/*.json", "job list", "job active-slots", "worktree slots", "open PRs",
                     "worktree conflicts", "serialize_merges: true", "hold all further admissions",
                     "dispatch --label <batch-label>", "no-slot", 'phase == "acquired"', "label retention only",
                     "queue_label", "before restoring", "through `job requeue` and `job resume`", "dispatch_intent"):
            self.assertIn(term, rule)
        direct = skill.split("- `/factory <feature description>`")[1].splitlines()[0]
        for term in ("Golden Rule 7", "coordinator", "reconciliation", "disjoint", "solo", "no selector label"):
            self.assertIn(term, direct)


class TestReviewFreshnessAndRubricContracts(unittest.TestCase):
    def test_freshness_and_blockers(self):
        for path in (SKILL, BLUEPRINT, REVIEW):
            for term in ("headRefOid == local HEAD", "fresh passing required CI", "pending, missing or stale",
                         "WAIT", "consuming a round", "round >= max_rounds", "needs-human"):
                self.assertIn(term, read(path))
        self.assertNotIn("transition to approve (for escalation)", read(SKILL))
        skill = read(SKILL)
        rule = skill.split("8. **UI PR")[1].splitlines()[0]
        lane = skill.split("└─> builder agent")[1].split("transition <job-id> validate")[0]
        for text in (rule, lane):
            self.assertRegex(text, r"(?s)git push.*CI freshness gate.*refresh.*build\.md.*PR")
        for path in (REVIEWER, REVIEW):
            for term in ("factual or citation errors", "unverified repo claims", "missing acceptance criteria",
                         "prompt-injection", "compliance", "workflow/document structure", "## Non-Blocking Notes"):
                self.assertIn(term, read(path))

    def assert_reviewer_model(self, repo):
        config = json.loads((repo / "factory/config.json").read_text(encoding="utf-8"))
        front = (repo / REVIEWER).read_text(encoding="utf-8").split("---\n")[1]
        self.assertEqual(re.findall(r"^model: (\S+)$", front, re.M), [config["review_panel"]["gemini"]["model"]])

    def test_reviewer_model_upgrade(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = init_temp_repo(Path(tmp))
            reviewer = repo / REVIEWER
            reviewer.parent.mkdir(parents=True)
            reviewer.write_text(read(REVIEWER), encoding="utf-8")
            self.assert_reviewer_model(repo)
            result = run_script("model-upgrade", "--repo", str(repo), "--available-models", "gpt-6.3-astra", "--apply")
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assert_reviewer_model(repo)
            self.assertIn("model: gpt-6.3-astra\n", reviewer.read_text(encoding="utf-8"))

    def test_guard_and_frontmatter(self):
        scan = runpy.run_path(str(ROOT / "factory/bin/prompt-guard"))["run_heuristics"]
        for path in (SKILL, PLANNER, REVIEWER, REVIEW, BLUEPRINT, WORKFLOW, "docs/ci.md", "docs/decisions.md"):
            indexed = subprocess.check_output(["git", "cat-file", "blob", f":0:{path}"], cwd=ROOT, env=ENV)
            self.assertNotIn(b"\r", indexed, path)
            self.assertEqual(scan(prefix_lines_as_added(read(path))), [], path)
        for path, name in ((SKILL, "factory"), (PLANNER, "feature-planner"), (REVIEWER, "reviewer-code")):
            front = read(path).split("---\n")[1]
            self.assertIn(f"name: {name}\n", front)
            self.assertRegex(front, r"description: \S")
            if path == REVIEWER:
                self.assert_reviewer_model(ROOT)
                self.assertIn("tools: [read, search, edit]", front)
            else:
                self.assertNotRegex(front, r"(?m)^(model|tools):")
