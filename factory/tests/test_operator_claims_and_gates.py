"""Behavioral tests for factory.operator.state and factory.operator.gates (offline two-clone Git CAS)."""

from __future__ import annotations

import datetime as dt
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

from factory.operator.comments import reconcile_comment_targets
from factory.operator.gates import (
    ClaimInfo,
    DeterministicGateResults,
    TrustedPinnedGateProvider,
    build_panel_dispatch_plan,
    compute_initial_deadline,
    evaluate_ci_terminal_pass,
    evaluate_claim_and_peer_eligibility,
    evaluate_merge_gate,
    evaluate_same_sha_supersede,
    evaluate_timebox,
    evaluate_trust_and_holds,
    grant_peer_extension,
    infer_required_surfaces,
    parse_cost_impact,
    validate_formal_council_result,
)
from factory.operator.github_client import (
    CheckRecord,
    CommentRecord,
    CommitAuthorRecord,
    PrBundle,
    ReviewRecord,
    WriteBlockedError,
)
from factory.operator.state import (
    CapacityRecord,
    CouncilEvidence,
    GitRefSharedStateStore,
    GitRemoteClaimsProvider,
    IssueDeadlineRecord,
    ReadOnlySharedStateStore,
    SharedPrRecord,
    SharedStateConflictError,
    SlotLease,
    bind_pr_record_from_issue_deadline,
)

VALID_COST_BODY = """## Summary
- Clean change

## Cost Impact
- **Cost-Spike Risk:** `low`
- **Runtime / Compute:** None
- **Azure / Cloud:** None
- **Third-Party APIs:** None
- **Database / Storage:** Local SQLite only
- **Egress / Bandwidth:** Negligible
- **CI / Runners:** Standard existing workflow
"""


def _git(cwd: Path, *args: str) -> None:
    env = {**os.environ, "GIT_TERMINAL_PROMPT": "0"}
    res = subprocess.run(
        ["git", "-C", str(cwd), *args],
        text=True,
        encoding="utf-8",
        capture_output=True,
        env=env,
        check=False,
    )
    if res.returncode != 0:
        raise AssertionError(f"git {' '.join(args)} failed: {res.stderr}")


def _make_two_clones(root: Path) -> tuple[Path, Path, Path]:
    bare = root / "origin.git"
    bare.mkdir()
    _git(bare, "init", "--bare")

    clone_a = root / "clone-a"
    clone_b = root / "clone-b"
    _git(root, "clone", str(bare), str(clone_a))
    _git(clone_a, "config", "user.name", "K0V4C")
    _git(clone_a, "config", "user.email", "k0v4c@localhost")
    (clone_a / "README.md").write_text("init\n", encoding="utf-8")
    _git(clone_a, "add", "README.md")
    _git(clone_a, "commit", "-m", "init")
    _git(clone_a, "push", "origin", "HEAD:refs/heads/main")

    _git(root, "clone", str(bare), str(clone_b))
    _git(clone_b, "config", "user.name", "TeodorDjelic")
    _git(clone_b, "config", "user.email", "teodor@localhost")
    return bare, clone_a, clone_b


def _make_pr(**overrides) -> PrBundle:
    defaults = dict(
        number=104,
        title="Add safe sanitizer",
        body=VALID_COST_BODY + f"\n<!-- erwin-claim:{'c' * 40} -->",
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
        checks=(
            CheckRecord("factory-checks", "check_run", "COMPLETED", "SUCCESS", "b" * 40, "2026-12-13T10:05:00Z"),
        ),
        commits=(CommitAuthorRecord("b" * 40, "TeodorDjelic", "web-flow", "feat: sanitizer"),),
        linked_issue_numbers=(104,),
        linked_issue_authors={104: "TeodorDjelic"},
    )
    defaults.update(overrides)
    return PrBundle(**defaults)


