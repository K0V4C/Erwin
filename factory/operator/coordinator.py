"""Two-maintainer operator coordinator: disabled/shadow/live modes, capacity reservation, handoffs, and recovery."""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import random
import sqlite3
import subprocess
import sys
import uuid
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Protocol

from factory.operator.comments import (
    OperatorComment,
    reconcile_comment_targets,
    render_operator_comment,
)
from factory.operator.config import OperatorConfig, normalize_owner
from factory.operator.gates import (
    ClaimInfo,
    DeterministicGateResults,
    build_panel_dispatch_plan,
    compute_initial_deadline,
    evaluate_ci_terminal_pass,
    evaluate_claim_and_peer_eligibility,
    evaluate_issue_trust,
    evaluate_merge_gate,
    evaluate_same_sha_supersede,
    evaluate_timebox,
    evaluate_trust_and_holds,
    format_iso_utc,
    infer_required_surfaces,
    parse_iso_utc,
    validate_formal_council_result,
)
from factory.operator.github_client import (
    CanonicalReadError,
    GitHubClient,
    IssueRecord,
    PrBundle,
    ShadowGitHubClient,
)
from factory.operator.state import (
    CapacityRecord,
    CouncilEvidence,
    GitRemoteClaimsProvider,
    IssueDeadlineRecord,
    LocalOperatorJournal,
    ReadOnlySharedStateStore,
    SharedPrRecord,
    SharedStateConflictError,
    SharedStateStore,
    SlotLease,
)


@dataclass(frozen=True)
class BudgetCheckResult:
    ok: bool
    reason: str = ""
    daily_spend_usd: float = 0.0
    daily_budget_usd: float = 0.0
    alert_emitted: bool = False


class IssueDispatcher(Protocol):
    supports_pre_claim_author_verification: bool

    def admit_issue(self, issue_number: int) -> dict[str, Any]: ...


class CouncilRunner(Protocol):
    def run_council(self, pr: PrBundle, worktree_path: Path, plan: Any) -> dict[str, Any]: ...


class FixRunner(Protocol):
    def run_fix(self, pr: PrBundle, target_ids: list[str], writer_route: str) -> dict[str, Any]: ...


def check_telemetry_and_budget(
    config: OperatorConfig,
    journal: LocalOperatorJournal | None,
    *,
    now: dt.datetime,
    usage_summary_fn: Callable[[], dict[str, Any]] | None = None,
) -> BudgetCheckResult:
    """Fail-closed check of pinned read-only Copilot session SQLite schema and actual usage JSON."""
    db_path = config.session_db_path.resolve()
    if not db_path.is_file():
        return _budget_fail(config, journal, now, f"session telemetry DB missing: {db_path}")

    try:
        uri = f"file:{db_path.as_posix()}?mode=ro"
        with closing(sqlite3.connect(uri, uri=True, timeout=5.0)) as conn:
            tables = {
                row[0]
                for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
            }
    except sqlite3.Error as exc:
        return _budget_fail(config, journal, now, f"cannot read session telemetry DB: {exc}")

    missing = sorted({"sessions", "assistant_usage_events"} - tables)
    if missing:
        return _budget_fail(config, journal, now, f"session telemetry DB missing table(s): {', '.join(missing)}")

    if usage_summary_fn is None:
        usage_script = config.repo_root / "factory" / "bin" / "usage"
        try:
            proc = subprocess.run(
                [
                    sys.executable,
                    str(usage_script),
                    "--repo",
                    str(config.repo_root),
                    "--db",
                    str(db_path),
                    "summary",
                    "--format",
                    "json",
                ],
                text=True,
                encoding="utf-8",
                capture_output=True,
                timeout=30,
                check=False,
            )
            if proc.returncode != 0:
                return _budget_fail(config, journal, now, f"usage summary failed ({proc.returncode})")
            summary = json.loads(proc.stdout)
        except Exception as exc:
            return _budget_fail(config, journal, now, f"usage summary unavailable: {exc}")
    else:
        try:
            summary = usage_summary_fn()
        except Exception as exc:
            return _budget_fail(config, journal, now, f"usage summary error: {exc}")

    if (
        not isinstance(summary, dict)
        or not isinstance(summary.get("budgets"), dict)
        or not isinstance(summary.get("by_day"), list)
        or not isinstance(summary.get("alerts"), list)
    ):
        return _budget_fail(
            config,
            journal,
            now,
            "usage summary missing required schema keys (budgets, by_day, alerts)",
        )

    utc_day = now.astimezone(dt.timezone.utc).strftime("%Y-%m-%d")
    today_usd = 0.0
    for day_entry in summary["by_day"]:
        if isinstance(day_entry, dict) and day_entry.get("date") == utc_day:
            today_usd = float(day_entry.get("estimated_usd", 0.0))
            break

    effective_daily_cap = float(summary["budgets"].get("daily_usd") or config.daily_budget_usd)
    for alert in summary["alerts"]:
        if (
            isinstance(alert, dict)
            and str(alert.get("level", "")).upper() == "EXCEEDED"
            and str(alert.get("scope", "")) in {"daily", "project"}
        ):
            return _budget_fail(
                config,
                journal,
                now,
                f"budget alert EXCEEDED ({alert.get('scope')}: {alert.get('current_usd')} >= {alert.get('limit_usd')} USD)",
                daily_spend=today_usd,
                daily_cap=effective_daily_cap,
            )

    if today_usd >= effective_daily_cap:
        return _budget_fail(
            config,
            journal,
            now,
            f"daily budget exceeded ({today_usd:.2f} >= {effective_daily_cap:.2f} USD)",
            daily_spend=today_usd,
            daily_cap=effective_daily_cap,
        )

    return BudgetCheckResult(
        ok=True,
        daily_spend_usd=today_usd,
        daily_budget_usd=effective_daily_cap,
    )


def _budget_fail(
    config: OperatorConfig,
    journal: LocalOperatorJournal | None,
    now: dt.datetime,
    reason: str,
    *,
    daily_spend: float = 0.0,
    daily_cap: float | None = None,
) -> BudgetCheckResult:
    utc_day = now.astimezone(dt.timezone.utc).strftime("%Y-%m-%d")
    alert_emitted = False
    if journal is not None and journal.get_meta("budget_alert_date") != utc_day:
        journal.set_meta("budget_alert_date", utc_day)
        alert_emitted = True
    return BudgetCheckResult(
        ok=False,
        reason=reason,
        daily_spend_usd=daily_spend,
        daily_budget_usd=daily_cap if daily_cap is not None else config.daily_budget_usd,
        alert_emitted=alert_emitted,
    )


def compute_retry_delay_seconds(
    attempt: int,
    base_seconds: float = 30.0,
    *,
    rng: random.Random | None = None,
) -> float:
    gen = rng or random.Random()
    jitter = gen.uniform(-0.20, 0.20)
    return max(1.0, base_seconds * (2 ** max(0, attempt - 1)) * (1.0 + jitter))


def _action_fingerprint(*parts: Any) -> str:
    raw = json.dumps(parts, sort_keys=True, default=str)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:24]


