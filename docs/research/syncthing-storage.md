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
2. **Non-Atomic Multi-Page B-Tree Writes:** A single SQLite transaction updates multiple non-contiguous 4 KB/16 KB pages (table B-tree leaves, index B-trees, freelist trunk pages, header change counter). If Syncthing's watcher hashes blocks mid-write or merges blocks from two devices, the resulting file contains torn pages and broken B-tree interior pointers.
3. **Host-Local `-shm` Index Corruption:** The `-shm` file is a memory-mapped WAL index bound to the local OS page cache and process locks. Replicating `-shm` across hosts corrupts WAL frame offsets and causes crashes or unreadable databases.
4. **Opaque Binary Conflicts:** If two offline devices both record transactions, Syncthing resolves the collision by creating `erwin.sync-conflict-<YYYYMMDD>-<HHMMSS>-<DEVICE>.db`. Because SQLite files are binary B-trees, Syncthing cannot merge rows. Picking the "newer" file silently destroys all offline financial entries from the other device.

### Architectural Separation

```
┌───────────────────────────────────────────────────────┐
│  Private App Storage (NEVER synced)                   │
│  ├── local_journal/<ulid>.jsonl  <-- Durable local    │
│  │                                   source of truth  │
│  │                                   & sync outbox    │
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
- **Desktop Portals:** In Flatpak/Snap environments, directory selection uses `xdg-desktop-portal` (`org.freedesktop.portal.FileChooser`). Portal mounts under `/run/user/$UID/doc/<id>/` may exhibit different device IDs than `/tmp`; staging in `<sync-dir>/.erwin-tmp/` guarantees same-filesystem atomic `rename(2)` and avoids `EXDEV`.
- **Durability:** After writing and closing the staged file, call `fsync(fd)` on the file before `rename(2)`, then `fsync(dir_fd)` on the destination directory (`ops/<device-id>/`).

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
  local_journal/               # Private durable append-only journal & sync outbox (fsynced)
    <ulid>.jsonl               # Committed BEFORE acknowledging any user edit to UI
  active_cache.json            # Atomic pointer to active cache generation ("erwin_cache.gen-N.db")
  erwin_cache.gen-<N>.db       # Materialized SQLite read/query cache (WAL mode safe here)
  erwin_cache.gen-<N>.db-wal
  erwin_cache.gen-<N>.db-shm
  device_identity.json         # { "deviceId": "<uuidv4>", "createdAt": "<iso8601>" }
  sync_state.json              # Pinned vaultId, folder URI/bookmark, published outbox IDs,
                               # acknowledged conflict filenames, local HLC state
```

- **Private Durable Local Journal / Outbox (`local_journal/`):** Every user edit MUST be durably committed (`write` + `fsync`) to `local_journal/` **before** Erwin acknowledges success to the user, and projected into the active SQLite cache. This guarantees that acknowledged edits have an authoritative, durable source of truth independent of `erwin_cache.gen-<N>.db`—both when folder sync is disabled and when the sync folder is temporarily unavailable, unmounted, or permission-revoked. When sync is enabled and available, unpushed segments from `local_journal/` are published into `<sync-dir>/ops/<local-device-id>/` and marked published in `sync_state.json`.
- `device_identity.json` is generated once per app installation using a cryptographically random UUIDv4 and **never** copied into the sync directory as a shared identity file.
- `erwin_cache.gen-<N>.db` is strictly disposable: it can be deleted at any time and reconstructed identically from `local_journal/` plus the synced directory (when enabled).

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

#### `manifest.json` (Immutable After Vault Creation)
```json
{
  "formatVersion": 1,
  "schemaVersion": 1,
  "minReaderVersion": 1,
  "vaultId": "01JFQ80000A1B2C3D4E5F6G7H8",
  "createdAt": "2026-12-12T10:00:00.000Z",
  "createdByDeviceId": "3f8a9c12-4b7d-4e21-9c11-8a2b3c4d5e6f"
}
```

#### `versions/f<formatVersion>-s<schemaVersion>-m<minReaderVersion>-<deviceId>.json` (Immutable Floor Marker)
```json
{
  "formatVersion": 1,
  "schemaVersion": 2,
  "minReaderVersion": 1,
  "vaultId": "01JFQ80000A1B2C3D4E5F6G7H8",
  "deviceId": "3f8a9c12-4b7d-4e21-9c11-8a2b3c4d5e6f",
  "declaredAt": "2026-12-12T11:30:00.000Z"
}
```

