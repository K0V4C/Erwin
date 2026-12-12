import importlib.machinery
import importlib.util
import json
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import threading
import unittest
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

TESTS_DIR = Path(__file__).resolve().parent
if str(TESTS_DIR) not in sys.path:
    sys.path.insert(0, str(TESTS_DIR))

from test_factory import BIN_DIR, REPO_ROOT, init_temp_repo, run_script


def _create_db_with_events(db_path: Path, sessions: list[dict], events: list[dict]) -> None:
    conn = sqlite3.connect(str(db_path))
    conn.execute(
        """
        CREATE TABLE sessions (
            id TEXT PRIMARY KEY,
            cwd TEXT,
            repository TEXT,
            branch TEXT,
            summary TEXT,
            created_at TEXT,
            updated_at TEXT
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE assistant_usage_events (
            id INTEGER PRIMARY KEY,
            session_id TEXT,
            turn_index INTEGER,
            agent_id TEXT,
            model TEXT,
            reasoning_effort TEXT,
            input_tokens INTEGER,
            output_tokens INTEGER,
            cache_read_tokens INTEGER,
            cache_write_tokens INTEGER,
            reasoning_tokens INTEGER,
            request_multiplier REAL,
            duration_ms INTEGER,
            created_at TEXT
        )
        """
    )
    for s in sessions:
        conn.execute(
            "INSERT INTO sessions VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                s["id"],
                s["cwd"],
                s.get("repository", "K0V4C/Erwin"),
                s.get("branch", "main"),
                s.get("summary", "test session"),
                s.get("created_at", "2026-04-16T00:00:00Z"),
                s.get("updated_at", "2026-04-16T23:59:59Z"),
            ),
        )
    for ev in events:
        conn.execute(
            "INSERT INTO assistant_usage_events VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                ev["id"],
                ev["session_id"],
                ev.get("turn_index", 1),
                ev.get("agent_id"),
                ev.get("model", "default"),
                ev.get("reasoning_effort", "medium"),
                ev.get("input_tokens", 100_000),
                ev.get("output_tokens", 0),
                ev.get("cache_read_tokens", 0),
                ev.get("cache_write_tokens", 0),
                ev.get("reasoning_tokens", 0),
                ev.get("request_multiplier", 1.0),
                ev.get("duration_ms", 1000),
                ev["created_at"],
            ),
        )
    conn.commit()
    conn.close()


def _write_job(repo: Path, job_data: dict) -> Path:
    jdir = repo / "factory" / "jobs" / job_data["id"]
    jdir.mkdir(parents=True, exist_ok=True)
    jf = jdir / "job.json"
    jf.write_text(json.dumps(job_data, indent=2) + "\n", encoding="utf-8")
    return jf


def _load_script_module(name: str):
    path = BIN_DIR / name
    loader = importlib.machinery.SourceFileLoader(f"erwin_{name}_mod", str(path))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