class OperatorCoordinator:
    """Unified two-maintainer operator coordinator."""

    def __init__(
        self,
        config: OperatorConfig,
        *,
        github_client: GitHubClient | None = None,
        shared_state: SharedStateStore | None = None,
        journal: LocalOperatorJournal | None = None,
        claims_provider: Callable[[], dict[int, ClaimInfo]] | None = None,
        gate_results_provider: Callable[[PrBundle], DeterministicGateResults] | None = None,
        question_evaluator: Callable[[PrBundle, CouncilEvidence, Any], bool] | None = None,
        council_runner: CouncilRunner | None = None,
        fix_runner: FixRunner | None = None,
        issue_dispatcher: IssueDispatcher | None = None,
        usage_summary_fn: Callable[[], dict[str, Any]] | None = None,
        clock: Callable[[], dt.datetime] | None = None,
        active_job_worktrees: Callable[[int], Path | None] | None = None,
        worktree_prepare_fn: Callable[[PrBundle, Path], None] | None = None,
        worktree_cleanup_fn: Callable[[Path], None] | None = None,
        remote: str = "origin",
    ) -> None:
        self.config = config
        self._clock = clock or (lambda: dt.datetime.now(dt.timezone.utc))
        self._gate_results_provider = gate_results_provider
        self._question_evaluator = question_evaluator or (lambda pr, ev, rec: False)
        self._council_runner = council_runner
        self._fix_runner = fix_runner
        self._issue_dispatcher = issue_dispatcher
        self._usage_summary_fn = usage_summary_fn
        self._active_job_worktrees = active_job_worktrees or (lambda pr_num: None)
        self._worktree_prepare_fn = worktree_prepare_fn
        self._worktree_cleanup_fn = worktree_cleanup_fn
        self.shadow_audit: list[dict[str, Any]] = []

        if config.mode == "disabled":
            self.github: GitHubClient | None = None
            self.shared_state: SharedStateStore | None = None
            self.journal: LocalOperatorJournal | None = journal
            self._claims_provider: Callable[[], dict[int, ClaimInfo]] | None = None
        elif config.mode == "shadow":
            if github_client is None:
                raise ValueError("Shadow mode requires a read-capable github_client.")
            self.github = ShadowGitHubClient(github_client, audit_sink=self.shadow_audit)
            self.shared_state = ReadOnlySharedStateStore(shared_state) if shared_state is not None else None
            self.journal = journal
            self._claims_provider = claims_provider or GitRemoteClaimsProvider(config.repo_root, remote=remote)
        else:
            if github_client is None:
                raise ValueError("Live mode requires a github_client.")
            self.github = github_client
            self.shared_state = shared_state
            self.journal = journal or LocalOperatorJournal(config.state_dir)
            self._claims_provider = claims_provider or GitRemoteClaimsProvider(config.repo_root, remote=remote)

    def _now(self) -> dt.datetime:
        return self._clock().astimezone(dt.timezone.utc)

    def _verify_identity(self) -> str:
        """Fail-closed identity check against canonical gh api user login."""
        assert self.github is not None
        live_login = self.github.get_authenticated_login()
        canonical = normalize_owner(live_login, self.config.trusted_owners)
        if canonical is None:
            raise CanonicalReadError(
                f"Authenticated GitHub login {live_login!r} is not a trusted owner ({self.config.trusted_owners})"
            )
        if canonical != self.config.operator:
            raise CanonicalReadError(
                f"Authenticated GitHub login {canonical!r} does not match configured operator {self.config.operator!r}"
            )
        return canonical

    def _is_pr_parked(self, pr: PrBundle, shared_rec: SharedPrRecord | None) -> bool:
        if shared_rec is not None and shared_rec.stall is not None:
            return True
        return self.config.blocked_label in pr.labels or self.config.needs_human_label in pr.labels

    def _free_builder_slots(self, capacity: CapacityRecord) -> int:
        non_peer_active = sum(1 for l in capacity.leases if l.work_class != "peer_review")
        local_non_peer = (
            self.journal.count_in_flight("own_pr_fix") + self.journal.count_in_flight("new_issue")
            if self.journal is not None
            else 0
        )
        used = max(non_peer_active, local_non_peer)
        builder_ceiling = max(0, self.config.total_worker_slots - self.config.reserved_peer_review_slots)
        return max(0, builder_ceiling - used)

    def _free_peer_review_slots(self, capacity: CapacityRecord) -> int:
        peer_active = sum(1 for l in capacity.leases if l.work_class == "peer_review")
        local_peer = self.journal.count_in_flight("peer_review") if self.journal is not None else 0
        return max(0, self.config.peer_review_limit - max(peer_active, local_peer))

    def _try_acquire_shared_slot(self, work_class: str, target_key: str) -> SlotLease | None:
        if self.shared_state is None:
            return SlotLease(
                lease_id=uuid.uuid4().hex[:16],
                operator=self.config.operator,
                work_class=work_class,
                target_key=target_key,
                acquired_at=format_iso_utc(self._now()),
            )
        oid, cap = self.shared_state.get_capacity_record()
        if work_class == "peer_review" and self._free_peer_review_slots(cap) <= 0:
            return None
        if work_class in {"own_pr_fix", "new_issue"} and self._free_builder_slots(cap) <= 0:
            return None
        if work_class == "merge" and cap.merge_holder is not None:
            return None

        lease = SlotLease(
            lease_id=uuid.uuid4().hex[:16],
            operator=self.config.operator,
            work_class=work_class,
            target_key=target_key,
            acquired_at=format_iso_utc(self._now()),
        )
        new_cap = CapacityRecord(
            leases=(*cap.leases, lease) if work_class != "merge" else cap.leases,
            merge_holder=self.config.operator if work_class == "merge" else cap.merge_holder,
            merge_target=target_key if work_class == "merge" else cap.merge_target,
            updated_at=format_iso_utc(self._now()),
        )
        try:
            self.shared_state.put_capacity_record(new_cap, oid)
            return lease
        except SharedStateConflictError:
            return None

    def _release_shared_slot(self, lease_id: str, work_class: str) -> None:
        if self.shared_state is None:
            return
        for _ in range(3):
            oid, cap = self.shared_state.get_capacity_record()
            if work_class == "merge":
                if cap.merge_holder != self.config.operator:
                    return
                new_cap = CapacityRecord(
                    leases=cap.leases,
                    merge_holder=None,
                    merge_target=None,
                    updated_at=format_iso_utc(self._now()),
                )
            else:
                remaining = tuple(l for l in cap.leases if l.lease_id != lease_id)
                if len(remaining) == len(cap.leases):
                    return
                new_cap = CapacityRecord(
                    leases=remaining,
                    merge_holder=cap.merge_holder,
                    merge_target=cap.merge_target,
                    updated_at=format_iso_utc(self._now()),
                )
            try:
                self.shared_state.put_capacity_record(new_cap, oid)
                return
            except SharedStateConflictError:
                continue

    def _already_handled(self, target_key: str, action_type: str, fingerprint: str) -> bool:
        if self.journal is None:
            return False
        rec = self.journal.get_action(target_key, action_type, fingerprint)
        if rec is None:
            return False
        if rec["status"] in {"done", "in_flight", "escalated"}:
            return True
        if rec["status"] == "failed":
            if int(rec["attempts"]) >= self.config.max_retries:
                return True
            if rec["next_retry_at"] and parse_iso_utc(rec["next_retry_at"]) > self._now():
                return True
        return False

    def _reconcile_write_ahead_for_pr(self, pr: PrBundle, reconciliation: Any) -> list[dict[str, Any]]:
        if self.journal is None:
            return []
        reconciled_events: list[dict[str, Any]] = []
        for intent in self.journal.list_pending_write_ahead(pr.number):
            kind = intent["kind"]
            resolved = False
            if kind == "push" and intent.get("pending_push_sha") == pr.head_sha:
                resolved = True
            elif kind == "reply":
                targets = set(intent.get("target_reply_ids") or [])
                if targets and targets.issubset(set(reconciliation.answered_target_ids)):
                    resolved = True
            elif kind == "review":
                sha = intent.get("pending_review_sha")
                if any(
                    normalize_owner(r.author, self.config.trusted_owners) == self.config.operator
                    and r.commit_id == sha
                    for r in pr.reviews
                ):
                    resolved = True
            elif kind == "merge":
                if pr.merged and pr.merge_commit_sha:
                    resolved = True

            if resolved:
                self.journal.record_write_ahead(
                    intent["intent_id"],
                    pr.number,
                    kind,
                    pending_push_sha=intent.get("pending_push_sha"),
                    pushed_sha=pr.head_sha if kind == "push" else intent.get("pushed_sha"),
                    target_reply_ids=intent.get("target_reply_ids"),
                    replied_ids=intent.get("target_reply_ids") if kind == "reply" else intent.get("replied_ids"),
                    pending_review_sha=intent.get("pending_review_sha"),
                    pending_merge_sha=intent.get("pending_merge_sha"),
                    status="completed",
                )
                reconciled_events.append(
                    {"action": "write_ahead_reconciled", "kind": kind, "pr_number": pr.number, "intent_id": intent["intent_id"]}
                )
        return reconciled_events

    def _submit_council_disposition(
        self,
        pr: PrBundle,
        shared_rec: SharedPrRecord | None,
        shared_oid: str | None,
        plan: Any,
        council_result: dict[str, Any],
        *,
        ci_passed: bool,
        gate_results: DeterministicGateResults | None,
    ) -> tuple[bool, int, int, dict[str, Any]]:
        """Validate formal council result, persist CouncilEvidence, and submit formal GitHub review."""
        assert self.github is not None
        ok, event, req_edits, open_qs, human_gates, reasons = validate_formal_council_result(
            plan,
            council_result,
            pr_body=pr.body,
            ci_passed=ci_passed,
            gate_results=gate_results,
        )
        if not ok:
            return (
                False,
                0,
                0,
                {"action": "review_council_failed", "pr_number": pr.number, "reasons": list(reasons)},
            )

        lead = str(council_result.get("lead") or "").strip()
        if not lead:
            if event == "APPROVE":
                lead = f"**Approved on `{pr.head_sha[:7]}` after 4-model council verification.**"
            elif event == "REQUEST_CHANGES":
                lead = f"**Changes requested on `{pr.head_sha[:7]}` before merge.**"
            else:
                lead = f"**Review questions or human gates remain on `{pr.head_sha[:7]}`.**"

        body = render_operator_comment(
            OperatorComment(
                lead=lead,
                maintainer=self.config.operator,
                required_edits=req_edits,
                optional_suggestions=tuple(council_result.get("optional_suggestions") or ()),
                next_actor=council_result.get("next_actor"),
                next_action=council_result.get("next_action"),
                verified_approval_state="approved" if event == "APPROVE" else "not_approved",
            )
        )

        writes = 0
        git_pushes = 0
        intent_id = f"review-{pr.number}-{pr.head_sha[:12]}"
        if self.journal is not None:
            self.journal.record_write_ahead(
                intent_id, pr.number, "review", pending_review_sha=pr.head_sha, status="pending"
            )
        self.github.submit_pr_review(pr.number, pr.head_sha, event, body)
        writes += 1

        verdict = "PASS" if event != "REQUEST_CHANGES" and not req_edits else "FAIL"
        evidence = CouncilEvidence(
            base_ref=pr.base_ref,
            base_sha=pr.base_sha,
            head_sha=pr.head_sha,
            reviewer=self.config.operator,
            verdict=verdict,
            open_required_question_ids=open_qs,
            required_edits=req_edits,
            human_gates=human_gates,
            recorded_at=format_iso_utc(self._now()),
        )
        if self.shared_state is not None and shared_rec is not None:
            updated = SharedPrRecord(
                pr_number=shared_rec.pr_number,
                writer_owner=shared_rec.writer_owner,
                size_class=shared_rec.size_class,
                admitted_at=shared_rec.admitted_at,
                deadline_at=shared_rec.deadline_at,
                claim_sha=shared_rec.claim_sha,
                issue_number=shared_rec.issue_number,
                peer_extension=shared_rec.peer_extension,
                council_evidence=evidence,
                stall=shared_rec.stall,
                merge_intent=shared_rec.merge_intent,
            )
            self.shared_state.put_pr_record(updated, shared_oid)
            git_pushes += 1

        if self.journal is not None:
            self.journal.record_write_ahead(
                intent_id, pr.number, "review", pending_review_sha=pr.head_sha, status="completed"
            )
        return (
            True,
            writes,
            git_pushes,
            {
                "action": "peer_council_submitted",
                "pr_number": pr.number,
                "head_sha": pr.head_sha,
                "event": event,
                "verdict": verdict,
            },
        )

    def _shared_lease_is_held(self, lease_id: str, work_class: str) -> bool:
        if self.shared_state is None:
            return True
        _, cap = self.shared_state.get_capacity_record()
        if work_class == "merge":
            return cap.merge_holder == self.config.operator
        return any(
            l.lease_id == lease_id and l.operator == self.config.operator and l.work_class == work_class
            for l in cap.leases
        )

    def complete_handoff(self, handoff_id: str, result: dict[str, Any]) -> dict[str, Any]:
        """Complete a durable leased session worker handoff with atomic fence, lease check, and canonical targets."""
        if self.config.mode != "live":
            raise ValueError("complete_handoff is only valid in live mode.")
        assert self.github is not None and self.journal is not None and self._claims_provider is not None

        existing = self.journal.get_handoff(handoff_id)
        if existing is None:
            raise ValueError(f"Unknown handoff_id: {handoff_id!r}")
        handoff = self.journal.claim_handoff_completion(handoff_id)
        if handoff is None:
            return {
                "status": "already_finalized",
                "handoff_id": handoff_id,
                "state": existing["status"],
                "writes": 0,
            }

        lease_id = handoff["lease_id"]
        work_class = handoff["work_class"]
        pr_number = int(handoff["pr_number"])
        writes = 0
        git_pushes = 0

        try:
            if not self._shared_lease_is_held(lease_id, work_class):
                self.journal.update_handoff_status(handoff_id, "failed")
                return {
                    "status": "hold",
                    "hold_reason": "lease_not_held_in_shared_capacity",
                    "handoff_id": handoff_id,
                    "writes": 0,
                }

            self._verify_identity()
            pr = self.github.get_pr_bundle(pr_number)
            claims = self._claims_provider()
            shared_oid, shared_rec = (
                self.shared_state.get_pr_record(pr_number) if self.shared_state is not None else (None, None)
            )
            trust = evaluate_trust_and_holds(pr, self.config.trusted_owners)
            ci = evaluate_ci_terminal_pass(
                pr.checks, pr.head_sha, required_names=pr.required_check_names or None
            )
            claim_el = evaluate_claim_and_peer_eligibility(
                pr,
                claims,
                self.config.operator,
                self.config.peer,
                expected_repo=self.config.repo,
                trust=trust,
                ci=ci,
                trusted_owners=self.config.trusted_owners,
            )

            if (pr.base_ref, pr.base_sha, pr.head_sha) != (
                handoff["base_ref"],
                handoff["base_sha"],
                handoff["head_sha"],
            ):
                self.journal.update_handoff_status(handoff_id, "expired")
                self.journal.upsert_action(f"pr:{pr_number}", work_class, handoff["fingerprint"], status="failed")
                return {
                    "status": "hold",
                    "hold_reason": "base_or_head_sha_drifted_during_handoff",
                    "handoff_id": handoff_id,
                    "writes": 0,
                }

            if work_class == "peer_review":
                if not claim_el.can_peer_review:
                    self.journal.update_handoff_status(handoff_id, "failed")
                    return {
                        "status": "hold",
                        "hold_reason": "peer_review_gate_failed_under_lease",
                        "reasons": list(claim_el.reasons),
                        "handoff_id": handoff_id,
                        "writes": 0,
                    }
                surfaces = tuple(
                    sorted(set(handoff["payload"].get("surfaces") or ()) | set(infer_required_surfaces(pr.changed_files)))
                )
                plan = build_panel_dispatch_plan(self.config, surfaces=surfaces)
                gate_results = self._gate_results_provider(pr) if self._gate_results_provider is not None else None
                ok, w, gp, outcome = self._submit_council_disposition(
                    pr,
                    shared_rec,
                    shared_oid,
                    plan,
                    result,
                    ci_passed=ci.passed and not pr.required_checks_inaccessible,
                    gate_results=gate_results,
                )
                writes += w
                git_pushes += gp
                self.journal.update_handoff_status(handoff_id, "completed" if ok else "failed")
                self.journal.upsert_action(
                    f"pr:{pr_number}", "peer_council", handoff["fingerprint"], status="done" if ok else "failed"
                )
                return {
                    "status": "completed" if ok else "failed",
                    "handoff_id": handoff_id,
                    "writes": writes,
                    "git_pushes": git_pushes,
                    "outcome": outcome,
                }

            if work_class == "own_pr_fix":
                if not claim_el.can_write:
                    self.journal.update_handoff_status(handoff_id, "failed")
                    return {
                        "status": "hold",
                        "hold_reason": "writer_ownership_failed_under_lease",
                        "handoff_id": handoff_id,
                        "writes": 0,
                    }
                # Reconcile canonical GitHub state & any crash-after-POST write-ahead intent BEFORE posting!
                reconciliation = reconcile_comment_targets(pr, self.config.operator, self.config.trusted_owners)
                self._reconcile_write_ahead_for_pr(pr, reconciliation)
                leased_ids = set(handoff["payload"].get("target_ids") or ())
                pending_targets = [
                    t for t in reconciliation.targets if t.target_id in leased_ids and not t.answered
                ]
                if not pending_targets:
                    # All leased targets are already answered in canonical GitHub (e.g. crash-after-POST).
                    self.journal.update_handoff_status(handoff_id, "completed")
                    self.journal.upsert_action(f"pr:{pr_number}", "own_pr_feedback", handoff["fingerprint"], status="done")
                    return {
                        "status": "reconciled_already_answered",
                        "handoff_id": handoff_id,
                        "writes": 0,
                    }

                lead = str(result.get("lead") or "").strip()
                if not lead:
                    self.journal.update_handoff_status(handoff_id, "failed")
                    return {"status": "failed", "reason": "missing_reply_lead", "handoff_id": handoff_id, "writes": 0}

                inline_targets = [t for t in pending_targets if t.kind == "thread"]
                top_level_targets = [t for t in pending_targets if t.kind != "thread"]
                posted_bodies: list[str] = []

                for t in inline_targets:
                    if t.root_comment_database_id is None:
                        continue
                    inline_body = render_operator_comment(
                        OperatorComment(
                            lead=lead,
                            maintainer=self.config.operator,
                            next_actor=result.get("next_actor"),
                            next_action=result.get("next_action"),
                            is_inline_reply=True,
                            verified_approval_state="not_approved",
                        )
                    )
                    intent_id = f"reply-{pr_number}-{t.target_id[:16]}"
                    self.journal.record_write_ahead(
                        intent_id, pr_number, "reply", target_reply_ids=[t.target_id], status="pending"
                    )
                    self.github.reply_review_thread(pr_number, t.root_comment_database_id, inline_body)
                    writes += 1
                    posted_bodies.append(inline_body)
                    self.journal.record_write_ahead(
                        intent_id,
                        pr_number,
                        "reply",
                        target_reply_ids=[t.target_id],
                        replied_ids=[t.target_id],
                        status="completed",
                    )

                if top_level_targets:
                    canonical_top_ids = tuple(sorted(t.target_id for t in top_level_targets))
                    top_body = render_operator_comment(
                        OperatorComment(
                            lead=lead,
                            maintainer=self.config.operator,
                            next_actor=result.get("next_actor"),
                            next_action=result.get("next_action"),
                            reply_target_ids=canonical_top_ids,
                            is_inline_reply=False,
                            verified_approval_state="not_approved",
                        )
                    )
                    intent_id = f"reply-{pr_number}-{handoff_id[:12]}"
                    self.journal.record_write_ahead(
                        intent_id, pr_number, "reply", target_reply_ids=list(canonical_top_ids), status="pending"
                    )
                    self.github.post_pr_comment(pr_number, top_body)
                    writes += 1
                    posted_bodies.append(top_body)
                    self.journal.record_write_ahead(
                        intent_id,
                        pr_number,
                        "reply",
                        target_reply_ids=list(canonical_top_ids),
                        replied_ids=list(canonical_top_ids),
                        status="completed",
                    )

                self.journal.update_handoff_status(handoff_id, "completed")
                self.journal.upsert_action(f"pr:{pr_number}", "own_pr_feedback", handoff["fingerprint"], status="done")
                return {
                    "status": "completed",
                    "handoff_id": handoff_id,
                    "writes": writes,
                    "body": posted_bodies[-1] if posted_bodies else "",
                    "posted_bodies": posted_bodies,
                }

            raise ValueError(f"Unsupported handoff work_class: {work_class!r}")
        finally:
            self.journal.release_in_flight(lease_id)
            self._release_shared_slot(lease_id, work_class)

    def on_worker_completed(self, token_id: str, lease: SlotLease | None = None) -> dict[str, Any]:
        if self.journal is not None:
            self.journal.release_in_flight(token_id)
        if lease is not None and self.config.mode == "live":
            self._release_shared_slot(lease.lease_id, lease.work_class)
        return self.tick(once=True)

    def tick(
        self,
        *,
        once: bool = True,
        wake: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Run one finite operator cycle (targeted issue/commit/PR wake or full sweep)."""
        if self.config.mode == "disabled":
            return {
                "mode": "disabled",
                "enabled": False,
                "writes": 0,
                "dispatches": 0,
                "actions": [],
            }

        if self.journal is not None and self.journal.is_stop_requested():
            return {
                "mode": self.config.mode,
                "enabled": self.config.enabled,
                "stopped": True,
                "writes": 0,
                "dispatches": 0,
                "actions": [{"action": "stopped_by_sentinel"}],
            }

        assert self.github is not None and self._claims_provider is not None
        self._verify_identity()

        now = self._now()
        is_shadow = self.config.mode == "shadow"
        actions: list[dict[str, Any]] = []
        writes = 0
        dispatches = 0
        git_pushes = 0

        try:
            claims = self._claims_provider()
        except Exception as exc:
            return {
                "mode": self.config.mode,
                "enabled": self.config.enabled,
                "operator": self.config.operator,
                "writes": 0,
                "git_pushes": 0,
                "dispatches": 0,
                "actions": [{"action": "hold", "hold_reason": f"remote_claims_unavailable: {exc}"}],
            }

        _, capacity = self.shared_state.get_capacity_record() if self.shared_state is not None else (None, CapacityRecord())

        targeted_kind = wake.get("target_kind") if isinstance(wake, dict) else None
        targeted_num = wake.get("target_number") if isinstance(wake, dict) else None
        targeted_sha = wake.get("head_sha") if isinstance(wake, dict) else None

        scan_issues = True
        if targeted_kind == "pr" and type(targeted_num) is int:
            pr_numbers = [targeted_num]
            scan_issues = False
        elif targeted_kind == "issue" and type(targeted_num) is int:
            pr_numbers = []
            scan_issues = True
        elif targeted_kind == "commit" and isinstance(targeted_sha, str) and targeted_sha:
            pr_numbers = self.github.list_prs_for_commit(targeted_sha)
            scan_issues = False
        else:
            pr_numbers = self.github.list_open_prs()

        pr_bundles: list[PrBundle] = [self.github.get_pr_bundle(n) for n in pr_numbers]

        pr_evals: list[dict[str, Any]] = []
        for pr in pr_bundles:
            trust = evaluate_trust_and_holds(pr, self.config.trusted_owners)
            ci = evaluate_ci_terminal_pass(
                pr.checks, pr.head_sha, required_names=pr.required_check_names or None
            )
            claim_el = evaluate_claim_and_peer_eligibility(
                pr,
                claims,
                self.config.operator,
                self.config.peer,
                expected_repo=self.config.repo,
                trust=trust,
                ci=ci,
                trusted_owners=self.config.trusted_owners,
            )
            reconciliation = reconcile_comment_targets(pr, self.config.operator, self.config.trusted_owners)
            peer_reconciliation = reconcile_comment_targets(pr, self.config.peer, self.config.trusted_owners)
            shared_oid, shared_rec = (
                self.shared_state.get_pr_record(pr.number) if self.shared_state is not None else (None, None)
            )
            actions.extend(self._reconcile_write_ahead_for_pr(pr, reconciliation))
            pr_evals.append(
                {
                    "pr": pr,
                    "trust": trust,
                    "ci": ci,
                    "claim": claim_el,
                    "reconciliation": reconciliation,
                    "peer_reconciliation": peer_reconciliation,
                    "shared_oid": shared_oid,
                    "shared_rec": shared_rec,
                    "parked": self._is_pr_parked(pr, shared_rec),
                }
            )

        # Priority 1: External-author / hold safety actions + ambiguous claim holds
        for ev in pr_evals:
            pr: PrBundle = ev["pr"]
            trust = ev["trust"]
            if ev["claim"].ambiguous_claim:
                actions.append(
                    {
                        "action": "hold",
                        "hold_reason": "ambiguous_or_missing_claim",
                        "pr_number": pr.number,
                        "reasons": list(ev["claim"].reasons),
                    }
                )
                continue
            if trust.hard_hold:
                fp = _action_fingerprint("hold", pr.number, trust.status, trust.reasons)
                if not self._already_handled(f"pr:{pr.number}", "safety_hold", fp):
                    missing_labels = [l for l in trust.labels_to_add if l not in pr.labels]
                    if is_shadow:
                        actions.append(
                            {
                                "action": "planned_safety_hold",
                                "pr_number": pr.number,
                                "status": trust.status,
                                "labels": missing_labels,
                                "reasons": list(trust.reasons),
                            }
                        )
                    else:
                        if missing_labels:
                            self.github.add_labels(pr.number, missing_labels)
                            writes += 1
                        if self.journal is not None:
                            self.journal.upsert_action(f"pr:{pr.number}", "safety_hold", fp, status="done")
                        actions.append(
                            {"action": "safety_hold_applied", "pr_number": pr.number, "labels": missing_labels}
                        )
            elif trust.outsider_comment_ids:
                fp = _action_fingerprint("outsider_comments", pr.number, trust.outsider_comment_ids)
                if not self._already_handled(f"pr:{pr.number}", "flag_outsider_comment", fp):
                    actions.append(
                        {
                            "action": "planned_flag_outsider_comment" if is_shadow else "flagged_outsider_comment",
                            "pr_number": pr.number,
                            "outsider_comment_ids": list(trust.outsider_comment_ids),
                            "vetoed_pr": False,
                        }
                    )
                    if not is_shadow and self.journal is not None:
                        self.journal.upsert_action(f"pr:{pr.number}", "flag_outsider_comment", fp, status="done")

        # Priority 2: Serialized claimant merges & timebox expiry
        for ev in pr_evals:
            pr = ev["pr"]
            shared_rec: SharedPrRecord | None = ev["shared_rec"]
            shared_oid: str | None = ev["shared_oid"]
            if self._gate_results_provider is None:
                gate_results = DeterministicGateResults(False, False, False, False, ("missing_deterministic_gate_provider",))
            else:
                gate_results = self._gate_results_provider(pr)

            merge_dec = evaluate_merge_gate(
                pr,
                shared_rec,
                gate_results,
                self.config.operator,
                self.config.peer,
                claims,
                ev["reconciliation"],
                trust=ev["trust"],
                ci=ev["ci"],
                trusted_owners=self.config.trusted_owners,
            )

            if shared_rec is not None and ev["claim"].can_write:
                tb = evaluate_timebox(
                    shared_rec,
                    now,
                    merge_dec.allowed,
                    blocked_label=self.config.blocked_label,
                )
                if tb.action == "park":
                    fp = _action_fingerprint("timebox_park", pr.number, shared_rec.deadline_at)
                    if not self._already_handled(f"pr:{pr.number}", "timebox_park", fp):
                        if is_shadow:
                            actions.append(
                                {
                                    "action": "planned_timebox_park",
                                    "pr_number": pr.number,
                                    "labels": list(tb.labels_to_add),
                                    "stall": tb.stall.reason if tb.stall else "",
                                }
                            )
                        else:
                            missing_lbls = [l for l in tb.labels_to_add if l not in pr.labels]
                            if missing_lbls:
                                self.github.add_labels(pr.number, missing_lbls)
                                writes += 1
                            if self.shared_state is not None and tb.stall is not None:
                                updated = SharedPrRecord(
                                    pr_number=shared_rec.pr_number,
                                    writer_owner=shared_rec.writer_owner,
                                    size_class=shared_rec.size_class,
                                    admitted_at=shared_rec.admitted_at,
                                    deadline_at=shared_rec.deadline_at,
                                    claim_sha=shared_rec.claim_sha,
                                    issue_number=shared_rec.issue_number,
                                    peer_extension=shared_rec.peer_extension,
                                    council_evidence=shared_rec.council_evidence,
                                    stall=tb.stall,
                                    merge_intent=shared_rec.merge_intent,
                                )
                                self.shared_state.put_pr_record(updated, shared_oid)
                                git_pushes += 1
                            if self.journal is not None:
                                self.journal.upsert_action(f"pr:{pr.number}", "timebox_park", fp, status="escalated")
                            actions.append({"action": "timebox_parked", "pr_number": pr.number})
                    ev["parked"] = True
                    continue

            if not merge_dec.allowed and self._gate_results_provider is None and ev["claim"].can_merge and ev["ci"].passed:
                actions.append(
                    {
                        "action": "hold",
                        "hold_reason": "missing_deterministic_gate_provider",
                        "pr_number": pr.number,
                    }
                )
                continue

            if merge_dec.allowed:
                fp = _action_fingerprint("merge", pr.number, pr.base_sha, pr.head_sha)
                if not self._already_handled(f"pr:{pr.number}", "merge", fp):
                    if is_shadow:
                        actions.append(
                            {
                                "action": "planned_merge",
                                "pr_number": pr.number,
                                "head_sha": pr.head_sha,
                                "base_sha": pr.base_sha,
                            }
                        )
                    else:
                        merge_lease = self._try_acquire_shared_slot("merge", f"pr:{pr.number}")
                        if merge_lease is None:
                            actions.append({"action": "merge_deferred_lock_busy", "pr_number": pr.number})
                            continue
                        try:
                            self._verify_identity()
                            live_pr = self.github.get_pr_bundle(pr.number)
                            live_claims = self._claims_provider()
                            live_oid, live_shared = (
                                self.shared_state.get_pr_record(pr.number) if self.shared_state is not None else (None, None)
                            )
                            live_rec = reconcile_comment_targets(
                                live_pr, self.config.operator, self.config.trusted_owners
                            )
                            live_gates = self._gate_results_provider(live_pr) if self._gate_results_provider else gate_results
                            live_merge_dec = evaluate_merge_gate(
                                live_pr,
                                live_shared,
                                live_gates,
                                self.config.operator,
                                self.config.peer,
                                live_claims,
                                live_rec,
                                trusted_owners=self.config.trusted_owners,
                            )
                            if (
                                not live_merge_dec.allowed
                                or (live_pr.base_ref, live_pr.base_sha, live_pr.head_sha)
                                != (pr.base_ref, pr.base_sha, pr.head_sha)
                            ):
                                actions.append(
                                    {
                                        "action": "hold",
                                        "hold_reason": "merge_revalidation_failed_under_lease",
                                        "pr_number": pr.number,
                                        "reasons": list(live_merge_dec.reasons),
                                    }
                                )
                                continue

                            intent_id = f"merge-{live_pr.number}-{live_pr.head_sha[:12]}"
                            if self.journal is not None:
                                self.journal.record_write_ahead(
                                    intent_id, live_pr.number, "merge", pending_merge_sha=live_pr.head_sha, status="pending"
                                )
                            self.github.merge_pr(live_pr.number, live_pr.head_sha)
                            writes += 1

                            confirmed_pr = self.github.get_pr_bundle(live_pr.number)
                            pr_merged = bool(confirmed_pr.merged and confirmed_pr.merge_commit_sha)
                            issues_closed = True
                            for linked_num in live_pr.linked_issue_numbers:
                                linked_issue = self.github.get_issue(linked_num)
                                if linked_issue.state.upper() != "CLOSED":
                                    issues_closed = False
                                    break

                            if pr_merged and issues_closed:
                                if self.journal is not None:
                                    self.journal.record_write_ahead(
                                        intent_id, live_pr.number, "merge", pending_merge_sha=live_pr.head_sha, status="completed"
                                    )
                                    self.journal.upsert_action(f"pr:{live_pr.number}", "merge", fp, status="done")
                                if self.shared_state is not None and live_oid is not None:
                                    self.shared_state.delete_pr_record(live_pr.number, live_oid)
                                    git_pushes += 1
                                actions.append(
                                    {
                                        "action": "merged_confirmed",
                                        "pr_number": live_pr.number,
                                        "merge_commit_sha": confirmed_pr.merge_commit_sha,
                                    }
                                )
                            else:
                                actions.append(
                                    {
                                        "action": "hold",
                                        "hold_reason": "merge_disposition_unconfirmed_hold",
                                        "pr_number": live_pr.number,
                                        "pr_merged": pr_merged,
                                        "issues_closed": issues_closed,
                                    }
                                )
                        finally:
                            self._release_shared_slot(merge_lease.lease_id, "merge")
                    break

        budget_res: BudgetCheckResult | None = None

        def ensure_budget() -> bool:
            nonlocal budget_res
            if budget_res is None:
                budget_res = check_telemetry_and_budget(
                    self.config,
                    self.journal,
                    now=now,
                    usage_summary_fn=self._usage_summary_fn,
                )
                if not budget_res.ok:
                    actions.append(
                        {
                            "action": "hold",
                            "hold_reason": "budget_or_telemetry_blocked",
                            "reason": budget_res.reason,
                            "alert_emitted": budget_res.alert_emitted,
                        }
                    )
            return budget_res.ok

        # Priority 3: Own-PR feedback/maintenance (skip parked PRs; single existing writer)
        own_fixes_started = 0
        for ev in pr_evals:
            pr = ev["pr"]
            if ev["parked"] or not ev["claim"].can_write:
                continue
            unanswered = sorted(ev["reconciliation"].unanswered_target_ids)
            if not unanswered:
                continue
            fp = _action_fingerprint("own_pr_feedback", pr.number, pr.head_sha, unanswered)
            if self._already_handled(f"pr:{pr.number}", "own_pr_feedback", fp):
                continue

            existing_wt = self._active_job_worktrees(pr.number)
            writer_route = (
                f"existing_job_worktree:{existing_wt}"
                if existing_wt is not None
                else f"monitor_reply_worktree:pr-{pr.number}-reply"
            )
            if is_shadow:
                actions.append(
                    {
                        "action": "planned_own_pr_feedback",
                        "pr_number": pr.number,
                        "target_ids": unanswered,
                        "writer_route": writer_route,
                    }
                )
                continue

            if own_fixes_started >= self.config.own_pr_fix_limit:
                actions.append({"action": "own_pr_feedback_deferred_limit", "pr_number": pr.number})
                continue
            if not ensure_budget():
                continue

            slot = self._try_acquire_shared_slot("own_pr_fix", f"pr:{pr.number}")
            if slot is None:
                actions.append({"action": "own_pr_feedback_deferred_capacity", "pr_number": pr.number})
                continue

            if self._fix_runner is None:
                handoff_id = f"ho-fix-{pr.number}-{uuid.uuid4().hex[:10]}"
                if self.journal is not None:
                    self.journal.acquire_in_flight(slot.lease_id, "own_pr_fix", f"pr:{pr.number}")
                    self.journal.upsert_action(f"pr:{pr.number}", "own_pr_feedback", fp, status="in_flight")
                    self.journal.create_handoff(
                        handoff_id=handoff_id,
                        lease_id=slot.lease_id,
                        work_class="own_pr_fix",
                        pr_number=pr.number,
                        base_ref=pr.base_ref,
                        base_sha=pr.base_sha,
                        head_sha=pr.head_sha,
                        fingerprint=fp,
                        payload={"target_ids": unanswered, "writer_route": writer_route},
                    )
                dispatches += 1
                own_fixes_started += 1
                actions.append(
                    {
                        "action": "handoff_leased",
                        "handoff_id": handoff_id,
                        "lease_id": slot.lease_id,
                        "work_class": "own_pr_fix",
                        "pr_number": pr.number,
                        "target_ids": unanswered,
                        "writer_route": writer_route,
                    }
                )
                continue

            try:
                if self.journal is not None:
                    self.journal.acquire_in_flight(slot.lease_id, "own_pr_fix", f"pr:{pr.number}")
                    self.journal.upsert_action(f"pr:{pr.number}", "own_pr_feedback", fp, status="in_flight")
                fix_out = self._fix_runner.run_fix(pr, unanswered, writer_route)
                dispatches += 1
                own_fixes_started += 1
                confirmed_done = isinstance(fix_out, dict) and bool(fix_out.get("confirmed"))
                if self.journal is not None:
                    self.journal.upsert_action(
                        f"pr:{pr.number}",
                        "own_pr_feedback",
                        fp,
                        status="done" if confirmed_done else "in_flight",
                    )
                actions.append(
                    {
                        "action": "own_pr_feedback_completed" if confirmed_done else "own_pr_feedback_in_flight",
                        "pr_number": pr.number,
                        "target_ids": unanswered,
                        "writer_route": writer_route,
                    }
                )
            finally:
                if self.journal is not None:
                    self.journal.release_in_flight(slot.lease_id)
                self._release_shared_slot(slot.lease_id, "own_pr_fix")

        # Priority 4: Peer review (reserved peer-review slot, oldest eligible PEER PR first, skip parked)
        eligible_peer_evals = [ev for ev in pr_evals if (not ev["parked"]) and ev["claim"].can_peer_review]
        eligible_peer_evals.sort(
            key=lambda ev: (
                ev["ci"].ci_green_at or "9999-99-99T99:99:99+00:00",
                ev["pr"].created_at,
                ev["pr"].number,
            )
        )

        peer_reviews_started = 0
        for ev in eligible_peer_evals:
            pr = ev["pr"]
            shared_rec = ev["shared_rec"]
            shared_oid = ev["shared_oid"]

            already_approved = any(
                normalize_owner(r.author, self.config.trusted_owners) == self.config.operator
                and r.commit_id == pr.head_sha
                and r.state == "APPROVED"
                for r in pr.reviews
            )
            if already_approved:
                continue

            pr_gates = self._gate_results_provider(pr) if self._gate_results_provider is not None else None
            supersede = evaluate_same_sha_supersede(
                pr,
                shared_rec,
                ev["peer_reconciliation"],
                ev["ci"],
                self._question_evaluator,
                gate_results=pr_gates,
            )
            if supersede.can_supersede_approve:
                if pr_gates is None:
                    actions.append(
                        {
                            "action": "hold",
                            "hold_reason": "missing_deterministic_gate_provider",
                            "pr_number": pr.number,
                        }
                    )
                    continue
                fp = _action_fingerprint("same_sha_supersede", pr.number, pr.base_sha, pr.head_sha)
                if not self._already_handled(f"pr:{pr.number}", "same_sha_supersede", fp):
                    if is_shadow:
                        actions.append(
                            {
                                "action": "planned_same_sha_supersede_approve",
                                "pr_number": pr.number,
                                "head_sha": pr.head_sha,
                                "zero_repeat_council": True,
                            }
                        )
                    else:
                        slot = self._try_acquire_shared_slot("peer_review", f"pr:{pr.number}")
                        if slot is None:
                            actions.append({"action": "same_sha_supersede_deferred_capacity", "pr_number": pr.number})
                            continue
                        try:
                            self._verify_identity()
                            live_pr = self.github.get_pr_bundle(pr.number)
                            _, live_shared = (
                                self.shared_state.get_pr_record(pr.number) if self.shared_state is not None else (None, None)
                            )
                            live_ci = evaluate_ci_terminal_pass(
                                live_pr.checks,
                                live_pr.head_sha,
                                required_names=live_pr.required_check_names or None,
                            )
                            live_peer_rec = reconcile_comment_targets(
                                live_pr, self.config.peer, self.config.trusted_owners
                            )
                            live_gates = self._gate_results_provider(live_pr) if self._gate_results_provider is not None else None
                            live_sup = evaluate_same_sha_supersede(
                                live_pr,
                                live_shared,
                                live_peer_rec,
                                live_ci,
                                self._question_evaluator,
                                gate_results=live_gates,
                            )
                            if (
                                not live_sup.can_supersede_approve
                                or (live_pr.base_ref, live_pr.base_sha, live_pr.head_sha)
                                != (pr.base_ref, pr.base_sha, pr.head_sha)
                            ):
                                actions.append(
                                    {
                                        "action": "hold",
                                        "hold_reason": "same_sha_supersede_invalidated_under_lease",
                                        "pr_number": pr.number,
                                    }
                                )
                                continue

                            body = render_operator_comment(
                                OperatorComment(
                                    lead=f"**Approved on `{live_pr.head_sha[:7]}` — your answer resolved the open question.**",
                                    maintainer=self.config.operator,
                                    next_actor=f"@{self.config.peer}'s operator",
                                    next_action="can proceed with final merge revalidation.",
                                    verified_approval_state="approved",
                                )
                            )
                            intent_id = f"review-{live_pr.number}-{live_pr.head_sha[:12]}"
                            if self.journal is not None:
                                self.journal.record_write_ahead(
                                    intent_id, live_pr.number, "review", pending_review_sha=live_pr.head_sha, status="pending"
                                )
                            self.github.submit_pr_review(live_pr.number, live_pr.head_sha, "APPROVE", body)
                            writes += 1
                            if self.journal is not None:
                                self.journal.record_write_ahead(
                                    intent_id, live_pr.number, "review", pending_review_sha=live_pr.head_sha, status="completed"
                                )
                                self.journal.upsert_action(f"pr:{live_pr.number}", "same_sha_supersede", fp, status="done")
                            actions.append(
                                {
                                    "action": "same_sha_supersede_approved",
                                    "pr_number": live_pr.number,
                                    "head_sha": live_pr.head_sha,
                                    "zero_repeat_council": True,
                                }
                            )
                        finally:
                            self._release_shared_slot(slot.lease_id, "peer_review")
                continue

            fp = _action_fingerprint("peer_council", pr.number, pr.base_ref, pr.base_sha, pr.head_sha)
            if self._already_handled(f"pr:{pr.number}", "peer_council", fp):
                continue

            if is_shadow:
                actions.append(
                    {
                        "action": "planned_peer_council",
                        "pr_number": pr.number,
                        "head_sha": pr.head_sha,
                        "prior_invalidated": supersede.invalidated,
                    }
                )
                break

            if peer_reviews_started >= self.config.peer_review_limit:
                break
            if not ensure_budget():
                break

            slot = self._try_acquire_shared_slot("peer_review", f"pr:{pr.number}")
            if slot is None:
                actions.append({"action": "peer_council_deferred_capacity", "pr_number": pr.number})
                break

            surfaces = infer_required_surfaces(pr.changed_files)
            plan = build_panel_dispatch_plan(self.config, surfaces=surfaces)
            if self._council_runner is None:
                handoff_id = f"ho-council-{pr.number}-{uuid.uuid4().hex[:10]}"
                if self.journal is not None:
                    self.journal.acquire_in_flight(slot.lease_id, "peer_review", f"pr:{pr.number}")
                    self.journal.upsert_action(f"pr:{pr.number}", "peer_council", fp, status="in_flight")
                    self.journal.create_handoff(
                        handoff_id=handoff_id,
                        lease_id=slot.lease_id,
                        work_class="peer_review",
                        pr_number=pr.number,
                        base_ref=pr.base_ref,
                        base_sha=pr.base_sha,
                        head_sha=pr.head_sha,
                        fingerprint=fp,
                        payload={
                            "surfaces": list(surfaces),
                            "required_slot_fields": ["verdict", "cost_spike_risk"],
                            "core_reviewers": [
                                {"slot": r.slot, "model": r.model, "required_skills": list(r.required_skills)}
                                for r in plan.core_reviewers
                            ],
                            "surface_reviewers": [
                                {"slot": r.slot, "model": r.model}
                                for r in plan.surface_reviewers
                            ],
                        },
                    )
                dispatches += 1
                peer_reviews_started += 1
                actions.append(
                    {
                        "action": "handoff_leased",
                        "handoff_id": handoff_id,
                        "lease_id": slot.lease_id,
                        "work_class": "peer_review",
                        "pr_number": pr.number,
                        "head_sha": pr.head_sha,
                        "surfaces": list(surfaces),
                    }
                )
                break

            wt_path = self.config.worktree_root / f"pr-{pr.number}-{pr.head_sha[:8]}-council"
            try:
                if self.journal is not None:
                    self.journal.acquire_in_flight(slot.lease_id, "peer_review", f"pr:{pr.number}")
                    self.journal.upsert_action(f"pr:{pr.number}", "peer_council", fp, status="in_flight")
                if self._worktree_prepare_fn is not None:
                    self._worktree_prepare_fn(pr, wt_path)
                council_out = self._council_runner.run_council(pr, wt_path, plan)
                dispatches += 1
                peer_reviews_started += 1
                self._verify_identity()
                live_pr = self.github.get_pr_bundle(pr.number)
                if (live_pr.base_ref, live_pr.base_sha, live_pr.head_sha) != (pr.base_ref, pr.base_sha, pr.head_sha):
                    if self.journal is not None:
                        self.journal.upsert_action(f"pr:{pr.number}", "peer_council", fp, status="failed")
                    actions.append(
                        {"action": "hold", "hold_reason": "sha_drifted_during_council", "pr_number": pr.number}
                    )
                else:
                    live_ci = evaluate_ci_terminal_pass(
                        live_pr.checks,
                        live_pr.head_sha,
                        required_names=live_pr.required_check_names or None,
                    )
                    live_gates = self._gate_results_provider(live_pr) if self._gate_results_provider is not None else None
                    ok, w, gp, outcome = self._submit_council_disposition(
                        live_pr,
                        shared_rec,
                        shared_oid,
                        plan,
                        council_out,
                        ci_passed=live_ci.passed and not live_pr.required_checks_inaccessible,
                        gate_results=live_gates,
                    )
                    writes += w
                    git_pushes += gp
                    if self.journal is not None:
                        self.journal.upsert_action(
                            f"pr:{pr.number}", "peer_council", fp, status="done" if ok else "failed"
                        )
                    actions.append(outcome)
            finally:
                if self._worktree_cleanup_fn is not None:
                    self._worktree_cleanup_fn(wt_path)
                if self.journal is not None:
                    self.journal.release_in_flight(slot.lease_id)
                self._release_shared_slot(slot.lease_id, "peer_review")
            break

        # Priority 5: Finite /factory next new-issue admission
        if scan_issues:
            issues = (
                [self.github.get_issue(targeted_num)]
                if (targeted_kind == "issue" and type(targeted_num) is int)
                else self.github.list_open_issues()
            )
            active_claimed = {num for num, c in claims.items() if c.active}

            eligible_issues: list[IssueRecord] = []
            for issue in issues:
                dec = evaluate_issue_trust(
                    issue,
                    self.config.trusted_owners,
                    active_claimed_issues=active_claimed,
                    parking_labels=self.config.parking_labels,
                )
                if dec.status == "SUSPICIOUS_ISSUE":
                    fp = _action_fingerprint("suspicious_issue", issue.number, issue.author)
                    if not self._already_handled(f"issue:{issue.number}", "suspicious_issue", fp):
                        missing_lbls = [l for l in dec.labels_to_add if l not in issue.labels]
                        if is_shadow:
                            actions.append(
                                {
                                    "action": "planned_suspicious_issue",
                                    "issue_number": issue.number,
                                    "labels": missing_lbls,
                                }
                            )
                        else:
                            if missing_lbls:
                                self.github.add_labels(issue.number, missing_lbls)
                                writes += 1
                            if self.journal is not None:
                                self.journal.upsert_action(f"issue:{issue.number}", "suspicious_issue", fp, status="done")
                            actions.append(
                                {"action": "suspicious_issue_flagged", "issue_number": issue.number}
                            )
                elif dec.eligible:
                    eligible_issues.append(issue)

            if eligible_issues:
                if is_shadow:
                    free_builders = self._free_builder_slots(capacity)
                    for issue in eligible_issues[: min(self.config.new_issue_pass_limit, free_builders)]:
                        actions.append(
                            {
                                "action": "planned_issue_admission",
                                "issue_number": issue.number,
                                "requires_guarded_dispatcher": True,
                            }
                        )
                else:
                    if (
                        self._issue_dispatcher is None
                        or not getattr(self._issue_dispatcher, "supports_pre_claim_author_verification", False)
                    ):
                        actions.append(
                            {
                                "action": "hold",
                                "hold_reason": "dispatcher_lacks_pre_claim_author_verification",
                            }
                        )
                    else:
                        free_builders = self._free_builder_slots(capacity)
                        admit_budget = min(self.config.new_issue_pass_limit, free_builders)
                        admitted = 0
                        for issue in eligible_issues:
                            if admitted >= admit_budget:
                                break
                            if not ensure_budget():
                                break
                            slot = self._try_acquire_shared_slot("new_issue", f"issue:{issue.number}")
                            if slot is None:
                                break
                            try:
                                res = self._issue_dispatcher.admit_issue(issue.number)
                                if res.get("status") == "admitted":
                                    dispatches += 1
                                    admitted += 1
                                    if self.shared_state is not None:
                                        admitted_iso = format_iso_utc(now)
                                        size_cls = str(res.get("size_class") or "medium")
                                        dl_rec = IssueDeadlineRecord(
                                            issue_number=issue.number,
                                            job_id=str(res.get("job_id") or f"issue-{issue.number}"),
                                            writer_owner=self.config.operator,
                                            size_class=size_cls,
                                            admitted_at=admitted_iso,
                                            deadline_at=compute_initial_deadline(
                                                admitted_iso, size_cls, self.config.timebox_minutes
                                            ),
                                        )
                                        self.shared_state.put_issue_deadline(dl_rec, None)
                                        git_pushes += 1
                                    actions.append(
                                        {"action": "issue_admitted", "issue_number": issue.number, "job_id": res.get("job_id")}
                                    )
                                elif res.get("status") == "rejected_external":
                                    actions.append(
                                        {"action": "issue_rejected_external_at_admission", "issue_number": issue.number}
                                    )
                            finally:
                                self._release_shared_slot(slot.lease_id, "new_issue")

        return {
            "mode": self.config.mode,
            "enabled": self.config.enabled,
            "operator": self.config.operator,
            "writes": writes,
            "git_pushes": git_pushes,
            "dispatches": dispatches,
            "actions": actions,
        }