#### `ops/<device-id>/<ulid>.jsonl` (UTF-8 JSONL + Integrity Footer)
Each operation line is a `\n`-terminated UTF-8 JSON object, followed by a mandatory final footer line (`_segmentFooter: true`) carrying the exact `opCount` and SHA-256 hash of all preceding operation lines in the segment:

```json
{"formatVersion":1,"schemaVersion":1,"minReaderVersion":1,"vaultId":"01JFQ80000A1B2C3D4E5F6G7H8","opId":"01JFQ8K2M7A9X4V3N2P6R8T0WZ","deviceId":"3f8a9c12-4b7d-4e21-9c11-8a2b3c4d5e6f","hlc":"0001765540000000-0001-3f8a9c12-4b7d-4e21-9c11-8a2b3c4d5e6f","entityType":"transaction","entityId":"01JFQ8J9K1M3N5P7Q9R1S3T5V7","opType":"update","baseOpIds":["01JFQ8H1A2B3C4D5E6F7G8H9J0"],"fields":{"amountMinorUnits":-4250,"currency":"EUR"}}
{"_segmentFooter":true,"formatVersion":1,"vaultId":"01JFQ80000A1B2C3D4E5F6G7H8","opCount":1,"sha256":"e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"}
```

- Monetary amounts MUST be serialized as exact integer minor units (`amountMinorUnits`, e.g., cents) paired with ISO 4217 `currency`, never IEEE-754 floating-point numbers.
- `baseOpIds` lists the exact causal frontier head `opId`s of `entityId` observed by the writing device immediately prior to this op (`[]` for `opType: "create"`).
- `fields` contains **only the mutated fields** (or the full atomic financial field group when any member of that group changes; see §6), preserving untouched and unknown fields.

#### `snapshots/<device-id>/<ulid>.json` (Verified Accelerator Only)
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
    "3f8a9c12-4b7d-4e21-9c11-8a2b3c4d5e6f": [
      "01JFQ8K2M7A9X4V3N2P6R8T0WZ.jsonl",
      "01JFQ9A1B3C5D7E9F1G3H5J7K9.jsonl"
    ],
    "9a1b2c3d-1111-4222-8333-444455556666": [
      "01JFQ8M9P1Q3R5S7T9V1W3X5Y7.jsonl"
    ]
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
  "contentSha256": "8f434346648f6b96df89dda901c5176b10a6d83961dd3c1ac88b59b2dc327aa4"
}
```

- **Explicit Segment Set Coverage (`coveredSegments`):** Because Syncthing delivers files concurrently and out of lexicographical order (e.g., `01JFQ9...jsonl` may arrive before `01JFQ8...jsonl`), neither snapshots nor `erwin_cache.gen-<N>.db` may use a single scalar ULID watermark per device. Instead, `erwin_cache.gen-<N>.db` maintains an `ingested_segments(deviceId, segmentName, sha256)` table, and snapshots record the exact `coveredSegments` set per device. Any segment present on disk that is not in `coveredSegments` is always replayed.
- **Lossless Accelerator State:** Every snapshot persists per-entity `frontierOpIds`, `_unknownFields`, `tombstones`, open Class B `conflicts`, and `contentSha256`. During rebuild, a snapshot is used as an accelerator **only** if its `vaultId`, version headers, and `contentSha256` verify cleanly; otherwise Erwin ignores the snapshot and replays the authoritative `ops/` log + `local_journal/` from scratch.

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

**Mandatory Pre-Decode Gate:** Before parsing domain payload fields or quarantining any record as malformed, Erwin MUST inspect the envelope header's `formatVersion` and `minReaderVersion`. If `formatVersion > localMaxFormatVersion` **OR** `minReaderVersion > localMaxSchemaVersion`, Erwin MUST **never** quarantine the file; it MUST immediately enter Read-Only Upgrade-Required Sync Mode.

Assume Device B supports `localMaxFormatVersion = 1` and `localMaxSchemaVersion = 2`, while Device A runs a newer release:

| Scenario | Condition | Required Behavior on Device B |
|---|---|---|
| **1. Additive / Backward-Compatible** (e.g., new optional field `merchantLogoUrl`) | `record.formatVersion <= 1`, `record.minReaderVersion <= 2`, and `record.schemaVersion > 2` | **Ingest safely.** Store unrecognized JSON keys in a per-entity `_unknownFields` JSON column in `erwin_cache.gen-<N>.db` (and persist them in snapshots). Because outbound ops emit only mutated known fields, Device B never strips or nulls Device A's newer fields. Show a non-blocking info notice recommending an app update. |
| **2. Breaking Schema or Envelope Upgrade** (new `formatVersion` or bumped `minReaderVersion`) | `formatVersion > localMaxFormatVersion` **OR** `minReaderVersion > localMaxSchemaVersion` (in `manifest.json`, any `versions/` marker, or any record header) | **Refuse destructive downgrade & never quarantine.** Immediately pause sync ingestion and outbound sync writes (do not publish new segments into the synced directory; continue committing local edits safely to private `local_journal/`). Enter **Read-Only Upgrade-Required Sync Mode**: keep existing local cache readable, keep emergency CSV/JSON export enabled, and display a blocking Sync Status banner (*"Sync folder requires Erwin format vX / schema vY+; this device supports up to format v1 / schema v2. Update Erwin to resume syncing."*). |
| **3. Local Additive Upgrade on Device B** (`v1 -> v2 -> v3`) | `localDbSchemaVersion < appSchemaVersion` | Run deterministic transactional forward migrations (`v1 -> v2 -> v3`) on the local SQLite cache (`#19`) inside a transaction with rollback and typed `StorageMigrationException` on failure. Historical `ops/` files remain immutable at their original `schemaVersion` and are transformed in-memory during replay via pure deterministic `upcast(record, fromVersion, toVersion)` functions. Publish an immutable `versions/f1-s3-m1-<deviceId>.json` marker. |