class TestUsageAttribution(unittest.TestCase):
    def test_terminal_and_paused_unclosed_spans_do_not_accrue_post_completion_spend(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            repo = init_temp_repo(root)
            db = root / "session-store.db"

            # Default model rate: input_per_1m = $3.00 -> 100_000 uncached input tokens = $0.30
            _create_db_with_events(
                db,
                sessions=[{"id": "s1", "cwd": str(repo)}],
                events=[
                    {"id": 1, "session_id": "s1", "turn_index": 1, "input_tokens": 100_000, "created_at": "2026-04-16T10:05:00+00:00"},
                    {"id": 2, "session_id": "s1", "turn_index": 2, "input_tokens": 200_000, "created_at": "2026-04-16T14:00:00+00:00"},
                ],
            )

            for jid, stage in (("job-merged", "merged"), ("job-rejected", "rejected"), ("job-human", "needs-human")):
                _write_job(
                    repo,
                    {
                        "id": jid,
                        "title": f"Historical {stage}",
                        "issue": None,
                        "stage": stage,
                        "round": 1,
                        "branch": f"factory/{jid}",
                        "worktree": str(root / "wt" / jid),
                        "created_at": "2026-04-16T10:00:00+00:00",
                        "updated_at": "2026-04-16T10:15:00+00:00",
                        "stage_spans": [
                            {
                                "stage": "build",
                                "round": 1,
                                "agent": "builder",
                                "model": "default",
                                "started_at": "2026-04-16T10:00:00+00:00",
                                "ended_at": "2026-04-16T10:10:00+00:00",
                            },
                            {
                                "stage": stage,
                                "round": 1,
                                "agent": None,
                                "model": None,
                                "started_at": "2026-04-16T10:10:00+00:00",
                                "ended_at": None,
                            },
                        ],
                        "history": [
                            {"at": "2026-04-16T10:00:00+00:00", "stage": "build", "round": 1, "note": "start"},
                            {"at": "2026-04-16T10:10:00+00:00", "stage": stage, "round": 1, "note": "done"},
                        ],
                    },
                )

            res = run_script("usage", "--repo", str(repo), "--db", str(db), "summary")
            self.assertEqual(res.returncode, 0, res.stderr)
            report = json.loads(res.stdout)

            # Event 2 ($0.60 at 14:00) must NOT accrue to any terminal/paused job.
            self.assertAlmostEqual(report["unattributed"]["estimated_usd"], 0.60, places=4)
            # Event 1 ($0.30 at 10:05) is shared equally across the 3 jobs ($0.10 each).
            for jid in ("job-merged", "job-rejected", "job-human"):
                self.assertAlmostEqual(report["by_job"][jid]["totals"]["estimated_usd"], 0.10, places=4)
            attributed_sum = sum(j["totals"]["estimated_usd"] for j in report["by_job"].values())
            self.assertAlmostEqual(attributed_sum + report["unattributed"]["estimated_usd"], 0.90, places=4)

    def test_overlapping_and_adjacent_spans_within_job_never_double_count(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            repo = init_temp_repo(root)
            db = root / "session-store.db"

            # Single $0.30 event right on the boundary t1 = 10:10:00
            _create_db_with_events(
                db,
                sessions=[{"id": "s1", "cwd": str(repo)}],
                events=[
                    {"id": 10, "session_id": "s1", "turn_index": 1, "input_tokens": 100_000, "created_at": "2026-04-16T10:10:00+00:00"},
                ],
            )
            _write_job(
                repo,
                {
                    "id": "job-overlap",
                    "title": "Overlap test",
                    "issue": None,
                    "stage": "merged",
                    "round": 1,
                    "branch": "factory/job-overlap",
                    "worktree": str(root / "wt" / "job-overlap"),
                    "created_at": "2026-04-16T10:00:00+00:00",
                    "updated_at": "2026-04-16T10:20:00+00:00",
                    "stage_spans": [
                        {"stage": "spec", "round": 1, "started_at": "2026-04-16T10:00:00+00:00", "ended_at": "2026-04-16T10:10:00+00:00"},
                        {"stage": "build", "round": 1, "started_at": "2026-04-16T10:10:00+00:00", "ended_at": "2026-04-16T10:20:00+00:00"},
                        {"stage": "build", "round": 1, "agent": "builder", "started_at": "2026-04-16T10:05:00+00:00", "ended_at": "2026-04-16T10:15:00+00:00"},
                    ],
                    "history": [],
                },
            )

            res = run_script("usage", "--repo", str(repo), "--db", str(db), "by-job", "job-overlap")
            self.assertEqual(res.returncode, 0, res.stderr)
            jrep = json.loads(res.stdout)
            self.assertAlmostEqual(jrep["totals"]["estimated_usd"], 0.30, places=4)
            self.assertEqual(jrep["totals"]["api_calls"], 1)
            stage_sum = sum(v["estimated_usd"] for v in jrep["by_stage"].values())
            round_sum = sum(v["estimated_usd"] for v in jrep["by_round"].values())
            self.assertAlmostEqual(stage_sum, 0.30, places=4)
            self.assertAlmostEqual(round_sum, 0.30, places=4)

    def test_parallel_overlapping_jobs_prorate_and_conserve_total_spend(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            repo = init_temp_repo(root)
            db = root / "session-store.db"

            # Event 1: 300_000 uncached tokens = $0.90 during overlap of 3 active jobs
            # Event 2: 33_333 tokens (~$0.10) outside all job windows
            _create_db_with_events(
                db,
                sessions=[{"id": "s1", "cwd": str(repo)}],
                events=[
                    {"id": 1, "session_id": "s1", "turn_index": 1, "input_tokens": 300_000, "created_at": "2026-04-16T11:05:00+00:00"},
                    {"id": 2, "session_id": "s1", "turn_index": 2, "input_tokens": 33_333, "created_at": "2026-04-16T09:00:00+00:00"},
                ],
            )

            for idx in (1, 2, 3):
                jid = f"parallel-{idx}"
                _write_job(
                    repo,
                    {
                        "id": jid,
                        "title": f"Parallel {idx}",
                        "issue": None,
                        "stage": "build",
                        "round": 1,
                        "branch": f"factory/{jid}",
                        "worktree": str(root / "wt" / jid),
                        "created_at": "2026-04-16T11:00:00+00:00",
                        "updated_at": "2026-04-16T11:10:00+00:00",
                        "stage_spans": [
                            {
                                "stage": "build",
                                "round": 1,
                                "agent": "builder",
                                "model": "default",
                                "started_at": "2026-04-16T11:00:00+00:00",
                                "ended_at": None,
                            }
                        ],
                        "history": [],
                    },
                )

            res = run_script("usage", "--repo", str(repo), "--db", str(db), "summary")
            self.assertEqual(res.returncode, 0, res.stderr)
            report = json.loads(res.stdout)

            self.assertEqual(report["cost_basis"], "estimated_api_equivalent_usd")
            for idx in (1, 2, 3):
                jrep = report["by_job"][f"parallel-{idx}"]
                self.assertAlmostEqual(jrep["totals"]["estimated_usd"], 0.30, places=4)
                self.assertAlmostEqual(jrep["attribution"]["shared_usd"], 0.30, places=4)
                self.assertAlmostEqual(jrep["attribution"]["direct_usd"], 0.0, places=4)
                self.assertEqual(jrep["attribution"]["shared_events"], 1)

            self.assertAlmostEqual(report["unattributed"]["estimated_usd"], 0.10, places=4)
            attributed_sum = sum(j["totals"]["estimated_usd"] for j in report["by_job"].values())
            self.assertAlmostEqual(
                attributed_sum + report["unattributed"]["estimated_usd"],
                report["totals"]["estimated_usd"],
                places=3,
            )

    def test_strict_agent_id_and_worktree_binding(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            repo = init_temp_repo(root)
            db = root / "session-store.db"
            wt1 = root / "wt" / "job-1"
            wt2 = root / "wt" / "job-2"
            wt1.mkdir(parents=True)
            wt2.mkdir(parents=True)

            # Event 1: agent_id="a1" ($0.30) -> must go 100% to job-1 (explicit span agent_id="a1"), $0 to generic job-2
            # Event 2: agent_id=None at 12:05 in main repo ($0.30) -> must NOT match job-1 explicit span, goes 100% to generic job-2
            # Event 3: agent_id="other" at 12:06 in wt2 ($0.30) -> must NOT match job-1 explicit span, binds 100% to job-2 via wt2
            # Event 4: agent_id=None at 13:05 when ONLY job-1's explicit span is open ($0.30) -> must go to unattributed
            _create_db_with_events(
                db,
                sessions=[
                    {"id": "s-main", "cwd": str(repo)},
                    {"id": "s-wt2", "cwd": str(wt2)},
                ],
                events=[
                    {"id": 1, "session_id": "s-main", "turn_index": 1, "agent_id": "a1", "input_tokens": 100_000, "created_at": "2026-04-16T12:02:00+00:00"},
                    {"id": 2, "session_id": "s-main", "turn_index": 2, "agent_id": None, "input_tokens": 100_000, "created_at": "2026-04-16T12:05:00+00:00"},
                    {"id": 3, "session_id": "s-wt2", "turn_index": 3, "agent_id": "other", "input_tokens": 100_000, "created_at": "2026-04-16T12:06:00+00:00"},
                    {"id": 4, "session_id": "s-main", "turn_index": 4, "agent_id": None, "input_tokens": 100_000, "created_at": "2026-04-16T13:05:00+00:00"},
                ],
            )

            _write_job(
                repo,
                {
                    "id": "job-1",
                    "title": "Explicit agent job",
                    "issue": None,
                    "stage": "build",
                    "round": 1,
                    "branch": "factory/job-1",
                    "worktree": str(wt1),
                    "created_at": "2026-04-16T12:00:00+00:00",
                    "updated_at": "2026-04-16T13:10:00+00:00",
                    "stage_spans": [
                        {
                            "stage": "build",
                            "round": 1,
                            "agent": "builder",
                            "agent_id": "a1",
                            "started_at": "2026-04-16T12:00:00+00:00",
                            "ended_at": "2026-04-16T13:10:00+00:00",
                        }
                    ],
                    "history": [],
                },
            )
            _write_job(
                repo,
                {
                    "id": "job-2",
                    "title": "Generic window job",
                    "issue": None,
                    "stage": "build",
                    "round": 1,
                    "branch": "factory/job-2",
                    "worktree": str(wt2),
                    "created_at": "2026-04-16T12:00:00+00:00",
                    "updated_at": "2026-04-16T12:10:00+00:00",
                    "stage_spans": [
                        {
                            "stage": "build",
                            "round": 1,
                            "agent": "builder",
                            "started_at": "2026-04-16T12:00:00+00:00",
                            "ended_at": "2026-04-16T12:10:00+00:00",
                        }
                    ],
                    "history": [],
                },
            )

            res = run_script("usage", "--repo", str(repo), "--db", str(db), "summary")
            self.assertEqual(res.returncode, 0, res.stderr)
            report = json.loads(res.stdout)

            self.assertAlmostEqual(report["by_job"]["job-1"]["totals"]["estimated_usd"], 0.30, places=4)
            self.assertAlmostEqual(report["by_job"]["job-2"]["totals"]["estimated_usd"], 0.60, places=4)
            self.assertAlmostEqual(report["unattributed"]["estimated_usd"], 0.30, places=4)

    def test_job_transitions_close_all_open_spans_and_skip_passive_spans(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = init_temp_repo(Path(tmp))
            res = run_script("job", "--repo", str(repo), "init", "span-test", "--title", "Span test")
            self.assertEqual(res.returncode, 0, res.stderr)

            # Append a closed record-span while the initial intake span is still open.
            res = run_script(
                "job",
                "--repo",
                str(repo),
                "record-span",
                "span-test",
                "--stage",
                "intake",
                "--agent",
                "intake",
                "--model",
                "claude-haiku-5.5",
                "--started-at",
                "2026-04-16T10:00:00+00:00",
                "--ended-at",
                "2026-04-16T10:01:00+00:00",
            )
            self.assertEqual(res.returncode, 0, res.stderr)

            # Transition to spec -> spec-approval -> needs-human -> rejected
            for stage in ("spec", "spec-approval", "needs-human", "rejected"):
                res = run_script("job", "--repo", str(repo), "transition", "span-test", stage)
                self.assertEqual(res.returncode, 0, res.stderr)
                status = json.loads(run_script("job", "--repo", str(repo), "status", "span-test").stdout)
                if stage in ("spec-approval", "needs-human", "rejected"):
                    open_spans = [s for s in status["stage_spans"] if s.get("ended_at") is None]
                    self.assertEqual(open_spans, [], f"Found open spans after entering {stage}: {open_spans}")
                    passive = [s for s in status["stage_spans"] if s.get("stage") in ("spec-approval", "needs-human", "rejected")]
                    self.assertEqual(passive, [], f"Passive span should not be opened for {stage}")

    def test_budget_alerts_only_emit_for_active_jobs(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            repo = init_temp_repo(root)
            cfg_path = repo / "factory" / "config.json"
            cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
            cfg["budgets"] = {"project_usd": 1000.0, "daily_usd": 1000.0, "per_job_usd": 0.01, "warn_ratio": 0.8}
            cfg_path.write_text(json.dumps(cfg, indent=2) + "\n", encoding="utf-8")

            db = root / "session-store.db"
            _create_db_with_events(
                db,
                sessions=[{"id": "s1", "cwd": str(repo)}],
                events=[
                    {"id": 1, "session_id": "s1", "turn_index": 1, "input_tokens": 100_000, "created_at": "2026-04-16T10:05:00+00:00"},
                ],
            )

            stages = ("build", "merged", "rejected", "cancelled", "abandoned", "needs-human")
            for st in stages:
                jid = f"job-{st}"
                _write_job(
                    repo,
                    {
                        "id": jid,
                        "title": f"Job {st}",
                        "issue": None,
                        "stage": st,
                        "round": 1,
                        "branch": f"factory/{jid}",
                        "worktree": str(root / "wt" / jid),
                        "created_at": "2026-04-16T10:00:00+00:00",
                        "updated_at": "2026-04-16T10:10:00+00:00",
                        "stage_spans": [
                            {"stage": "build", "round": 1, "started_at": "2026-04-16T10:00:00+00:00", "ended_at": "2026-04-16T10:10:00+00:00"}
                        ],
                        "history": [],
                    },
                )

            res = run_script("usage", "--repo", str(repo), "--db", str(db), "summary")
            self.assertEqual(res.returncode, 0, res.stderr)
            report = json.loads(res.stdout)

            job_alerts = [a for a in report["alerts"] if str(a.get("scope", "")).startswith("job:")]
            self.assertEqual(len(job_alerts), 1, report["alerts"])
            self.assertEqual(job_alerts[0]["scope"], "job:job-build")
            self.assertEqual(job_alerts[0]["job_id"], "job-build")
            self.assertEqual(job_alerts[0]["stage"], "build")
            # Historical spend is still retained in by_job for every job.
            for st in stages:
                self.assertGreater(report["by_job"][f"job-{st}"]["totals"]["estimated_usd"], 0.0)

    def test_dashboard_api_and_alert_ui_behavior(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            repo = init_temp_repo(root)
            shutil.copy2(REPO_ROOT / "factory" / "dashboard.html", repo / "factory" / "dashboard.html")
            db = root / "session-store.db"
            _create_db_with_events(
                db,
                sessions=[{"id": "s1", "cwd": str(repo)}],
                events=[
                    {"id": 1, "session_id": "s1", "turn_index": 1, "input_tokens": 100_000, "created_at": "2026-04-16T10:05:00+00:00"},
                ],
            )
            _write_job(
                repo,
                {
                    "id": "job-done",
                    "title": "Done",
                    "issue": None,
                    "stage": "merged",
                    "round": 1,
                    "branch": "factory/job-done",
                    "worktree": str(root / "wt" / "job-done"),
                    "created_at": "2026-04-16T10:00:00+00:00",
                    "updated_at": "2026-04-16T10:10:00+00:00",
                    "stage_spans": [
                        {"stage": "build", "round": 1, "started_at": "2026-04-16T10:00:00+00:00", "ended_at": "2026-04-16T10:10:00+00:00"}
                    ],
                    "history": [],
                },
            )

            dash_mod = _load_script_module("dashboard")
            server = ThreadingHTTPServer(("127.0.0.1", 0), dash_mod.make_handler(repo, str(db)))
            port = server.server_address[1]
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/usage", timeout=10) as resp:
                    usage_payload = json.loads(resp.read().decode("utf-8"))
                self.assertEqual(usage_payload["cost_basis"], "estimated_api_equivalent_usd")
                self.assertIn("unattributed", usage_payload)
                self.assertEqual([a for a in usage_payload["alerts"] if a["scope"] == "job:job-done"], [])

                req = urllib.request.Request(f"http://127.0.0.1:{port}/api/reconcile", method="POST", data=b"")
                with urllib.request.urlopen(req, timeout=10) as resp:
                    rec_payload = json.loads(resp.read().decode("utf-8"))
                self.assertIn("reconciled", rec_payload)
                self.assertIn("checked", rec_payload)

                with urllib.request.urlopen(f"http://127.0.0.1:{port}/", timeout=10) as resp:
                    html = resp.read().decode("utf-8")
                self.assertIn('id="reconcile-btn"', html)
                self.assertIn("Project Est. API-Equiv. Spend", html)

                # Exercise the dashboard JS alert filtering, sorting, capping, dismissal & auto-prune logic.
                node_bin = shutil.which("node")
                if node_bin:
                    script_match = re.search(r"<script>(.*?)</script>", html, re.S)
                    self.assertIsNotNone(script_match)
                    # Extract pure functions before DOM listeners by running them in a tiny Node harness.
                    harness = """
                    const fs = require('fs');
                    const html = fs.readFileSync(process.argv[1], 'utf8');
                    const m = html.match(/<script>([\\s\\S]*?)<\\/script>/);
                    const code = m[1].split('document.getElementById("modal-close")')[0];
                    const store = {};
                    global.window = { localStorage: {
                      getItem: (k) => (k in store ? store[k] : null),
                      setItem: (k, v) => { store[k] = String(v); },
                    }};
                    let alertsHtml = "";
                    global.document = { getElementById: (id) => ({
                      set innerHTML(v) { if (id === "alerts") alertsHtml = v; },
                      get innerHTML() { return alertsHtml; },
                    })};
                    eval(code);
                    const state = { jobs: [
                      { id: "a", stage: "build" },
                      { id: "b", stage: "build" },
                      { id: "c", stage: "build" },
                      { id: "done", stage: "merged" },
                    ]};
                    const usage = { alerts: [
                      { level: "WARN", scope: "job:a", job_id: "a", stage: "build", label: "Job a", current_usd: 4, limit_usd: 5, ratio: 0.8 },
                      { level: "EXCEEDED", scope: "job:b", job_id: "b", stage: "build", label: "Job b", current_usd: 6, limit_usd: 5, ratio: 1.2 },
                      { level: "EXCEEDED", scope: "project", label: "Project", current_usd: 50, limit_usd: 40, ratio: 1.25 },
                      { level: "EXCEEDED", scope: "job:done", job_id: "done", stage: "merged", label: "Job done", current_usd: 99, limit_usd: 5, ratio: 19.8 },
                    ]};
                    renderAlerts(usage, state);
                    const shownCount = (alertsHtml.match(/class="alert /g) || []).length;
                    if (shownCount !== 2) throw new Error("Expected max 2 visible alerts, got " + shownCount);
                    if (alertsHtml.includes("Job done")) throw new Error("Inactive job alert leaked");
                    if (!alertsHtml.includes("Show all 3")) throw new Error("Missing expand toggle");
                    const dismissed = new Set(["project|EXCEEDED", "stale|WARN"]);
                    const pruned = pruneDismissedKeys(dismissed, filterActiveAlerts(usage.alerts, state.jobs));
                    if (pruned.has("stale|WARN") || !pruned.has("project|EXCEEDED")) throw new Error("Auto-prune failed");
                    console.log("JS_OK");
                    """
                    nres = subprocess.run(
                        [node_bin, "-e", harness, str(repo / "factory" / "dashboard.html")],
                        text=True,
                        capture_output=True,
                        check=False,
                    )
                    self.assertEqual(nres.returncode, 0, nres.stderr or nres.stdout)
                    self.assertIn("JS_OK", nres.stdout)
            finally:
                server.shutdown()
                server.server_close()


if __name__ == "__main__":
    unittest.main()
