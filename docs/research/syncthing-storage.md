# Cross-Platform User-Selected Data Directory & Syncthing-Safe Storage Architecture

- **Issue:** `#10`
- **Status:** Proposed Research Specification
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
2. **Non-Atomic Multi-Page B-Tree Writes:** A single SQLite transaction updates multiple non-contiguous 4 KB/16 KB pages (table B-tree leaves, index B-trees, freelist trunk pages, header change counter). If Syncthing's watcher scans and transfers a live database mid-write (capturing inconsistent multi-page or multi-file states across concurrent device activity), the resulting file contains torn pages and broken B-tree interior pointers.
3. **Host-Local `-shm` Index Corruption:** The `-shm` file is a memory-mapped WAL index bound to the local OS page cache and process locks. Replicating `-shm` across hosts corrupts WAL frame offsets and causes crashes or unreadable databases.
4. **Opaque Binary Conflicts:** If two offline devices both record transactions, Syncthing resolves the collision by creating `erwin.sync-conflict-<YYYYMMDD>-<HHMMSS>-<DEVICE>.db`. Because SQLite files are binary B-trees, Syncthing cannot merge rows. Picking the "newer" file silently destroys all offline financial entries from the other device.

### Architectural Separation

```
┌───────────────────────────────────────────────────────┐
│  Private App Storage (NEVER synced)                   │
│  ├── local_journal/<ulid>.jsonl  <-- Durable local    │
│  │                                   source of truth  │
│  │                                   & sync outbox    │
│  ├── accepted_remote_log/<dev>/  <-- Durable mirror   │
│  │   └── <ulid>.jsonl                of accepted ops  │
│  ├── private_quarantine/         <-- Durable anomaly  │
│  │                                   variants/blocks  │
│  ├── active_cache.json           <-- Atomic pointer   │
│  ├── erwin_cache.gen-<N>.db      <-- Rebuildable      │
│  │   (+ -wal, -shm)                  SQLite cache     │
│  ├── device_identity.json        <-- Local UUIDv4     │
│  └── sync_state.json             <-- Pinned vaultId,  │
│                                      bookmarks, HLC   │
└──────────────────────────▲────────────────────────────┘
                           │ Deterministic causal replay & integrity-verified publish
┌──────────────────────────▼────────────────────────────┐
│  User-Selected Sync Directory (Optional, Vault-Pinned)│
│  ├── manifest.json               <-- Immutable init   │
│  ├── versions/                   <-- Immutable floor  │
│  │   └── f<F>-s<S>-m<M>-<dev>.json   markers          │
│  ├── .erwin-tmp/                 <-- Same-FS staging  │
│  ├── .erwin-quarantine/          <-- Corrupt records  │
│  ├── ops/<device-id>/<ulid>.jsonl<-- Authoritative    │
│  │                                   immutable log    │
│  └── snapshots/<device-id>/<ulid>.json (Accelerator)  │
└───────────────────────────────────────────────────────┘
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
- **Desktop Portals:** In Flatpak/Snap environments, directory selection uses `xdg-desktop-portal` (`org.freedesktop.portal.FileChooser`). Portal mounts under `/run/user/$UID/doc/<id>/` may exhibit different device IDs than `/tmp`; staging in `<sync-dir>/.erwin-tmp/` guarantees same-filesystem atomic publication and avoids `EXDEV`.
- **Durability:** Call `fsync(fd)` on the staged file **before** closing the handle, publish via atomic no-replace (`link(src, dst)` + `unlink(src)` or `renameat2(..., RENAME_NOREPLACE)`), then `fsync(dir_fd)` on **both** the destination directory and `.erwin-tmp/` (matching §5.1).

#### 2.5 Windows
- **Local vs. Sync Paths:** Private SQLite cache lives in `%LOCALAPPDATA%\Erwin\`. Sync directory is chosen via `IFileOpenDialog` (`FOS_PICKFOLDERS`).
- **Open-Handle Locking Semantics:** Unlike POSIX, Windows denies renaming over or deleting a file while another process (Windows Defender real-time protection, Search Indexer, or Syncthing's scanner) holds an open handle without `FILE_SHARE_DELETE`.
- **Required Mitigations:**
  1. Never overwrite existing `ops/` or `snapshots/` files (unique ULID filenames).
  2. Call `FlushFileBuffers` before closing the staged handle in `.erwin-tmp/`.
  3. Move staged files with `MoveFileExW(src, dst, MOVEFILE_WRITE_THROUGH)` (omitting `MOVEFILE_REPLACE_EXISTING` for immutable sync files so collisions fail loudly rather than clobbering).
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
  local_journal/               # Private durable append-only local outbox (crash-safe commit)
    <ulid>.jsonl               # Committed BEFORE acknowledging any local user edit to UI
  accepted_remote_log/         # Private durable mirror of accepted verified remote ops (never re-published)
    <remote-device-id>/
      <ulid>.jsonl             # Persisted BEFORE projecting remote ops into SQLite cache
  private_quarantine/          # Private durable copies of divergent-opId variants & block/resolution state
  active_cache.json            # Atomic pointer to active cache generation ("erwin_cache.gen-N.db")
  erwin_cache.gen-<N>.db       # Materialized SQLite read/query cache (WAL mode safe here)
  erwin_cache.gen-<N>.db-wal
  erwin_cache.gen-<N>.db-shm
  device_identity.json         # { "deviceId": "<uuidv4>", "createdAt": "<iso8601>" }
  sync_state.json              # Pinned vaultId (null before enrollment), folder URI/bookmark,
                               # published outbox IDs, acknowledged conflicts, migration provenance, HLC
```

- **Crash-Safe Private Log Commits (`local_journal/`, `accepted_remote_log/`, `private_quarantine/`):** Before acknowledging any local write to the UI or projecting any accepted remote segment / divergent-`opId` block into `erwin_cache.gen-<N>.db`, Erwin MUST durably commit the newly created private file: write to a private temp file in the same private directory, call `fsync(fd)` (POSIX) or `FlushFileBuffers` (Windows) before closing, atomically rename into place, **and `fsync()` the containing private directory** on POSIX (or platform-equivalent durable commit on Windows/mobile) so directory entries survive sudden power loss.
- **Private Durable Local Outbox (`local_journal/`) & Initial Vault Enrollment:** Every local user edit MUST be durably committed to `local_journal/` **before** Erwin acknowledges success to the user, and then projected into the active SQLite cache. Before folder sync is ever enabled, local edits are committed with `vaultId: null` (local-only mode) using normal ULID `entityId`s, `opId`s, and `baseOpIds`. When the user enables sync for the first time — either creating a new vault (`newVaultId`) or joining an existing vault (`existingVaultId` verified from `manifest.json`) — Erwin performs an explicit, one-time, idempotent **Initial Vault Enrollment** that pins `vaultId` in `sync_state.json` and adopts pre-enrollment `vaultId: null` ops from `local_journal/` into that `vaultId` when publishing outbound `ops/<localDeviceId>/` segments, **preserving their exact `entityId`s, `opId`s, `hlc`s, and `baseOpIds` parent links**. This one-time enrollment applies **strictly** to unpaired `vaultId: null` local-only history and is distinct from vault rebinding: once `pinnedVaultId` is non-null, Erwin MUST **never** relabel or adopt vault-pinned ops or `accepted_remote_log/` history into a different `vaultId` (`INV-11`).
- **Private Accepted Remote History (`accepted_remote_log/`) & Private Quarantine (`private_quarantine/`):** Whenever Erwin verifies and accepts a remote segment from `<sync-dir>/ops/<remote-device-id>/`, it MUST durably persist that verified segment into private `accepted_remote_log/<remote-device-id>/` **before** projecting its ops into `erwin_cache.gen-<N>.db`. Likewise, whenever a divergent `opId` collision is detected (§5.4), Erwin MUST durably persist **both** divergent variants into `private_quarantine/` and record the durable block/resolution state in private storage **before** invalidating or updating projections. Keeping `accepted_remote_log/` strictly separate from the outbound `local_journal/` queue ensures remote ops are **never** re-published under `<localDeviceId>`, while guaranteeing that offline cache rebuilds and lossless JSON emergency exports remain 100% reproducible — and never resurrect a blocked divergent `opId` or its dependents — even if sync-folder permission is later revoked.
- `device_identity.json` is generated once per app installation using a cryptographically random UUIDv4 and **never** copied into the sync directory as a shared identity file.
- `erwin_cache.gen-<N>.db` is strictly disposable: it can be deleted at any time and reconstructed identically from `local_journal/` + `accepted_remote_log/` + `private_quarantine/` plus any newly discovered segments in the synced directory (when enabled and accessible).

### 3.2 User-Selected Sync Directory Layout