### Breaking-Upgrade Boundary Rule (New Vault Requirement)

Because Syncthing replicates asynchronously without synchronous distributed locks, an offline older peer cannot be prevented from writing to an existing folder before it receives a new `versions/` floor marker. Therefore:

- **In-place upgrades on an existing `vaultId` MUST remain backward-compatible** (`formatVersion` unchanged, `minReaderVersion` not exceeding supported peers) whenever mixed-version sync is expected.
- **Any breaking upgrade** (bumping `formatVersion` or raising `minReaderVersion`) MUST either (a) **create a new vault (`vaultId`) in a new sync subfolder** via a guided one-time migration export/copy so older clients remain cleanly fenced on the old `vaultId`, OR (b) when explicitly initiated by the user on an existing folder, publish an immutable `versions/` floor marker so older peers halt upon discovery while newer peers flag any post-floor straggler ops from un-upgraded peers for explicit user review rather than silently dropping them.

### Non-Negotiable Migration Rules

1. **No In-Place Rewriting of Historical `ops/`:** Historical segments are immutable; older schema records are always upcasted deterministically at read/replay time.
2. **No Silent Field Stripping:** Unknown JSON properties on backward-compatible records must round-trip intact through local cache and snapshots.
3. **No Silent Downgrade or Floor Regression:** An older app must never overwrite `manifest.json` or delete/overwrite `versions/` markers.

---

## 5. Atomic Write Protocol & Syncthing File Handling

### 5.1 Integrity-Verified Atomic Publish Sequence

Because Android SAF (`DocumentsContract.renameDocument`) and arbitrary third-party iOS File Providers **cannot guarantee POSIX-grade atomic crash-durable rename + directory `fsync`**, Erwin enforces a **two-layer safety protocol**: OS-native atomic publication wherever supported **plus** mandatory integrity-verified segment framing enforced by every reader on every platform.

Every outbound write to the sync directory MUST follow this sequence:

1. **Verify `vaultId` & Floor:** Confirm the sync directory's `manifest.json` matches the pinned `vaultId` in `sync_state.json` and no `versions/` marker exceeds local max supported versions.
2. **Serialize & Frame in Memory:** Encode complete UTF-8 JSON/JSONL payload in memory (every JSONL line terminated with `\n`), compute SHA-256 over the operation lines, and append the mandatory `_segmentFooter` line (or embed `contentSha256` in snapshots).
3. **Choose Immutable Target Name:** Generate a fresh ULID target name (`ops/<device-id>/<ulid>.jsonl`, `snapshots/<device-id>/<ulid>.json`, or `versions/f<F>-s<S>-m<M>-<deviceId>.json`).
4. **Write, Flush & `fsync` Staging File:**
   - **Linux / macOS / Windows:** Create `<sync-dir>/.erwin-tmp/<ulid>.<device-id>.tmp` (same filesystem/mount as destination to prevent cross-device `EXDEV` copies), write all bytes, invoke `fsync(fd)` (POSIX) or `FlushFileBuffers` (Windows) **before** closing the handle, then close.
   - **Android SAF:** Create `<ulid>.erwin-partial` directly inside the target directory (`ops/<device-id>/`) because `DocumentsContract` does not support atomic cross-directory moves across arbitrary providers. Write all bytes, flush/sync (`FileDescriptor.sync()` where exposed by the provider), and close the `OutputStream`.
   - **iOS:** Stage inside `<sync-dir>/.erwin-tmp/<ulid>.<device-id>.tmp` within `startAccessingSecurityScopedResource()` and `NSFileCoordinator.coordinate(writingItemAt:options:.forReplacing)`, flushing and `fsync`ing before close.
