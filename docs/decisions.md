# Autonomous Decision Log

Every non-trivial design choice made autonomously by `spec-writer` or `builder` is logged here
so `@K0V4C` and `@TeodorDjelic` can scan, accept, or revise decisions quickly.

Use `./factory/bin/decisions add|list|review` to manage entries.

Statuses: `proposed` | `accepted` | `revised` | `superseded`

## D-001: Hybrid Open Factory Spec + Deterministic Spine Architecture
- **Date:** 2026-04-16T00:00:00Z
- **Job:** factory-bootstrap
- **Status:** accepted
- **Context:** Erwin needed an AI-first software factory optimized for shipping its first working Flutter app across Android, iOS, macOS, Linux, and Windows quickly and safely without premature deployment/incident ops overhead.
- **Options:** (A) Pure prompt-only agents, (B) Pure heavy external orchestrator, (C) Hybrid combining Warp Open Factory Spec (`factory.yaml`, scorers, benchmarks), Strands Factory patterns (behavioral test-diff, structured decisions, visual catalog), software-factory.dev spec discipline, and zero-dependency Python stdlib scripts.
- **Choice:** Selected (C) so workflows remain declarative, portable, fast to iterate on, and gated by deterministic local checks and multi-model reviews.

## D-002: Factory model routing: Haiku classification and 4-slot review council
- **Date:** 2026-12-12T16:35:21+00:00
- **Job:** issue-78-669de34565c54fe9a5f35c454417f750
- **Status:** accepted
- **Context:** Issue #78 removed the retired high-cost Claude model across factory config, skills, agents, and tests, routed model-based classification (intake) to claude-haiku-5.5, and added a Claude council opinion slot in review_panel while keeping factory/bin/* scripts unmodified.
- **Options:** 1) Add haiku (claude-haiku-5.5, high) as a 4th mandatory parallel review_panel slot alongside gemini, argon, and sol without touching protected factory/bin/* scripts; 2) Modify protected factory/bin/route and factory/bin/job to support an optional opt-in review_panel flag.
- **Choice:** Option 1: Add haiku (claude-haiku-5.5, high) as the 4th mandatory review_panel slot and route steps.intake to claude-haiku-5.5 (medium), keeping gemini-4-neon for primary reasoning/security steps and leaving factory/bin/* untouched.

## D-003: Conserved 1/k job spend attribution, active-only alerts, and TTL-cached background reconciliation
- **Date:** 2026-12-12T19:35:10+00:00
- **Job:** issue-91-1cb3e8c09a6540e187088e45a6521786
- **Status:** proposed
- **Context:** Unclosed stage_spans on historical terminal/paused jobs and 100% billing across overlapping parallel windows inflated per-job spend by 200-600% and flooded the dashboard with stale alerts. Additionally, externally merged PRs left local jobs stuck in non-terminal stages until manually transitioned, and historical `INACTIVE_STAGES` did not cover cancelled/abandoned/closed/archived states.
- **Options:** (1) Drop all overlapping generic-window spend into unattributed, filter only `merged`/`rejected` from alerts, and require manual CLI reconciliation only; (2) Tiered event-first attribution (`agent_id` > unique worktree `cwd` > agent role > `1/k` proration with `$0.0001` largest-remainder conservation) + active-job open-window fallback, expand `INACTIVE_STAGES` to include `cancelled`/`abandoned`/`closed`/`archived` alongside terminal and paused stages, and add 60s TTL-cached single-flight background auto-reconcile on `GET /api/state` (bounded to at most 1 `gh pr list` + max 5 targeted `gh pr view` calls per 60s, 8s deadline with 2s reserved for offline git fallback, zero paid APIs).
- **Choice:** Option 2: (a) Tiered event-first attribution with `1/k` proration and `$0.0001` largest-remainder rounding preserves per-job visibility across parallel runs while strictly enforcing `sum(by_job) + unattributed == local_totals`. Active jobs with open execution spans (or no spans yet) retain `[created_at, now]` open-window fallback so live workspace spend is attributed while running; this tradeoff can temporarily attribute concurrent unattributed workspace spend to an active job until closed. (b) Expanding `INACTIVE_STAGES` (`merged`, `rejected`, `cancelled`, `abandoned`, `closed`, `archived`, `needs-human`, `needs-info`, `spec-approval`) keeps `capacity_snapshot()` and active-only per-job budget alerts consistent while preserving historical spend on cards and modals. Alert banner action controls (`.alert-btn`) use a 32x32px minimum target (exceeding WCAG 2.2 AA's 24x24px minimum and the dashboard's 30px button baseline) as a documented compact operational-UI exception to the mobile 48x48dp touch-target checklist item. (c) 60s TTL-cached single-flight background auto-reconcile on same-origin `GET /api/state` keeps the local dashboard synchronized with externally merged PRs without blocking HTTP responses or invoking any paid APIs, falling back to local Git merge/squash proof when offline.
