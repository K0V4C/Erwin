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
2. **Non-Atomic Multi-Page B-Tree Writes:** A single SQLite transaction updates multiple non-contiguous 4 KB/16 KB pages (table B-tree leaves, index B-trees, freelist trunk pages, header change counter). Because Syncthing scans and replicates live files without SQLite lock awareness (capturing inconsistent mid-write files or mismatched WAL/main-DB pairs rather than merging concurrent SQLite edits block-by-block), the replicated database can contain torn pages and broken B-tree interior pointers.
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
│  ├── exclusions/<dev>/<ulid>.json<-- Vault-wide blocks│
│  ├── ops/<device-id>/<ulid>.jsonl<-- Authoritative    │
│  │                                   immutable log    │
│  └── snapshots/<device-id>/<ulid>.json (v1 Export/Inspection Only)│
└───────────────────────────────────────────────────────┘
```

---

## 2. 6-Platform Directory Access & Permission Matrix

### Platform Comparison Matrix

| Platform | Directory Picker API | Permission Persistence | Atomic Rename Semantics | Continuous Syncthing Support | Key Constraints & Gotchas |
|---|---|---|---|---|---|
| **Android** | SAF `Intent.ACTION_OPEN_DOCUMENT_TREE` | `ContentResolver.takePersistableUriPermission` (`READ \| WRITE`) | **No POSIX atomic no-replace or directory `fsync`** over generic SAF `DocumentsContract`; write/publish requires BOTH verified no-replace AND verified full durability-barrier equivalent | **Conditional** (Read / Browse-Import always supported; Writable Sync **only** on a provider guaranteeing BOTH race-safe no-replace AND durable file + newly-created ancestor-directory commit; unqualified SAF providers stay Browse/Import-Only with private local outbox + manual bundle transfer) | Scoped Storage blocks raw `/storage/emulated/0` paths; SAF forbids root & `Android/data` on API 30+; Binder IPC overhead; persisted URI cap (128 API 29 / 512 API 30+) |
| **iOS** | `UIDocumentPickerViewController` (`[.folder]`) / SwiftUI `.fileImporter` | Security-scoped URL + `.minimalBookmark` (`URL.bookmarkData`), resolved with `startAccessingSecurityScopedResource()` | APFS atomic no-replace + dir `fsync` inside local container (`On My iPhone`); third-party File Providers lack cross-writer no-replace fencing & durable dir barriers | **Conditional / Foreground** (Writable Sync on local APFS / Möbius Sync paths with POSIX no-replace + full durability barrier; unqualified third-party File Providers fall back to Browse/Import-Only + manual bundle transfer; no background daemon) | Strict App Sandbox; bookmarks can go stale; File Provider files may be evicted/unmaterialized; no background directory watchers |
| **macOS** | `NSOpenPanel` (`canChooseDirectories = true`) | Security-scoped bookmark (`options: .withSecurityScope`) + App Sandbox entitlements | POSIX `rename(2)` atomic on same APFS/HFS+ volume + `fsync` file & parent dir | **Full** (native Syncthing daemon on `~/Sync/...`) | Sandbox entitlements required (`user-selected.read-write`, `bookmarks.app-scope`); ignore `.DS_Store` & `._*` AppleDouble files |
| **Linux** | `xdg-desktop-portal` (`FileChooser`) / GTK/Qt native chooser | Plain UTF-8 path (or Flatpak Document Portal grant persisted under `/run/user/$UID/doc/`) | POSIX `rename(2)` atomic on same mount (`EXDEV` across mounts) + `fsync` file & parent dir | **Full** (native Syncthing daemon) | `.erwin-tmp/` must reside inside sync dir (never `/tmp`); Flatpak portal permissions can be revoked externally |
| **Windows** | Win32 `IFileOpenDialog` (`FOS_PICKFOLDERS`) | UTF-16/UTF-8 path string (support `\\?\` extended paths) | `FlushFileBuffers` + `MoveFileExW` (`MOVEFILE_WRITE_THROUGH`); **fails if target handle open** | **Full** (native Syncthing daemon) | Windows Defender & Syncthing scanners hold transient read locks (`ERROR_SHARING_VIOLATION` / `ERROR_ACCESS_DENIED`); requires bounded retry + unique filenames |
| **Web** | **Unsupported for continuous sync** (`<input type="file">` / download for manual export/import) | None across sessions (origin-scoped IndexedDB/OPFS only for local data) | N/A (no host filesystem access) | **Unsupported** (honest UI disclosure + manual snapshot export/import) | `showDirectoryPicker()` is non-standard (Chromium-only), drops grants across restarts, and lacks `fsync`/atomic rename guarantees |

### Detailed Platform Rules

#### 2.1 Android
- **Scoped Storage Reality (API 29+):** Direct `java.io.File` access to shared external storage is prohibited. Requesting `MANAGE_EXTERNAL_STORAGE` is forbidden for Erwin because Google Play restricts it to file managers and backup utilities.
- **Required Flow:** Launch `Intent.ACTION_OPEN_DOCUMENT_TREE`. On result, immediately call `ContentResolver.takePersistableUriPermission(treeUri, FLAG_GRANT_READ_URI_PERMISSION | FLAG_GRANT_WRITE_URI_PERMISSION)` and store `treeUri.toString()` in private `sync_state.json`.
- **Forbidden Roots:** Android 11+ (API 30+) prevents SAF from selecting the root of primary storage (`/storage/emulated/0`), `Download/`, or `Android/data/`. Onboarding copy must instruct users to select a dedicated subfolder (e.g., `Documents/ErwinSync` or `ErwinSync`).
- **I/O, Rename & Conditional Write Qualification Constraints:** `DocumentsContract` does not expose a POSIX `O_CREAT|O_EXCL` / `RENAME_NOREPLACE` primitive or a verifiable file + parent-directory durability barrier, and may silently rewrite collisions to `file (1).jsonl`. Unique per-device ULID filenames reduce collisions but are **not** by themselves a substitute for either a race-safe no-replace guarantee or a full durability barrier across all immutable targets (`manifest.json`, `versions/`, `exclusions/`, `ops/`, `snapshots/`), and **a pre-existing `manifest.json` created on a desktop peer does NOT qualify an Android SAF provider to publish later operation segments or markers**. Therefore, Android onboarding and Sync Status explicitly distinguish two modes:
  - **Writable Sync Mode (Qualified Provider Only):** Enabled **only** when the selected provider/backend guarantees **BOTH** (1) race-safe no-replace publication for immutable targets **AND** (2) a verified backend equivalent of the full bottom-up durability barrier (durable file data + durable containing/newly-created ancestor directory entries — never conditional `FileDescriptor.sync()` or digest read-back alone); Erwin batches operations into multi-record `.jsonl` segments (flushing on debounce or app pause) to minimize Binder IPC overhead.
  - **Browse / Import-Only Mode (Default for Unqualified SAF Providers):** Erwin safely reads and imports verified remote segments from the selected folder into private `accepted_remote_log/` and SQLite cache, **emits zero shared mutations (zero creates, writes, renames, shared `.erwin-quarantine/` copies, or shared temp-file deletions)** in the SAF folder, routes all corrupt-input quarantine copies and diagnostics strictly to OS-private `private_quarantine/`, keeps all local edits durably queued in private `local_journal/`, and surfaces explicit **Manual Bundle Export/Import** (`.erwin-bundle.json`) in onboarding and Sync Status (`INV-02`, `INV-10`).

#### 2.2 iOS
- **App Sandbox & Security-Scoped Access:** iOS enforces strict sandboxing. Directory selection uses `UIDocumentPickerViewController(forOpeningContentTypes: [.folder])`.
- **Persistence:** Immediately generate bookmark data via `url.bookmarkData(options: .minimalBookmark, includingResourceValuesForKeys: nil, relativeTo: nil)` (note: `.withSecurityScope` is macOS-only). On subsequent launches, resolve via `URL(resolvingBookmarkData:options:relativeTo:bookmarkDataIsStale:)`. If `bookmarkDataIsStale == true`, regenerate and persist the refreshed bookmark. Every file access cycle MUST bracket operations in `url.startAccessingSecurityScopedResource()` and `defer { url.stopAccessingSecurityScopedResource() }`.
- **Syncthing & File Provider Realities (Conditional Write Qualification):** iOS does not permit persistent background Syncthing daemons. Users typically sync via local APFS folders (e.g., On My iPhone / Möbius Sync) or third-party File Providers (Nextcloud, iCloud Drive). Erwin MUST wrap reads and writes in `NSFileCoordinator`, trigger download of evicted/unmaterialized items when needed, and run sync scans on app foreground/resume and manual pull-to-sync rather than relying on background filesystem watchers. Because `NSFileCoordinator` alone cannot fence non-cooperating external sync writers or guarantee parent-directory durability on arbitrary third-party File Providers, Writable Sync is enabled **only** on local APFS / backends guaranteeing **BOTH** race-safe no-replace **AND** a verified full durability-barrier equivalent; unqualified third-party File Providers operate strictly in **Browse / Import-Only Mode** (zero shared creates, writes, renames, shared quarantine copies, or shared temp deletions even if a valid `manifest.json` already exists; all diagnostics/quarantine go strictly to OS-private `private_quarantine/`, local edits stay queued privately in `local_journal/`, and manual bundle transfer is offered).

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

- **Crash-Safe Private Log Commits & Recursive Ancestor-Directory Durability Barrier (`local_journal/`, `accepted_remote_log/`, `private_quarantine/`):** Before acknowledging any local write to the UI or projecting any accepted remote segment / divergent-`opId` block into `erwin_cache.gen-<N>.db`, Erwin MUST durably commit the newly created private file: write to a private temp file in the same private directory, call `fsync(fd)` (POSIX) or `FlushFileBuffers` (Windows) before closing, atomically rename into place, **and execute a bottom-up directory durability barrier**: `fsync()` the immediate containing directory **AND every newly created ancestor directory upward up to a known-durable ancestor** (e.g., `<app-private-storage>/`, so first-use creation of `accepted_remote_log/<remote-device-id>/`, `local_journal/`, or `private_quarantine/` flushes both `<remote-device-id>/` and its parent `accepted_remote_log/` entry) on POSIX, or the platform-equivalent durable barrier on Windows/mobile, before acknowledging writes or projecting a private commit (`INV-12`).
- **Private Durable Local Outbox (`local_journal/`) & Crash-Safe One-Way Initial Vault Enrollment:** Every local user edit MUST be durably committed to `local_journal/` **before** Erwin acknowledges success to the user, and then projected into the active SQLite cache. Before folder sync is ever enabled, local edits are committed with `vaultId: null` (local-only mode) using normal ULID `entityId`s, `opId`s, and `baseOpIds`. When the user enables sync for the first time — either creating a new vault (`newVaultId`) or joining an existing vault (`existingVaultId` verified from `manifest.json`) — Erwin performs a **durable, one-way, idempotent Initial Vault Enrollment** commit in private `sync_state.json` (recording `pinnedVaultId` and `enrolledNullVaultHistory = true` crash-safely before publishing any enrolled segment):
  - **Canonical Normalization Before Replay, Payload Hashing & Publication:** Immutable `local_journal/` files on disk are **never** rewritten in place; instead, Erwin deterministically normalizes eligible pre-enrollment `vaultId: null` records in `local_journal/` to `pinnedVaultId` **in memory BEFORE** causal replay, `opId` canonical payload-hash comparison, and outbound `ops/<localDeviceId>/` publication (preserving exact `entityId`s, `opId`s, `hlc`s, and `baseOpIds`). Because both the local `local_journal/` copy and the device's own published `ops/<localDeviceId>/` segment normalize to the **exact same canonical payload hash** under `pinnedVaultId`, re-scanning the device's own published files or rebuilding from private + shared logs deduplicates cleanly with **zero** false divergent-`opId` anomaly.
  - **Strict Boundary vs. Rebind:** This one-way enrollment applies **strictly** to unpaired `vaultId: null` local-only history; once `pinnedVaultId` is non-null, Erwin MUST **never** relabel or adopt vault-pinned ops or `accepted_remote_log/` history into a different `vaultId` (`INV-11`).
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
  .erwin-quarantine/                               # Preserved corrupt/anomalous records (Writable Sync only; never auto-deleted)
    <utc-compact>-<source-file>-line<N>.quarantine.json
  exclusions/                                      # Immutable vault-wide exclusion markers (all peers enforce before projection)
    <device-id-A>/
      01JFQ9B2C4D6E8F0G2H4J6K8M0.json
  ops/
    <device-id-A>/
      01JFQ8K2M7A9X4V3N2P6R8T0WZ.jsonl             # Immutable append-only operation segment (authoritative)
      01JFQ9A1B3C5D7E9F1G3H5J7K9.jsonl
    <device-id-B>/
      01JFQ8M9P1Q3R5S7T9V1W3X5Y7.jsonl
  snapshots/
    <device-id-A>/
      01JFQ9Z0A2B4C6D8E0F2G4H6J8.json              # Immutable periodic snapshot (v1 export/inspection artifact only)
```