5. **Publish to Immutable Final Path:**
   - **Linux / macOS (POSIX):** Publish using an atomic **no-replace** operation (`link(src, dst)` + `unlink(src)`, or `renameat2(..., RENAME_NOREPLACE)` where available) so an existing immutable target can never be silently clobbered. Follow with `fsync()` on **both** the destination directory (`ops/<device-id>/`) and `.erwin-tmp/`.
   - **Windows:** Call `MoveFileExW(src, dst, MOVEFILE_WRITE_THROUGH)` (omitting `MOVEFILE_REPLACE_EXISTING` for immutable files so collisions fail loudly rather than overwriting) with bounded exponential backoff retry (`25ms, 50ms, 100ms, 200ms, 400ms`) on `ERROR_SHARING_VIOLATION` / `ERROR_ACCESS_DENIED`.
   - **Android SAF:** Rename `<ulid>.erwin-partial` to `<ulid>.jsonl` via `DocumentsContract.renameDocument`. Because SAF cannot guarantee crash-durability or atomic rename on every storage provider, Erwin verifies the published file is readable and its `_segmentFooter` SHA-256 validates before marking it published.
   - **iOS:** Move staged file to final path inside `NSFileCoordinator` (`.forMoving` / `.forReplacing`) and verify read-back integrity. If a third-party File Provider rejects coordinated writes or fails read-back verification, Erwin pauses sync, preserves edits safely in private `local_journal/`, and displays an explicit unsupported-provider fallback prompt (recommending On My iPhone / Möbius Sync or manual bundle export/import).
6. **Commit Local Outbox Watermark:** Only after step 5 succeeds, mark the outbox segment as published in private `sync_state.json`.

**Reader-Side Integrity Enforcement:** Readers MUST verify the `_segmentFooter` (`opCount` + `sha256`) on every `.jsonl` segment (and `contentSha256` on snapshots) before ingesting. If a newly discovered segment is missing its footer (e.g., an in-flight non-atomic copy from an Android SAF or iOS File Provider), readers treat it as transient/incomplete and retry on subsequent scans; only after a stability grace window (mtime unchanged for e.g. 30 seconds) or on explicit byte corruption inside a framed file does Erwin route corrupt lines to `.erwin-quarantine/` (see §7).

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
     - If any record inside the conflict file reuses an existing `opId` with a **divergent payload hash**, NEVER silently overwrite the existing op; quarantine the divergent record into `.erwin-quarantine/` and surface a high-severity Integrity Anomaly alert.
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

Disjoint field patches are **NOT** safe to auto-merge when the fields form a coupled financial invariant (e.g., changing `amountMinorUnits` on Device A while changing `currency` on Device B would silently fabricate a monetary value neither user intended). Erwin defines four **atomic financial field groups**:

1. **Monetary Value Group:** `{ amountMinorUnits, currency }`
2. **Account / Transfer Routing Group:** `{ accountId, transferAccountId }`
3. **Category & Split Breakdown Group:** `{ categoryId, splits }`
4. **Budget Target Group:** `{ limitMinorUnits, currency, period, categoryId }`

When writing an op that mutates any field inside an atomic group, the writer includes the group's current values in `fields`. When two concurrent ops touch **any** field within the same atomic group (even disjoint keys inside that group) with differing resulting group states, Erwin treats them as a single **Class B conflict** on that group rather than auto-merging them.

### Class A — Deterministic Auto-Merge (Silent, Convergent)

All devices converge to the exact same state regardless of file arrival order (commutative, associative, idempotent):

