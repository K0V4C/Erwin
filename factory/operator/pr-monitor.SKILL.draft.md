---
name: pr-monitor-draft
description: Inert future canary cutover template for Issue #100 unified two-maintainer operator (python3 -m factory.operator). NOT active; outside .github/skills/.
---

# Inert Draft Skill: Unified Two-Maintainer Operator (`#100`)

> **Status:** INERT DRAFT — Do **not** copy to `.github/skills/pr-monitor/SKILL.md` or register any schedule until Gate 0 (PM-1 + PM-2), Gate 1 (hosting/cost review), Phase 1 (disposable repo proof), and Phase 2 (live read-only shadow) are explicitly authorized by `@K0V4C` or `@TeodorDjelic`.

## Future Canary Entrypoint

Once authorized for Phase 3 canary cutover, this thin wrapper delegates deterministic state, capacity leasing, identity verification, and comment formatting to `python3 -m factory.operator`:

1. **Verify local operator posture:**
   ```bash
   python3 -m factory.operator status --operator <K0V4C|TeodorDjelic>
   ```
2. **Run one read-only shadow cycle (zero writes):**
   ```bash
   python3 -m factory.operator tick --operator <K0V4C|TeodorDjelic> --mode shadow --allow-shadow --once
   ```
3. **Run one live finite cycle (targeted wake or 5-minute sweep; only after `operator.enabled=true`, PM-1, PM-2):**
   ```bash
   python3 -m factory.operator tick --operator <K0V4C|TeodorDjelic> --mode live --once [--receiver-url <url> --receiver-token-file <path> --wait-seconds 10 --gate-evidence-dir <path>]
   ```
4. **Finite, durable session worker handoff (`lease -> act -> complete`, no arbitrary command execution):**
   - When `tick` emits `{"action": "handoff_leased", "handoff_id": "<id>", "work_class": "peer_review" | "own_pr_fix", ...}`, the session performs the bounded review or reply work and submits the structured result:
   ```bash
   python3 -m factory.operator complete-handoff --operator <K0V4C|TeodorDjelic> --mode live --handoff-id <id> --result-file <result.json> [--gate-evidence-dir <path>]
   ```
   - `complete-handoff` re-reads identity (`gh api user`), canonical base/head SHAs, claims, and gates under the lease before submitting formal reviews/replies and releasing capacity. For `peer_review`, every required core and inferred specialist slot must report both `verdict` (`PASS` | `CHANGES`) and `cost_spike_risk` (`none` | `low` | `spike-risk`).
5. **Cooperative stop / rollback (preserves claims and lets in-flight workers finish cleanly):**
   ```bash
   python3 -m factory.operator stop --operator <K0V4C|TeodorDjelic> --reason canary_rollback
   ```