```
<user-selected-sync-dir>/
  manifest.json                                    # Immutable vault init metadata (vaultId, createdAt)
  versions/                                        # Immutable append-only version floor markers
    f1-s1-m1-<device-id>.json
    f1-s2-m1-<device-id>.json
  .stignore.example                                # Optional reference template (never overwrites .stignore)
  .erwin-tmp/                                      # Same-FS staging area (ignored by scanner)
    <ulid>.<device-id>.tmp
  .erwin-quarantine/                               # Preserved corrupt/anomalous records (never auto-deleted)
    <utc-compact>-<source-file>-line<N>.quarantine.json
  ops/
    <device-id-A>/
      01JFQ8K2M7A9X4V3N2P6R8T0WZ.jsonl             # Immutable append-only operation segment (authoritative)
      01JFQ9A1B3C5D7E9F1G3H5J7K9.jsonl
    <device-id-B>/
      01JFQ8M9P1Q3R5S7T9V1W3X5Y7.jsonl
  snapshots/
    <device-id-A>/
      01JFQ9Z0A2B4C6D8E0F2G4H6J8.json              # Immutable periodic snapshot (verified accelerator only)
```

### 3.3 Why Per-Device Immutable Subdirectories Prevent Write-Write Races

- **Single-Writer Ownership:** Device A is the **sole writer** to `ops/<device-id-A>/` and `snapshots/<device-id-A>/`, and writes only its own device-suffixed files under `versions/`. Device B only reads Device A's files and writes exclusively to `ops/<device-id-B>/`, `snapshots/<device-id-B>/`, and its own `versions/` markers.
- **Immutable Segment Files:** Once a `.jsonl` or `.json` file is published out of `.erwin-tmp/` into `ops/<device-id>/`, `snapshots/<device-id>/`, or `versions/`, it is **never modified again**. New local mutations produce a new `<ulid>.jsonl` segment.
- **Immutable `manifest.json`:** Written once when a vault is initialized (`vaultId`, initial version floor) and never overwritten on subsequent schema upgrades (which append immutable markers under `versions/` instead).
- **Authoritative Log & No Pruning in v1:** In v1, pruning or deleting historical `ops/` segments is **strictly forbidden**. The immutable append-only `ops/` log (together with private `local_journal/`) is the sole authoritative source of truth. Snapshots are strictly verified read/rebuild accelerators.

### 3.4 Stable Identifiers, Vault Pinning & Logical Clocks

- **Vault ID (`vaultId`):** Globally unique **ULID** generated once at vault initialization, pinned in private `sync_state.json`, recorded in `manifest.json`, and embedded in every op record, snapshot, and version marker. Erwin verifies `observedVaultId == pinnedVaultId` on every launch, folder rebind, and file ingestion so pointing Erwin at a different valid vault folder can never silently mix financial records.
- **Entity IDs:** **ULID** (26-character Crockford Base32 using alphabet `0-9A-HJKMNP-TV-Z`, excluding `I`, `L`, `O`, `U`: 48-bit millisecond timestamp + 80-bit CSPRNG entropy, e.g., `01JFQ8K2M7A9X4V3N2P6R8T0WZ`). Auto-incrementing SQLite integers are strictly forbidden as synced primary keys.
- **Operation IDs (`opId`):** Unique **ULID** per operation record. Ingestion tracks applied `opId`s (and their canonical payload hashes) in `erwin_cache.gen-<N>.db` so re-reading any file or conflict copy is strictly idempotent.
- **Hybrid Logical Clock (`hlc`):** Fixed-width lexicographically sortable string `<wallMs16ZeroPadded>-<counter4Hex>-<deviceId>` (e.g., `0001765540000000-0001-3f8a9c12-...`).
  - **Strict Role of `hlc`:** `hlc` is used **exclusively** for deterministic total-order tie-breaking (`(hlc.wallMs, hlc.counter, deviceId, opId)`) in Class A metadata LWW and provisional Class B display. `hlc` is **never** used to infer causal ancestry (see §6).
  - **Local-Only Drift Clamping:** On local write, `hlc.wallMs = max(localNowMs, lastLocalHlc.wallMs)`. When advancing the *local* clock upon observing a remote op, future drift beyond a configurable bound (e.g., 24 hours) is clamped with a clock-skew warning. **Remote ops' immutable `hlc` fields are NEVER mutated during replay**, preserving order-independent determinism (`INV-04`).

### 3.5 Canonical File Formats

#### `manifest.json` (Immutable After Vault Creation — Integrity-Framed)
```json
{
  "formatVersion": 1,
  "schemaVersion": 1,
  "minReaderVersion": 1,
  "vaultId": "01JFQ80000A1B2C3D4E5F6G7H8",
  "createdAt": "2026-12-12T10:00:00.000Z",
  "createdByDeviceId": "3f8a9c12-4b7d-4e21-9c11-8a2b3c4d5e6f",
  "contentSha256": "<sha256-of-canonical-json-excluding-contentSha256>"
}
```

#### `versions/f<formatVersion>-s<schemaVersion>-m<minReaderVersion>-<deviceId>.json` (Immutable Floor Marker — Integrity-Framed)
```json
{
  "formatVersion": 1,
  "schemaVersion": 2,
  "minReaderVersion": 1,
  "vaultId": "01JFQ80000A1B2C3D4E5F6G7H8",
  "deviceId": "3f8a9c12-4b7d-4e21-9c11-8a2b3c4d5e6f",
  "declaredAt": "2026-12-12T11:30:00.000Z",
  "contentSha256": "<sha256-of-canonical-json-excluding-contentSha256>"
}
```

#### `ops/<device-id>/<ulid>.jsonl` (UTF-8 JSONL + Integrity Footer)
Each operation line is a `\n`-terminated UTF-8 JSON object, followed by a mandatory final footer line (`_segmentFooter: true`) carrying the exact `opCount` and SHA-256 hash of all preceding operation lines in the segment (computed verbatim over their UTF-8 bytes including trailing `\n`):

```json
{"formatVersion":1,"schemaVersion":1,"minReaderVersion":1,"vaultId":"01JFQ80000A1B2C3D4E5F6G7H8","opId":"01JFQ8K2M7A9X4V3N2P6R8T0WZ","deviceId":"3f8a9c12-4b7d-4e21-9c11-8a2b3c4d5e6f","hlc":"0001765540000000-0001-3f8a9c12-4b7d-4e21-9c11-8a2b3c4d5e6f","entityType":"transaction","entityId":"01JFQ8J9K1M3N5P7Q9R1S3T5V7","opType":"update","baseOpIds":["01JFQ8H1A2B3C4D5E6F7G8H9J0"],"fields":{"amountMinorUnits":-4250,"currency":"EUR","categoryId":"01JFQ8C1A2B3C4D5E6F7G8H9J0","splits":[]}}
{"_segmentFooter":true,"formatVersion":1,"minReaderVersion":1,"vaultId":"01JFQ80000A1B2C3D4E5F6G7H8","opCount":1,"sha256":"6933947e3fb04fe313c1aaca4b7339e6a4037b2c3582b5ff2523ecb2fee5adeb"}
```

- Monetary amounts MUST be serialized as exact integer minor units (`amountMinorUnits`, e.g., cents) paired with ISO 4217 `currency`, never IEEE-754 floating-point numbers.
- `baseOpIds` lists the exact causal frontier head `opId`s of `entityId` observed by the writing device immediately prior to this op (`[]` for `opType: "create"`).
- `fields` contains **only the mutated fields** (or the full atomic financial field group when any member of that group changes; see §6), preserving untouched and unknown fields.

#### `snapshots/<device-id>/<ulid>.json` (Hash-Verified Accelerator with Mandatory Fallback)
```json
{
  "formatVersion": 1,
  "schemaVersion": 1,
  "minReaderVersion": 1,
  "vaultId": "01JFQ80000A1B2C3D4E5F6G7H8",
  "snapshotId": "01JFQ9Z0A2B4C6D8E0F2G4H6J8",
  "deviceId": "3f8a9c12-4b7d-4e21-9c11-8a2b3c4d5e6f",
  "createdAt": "2026-12-12T12:00:00.000Z",
  "coveredSegments": {
    "3f8a9c12-4b7d-4e21-9c11-8a2b3c4d5e6f": {
      "01JFQ8K2M7A9X4V3N2P6R8T0WZ.jsonl": "6933947e3fb04fe313c1aaca4b7339e6a4037b2c3582b5ff2523ecb2fee5adeb",
      "01JFQ9A1B3C5D7E9F1G3H5J7K9.jsonl": "<verified-footer-sha256>"
    },
    "9a1b2c3d-1111-4222-8333-444455556666": {
      "01JFQ8M9P1Q3R5S7T9V1W3X5Y7.jsonl": "<verified-footer-sha256>"
    }
  },
  "entities": {
    "accounts": [],
    "categories": [],
    "transactions": [
      {
        "entityId": "01JFQ8J9K1M3N5P7Q9R1S3T5V7",
        "frontierOpIds": ["01JFQ8K2M7A9X4V3N2P6R8T0WZ"],
        "fields": {},
        "_unknownFields": {}
      }
    ],
    "budgets": []
  },
  "tombstones": [],
  "conflicts": [],
  "contentSha256": "<sha256-of-canonical-json-excluding-contentSha256>"
}
```