1. **Distinct Entities:** Device A creates Transaction X (`ULID_X`), Device B creates Transaction Y (`ULID_Y`) -> both kept.
2. **Uncoupled Disjoint Field Edits:** Device A edits `notes` while Device B edits `cleared` status (fields outside any shared atomic financial group) -> field-level merge combines both changes cleanly.
3. **Convergent Identical Edits:** Both devices concurrently produce the exact same value for a field or atomic group -> merged with zero conflict.
4. **Low-Risk Metadata LWW:** Concurrent edits to non-financial metadata (`notes`, `tags` set union, `displayOrder`, `updatedAt`) resolve deterministically via total order on `(hlc.wallMs, hlc.counter, deviceId, opId)`.
5. **Tombstone Deletes (No Zombie Resurrection):** Deleting an entity emits an `opType: "delete"` tombstone (`deletedAt`, `deletedByOpId`). Any operation that is a strict causal ancestor of the delete (`op ∈ ancestors(delete)`) never resurrects a tombstoned entity.

### Class B — User-Visible Conflict Queue (Mandatory Review)

A Class B conflict is opened whenever two **concurrent** operations (`concurrent(A, B)`):
- Mutate any **atomic financial field group** (`{amountMinorUnits, currency}`, `{accountId, transferAccountId}`, `{categoryId, splits}`, `{limitMinorUnits, currency, period, categoryId}`) or sensitive scalar field (`transactionDate`, `openingBalanceMinorUnits`, `accountType`) to different values, OR
- Collide as a concurrent `delete` vs. `update` on the same financial record.

#### Stable Conflict IDs & Resolution Semantics

1. **Deterministic `conflictId`:** Computed identically on every device as:
   `conflictId = sha256(entityId + "|" + conflictDomain + "|" + sorted(contenderOpIds).join(","))`
   where `conflictDomain` identifies the atomic group/field or `"delete_vs_update"`.
2. **Persist Both Versions & Provisional Display:** All competing contender ops (field diffs, device labels, wall timestamps) are stored in `sync_conflicts` in `erwin_cache.gen-<N>.db` (and persisted in snapshots). The ledger remains usable by provisionally displaying the deterministic HLC tie-breaker winner **marked with a visible conflict badge**, alongside a persistent Conflict Banner (*"N sync conflicts require review"*).
3. **User Resolution Actions:** **Keep Mine**, **Keep Theirs**, **Keep Both** (duplicate competing transaction under a new ULID), or **Edit & Merge**.
4. **Scoped Resolution Operation (`opType: "resolve_conflict"`):**
   - Carries `baseOpIds` (containing all observed contender `opId`s), `resolvedContenderOpIds: ["<opId1>", "<opId2>", ...]`, `conflictId`, and `fields: { ...chosenFields }`.
   - **Supersedes ONLY Observed Contenders:** A resolution op resolves *only* the exact contender `opId`s listed in `resolvedContenderOpIds`; it never blindly clears unseen concurrent edits.
5. **Mandatory Resolution Edge Cases:**
   - **Out-of-Order Resolution Arrival (Before Parents):** If `resolve_conflict` arrives before one or more of its `baseOpIds`, it is held in `pending_causal_ops` until its parent contenders arrive, then applied deterministically—yielding identical state regardless of arrival order.
   - **Concurrent Conflicting Resolutions:** If Device A and Device B both resolve the same `conflictId` offline with *identical* chosen fields, they auto-converge. If they choose *different* financial values, neither resolution is a causal ancestor of the other, so Erwin deterministically supersedes the original contenders and opens a **new Class B conflict** whose contenders are `[resA.opId, resB.opId]` (with a new stable `conflictId`) for one final reconciliation.
   - **Third Late-Arriving Concurrent Edit:** If Device C made an offline edit `opC` concurrently with `[opA, opB]` and Device A resolved only `[opA, opB]` before seeing `opC`, then `opC ∉ resA.resolvedContenderOpIds` and `concurrent(resA, opC)` is true. `opC` is **never** silently swallowed; Erwin deterministically opens a new Class B conflict with contenders `[resA.opId, opC.opId]` so Device C's financial edit is preserved for review.

---

## 7. Visible Failure Recovery Flows

Erwin MUST surface every storage or sync failure as a typed error with a visible UI state and concrete recovery actions—never crashing silently or wiping local data.

