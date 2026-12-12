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

## D-002: Local Private SQLite Cache + Immutable Per-Device Append-Only Sync Directory
- **Date:** 2026-12-12T12:52:51Z
- **Job:** research-syncthing-storage
- **Status:** proposed
- **Context:** Issue `#10` requires a cross-platform storage architecture that lets privacy-conscious users optionally point Erwin at a Syncthing-synced folder across Android, iOS, macOS, Linux, and Windows (with honest Web fallback) without risking financial data loss or silent corruption.
- **Options:** (A) Sync a live SQLite database (`*.db`/`-wal`/`-shm`) directly in the user-selected folder, (B) Sync a single mutable JSON/CRDT file rewritten in-place by every device, (C) Keep SQLite strictly in OS-private app storage as a disposable, rebuildable read/query cache backed by crash-safe private `local_journal/` + `accepted_remote_log/` + `exclusion_mirror/` + `private_quarantine/`, and store only immutable, integrity-framed, per-device append-only JSONL op segments (`ops/<device-id>/<ulid>.jsonl`, mandatory full authoritative replay in v1), export-only hash-verified snapshots (`snapshots/<device-id>/<ulid>.json`), `versions/` floor markers, and `manifest.json` published via race-safe no-clobber staging + `fsync` before close + exact-digest read-back verification, with Class A deterministic auto-merge and Class B user-visible conflict queue for concurrent financial edits.
- **Choice:** Selected (C) (specified in `docs/research/syncthing-storage.md`) because live SQLite syncing risks WAL/SHM split-brain and non-atomic B-tree corruption, single-file writes create frequent `.sync-conflict` races, and per-device immutable ULID segments eliminate normal write-write collisions while remaining compatible with Android SAF, Apple App Sandbox bookmarks, Windows file locking, and explicit conflict recovery.
