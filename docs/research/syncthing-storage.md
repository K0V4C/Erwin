# Cross-Platform User-Selected Data Directory & Syncthing-Safe Storage Architecture

- **Issue:** `#10`
- **Status:** Approved Research Specification
- **Downstream Consumers:** `#19` (Core Offline-First Local Storage), `#21` (Optional User-Selected Sync Directory & Conflict-Aware Sync)
- **Targets Covered:** Android, iOS, macOS, Linux, Windows, Web

---

## 1. Executive Summary & Core Invariant

### Core Invariant (Non-Negotiable)

> **Erwin MUST NEVER place or synchronize a live SQLite database (`*.db`, `*.db-wal`, `*.db-shm`, `*.db-journal`) inside a user-selected or Syncthing-synced folder.**

All local SQLite databases live exclusively in OS-private, non-synced application storage and act strictly as a **disposable, deterministically rebuildable read/query cache**. When a user opts into folder-based synchronization (disabled by default), Erwin reads and writes only **immutable, per-device append-only change-log segments** (`ops/<device-id>/<ulid>.jsonl`) and **periodic canonical snapshots** (`snapshots/<device-id>/<ulid>.json`) inside the user-selected directory.

### Why Syncing a Live SQLite Database Over Syncthing Corrupts Financial Data

Syncthing (and comparable file-level sync tools such as iCloud Drive, Dropbox, or Nextcloud) synchronizes files block-by-block without awareness of SQLite's POSIX/Windows advisory locks or transactional commit boundaries. Syncing a live SQLite database causes four concrete failure modes:

1. **WAL/Main-DB Split-Brain Skew:** In Write-Ahead Logging (WAL) mode, committed state is split across `erwin.db` and `erwin.db-wal`. During a checkpoint, SQLite transfers pages from `-wal` into `.db`. Because Syncthing scans and replicates each file independently, Device B can receive an updated `erwin.db-wal` paired with a stale `erwin.db` (or a truncated `-wal` paired with an uncheckpointed `.db`). Opening that pair produces `SQLITE_CORRUPT` or silently drops committed transactions.
2. **Non-Atomic Multi-Page B-Tree Writes:** A single SQLite transaction updates multiple non-contiguous 4 KB/16 KB pages (table B-tree leaves, index B-trees, freelist trunk pages, header change counter). If Syncthing's watcher hashes blocks mid-write or merges blocks from two devices, the resulting file contains torn pages and broken B-tree interior pointers.
3. **Host-Local `-shm` Index Corruption:** The `-shm` file is a memory-mapped WAL index bound to the local OS page cache and process locks. Replicating `-shm` across hosts corrupts WAL frame offsets and causes crashes or unreadable databases.
4. **Opaque Binary Conflicts:** If two offline devices both record transactions, Syncthing resolves the collision by creating `erwin.sync-conflict-<YYYYMMDD>-<HHMMSS>-<DEVICE>.db`. Because SQLite files are binary B-trees, Syncthing cannot merge rows. Picking the "newer" file silently destroys all offline financial entries from the other device.

### Architectural Separation

```
┌───────────────────────────────────────────────┐
│  Private App Storage (NEVER synced)           │
│  ├── erwin_cache.db (+ -wal, -shm)            │  <-- Fast local queries, indexes, FTS
│  ├── device_identity.json (local deviceId)    │  <-- Stable UUIDv4 per installation
│  └── sync_state.json (watermarks, HLC, URI)   │  <-- Local cursor & bookmark metadata
└──────────────────────▲────────────────────────┘
                       │ Deterministic replay & atomic segment emission
┌──────────────────────▼────────────────────────┐
│  User-Selected Sync Directory (Optional)      │
│  ├── manifest.json                            │  <-- Format & schema version metadata
│  ├── .erwin-tmp/                              │  <-- Same-FS staging for atomic rename
│  ├── .erwin-quarantine/                       │  <-- Preserved corrupt lines/files
│  ├── ops/<device-id>/<ulid>.jsonl             │  <-- Immutable append-only op segments
│  └── snapshots/<device-id>/<ulid>.json        │  <-- Immutable periodic snapshots
└───────────────────────────────────────────────┘
```

---

## 2. 6-Platform Directory Access & Permission Matrix

### Platform Comparison Matrix