class TestTwoCloneSharedStateCAS(unittest.TestCase):
    def test_two_clones_cas_agreement_conflict_capacity_and_pre_pr_deadline_carryover(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            _, clone_a, clone_b = _make_two_clones(Path(tmp))
            store_a = GitRefSharedStateStore(clone_a)
            store_b = GitRefSharedStateStore(clone_b)

            # 1. Pre-PR issue deadline stored before PR exists and carried forward on PR binding
            dl = IssueDeadlineRecord(
                issue_number=104,
                job_id="issue-104-abc",
                writer_owner="TeodorDjelic",
                size_class="small",
                admitted_at="2026-12-13T10:00:00+00:00",
                deadline_at="2026-12-13T11:00:00+00:00",
            )
            store_b.put_issue_deadline(dl, None)
            oid_pr, bound = bind_pr_record_from_issue_deadline(
                store_b,
                pr_number=104,
                issue_number=104,
                writer_owner="TeodorDjelic",
                default_size_class="medium",
                now_iso="2026-12-13T10:25:00+00:00",
                default_deadline_iso="2026-12-13T12:55:00+00:00",
                claim_sha="c" * 40,
            )
            # Carried forward admission time and 60-min small deadline!
            self.assertEqual(bound.admitted_at, "2026-12-13T10:00:00+00:00")
            self.assertEqual(bound.deadline_at, "2026-12-13T11:00:00+00:00")
            self.assertEqual(bound.size_class, "small")

            # 2. Both clones read same OID; A updates; B's stale CAS update MUST fail
            oid_a, rec_a = store_a.get_pr_record(104)
            oid_b, rec_b = store_b.get_pr_record(104)
            self.assertEqual(oid_a, oid_pr)
            self.assertEqual(oid_b, oid_pr)
            assert rec_a is not None and rec_b is not None

            updated_a = SharedPrRecord(**{**rec_a.to_dict(), "claim_sha": "d" * 40})
            store_a.put_pr_record(updated_a, oid_a)
            with self.assertRaises(SharedStateConflictError):
                store_b.put_pr_record(rec_b, oid_b)

            # 3. Repo-wide capacity CAS: two PCs competing for the last slot on DIFFERENT PRs cannot both win
            cap_oid_a, cap_a = store_a.get_capacity_record()
            cap_oid_b, cap_b = store_b.get_capacity_record()
            self.assertEqual(cap_oid_a, cap_oid_b)

            lease_a = SlotLease("lease-a", "K0V4C", "peer_review", "pr:201", "2026-12-13T10:30:00+00:00")
            lease_b = SlotLease("lease-b", "TeodorDjelic", "peer_review", "pr:202", "2026-12-13T10:30:00+00:00")

            store_a.put_capacity_record(CapacityRecord(leases=(lease_a,), updated_at="2026-12-13T10:30:00+00:00"), cap_oid_a)
            with self.assertRaises(SharedStateConflictError):
                store_b.put_capacity_record(CapacityRecord(leases=(lease_b,), updated_at="2026-12-13T10:30:00+00:00"), cap_oid_b)

            # 4. ReadOnlySharedStateStore blocks all writes
            ro = ReadOnlySharedStateStore(store_a)
            with self.assertRaises(WriteBlockedError):
                ro.put_pr_record(updated_a, oid_a)


class TestClaimsTrustSupersedeTimeboxAndMergeGates(unittest.TestCase):
    def test_factory_claim_protects_writer_while_permitting_readonly_peer_review(self) -> None:
        pr = _make_pr()
        claims = {104: ClaimInfo(issue_number=104, claim_sha="c" * 40, owner_login="TeodorDjelic", active=True)}

        # Non-claimant K0V4C cannot write or merge, CAN perform read-only peer review on green CI
        as_peer = evaluate_claim_and_peer_eligibility(pr, claims, me="K0V4C", peer="TeodorDjelic")
        self.assertTrue(as_peer.is_factory_claimed)
        self.assertFalse(as_peer.can_write)
        self.assertFalse(as_peer.can_merge)
        self.assertTrue(as_peer.can_peer_review)

        # Claimant TeodorDjelic can write and merge, cannot peer-review own PR
        as_writer = evaluate_claim_and_peer_eligibility(pr, claims, me="TeodorDjelic", peer="K0V4C")
        self.assertTrue(as_writer.can_write)
        self.assertTrue(as_writer.can_merge)
        self.assertFalse(as_writer.can_peer_review)

    def test_outsider_comment_does_not_veto_owner_pr_while_carried_external_and_fork_hold(self) -> None:
        # Unrelated outsider comment -> flagged without veto
        pr_with_outsider_comment = _make_pr(
            comments=(CommentRecord("IC_kwDOExt1", 1, "random-user", "Nice work!", "2026-12-13T10:02:00Z"),)
        )
        trust = evaluate_trust_and_holds(pr_with_outsider_comment)
        self.assertEqual(trust.status, "TRUSTED")
        self.assertFalse(trust.hard_hold)
        self.assertEqual(trust.outsider_comment_ids, ("IC_kwDOExt1",))

        # Carried external Co-authored-by -> hard HOLD_PR
        pr_coauthor = _make_pr(
            commits=(
                CommitAuthorRecord(
                    "b" * 40, "TeodorDjelic", "TeodorDjelic", "feat: x\n\nCo-authored-by: Outsider <out@example.com>"
                ),
            )
        )
        trust_co = evaluate_trust_and_holds(pr_coauthor)
        self.assertEqual(trust_co.status, "HOLD_PR")
        self.assertTrue(trust_co.hard_hold)

        # Fork PR -> hard HOLD_PR
        pr_fork = _make_pr(is_cross_repository=True, head_repository_owner="outsider-fork")
        trust_fork = evaluate_trust_and_holds(pr_fork)
        self.assertEqual(trust_fork.status, "HOLD_PR")
        self.assertTrue(trust_fork.hard_hold)

    def test_official_copilot_trailer_and_strict_human_coauthor_no_substring_trust(self) -> None:
        copilot_trailer = "Co-authored-by: Copilot <223556219+Copilot@users.noreply.github.com>"

        # 1. Verified owner author + committer with exact official Copilot trailer -> TRUSTED
        pr_copilot = _make_pr(
            commits=(
                CommitAuthorRecord("b" * 40, "TeodorDjelic", "TeodorDjelic", f"feat: ok\n\n{copilot_trailer}"),
            )
        )
        self.assertFalse(evaluate_trust_and_holds(pr_copilot).hard_hold)

        # 2. Exact Copilot trailer NEVER waives an outsider commit author -> HOLD_PR
        pr_outsider_with_copilot = _make_pr(
            commits=(
                CommitAuthorRecord("b" * 40, "evil-outsider", "web-flow", f"feat: sneaky\n\n{copilot_trailer}"),
            )
        )
        self.assertTrue(evaluate_trust_and_holds(pr_outsider_with_copilot).hard_hold)

        # 3. Copilot lookalike email -> HOLD_PR
        pr_fake_copilot = _make_pr(
            commits=(
                CommitAuthorRecord(
                    "b" * 40,
                    "TeodorDjelic",
                    "TeodorDjelic",
                    "feat: x\n\nCo-authored-by: Copilot <999999+Copilot@users.noreply.github.com>",
                ),
            )
        )
        self.assertTrue(evaluate_trust_and_holds(pr_fake_copilot).hard_hold)

        # 4. Human lookalike exploiting substring match ("fake-K0V4C" or non-noreply email) -> HOLD_PR!
        for spoofed_trailer in (
            "Co-authored-by: fake-K0V4C <evil@example.com>",
            "Co-authored-by: K0V4C <k0v4c@evil.com>",
            "Co-authored-by: Bob <123+K0V4C-bot@users.noreply.github.com>",
        ):
            with self.subTest(trailer=spoofed_trailer):
                pr_spoof = _make_pr(
                    commits=(CommitAuthorRecord("b" * 40, "TeodorDjelic", "web-flow", f"feat: x\n\n{spoofed_trailer}"),)
                )
                self.assertTrue(evaluate_trust_and_holds(pr_spoof).hard_hold)

        # 5. Unambiguous trusted owner GitHub noreply trailer -> TRUSTED
        pr_owner_coauthor = _make_pr(
            commits=(
                CommitAuthorRecord(
                    "b" * 40,
                    "TeodorDjelic",
                    "web-flow",
                    "feat: pair\n\nCo-authored-by: K0V4C <12345+K0V4C@users.noreply.github.com>",
                ),
            )
        )
        self.assertFalse(evaluate_trust_and_holds(pr_owner_coauthor).hard_hold)

    def test_per_slot_cost_spike_risk_required_and_propagated_to_human_hold(self) -> None:
        cfg = {
            "review_panel": {
                "gemini": {"agent": "reviewer-code", "model": "gemini-4-neon"},
                "terra": {"agent": "reviewer-code", "model": "gpt-6.1-terra"},
                "sol": {"agent": "reviewer-code", "model": "gpt-6.2-sol"},
                "haiku": {"agent": "reviewer-code", "model": "claude-haiku-5.5"},
            },
            "surface_reviewers": {"security": {"security": "gpt-6.1-terra"}},
        }
        plan = build_panel_dispatch_plan(cfg, surfaces=("security",))
        gates_ok = DeterministicGateResults(True, True, True, True)

        # 1. Missing per-slot cost_spike_risk on a required slot MUST fail closed (never APPROVE)
        missing_cost = {
            "reviewers": {
                "gemini": {"verdict": "PASS", "cost_spike_risk": "low"},
                "terra": {"verdict": "PASS", "cost_spike_risk": "low"},
                "sol": {"verdict": "PASS", "cost_spike_risk": "low"},
                "haiku": {"verdict": "PASS", "cost_spike_risk": "low"},
                "security": {"verdict": "PASS"},  # missing cost_spike_risk!
            }
        }
        ok_missing, _, _, _, _, reasons_missing = validate_formal_council_result(
            plan, missing_cost, pr_body=VALID_COST_BODY, ci_passed=True, gate_results=gates_ok
        )
        self.assertFalse(ok_missing)
        self.assertTrue(any("cost_spike_risk" in r for r in reasons_missing))

        # 2. Any required slot reporting spike-risk on a low-body PASS PR -> COMMENT with cost_spike_risk human gate!
        slot_spike = {
            "reviewers": {
                "gemini": {"verdict": "PASS", "cost_spike_risk": "low"},
                "terra": {"verdict": "PASS", "cost_spike_risk": "low"},
                "sol": {"verdict": "PASS", "cost_spike_risk": "none"},
                "haiku": {"verdict": "PASS", "cost_spike_risk": "low"},
                "security": {"verdict": "PASS", "cost_spike_risk": "spike-risk"},
            }
        }
        ok_spike, ev_spike, _, _, hg_spike, _ = validate_formal_council_result(
            plan, slot_spike, pr_body=VALID_COST_BODY, ci_passed=True, gate_results=gates_ok
        )
        self.assertTrue(ok_spike)
        self.assertEqual(ev_spike, "COMMENT")
        self.assertIn("cost_spike_risk", hg_spike)

    def test_same_sha_question_supersede_and_new_head_invalidation(self) -> None:
        pr = _make_pr(
            comments=(
                CommentRecord("IC_kwDOQ1", 10, "K0V4C", "Required question: does it reject `..`?", "2026-12-13T10:01:00Z"),
                CommentRecord("IC_kwDOA1", 11, "TeodorDjelic", "**Yes.**\n\n<!-- erwin: Re: IC_kwDOQ1 -->", "2026-12-13T10:02:00Z"),
            )
        )
        rec = reconcile_comment_targets(pr, expected_responder="TeodorDjelic")
        ci = evaluate_ci_terminal_pass(pr.checks, pr.head_sha)
        shared = SharedPrRecord(
            pr_number=104,
            writer_owner="TeodorDjelic",
            size_class="small",
            admitted_at="2026-12-13T10:00:00+00:00",
            deadline_at="2026-12-13T11:00:00+00:00",
            council_evidence=CouncilEvidence(
                base_ref="main",
                base_sha="a" * 40,
                head_sha="b" * 40,
                reviewer="K0V4C",
                verdict="PASS",
                open_required_question_ids=("IC_kwDOQ1",),
            ),
        )
        sup = evaluate_same_sha_supersede(pr, shared, rec, ci, lambda _pr, _ev, _rec: True)
        self.assertTrue(sup.can_supersede_approve)
        self.assertTrue(sup.zero_empty_push)
        self.assertTrue(sup.zero_repeat_council)

        # Any new head_sha invalidates prior council evidence
        pr_new_head = _make_pr(
            head_sha="e" * 40,
            checks=(CheckRecord("factory-checks", "check_run", "COMPLETED", "SUCCESS", "e" * 40, "2026-12-13T10:10:00Z"),),
        )
        ci_new = evaluate_ci_terminal_pass(pr_new_head.checks, pr_new_head.head_sha)
        sup_inv = evaluate_same_sha_supersede(pr_new_head, shared, rec, ci_new, lambda _pr, _ev, _rec: True)
        self.assertFalse(sup_inv.can_supersede_approve)
        self.assertTrue(sup_inv.invalidated)

    def test_timeboxes_single_peer_extension_and_expiry_merge_or_park(self) -> None:
        admitted = "2026-12-13T10:00:00+00:00"
        self.assertEqual(compute_initial_deadline(admitted, "small"), "2026-12-13T11:00:00+00:00")
        self.assertEqual(compute_initial_deadline(admitted, "medium"), "2026-12-13T12:30:00+00:00")
        self.assertEqual(compute_initial_deadline(admitted, "large"), "2026-12-13T14:00:00+00:00")

        rec = SharedPrRecord(
            pr_number=104,
            writer_owner="TeodorDjelic",
            size_class="small",
            admitted_at=admitted,
            deadline_at=compute_initial_deadline(admitted, "small"),
        )
        now = dt.datetime(2026, 12, 13, 10, 50, tzinfo=dt.timezone.utc)

        # Writer cannot self-grant extension
        ext_self, err_self, _ = grant_peer_extension(rec, "TeodorDjelic", now, "new commit")
        self.assertIsNone(ext_self)
        self.assertIn("cannot self-grant", err_self or "")

        # Peer cannot grant without progress evidence
        ext_noprog, err_noprog, _ = grant_peer_extension(rec, "K0V4C", now, "   ")
        self.assertIsNone(ext_noprog)
        self.assertIn("progress evidence", err_noprog or "")

        # Single peer extension (+15 min for small) succeeds
        ext_ok, err_ok, needs_human = grant_peer_extension(rec, "K0V4C", now, "verified commit e123456")
        self.assertIsNotNone(ext_ok)
        self.assertIsNone(err_ok)
        self.assertFalse(needs_human)
        assert ext_ok is not None
        self.assertEqual(ext_ok.deadline_at, "2026-12-13T11:15:00+00:00")

        # Second extension rejected -> requires human owner sign-off
        ext_second, _, needs_human2 = grant_peer_extension(ext_ok, "K0V4C", now, "another commit")
        self.assertIsNone(ext_second)
        self.assertTrue(needs_human2)

        # At expiry: merge if all gates pass, else park safely with status:blocked
        expired_now = dt.datetime(2026, 12, 13, 11, 20, tzinfo=dt.timezone.utc)
        tb_merge = evaluate_timebox(ext_ok, expired_now, merge_gates_pass=True)
        self.assertEqual(tb_merge.action, "merge")

        tb_park = evaluate_timebox(ext_ok, expired_now, merge_gates_pass=False)
        self.assertEqual(tb_park.action, "park")
        self.assertEqual(tb_park.labels_to_add, ("status:blocked",))
        self.assertIsNotNone(tb_park.stall)
        assert tb_park.stall is not None
        self.assertEqual(tb_park.stall.responsible_party, "TeodorDjelic")

    def test_merge_gate_claimant_only_post_approval_question_and_cost_spike_block(self) -> None:
        pr = _make_pr(
            review_decision="APPROVED",
            reviews=(
                ReviewRecord("PRR_1", "K0V4C", "APPROVED", "Looks good", "b" * 40, "2026-12-13T10:06:00Z"),
            ),
        )
        shared_pass = SharedPrRecord(
            pr_number=104,
            writer_owner="TeodorDjelic",
            size_class="small",
            admitted_at="2026-12-13T10:00:00+00:00",
            deadline_at="2026-12-13T11:00:00+00:00",
            council_evidence=CouncilEvidence("main", "a" * 40, "b" * 40, "K0V4C", "PASS"),
        )
        claims = {104: ClaimInfo(104, "c" * 40, owner_login="TeodorDjelic", active=True, local_owned=True)}
        gates = DeterministicGateResults(True, True, True, True)
        rec = reconcile_comment_targets(pr, expected_responder="TeodorDjelic")

        # Claimant TeodorDjelic passes when council_evidence + APPROVED reviewDecision present
        ok = evaluate_merge_gate(pr, shared_pass, gates, me="TeodorDjelic", peer="K0V4C", claims=claims, reconciliation=rec)
        self.assertTrue(ok.allowed, ok.reasons)

        # Null reviewDecision or missing council_evidence blocks auto-merge!
        pr_null_dec = _make_pr(reviews=pr.reviews, review_decision=None)
        self.assertFalse(
            evaluate_merge_gate(pr_null_dec, shared_pass, gates, me="TeodorDjelic", peer="K0V4C", claims=claims, reconciliation=rec).allowed
        )
        self.assertFalse(
            evaluate_merge_gate(pr, None, gates, me="TeodorDjelic", peer="K0V4C", claims=claims, reconciliation=rec).allowed
        )

        # Non-claimant K0V4C is refused
        not_claimant = evaluate_merge_gate(pr, shared_pass, gates, me="K0V4C", peer="TeodorDjelic", claims=claims, reconciliation=rec)
        self.assertFalse(not_claimant.allowed)

        # Post-approval question from peer blocks merge even with prior approval on same head_sha
        pr_post_q = _make_pr(
            review_decision="APPROVED",
            reviews=pr.reviews,
            comments=(
                CommentRecord("IC_kwDOPostQ", 99, "K0V4C", "Quick question before landing: does this handle empty input?", "2026-12-13T10:07:00Z"),
            ),
        )
        rec_post_q = reconcile_comment_targets(pr_post_q, expected_responder="TeodorDjelic")
        blocked_post_q = evaluate_merge_gate(
            pr_post_q, shared_pass, gates, me="TeodorDjelic", peer="K0V4C", claims=claims, reconciliation=rec_post_q
        )
        self.assertFalse(blocked_post_q.allowed)
        self.assertTrue(any("post-approval" in r or "blocking" in r for r in blocked_post_q.reasons))

        # Cost-Spike Risk: spike-risk prohibits automatic merge
        spike_body = VALID_COST_BODY.replace("`low`", "`spike-risk`")
        self.assertFalse(parse_cost_impact(spike_body).auto_merge_allowed)

    def test_real_issue_claim_worker_id_local_wal_proof_and_peer_review_compatibility(self) -> None:
        import hashlib
        import json

        with tempfile.TemporaryDirectory() as tmp:
            _, clone_a, clone_b = _make_two_clones(Path(tmp))
            worker_hex = "a1b2c3d4e5f60718293a4b5c6d7e8f90"
            job_id = "issue-104-deadbeef"
            claim_payload = {
                "repo": "K0V4C/Erwin",
                "issue": 104,
                "job": job_id,
                "run": "1" * 32,
                "owner": worker_hex,
                "created_at": "2026-12-13T10:00:00+00:00",
                "head": "factory/issue-104",
                "base": "main",
            }
            # Push real issue_claim.py format ref to bare origin from clone_b
            tree = subprocess.run(
                ["git", "-C", str(clone_b), "mktree"], input="", text=True, capture_output=True, check=True
            ).stdout.strip()
            claim_sha = subprocess.run(
                ["git", "-C", str(clone_b), "-c", "commit.gpgSign=false", "commit-tree", tree, "-m", json.dumps(claim_payload)],
                text=True, capture_output=True, check=True,
            ).stdout.strip()
            _git(clone_b, "push", "origin", f"{claim_sha}:refs/heads/factory-claims/issue-104")

            pr = _make_pr(body=VALID_COST_BODY + f"\n<!-- erwin-claim:{claim_sha} -->")

            # Peer K0V4C on clone_a sees 32-hex worker claim -> CANNOT write, CAN review peer PR read-only!
            claims_a = GitRemoteClaimsProvider(clone_a)()
            peer_el = evaluate_claim_and_peer_eligibility(pr, claims_a, me="K0V4C", peer="TeodorDjelic")
            self.assertFalse(peer_el.can_write)
            self.assertFalse(peer_el.can_merge)
            self.assertTrue(peer_el.can_peer_review, peer_el.reasons)

            # Author TeodorDjelic on clone_b WITHOUT local WAL proof -> HELD (can_write=False)!
            claims_b_no_wal = GitRemoteClaimsProvider(clone_b)()
            author_no_wal = evaluate_claim_and_peer_eligibility(pr, claims_b_no_wal, me="TeodorDjelic", peer="K0V4C")
            self.assertFalse(author_no_wal.can_write)

            # Author TeodorDjelic WITH matching local worker-id + acquired WAL -> can_write & can_merge!
            claims_dir = clone_b / "factory" / "jobs" / ".claims"
            claims_dir.mkdir(parents=True, exist_ok=True)
            (claims_dir / "worker-id").write_text(json.dumps(worker_hex), encoding="utf-8")
            wal_key = hashlib.sha256(job_id.encode("utf-8")).hexdigest()
            (claims_dir / f"{wal_key}.json").write_text(
                json.dumps({"sha": claim_sha, "owner": worker_hex, "phase": "acquired"}), encoding="utf-8"
            )
            claims_b_with_wal = GitRemoteClaimsProvider(clone_b)()
            author_ok = evaluate_claim_and_peer_eligibility(pr, claims_b_with_wal, me="TeodorDjelic", peer="K0V4C")
            self.assertTrue(author_ok.can_write, author_ok.reasons)
            self.assertTrue(author_ok.can_merge)

            # Missing remote claim when PR body has claim marker -> ambiguous_claim HOLD (never silent author write!)
            missing_el = evaluate_claim_and_peer_eligibility(pr, {}, me="TeodorDjelic", peer="K0V4C")
            self.assertTrue(missing_el.ambiguous_claim)
            self.assertFalse(missing_el.can_write)
            self.assertFalse(missing_el.can_peer_review)

    def test_inferred_surfaces_pinned_gate_provider_and_strict_formal_disposition(self) -> None:
        import json

        self.assertEqual(
            infer_required_surfaces(["app/lib/screens/home_screen.dart", "factory/operator/gates.py"]),
            ("security", "ui"),
        )
        cfg = {
            "review_panel": {
                "gemini": {"agent": "reviewer-code", "model": "gemini-4-neon"},
                "terra": {"agent": "reviewer-code", "model": "gpt-6.1-terra"},
                "sol": {"agent": "reviewer-code", "model": "gpt-6.2-sol"},
                "haiku": {"agent": "reviewer-code", "model": "claude-haiku-5.5"},
            },
            "surface_reviewers": {"security": {"security": "gpt-6.1-terra"}},
        }
        plan = build_panel_dispatch_plan(cfg, surfaces=("security",))
        all_pass = {
            "reviewers": {
                "gemini": {"verdict": "PASS", "cost_spike_risk": "low"},
                "terra": {"verdict": "PASS", "cost_spike_risk": "low"},
                "sol": {"verdict": "PASS", "cost_spike_risk": "none"},
                "haiku": {"verdict": "PASS", "cost_spike_risk": "low"},
                "security": {"verdict": "PASS", "cost_spike_risk": "low"},
            }
        }
        # Missing gate_results -> NEVER APPROVE
        ok_no_gate, _, _, _, _, _ = validate_formal_council_result(
            plan, all_pass, pr_body=VALID_COST_BODY, ci_passed=True, gate_results=None
        )
        self.assertFalse(ok_no_gate)

        # Validated technical PASS with spike-risk -> COMMENT (never APPROVE, never REQUEST_CHANGES)
        spike_body = VALID_COST_BODY.replace("`low`", "`spike-risk`")
        ok_spike, ev_spike, _, _, hg_spike, _ = validate_formal_council_result(
            plan, all_pass, pr_body=spike_body, ci_passed=True, gate_results=DeterministicGateResults(True, True, True, True)
        )
        self.assertTrue(ok_spike)
        self.assertEqual(ev_spike, "COMMENT")
        self.assertIn("cost_spike_risk", hg_spike)

        # TrustedPinnedGateProvider verifies pinned artifact without executing branch code
        with tempfile.TemporaryDirectory() as tmp:
            ev_dir = Path(tmp)
            pr = _make_pr()
            provider = TrustedPinnedGateProvider(ev_dir, expected_repo="K0V4C/Erwin")
            self.assertFalse(provider(pr).auto_merge_eligible)
            (ev_dir / f"pr-{pr.number}-{pr.head_sha}.json").write_text(
                json.dumps(
                    {
                        "repo": "K0V4C/Erwin",
                        "pr_number": pr.number,
                        "base_ref": pr.base_ref,
                        "base_sha": pr.base_sha,
                        "head_sha": pr.head_sha,
                        "risk_classify": {"passed": True, "auto_merge_eligible": True},
                        "checks": {"passed": True},
                        "verify_test_diff": {"passed": True},
                    }
                ),
                encoding="utf-8",
            )
            verified = provider(pr)
            self.assertTrue(verified.auto_merge_eligible)
            ok_approve, ev_approve, _, _, _, _ = validate_formal_council_result(
                plan, all_pass, pr_body=VALID_COST_BODY, ci_passed=True, gate_results=verified
            )
            self.assertTrue(ok_approve)
            self.assertEqual(ev_approve, "APPROVE")

    def test_panel_dispatch_plan_mandates_ponytail_and_fails_closed_on_missing_slot(self) -> None:
        cfg = {
            "review_panel": {
                "gemini": {"agent": "reviewer-code", "model": "gemini-4-neon"},
                "terra": {"agent": "reviewer-code", "model": "gpt-6.1-terra"},
                "sol": {"agent": "reviewer-code", "model": "gpt-6.2-sol"},
                "haiku": {"agent": "reviewer-code", "model": "claude-haiku-5.5"},
            },
            "surface_reviewers": {
                "ui": {"ui": "claude-haiku-5.5", "ux": "claude-sonnet-5.5"},
                "security": {"security": "gpt-6.1-terra"},
            },
        }
        plan = build_panel_dispatch_plan(cfg, surfaces=("security", "ui"))
        self.assertEqual(plan.spec_writer_skills, ("ponytail",))
        self.assertEqual(plan.builder_skills, ("ponytail",))
        self.assertEqual(len(plan.core_reviewers), 4)
        neon = [r for r in plan.core_reviewers if r.slot == "gemini"][0]
        self.assertEqual(neon.required_skills, ("ponytail-review",))
        self.assertEqual({s.slot for s in plan.surface_reviewers}, {"security", "ui", "ux"})

        # Omitted core slot fails closed
        broken_cfg = {"review_panel": {k: v for k, v in cfg["review_panel"].items() if k != "sol"}}
        with self.assertRaises(ValueError):
            build_panel_dispatch_plan(broken_cfg)


if __name__ == "__main__":
    unittest.main()
