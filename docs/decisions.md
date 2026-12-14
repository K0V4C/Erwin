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

## D-004: Local Private SQLite Cache + Immutable Per-Device Append-Only Sync Directory
- **Date:** 2026-12-12T12:52:51Z
- **Job:** research-syncthing-storage
- **Status:** proposed
- **Context:** Issue `#10` requires a cross-platform storage architecture that lets privacy-conscious users optionally point Erwin at a Syncthing-synced folder across Android, iOS, macOS, Linux, and Windows (with honest Web fallback) without risking financial data loss or silent corruption.
- **Options:** (A) Sync a live SQLite database (`*.db`/`-wal`/`-shm`) directly in the user-selected folder, (B) Sync a single mutable JSON/CRDT file rewritten in-place by every device, (C) Keep SQLite strictly in OS-private app storage as a disposable, rebuildable read/query cache backed by crash-safe private `local_journal/` + `accepted_remote_log/` + `exclusion_mirror/` + `private_quarantine/`, and store only immutable, integrity-framed, per-device append-only JSONL op segments (`ops/<device-id>/<ulid>.jsonl`, mandatory full authoritative replay in v1), export-only hash-verified snapshots (`snapshots/<device-id>/<ulid>.json`), `versions/` floor markers, `exclusions/` markers, and `manifest.json` published via race-safe no-clobber staging + `fsync` before close + exact-digest read-back verification, with Class A deterministic auto-merge and Class B user-visible conflict queue for concurrent financial edits.
- **Choice:** Selected (C) (specified in `docs/research/syncthing-storage.md`) because live SQLite syncing risks WAL/SHM split-brain and non-atomic B-tree corruption, single-file writes create frequent `.sync-conflict` races, and per-device immutable ULID segments eliminate normal write-write collisions while remaining compatible with Android SAF, Apple App Sandbox bookmarks, Windows file locking, and explicit conflict recovery.

## D-007: Persist user locale preference with shared_preferences behind LocalePreferenceStore
- **Date:** 2026-12-12T22:17:24+00:00
- **Job:** issue-20-7ebaa5172e174a0bb07cff94103a35e0
- **Status:** accepted
- **Context:** Issue #20 requires persisting the user's explicit locale tag across Android, iOS, macOS, Linux, Windows, and Web before the local SQLite database layer lands, while keeping the persistence layer swappable.
- **Options:** 1) shared_preferences behind an abstract LocalePreferenceStore interface; 2) bespoke dart:io file + web storage implementation; 3) wait for SQLite persistence layer.
- **Choice:** Use shared_preferences (^2.3.0) behind LocalePreferenceStore with SharedPreferencesLocalePreferenceStore as the default implementation and InMemoryLocalePreferenceStore for tests. Also add cupertino_ui (^1.1.8, already transitive via material_ui) as a direct dependency for non-deprecated GlobalCupertinoLocalizations on Flutter 3.47+.

## D-008: LocaleController serialized persistence, independent resolvedSystemLocale, and Linux-scoped Serbian goldens
- **Date:** 2026-12-12T22:55:25+00:00
- **Job:** issue-20-7ebaa5172e174a0bb07cff94103a35e0
- **Status:** accepted
- **Context:** Review and critic rounds for Issue #20 required deterministic handling of overlapping locale writes, explicit surfacing of SharedPreferences write/remove failures, accurate System default locale labels when an explicit app locale is active, and zero per-test skip flags on platform-dependent Serbian golden baselines.
- **Options:** 1) Serialize LocaleController writes via an internal queue with _mutationVersion error guarding, throw StateError on false SharedPreferences setString/remove, derive resolvedSystemLocale independently from _preferredOption, and scope localization_shell_golden_test.dart to Linux with @TestOn('linux'); 2) Leave fire-and-forget writes, derive System default label from active locale, and gate goldens with per-test skip: flags.
- **Choice:** Option 1: Serialize all LocaleController persistence operations in intent order with _mutationVersion stale-error suppression, propagate false SharedPreferences writes/removals as StateError, compute resolvedSystemLocale independently of the overridden app locale for ErwinLocaleSelector, and declare @TestOn('linux') at file level for Serbian golden baselines matching Linux CI font rasterization.