### 3.3 Why Per-Device Immutable Subdirectories Prevent Write-Write Races

- **Single-Writer Ownership:** Device A is the **sole writer** to `ops/<device-id-A>/`, `exclusions/<device-id-A>/`, and `snapshots/<device-id-A>/`, and writes only its own device-suffixed files under `versions/`. Device B only reads Device A's files and writes exclusively to `ops/<device-id-B>/`, `exclusions/<device-id-B>/`, `snapshots/<device-id-B>/`, and its own `versions/` markers.
- **Immutable Segment Files:** Once a `.jsonl` or `.json` file is published out of `.erwin-tmp/` into `ops/<device-id>/`, `exclusions/<device-id>/`, `snapshots/<device-id>/`, or `versions/`, it is **never modified again**. New local mutations produce a new `<ulid>.jsonl` segment.
- **Immutable `manifest.json`:** Written once when a vault is initialized (`vaultId`, initial version floor) and never overwritten on subsequent schema upgrades (which append immutable markers under `versions/` instead).
- **Authoritative Log & No Pruning in v1:** In v1, pruning or deleting historical `ops/` segments is **strictly forbidden**. The immutable append-only `ops/` log (together with private `local_journal/` and `accepted_remote_log/`) is the sole authoritative source of truth. In v1, full authoritative replay is mandatory and `snapshots/` are strictly verified export/inspection artifacts (never loaded as a replay shortcut).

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