| Failure Mode | Detection Signal | Local Data Behavior | Visible UI State & Recovery Actions |
|---|---|---|---|
| **1. OS Permission Revoked** (SAF URI revoked, macOS/iOS bookmark invalid, Flatpak portal reset) | `SecurityException`, `EACCES`, `EPERM`, or failed bookmark resolution | Pause sync; **keep local SQLite cache & private `local_journal/` readable & writable**; new user edits commit durably to `local_journal/` as pending outbox segments | Persistent status banner: *"Permission to sync folder was revoked."* Actions: **Re-authorize Folder** (re-opens OS picker and verifies `vaultId`), **Disconnect Sync (Keep Local Data)**, **Export Backup**. |
| **2. Sync Folder Missing / Unmounted or Vault Mismatch** (SD card ejected, folder renamed/deleted, or user rebinds to a different vault folder) | `ENOENT` / `DocumentFile.exists() == false`, OR `observedVaultId != pinnedVaultId` | Pause sync; **NEVER auto-recreate an empty folder as a wipe** and **NEVER import/mix records from a mismatched `vaultId`**; local edits continue safely in `local_journal/` | Status banner: *"Sync folder unavailable"* or blocking **"Vault Mismatch Detected"** screen. Actions: **Retry Connection**, **Locate Original Folder**, **Disconnect Sync (Keep Local Data)**, **Export Backup**. |
| **3. Corrupt JSONL Line or Malformed File** (truncated write from another tool, disk bit-rot, manual user edit, or divergent payload sharing an `opId`) | UTF-8 decode error, JSON syntax error, failed `_segmentFooter` checksum (after transient retry window), or `opId` payload-hash mismatch (only *after* confirming supported `formatVersion`/`minReaderVersion`) | Ingest valid verified records; **never abort the entire vault or silently drop bad lines**. Copy raw corrupt line + diagnostic metadata (`sourceFile`, `lineNumber`, `error`, `rawBase64`, `detectedAt`) to `.erwin-quarantine/<utc>-<file>-line<N>.quarantine.json` (or private local quarantine if sync dir is read-only) | Non-blocking warning badge: *"N corrupted sync records quarantined."* Actions: **Inspect Quarantined Records**, **Export Quarantine Log**, **Dismiss After Review**. |
| **4. Crash-Safe Manual Rebuild of Local SQLite Cache** (corrupt `erwin_cache.gen-<N>.db`, suspected index drift, user-triggered re-index) | `SQLITE_CORRUPT`, failed `PRAGMA quick_check`, or user taps **"Rebuild Local Cache"** | 1. Verify `vaultId` (if sync enabled & accessible).<br>2. Build fresh SQLite DB at `erwin_cache.gen-<N+1>.db` by loading private `local_journal/` plus (if sync enabled & accessible) verified snapshots as accelerators + all uncovered `ops/*/*.jsonl` in deterministic causal DAG order.<br>3. Run `PRAGMA integrity_check`, `PRAGMA wal_checkpoint(TRUNCATE)`, and close the build handle.<br>4. Acquire repository maintenance barrier to quiesce active SQLite readers/writers, run `PRAGMA wal_checkpoint(TRUNCATE)`, and close `erwin_cache.gen-<N>.db` (flushing `-wal`/`-shm` sidecars cleanly).<br>5. Atomically update `active_cache.json` (temp + `fsync` + atomic rename + dir `fsync`) to `erwin_cache.gen-<N+1>.db`.<br>6. Open `gen-<N+1>`, release barrier, and only *then* delete old `gen-<N>.db` (+ `-wal`/`-shm`).<br>7. Any crash before step 5 leaves `gen-<N>` active; any crash after step 5 boots cleanly on `gen-<N+1>`. | Progress sheet during rebuild; on completion displays verified record count, pending outbox count, & open conflict count; on failure displays typed error and preserves active cache intact. |
| **5. Emergency CSV / JSON Export** (always available, including with sync disabled, Read-Only Upgrade-Required mode, or Permission-Revoked mode) | User triggers **"Export Emergency Backup"** from Settings or any Error Recovery panel | Reads from active SQLite cache **and** private `local_journal/` (including any unpushed outbox edits). Zero network or sync-folder write permission required. | Exports (a) lossless canonical JSON backup (`erwin-backup-<date>.json`, preserving `_unknownFields`, `frontierOpIds`, and open conflicts) and (b) RFC 4180 CSV ledger (`erwin-transactions-<date>.csv`) via OS save/share sheet. |

---

## 8. Testable Invariants for Downstream Implementation (`#19`, `#21`)