- **Path + Hash `coveredSegments` Verification (Excluding Pending Ops):** Because Syncthing delivers files concurrently and out of lexicographical order, neither snapshots nor `erwin_cache.gen-<N>.db` may use a single scalar ULID watermark per device. Instead, `erwin_cache.gen-<N>.db` maintains an `ingested_segments(deviceId, segmentName, sha256)` table, and snapshots map each covered `(deviceId, segmentName)` to its verified footer `sha256`. **Crucial emission rule:** a snapshot's `coveredSegments` MUST include **only** segments whose operations are 100% causally applied into the snapshot state — any segment containing one or more operations still buffered in `pending_causal_ops` MUST be **excluded** from `coveredSegments` so those segments are always replayed. A snapshot may be used as a read/rebuild accelerator **only** if: (1) its `vaultId`, version headers, and `contentSha256` verify cleanly, **and** (2) every `(deviceId, segmentName, sha256)` entry in `coveredSegments` matches the exact segment file and verified footer SHA-256 present in the authoritative log (`ops/` + `accepted_remote_log/` + `local_journal/`). Any segment not in `coveredSegments` (or with a mismatched hash) is always replayed.
- **Authoritative Replay Baseline & Exact Snapshot Fallback Invariant (Preventing Interior-Ancestor AND Multi-Head Known-Head Forks):** Snapshots store materialized `frontierOpIds`, `_unknownFields`, `tombstones`, and open conflicts, **not** full interior `entity_op_parents` or per-domain provenance for every collapsed op inside `coveredSegments`. Merely checking whether `op.baseOpIds` appear in `frontierOpIds` is **insufficient**: in a multi-head snapshot (e.g., `root -> amountA -> notesA` and `root -> notesB`, so `snapshotFrontierOpIds = [notesA, notesB]`), an uncovered op `amountB(baseOpIds: [notesB])` cites a *known* snapshot frontier head (`notesB`), yet is concurrent with interior op `amountA` whose per-domain provenance was collapsed inside the snapshot! Likewise, `op1 -> opA(notes)` + `opB(amount)` (`snapshotFrontierOpIds = [opA, opB]`) with uncovered `opC(amount, baseOpIds: [opA])` cites known head `opA` while remaining concurrent with `opB`! Because pruning is forbidden in v1 and the full authoritative log is always present on disk, Erwin enforces the following **provably sound rule**:
  - **v1 Default (Always Exact):** Full authoritative replay of `local_journal/` + `accepted_remote_log/` + `ops/` is the **required baseline** in v1 (snapshots serve as portable export/inspection artifacts and optional accelerators only when the strict fallback invariant below holds).
  - **Strict Snapshot Acceleration Invariant (During Rebuild AND on Every Subsequent Scan):** When a verified snapshot is loaded as an accelerator, Erwin MUST record `snapshotAccelerated = true` and each entity's exact `snapshotFrontierOpIds` set. Whenever **any** uncovered op `op` for `entityId` (either during rebuild **or** on any later sync scan) fails **either** condition:
    1. Every `baseOpId` and `resolvedContenderOpId` of `op` is already materialized in `entity_op_parents`, **AND**
    2. **`snapshotFrontierOpIds ⊆ ancestors(op)`** (i.e., `op` causally descends from **every** maximal head in the snapshot's frontier, which by DAG transitivity guarantees `op` is a strict causal descendant of **every** op — head or interior — collapsed inside the snapshot and therefore cannot be concurrent with any collapsed op!),
    Erwin **MUST immediately fall back to full authoritative replay** of the covered `ops/` segments (for `entityId` or full cache rebuild without snapshot acceleration) to materialize the exact `entity_op_parents` DAG, per-domain provenance, active contenders, and `pending_causal_ops` before evaluating concurrency.
  - An op may be buffered in `pending_causal_ops` **only** if its referenced `baseOpId` is genuinely absent from the full authoritative on-disk log. This mathematically guarantees snapshot-accelerated state is **byte-identical** to full replay across all interior forks, multi-head proper-subset forks, and arrival orders (`INV-04`, `INV-12`).

---

## 4. Schema Versioning & Forward/Backward Migrations

Every `manifest.json`, `versions/` floor marker, operation record, and snapshot carries three explicit integer version markers:

- `formatVersion`: Sync container/envelope format version (starts at `1`).
- `schemaVersion`: Domain schema version that produced the record (starts at `1`).
- `minReaderVersion`: Lowest Erwin `schemaVersion` that can safely read and preserve the semantics of this record or directory.

### Authoritative Non-Regressing Version Floor (`versions/`)

Updating a single mutable `manifest.json` with `max(existing, localVersion)` is **not monotonic** across eventually consistent Syncthing peers: a stale v2 device that has not yet received a v3 update can overwrite `manifest.json` back to v2. Therefore:

1. **`manifest.json` Is Immutable After Initialization:** Created once when a vault is initialized (`vaultId`, `createdAt`, initial versions) and never rewritten in place.
2. **Immutable Append-Only Floor Markers (`versions/`):** When a device upgrades to a higher `(formatVersion, schemaVersion, minReaderVersion)`, it publishes a new immutable marker file `versions/f<F>-s<S>-m<M>-<deviceId>.json` via the atomic write protocol.
3. **Monotonic Floor Computation:** Before decoding or publishing any operations, Erwin computes the effective vault floor as the maximum `formatVersion` and maximum `minReaderVersion` across `manifest.json`, all files in `versions/`, and any encountered envelope headers. Because floor markers are immutable and append-only, a stale peer can **never** overwrite or regress a newer floor.

### Pre-Decode Version Gate & Compatibility Matrix

**Stable Version-Independent Envelope Header:** Every authoritative sync file (`manifest.json`, `versions/*.json`, `snapshots/*.json`, and every JSONL record + `_segmentFooter` in `ops/*.jsonl`) MUST begin with a permanently stable top-level UTF-8 JSON header containing integer `formatVersion`, integer `minReaderVersion`, and string `vaultId`. All future Erwin format versions MUST preserve these top-level JSON fields so older clients can inspect them deterministically without understanding any newer payload format.

**Mandatory Pre-Decode Gate:** Before parsing domain payload fields or quarantining any record as malformed, Erwin MUST inspect the version-independent header's `formatVersion` and `minReaderVersion`. If `formatVersion > localMaxFormatVersion` **OR** `minReaderVersion > localMaxSchemaVersion`, Erwin MUST **never** quarantine the file; it MUST immediately enter Read-Only Upgrade-Required Sync Mode.

Assume Device B supports `localMaxFormatVersion = 1` and `localMaxSchemaVersion = 2`, while Device A runs a newer release:

| Scenario | Condition | Required Behavior on Device B |
|---|---|---|
| **1. Additive / Backward-Compatible** (e.g., new optional field `merchantLogoUrl`) | `record.formatVersion <= 1`, `record.minReaderVersion <= 2`, and `record.schemaVersion > 2` | **Ingest safely.** Store unrecognized JSON keys in a per-entity `_unknownFields` JSON column in `erwin_cache.gen-<N>.db` (and persist them in snapshots). Because outbound ops emit only mutated known fields, Device B never strips or nulls Device A's newer fields. Show a non-blocking info notice recommending an app update. |
| **2. Breaking Schema or Envelope Upgrade** (new `formatVersion` or bumped `minReaderVersion`) | `formatVersion > localMaxFormatVersion` **OR** `minReaderVersion > localMaxSchemaVersion` (in `manifest.json`, any `versions/` marker, or any record header) | **Refuse destructive downgrade & never quarantine.** Immediately pause sync ingestion and outbound sync writes (do not publish new segments into the synced directory; continue committing local edits safely to private `local_journal/`). Enter **Read-Only Upgrade-Required Sync Mode**: keep existing local cache readable, keep emergency CSV/JSON export enabled, and display a blocking Sync Status banner (*"Sync folder requires Erwin format vX / schema vY+; this device supports up to format v1 / schema v2. Update Erwin to resume syncing."*). |
| **3. Local Additive Upgrade on Device B** (`v1 -> v2 -> v3`) | `localDbSchemaVersion < appSchemaVersion` | Run deterministic transactional forward migrations (`v1 -> v2 -> v3`) on the local SQLite cache (`#19`) inside a transaction with rollback and typed `StorageMigrationException` on failure. Historical `ops/` files remain immutable at their original `schemaVersion` and are transformed in-memory during replay via pure deterministic `upcast(record, fromVersion, toVersion)` functions. Publish an immutable `versions/f1-s3-m1-<deviceId>.json` marker. |

### Breaking-Upgrade Boundary Rule (Mandatory New Vault)

Because Syncthing replicates asynchronously without synchronous distributed locks, an offline older peer cannot be fenced from writing to an existing folder before it discovers a new `versions/` floor marker, and HLC timestamps cannot prove whether a late-arriving segment was authored before or after a floor marker. Therefore:

- **In-place upgrades on an existing `vaultId` MUST remain backward-compatible** (`formatVersion` unchanged and `minReaderVersion` not exceeding supported peers). In-place breaking upgrades on a live `vaultId` are **forbidden**.
- **Every breaking upgrade** (bumping `formatVersion` or raising `minReaderVersion`) **MUST create a new vault (`newVaultId`) in a new sync subfolder** via a guided one-time migration export/copy. The old vault remains untouched so any offline older peer that has not yet upgraded can write **only** to the old vault (never injecting incompatible ops into the new vault).
- **Explicit Late Old-Vault Edit Recovery (Segment-Set Provenance, Ancestor Continuity & Idempotency):** During migration from `oldVaultId` to `newVaultId`, upgraded clients record in private migration metadata (`sync_state.json`): (1) `oldVaultId`, (2) the exact migrated source segment set `migratedSourceSegments` (`(deviceId, segmentName, sha256)`), and (3) exact original `entityId` and `opId` preservation across the migration (migrated records retain their exact original `entityId`s and `opId`s inside `newVaultId`, or a deterministic persisted `oldOpId -> newOpId` mapping table). The user-triggered **"Import Late Old-Vault Edits"** action scans the old vault for **any verified unseen segment** whose `(deviceId, segmentName, sha256)` is not in `migratedSourceSegments` — **regardless of wall or HLC timestamp** (recovering offline pre-cutover edits delivered late!). Because migrated ancestor `opId`s are preserved/mapped deterministically, late-arriving old-vault ops whose `baseOpIds` reference already-migrated ancestors resolve their causal parents cleanly instead of stranding in `pending_causal_ops`, upcast deterministically into the new vault, route conflicting financial edits through the standard Class B Conflict Queue, and record each newly imported `(deviceId, segmentName, sha256)` in `migratedSourceSegments` so repeated imports are strictly idempotent (`INV-09`).

### Non-Negotiable Migration Rules

1. **No In-Place Rewriting of Historical `ops/`:** Historical segments are immutable; older schema records are always upcasted deterministically at read/replay time.
2. **No Silent Field Stripping:** Unknown JSON properties on backward-compatible records must round-trip intact through local cache and snapshots.
3. **No Silent Downgrade or Floor Regression:** An older app must never overwrite `manifest.json` or delete/overwrite `versions/` markers.

---

## 5. Atomic Write Protocol & Syncthing File Handling

### 5.1 Integrity-Verified Atomic Publish Sequence (All Authoritative Files)

Because Android SAF (`DocumentsContract.renameDocument`) and arbitrary third-party iOS File Providers **cannot guarantee POSIX-grade atomic crash-durable rename + directory `fsync`**, Erwin enforces a **two-layer safety protocol**: OS-native no-clobber atomic publication wherever supported **plus** mandatory integrity framing and exact-name read-back verification enforced for **every authoritative sync file** (`manifest.json` bootstrap, `versions/*.json` floor markers, `ops/<device-id>/*.jsonl` segments, and `snapshots/<device-id>/*.json`).

Every outbound write to the sync directory MUST follow this sequence:

1. **Verify `vaultId` & Floor:** For vault bootstrap (`manifest.json`), first confirm no `manifest.json` already exists in the chosen folder (fail closed if one exists so bootstrap never clobbers an existing vault). For all subsequent writes, confirm `manifest.json` matches the pinned `vaultId` in `sync_state.json` and no `versions/` marker exceeds local max supported versions.
2. **Serialize & Integrity-Frame in Memory:** Encode complete UTF-8 JSON/JSONL payload in memory (every JSONL line terminated with `\n`). For `ops/*.jsonl`, compute SHA-256 over the operation lines and append the mandatory `_segmentFooter` (`opCount` + `sha256`). For `manifest.json`, `versions/*.json`, and `snapshots/*.json`, embed `contentSha256` over the canonical JSON body excluding `contentSha256`.
3. **Choose Immutable Exact Target Path:** Use exact target path `manifest.json` (bootstrap only), `versions/f<F>-s<S>-m<M>-<deviceId>.json`, `ops/<device-id>/<ulid>.jsonl`, or `snapshots/<device-id>/<ulid>.json`.
4. **Write, Flush & `fsync` Staging File:**
   - **Linux / macOS / Windows:** Create `<sync-dir>/.erwin-tmp/<target>.<device-id>.tmp` (same filesystem/mount as destination to prevent cross-device `EXDEV` copies), write all bytes, invoke `fsync(fd)` (POSIX) or `FlushFileBuffers` (Windows) **before** closing the handle, then close.
   - **Android SAF:** Create `<target>.erwin-partial` directly inside the target directory (`<sync-dir>/`, `versions/`, `ops/<device-id>/`, or `snapshots/<device-id>/`) because `DocumentsContract` does not support atomic cross-directory moves across arbitrary providers. Write all bytes, flush/sync (`FileDescriptor.sync()` where exposed by the provider), and close the `OutputStream`.
   - **iOS:** Stage inside `<sync-dir>/.erwin-tmp/<target>.<device-id>.tmp` within `startAccessingSecurityScopedResource()` and `NSFileCoordinator.coordinate(writingItemAt:options:.forReplacing)`, flushing and `fsync`ing before close.
5. **No-Clobber Publish to Exact Final Path & Verification:**
   - **Linux / macOS (POSIX):** Publish using an atomic **no-replace** operation (`link(src, dst)` + `unlink(src)`, or `renameat2(..., RENAME_NOREPLACE)` where available) so an existing immutable target (including `manifest.json`) can never be silently clobbered. Follow with `fsync()` on **both** the destination directory and `.erwin-tmp/`.
   - **Windows:** Call `MoveFileExW(src, dst, MOVEFILE_WRITE_THROUGH)` (omitting `MOVEFILE_REPLACE_EXISTING` for immutable files so collisions fail loudly rather than overwriting) with bounded exponential backoff retry (`25ms, 50ms, 100ms, 200ms, 400ms`) on `ERROR_SHARING_VIOLATION` / `ERROR_ACCESS_DENIED`.
   - **Android SAF:** Because `DocumentsContract` lacks a race-safe OS-level `O_CREAT|O_EXCL` / `RENAME_NOREPLACE` primitive, a naive check-then-rename cannot prevent a TOCTOU overwrite if another writer or Syncthing creates the exact same target filename concurrently (most critically shared-path `manifest.json` during concurrent vault bootstrap). Therefore: (a) per-device unique paths (`ops/<deviceId>/<ulid>.jsonl`, `snapshots/<deviceId>/<ulid>.json`, `versions/...-<deviceId>.json`) eliminate cross-device filename collisions under normal operation; (b) for `manifest.json` bootstrap and any target publish on SAF, Erwin requires either a documented backend no-replace guarantee or verifies post-publish that the exact target display name exists (with no provider-suffixed duplicate like `file (1).jsonl`) **AND** reads back the final file bytes and verifies their computed SHA-256 equals the **exact intended payload SHA-256** (not merely self-consistent bytes from a racing overwrite). If a SAF backend cannot uphold no-clobber/unique-path safety or read-back SHA-256 differs from the intended payload digest, Erwin fails closed, disables publishing on that backend, preserves local edits safely in private `local_journal/`, and surfaces an explicit unsupported-provider fallback prompt (e.g., initialize vault on a desktop/POSIX peer first, or use manual bundle export/import).
   - **iOS:** Before moving, confirm the exact target path does not already exist; move staged file to the exact target path inside `NSFileCoordinator` (`.forMoving`) without overwriting existing targets, then verify exact filename and read-back SHA-256 against the **intended payload SHA-256** (`_segmentFooter` or `contentSha256`). If a third-party File Provider cannot enforce no-clobber coordinated writes or read-back SHA-256 mismatches the intended digest, Erwin disables publishing on that provider, preserves edits safely in private `local_journal/`, and displays an explicit unsupported-provider fallback prompt (recommending On My iPhone / Möbius Sync or manual bundle export/import).
6. **Commit Local Outbox Watermark & Interrupted-Publish Crash Recovery:** Only after step 5 succeeds, durably commit the published outbox watermark in private `sync_state.json`. **Restart recovery if Erwin crashes between step 5 and step 6:** when retrying a pending outbox segment whose exact target path already exists in the sync directory, Erwin inspects the existing target file before failing or publishing:
   - If the existing target file's verified SHA-256 matches the pending segment's **intended** SHA-256, treat step 5 as already completed and idempotently advance the private `sync_state.json` outbox watermark.
   - If the existing target file has a **divergent** SHA-256 (or corrupt frame), **preserve it untouched** (never overwrite), halt publishing for that segment with a high-severity Publish Collision anomaly, and keep the local segment intact in `local_journal/` (`INV-02`).

**Reader-Side Integrity Enforcement (Frame Corruption vs. Verified-Frame Record Errors):**
Readers MUST verify the integrity frame (`_segmentFooter` `opCount` + `sha256` on `.jsonl` segments; `contentSha256` on `manifest.json`, `versions/*.json`, and `snapshots/*.json`) **before** ingesting any payload records, separating two strictly distinct failure outcomes:

1. **Missing, Truncated, or Checksum-Mismatched Frame (Whole-File Rejection — `INV-02`):** If a newly discovered file is missing its footer/checksum, treat it as a transient in-flight copy and retry on subsequent scans. If the frame remains missing after a stability grace window (e.g., mtime unchanged for 30 seconds) **or** its computed SHA-256 / `opCount` mismatches the footer/header, **reject the ENTIRE segment/file as a whole (ingesting ZERO lines from it)**, copy the raw file + diagnostic metadata into `.erwin-quarantine/`, and surface a high-severity Segment Integrity warning. A damaged frame is never partially ingested.
2. **Verified Frame Containing a Semantically Invalid Record (Per-Record Isolation — `INV-10`):** Only when the segment's `_segmentFooter` (`opCount` + `sha256`) **passes verification cleanly** (proving the bytes were not truncated or corrupted in transit) and its version-independent header is supported, Erwin parses each record line. If an individual record inside that verified segment is semantically invalid (e.g., missing required `currency`, malformed ULID, invalid `opType`, or violated domain constraint), Erwin ingests all valid records in the verified segment and isolates **only** the semantically invalid record line + metadata into `.erwin-quarantine/` with a visible warning.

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

### 5.4 Explicit `*.sync-conflict-*` Detection & Scoped Identity-Collision Handling

Syncthing names conflict copies using the pattern:

```regex
^(?<base>.+)\.sync-conflict-(?<date>\d{8})-(?<time>\d{6})-(?<shortDevice>[A-Z0-9]+)(?<ext>\.[^.]+)$
```

**Rule: Erwin MUST NEVER silently delete or silently ignore `*.sync-conflict-*` files.**

1. **`manifest.sync-conflict-*.json`:**
   - Parse both `manifest.json` and every conflict copy.
   - Verify `vaultId` against the pinned `vaultId` in `sync_state.json`. If any conflict copy carries a different `vaultId` (two unrelated vaults pointed at the same folder), halt sync immediately and surface a blocking **Vault Mismatch** recovery screen.
   - If `vaultId` matches, compute the monotonic version floor across all copies and record the conflict filename in `sync_state.json` once acknowledged.
2. **`ops/<device-id>/*.sync-conflict-*.jsonl` and `snapshots/<device-id>/*.sync-conflict-*.json`:**
   - Under normal single-writer operation these should never occur; their presence indicates a *possible* `deviceId` collision (e.g., cloned VM or backup restore) or a transient sync-engine artifact—not automatic proof of local misconfiguration.
   - **Distinguish Byte-Identical Duplicates vs. Divergent Payloads:**
     - If the conflict file's bytes (or every `opId` + canonical payload hash inside it) are **byte-equivalent** to an already-ingested segment/op, treat it as an idempotent duplicate: ingest zero duplicate mutations, record the filename in `sync_state.json`'s `acknowledgedConflictFiles`, and do **not** rotate `deviceId`.
     - If any record inside the conflict file reuses an existing `opId` with a **divergent payload hash**, NEVER silently keep whichever variant arrived first (which would leave peers that ingest the variants in opposite orders with divergent financial state). Instead, **before mutating or invalidating any SQLite projection**, durably persist **both** variants in private `private_quarantine/` (plus a user-inspectable copy in `<sync-dir>/.erwin-quarantine/` when accessible) and persist the durable block/resolution record in private storage (`sync_state.json` / private anomaly log), mark `opId` as **ambiguous/blocked**, block that `opId` and all of its transitive causal dependents from ledger projection until explicitly resolved by the user, invalidate/recompute any already-projected entity state that previously applied either variant, and surface a high-severity Integrity Anomaly alert. Because both variants and the block record are committed durably in private storage, a later permission revocation followed by cache deletion and rebuild still preserves the block and **never** resurrects the first variant or its dependents (`INV-07`, `INV-12`).
     - Otherwise, ingest all unseen valid ops through the standard idempotent `opId` + causal DAG pipeline so **zero financial records are lost**.
   - **Strictly Scoped `deviceId` Rotation:** Automatic rotation of `device_identity.json` is permitted **ONLY** when:
     1. The conflict file resides under **this device's own** `<localDeviceId>` directory (`ops/<localDeviceId>/` or `snapshots/<localDeviceId>/`), AND
     2. The conflict file is NOT byte-equivalent to the original segment, AND
     3. Rotation occurs **at most once per conflict incident** (recording the incident's conflict filenames/hashes in `sync_state.json` so repeated scans of preserved conflict files—local or remote—never loop alerts or re-rotate `deviceId`).
   - A healthy peer (Device B) scanning a preserved conflict file under `ops/<deviceA>/` MUST ingest unseen valid ops idempotently and MUST **NEVER** rotate Device B's own `deviceId`.

---

## 6. Conflict Detection & Deterministic vs. User-Visible Resolution

### Explicit Honesty Guarantee

**Concurrent offline edits on multiple devices are NOT magically conflict-free.** Silent Last-Write-Wins (LWW) on financial amounts, currencies, categories, or splits would silently corrupt a user's ledger. Erwin splits concurrent edits into two strict classes: **Class A (Deterministic Auto-Merge)** and **Class B (User-Visible Conflict Queue)**.

### Explicit Causal Ancestry (Replacing Scalar HLC Comparisons)

A scalar `baseHlc` cannot prove causality across multi-step offline edits or 3-device partial syncs (for example: Device A edits `amount` at HLC 20, Device C edits `notes` at HLC 30, and Device B observes C but not A before editing `amount` at HLC 40; comparing scalar timestamps falsely hides the concurrency between A and B).

Instead, Erwin tracks an explicit **per-entity causal DAG**:

- Every operation carries `baseOpIds: ["<opId>", ...]` listing the exact causal frontier head `opId`s of `entityId` observed by the editing device immediately prior to creating the op (`[]` for `create`).
- `erwin_cache.gen-<N>.db` persists `entity_op_parents(entityId, opId, parentOpId)` and each entity's current maximal heads (`frontierOpIds`).
- **Exact Concurrency Predicate:** Two distinct operations $A$ and $B$ on the same `entityId` are **concurrent** iff neither is a transitive causal ancestor of the other in the entity's DAG:

$$\text{concurrent}(A, B) \iff (A.\text{opId} \neq B.\text{opId}) \land (A \notin \text{ancestors}(B)) \land (B \notin \text{ancestors}(A))$$

- **Temporarily Missing Parent Ops (Pending Causal Buffer):** Because Syncthing delivers segments out of order, an operation $B$ may arrive before one or more `opId`s listed in `B.baseOpIds`. Erwin stores $B$ in a durable `pending_causal_ops` table in `erwin_cache.gen-<N>.db` (never dropping or quarantining it). As soon as all `baseOpIds` arrive, Erwin topologically unblocks and applies $B$ automatically, guaranteeing identical final state regardless of arrival order. If parents remain missing while a peer is offline, Sync Status displays a non-blocking *"Waiting for remote sync segments"* notice while keeping all causally complete entities usable.
- **Role of `hlc`:** Used strictly as a deterministic total-order tie-breaker `(hlc.wallMs, hlc.counter, deviceId, opId)` for Class A metadata LWW and provisional Class B display.

### Atomic Coupled Financial Field Groups

Disjoint field patches are **NOT** safe to auto-merge when the fields form a coupled financial invariant (for example, changing `amountMinorUnits` on Device A while changing `currency` on Device B would fabricate an unintended monetary value, and independently merging a valid `amountMinorUnits` change with a valid `splits` change would leave `sum(splits) != amountMinorUnits`). Erwin defines three **atomic financial field groups** covering all cross-field financial invariants:

1. **Transaction Amount & Allocation Group:** `{ amountMinorUnits, currency, categoryId, splits }` (couples transaction total, currency, category, and split breakdown so `sum(splits) == amountMinorUnits` and currency consistency can never be broken by disjoint auto-merge)
2. **Account / Transfer Routing Group:** `{ accountId, transferAccountId }`
3. **Budget Target Group:** `{ limitMinorUnits, currency, period, categoryId }`

When writing an op that mutates any field inside an atomic group, the writer includes all current values of that atomic group in `fields`. When two concurrent ops touch **any** field within the same atomic group (even disjoint keys inside that group, such as `amountMinorUnits` vs `splits`) with differing resulting group states, Erwin treats them as a single **Class B conflict** on that group's `conflictDomain` rather than auto-merging them.

### Class A — Deterministic Auto-Merge (Silent, Convergent)

All devices converge to the exact same state regardless of file arrival order (commutative, associative, idempotent):

1. **Distinct Entities:** Device A creates Transaction X (`ULID_X`), Device B creates Transaction Y (`ULID_Y`) -> both kept.
2. **Uncoupled Disjoint Field Edits:** Device A edits `notes` while Device B edits `cleared` status (fields outside any shared atomic financial group) -> field-level merge combines both changes cleanly.
3. **Convergent Identical Edits:** Both devices concurrently produce the exact same value for a field or atomic group -> merged with zero conflict.
4. **Low-Risk Metadata LWW:** Concurrent edits to non-financial metadata (`notes`, `tags` set union, `displayOrder`, `updatedAt`) resolve deterministically via total order on `(hlc.wallMs, hlc.counter, deviceId, opId)`.
5. **Tombstone Deletes (No Zombie Resurrection):** Deleting an entity emits an `opType: "delete"` tombstone (`deletedAt`, `deletedByOpId`). Any operation that is a strict causal ancestor of the delete (`op ∈ ancestors(delete)`) never resurrects a tombstoned entity.

### Class B — User-Visible Conflict Queue (Mandatory Review)

A Class B conflict is opened whenever two **concurrent** operations (`concurrent(A, B)`):
- Mutate any **atomic financial field group** (`{amountMinorUnits, currency, categoryId, splits}`, `{accountId, transferAccountId}`, `{limitMinorUnits, currency, period, categoryId}`) or sensitive scalar field (`transactionDate`, `openingBalanceMinorUnits`, `accountType`) to different values, OR
- Collide as a concurrent `delete` vs. `update` on the same financial record.

#### Per-Domain Active Contenders, Stable Conflict IDs & Resolution Semantics

1. **Per-Domain Active Contender Tracking & Strict Retirement Rules:** Active contenders are computed **independently per `(entityId, conflictDomain)`** (where `conflictDomain` names the atomic group, sensitive scalar field, or `"delete_vs_update"`). An operation `op` is retired in `(entityId, conflictDomain)` **ONLY** under two strict rules:
   - **Rule A (Unambiguous Ordinary `update`):** An ordinary `opType: "update"` mutating `conflictDomain` retires an ancestor contender `p` in `conflictDomain` **iff** `p` was the **sole unambiguous active contender** observed by that `update` in `conflictDomain` (i.e., `conflictDomain` had no open conflict at the time of the edit). **Ordinary edits to a currently conflicted domain are blocked in the UI** and routed exclusively through the explicit `resolve_conflict` workflow (so a user editing `categoryId` or `amountMinorUnits` on a conflicted transaction cannot silently bury an open conflict). Even if a malformed/stale ordinary `update` observes $\ge 2$ active contenders in `conflictDomain`, replay **MUST NOT** retire those existing contenders — the `update` joins the active contender set until explicitly resolved via `resolve_conflict`.
   - **Rule B (Explicit `resolve_conflict`):** An `opType: "resolve_conflict"` for `conflictDomain` retires **ONLY** the exact `opId`s explicitly listed in its `resolvedContenderOpIds` (each validated as an observed transitive causal ancestor in `conflictDomain`). It **NEVER** silently retires an unlisted active contender in `conflictDomain` — even if that unlisted contender is also a causal ancestor! (For example, if Device A observed `[opA, opB, opC]` in `conflictDomain` and emitted a `resolve_conflict` listing only `resolvedContenderOpIds: [opA, opB]`, `opC` remains an active contender and opens `[res.opId, opC]`.)
   - **Cross-Domain Isolation:** An unrelated edit in another domain (e.g., Device C observing two conflicting `amount` edits `[opA, opB]` and writing a `notes` edit `opNotes` with `baseOpIds: [opA, opB]`) or a `resolve_conflict` for a different domain **never** clears or hides the active contenders `[opA, opB]` in `transaction_amount_allocation`.
2. **Deterministic `conflictId`:** Whenever a `(entityId, conflictDomain)` has $\ge 2$ active contenders with differing resulting values, Erwin opens a Class B conflict with:
   `conflictId = sha256(entityId + "|" + conflictDomain + "|" + sorted(activeContenderOpIds).join(","))`
3. **Persist Both Versions & Provisional Display:** All competing contender ops (field diffs, device labels, wall timestamps) are stored in `sync_conflicts` in `erwin_cache.gen-<N>.db` (and persisted in snapshots). The ledger remains usable by provisionally displaying the deterministic HLC tie-breaker winner **marked with a visible conflict badge**, alongside a persistent Conflict Banner (*"N sync conflicts require review"*).
4. **User Resolution Actions (v1):** **Keep Mine**, **Keep Theirs**, or **Edit & Merge** (all emitting a single `resolve_conflict` op on the conflicted `entityId`). *(A "Keep Both" duplicate-transaction action is intentionally deferred past v1 until deterministic duplicate-entity ULID derivation prevents two offline devices from minting duplicate copies.)*
5. **Scoped Resolution Operation (`opType: "resolve_conflict"`) — Causal Frontier Separate from Resolved Contenders:**
   - `baseOpIds` ALWAYS carries the writing device's **current entity causal frontier heads** (e.g., `[opNotes]` if a `notes` edit observed `[opA, opB]`, or `[opA, opB]` if no later edit occurred).
   - `conflictDomain` names the single conflict domain being resolved.
   - `resolvedContenderOpIds: ["<opId1>", "<opId2>", ...]` explicitly lists the exact contender `opId`s being resolved. Readers validate that **every `r` in `resolvedContenderOpIds` is an observed transitive causal ancestor** of the `resolve_conflict` op (`r ∈ ancestors(resolve_conflict)`), holding the resolution in `pending_causal_ops` until all `baseOpIds` (and therefore their transitive ancestors) are present.
   - **Supersedes ONLY Listed Contenders in That Domain:** Per Rule B above, a resolution op retires *only* the exact `opId`s in `resolvedContenderOpIds` within its own `conflictDomain`; it never silently retires unlisted active contenders (whether concurrent or already-observed) or open conflicts in other domains.
6. **Mandatory Resolution Edge Cases:**
   - **Ordinary Edit While Domain Is Conflicted:** UI prevents ordinary edits to any field in a conflicted domain and directs the user to **Resolve Conflict**; at the replay layer, any ordinary `update` observing $\ge 2$ active contenders in `conflictDomain` joins the contender set rather than retiring existing contenders.
   - **Unrelated Intervening Edit Before Resolution:** Device C writes `opNotes` (`baseOpIds: [opA, opB]`) making `[opNotes]` the sole entity frontier head while `[opA, opB]` remain unresolved in `transaction_amount_allocation`. Resolving the conflict emits `resolve_conflict` with `baseOpIds: [opNotes]`, `conflictDomain: "transaction_amount_allocation"`, and `resolvedContenderOpIds: [opA, opB]`; because both `opA` and `opB` are transitive ancestors of `opNotes`, the resolution validates and clears `[opA, opB]` cleanly across all replay orders.
   - **Partial Resolution Leaving an Unlisted Observed Contender:** If `[opA, opB, opC]` are active in `conflictDomain` and a `resolve_conflict` op lists only `resolvedContenderOpIds: [opA, opB]` (even when `opC` is also a transitive ancestor of `baseOpIds`), only `opA` and `opB` are retired; `opC` remains active and deterministically conflicts with `[res.opId, opC]`.
   - **Out-of-Order Resolution Arrival (Before Parents):** If `resolve_conflict` arrives before one or more of its `baseOpIds` (or any transitive ancestor in `resolvedContenderOpIds`), it is held in `pending_causal_ops` until its full causal ancestry arrives, then applied deterministically—yielding identical state regardless of arrival order.
   - **Concurrent Conflicting Resolutions:** If Device A and Device B both resolve the same `conflictId` offline with *identical* chosen fields, they auto-converge. If they choose *different* financial values, neither resolution is a causal ancestor of the other, so Erwin deterministically supersedes the original contenders and opens a **new Class B conflict** whose contenders are `[resA.opId, resB.opId]` (with a new stable `conflictId`) for one final reconciliation.
   - **Third Late-Arriving Concurrent Edit:** If Device C made an offline edit `opC` concurrently with `[opA, opB]` in the same domain and Device A resolved only `[opA, opB]` before seeing `opC`, then `opC ∉ resA.resolvedContenderOpIds` and `concurrent(resA, opC)` is true. `opC` is **never** silently swallowed; Erwin deterministically opens a new Class B conflict with contenders `[resA.opId, opC.opId]` so Device C's financial edit is preserved for review.

---

## 7. Visible Failure Recovery Flows

Erwin MUST surface every storage or sync failure as a typed error with a visible UI state and concrete recovery actions—never crashing silently or wiping local data.

| Failure Mode | Detection Signal | Local Data Behavior | Visible UI State & Recovery Actions |
|---|---|---|---|
| **1. OS Permission Revoked** (SAF URI revoked, macOS/iOS bookmark invalid, Flatpak portal reset) | `SecurityException`, `EACCES`, `EPERM`, or failed bookmark resolution | Pause sync; **keep local SQLite cache, private `local_journal/`, & private `accepted_remote_log/` readable & writable**; new user edits commit durably to `local_journal/` as pending outbox segments (even when referencing previously imported remote entities) | Persistent status banner: *"Permission to sync folder was revoked."* Actions: **Re-authorize Folder** (re-opens OS picker and verifies `vaultId`), **Disconnect Sync (Keep Local Data)**, **Export Backup**. |
| **2. Sync Folder Missing / Unmounted or Vault Mismatch** (SD card ejected, folder renamed/deleted, or user rebinds to a different vault folder) | `ENOENT` / `DocumentFile.exists() == false`, OR `observedVaultId != pinnedVaultId` | Pause sync; **NEVER auto-recreate an empty folder as a wipe** and **NEVER import/mix records from a mismatched `vaultId`**; local edits continue safely in `local_journal/` alongside preserved `accepted_remote_log/` | Status banner: *"Sync folder unavailable"* or blocking **"Vault Mismatch Detected"** screen. Actions: **Retry Connection**, **Locate Original Folder**, **Disconnect Sync (Keep Local Data)**, **Export Backup**. |
| **3. Damaged Frame vs. Semantically Invalid Record vs. Divergent `opId`** (truncated write / disk bit-rot vs. bad record inside verified frame vs. same-`opId` collision) | (a) Missing/mismatched `_segmentFooter` or `contentSha256` (after transient retry window); (b) semantically invalid record inside a **verified** frame (after confirming supported version header); (c) divergent payload reusing an existing `opId` | **(a) Bad/missing frame:** Reject the **entire** segment/file (zero lines ingested) and copy the raw file + metadata to `.erwin-quarantine/` (`INV-02`). **(b) Verified frame with bad record:** Ingest valid records and quarantine **only** the invalid line (`INV-10`). **(c) Divergent `opId`:** Durably persist **both** variants in private `private_quarantine/` plus the block record in private storage (and mirror to `.erwin-quarantine/` when accessible) **before** mutating projections, block the `opId` and its causal dependents from projection, and invalidate any already-projected state using either variant so even a permission-revoked rebuild never resurrects it (`INV-07`, `INV-12`). | Non-blocking warning badge for quarantined records, or high-severity Integrity Anomaly alert for whole-segment corruption / divergent `opId`. Actions: **Inspect Quarantined Records**, **Export Quarantine Log**, **Dismiss / Resolve**. |
| **4. Crash-Safe Manual Rebuild of Local SQLite Cache** (corrupt `erwin_cache.gen-<N>.db`, suspected index drift, user-triggered re-index) | `SQLITE_CORRUPT`, failed `PRAGMA quick_check`, or user taps **"Rebuild Local Cache"** | 1. Verify `vaultId` (if sync enabled & accessible).<br>2. Build fresh SQLite DB at `erwin_cache.gen-<N+1>.db` via full authoritative replay of private logs (`local_journal/` + `accepted_remote_log/` + `private_quarantine/` block records) plus any newly discovered verified segments in `ops/*/*.jsonl` (if sync enabled & accessible). If a hash-verified snapshot is used as an accelerator (with zero `pending_causal_ops` in `coveredSegments`), automatically fall back to replaying covered `ops/` segments whenever an uncovered op — during rebuild or on any later scan — violates `snapshotFrontierOpIds ⊆ ancestors(op)` or references unmaterialized ancestry (§3.5).<br>3. Acquire repository maintenance barrier to quiesce active SQLite readers/writers, **catch up (`replay`) any newly committed `local_journal/` or `accepted_remote_log/` ops appended while step 2 was building**, run `PRAGMA integrity_check` and `PRAGMA wal_checkpoint(TRUNCATE)` on `gen-<N+1>`, and close the build handle.<br>4. Still under the barrier, run `PRAGMA wal_checkpoint(TRUNCATE)` and close `erwin_cache.gen-<N>.db` (flushing `-wal`/`-shm` sidecars cleanly).<br>5. Atomically replace private `active_cache.json` (`temp` + `fsync` + atomic replace rename + dir `fsync`; on Windows, `MoveFileExW` with `MOVEFILE_REPLACE_EXISTING | MOVEFILE_WRITE_THROUGH`) to point to `erwin_cache.gen-<N+1>.db`.<br>6. Open `gen-<N+1>`, release barrier, and only *then* delete old `gen-<N>.db` (+ `-wal`/`-shm`).<br>7. Any crash before step 5 leaves `gen-<N>` active; any crash after step 5 boots cleanly on `gen-<N+1>` with zero dropped acknowledged writes. | Progress sheet during rebuild; on completion displays verified record count, pending outbox count, & open conflict count; on failure displays typed error and preserves active cache intact. |
| **5. Emergency CSV / JSON Export** (always available, including with sync disabled, Read-Only Upgrade-Required mode, or Permission-Revoked mode) | User triggers **"Export Emergency Backup"** from Settings or any Error Recovery panel | Reads from active SQLite cache **and** private authoritative logs (`local_journal/` + `accepted_remote_log/`, including previously imported remote records and unpushed outbox edits). Zero network or sync-folder write permission required. | Exports (a) lossless canonical JSON backup (`erwin-backup-<date>.json`, preserving `_unknownFields`, `frontierOpIds`, and open conflicts) and (b) RFC 4180 CSV ledger (`erwin-transactions-<date>.csv`) via OS save/share sheet. |

---

## 8. Testable Invariants for Downstream Implementation (`#19`, `#21`)

Downstream builders implementing `#19` (Core Local Storage) and `#21` (Optional Sync Directory) MUST verify the following invariants with automated unit and integration tests:

| ID | Target | Invariant | Verification Test Strategy |
|---|---|---|---|
| **INV-01** | `#21` | **No Live SQLite Files in Sync Dir:** Enabling folder sync and performing CRUD operations never creates `*.db`, `*.db-wal`, `*.db-shm`, or `*.db-journal` inside the user-selected sync directory. | Integration test recursively lists all files in mock sync directory after writes/compaction and asserts zero SQLite filenames exist. |
| **INV-02** | `#19`, `#21` | **Integrity-Verified No-Clobber Publish, Backend Race Safety & Interrupted-Publish Recovery:** Validated publication applies to `manifest.json` bootstrap, `versions/` floor markers, `ops/` segments, and `snapshots/`; POSIX `fsync`s before close, uses no-replace publish, and `fsync`s parent dirs; Android SAF & iOS providers verify exact target filename (no silent `file (1)` rewrite) AND read-back SHA-256 against the **intended** payload digest, disabling publishing to visible unsupported-provider fallback + private `local_journal/` preservation on race/clobber; crashing after publish before `sync_state.json` commit idempotently advances watermark when existing target matches intended SHA-256 and halts with collision anomaly (preserving target untouched) when divergent; missing/mismatched `_segmentFooter` rejects the **whole** segment (0 lines ingested). | Inject mid-stream, concurrent-creation race (SAF/iOS/POSIX), provider-name-rewrite, and crash-between-step-5-and-step-6 restart scenarios (matching vs. divergent existing target); assert 0 lines ingested on corrupt frames, exact-digest verification, and idempotent restart recovery. |
| **INV-03** | `#21` | **Syncthing Temp File Isolation:** Files matching `.syncthing.*.tmp`, `~syncthing~*.tmp`, `.erwin-tmp/*`, `*.erwin-partial`, `.DS_Store`, and `._*` are always ignored during directory scans without triggering quarantine or errors. | Seed mock sync directory with all ignored filename patterns containing garbage bytes; assert scanner produces zero errors and zero quarantined entries. |
| **INV-04** | `#21` | **Order-Independent Causal Replay, Out-of-Order Segments & Exact Snapshot Fallback Equivalence:** Replaying multi-device `ops/` segments in any order (including child-before-parent via `pending_causal_ops`) produces byte-identical state without mutating remote `hlc`s; snapshots MUST exclude any segment with ops in `pending_causal_ops` from `coveredSegments`, and any snapshot accelerator MUST trigger full authoritative fallback whenever an uncovered op (during rebuild OR a later scan) violates `snapshotFrontierOpIds ⊆ ancestors(op)` — catching both interior-ancestor forks AND multi-head known-head forks. | Generate multi-device ops covering (a) interior fork (`op1 -> op2(notes) -> op3(amount)` + uncovered `op4(amount, baseOpIds:[op1])`), (b) multi-head known-head fork (`root -> amountA -> notesA`, `root -> notesB`, `snapshotFrontierOpIds: [notesA, notesB]` + uncovered `amountB(baseOpIds:[notesB])`), and (c) pending-op exclusion from `coveredSegments`; test during rebuild AND subsequent scan vs full replay across 5 shuffled permutations; assert exact deep equality. |
| **INV-05** | `#21` | **Causal DAG Concurrency, Per-Domain Contenders, Conflicted-Domain Edit Guard & Cross-Group Invariants:** Multi-step offline edits and 3-device A/B/C partial syncs ALWAYS surface a Class B conflict; an unrelated `notes` edit observing conflicting `amount` ops keeps both `amount` contenders active; ordinary edits to a conflicted domain are blocked in UI and at replay never silently retire $\ge 2$ active contenders; concurrent edits across `{amountMinorUnits, currency, categoryId, splits}` ALWAYS surface a Class B conflict; uncoupled disjoint edits (`notes` vs `cleared`) auto-merge cleanly across all replay orders. | Simulate 2-device multi-edit, 3-device A/B/C, intervening `notes` edit on conflicting `amount` ops, ordinary `update` observing $\ge 2$ active contenders in the conflicted domain, concurrent `amount` vs `splits`, and `delete`-vs-`update` across all arrival permutations; assert identical Class A merges and Class B conflicts. |
| **INV-06** | `#21` | **Stable Conflict IDs & Exact Listed-Contender Resolution Semantics:** `conflictId` is deterministic across arrival orders; `resolve_conflict` separates `baseOpIds` (entity causal frontier) from `resolvedContenderOpIds` (validated as observed transitive ancestors), retiring **ONLY** the exact `opId`s listed in `resolvedContenderOpIds` (never silently retiring an unlisted 3rd observed contender even if it is also a causal ancestor!) and never clearing conflicts in other domains; out-of-order `resolve_conflict` waits in `pending_causal_ops`; concurrent conflicting resolutions open `[resA, resB]`; late concurrent 3rd edit `opC` opens `[resA, opC]`. | Execute unit/integration suite covering intervening-edit resolution (`baseOpIds:[opNotes]`, `resolvedContenderOpIds:[opA, opB]`), partial resolution listing 2 of 3 observed contenders (`[opA, opB]` leaving observed `opC` active -> `[res, opC]`), cross-domain isolation, out-of-order arrival, concurrent resolutions, and late 3rd concurrent edit across shuffled delivery orders. |
| **INV-07** | `#21` | **Scoped `*.sync-conflict-*` Handling & Private-Durable Divergent-`opId` Quarantine:** Preserved `*.sync-conflict-*` files are never silently deleted; repeated scans of a remote conflict copy (`ops/<peer>/...`) ingest unseen ops idempotently with **zero** local `deviceId` rotation and zero alert loops; a non-identical conflict under `ops/<localDeviceId>/` rotates `deviceId` **at most once per incident**; byte-identical duplicates are no-ops; divergent payloads sharing an `opId` durably persist **both** variants in private `private_quarantine/` + block record in private storage before mutating projections, block the ambiguous `opId` and its dependents from projection, and invalidate prior projections identically in both arrival orders — including across permission revocation + cache rebuild. | Seed remote conflict copy (scan 3x, assert local `deviceId` unchanged), local divergent conflict copy (scan 3x, assert 1 rotation), byte-identical duplicate, and same-`opId` divergent variants `[v1, v2]` vs `[v2, v1]` followed by sync-permission revocation and SQLite cache deletion/rebuild (assert identical blocked anomaly state and zero resurrection of either variant or dependents). |
| **INV-08** | `#19`, `#21` | **Forward-Compatibility Unknown Field Preservation:** A reader on `schemaVersion: 1` ingesting a backward-compatible `schemaVersion: 2` (`minReaderVersion: 1`) record containing unknown fields preserves those fields untouched across local edits, cache rebuilds, and snapshot serialization. | Ingest record with extra `"futureTag": "v2-only"`; edit `notes` on v1 client; rebuild cache from snapshot + ops; assert `"futureTag": "v2-only"` is retained verbatim. |
| **INV-09** | `#19`, `#21` | **Mandatory New-Vault Breaking Upgrade, Pre-Decode Gate & Idempotent Segment-Set Late-Edit Recovery:** Encountering `formatVersion > localMaxFormatVersion` OR `minReaderVersion > localMaxSchemaVersion` via the stable top-level version-independent header halts sync into Read-Only Upgrade-Required mode **before** payload decoding (0 quarantined files); breaking upgrades ALWAYS create a new `vaultId` in a new subfolder recording exact `migratedSourceSegments` and preserving/deterministically mapping migrated `opId`s; **"Import Late Old-Vault Edits"** imports any verified unseen old-vault segment regardless of timestamp (including pre-cutover offline edits delivered late whose parent was already migrated) and is strictly idempotent on repeated runs. | Test `formatVersion: 99` and `minReaderVersion: 99` (assert `UnsupportedSchemaVersionException`, 0 quarantined files); run breaking upgrade to `newVaultId`, deliver a **pre-cutover** offline old-vault edit whose parent op was already migrated, assert zero writes enter `newVaultId`, run late-edit import **twice**, and assert causal parent resolves cleanly with exact idempotency. |
| **INV-10** | `#21` | **Separate Outcomes for Damaged Frame vs. Verified-Frame Semantically Invalid Record:** (a) A segment with a missing or mismatched `_segmentFooter` checksum/count is rejected **whole** (0 lines ingested, full segment quarantined); (b) a segment whose `_segmentFooter` (`opCount` + `sha256`) **verifies cleanly** containing 2 valid ops and 1 semantically invalid op ingests the 2 valid ops and quarantines **only** the 1 semantically invalid line with metadata into `.erwin-quarantine/`. | Provide **two distinct test fixtures**: Fixture A (corrupted byte breaking footer SHA-256 -> assert 0 records ingested, whole segment quarantined) and Fixture B (valid footer SHA-256 over 2 valid ops + 1 schema-invalid op -> assert 2 valid entities persisted and exactly 1 record quarantined). |
| **INV-11** | `#21` | **Missing Folder, Revoked Permission, `vaultId` Pinning & Initial Vault Enrollment Safety:** Pre-enrollment local-only history (`vaultId: null` in `local_journal/`) is cleanly and idempotently adopted into the chosen `vaultId` on first sync enrollment (create or join), preserving `entityId`s, `opId`s, and `baseOpIds` so peers replay it verbatim; once `pinnedVaultId` is set, removing the folder, returning `PermissionDenied`, or rebinding to a different valid vault (`observedVaultId != pinnedVaultId`) pauses sync, preserves 100% of local data, never relabels vault-pinned or `accepted_remote_log/` history into another vault, and surfaces typed errors (`SyncFolderMissingException`, `SyncPermissionRevokedException`, `VaultMismatchException`). | Test pre-enrollment local edits -> create vault AND join existing vault -> replay on second peer (assert intact `entityId`/`opId`/`baseOpIds`); then simulate `ENOENT`, `EACCES`, and rebind to a second distinct `vaultId` (assert local state unchanged, zero foreign/relabeled records, exact typed exceptions). |
| **INV-12** | `#19`, `#21` | **Crash-Safe Private Log Commits, Private Recovery & Snapshot-Fallback Rebuild/Swap:** Private log commits (`local_journal/`, `accepted_remote_log/`, `private_quarantine/`) `fsync` file AND containing directory (POSIX) / durable commit before acknowledging writes or mutating projections; deleting the active SQLite cache and rebuilding reproduces exact accounts, transactions, `_unknownFields`, `frontierOpIds`, open conflicts, and divergent-`opId` blocks across (a) sync-off, (b) permission-revoked imported-remote + dependent-local-edit + divergent-`opId` block, (c) acknowledged local write committed during rebuild, and (d) snapshot-assisted rebuild or later scan encountering an interior or multi-head known-head fork; crashes at private-commit or `active_cache.json` swap boundaries never leave Erwin unbootable or resurrect blocked ops. | Run rebuild tests across sync-off, permission-revoked imported-remote + dependent-local-edit + divergent-`opId` block (plus lossless JSON export), concurrent acknowledged write during rebuild, snapshot multi-head known-head fork (rebuild & later scan) vs full replay, and injected crashes at private-commit and `active_cache.json` swap boundaries. |
| **INV-13** | `#19` | **Transactional Local Schema Migration & Rollback:** Upgrading local storage `v1 -> v2 -> v3` succeeds deterministically; injecting a failure in migration `v2 -> v3` rolls back cleanly to `v2` and surfaces a typed `StorageMigrationException`. | Run migration harness with passing multi-step upgrade and with injected mid-migration exception; assert version integrity and zero partial schema state. |
| **INV-14** | `#21` | **Default Mode, Pre-Enrollment Local History & Web Fallback Isolation:** With no custom folder selected, Erwin operates 100% locally via `local_journal/` (`vaultId: null`) + SQLite cache with zero directory-permission prompts, and cleanly adopts that local history when a user later enables sync; on Web, continuous folder sync is cleanly disabled with manual bundle export/import available and no unsupported API crashes. | Unit/widget tests verifying default-off sync state, clean transition from local-only mode to first vault enrollment, and Web capability guard showing honest fallback UI. |