#### `exclusions/<device-id>/<ulid>.json` (Immutable Vault-Wide Exclusion Marker — Integrity-Framed)
```json
{
  "formatVersion": 1,
  "schemaVersion": 1,
  "minReaderVersion": 1,
  "vaultId": "01JFQ9NEWVAULT000000000000",
  "exclusionId": "01JFQ9B2C4D6E8F0G2H4J6K8M0",
  "deviceId": "3f8a9c12-4b7d-4e21-9c11-8a2b3c4d5e6f",
  "declaredAt": "2026-12-12T12:15:00.000Z",
  "excludedOpIds": ["01JFQ8K2M7A9X4V3N2P6R8T0WZ"],
  "reason": "divergent_opid_quarantine_from_vault_migration",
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

#### `snapshots/<device-id>/<ulid>.json` (Hash-Verified Export/Inspection Artifact — v1 Export-Only)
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

- **Mandatory Full Authoritative Replay in v1 (Snapshots Are Export/Inspection Artifacts Only):** Because Syncthing delivers segments concurrently and out of order, `erwin_cache.gen-<N>.db` tracks applied segments via `ingested_segments(deviceId, segmentName, sha256)` (never a scalar ULID watermark per device). Furthermore, snapshots serialize materialized `frontierOpIds`, `_unknownFields`, `tombstones`, and open conflicts — **not** full interior `entity_op_parents` or per-domain provenance — and a writer's live materialized state can include applied ops from a mixed segment that also contains another op waiting in `pending_causal_ops` (which, if loaded as a rebuild shortcut by a peer before that segment arrives, would expose unreceived ops absent from the peer's authoritative log!). Therefore:
  - **v1 Non-Negotiable Rule:** **Full authoritative replay of `local_journal/` + `accepted_remote_log/` + verified `ops/*/*.jsonl` + durable vault exclusions (`exclusions/*/*.json`) + `private_quarantine/` block records is MANDATORY for all cache builds and rebuilds in v1.**
  - **Role of `snapshots/<device-id>/<ulid>.json` in v1:** Periodic `snapshots/` files are **strictly verified portable export, backup, and human-inspection artifacts** (hash-verified via `contentSha256` and recording `coveredSegments` of causally closed segments for auditability); Erwin MUST **never** load a snapshot as a replay shortcut or expose snapshot entities absent from the local/synced authoritative `ops/` log (`INV-04`, `INV-12`). *(Any post-v1 snapshot replay accelerator is explicitly deferred and would require projecting strictly a causally closed `coveredSegments` set together with complete interior causal/per-domain replay state.)*
  - **Validated, Unblocked Transitive Causal Closure Gate (Missing vs. Invalid/Quarantined Ancestry):** Presence of a direct parent `opId` on disk in raw logs or `pending_causal_ops` is **NOT** sufficient to apply a descendant op. An operation `op` is eligible to apply **if and only if every direct parent in `baseOpIds` is already validated, unblocked, and applied** — meaning `op`'s entire **transitive causal closure** is validated, unblocked, and applied:
    - **Missing Transitive Ancestry (`pending_causal_ops`):** If any direct parent is absent from the authoritative on-disk log **or is itself still pending in `pending_causal_ops`** (e.g., in a chain `A → B → C`, when `B` and `C` arrive before `A`, `B` is buffered awaiting `A`, so `C` MUST ALSO be buffered in `pending_causal_ops` even though `B` is already present on disk), hold `op` and all of its descendants in `pending_causal_ops` without projecting any of them until all missing transitive ancestors arrive and validate.
    - **Invalid, Quarantined, or Excluded Ancestry (`blocked_causal_ops`):** If any transitive ancestor failed structural/semantic validation, was quarantined due to a divergent `opId`, or is excluded by a durable vault-level exclusion marker (`exclusions/*/*.json`), **do NOT silently buffer descendants forever as "waiting for sync"**; classify `op` and all of its transitive descendants deterministically as `blocked_by_invalid_or_quarantined_ancestor`, never project them, and surface a visible diagnostic notice.
    - This guarantees **byte-identical** state across every arrival order (including rebuilding while `A` is absent in `A → B → C` and then delivering `A`, or when a snapshot arrives before a mixed applied/pending segment; `INV-04`, `INV-06`, `INV-12`).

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

**Stable Version-Independent Envelope Header:** Every authoritative sync file (`manifest.json`, `versions/*.json`, `exclusions/*/*.json`, `snapshots/*.json`, and every JSONL record + `_segmentFooter` in `ops/*.jsonl`) MUST begin with a permanently stable top-level UTF-8 JSON header containing integer `formatVersion`, integer `minReaderVersion`, and string `vaultId`. All future Erwin format versions MUST preserve these top-level JSON fields so older clients can inspect them deterministically without understanding any newer payload format.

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
- **Consistent Cutover, Destination-Wide Quarantine Exclusion & Crash-Safe Late Old-Vault Edit Recovery:**
  - **Consistent Initial Cutover (Including Unpublished Private Outbox & Destination-Wide Quarantine Exclusions):** During breaking-upgrade migration from `oldVaultId` to `newVaultId`, the migrating device MUST migrate a consistent cutover spanning **both** all verified shared segments in the old sync folder **and** all acknowledged unpublished old-vault ops still in private `local_journal/` (plus `accepted_remote_log/`) together with their causal ancestors — never dropping an acknowledged unpublished edit that has not yet been flushed to the old sync folder. **Crucial cross-peer integrity rule (never private-only carry-over):** Recording a block solely in the migrating device's `private_quarantine/` is **insufficient**, because a second fresh peer replaying only the new shared vault could still project an accepted variant and its dependents. Therefore, Erwin MUST inspect old-vault `private_quarantine/` block/resolution records **before** migrating ops and enforce a **destination-wide durable exclusion**: either **halt cutover / late import** of any known blocked history until the user resolves it, **or** omit the blocked `opId` and its causal dependents from migrated output **and** publish an immutable, integrity-framed vault-wide exclusion marker (`exclusions/<device-id>/<ulid>.json`, containing `formatVersion`, `minReaderVersion`, `vaultId`, `excludedOpIds`, `reason`, and `contentSha256`) into the destination shared vault (which every destination reader — including a fresh second installation reading only the new shared vault — durably mirrors and enforces before projecting state; `INV-09`).
  - **Deterministic ID Preservation & Atomic/Ordered Provenance Commit:** Transformed ops retain their exact original `entityId`s, `opId`s, `baseOpIds`, and `resolvedContenderOpIds` inside `newVaultId` (or apply a deterministic persisted `oldOpId -> newOpId` map uniformly across every `opId`, `baseOpIds`, `resolvedContenderOpIds`, and `excludedOpIds` reference). For both initial cutover and late imports, Erwin MUST durably commit the transformed destination ops (and any required destination vault-wide `exclusions/<device-id>/<ulid>.json` marker + private quarantine record) into `newVaultId` **before** recording source provenance (`migratedSourceSegments` `(deviceId, segmentName, sha256)` and `migratedLocalJournalIds` in private `sync_state.json`) — or commit both atomically. If Erwin crashes *between* durable import and provenance commit, retrying runs the exact same deterministic transformation and IDs and deduplicates idempotently with zero data loss or duplication.
  - **Timestamp-Independent Late Old-Vault Edit Recovery & Crash-Safe Cross-Peer Invalidation of Already-Migrated History:** The user-triggered **"Import Late Old-Vault Edits"** action scans the old vault for **any verified unseen segment** whose `(deviceId, segmentName, sha256)` is not in `migratedSourceSegments` — **regardless of wall or HLC timestamp** (recovering offline pre-cutover edits delivered late!). If the late scan encounters a known blocked `opId` or **discovers a new divergent-`opId` conflict affecting an `opId` that was already migrated into `newVaultId`** (or any causal ancestor of migrated ops), Erwin MUST halt importing that blocked lineage and **atomically commit BOTH the private `private_quarantine/` block record AND a durable, idempotent `pending_exclusion_publishes` task** (specifying the exact deterministic target `exclusions/<device-id>/<ulid>.json`, canonical payload bytes, and `contentSha256`) in private storage **before** returning or mutating projections. Because the exclusion-publish task is durably committed alongside the private block (before §5.1 runs), a crash before §5.1 writes to the destination vault NEVER strands the invalidation as a private-only block: on every subsequent app restart and sync tick (without requiring the user to re-run the manual late-import action!), Erwin automatically resumes any pending `pending_exclusion_publishes` task as soon as the destination vault is writable, surfaces a persistent **"Pending Cross-Peer Invalidation"** status banner until §5.1 step 6 confirms durable publication, and clears the task only after the backend durability barrier succeeds. When other destination peers sync or rebuild from `newVaultId`, ingesting that durable `exclusions/` marker deterministically **invalidates and excludes the already-migrated `opId` and all of its causal dependents** from their projections (recomputing affected entities and surfacing a high-severity Integrity Anomaly alert) so blocked history can never remain projected or be resurrected on any peer. Otherwise, because migrated ancestor `opId`s are preserved/mapped deterministically, clean late-arriving old-vault ops resolve their causal parents instead of stranding in `pending_causal_ops`, upcast deterministically into `newVaultId`, route conflicting financial edits through the standard Class B Conflict Queue, and commit updated `migratedSourceSegments` only after durable import (`INV-09`).

### Non-Negotiable Migration Rules

1. **No In-Place Rewriting of Historical `ops/`:** Historical segments are immutable; older schema records are always upcasted deterministically at read/replay time.
2. **No Silent Field Stripping:** Unknown JSON properties on backward-compatible records must round-trip intact through local cache and snapshots.
3. **No Silent Downgrade or Floor Regression:** An older app must never overwrite `manifest.json` or delete/overwrite `versions/` markers.

---

## 5. Atomic Write Protocol & Syncthing File Handling

### 5.1 Integrity-Verified Atomic Publish Sequence (All Authoritative Files)

Because Android SAF (`DocumentsContract.renameDocument`) and arbitrary third-party iOS File Providers **cannot guarantee POSIX-grade atomic crash-durable rename + directory `fsync`**, Erwin enforces a **two-layer safety protocol**: OS-native no-clobber atomic publication wherever supported **plus** mandatory integrity framing and exact-name read-back verification enforced for **every authoritative sync file** (`manifest.json` bootstrap, `versions/*.json` floor markers, `exclusions/<device-id>/*.json` vault-wide exclusion markers, `ops/<device-id>/*.jsonl` segments, and `snapshots/<device-id>/*.json`).

Every outbound write to the sync directory MUST follow this sequence (and is strictly gated on verified **Writable Sync Mode** — **Browse / Import-Only Mode** MUST emit zero shared creates, writes, renames, quarantine copies, or deletions):

1. **Verify Writable Sync Mode, `vaultId`, Floor & Persist Durable Publish Intent:** Confirm the folder is qualified for **Writable Sync Mode** (aborting with zero shared mutations if in Browse/Import-Only or Read-Only Upgrade-Required mode). Before attempting to publish **any** immutable sync file (`manifest.json` bootstrap, `versions/*.json`, `exclusions/<device-id>/*.json`, `ops/<device-id>/*.jsonl`, or `snapshots/<device-id>/*.json`), durably record the exact intended target path and payload bytes/SHA-256 in private `sync_state.json` (outbox/bootstrap publish intent). For vault bootstrap (`manifest.json`), confirm no *foreign* `manifest.json` already exists in the chosen folder (if a `manifest.json` already exists, apply step 6's interrupted-publish check: match against our persisted bootstrap intent SHA-256, failing closed and preserving the existing file untouched if divergent!). For all subsequent writes, confirm `manifest.json` matches the pinned `vaultId` in `sync_state.json` and no `versions/` marker exceeds local max supported versions.
2. **Serialize & Integrity-Frame in Memory:** Encode complete UTF-8 JSON/JSONL payload in memory (every JSONL line terminated with `\n`). For `ops/*.jsonl`, compute SHA-256 over the operation lines and append the mandatory `_segmentFooter` (`opCount` + `sha256`). For `manifest.json`, `versions/*.json`, `exclusions/*/*.json`, and `snapshots/*.json`, embed `contentSha256` over the canonical JSON body excluding `contentSha256`.
3. **Choose Immutable Exact Target Path:** Use exact target path `manifest.json` (bootstrap only), `versions/f<F>-s<S>-m<M>-<deviceId>.json`, `exclusions/<device-id>/<ulid>.json`, `ops/<device-id>/<ulid>.jsonl`, or `snapshots/<device-id>/<ulid>.json`.
4. **Write, Flush & `fsync` Staging File:**
   - **Linux / macOS / Windows:** Create `<sync-dir>/.erwin-tmp/<target>.<device-id>.tmp` (same filesystem/mount as destination to prevent cross-device `EXDEV` copies), write all bytes, invoke `fsync(fd)` (POSIX) or `FlushFileBuffers` (Windows) **before** closing the handle, then close.
   - **Android SAF (Qualified Writable Providers Only):** Create `<target>.erwin-partial` directly inside the target directory (`<sync-dir>/`, `versions/`, `exclusions/<device-id>/`, `ops/<device-id>/`, or `snapshots/<device-id>/`) because `DocumentsContract` does not support atomic cross-directory moves across arbitrary providers. Write all bytes, invoke the provider's verified durable file-commit barrier (never a best-effort/conditional no-op), and close the `OutputStream`.
   - **iOS (Qualified Writable Backends Only):** Stage inside `<sync-dir>/.erwin-tmp/<target>.<device-id>.tmp` within `startAccessingSecurityScopedResource()` and `NSFileCoordinator.coordinate(writingItemAt:options:.forReplacing)`, flushing and `fsync`ing before close.
5. **Dual Backend Qualification Prerequisite (No-Replace + Full Durability Barrier), Recursive Ancestor-Directory Durability Barrier & Read-Back Verification:**
   - **Mandatory Dual Backend Prerequisite (Neither Digest Read-Back Nor No-Replace Alone Is Sufficient):** Read-back SHA-256 verification alone cannot detect a TOCTOU clobber where a replacing rename overwrote a competing `manifest.json` with our bytes, **and** a no-replace primitive without durable file + parent-directory persistence still cannot complete step 6's first-use durability guarantee (so a matching digest on restart or conditional flush does NOT prove durability!). Therefore, before Erwin enables **Writable Sync Mode** on **any** backend, that backend MUST guarantee **BOTH**: (a) a race-safe no-replace primitive/guarantee for all immutable targets **AND** (b) a verified backend equivalent of the full bottom-up durability barrier (durable file data + durable containing directory + durable newly-created ancestor directory entries up to the known-durable sync root). Post-publish exact-name + intended-SHA-256 read-back is strictly an **additional** verification layer, never a replacement for either prerequisite.
   - **Linux / macOS (POSIX):** Publish using an atomic **no-replace** primitive (`link(src, dst)` + `unlink(src)`, or `renameat2(..., RENAME_NOREPLACE)` where available) so an existing immutable target (including `manifest.json`) can never be silently clobbered. Follow with a **bottom-up directory durability barrier**: `fsync()` the immediate destination directory (e.g., `ops/<device-id>/`), **every newly created ancestor directory upward up to the known-durable sync root** (e.g., `ops/` and `<sync-dir>/` on first publication when `ops/` or `ops/<device-id>/` was newly created, because `fsync(ops/<device-id>)` alone does NOT flush the `<device-id>` entry inside `ops/`!), and `.erwin-tmp/`.
   - **Windows:** Call `MoveFileExW(src, dst, MOVEFILE_WRITE_THROUGH)` (omitting `MOVEFILE_REPLACE_EXISTING` for immutable files so collisions fail loudly rather than overwriting) with bounded exponential backoff retry (`25ms, 50ms, 100ms, 200ms, 400ms`) on `ERROR_SHARING_VIOLATION` / `ERROR_ACCESS_DENIED`, flushing any newly created parent directory chain as supported by the filesystem.
   - **Android SAF & Third-Party iOS File Providers (Conditional Write Qualification):** Because generic `DocumentsContract` lacks **both** a race-safe `O_CREAT|O_EXCL` / `RENAME_NOREPLACE` primitive **and** a verifiable file + newly-created parent-directory durability barrier, and `NSFileCoordinator` alone cannot fence non-cooperating external sync writers or guarantee directory durability on arbitrary third-party iOS File Providers, Erwin **MUST NOT** enable writing/publishing of **any** immutable target (`manifest.json`, `versions/`, `exclusions/`, `ops/`, `snapshots/`) — or **any** shared mutation (including shared `.erwin-quarantine/` copies or shared temp cleanup) — on **any** provider lacking **BOTH** a verified no-replace guarantee **AND** a verified full durability-barrier equivalent (including a no-replace SAF backend that cannot durably commit a newly created parent directory!), **even if a valid `manifest.json` was already created by a desktop peer**. Unqualified SAF or third-party iOS providers operate strictly in **Browse / Import-Only Mode** (safe read/import of verified remote segments, zero shared creates/writes/deletes, all diagnostics & quarantine copies stored strictly in private `private_quarantine/`, all local edits preserved privately in `local_journal/`, and explicit manual `.erwin-bundle.json` export/import offered in onboarding and Sync Status). On qualified providers where Writable Sync is enabled (e.g., local APFS / On My iPhone POSIX no-replace + dir `fsync`, or a backend documenting BOTH race-safe no-replace AND full file + ancestor-dir durability), Erwin additionally verifies post-publish that the exact target display name exists (no `file (1)` suffix) **and** reads back the bytes against the exact **intended** payload SHA-256.
6. **Commit Local Publish Watermark & Durability-Verified Interrupted-Publish Recovery (All Immutable Files Including First-Use Directories & Bootstrap):** Only after step 5 **including its full bottom-up backend durability barrier** (`fsync` of target file, immediate destination directory, **every newly created ancestor directory up to the known-durable sync root**, and `.erwin-tmp/`, or platform-equivalent flush) succeeds, durably clear the pending publish intent and advance the published watermark (or bootstrap completion flag) in private `sync_state.json`. **Restart recovery if Erwin crashes between step 5 and step 6 (applies uniformly to `manifest.json` bootstrap, `versions/`, `exclusions/`, `ops/`, and `snapshots/`):** on restart, when retrying any persisted pending publish intent whose exact target path already exists in the sync directory, Erwin inspects the existing target file:
   - If the existing target file's verified SHA-256 matches the persisted publish intent's **intended** SHA-256, remember that a visible target file after a crash is **not** proof the file entry or any newly created ancestor directory link (`ops/<device-id>` in `ops/`, `ops/` in `<sync-dir>/`) reached durable storage. Therefore, Erwin MUST **first complete the full bottom-up backend durability barrier** (sync the target file, immediate destination directory, every ancestor directory link up to the known-durable sync root, and `.erwin-tmp/`, and remove any leftover staging file) **before** clearing the pending publish intent and idempotently committing the private `sync_state.json` watermark / bootstrap completion.
   - If the existing target file has a **divergent** SHA-256 (or corrupt frame), **preserve it untouched** (never overwrite), halt publishing for that target with a high-severity Publish Collision anomaly, and keep local history intact in `local_journal/` (`INV-02`).

**Reader-Side Integrity Enforcement (Frame Corruption vs. Verified-Frame Record Errors — Strictly Mode-Guarded):**
Readers MUST verify the integrity frame (`_segmentFooter` `opCount` + `sha256` on `.jsonl` segments; `contentSha256` on `manifest.json`, `versions/*.json`, `exclusions/*/*.json`, and `snapshots/*.json`) **before** ingesting any payload records, separating two strictly distinct failure outcomes — **and strictly guarding every shared `.erwin-quarantine/` write on verified Writable Sync Mode**:

1. **Missing, Truncated, or Checksum-Mismatched Frame (Whole-File Rejection — `INV-02`):** If a newly discovered file is missing its footer/checksum, treat it as a transient in-flight copy and retry on subsequent scans. If the frame remains missing after a stability grace window (e.g., mtime unchanged for 30 seconds) **or** its computed SHA-256 / `opCount` mismatches the footer/header, **reject the ENTIRE segment/file as a whole (ingesting ZERO lines from it)**, persist the raw file + diagnostic metadata durably in OS-private `private_quarantine/` (and **only in verified Writable Sync Mode** mirror a copy into shared `.erwin-quarantine/`; in **Browse / Import-Only Mode**, perform **zero** writes to the shared directory), and surface a high-severity Segment Integrity warning. A damaged frame is never partially ingested.
2. **Verified Frame Containing a Semantically Invalid Record (Per-Record Isolation — `INV-10`):** Only when the segment's `_segmentFooter` (`opCount` + `sha256`) **passes verification cleanly** (proving the bytes were not truncated or corrupted in transit) and its version-independent header is supported, Erwin parses each record line. If an individual record inside that verified segment is semantically invalid (e.g., missing required `currency`, malformed ULID, invalid `opType`, or violated domain constraint), Erwin ingests all valid records in the verified segment and isolates **only** the semantically invalid record line + metadata into OS-private `private_quarantine/` (mirroring to shared `.erwin-quarantine/` **only in verified Writable Sync Mode**, never in Browse/Import-Only Mode) with a visible warning.

### 5.2 Orphan Temp Cleanup (Writable Sync Mode Only)

On startup — **and ONLY when the sync folder is verified in Writable Sync Mode** — Erwin removes files inside `.erwin-tmp/` (and `*.erwin-partial` on qualified writable Android SAF providers) **strictly belonging to its own `deviceId`** whose mtime is older than 5 minutes. Erwin MUST NEVER delete temp files belonging to other devices, and in **Browse / Import-Only Mode** (or Read-Only Upgrade-Required Mode) Erwin MUST **skip shared temp cleanup entirely** (performing zero shared creates, writes, or deletes, even on stale own temp files; `INV-02`, `INV-10`).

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
     - If any record inside the conflict file reuses an existing `opId` with a **divergent payload hash**, NEVER silently keep whichever variant arrived first (which would leave peers that ingest the variants in opposite orders with divergent financial state). Instead, **before mutating or invalidating any SQLite projection**, durably persist **both** variants in private `private_quarantine/` (mirroring a user-inspectable copy into shared `<sync-dir>/.erwin-quarantine/` **only when verified in Writable Sync Mode**; zero shared writes in Browse/Import-Only Mode) and persist the durable block/resolution record in private storage (`sync_state.json` / private anomaly log), mark `opId` as **ambiguous/blocked**, block that `opId` and all of its transitive causal dependents from ledger projection until explicitly resolved by the user, invalidate/recompute any already-projected entity state that previously applied either variant, and surface a high-severity Integrity Anomaly alert. Because both variants and the block record are committed durably in private storage, a later permission revocation followed by cache deletion and rebuild still preserves the block and **never** resurrects the first variant or its dependents (`INV-07`, `INV-12`).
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

- **Validated, Unblocked Transitive Causal Closure & Pending Causal Buffer (Missing vs. Invalid/Quarantined Ancestry):** Because Syncthing delivers segments out of order, an operation may arrive before one or more of its transitive causal ancestors. Presence of a direct parent `opId` on disk (e.g., inside `pending_causal_ops`) does **not** make a descendant eligible to apply: an operation `op` is eligible to apply **if and only if every direct parent in `op.baseOpIds` is already validated, unblocked, and applied** (guaranteeing a complete, validated, unblocked transitive causal closure):
  - **Missing Transitive Ancestry (`pending_causal_ops`):** If any direct parent is absent from the authoritative log **OR is itself still pending in `pending_causal_ops`** (e.g., in `A → B → C`, when `B` and `C` arrive before `A`, `B` awaits missing `A`, so `C` MUST ALSO be stored in `pending_causal_ops` even though `B` is on disk), neither `B` nor `C` may project early (including across a full cache rebuild while `A` remains absent). As soon as `A` arrives and validates, Erwin topologically unblocks and applies `A → B → C` in causal order, guaranteeing identical final state regardless of arrival order. While ancestors remain missing from offline peers, Sync Status displays a non-blocking *"Waiting for remote sync segments"* notice while keeping all causally complete entities usable.
  - **Invalid, Quarantined, or Excluded Ancestry (`blocked_causal_ops`):** If any transitive ancestor failed validation, is blocked in `private_quarantine/` (divergent `opId`), or is excluded by a durable vault-level exclusion marker (`exclusions/*/*.json`), Erwin MUST NOT silently wait forever in `pending_causal_ops`; it marks `op` and all of its causal descendants deterministically as `blocked_by_invalid_or_quarantined_ancestor`, never projects them, and surfaces a visible diagnostic notice (`INV-04`, `INV-06`, `INV-07`, `INV-09`).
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

1. **Per-Domain Active Contender Tracking & Pure Causal-Cut Value-Aware Retirement Rules (Strictly Arrival-Order Independent):** Active contenders are computed **independently per `(entityId, conflictDomain)`** (where `conflictDomain` names the atomic group, sensitive scalar field, or `"delete_vs_update"`). To guarantee 100% delivery-order independence even when concurrent resolutions and malformed/stale ordinary updates interleave, an operation `op`'s observed contender set $O(\text{op})$ MUST NEVER be computed by filtering the receiver's mutable current active set; instead, **$O(\text{op})$ is defined purely by evaluating `conflictDomain` within `op`'s ancestor-only causal cut (`ancestors(op)`)** — computing the exact set of domain ops in `ancestors(op)` that are not retired by any other op in `ancestors(op)`. From $O(\text{op})$, `op` deterministically computes its retirement set $R(\text{op})$ using two pure rules:
   - **Rule A (Ordinary `update` — Value-Aware Convergence Rule on Causal Cut & Tombstone Dominance):** Inspect the **distinct effective domain values** across all contenders in $O(\text{op})$ (evaluated inside `ancestors(op)`):
     - **Special Guard for `conflictDomain: "delete_vs_update"` (Strict Tombstone Dominance — Never Resurrect via Ordinary Update):** In `delete_vs_update`, every `opType: "delete"` carries lifecycle value `"tombstone"` and every `opType: "create"` / `"update"` carries lifecycle value `"live"`. If **any** contender in $O(\text{op})$ has lifecycle value `"tombstone"` (i.e., an ordinary `update` has already observed a prior `delete` tombstone in `ancestors(op)`), **Rule A MUST NEVER retire the tombstone**: UI disallows editing a tombstoned entity, and at the replay layer $R(\text{op}) = \varnothing$ while the post-delete ordinary `update` is **rejected for live projection** (never resurrecting the tombstoned entity and never opening a spurious conflict, recording a non-silent replay diagnostic). Only an explicit `resolve_conflict` targeting a *concurrent* `delete`-vs-`update` conflict can restore a tombstoned record (see §6.5 below).
     - **All non-tombstone contenders in $O(\text{op})$ agree on one value** (e.g., a single prior op, **or** two concurrent edits `A = 500` and `B = 500` that converged conflict-free per Class A): there is **no** open conflict in `op`'s causal past, ordinary editing is permitted, and $R(\text{op}) = O(\text{op})$ (retiring all same-value contenders in $O(\text{op})$ cleanly without creating a spurious conflict!).
     - **Contenders in $O(\text{op})$ hold $\ge 2$ distinct values** (a genuine Class B conflict in `op`'s causal past): **ordinary edits to that conflicted domain are blocked in the UI** and routed exclusively through `resolve_conflict`; at the replay layer, $R(\text{op}) = \varnothing$ (the ordinary `update` retires **none** of them and joins the active contender set until explicitly resolved via `resolve_conflict`).
   - **Rule B (Explicit `resolve_conflict`):** For `opType: "resolve_conflict"` in `conflictDomain`, $R(\text{op})$ is **strictly the exact set `resolvedContenderOpIds`** (each validated as an observed transitive causal ancestor in `conflictDomain`). It **NEVER** silently retires an unlisted active contender in `conflictDomain` — even if that unlisted contender is also a causal ancestor!
   - **Commutative Full-Projection Formula:** Across any delivered set of domain ops $D$, the active contender set is strictly $\text{Active}(D) = D \setminus \bigcup_{x \in D} R(x)$. Because each $R(x)$ depends **solely** on `ancestors(x)` and never on concurrent ops or arrival order, $\text{Active}(D)$ and `conflictId` are mathematically identical across **every** delivery permutation — including when concurrent `[A=100, B=200, C=300]` are followed by a replay-retained ordinary update `U=400` observing `{A,B,C}` ($R(U)=\varnothing$) and a concurrent partial resolution `R=400` listing only `[B,C]` ($R(R)=\{B,C\}$), which leaves active contenders `{A, U, R}` identically regardless of whether `R` arrives before `U` or `U` arrives before `R`!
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
   - **Explicit Outcomes for `conflictDomain: "delete_vs_update"`:** When resolving a concurrent `delete` (`"tombstone"`) vs. `update` (`"live"`) conflict, `resolve_conflict` MUST specify an explicit `lifecycleResolution: "confirm_delete" | "restore_live"`:
     - **`"confirm_delete"` (Tombstone Wins):** Retires the listed competing `delete` and `update` `opId`s, contributes `"tombstone"` as the resolved lifecycle value in `delete_vs_update`, removes the entity from active ledger projections/totals while keeping its tombstone in `tombstones`, and suppresses the conflicting concurrent update(s).
     - **`"restore_live"` (Update / Live Wins):** Retires the listed `delete` tombstone and competing `update` `opId`s, contributes `"live"` as the resolved lifecycle value in `delete_vs_update`, removes the entity from `tombstones`, and **explicitly embeds the complete authoritative resolved entity field state** (all atomic financial groups + metadata chosen via Keep Theirs / Edit & Merge, validated against domain invariants) in `fields` (also retiring any listed field-domain contenders if bundled) so every peer deterministically projects the exact restored record across all replay orders and cache rebuilds (`INV-05`, `INV-06`).
6. **Mandatory Resolution Edge Cases:**
   - **Ordinary Edit After Convergent Same-Value Concurrent Edits vs. Genuinely Conflicted Domain:** If concurrent edits `A = 500` and `B = 500` converge conflict-free (one distinct value), a subsequent ordinary edit `C = 600` observing both retires both `A` and `B` cleanly with zero conflict across all delivery orders. Conversely, if observed contenders hold $\ge 2$ distinct values (genuinely conflicted), UI blocks ordinary edits to any field in that domain and directs the user to **Resolve Conflict**; at the replay layer, any ordinary `update` observing differing contenders joins the contender set rather than retiring existing contenders.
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
| **3. Damaged Frame vs. Semantically Invalid Record vs. Divergent `opId`** (truncated write / disk bit-rot vs. bad record inside verified frame vs. same-`opId` collision) | (a) Missing/mismatched `_segmentFooter` or `contentSha256` (after transient retry window); (b) semantically invalid record inside a **verified** frame (after confirming supported version header); (c) divergent payload reusing an existing `opId` | **(a) Bad/missing frame:** Reject the **entire** segment/file (zero lines ingested) and persist the raw file + metadata in OS-private `private_quarantine/` (mirroring to shared `.erwin-quarantine/` **only in verified Writable Sync Mode**; zero shared writes in Browse/Import-Only Mode; `INV-02`). **(b) Verified frame with bad record:** Ingest valid records and isolate **only** the invalid line into OS-private `private_quarantine/` (mirroring to shared `.erwin-quarantine/` **only in verified Writable Sync Mode**; `INV-10`). **(c) Divergent `opId`:** Durably persist **both** variants in private `private_quarantine/` plus the block record in private storage (and mirror to `.erwin-quarantine/` **only in verified Writable Sync Mode**) **before** mutating projections, block the `opId` and its causal dependents from projection, and invalidate any already-projected state using either variant so even a permission-revoked rebuild never resurrects it (`INV-07`, `INV-12`). | Non-blocking warning badge for quarantined records, or high-severity Integrity Anomaly alert for whole-segment corruption / divergent `opId`. Actions: **Inspect Quarantined Records**, **Export Quarantine Log**, **Dismiss / Resolve**. |
| **4. Crash-Safe Manual Rebuild & Startup Reconciliation of Local SQLite Cache** (corrupt `erwin_cache.gen-<N>.db`, crash after private commit, or user-triggered re-index) | `SQLITE_CORRUPT`, failed `PRAGMA quick_check`, app startup reconciliation, or user taps **"Rebuild Local Cache"** | **Startup reconciliation (every launch):** Before serving any query from `erwin_cache.gen-<N>.db`, reconcile it against committed private state (`local_journal/`, `accepted_remote_log/`, and `private_quarantine/` block/resolution log) — immediately replaying any unprojected private ops or reapplying any durable divergent-`opId` / vault-exclusion invalidations if a crash occurred between private commit and projection update (even when the sync folder is inaccessible).<br>**Full rebuild (`gen-<N+1>`):**<br>1. Verify `vaultId` (if sync enabled & accessible).<br>2. Build fresh SQLite DB at `erwin_cache.gen-<N+1>.db` via **mandatory full authoritative replay** of private logs (`local_journal/` normalized per one-way enrollment + `accepted_remote_log/` + `private_quarantine/` block/resolution records) plus any newly discovered verified segments in `ops/*/*.jsonl` and vault-wide `exclusions/*/*.json` markers (never skipping replay via snapshots in v1; §3.5).<br>3. Acquire repository maintenance barrier to quiesce active SQLite readers/writers and quarantine writers, **catch up (`replay`) all newly committed `local_journal/` ops, `accepted_remote_log/` ops, AND `private_quarantine/` / `exclusions/` block/resolution mutations (reapplying any divergent-`opId` invalidations onto `gen-<N+1>`)** appended while step 2 was building, run `PRAGMA integrity_check` and `PRAGMA wal_checkpoint(TRUNCATE)` on `gen-<N+1>`, and close the build handle.<br>4. Still under the barrier, quiesce and close any open handles to the disposable old `erwin_cache.gen-<N>.db`, attempting `PRAGMA wal_checkpoint(TRUNCATE)` **strictly on a best-effort basis**: if the old generation cannot be opened or checkpointed (e.g., `SQLITE_CORRUPT` — the very reason recovery was triggered!), log the error, ignore the checkpoint failure, force-close/detach the old handle, and **proceed** to step 5 rather than aborting recovery.<br>5. Atomically replace private `active_cache.json` (`temp` + `fsync` + atomic replace rename + dir `fsync`; on Windows, `MoveFileExW` with `MOVEFILE_REPLACE_EXISTING | MOVEFILE_WRITE_THROUGH`) to point to `erwin_cache.gen-<N+1>.db`.<br>6. Open `gen-<N+1>`, release barrier, and only *then* best-effort delete old `gen-<N>.db` (+ `-wal`/`-shm`).<br>7. Any crash before step 5 leaves `gen-<N>` active (reconciled on next startup); any crash after step 5 boots cleanly on `gen-<N+1>` with zero dropped writes or resurrected blocked ops. | Progress sheet during rebuild; on completion displays verified record count, pending outbox count, & open conflict count; on failure displays typed error and preserves active cache intact. |
| **5. Emergency CSV / JSON Export** (always available, including with sync disabled, Read-Only Upgrade-Required mode, or Permission-Revoked mode) | User triggers **"Export Emergency Backup"** from Settings or any Error Recovery panel | Reads from active SQLite cache **and** private authoritative logs (`local_journal/` + `accepted_remote_log/`, including previously imported remote records and unpushed outbox edits). Zero network or sync-folder write permission required. | Exports (a) lossless canonical JSON backup (`erwin-backup-<date>.json`, preserving `_unknownFields`, `frontierOpIds`, and open conflicts) and (b) RFC 4180 CSV ledger (`erwin-transactions-<date>.csv`) via OS save/share sheet. |

---

## 8. Testable Invariants for Downstream Implementation (`#19`, `#21`)

