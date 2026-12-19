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

## D-005: Operator marker stripping, exact Copilot coauthor attribution, and per-slot cost-risk gates
- **Date:** 2026-12-13T14:55:27+00:00
- **Job:** local-webhook-wakeup-prototype
- **Status:** accepted
- **Context:** Owner-directed recovery on draft #101 (head f7d498c) after round-3 critic flagged inline-code marker spoofing, factory-mandated Copilot Co-authored-by hard holds, substring coauthor matching, and missing per-slot cost-spike validation.
- **Options:** A) Strip only fenced/blockquote markdown, reject all non-owner Co-authored-by trailers, and check only PR-level cost risk; B) Strip CommonMark variable-backtick inline/multiline code spans + require standalone hidden markers while preserving legacy Re:, allow only the exact official Copilot trailer alongside independent verified owner author/committer checks with noreply-only human trailers (zero substring trust), and require every core and inferred specialist slot to report cost_spike_risk with spike-risk propagating to human-only COMMENT.
- **Choice:** B: prevents quoted/inline examples from spoofing markers without losing genuine markers after backticked prose, allows standard factory commits with verified owner identity while holding lookalikes/outsiders, and blocks auto-approval on incomplete or spike-risk per-slot cost evidence.

## D-009: Bound local observer state and resume unfinished PR reads
- **Date:** 2026-12-14T02:08:10+00:00
- **Job:** local-webhook-wakeup-prototype
- **Status:** accepted
- **Context:** Two maintainers need progress to survive restarts without unbounded local metadata or repeated GitHub reads. A single event can refer to more PRs than one invocation can verify.
- **Options:** Restart from the first PR or increase the call budget; keep all observer history; or checkpoint completed PRs and retain bounded, replayable local state.
- **Choice:** Keep the default 120-request budget. Save the next unfinished PR and leave the delivery cursor unchanged until the whole event is observed. Apply the 300-second minimum recovery-sweep interval to failed explicit and gap sweeps as well. Limit the separate observer store to 16 MiB and 1,024 rows each for target and failure history; refuse additional work rather than evict unflushed observations. This policy does not enable polling, hosting or GitHub writes.

## D-007: Bound observer recovery and Windows busy responses
- **Date:** 2026-12-14T10:36:00+00:00
- **Job:** local-webhook-wakeup-prototype
- **Status:** revised
- **Context:** An observer must not drop unflushed output under space pressure or leave a permanent stop. Closing a busy connection with unread bytes could reset the Windows response.
- **Options:** Count only committed database bytes and close immediately; or reserve log headroom, recover flushed space, and allow bounded input draining.
- **Choice:** Use SQLite auto_vacuum=FULL with pending WAL headroom and reclaim only flushed output. This can reject work early. A stop sentinel is next_run_only rather than persistent disablement. Windows busy responses allow a shared 20 ms input drain deadline, trading bounded delay for a complete response.
- **Review Note (2026-12-14T21:47:06+00:00):** Bound each opt-in receiver run to at most 3,600 seconds and 10,000 requests; reject larger values before binding. Validate bearer text as ASCII. Record completed observations before a later read failure without advancing the delivery cursor, and honor cooldowns on restart.

## D-008: Keep operator worker handoffs and ambiguous effects recoverable
- **Date:** 2026-12-14T10:48:33+00:00
- **Job:** local-operator-coordination
- **Status:** accepted
- **Context:** The Foreman launches workers outside the finite coordinator process. A crash cannot imply that a worker exited or that a pending write failed.
- **Options:** Launch workers directly and retry on timeout; or persist an owner-private intent, require a worker exit receipt, and reconcile remote state before releasing shared capacity.
- **Choice:** Use the trusted Foreman as worker host, private completion receipts and shared Git leases. Keep unconfirmed effects reserved for reconciliation rather than repeating a write. Keep live mode disabled by default.
- **Review Note (2026-12-14T21:28:03+00:00):** Owner approved separating effects into host.py and worker and reply policy into writer.py. This keeps github_client.py read-only and leaves comments.py responsible for inbound reconciliation, not publishing. No rollout or merge authorization.

## D-006: Offline-first atomic JSON-envelope LocalStore with thin StorageBackend adapters and InheritedWidget DI
- **Date:** 2026-12-12T22:04:40+00:00
- **Job:** issue-19-6e24044dbdb7416cac564bdae19a3fc9
- **Status:** accepted
- **Context:** Issue #19 required an offline-first local storage engine, deterministic forward schema migrations, atomic persistence, typed corruption/permission errors, and DI wiring working across all 6 Flutter platforms (Android, iOS, macOS, Linux, Windows, Web) with minimal dependencies and Syncthing-safe future compatibility (#21).
- **Options:** 1) Pure-Dart atomic JSON-envelope LocalStore behind a 2-method StorageBackend interface (FileStorageBackend + path_provider on native, dart:js_interop KeyValueStorageBackend on Web, InMemoryStorageBackend in tests) with AppStorage/StorageScope InheritedWidget DI; 2) SQLite/Drift with FFI + WASM workers and third-party DI (get_it/riverpod).
- **Choice:** Option 1: Maximizes shared cross-platform Dart code, avoids native SQLite/WASM/codegen build complexity across 6 targets, guarantees atomic temp-file+flush+rename commits without raw live SQLite WAL files, adds only first-party path_provider, and keeps DI zero-dependency and widget-tree scoped. Native filesystem tests are split between cross-platform `file_storage_backend_test.dart` (all OSes, including injectable permission/alias/traversal/payload-cap coverage) and `@TestOn('posix')` `file_storage_backend_posix_test.dart` (real POSIX symlinks and `chmod 000` with hard non-root preconditions and zero runtime `markTestSkipped`).

## D-010: Keep Slack working context separate from review authority
- **Date:** 2026-12-18T10:25:46+00:00
- **Job:** local-pr-monitor-slack
- **Status:** proposed
- **Context:** Two maintainer apps share public PR channels without granting chat any GitHub powers.
- **Options:** Forward free text or use closed, SHA-bound summaries with a private journal and canonical review references.
- **Choice:** Use only fixed public summaries and metadata, authenticated Web API history and a bounded private outbox. Keep GitHub reviews and existing owner reservations authoritative. Require human reconciliation for unresolved ambiguous sends rather than blindly reposting.

## D-011: Allow explicitly approved technical summaries without expanding Slack authority
- **Date:** 2026-12-18T12:33:58+00:00
- **Job:** local-pr-monitor-slack
- **Status:** revised
- **Context:** D-010 fixed phrases cannot convey specific findings or answer ordinary technical questions.
- **Options:** Forward raw worker text, limit messages to fixed phrases, or carry a separately authored public summary.
- **Choice:** Revise only the fixed-text restriction in D-010. Require trusted Foreman approval of one bounded public line, validate on send and receipt, and keep only its hash in metadata. Verify feedback, push and review in strict time order. Preserve local enqueue proof through outages without sharing it as peer authority.

## D-012: Bind Slack topics to reservations rather than GitHub feedback
- **Date:** 2026-12-19T00:42:23+00:00
- **Job:** local-pr-monitor-slack
- **Status:** proposed
- **Context:** Same-head discussions need independent identity, safe verification and restart-safe delivery without a conversational review.
- **Options:** Create GitHub anchor reviews or reuse the existing local outbox and guarded handoffs.
- **Choice:** Hash a pinned reservation for each topic and bind responses to its exact event. Register only hashes in operator evidence. Require a separate private reproduction decision before the existing writer path; retain historical resolved targets only for receipt matching.