| Platform | Directory Picker API | Permission Persistence | Atomic Rename Semantics | Continuous Syncthing Support | Key Constraints & Gotchas |
|---|---|---|---|---|---|
| **Android** | SAF `Intent.ACTION_OPEN_DOCUMENT_TREE` | `ContentResolver.takePersistableUriPermission` (`READ \| WRITE`) | **No POSIX atomic replace** over SAF `DocumentsContract`; unique immutable filenames mandatory | **Supported** (via Syncthing-Fork targeting a user subfolder) | Scoped Storage blocks raw `/storage/emulated/0` paths; SAF forbids root & `Android/data` on API 30+; Binder IPC overhead; persisted URI cap (128 API 29 / 512 API 30+) |
| **iOS** | `UIDocumentPickerViewController` (`[.folder]`) / SwiftUI `.fileImporter` | Security-scoped URL + `.minimalBookmark` (`URL.bookmarkData`), resolved with `startAccessingSecurityScopedResource()` | APFS atomic rename inside local container; File Providers require `NSFileCoordinator` | **Limited / Foreground** (Möbius Sync or File Provider folders; no background daemon) | Strict App Sandbox; bookmarks can go stale; File Provider files may be evicted/unmaterialized; no background directory watchers |
| **macOS** | `NSOpenPanel` (`canChooseDirectories = true`) | Security-scoped bookmark (`options: .withSecurityScope`) + App Sandbox entitlements | POSIX `rename(2)` atomic on same APFS/HFS+ volume + `fsync` file & parent dir | **Full** (native Syncthing daemon on `~/Sync/...`) | Sandbox entitlements required (`user-selected.read-write`, `bookmarks.app-scope`); ignore `.DS_Store` & `._*` AppleDouble files |
| **Linux** | `xdg-desktop-portal` (`FileChooser`) / GTK/Qt native chooser | Plain UTF-8 path (or Flatpak Document Portal grant persisted under `/run/user/$UID/doc/`) | POSIX `rename(2)` atomic on same mount (`EXDEV` across mounts) + `fsync` file & parent dir | **Full** (native Syncthing daemon) | `.erwin-tmp/` must reside inside sync dir (never `/tmp`); Flatpak portal permissions can be revoked externally |
| **Windows** | Win32 `IFileOpenDialog` (`FOS_PICKFOLDERS`) | UTF-16/UTF-8 path string (support `\\?\` extended paths) | `FlushFileBuffers` + `MoveFileExW` (`MOVEFILE_WRITE_THROUGH`); **fails if target handle open** | **Full** (native Syncthing daemon) | Windows Defender & Syncthing scanners hold transient read locks (`ERROR_SHARING_VIOLATION` / `ERROR_ACCESS_DENIED`); requires bounded retry + unique filenames |
| **Web** | **Unsupported for continuous sync** (`<input type="file">` / download for manual export/import) | None across sessions (origin-scoped IndexedDB/OPFS only for local data) | N/A (no host filesystem access) | **Unsupported** (honest UI disclosure + manual snapshot export/import) | `showDirectoryPicker()` is non-standard (Chromium-only), drops grants across restarts, and lacks `fsync`/atomic rename guarantees |

### Detailed Platform Rules

#### 2.1 Android
- **Scoped Storage Reality (API 29+):** Direct `java.io.File` access to shared external storage is prohibited. Requesting `MANAGE_EXTERNAL_STORAGE` is forbidden for Erwin because Google Play restricts it to file managers and backup utilities.
- **Required Flow:** Launch `Intent.ACTION_OPEN_DOCUMENT_TREE`. On result, immediately call `ContentResolver.takePersistableUriPermission(treeUri, FLAG_GRANT_READ_URI_PERMISSION | FLAG_GRANT_WRITE_URI_PERMISSION)` and store `treeUri.toString()` in private `sync_state.json`.
- **Forbidden Roots:** Android 11+ (API 30+) prevents SAF from selecting the root of primary storage (`/storage/emulated/0`), `Download/`, or `Android/data/`. Onboarding copy must instruct users to select a dedicated subfolder (e.g., `Documents/ErwinSync` or `ErwinSync`).
- **I/O & Rename Constraints:** `DocumentsContract` does not support atomic overwrite-rename and may silently rename collisions to `file (1).jsonl`. Because Erwin writes exclusively to unique ULID filenames inside `ops/<device-id>/`, overwrites never occur. Because SAF calls cross Binder IPC, batch operations into multi-record `.jsonl` segments (flushing on debounce or app pause) rather than creating one file per keystroke.

#### 2.2 iOS
- **App Sandbox & Security-Scoped Access:** iOS enforces strict sandboxing. Directory selection uses `UIDocumentPickerViewController(forOpeningContentTypes: [.folder])`.
- **Persistence:** Immediately generate bookmark data via `url.bookmarkData(options: .minimalBookmark, includingResourceValuesForKeys: nil, relativeTo: nil)` (note: `.withSecurityScope` is macOS-only). On subsequent launches, resolve via `URL(resolvingBookmarkData:options:relativeTo:bookmarkDataIsStale:)`. If `bookmarkDataIsStale == true`, regenerate and persist the refreshed bookmark. Every file access cycle MUST bracket operations in `url.startAccessingSecurityScopedResource()` and `defer { url.stopAccessingSecurityScopedResource() }`.
- **Syncthing & File Provider Realities:** iOS does not permit persistent background Syncthing daemons. Users typically sync via Möbius Sync (exposed through the Files app) or a File Provider (Nextcloud, iCloud Drive). Erwin MUST wrap reads and writes in `NSFileCoordinator`, trigger download of evicted/unmaterialized items when needed, and run sync scans on app foreground/resume and manual pull-to-sync rather than relying on background filesystem watchers.

#### 2.3 macOS
- **Entitlements:** App Sandbox builds require `com.apple.security.files.user-selected.read-write` and `com.apple.security.files.bookmarks.app-scope`.
- **Persistence:** Select via `NSOpenPanel` (`canChooseDirectories = true`, `canChooseFiles = false`). Store a security-scoped bookmark via `url.bookmarkData(options: .withSecurityScope, ...)` and resolve with `options: .withSecurityScope`, bracketed by `startAccessingSecurityScopedResource()` / `stopAccessingSecurityScopedResource()`.
- **Filesystem Hygiene:** APFS supports atomic POSIX `rename(2)` within the same volume. Scanner must ignore macOS metadata artifacts (`.DS_Store`, `._*`).

#### 2.4 Linux
- **Local vs. Sync Paths:** Private SQLite cache lives in `$XDG_DATA_HOME/erwin/` (default `~/.local/share/erwin/`). Sync directory is any user-selected path (e.g., `~/Sync/Erwin`).
- **Desktop Portals:** In Flatpak/Snap environments, directory selection uses `xdg-desktop-portal` (`org.freedesktop.portal.FileChooser`). Portal mounts under `/run/user/$UID/doc/<id>/` may exhibit different device IDs than `/tmp`; staging in `<sync-dir>/.erwin-tmp/` guarantees same-filesystem atomic `rename(2)` and avoids `EXDEV`.
- **Durability:** After writing and closing the staged file, call `fsync(fd)` on the file before `rename(2)`, then `fsync(dir_fd)` on the destination directory (`ops/<device-id>/`).

#### 2.5 Windows
- **Local vs. Sync Paths:** Private SQLite cache lives in `%LOCALAPPDATA%\Erwin\`. Sync directory is chosen via `IFileOpenDialog` (`FOS_PICKFOLDERS`).
- **Open-Handle Locking Semantics:** Unlike POSIX, Windows denies renaming over or deleting a file while another process (Windows Defender real-time protection, Search Indexer, or Syncthing's scanner) holds an open handle without `FILE_SHARE_DELETE`.
- **Required Mitigations:**
  1. Never overwrite existing `ops/` or `snapshots/` files (unique ULID filenames).
  2. Call `FlushFileBuffers` before closing the staged handle in `.erwin-tmp/`.
  3. Move staged files with `MoveFileExW(src, dst, MOVEFILE_WRITE_THROUGH)` (adding `MOVEFILE_REPLACE_EXISTING` only for `manifest.json`).
  4. Retry transient `ERROR_SHARING_VIOLATION` (Win32 error `32`) and `ERROR_ACCESS_DENIED` (Win32 error `5`) with bounded exponential backoff (`25ms, 50ms, 100ms, 200ms, 400ms`; max 5 attempts) before surfacing a typed I/O error.
  5. Keep relative paths short (`< 80` chars) and support `\\?\` extended-length prefixes to avoid 260-char `MAX_PATH` failures.

#### 2.6 Web (Honest Limitation & Explicit Fallback)
- **Capability Statement:** Continuous Syncthing folder synchronization is **not supported on Web**.
- **Technical Rationale:** Browsers cannot run a Syncthing daemon, cannot retain persistent arbitrary host-directory permissions across sessions reliably, and the File System Access API (`showDirectoryPicker()`) is non-standard (absent in Firefox and Safari) and lacks atomic `fsync`/rename primitives.
- **Offline Storage on Web:** Erwin on Web remains 100% offline-first using browser-private storage (IndexedDB / OPFS via `#19`).
- **Explicit User Fallback:** The Sync Settings UI on Web clearly states that continuous Syncthing folder sync requires the native desktop or mobile app, and offers **Manual Sync Bundle Export / Import** (`.erwin-bundle.json` containing the exact same canonical snapshot + op schema) alongside CSV/JSON emergency export via standard browser file download and `<input type="file">`.

---

## 3. Syncthing-Safe On-Disk Layout

### 3.1 Private Local Storage (Never Synced)

Stored in platform app-private storage (`getApplicationSupportDirectory()`):

```
<app-private-storage>/
  erwin_cache.db               # Materialized SQLite read/query cache (WAL mode safe here)
  erwin_cache.db-wal
  erwin_cache.db-shm
  device_identity.json         # { "deviceId": "<uuidv4>", "createdAt": "<iso8601>" }
  sync_state.json              # Folder URI/bookmark, peer watermarks, local HLC state
```

- `device_identity.json` is generated once per app installation using a cryptographically random UUIDv4 and **never** copied into the sync directory as a shared identity file.
- `erwin_cache.db` can be deleted at any time and reconstructed identically from the synced directory (plus any unpushed local ops).

### 3.2 User-Selected Sync Directory Layout

```
<user-selected-sync-dir>/
  manifest.json                                    # Shared directory metadata & version floor
  .stignore.example                                # Optional reference template (never overwrites .stignore)
  .erwin-tmp/                                      # Same-FS staging area (ignored by scanner)
    <ulid>.<device-id>.tmp
  .erwin-quarantine/                               # Preserved corrupt lines/files (never auto-deleted)
    <utc-compact>-<source-file>-line<N>.quarantine.json
  ops/
    <device-id-A>/
      01JFQ8K2M7A9X4V3N2P6R8T0WZ.jsonl             # Immutable append-only operation segment
      01JFQ9A1B3C5D7E9F1G3H5J7K9.jsonl
    <device-id-B>/
      01JFQ8M9P1Q3R5S7T9V1W3X5Y7.jsonl
  snapshots/
    <device-id-A>/
      01JFQ9Z0A2B4C6D8E0F2G4H6J8.json              # Immutable periodic canonical snapshot
```

### 3.3 Why Per-Device Immutable Subdirectories Prevent Write-Write Races

- **Single-Writer Ownership:** Device A is the **sole writer** to `ops/<device-id-A>/` and `snapshots/<device-id-A>/`. Device B only reads Device A's directories and writes exclusively to `ops/<device-id-B>/` and `snapshots/<device-id-B>/`.
- **Immutable Segment Files:** Once a `.jsonl` or `.json` file is atomically renamed out of `.erwin-tmp/` into `ops/<device-id>/` or `snapshots/<device-id>/`, it is **never modified again**. New local mutations produce a new `<ulid>.jsonl` segment.
- **Zero Syncthing Block Collisions:** Because no two devices ever write to the same `ops/` or `snapshots/` path, Syncthing only ever transfers complete, immutable files—eliminating binary corruption and normal-case `.sync-conflict` files.

### 3.4 Stable Identifiers & Logical Clocks

- **Entity IDs:** **ULID** (26-character Crockford Base32: 48-bit millisecond timestamp + 80-bit CSPRNG entropy, e.g., `01JFQ8K2M7A9X4V3N2P6R8T0WZ`). Auto-incrementing SQLite integers are strictly forbidden as synced primary keys.
- **Operation IDs (`opId`):** Unique **ULID** per operation record. Ingestion tracks applied `opId`s in `erwin_cache.db` so re-reading any file or conflict copy is strictly idempotent.
- **Hybrid Logical Clock (`hlc`):** Fixed-width lexicographically sortable string `<wallMs16ZeroPadded>-<counter4Hex>-<deviceId>` (e.g., `0001765540000000-0001-3f8a9c12-...`). On local write, `hlc.wallMs = max(localNowMs, lastHlc.wallMs)`; if equal, increment `counter`. On remote receive, advance local HLC past `remote.hlc` (clamping future drift beyond a configurable bound, e.g., 24 hours, with a clock-skew warning).

### 3.5 Canonical File Formats

#### `manifest.json`
```json
{
  "formatVersion": 1,
  "schemaVersion": 1,
  "minReaderVersion": 1,
  "vaultId": "01JFQ80000A1B2C3D4E5F6G7H8",
  "createdAt": "2026-12-12T10:00:00.000Z",
  "updatedByDeviceId": "3f8a9c12-4b7d-4e21-9c11-8a2b3c4d5e6f",
  "updatedAt": "2026-12-12T10:00:00.000Z"
}
```

#### `ops/<device-id>/<ulid>.jsonl` (One UTF-8 JSON object per `\n`-terminated line)
```json
{"formatVersion":1,"schemaVersion":1,"minReaderVersion":1,"opId":"01JFQ8K2M7A9X4V3N2P6R8T0WZ","deviceId":"3f8a9c12-4b7d-4e21-9c11-8a2b3c4d5e6f","hlc":"0001765540000000-0001-3f8a9c12-4b7d-4e21-9c11-8a2b3c4d5e6f","entityType":"transaction","entityId":"01JFQ8J9K1L3M5N7P9Q1R3S5T7","opType":"update","baseHlc":"0001765530000000-0000-9a1b2c3d-1111-4222-8333-444455556666","fields":{"amountMinorUnits":-4250,"currency":"EUR","categoryId":"01JFQ0CAT00000000000000001"}}
```

- Monetary amounts MUST be serialized as exact integer minor units (`amountMinorUnits`, e.g., cents) paired with ISO 4217 `currency`, never IEEE-754 floating-point numbers.
- `fields` contains **only the mutated fields** (patch semantics), preserving untouched and unknown fields.

#### `snapshots/<device-id>/<ulid>.json`
```json
{
  "formatVersion": 1,
  "schemaVersion": 1,
  "minReaderVersion": 1,
  "snapshotId": "01JFQ9Z0A2B4C6D8E0F2G4H6J8",
  "deviceId": "3f8a9c12-4b7d-4e21-9c11-8a2b3c4d5e6f",
  "createdAt": "2026-12-12T12:00:00.000Z",
  "coveredWatermarks": {
    "3f8a9c12-4b7d-4e21-9c11-8a2b3c4d5e6f": "01JFQ9A1B3C5D7E9F1G3H5J7K9",
    "9a1b2c3d-1111-4222-8333-444455556666": "01JFQ8M9P1Q3R5S7T9V1W3X5Y7"
  },
  "entities": {
    "accounts": [],
    "categories": [],
    "transactions": [],
    "budgets": []
  },
  "tombstones": []
}
```

- Snapshots accelerate cold-start cache rebuilds and onboarding of a new device. A snapshot never triggers deletion of another device's `ops/` files; old local op segments may only be compacted/pruned after explicit user confirmation or a conservative retention window once covered by a verified snapshot.

---

## 4. Schema Versioning & Forward/Backward Migrations

Every `manifest.json`, operation record, and snapshot carries three explicit integer version markers:

- `formatVersion`: Sync container/envelope format version (starts at `1`).
- `schemaVersion`: Domain schema version that produced the record (starts at `1`).
- `minReaderVersion`: Lowest Erwin `schemaVersion` that can safely read and preserve the semantics of this record or directory.

### Compatibility Matrix (Device A Newer vs. Device B Older)

Assume Device B supports up to `localMaxSchemaVersion = 2`, and Device A writes records with `schemaVersion = 3`:

| Scenario | Condition | Required Behavior on Device B |
|---|---|---|
| **1. Additive / Backward-Compatible** (e.g., new optional field `merchantLogoUrl`) | `record.minReaderVersion <= 2` and `record.schemaVersion > 2` | **Ingest safely.** Store unrecognized JSON keys in a per-entity `_unknownFields` JSON column in `erwin_cache.db`. Because outbound ops emit only changed known fields, Device B never strips or nulls Device A's newer fields. Show a non-blocking info notice recommending an app update. |
| **2. Breaking Schema Upgrade** (e.g., new split-ledger invariants or currency conversion model) | `record.minReaderVersion > 2` or `manifest.minReaderVersion > 2` | **Refuse destructive downgrade.** Immediately pause sync ingestion and outbound sync writes. Enter **Read-Only Upgrade-Required Sync Mode**: keep existing local cache readable, allow emergency CSV/JSON export, and display a blocking Sync Status banner ("Sync folder requires Erwin schema v3+; this device supports up to v2. Update Erwin to resume syncing."). |
| **3. Local Upgrade on Device B** (`v1 -> v2 -> v3`) | `localDbSchemaVersion < appSchemaVersion` | Run deterministic transactional forward migrations (`v1 -> v2 -> v3`) on `erwin_cache.db` (rolling back cleanly and surfacing a typed `StorageMigrationException` on failure). Historical `ops/` files remain immutable at their original `schemaVersion` and are transformed in-memory during replay via pure deterministic `upcast(record, fromVersion, toVersion)` functions. Update `manifest.json` monotonically (`schemaVersion = max(existing, appSchemaVersion)`). |

### Non-Negotiable Migration Rules

1. **No In-Place Rewriting of Historical `ops/`:** Historical segments are immutable; older schema records are always upcasted deterministically at read/replay time.
2. **No Silent Field Stripping:** Unknown JSON properties on backward-compatible records must round-trip intact through local cache and snapshots.
3. **No Silent Downgrade:** An older app must never overwrite `manifest.json` with a lower `schemaVersion` or `minReaderVersion`.

---

## 5. Atomic Write Protocol & Syncthing File Handling

### 5.1 Atomic Write Sequence

Every outbound write to the sync directory MUST follow this exact sequence:

1. **Serialize & Validate in Memory:** Encode complete UTF-8 JSON/JSONL payload in memory (every JSONL line terminated with `\n`; verify valid JSON before touching disk).
2. **Choose Immutable Name:** Generate a fresh ULID target name (`ops/<device-id>/<ulid>.jsonl` or `snapshots/<device-id>/<ulid>.json`).
3. **Write Staging File Inside Same Filesystem:** Create `<sync-dir>/.erwin-tmp/<ulid>.<device-id>.tmp`. Placing `.erwin-tmp/` inside `<sync-dir>` ensures same-mount rename (avoiding cross-device `EXDEV` copies).
4. **Flush & `fsync`:** Flush user-space buffers and invoke OS durability sync (`fsync(fd)` on POSIX; `FlushFileBuffers` on Windows). Close the file descriptor.
5. **Atomic Rename into Final Path:**
   - **Linux / macOS:** `rename(2)` from `.erwin-tmp/...` to `ops/<device-id>/<ulid>.jsonl`, followed by `fsync(parent_dir_fd)`.
   - **Windows:** `MoveFileExW(src, dst, MOVEFILE_WRITE_THROUGH)` with bounded exponential backoff retry (`25ms, 50ms, 100ms, 200ms, 400ms`) on `ERROR_SHARING_VIOLATION` / `ERROR_ACCESS_DENIED`.
   - **Android SAF:** Because `DocumentsContract` cannot atomically move across parent directories on all providers, create `<ulid>.erwin-partial` directly inside `ops/<device-id>/`, write and flush/close its `OutputStream`, then rename via `DocumentsContract.renameDocument` to `<ulid>.jsonl`.
6. **Commit Local Watermark:** Only after step 5 succeeds, mark the batch as flushed in private `sync_state.json`.

### 5.2 Orphan Temp Cleanup

On startup, Erwin removes files inside `.erwin-tmp/` (and `*.erwin-partial` on Android SAF) **strictly belonging to its own `deviceId`** whose mtime is older than 5 minutes. Erwin MUST NEVER delete temp files belonging to other devices.

### 5.3 Files the Scanner MUST Ignore

When scanning the sync directory, Erwin MUST skip:

- Syncthing temporary files (POSIX/Android/macOS): `.syncthing.*.tmp` (regex: `^\.syncthing\..+\.tmp$`)
- Syncthing temporary files (Windows): `~syncthing~*.tmp` (regex: `^~syncthing~.+\.tmp$`)
- Syncthing internal metadata: `.stfolder`, `.stignore`, `.stignore.example`, `.stversions/`
- Erwin internal staging/quarantine directories: `.erwin-tmp/`, `.erwin-quarantine/`, and any `*.erwin-partial` or `*.tmp` file
- OS desktop noise: `.DS_Store`, `._*`, `Thumbs.db`, `desktop.ini`

Optional `.stignore.example` (provided as documentation for power users, never overwriting a user's `.stignore`):

```gitignore
.erwin-tmp
*.erwin-partial
```

### 5.4 Explicit `*.sync-conflict-*` Detection & Handling

Syncthing names conflict copies using the pattern:

```regex
^(?<base>.+)\.sync-conflict-(?<date>\d{8})-(?<time>\d{6})-(?<shortDevice>[A-Z0-9]+)(?<ext>\.[^.]+)$
```

**Rule: Erwin MUST NEVER silently delete or silently ignore `*.sync-conflict-*` files.**

1. **`manifest.sync-conflict-*.json`:**
   - Parse both `manifest.json` and every conflict copy.
   - If `vaultId` matches and `formatVersion` is supported, reconcile monotonically (`schemaVersion = max(...)`, `minReaderVersion = max(...)`).
   - If `vaultId` differs (user accidentally pointed two unrelated vaults at the same folder), halt sync immediately and surface a blocking Vault Mismatch recovery screen.
2. **`ops/<device-id>/*.sync-conflict-*.jsonl` and `snapshots/<device-id>/*.sync-conflict-*.json`:**
   - Under normal operation these should never occur (each device writes only to its own `<device-id>` directory). They indicate a cloned VM/device backup sharing the same `device_identity.json`.
   - Ingest all valid records from the conflict file through the standard idempotent `opId` deduplication and conflict-detection pipeline so **zero financial records are lost**.
   - Alert the user that a duplicate `deviceId` was detected, automatically rotate the local `deviceId` in `device_identity.json`, and preserve the conflict file until the user acknowledges or archives it.

---

## 6. Conflict Detection & Deterministic vs. User-Visible Resolution

### Explicit Honesty Guarantee

**Concurrent offline edits on multiple devices are NOT magically conflict-free.** Silent Last-Write-Wins (LWW) on financial amounts, categories, or splits would silently corrupt a user's ledger. Erwin splits concurrent edits into two strict classes: **Class A (Deterministic Auto-Merge)** and **Class B (User-Visible Conflict Queue)**.

### Causal Concurrency Detection

Every `update` or `delete` op carries `baseHlc` (the entity's latest observed `hlc` on the editing device prior to the edit) and `hlc` (the new operation's Hybrid Logical Clock). Two operations $A$ and $B$ on the same `entityId` are **concurrent** iff neither causally observed the other:

$$\text{concurrent}(A, B) \iff (A.\text{baseHlc} < B.\text{hlc}) \land (B.\text{baseHlc} < A.\text{hlc}) \land (A.\text{opId} \neq B.\text{opId})$$

### Class A — Deterministic Auto-Merge (Silent, Convergent)

All devices converge to the exact same state regardless of file arrival order (commutative, associative, idempotent):

1. **Distinct Entities:** Device A creates Transaction X (`ULID_X`), Device B creates Transaction Y (`ULID_Y`) -> both kept.
2. **Disjoint Field Edits on Same Entity:** Device A edits `notes` while Device B edits `cleared` status -> field-level patch merge combines both fields cleanly.
3. **Convergent Identical Edits:** Both devices concurrently set `categoryId` to the exact same value -> merged with zero conflict.
4. **Low-Risk Metadata LWW:** Concurrent edits to non-financial metadata (`notes`, `tags` set union, `displayOrder`, `updatedAt`) resolve deterministically via total order on `(hlc.wallMs, hlc.counter, deviceId)` (higher tuple wins; identical on every device).
5. **Tombstone Deletes (No Zombie Resurrection):** Deleting an entity emits an `opType: "delete"` tombstone (`deletedAt`, `deletedByOpId`). Late-arriving older ops (`op.hlc < delete.hlc` and causally preceding) never resurrect a tombstoned entity.

### Class B — User-Visible Conflict Queue (Mandatory Review)

A Class B conflict is recorded whenever two **concurrent** operations modify any **sensitive financial field** on the same entity with different values, or when a **concurrent `delete` collides with an `update`**:

- **Sensitive Financial Fields:**
  - Transaction: `amountMinorUnits`, `currency`, `accountId`, `transferAccountId`, `categoryId`, `splits`, `transactionDate`
  - Account: `openingBalanceMinorUnits`, `currency`, `accountType`
  - Budget: `limitMinorUnits`, `period`, `categoryId`
- **Delete vs. Concurrent Update:** Device A deletes Transaction X while Device B concurrently edits Transaction X's amount or category.

#### Runtime & UI Behavior for Class B Conflicts

1. **Persist Both Versions:** Both competing operations (`localOp`, `remoteOp`, field diffs, device labels, wall timestamps) are stored in a local `sync_conflicts` table in `erwin_cache.db`.
2. **Non-Blocking Provisional Display:** The ledger remains usable by provisionally displaying the deterministic HLC tie-breaker winner **marked with a visible conflict indicator**, alongside a persistent Conflict Banner ("N sync conflicts require review").
3. **User Resolution Actions:**
   - **Keep Mine** (retain Device A's value)
   - **Keep Theirs** (accept Device B's value)
   - **Keep Both** (for transactions: keep one and duplicate the competing version as a new ULID transaction)
   - **Edit & Merge** (enter a custom reconciled value)
4. **Deterministic Resolution Propagation:** Resolving a conflict emits a new immutable operation (`opType: "resolve_conflict"`, `resolvedConflictOpIds: [opA.opId, opB.opId]`, `fields: { ...chosenFields }`) into the local device's `ops/<device-id>/` log. When peer devices ingest that resolution op, they automatically clear the same conflict and converge on the user's decision.

---

## 7. Visible Failure Recovery Flows

Erwin MUST surface every storage or sync failure as a typed error with a visible UI state and concrete recovery actions—never crashing silently or wiping local data.

| Failure Mode | Detection Signal | Local Data Behavior | Visible UI State & Recovery Actions |
|---|---|---|---|
| **1. OS Permission Revoked** (SAF URI revoked, macOS/iOS bookmark invalid, Flatpak portal reset) | `SecurityException`, `EACCES`, `EPERM`, or failed bookmark resolution | Pause sync; **keep local SQLite cache readable & writable**; queue new local ops in local pending buffer | Persistent status banner: *"Permission to sync folder was revoked."* Actions: **Re-authorize Folder** (re-opens OS picker), **Disconnect Sync (Keep Local Data)**, **Export Backup**. |
| **2. Sync Folder Missing / Unmounted** (SD card ejected, external drive disconnected, folder renamed/deleted) | Directory stat/exists check returns `ENOENT` or `DocumentFile.exists() == false` | Pause sync; **NEVER auto-recreate an empty folder and interpret it as deleting all records** | Status banner: *"Sync folder unavailable at `<display-path>`."* Actions: **Retry Connection**, **Locate Moved Folder**, **Disconnect Sync (Keep Local Data)**. |
| **3. Corrupt JSONL Line or Malformed File** (truncated write from another tool, disk bit-rot, manual user edit) | UTF-8 decode error, JSON syntax error, missing required envelope keys, or invalid field types | Ingest all valid lines in the file; **never abort the entire vault or silently drop bad lines**. Copy raw corrupt line + diagnostic metadata (`sourceFile`, `lineNumber`, `error`, `rawBase64`, `detectedAt`) to `.erwin-quarantine/<utc>-<file>-line<N>.quarantine.json` (or private local quarantine if sync dir is read-only) | Non-blocking warning badge: *"N corrupted sync records quarantined."* Actions: **Inspect Quarantined Records**, **Export Quarantine Log**, **Dismiss After Review**. |
| **4. Manual Rebuild of Local SQLite Cache** (corrupt local `erwin_cache.db`, suspected index drift, user-triggered re-index) | `SQLITE_CORRUPT`, failed `PRAGMA quick_check`, or user taps **"Rebuild Local Cache"** | 1. Verify sync folder readability.<br>2. Build fresh `erwin_cache.rebuild.db` from latest valid snapshots + full deterministic HLC replay of `ops/*/*.jsonl`.<br>3. Run `PRAGMA integrity_check`.<br>4. Rename existing DB to `erwin_cache.db.bak` and atomically swap `erwin_cache.rebuild.db` -> `erwin_cache.db`.<br>5. On any failure, abort rebuild and keep original DB untouched. | Progress sheet during rebuild; on completion displays verified record count & conflict count; on failure displays typed error and preserves existing cache. |
| **5. Emergency CSV / JSON Export** (always available, including in Read-Only Upgrade-Required or Permission-Revoked mode) | User triggers **"Export Emergency Backup"** from Settings or any Error Recovery panel | Reads from local `erwin_cache.db` (and optionally bundles raw readable sync files). Zero network or sync-folder write permission required. | Exports (a) lossless canonical JSON backup (`erwin-backup-<date>.json`) and (b) RFC 4180 CSV ledger (`erwin-transactions-<date>.csv`) via OS save/share sheet. |

---

## 8. Testable Invariants for Downstream Implementation (`#19`, `#21`)

Downstream builders implementing `#19` (Core Local Storage) and `#21` (Optional Sync Directory) MUST verify the following invariants with automated unit and integration tests:

| ID | Target | Invariant | Verification Test Strategy |
|---|---|---|---|
| **INV-01** | `#21` | **No Live SQLite Files in Sync Dir:** Enabling folder sync and performing CRUD operations never creates `*.db`, `*.db-wal`, `*.db-shm`, or `*.db-journal` inside the user-selected sync directory. | Integration test recursively lists all files in mock sync directory after writes/compaction and asserts zero SQLite filenames exist. |
| **INV-02** | `#19`, `#21` | **Atomic Write / Zero Partial Files:** An injected crash or I/O failure mid-write leaves zero half-written files in `ops/<device-id>/` or `snapshots/<device-id>/`; any partial artifact remains confined to `.erwin-tmp/` and is ignored by readers. | Inject a failing filesystem wrapper mid-stream; assert `ops/` contains no corrupt file and a second reader instance parses the directory cleanly. |
| **INV-03** | `#21` | **Syncthing Temp File Isolation:** Files matching `.syncthing.*.tmp`, `~syncthing~*.tmp`, `.erwin-tmp/*`, `.DS_Store`, and `._*` are always ignored during directory scans without triggering quarantine or errors. | Seed mock sync directory with all ignored filename patterns containing garbage bytes; assert scanner produces zero errors and zero quarantined entries. |
| **INV-04** | `#21` | **Order-Independent Deterministic Replay (Commutativity & Idempotency):** Replaying the same set of multi-device `ops/` segments in forward, reverse, random, and duplicated orders produces byte-identical entity state and identical conflict records. | Generate 50 multi-device ops across 3 simulated devices; replay in 5 shuffled permutations plus duplicate re-ingestion; assert deep equality of final state and conflict list. |
| **INV-05** | `#21` | **Class A Auto-Merge vs. Class B Conflict Escalation:** Disjoint field edits on the same transaction auto-merge cleanly; concurrent edits to `amountMinorUnits`, `categoryId`, `splits`, or `delete`-vs-`update` produce a visible Class B conflict record containing both competing versions. | Two-device offline simulation modifying (a) `notes` vs `cleared` (assert 0 conflicts, both preserved) and (b) `amountMinorUnits` concurrently (assert 1 Class B conflict with both values intact). |
| **INV-06** | `#21` | **Conflict Resolution Convergence:** Resolving a Class B conflict on Device A emits a `resolve_conflict` op that causes Device B to clear the conflict and converge to Device A's chosen value upon sync. | Resolve conflict on Device A, copy Device A's new op segment to Device B, run sync on Device B, assert 0 open conflicts and matching final amount. |
| **INV-07** | `#21` | **`*.sync-conflict-*` Preservation & Ingestion:** Syncthing conflict copies (`*.sync-conflict-YYYYMMDD-HHMMSS-DEV.jsonl`) are never silently deleted; valid ops inside them are ingested idempotently and surfaced for duplicate-device remediation. | Place a valid `*.sync-conflict-*.jsonl` file containing an unseen transaction in `ops/<device-id>/`; run sync; assert transaction is recovered, conflict file is not silently deleted, and duplicate-device warning is surfaced. |
| **INV-08** | `#19`, `#21` | **Forward-Compatibility Unknown Field Preservation:** A reader on `schemaVersion: 1` ingesting a backward-compatible `schemaVersion: 2` (`minReaderVersion: 1`) record containing unknown fields preserves those fields untouched when editing a known field. | Ingest record with extra `"futureTag": "v2-only"`; edit `notes` on v1 client; assert serialized snapshot/state retains `"futureTag": "v2-only"`. |
| **INV-09** | `#19`, `#21` | **Breaking Schema Refusal (No Downgrade):** A reader encountering `minReaderVersion > localMaxSchemaVersion` refuses to overwrite `manifest.json` or mutate the sync dir, pauses sync, and surfaces a typed `UnsupportedSchemaVersionException`. | Seed `manifest.json` with `minReaderVersion: 99`; attempt sync; assert typed error, read-only safe mode, zero writes to sync directory, and intact local cache. |
| **INV-10** | `#21` | **Corrupt Line Quarantine Without Collateral Loss:** A `.jsonl` segment containing 2 valid lines and 1 truncated/corrupt line ingests the 2 valid operations and moves only the corrupt line with metadata into `.erwin-quarantine/`. | Write mixed valid/corrupt `.jsonl` segment; run sync; assert 2 entities persisted, 1 quarantine artifact created with line number & raw payload, and visible warning emitted. |
| **INV-11** | `#21` | **Missing Folder & Revoked Permission Safety:** Removing the sync directory or returning `PermissionDenied` pauses sync, preserves 100% of local SQLite data, never auto-recreates an empty sync directory as a wipe, and surfaces typed recovery errors. | Simulate `ENOENT` and `EACCES` on mock directory provider; assert local transaction count unchanged, sync paused, and typed `SyncFolderMissingException` / `SyncPermissionRevokedException` emitted. |
| **INV-12** | `#19`, `#21` | **Deterministic Local Cache Rebuild:** Deleting `erwin_cache.db` and running cache rebuild from the synced directory reproduces the exact pre-deletion accounts, transactions, balances, and open conflicts, and rolls back cleanly if rebuild fails. | Snapshot state before deletion, delete `erwin_cache.db`, invoke rebuild, assert exact state equivalence; repeat with injected rebuild failure and assert prior backup DB remains intact. |
| **INV-13** | `#19` | **Transactional Local Schema Migration & Rollback:** Upgrading local storage `v1 -> v2 -> v3` succeeds deterministically; injecting a failure in migration `v2 -> v3` rolls back cleanly to `v2` and surfaces a typed `StorageMigrationException`. | Run migration harness with passing multi-step upgrade and with injected mid-migration exception; assert version integrity and zero partial schema state. |
| **INV-14** | `#21` | **Default Mode & Web Fallback Isolation:** With no custom folder selected, Erwin operates 100% locally with zero directory-permission prompts; on Web, continuous folder sync is cleanly disabled with manual export/import available and no unsupported API crashes. | Unit/widget tests verifying default-off sync state and Web capability guard showing honest fallback UI. |
