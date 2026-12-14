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

    def test_small_shared_usd_exact_conservation_and_duplicate_canonicalization(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            repo = init_temp_repo(root)
            for jid in ("job-a", "job-b", "job-c"):
                _write_job(
                    repo,
                    {
                        "id": jid,
                        "title": jid,
                        "issue": None,
                        "stage": "build",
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

            usage_mod = _load_script_module("usage")
            cfg = usage_mod.load_config(repo)
            # 70 uncached input tokens at $3/1M = $0.00021 split across 3 jobs ($0.00007 each).
            # Include a duplicate event with identical id to verify canonical dedup in both totals & attribution.
            raw_ev = {
                "id": 999,
                "session_id": "s1",
                "turn_index": 1,
                "model": "default",
                "input_tokens": 70,
                "output_tokens": 0,
                "cache_read_tokens": 0,
                "cache_write_tokens": 0,
                "reasoning_tokens": 0,
                "request_multiplier": 0.0,
                "duration_ms": 100,
                "created_at": "2026-04-16T10:05:00+00:00",
                "cwd": str(repo),
                "estimated_usd": 0.00021,
            }
            events = [dict(raw_ev), dict(raw_ev)]
            report = usage_mod.aggregate_records(events, cfg, repo, events)
            self.assertEqual(report["totals"]["api_calls"], 1)
            self.assertEqual(report["totals"]["estimated_usd"], 0.0002)

            sum_jobs = round(sum(j["totals"]["estimated_usd"] for j in report["by_job"].values()), 4)
            unattr = report["unattributed"]["estimated_usd"]
            self.assertEqual(round(sum_jobs + unattr, 4), report["totals"]["estimated_usd"])
            # Deterministic largest-remainder: job-a and job-b get $0.0001, job-c gets $0.0000
            self.assertEqual(report["by_job"]["job-a"]["totals"]["estimated_usd"], 0.0001)
            self.assertEqual(report["by_job"]["job-b"]["totals"]["estimated_usd"], 0.0001)
            self.assertEqual(report["by_job"]["job-c"]["totals"]["estimated_usd"], 0.0)

    def test_legacy_open_passive_span_with_agent_id_does_not_extend_to_now(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            repo = init_temp_repo(root)
            # Active job with a legacy open passive span (ended_at=None) carrying explicit agent_id
            _write_job(
                repo,
                {
                    "id": "job-legacy-passive",
                    "title": "Legacy passive span",
                    "issue": None,
                    "stage": "build",
                    "round": 1,
                    "branch": "factory/job-legacy-passive",
                    "worktree": str(root / "wt" / "job-legacy-passive"),
                    "created_at": "2026-04-16T10:00:00+00:00",
                    "updated_at": "2026-04-16T10:05:00+00:00",
                    "stage_spans": [
                        {
                            "stage": "needs-human",
                            "round": 1,
                            "agent_id": "agent-shared",
                            "started_at": "2026-04-16T10:00:00+00:00",
                            "ended_at": None,
                        }
                    ],
                    "history": [],
                },
            )
            # Legitimate later job executing with the same agent_id
            _write_job(
                repo,
                {
                    "id": "job-real-exec",
                    "title": "Real exec",
                    "issue": None,
                    "stage": "build",
                    "round": 1,
                    "branch": "factory/job-real-exec",
                    "worktree": str(root / "wt" / "job-real-exec"),
                    "created_at": "2026-04-16T11:00:00+00:00",
                    "updated_at": "2026-04-16T11:10:00+00:00",
                    "stage_spans": [
                        {
                            "stage": "build",
                            "round": 1,
                            "agent_id": "agent-shared",
                            "started_at": "2026-04-16T11:00:00+00:00",
                            "ended_at": "2026-04-16T11:10:00+00:00",
                        }
                    ],
                    "history": [],
                },
            )

            db = root / "session-store.db"
            _create_db_with_events(
                db,
                sessions=[{"id": "s1", "cwd": str(repo)}],
                events=[
                    {
                        "id": 1,
                        "session_id": "s1",
                        "turn_index": 1,
                        "agent_id": "agent-shared",
                        "input_tokens": 100_000,
                        "created_at": "2026-04-16T11:05:00+00:00",
                    }
                ],
            )
            res = run_script("usage", "--repo", str(repo), "--db", str(db), "summary")
            self.assertEqual(res.returncode, 0, res.stderr)
            report = json.loads(res.stdout)
            self.assertEqual(report["by_job"]["job-legacy-passive"]["totals"]["estimated_usd"], 0.0)
            self.assertEqual(report["by_job"]["job-real-exec"]["totals"]["estimated_usd"], 0.3)

    def test_dashboard_api_and_alert_ui_behavior(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            repo = init_temp_repo(root)
            shutil.copy2(REPO_ROOT / "factory" / "dashboard.html", repo / "factory" / "dashboard.html")
            db = root / "session-store.db"
            # Seed >$5 spend (2,000,000 input tokens at $3/1M = $6.00 each) on both an active and an inactive job.
            _create_db_with_events(
                db,
                sessions=[
                    {"id": "s-done", "cwd": str(root / "wt" / "job-done")},
                    {"id": "s-active", "cwd": str(root / "wt" / "job-active")},
                ],
                events=[
                    {"id": 1, "session_id": "s-done", "turn_index": 1, "input_tokens": 2_000_000, "created_at": "2026-04-16T10:05:00+00:00"},
                    {"id": 2, "session_id": "s-active", "turn_index": 1, "input_tokens": 2_000_000, "created_at": "2026-04-16T10:05:00+00:00"},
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
            _write_job(
                repo,
                {
                    "id": "job-active",
                    "title": "Active Over Budget",
                    "issue": None,
                    "stage": "build",
                    "round": 1,
                    "branch": "factory/job-active",
                    "worktree": str(root / "wt" / "job-active"),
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
                self.assertEqual(usage_payload["by_job"]["job-done"]["totals"]["estimated_usd"], 6.0)
                self.assertEqual(usage_payload["by_job"]["job-active"]["totals"]["estimated_usd"], 6.0)
                self.assertEqual([a for a in usage_payload["alerts"] if a["scope"] == "job:job-done"], [])
                active_alerts = [a for a in usage_payload["alerts"] if a["scope"] == "job:job-active"]
                self.assertEqual(len(active_alerts), 1)
                self.assertEqual(active_alerts[0]["level"], "EXCEEDED")

                with urllib.request.urlopen(f"http://127.0.0.1:{port}/", timeout=10) as resp:
                    html = resp.read().decode("utf-8")
                self.assertIn('id="reconcile-btn"', html)
                self.assertIn("Project Est. API-Equiv. Spend", html)
                self.assertIn("overflow-wrap: anywhere", html)
                self.assertIn("X-Erwin-Dashboard", html)

                # Exercise the full dashboard JS (including event listeners, live focus/scroll preservation,
                # localStorage failure resilience, and reconcileNow error/partial-offline/invalid-JSON/success states).
                node_bin = shutil.which("node")
                self.assertIsNotNone(
                    node_bin,
                    "node is required to execute behavioral dashboard.html alert/reconcile JS tests",
                )
                harness = r"""
                    const fs = require('fs');
                    const html = fs.readFileSync(process.argv[1], 'utf8');
                    const m = html.match(/<script>([\s\S]*?)<\/script>/);
                    if (!m) throw new Error("Missing script block");
                    // Strip the final auto-boot calls (refresh(); setInterval(...)) so the harness drives them explicitly.
                    const code = m[1].replace(/refresh\(\);\s*setInterval\(refresh,\s*5000\);\s*$/, '');

                    const store = {};
                    let failStorageWrites = false;
                    global.window = {
                      localStorage: {
                        getItem: (k) => (k in store ? store[k] : null),
                        setItem: (k, v) => {
                          if (failStorageWrites) throw new Error("QuotaExceededError");
                          store[k] = String(v);
                        },
                      },
                    };

                    let focusedBtn = null;
                    let alertsRenderCount = 0;
                    let alertsListEl = null;
                    const listeners = {};
                    const fetchCalls = [];

                    function parseButtons(htmlStr, container) {
                      const btns = [];
                      const re = /<button([^>]*)>([\s\S]*?)<\/button>/g;
                      let match;
                      while ((match = re.exec(htmlStr)) !== null) {
                        const attrs = match[1];
                        const actionM = attrs.match(/data-action="([^"]+)"/);
                        const keyM = attrs.match(/data-alert-key="([^"]+)"/);
                        const ariaM = attrs.match(/aria-label="([^"]+)"/);
                        const btn = {
                          dataset: { action: actionM ? actionM[1] : undefined, alertKey: keyM ? keyM[1] : undefined },
                          ariaLabel: ariaM ? ariaM[1] : undefined,
                          text: match[2],
                          closest: (sel) => {
                            if (sel === "button[data-action]" && actionM) return btn;
                            if (sel === "#alerts") return container;
                            return null;
                          },
                          focus: () => {
                            focusedBtn = btn;
                            global.document.activeElement = btn;
                          },
                        };
                        btns.push(btn);
                      }
                      return btns;
                    }

                    const elements = {};
                    function makeEl(id) {
                      const classes = new Set();
                      let _html = "";
                      let _btns = [];
                      const el = {
                        id,
                        disabled: false,
                        textContent: "",
                        focus: () => {
                          focusedBtn = el;
                          global.document.activeElement = el;
                        },
                        classList: {
                          add: (c) => classes.add(c),
                          remove: (c) => classes.delete(c),
                          contains: (c) => classes.has(c),
                        },
                        addEventListener: (ev, fn) => { listeners[`${id}:${ev}`] = fn; },
                        contains: (node) => _btns.includes(node),
                        set innerHTML(v) {
                          _html = v;
                          if (id === "alerts") {
                            alertsRenderCount += 1;
                            _btns = parseButtons(v, el);
                            alertsListEl = v.includes('class="alerts-list') ? { scrollTop: 0 } : null;
                          }
                        },
                        get innerHTML() { return _html; },
                        querySelector: (sel) => {
                          if (sel === ".alerts-list") return alertsListEl;
                          if (sel === 'button[data-action="toggle"]') return _btns.find(b => b.dataset.action === "toggle") || null;
                          if (sel === 'button[data-action="dismiss"]') return _btns.find(b => b.dataset.action === "dismiss") || null;
                          if (sel === 'button[data-action="restore"]') return _btns.find(b => b.dataset.action === "restore") || null;
                          return null;
                        },
                        querySelectorAll: (sel) => {
                          if (sel === 'button[data-action="dismiss"]') return _btns.filter(b => b.dataset.action === "dismiss");
                          return [];
                        },
                      };
                      elements[id] = el;
                      return el;
                    }

                    global.document = {
                      activeElement: null,
                      getElementById: (id) => elements[id] || makeEl(id),
                    };

                    let fetchQueue = [];
                    global.fetch = async (url, opts) => {
                      fetchCalls.push({ url, opts });
                      const next = fetchQueue.shift();
                      if (!next) return { ok: true, status: 200, json: async () => ({ jobs: [], alerts: [], totals: {} }) };
                      if (next instanceof Error) throw next;
                      return next;
                    };

                    eval(code + `
                    (async () => {
                      const state = {
                        repo: "K0V4C/Erwin",
                        supported_platforms: ["linux"],
                        checkpoint: { interval_minutes: 30, content: null },
                        escalation: { owners: ["@K0V4C"] },
                        steps: {},
                        review_panel: {},
                        jobs: [
                          { id: "a", stage: "build" },
                          { id: "b", stage: "build" },
                          { id: "c", stage: "build" },
                          { id: "done", stage: "merged" },
                        ],
                      };
                      const usage = {
                        totals: { estimated_usd: 50, total_tokens: 1000, input_tokens: 500, output_tokens: 500, cache_read_tokens: 0, cache_hit_ratio: 0, premium_requests: 1, api_calls: 1 },
                        unattributed: { estimated_usd: 0 },
                        budgets: { project_usd: 40 },
                        by_model: {},
                        by_contributor: {},
                        by_day: [],
                        by_job: {},
                        alerts: [
                          { level: "WARN", scope: "job:a", job_id: "a", stage: "build", label: "Job a", current_usd: 4, limit_usd: 5, ratio: 0.8 },
                          { level: "EXCEEDED", scope: "job:b", job_id: "b", stage: "build", label: "Job b", current_usd: 6, limit_usd: 5, ratio: 1.2 },
                          { level: "EXCEEDED", scope: "project", label: "Project", current_usd: 50, limit_usd: 40, ratio: 1.25 },
                          { level: "EXCEEDED", scope: "job:done", job_id: "done", stage: "merged", label: "Job done", current_usd: 99, limit_usd: 5, ratio: 19.8 },
                        ],
                      };

                      // 1) Initial refresh: sends X-Erwin-Dashboard header on /api/state, max 2 visible, inactive filtered out
                      fetchQueue = [
                        { ok: true, status: 200, json: async () => state },
                        { ok: true, status: 200, json: async () => usage },
                      ];
                      await refresh();
                      const stateCall = fetchCalls.find(c => c.url === "/api/state");
                      if (!stateCall || !stateCall.opts || !stateCall.opts.headers || stateCall.opts.headers["X-Erwin-Dashboard"] !== "1") {
                        throw new Error("Expected X-Erwin-Dashboard header on /api/state");
                      }
                      const alertsEl = document.getElementById("alerts");
                      const shownCount = (alertsEl.innerHTML.match(/class="alert /g) || []).length;
                      if (shownCount !== 2) throw new Error("Expected max 2 visible alerts, got " + shownCount);
                      if (alertsEl.innerHTML.includes("Job done")) throw new Error("Inactive job alert leaked");
                      if (!alertsEl.innerHTML.includes("Show all 3")) throw new Error("Missing expand toggle");
                      if (!alertsEl.innerHTML.includes('aria-label="Dismiss Project EXCEEDED alert"')) {
                        throw new Error("Missing descriptive dismiss aria-label");
                      }

                      // 2) Click toggle via real click listener -> expands to 3 & restores focus to toggle
                      const toggleBtn = alertsEl.querySelector('button[data-action="toggle"]');
                      listeners["alerts:click"]({ target: toggleBtn });
                      if ((alertsEl.innerHTML.match(/class="alert /g) || []).length !== 3) throw new Error("Expand failed");
                      if (!focusedBtn || focusedBtn.dataset.action !== "toggle") throw new Error("Toggle focus not restored");

                      // 3) Unchanged 5s refresh must NOT re-render or reset scrollTop
                      alertsListEl.scrollTop = 85;
                      const countBefore = alertsRenderCount;
                      renderAlerts(usage, state);
                      if (alertsRenderCount !== countBefore) throw new Error("Unchanged refresh re-rendered alerts");
                      if (alertsListEl.scrollTop !== 85) throw new Error("scrollTop was reset on unchanged refresh");

                      // 3b) Data-changing refresh while a dismiss button is focused preserves focus by alertKey
                      const dismissBtnsBefore = alertsEl.querySelectorAll('button[data-action="dismiss"]');
                      const jobBDismiss = dismissBtnsBefore.find(b => b.dataset.alertKey === "job:b|EXCEEDED");
                      if (!jobBDismiss) throw new Error("Missing job:b dismiss button");
                      jobBDismiss.focus();
                      const updatedUsage = JSON.parse(JSON.stringify(usage));
                      updatedUsage.alerts[1].current_usd = 7.5;
                      updatedUsage.alerts[1].ratio = 1.5;
                      renderAlerts(updatedUsage, state);
                      if (!document.activeElement || document.activeElement.dataset.alertKey !== "job:b|EXCEEDED") {
                        throw new Error("Focus lost on data-changing refresh");
                      }

                      // 3c) Data-changing refresh where focused alert disappears moves focus to surviving dismiss button
                      const fewerUsage = JSON.parse(JSON.stringify(updatedUsage));
                      fewerUsage.alerts = fewerUsage.alerts.filter(a => a.scope !== "job:b");
                      renderAlerts(fewerUsage, state);
                      if (!document.activeElement || document.activeElement.dataset.action !== "dismiss") {
                        throw new Error("Focus not moved to surviving alert when focused alert disappeared");
                      }

                      // 3d) Final focused alert disappears and alert list empties -> focus moves to stable header control
                      const singleUsage = JSON.parse(JSON.stringify(usage));
                      singleUsage.alerts = [usage.alerts[0]];
                      renderAlerts(singleUsage, state);
                      const lastDismiss = alertsEl.querySelector('button[data-action="dismiss"]');
                      if (!lastDismiss) throw new Error("Missing final alert dismiss button");
                      lastDismiss.focus();
                      const emptyUsage = JSON.parse(JSON.stringify(usage));
                      emptyUsage.alerts = [];
                      renderAlerts(emptyUsage, state);
                      if (alertsEl.innerHTML !== "") throw new Error("Expected empty alert container");
                      if (document.activeElement !== document.getElementById("refresh-btn")) {
                        throw new Error("Expected focus to move to #refresh-btn when final alert disappeared");
                      }

                      // Restore full alerts list before dismissal tests
                      renderAlerts(usage, state);

                      // 4) Simulate localStorage write failure -> in-memory dismissal must stay authoritative across refreshes
                      failStorageWrites = true;
                      const firstDismiss = alertsEl.querySelector('button[data-action="dismiss"]');
                      listeners["alerts:click"]({ target: firstDismiss });
                      if ((alertsEl.innerHTML.match(/class="alert /g) || []).length !== 2) throw new Error("Dismiss failed");
                      if (!alertsEl.innerHTML.includes("Restore 1 dismissed")) throw new Error("Missing restore button");
                      if (!focusedBtn || focusedBtn.dataset.action !== "dismiss") throw new Error("Dismiss focus not restored");
                      lastAlertsSignature = null;
                      renderAlerts(usage, state);
                      if ((alertsEl.innerHTML.match(/class="alert /g) || []).length !== 2) {
                        throw new Error("Stale localStorage overrode in-memory dismissal");
                      }

                      // 5) Restore dismissed alerts via click listener
                      const restoreBtn = alertsEl.querySelector('button[data-action="restore"]');
                      listeners["alerts:click"]({ target: restoreBtn });
                      if ((alertsEl.innerHTML.match(/class="alert /g) || []).length !== 3) throw new Error("Restore failed");

                      // 6) Test reconcileNow headers, error, invalid JSON, partial offline success, empty, and success states
                      const statusEl = document.getElementById("reconcile-status");
                      // 6a) Total error response (HTTP 500 or checked=0 & errors)
                      fetchQueue = [
                        { ok: true, status: 200, json: async () => ({ checked: 0, reconciled: [], offline_fallback: true, errors: ["reconcile timed out"] }) },
                        { ok: true, status: 200, json: async () => state },
                        { ok: true, status: 200, json: async () => usage },
                      ];
                      await reconcileNow();
                      const postCall = fetchCalls.find(c => c.url === "/api/reconcile");
                      if (!postCall || !postCall.opts || !postCall.opts.headers || postCall.opts.headers["X-Erwin-Dashboard"] !== "1") {
                        throw new Error("Expected X-Erwin-Dashboard header on /api/reconcile");
                      }
                      if (!statusEl.textContent.includes("Reconcile failed: reconcile timed out")) {
                        throw new Error("Expected reconcile error message, got: " + statusEl.textContent);
                      }
                      if (!statusEl.classList.contains("error")) throw new Error("Expected error class on status");

                      // 6b) Partial offline success (verified merges via local git + GitHub warning)
                      fetchQueue = [
                        { ok: true, status: 200, json: async () => ({ checked: 3, reconciled: [{ id: "j1", pr_number: 80 }], offline_fallback: true, errors: ["gh CLI not found"] }) },
                        { ok: true, status: 200, json: async () => state },
                        { ok: true, status: 200, json: async () => usage },
                      ];
                      await reconcileNow();
                      if (!statusEl.textContent.includes("Checked 3 jobs · 1 newly merged (#80) via local git") || !statusEl.textContent.includes("GitHub lookup warning: gh CLI not found")) {
                        throw new Error("Expected partial offline success message, got: " + statusEl.textContent);
                      }
                      if (!statusEl.classList.contains("warn") || statusEl.classList.contains("error")) {
                        throw new Error("Expected warn class (not error) for partial offline success");
                      }

                      // 6b2) Partial online success (verified merges + targeted lookup warning with offline_fallback=false)
                      fetchQueue = [
                        { ok: true, status: 200, json: async () => ({ checked: 4, reconciled: [{ id: "j1", pr_number: 80 }], offline_fallback: false, errors: ["targeted PR lookup cap (5) reached; deferred 1 PR(s)"] }) },
                        { ok: true, status: 200, json: async () => state },
                        { ok: true, status: 200, json: async () => usage },
                      ];
                      await reconcileNow();
                      if (!statusEl.textContent.includes("Checked 4 jobs · 1 newly merged (#80)") || !statusEl.textContent.includes("warning: targeted PR lookup cap")) {
                        throw new Error("Expected partial online success message, got: " + statusEl.textContent);
                      }
                      if (!statusEl.classList.contains("warn") || statusEl.classList.contains("error")) {
                        throw new Error("Expected warn class (not error) for partial online success");
                      }

                      // 6c) Invalid JSON syntax AND valid JSON of wrong shape ({}, [], wrong field types) -> explicit error, NOT fake zero success
                      for (const badResp of [
                        { ok: true, status: 200, json: async () => { throw new SyntaxError("Unexpected token"); } },
                        { ok: true, status: 200, json: async () => ({}) },
                        { ok: true, status: 200, json: async () => ([]) },
                        { ok: true, status: 200, json: async () => ({ checked: "oops", reconciled: [] }) },
                      ]) {
                        fetchQueue = [badResp];
                        await reconcileNow();
                        if (!statusEl.textContent.includes("Reconcile failed: invalid server response")) {
                          throw new Error("Expected invalid server response error, got: " + statusEl.textContent);
                        }
                        if (!statusEl.classList.contains("error")) throw new Error("Expected error class on malformed JSON payload");
                      }

                      // 6d) Empty success response
                      fetchQueue = [
                        { ok: true, status: 200, json: async () => ({ checked: 4, reconciled: [], offline_fallback: false, errors: [] }) },
                        { ok: true, status: 200, json: async () => state },
                        { ok: true, status: 200, json: async () => usage },
                      ];
                      await reconcileNow();
                      if (statusEl.textContent !== "Checked 4 jobs · 0 newly merged") {
                        throw new Error("Expected empty status message, got: " + statusEl.textContent);
                      }
                      if (statusEl.classList.contains("error") || statusEl.classList.contains("warn")) {
                        throw new Error("Unexpected error/warn class on clean empty result");
                      }

                      // 6e) Non-empty success response with PR numbers
                      fetchQueue = [
                        { ok: true, status: 200, json: async () => ({ checked: 4, reconciled: [{ id: "j1", pr_number: 80 }, { id: "j2", pr_number: 88 }], offline_fallback: false, errors: [] }) },
                        { ok: true, status: 200, json: async () => state },
                        { ok: true, status: 200, json: async () => usage },
                      ];
                      await reconcileNow();
                      if (!statusEl.textContent.includes("Checked 4 jobs · 2 newly merged (#80, #88)")) {
                        throw new Error("Expected reconciled summary, got: " + statusEl.textContent);
                      }
                      if (reconcileStatusTimer) clearTimeout(reconcileStatusTimer);
                      console.log("JS_OK");
                    })().catch(err => {
                      console.error(err);
                      process.exit(1);
                    });
                    `);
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

    def test_combined_multi_session_small_usd_and_summary_half_unit_conservation(self) -> None:
        """Verify combined keeps local rows unrounded until aggregation and summary agrees at half-unit boundaries."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            repo = init_temp_repo(root)
            db = root / "session-store.db"

            # (a) Two separate local sessions at $0.00004 each -> sum is $0.00008 -> rounds to $0.0001
            # Pricing for default model: $3.00 / 1M input tokens -> 13.333... Wait: gpt-6.2-sol is $2/1M input?
            # Let's use explicit model from config (default input_per_1m=3.0 -> 20 tokens = $0.00006, 13 tokens = $0.000039).
            # With gpt-5.3-codex / default let's read config pricing or use exact 13 tokens at $3/1M ($0.000039 * 2 = $0.000078 -> $0.0001).
            _create_db_with_events(
                db,
                sessions=[
                    {"id": "s-small-1", "cwd": str(repo)},
                    {"id": "s-small-2", "cwd": str(repo)},
                ],
                events=[
                    {"id": 1, "session_id": "s-small-1", "model": "default", "input_tokens": 13, "output_tokens": 0, "created_at": "2026-04-16T10:01:00Z"},
                    {"id": 2, "session_id": "s-small-2", "model": "default", "input_tokens": 13, "output_tokens": 0, "created_at": "2026-04-16T10:02:00Z"},
                ],
            )
            _write_job(
                repo,
                {
                    "id": "small-job",
                    "title": "Small USD job",
                    "stage": "build",
                    "round": 1,
                    "branch": "factory/small-job",
                    "worktree": str(root / "wt" / "small-job"),
                    "created_at": "2026-04-16T10:00:00+00:00",
                    "updated_at": "2026-04-16T10:10:00+00:00",
                    "stage_spans": [
                        {"stage": "build", "round": 1, "started_at": "2026-04-16T10:00:00+00:00", "ended_at": "2026-04-16T10:10:00+00:00"}
                    ],
                    "history": [],
                },
            )
            res_comb = run_script("usage", "--repo", str(repo), "--db", str(db), "combined")
            self.assertEqual(res_comb.returncode, 0, res_comb.stderr)
            comb = json.loads(res_comb.stdout)
            self.assertEqual(comb["totals"]["estimated_usd"], 0.0001)
            self.assertEqual(comb["by_job"]["small-job"]["totals"]["estimated_usd"], 0.0001)
            self.assertEqual(comb["unattributed"]["estimated_usd"], 0.0)

            # (b) Exact half-unit boundary ($0.00035): override model pricing to $1.00/1M input so 350 tokens = exact $0.00035.
            (repo / "factory" / "config.local.json").write_text(
                json.dumps(
                    {
                        "pricing": {
                            "models": {
                                "half-unit-model": {
                                    "input_per_1m": 1.0,
                                    "output_per_1m": 1.0,
                                    "cache_read_per_1m": 0.0,
                                    "cache_write_per_1m": 0.0,
                                }
                            }
                        }
                    }
                ),
                encoding="utf-8",
            )
            db_half = root / "half-unit.db"
            _create_db_with_events(
                db_half,
                sessions=[{"id": "s-half", "cwd": str(repo)}],
                events=[
                    {"id": 1, "session_id": "s-half", "model": "half-unit-model", "input_tokens": 350, "output_tokens": 0, "created_at": "2026-04-16T10:03:00Z"},
                ],
            )
            res_sum = run_script("usage", "--repo", str(repo), "--db", str(db_half), "summary")
            self.assertEqual(res_sum.returncode, 0, res_sum.stderr)
            summary = json.loads(res_sum.stdout)
            expected_half = round(0.00035, 4)
            self.assertEqual(summary["totals"]["estimated_usd"], expected_half)
            self.assertEqual(summary["by_job"]["small-job"]["totals"]["estimated_usd"], expected_half)
            self.assertEqual(summary["unattributed"]["estimated_usd"], 0.0)


if __name__ == "__main__":
    unittest.main()