Downstream builders implementing `#19` (Core Local Storage) and `#21` (Optional Sync Directory) MUST verify the following invariants with automated unit and integration tests:

| ID | Target | Invariant | Verification Test Strategy |
|---|---|---|---|
| **INV-01** | `#21` | **No Live SQLite Files in Sync Dir:** Enabling folder sync and performing CRUD operations never creates `*.db`, `*.db-wal`, `*.db-shm`, or `*.db-journal` inside the user-selected sync directory. | Integration test recursively lists all files in mock sync directory after writes/compaction and asserts zero SQLite filenames exist. |
| **INV-02** | `#19`, `#21` | **Integrity-Verified Atomic Publish Across Backends:** An injected crash/failure during publication leaves zero accepted half-written segments; POSIX backend `fsync`s before close, uses no-replace publish, and `fsync`s parent dirs; Android SAF same-directory `.erwin-partial` staging and missing-footer/bad-checksum segments are rejected cleanly by readers without partial ingestion; unsupported iOS File Provider write failure preserves edits in `local_journal/` and surfaces visible fallback. | Inject failures mid-stream and during rename on POSIX, Android SAF mock (same-dir `.erwin-partial`), and iOS provider mock; assert truncated/footerless segments are never partially applied and valid segments verify SHA-256 end-to-end. |
| **INV-03** | `#21` | **Syncthing Temp File Isolation:** Files matching `.syncthing.*.tmp`, `~syncthing~*.tmp`, `.erwin-tmp/*`, `*.erwin-partial`, `.DS_Store`, and `._*` are always ignored during directory scans without triggering quarantine or errors. | Seed mock sync directory with all ignored filename patterns containing garbage bytes; assert scanner produces zero errors and zero quarantined entries. |
| **INV-04** | `#21` | **Order-Independent Causal Replay & Out-of-Order Segment Delivery:** Replaying multi-device `ops/` segments in forward, reverse, random, duplicated, and **out-of-order segment ULID** orders (e.g., `01JFQ9...jsonl` arriving before `01JFQ8...jsonl`, and child ops arriving before `baseOpIds` parents via `pending_causal_ops`) produces byte-identical entity state, identical `frontierOpIds`, and identical conflict records without mutating remote `hlc`s. | Generate 50 multi-device ops across 3 simulated devices including child-before-parent and higher-ULID-before-lower-ULID arrivals; replay in 5 shuffled permutations plus duplicate re-ingestion; assert deep equality of final state, `_unknownFields`, and conflict list. |
| **INV-05** | `#21` | **Causal DAG Concurrency & Atomic Financial Field Groups:** Multi-step offline edits (Device A edits `notes` then `amount`, Device B edits `amount` independently; AND 3-device partial sync A/B/C where B observes C's `notes` edit at HLC 30 after A's `amount` edit at HLC 20) ALWAYS surface a Class B conflict; disjoint edits within an **atomic financial group** (`amountMinorUnits` on Device A + `currency` on Device B, or `categoryId` + `splits`) ALWAYS surface a Class B conflict; uncoupled disjoint edits (`notes` vs `cleared`) auto-merge cleanly. | Simulate both the 2-device multi-edit and 3-device A/B/C counterexamples across all arrival orders plus coupled `{amountMinorUnits, currency}` and `delete`-vs-`update` tests; assert exact Class A auto-merges vs Class B conflicts. |
| **INV-06** | `#21` | **Stable Conflict IDs & Resolution Edge Cases:** `conflictId` is deterministic across arrival orders; `resolve_conflict` arriving *before* its parent contenders waits in `pending_causal_ops` and converges cleanly; two peers resolving the same conflict differently offline deterministically open a new Class B conflict `[resA, resB]`; a 3rd late-arriving concurrent edit `opC` not in `resolvedContenderOpIds` is never swallowed and opens a new conflict `[resA, opC]`. | Execute unit/integration suite covering all four resolution scenarios across shuffled delivery orders and assert exact convergence and zero lost edits. |
| **INV-07** | `#21` | **Scoped `*.sync-conflict-*` Handling & Identity Collision Safety:** Preserved `*.sync-conflict-*` files are never silently deleted; repeated scans of a remote conflict copy (`ops/<peer>/...`) ingest unseen ops idempotently with **zero** local `deviceId` rotation and zero alert loops; a non-identical conflict under `ops/<localDeviceId>/` rotates `deviceId` **at most once per incident**; byte-identical duplicates are no-ops, while divergent payloads sharing an `opId` are quarantined with an Integrity Anomaly alert. | Seed remote conflict copy (scan 3x, assert local `deviceId` unchanged), local divergent conflict copy (scan 3x, assert exactly 1 rotation), byte-identical duplicate, and same-`opId` divergent payload (assert quarantine, no silent overwrite). |
| **INV-08** | `#19`, `#21` | **Forward-Compatibility Unknown Field Preservation:** A reader on `schemaVersion: 1` ingesting a backward-compatible `schemaVersion: 2` (`minReaderVersion: 1`) record containing unknown fields preserves those fields untouched across local edits, cache rebuilds, and snapshot serialization. | Ingest record with extra `"futureTag": "v2-only"`; edit `notes` on v1 client; rebuild cache from snapshot + ops; assert `"futureTag": "v2-only"` is retained verbatim. |
| **INV-09** | `#19`, `#21` | **Non-Regressing Version Floor & Pre-Decode `formatVersion` Gate:** Encountering `formatVersion > localMaxFormatVersion` OR `minReaderVersion > localMaxSchemaVersion` (in `manifest.json`, `versions/`, or record headers) halts sync into Read-Only Upgrade-Required mode **before** payload decoding (zero quarantine); delayed delivery of a newer `versions/` floor marker to a stale peer attempting to publish never regresses the vault floor. | Test both `formatVersion: 99` and `minReaderVersion: 99` (assert typed `UnsupportedSchemaVersionException` and 0 quarantined files); simulate delayed floor marker delivery while stale v2 peer attempts to publish and assert floor remains non-regressing and sync halts on discovery. |
| **INV-10** | `#21` | **Corrupt Line Quarantine Without Collateral Loss:** A verified-version `.jsonl` segment containing 2 valid lines and 1 corrupt/malformed line ingests valid records and moves only the corrupt line with metadata into `.erwin-quarantine/`. | Write mixed valid/corrupt `.jsonl` segment; run sync; assert valid entities persisted, 1 quarantine artifact created with line number & raw payload, and visible warning emitted. |
| **INV-11** | `#21` | **Missing Folder, Revoked Permission & `vaultId` Pinning Safety:** Removing the sync folder, returning `PermissionDenied`, or rebinding to a different valid vault folder (`observedVaultId != pinnedVaultId`) pauses sync, preserves 100% of local data (`local_journal/` + cache), never auto-recreates an empty wipe folder, never mixes foreign vault records, and surfaces typed recovery errors (`SyncFolderMissingException`, `SyncPermissionRevokedException`, `VaultMismatchException`). | Simulate `ENOENT`, `EACCES`, and rebind to a second valid vault directory with distinct `vaultId`; assert local state unchanged, zero foreign records imported, and exact typed exceptions emitted. |
| **INV-12** | `#19`, `#21` | **Durable Local Outbox & Crash-Safe Cache Rebuild/Swap:** Deleting the active SQLite cache and rebuilding reproduces exact accounts, transactions, `_unknownFields`, `frontierOpIds`, and open conflicts when (a) sync is **disabled** (from `local_journal/`), (b) sync permissions are **revoked with pending unpushed edits**, and (c) after **out-of-order segment delivery**; injecting a crash/failure between `gen-<N+1>` build, WAL checkpoint/quiesce, and `active_cache.json` pointer update never leaves Erwin without a valid active cache. | Run rebuild tests across sync-off, permission-revoked pending edits, out-of-order segments, and injected failures before/after `active_cache.json` atomic rename; assert exact state equivalence and zero unbootable cache state. |
| **INV-13** | `#19` | **Transactional Local Schema Migration & Rollback:** Upgrading local storage `v1 -> v2 -> v3` succeeds deterministically; injecting a failure in migration `v2 -> v3` rolls back cleanly to `v2` and surfaces a typed `StorageMigrationException`. | Run migration harness with passing multi-step upgrade and with injected mid-migration exception; assert version integrity and zero partial schema state. |
| **INV-14** | `#21` | **Default Mode & Web Fallback Isolation:** With no custom folder selected, Erwin operates 100% locally via `local_journal/` + SQLite cache with zero directory-permission prompts; on Web, continuous folder sync is cleanly disabled with manual bundle export/import available and no unsupported API crashes. | Unit/widget tests verifying default-off sync state and Web capability guard showing honest fallback UI. |