Downstream builders implementing `#19` (Core Local Storage) and `#21` (Optional Sync Directory) MUST verify the following invariants with automated unit and integration tests:

| ID | Target | Invariant | Verification Test Strategy |
|---|---|---|---|
| **INV-01** | `#21` | **No Live SQLite Files in Sync Dir:** Enabling folder sync and performing CRUD operations never creates `*.db`, `*.db-wal`, `*.db-shm`, or `*.db-journal` inside the user-selected sync directory. | Integration test recursively lists all files in mock sync directory after writes/compaction and asserts zero SQLite filenames exist. |
| **INV-02** | `#19`, `#21` | **Dual Backend Qualification (No-Replace + Full Durability Barrier), Conditional Mobile Write Qualification (Zero Shared Mutations in Browse/Import-Only) & Ancestor-Directory Durability-Verified Publish Recovery:** Validated publication applies to **all** immutable files (`manifest.json` bootstrap, `versions/`, `exclusions/`, `ops/`, `snapshots/`); Writable Sync requires **BOTH** a verified race-safe no-replace primitive/guarantee **AND** a verified backend equivalent of the full bottom-up durability barrier (durable file data + durable containing/newly-created ancestor directory entries — never conditional flush or digest read-back alone; a pre-existing `manifest.json` does NOT qualify an Android SAF or third-party iOS provider); any backend lacking either prerequisite (including a no-replace backend that cannot durably commit a newly created parent directory) runs strictly in **Browse / Import-Only Mode** emitting **zero shared creates, writes, renames, shared `.erwin-quarantine/` copies, or shared temp-file deletions** (routing all corrupt-input quarantine & diagnostics strictly to OS-private `private_quarantine/` while keeping private `local_journal/` outbox & manual bundle transfer available); first-use publication and matching-target crash recovery MUST complete the full **bottom-up ancestor-directory durability barrier** (`fsync` target file, immediate destination dir, **every newly created ancestor directory link up to the known-durable sync root**, and `.erwin-tmp/`) **before** clearing pending publish intent or advancing watermarks/bootstrap completion; divergent existing target halts with collision anomaly preserving target untouched; missing/mismatched `_segmentFooter` rejects the **whole** segment (0 lines ingested). | Inject concurrent-creation races verifying competing bytes survive untouched; test **both** an unqualified SAF/iOS provider **AND a no-replace backend that cannot durably commit a newly created parent directory** with a valid pre-existing `manifest.json` alongside a corrupt segment, a verified-frame semantic error, AND a stale own temp file (>5m old) — asserting Browse/Import-Only mode with **zero shared create/write/rename/delete calls** while private diagnostics & private outbox remain intact; test provider-name-rewrite failures, mid-stream truncation (0 lines ingested), and **first-use crash recovery starting from an empty vault (where `ops/` and `ops/<device-id>/` do not yet exist)** injecting interruption before vs. after newly created parent-directory `fsync` for both `manifest.json` bootstrap and first segment publication (matching vs. divergent target). |
| **INV-03** | `#21` | **Syncthing Temp File Isolation:** Files matching `.syncthing.*.tmp`, `~syncthing~*.tmp`, `.erwin-tmp/*`, `*.erwin-partial`, `.DS_Store`, and `._*` are always ignored during directory scans without triggering quarantine or errors. | Seed mock sync directory with all ignored filename patterns containing garbage bytes; assert scanner produces zero errors and zero quarantined entries. |
| **INV-04** | `#21` | **Order-Independent Mandatory Full Replay, Transitive Causal Closure Buffering & Export-Only Snapshot Isolation:** An op applies **iff** every direct parent is already validated, unblocked, and applied (never merely present on disk in `pending_causal_ops`), distinguishing missing transitive ancestry (`pending_causal_ops`) from invalid/quarantined/excluded ancestry (`blocked_causal_ops` with visible diagnostics); replaying multi-device `ops/` segments in any order produces byte-identical entity state, `frontierOpIds`, `pending_causal_ops`, `blocked_causal_ops`, and conflicts without mutating remote `hlc`s; in v1 full authoritative replay is mandatory and snapshots are export/inspection-only so delivering a snapshot before a mixed applied/pending segment `S` (containing valid create `X` + pending update `Y`) NEVER exposes `X` before `S` arrives on the receiving peer. | Generate multi-device ops covering 5 shuffled arrival orders, interior/multi-head forks, **a 3-op chain `A → B → C` delivering `B` and `C` before `A`, rebuilding the cache from scratch while `A` is absent (asserting neither `B` nor `C` projects early), and finally delivering `A` (asserting `A → B → C` project in causal order)**, a companion test where `A` is invalid/quarantined (asserting `B` and `C` move to blocked/diagnostic state instead of projecting or silently stalling), and a mixed segment `S` (create `X` + pending `Y`) with snapshot arriving before `S`. |
| **INV-05** | `#21` | **Pure Causal-Cut Concurrency, Value-Aware Contender Retirement, `delete_vs_update` Lifecycle Semantics & Cross-Group Invariants:** Each op computes $O(\text{op})$ strictly within `ancestors(op)` and applies pure retirements $R(\text{op})$ to the full projection ($\text{Active}(D) = D \setminus \bigcup R(x)$), guaranteeing 100% arrival-order independence; observed same-value concurrent edits (`A=500`, `B=500`) converge conflict-free and are retired cleanly by a subsequent ordinary update (`C=600` observing both) with zero false conflict, while differing contenders in `ancestors(op)` yield $R(\text{op})=\varnothing$ even if a concurrent partial resolution arrives first; in `delete_vs_update` (`"tombstone"` vs. `"live"`), **an ordinary `update` observing a prior `delete` tombstone in `ancestors(op)` NEVER retires the tombstone (`R(op)=∅`) and is rejected for live projection (zero resurrection)**; concurrent edits across `{amountMinorUnits, currency, categoryId, splits}` ALWAYS surface a Class B conflict; uncoupled disjoint edits (`notes` vs `cleared`) auto-merge cleanly across all replay orders. | Simulate 2-device multi-edit, 3-device A/B/C, same-value convergence (`A=500`, `B=500` -> `C=600`, final `600`, 0 conflict), **concurrent `A=100, B=200, C=300` + ordinary update `U=400` observing `{A,B,C}` + concurrent partial resolution `R=400` listing `[B,C]` in BOTH orders (`R` then `U` vs `U` then `R`, asserting identical active IDs `{A,U,R}` and identical `conflictId`)**, intervening `notes` edit, concurrent `amount` vs `splits`, **an ordinary `update` whose `baseOpIds` observe a `delete` tombstone (asserting zero resurrection across shuffled replay and cache rebuilds)**, and concurrent `delete`-vs-`update` across all arrival permutations. |
| **INV-06** | `#21` | **Stable Conflict IDs, Transitive Causal Closure, `delete_vs_update` Resolution Outcomes & Exact Listed-Contender Resolution Semantics:** `conflictId` is deterministic across arrival orders; `resolve_conflict` separates `baseOpIds` (entity causal frontier) from `resolvedContenderOpIds` (validated as observed transitive ancestors), retiring **ONLY** the exact `opId`s listed in `resolvedContenderOpIds` (never silently retiring an unlisted 3rd observed contender even if it is also a causal ancestor!) and never clearing conflicts in other domains; for `conflictDomain: "delete_vs_update"`, `resolve_conflict` carries explicit `lifecycleResolution: "confirm_delete"` (retires listed contenders and keeps entity tombstoned) or `"restore_live"` (retires listed contenders, clears tombstone, and embeds complete authoritative resolved entity `fields` projected identically across all peers); out-of-order `resolve_conflict` (or any descendant in `A → B → C` whose transitive ancestor `A` is missing) waits in `pending_causal_ops` without projecting early (including across rebuilds), while invalid/quarantined ancestry transitions descendants to `blocked_causal_ops`; concurrent conflicting resolutions open `[resA, resB]`; late concurrent 3rd edit `opC` opens `[resA, opC]`. | Execute unit/integration suite covering intervening-edit resolution (`baseOpIds:[opNotes]`, `resolvedContenderOpIds:[opA, opB]`), partial resolution listing 2 of 3 observed contenders (`[opA, opB]` leaving observed `opC` active -> `[res, opC]`), **both `delete_vs_update` outcomes (`confirm_delete` keeping entity tombstoned AND `restore_live` restoring exact authoritative `fields`) plus a post-delete ordinary update across shuffled replay and cache rebuilds**, cross-domain isolation, out-of-order multi-hop chain (`A → B → C` with `B,C` arriving before `A` + rebuild before `A` arrives, plus quarantined-`A` variant), out-of-order `resolve_conflict`, concurrent resolutions, and late 3rd concurrent edit across shuffled delivery orders. |
| **INV-07** | `#21` | **Scoped `*.sync-conflict-*` Handling & Private-Durable Divergent-`opId` Quarantine (Including Rebuild & Startup Interleavings):** Preserved `*.sync-conflict-*` files are never silently deleted; repeated scans of a remote conflict copy (`ops/<peer>/...`) ingest unseen ops idempotently with **zero** local `deviceId` rotation and zero alert loops; a non-identical conflict under `ops/<localDeviceId>/` rotates `deviceId` **at most once per incident**; byte-identical duplicates are no-ops; divergent payloads sharing an `opId` durably persist **both** variants in private `private_quarantine/` + block record in private storage before mutating projections, block the ambiguous `opId` and its dependents identically in both arrival orders, are caught up under the rebuild maintenance barrier, and are reconciled on startup even after a crash between private block commit and cache invalidation with the sync folder inaccessible. | Seed remote conflict copy (3x scan), local divergent conflict copy (3x scan -> 1 rotation), byte-identical duplicate, and same-`opId` divergent variants `[v1, v2]` vs `[v2, v1]` across: (a) permission-revoked rebuild, (b) quarantine block committed concurrently while `gen-<N+1>` is building, and (c) crash after durable private block commit before cache invalidation followed by restart with sync folder inaccessible; assert identical blocked state and zero resurrection. |
| **INV-08** | `#19`, `#21` | **Forward-Compatibility Unknown Field Preservation:** A reader on `schemaVersion: 1` ingesting a backward-compatible `schemaVersion: 2` (`minReaderVersion: 1`) record containing unknown fields preserves those fields untouched across local edits, cache rebuilds, and snapshot serialization. | Ingest record with extra `"futureTag": "v2-only"`; edit `notes` on v1 client; rebuild cache from authoritative logs; assert `"futureTag": "v2-only"` is retained verbatim. |
| **INV-09** | `#19`, `#21` | **Mandatory New-Vault Breaking Upgrade, Destination-Wide Cross-Peer Quarantine Exclusion, Automatic Crash-Safe Exclusion Retry, Pre-Decode Gate & Late-Edit Recovery:** Encountering `formatVersion > localMaxFormatVersion` OR `minReaderVersion > localMaxSchemaVersion` via the stable top-level version-independent header halts sync into Read-Only Upgrade-Required mode **before** payload decoding (0 quarantined files); breaking upgrades create a new `vaultId` in a new subfolder via a **consistent cutover including verified old-vault shared segments, acknowledged unpublished private outbox ops + ancestors, AND destination-wide enforcement of old-vault `private_quarantine/` exclusions** (halting cutover/late import of blocked history unless all destination readers can enforce the exclusion from durable shared vault data via immutable `exclusions/<device-id>/<ulid>.json`, never private-only carry-over); source provenance (`migratedSourceSegments`) is committed only after durable destination import + exclusion publication (or atomically) with deterministic ID/parent/resolution preservation; **"Import Late Old-Vault Edits"** imports verified unseen old-vault segments regardless of timestamp, and if a late segment discovers a divergent-`opId` block affecting already-migrated history, **atomically commits BOTH the private block AND a durable idempotent `pending_exclusion_publishes` task** in private storage that resumes automatically on restart/sync (surfacing a Pending Cross-Peer Invalidation status until §5.1 step 6 confirms durable publication, without requiring the user to re-run the manual late-import action) so all destination peers deterministically invalidate and exclude the already-migrated `opId` and its dependents. | Test `formatVersion: 99` and `minReaderVersion: 99` (`UnsupportedSchemaVersionException`, 0 quarantined files); run breaking upgrade with an unpublished private outbox edit + shared segments + **a `private_quarantine/` divergent-`opId` block whose conflicting file is absent from the old folder, then rebuild on a SECOND FRESH INSTALLATION reading ONLY the new shared vault (assert zero resurrection of the blocked op or its dependents)**; test **late-import discovery of a divergent-`opId` block affecting an already-migrated op, injecting a crash right after durable private-block + `pending_exclusion_publishes` commit (before §5.1 writes to the destination vault), restarting WITHOUT rerunning the manual late-import action, letting automatic recovery publish the `exclusions/` marker, and asserting a SECOND PEER syncing the new vault deterministically invalidates and excludes the migrated op and its dependents**; inject crash between durable import and provenance commit and retry (0 loss, 0 duplication); deliver a clean pre-cutover offline old-vault edit whose parent was already migrated and run late-edit import twice (exact idempotency). |
| **INV-10** | `#21` | **Separate Outcomes for Damaged Frame vs. Verified-Frame Semantically Invalid Record (Mode-Guarded Quarantine & Cleanup):** (a) A segment with a missing or mismatched `_segmentFooter` checksum/count is rejected **whole** (0 lines ingested, full segment quarantined); (b) a segment whose `_segmentFooter` (`opCount` + `sha256`) **verifies cleanly** containing 2 valid ops and 1 semantically invalid op ingests the 2 valid ops and quarantines **only** the 1 semantically invalid line with metadata — mirroring to shared `.erwin-quarantine/` **only in verified Writable Sync Mode**, while in **Browse / Import-Only Mode** storing quarantine copies/diagnostics strictly in OS-private `private_quarantine/` and skipping shared temp cleanup (zero shared creates/writes/deletes). | Provide **three test fixtures**: Fixture A (Writable Sync, corrupted byte breaking footer SHA-256 -> assert 0 records ingested, whole segment quarantined), Fixture B (Writable Sync, valid footer SHA-256 over 2 valid ops + 1 schema-invalid op -> assert 2 valid entities persisted and exactly 1 record quarantined), and **Fixture C (Browse / Import-Only with valid `manifest.json` + Fixture A corrupt segment + Fixture B semantic error + stale own `.tmp` >5m old -> assert 2 valid ops ingested, zero shared create/write/delete calls, stale temp untouched, and private diagnostics + private outbox intact)**. |
| **INV-11** | `#21` | **Missing Folder, Revoked Permission, `vaultId` Pinning & Crash-Safe One-Way Enrollment:** Pre-enrollment `vaultId: null` records in `local_journal/` are enrolled via a durable one-way `sync_state.json` commit and normalized in memory to `pinnedVaultId` **before** replay, payload hashing, and publication (never rewriting immutable journal files), so re-scanning own published segments or rebuilding from private + shared logs yields 1 application per op and **zero** false divergent-`opId` anomalies; once `pinnedVaultId` is set, removing the folder, `PermissionDenied`, or rebinding to a distinct `vaultId` pauses sync, preserves 100% of local data, never relabels vault-pinned or `accepted_remote_log/` history, and surfaces typed errors (`SyncFolderMissingException`, `SyncPermissionRevokedException`, `VaultMismatchException`). | Test pre-enrollment local edits -> create vault AND join existing vault with an injected **crash right after pinning**, then re-scan device's own published segments and rebuild from private + shared copies (assert 1 application/op, 0 false anomalies, intact `entityId`/`opId`/`baseOpIds`); then simulate `ENOENT`, `EACCES`, and rebind to a second distinct `vaultId`. |
| **INV-12** | `#19`, `#21` | **Crash-Safe Private Commits (Including Newly Created Parent Directories), Startup Reconciliation, Corrupt-Cache Best-Effort Teardown, Quarantine-Aware Rebuild Catch-Up & Export-Only Snapshot Isolation:** Private commits (`local_journal/`, `accepted_remote_log/<remote-device-id>/`, `private_quarantine/`) execute a bottom-up durability barrier (`fsync` file, immediate containing directory, **and every newly created ancestor directory link up to `<app-private-storage>/`** on POSIX / platform-equivalent durable barrier) before acknowledging writes or mutating projections; startup reconciles active cache with private state before serving queries; rebuilding via mandatory full authoritative replay reproduces exact accounts, transactions, `_unknownFields`, `frontierOpIds`, open conflicts, and divergent-`opId` / vault-`exclusions/` blocks across (a) sync-off, (b) permission-revoked imported-remote + dependent-local-edit + divergent-`opId` block, (c) **corrupt `gen-<N>.db` whose open/`PRAGMA wal_checkpoint(TRUNCATE)` fails with `SQLITE_CORRUPT` (best-effort old-generation checkpoint never aborts activating verified `gen-<N+1>.db`)**, (d) concurrent acknowledged write **and** concurrent `private_quarantine/` block committed while `gen-<N+1>` builds, and (e) snapshot arriving before a mixed applied/pending segment `S`; crashes at first-use directory creation, private-commit, pre-invalidation, or `active_cache.json` swap boundaries never leave Erwin unbootable or resurrect blocked ops. | Run **first-use private-commit crash tests starting with empty `accepted_remote_log/` (where `<remote-device-id>/` does not yet exist on disk, injecting power loss before vs. after `accepted_remote_log/` parent dir `fsync` and asserting no early projection)**, **a corrupt `gen-<N>.db` test where opening/checkpointing `gen-<N>` throws `SQLITE_CORRUPT` while the sync folder is unavailable (asserting verified `gen-<N+1>.db` still activates cleanly from authoritative private logs with zero data loss)**, plus rebuild & startup-reconciliation tests across sync-off, permission-revoked imported-remote + dependent-local-edit + divergent-`opId` block (plus lossless JSON export), concurrent local write + concurrent quarantine block during rebuild, crash after durable private block before cache invalidation (restarting with folder inaccessible), snapshot-before-mixed-segment isolation, and crashes before/after `active_cache.json` swap. |
| **INV-13** | `#19` | **Transactional Local Schema Migration & Rollback:** Upgrading local storage `v1 -> v2 -> v3` succeeds deterministically; injecting a failure in migration `v2 -> v3` rolls back cleanly to `v2` and surfaces a typed `StorageMigrationException`. | Run migration harness with passing multi-step upgrade and with injected mid-migration exception; assert version integrity and zero partial schema state. |
| **INV-14** | `#21` | **Default Mode, Pre-Enrollment Local History & Web Fallback Isolation:** With no custom folder selected, Erwin operates 100% locally via `local_journal/` (`vaultId: null`) + SQLite cache with zero directory-permission prompts, and cleanly adopts that local history via one-way enrollment (without false divergent-`opId` anomalies) when a user later enables sync; on Web, continuous folder sync is cleanly disabled with manual bundle export/import available and no unsupported API crashes. | Unit/widget tests verifying default-off sync state, clean one-way transition from local-only mode to first vault enrollment + re-scan, and Web capability guard showing honest fallback UI. |
