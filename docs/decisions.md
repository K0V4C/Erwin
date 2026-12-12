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

## D-003: Pure-Dart Zero-Dependency Cloud Contract Layer & Honest Offline Adapters
- **Date:** 2026-12-12T22:02:23+00:00
- **Job:** issue-72-730e8a6f8eff4697831dbfa68fa1c613
- **Status:** proposed
- **Context:** Issue #72 requires provider-neutral, Azure-ready app-side cloud contracts under app/lib/core/cloud/ without provisioning Azure resources or adding cloud/HTTP SDKs before owner cloud sign-off.
- **Options:** (A) Add package:http and optional HTTP loopback flags; (B) Pure-Dart CloudTransport abstraction with zero new pubspec dependencies, unconditional HTTPS enforcement in CloudConfig, explicit Money JSON helper in core/cloud/, and honest offline-adapter split (empty/noop reads & idempotent disconnects succeed while remote mutations return CloudErrorCode.offline).
- **Choice:** Selected (B) to preserve zero-dependency cross-platform portability across android/ios/macos/linux/windows/web, eliminate HTTP downgrade misconfiguration risk, keep app/lib/core/domain/ untouched, and prevent offline mode from silently misreporting unsynced remote mutations as succeeded.
