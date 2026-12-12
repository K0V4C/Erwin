# Erwin Product Specification

## 1. Vision & Core Principles

**Erwin** is an **offline-first personal-finance super-app** built in Flutter for **Android, iOS, macOS, Linux, Windows, and Web**.

- **Useful without an account (target architecture):** Every core personal-finance workflow (expenses, budgets, savings goals, manual investments, shared-expense tracking, QR scanning, analytics, search, and CSV import/export) is designed to work locally and offline without signing in (delivered incrementally from the current theme/catalog scaffold described in Section 2).
- **Accounts add capabilities, never lockouts:** Optional cloud accounts enable multi-device sync, shared budgets, cloud push alerts, and future backend-assisted integrations without restricting or degrading offline functionality.
- **Azure-targeted cloud architecture (app-side contracts only until owner confirmation):** Future cloud services that Erwin lacks (authentication, sync/backup, shared budgets, push alerts, and optional licensed proxies) will live on **Microsoft Azure**. Design app-side service interfaces, DTOs, and pluggable client adapters cleanly so Azure backends can be connected later, **without provisioning or configuring Azure infrastructure** or adding premature cloud SDK lock-in until the owner explicitly confirms setup via [`docs/cloud-setup.html`](cloud-setup.html).
- **Optimal local persistence for background tracking:** Background tracking logic should persist data in whichever local storage format is optimal for reliability, performance, and portability (local database, CSV, or hybrid) without requiring a cloud backend.
- **Strict non-trading & legal compliance:** Erwin must **never** implement live trading, live buying, or live selling of stocks or cryptocurrencies, and must never facilitate illegal activities. Investments remain strictly read-only informational tracking and analytics.
- **Honest engineering & financial accuracy:** Currency-safe arithmetic, explicit calendar boundaries, transparent conflict handling, reproducible fixtures, and zero speculative claims (no fake "conflict-free" live DB syncing, no false "globally optimal greedy settlement" claims, and no custom cryptography).

## 2. Current Application Baseline

At the start of the roadmap, the Flutter application under `app/` is a theme and component-catalog scaffold:
- Entry and root shell: [`app/lib/app.dart`](../app/lib/app.dart)
- Shared design tokens and light/dark themes: [`app/lib/core/theme/app_theme.dart`](../app/lib/core/theme/app_theme.dart)
- Visual component catalog: [`app/lib/features/catalog/component_catalog_screen.dart`](../app/lib/features/catalog/component_catalog_screen.dart)

All product features ship incrementally as small, vertical-slice PRs in isolated worktrees (see [`docs/roadmap.md`](roadmap.md)).

## 3. Target Platforms & Adaptive Design Direction

Erwin targets **Android, iOS, macOS, Linux, Windows, and Web** with full **offline personal-finance feature parity** and platform-appropriate ergonomics. Optional cloud feature coverage depends on the chosen provider's Flutter SDK maturity per platform (for example, official FlutterFire plugins do not broadly support Linux desktop; see [`docs/cloud-setup.html`](cloud-setup.html) for the platform matrix):

- **Mobile navigation (exactly 5 destinations):**
  1. **Home / Dashboard**
  2. **Savings**
  3. **Budgets**
  4. **Investments**
  5. **Profile / Settings**
- **Adaptive desktop layout (Trezor Suite desktop inspiration):**
  - Desktop and wide screens take structural inspiration from [Trezor Suite desktop](https://trezor.io/guides/trezor-suite/getting-to-know-trezor-suite) (verified `2026-12-12`) — persistent sidebar/account navigation, portfolio overview, spacious summary cards, dense readable transaction tables, multi-pane detail inspectors, and global search — rather than a stretched phone UI.
  - Strictly original Erwin branding and shared tokens in `app/lib/core/theme/app_theme.dart`. Do not copy third-party assets or include irrelevant cryptocurrency-wallet or hardware-device functionality.
- **Mobile visual direction:**
  - Warm orange primary accents, pastel teal/purple/yellow summary cards, rounded outlined panels, and a compact bottom navigation bar — implemented originally through shared theme tokens with WCAG AA accessible light and dark themes.
- **Accessible performance heatmap direction:**
  - Month-by-year green/red performance heatmap with period filters, explicit numeric values, and non-color cues (symbols, labels, or patterns) so performance is never communicated by color alone.
- **Local-only design reference policy:**
  - User-provided design screenshots are stored exclusively in the gitignored `/.local/design-references/` directory on local developer machines.
  - Never commit, stage, upload, attach to GitHub issues/PRs, or embed screenshots in tracked repository files or external services. Describe visual inspiration textually in public specifications and issues.

## 4. Core Functional Requirements

### 4.1 Currency-Safe Arithmetic & Period Boundaries
- Use exact integer minor-unit or decimal arithmetic for all monetary values (never IEEE-754 floating-point math for balances or totals).
- Support **monthly, yearly, and custom intervals** across expenses, budgets, and savings goals.
- Explicitly specify and test calendar boundaries (month-end dates, leap years, timezones), transaction attribution rules, and budget carry-over semantics rather than assuming implicit defaults.

### 4.2 Offline-First Local Storage & Optional Syncthing-Compatible Data Directory
- Provide an offline-first local repository with stable unique IDs, versioned schema migrations, and atomic persistence.
- Support an **optional user-selected local data directory** suitable for external file sync tools such as Syncthing.
- Research platform directory-access constraints (Android SAF, iOS security-scoped bookmarks, macOS/Linux/Windows desktop sandboxes) before implementation.
- **Safety rules:** Never sync a raw live SQLite/database file directly across devices and never pretend concurrent writes are conflict-free. Design for safe atomic writes, deterministic conflict detection/handling, and visible user-facing failure recovery.

### 4.3 Expenses, Budgets & Savings Goals
- **Expenses:** Full manual transaction CRUD with mobile-friendly lists and Trezor-inspired dense, sortable desktop tables.
- **Budgets:** Monthly, yearly, and custom-interval budgets with explicit category/tag attribution, period boundaries, and configurable carry-over behavior.
- **Savings Goals:** Target amounts, periodic contribution schedules, progress visualization, and milestone tracking.

### 4.4 Floating `+` Quick Entry & Editable Quick Action Templates
- Mobile provides an easy-access **floating `+` button above the bottom navigation bar** (with an equivalent quick-entry action on desktop).
- Its menu includes manual entry plus saved user-owned **quick actions / templates** covering:
  - Expenses
  - Savings contributions
  - Budget contributions
  - Investment transactions
- Selecting any quick action opens a **prefilled, editable form**; data is persisted **only on explicit user confirmation**.
- Users configure, reorder, edit, and delete quick actions from **Profile / Settings**.

### 4.5 QR Receipt & Payment Code Scanning
- Scan QR codes from receipts or payment slips and add **user-confirmed** data into expenses and budgets.
- Start with documented **Serbian formats** (IPS payment QR and eFiskalizacija fiscal receipts).
- **Safety rules:** Never equate a payment-intent QR code with a completed/paid receipt, and never auto-execute payments.
- Research actual Balkan and European QR receipt/payment standards and add formats incrementally backed by deterministic test fixtures.

### 4.6 Shared Expense Tracking & Settlement Minimization (Splitwise-Style)
- Built-in offline-capable shared expense groups supporting equal and unequal splits (exact amounts, percentages, shares) and exact zero-sum balance calculation.
- Provide settlement suggestions that minimize money movements.
- **Algorithmic honesty:** Distinguish exact zero-sum balance correctness from the NP-hard global minimum-transfer-count problem. Research and explicitly document an **exact-small-group / bounded-large-group** algorithm rather than claiming a greedy heuristic is globally optimal.

### 4.7 Investments (Manual Holdings & Optional Live Prices)
- Manual tracking of stock and crypto holdings, transaction history, purchase dates, quantities, cost basis, and realized/unrealized performance.
- **Optional live price tracking:** Only enabled after the user configures a market-data provider/key and confirms licensing and rate-limit terms. Always display last-updated timestamps and clear stale-price indicators, and never expose privileged API keys in client binaries.
- Strictly informational tracking: **no trading execution and no investment/financial advice**.

### 4.8 Configurable Home Widget Whiteboard
- Home / Dashboard acts as a user-configurable widget whiteboard where users can add, remove, reorder, and resize widgets where appropriate.
- Persist layout locally across restarts and handle loading, empty, and error states gracefully across mobile and desktop layouts.

### 4.9 Financial Summaries, Charts & Performance Heatmap
- Daily, monthly, yearly, and multi-year financial summaries with accessible charts.
- Month-by-year green/red performance heatmap with period filters, explicit values, and accessible non-color cues.

### 4.10 Global Unicode-Aware Search
- Strong global search across transactions, budgets, savings goals, investments, and shared expenses.
- Support structured filters, diacritic/script-aware Unicode matching (covering English and Balkan Latin/Cyrillic scripts), and direct navigation to matching items.

### 4.11 Threshold Notifications & Alerts
- Spending, budget, and savings-goal threshold alerts with explicit user consent, granular preferences, and duplicate suppression.
- Clearly distinguish:
  1. **Offline in-app warnings** (available everywhere, zero permissions required),
  2. **Platform-local scheduled notifications** (OS permission-gated), and
  3. **Optional cloud push notifications** (cloud-gated, account-only).

### 4.12 Data Portability: CSV Import & Full Relational CSV Export
- **CSV Import:** Column/field mapping, interactive preview, row-level validation, locale/date/currency parsing, duplicate detection/handling, and safe atomic confirmation.
- **Full CSV Export:** Export **all** user data as a documented multi-file CSV bundle to a user-selected folder, preserving stable relational IDs.
- Define and test RFC-4180-safe CSV escaping, spreadsheet formula-injection neutralization, partial-write recovery, and faithful round-trip re-import.

### 4.13 Localization (English & Balkan Languages)
- Support English and Balkan-country languages, including locale-aware currency/number/date formatting and Unicode search.
- Research the exact target locale list, scripts (Latin and Cyrillic), and pluralization/formatting rules first, then deliver incremental, tested language packs rather than claiming unverified machine translations.

### 4.14 Optional Cloud Capabilities (Blocked Until Owner Confirmation)
All cloud features are strictly optional, account-gated, and blocked until explicit owner setup confirmation (see [`docs/cloud-setup.html`](cloud-setup.html)):
- **Authentication:** Sign in with Google, Apple, and Email; explicit platform support matrix, safe account linking, **secure password reset** (single-use expiring hashed reset tokens + zero-knowledge key recovery without operators ever seeing passwords or plaintext user data), **secure email change** (re-authentication, new-email verification token, old-email alert, session hygiene), salted memory-hard password hashing (Argon2id), session revocation, and full account deletion.
- **Cloud Sync & Backup:** Optional authenticated backup/sync with deny-by-default server authorization, client-side AEAD encryption (so neither `@K0V4C` nor `@TeodorDjelic` nor any DBA can read user financial data), and explicit conflict handling.
- **Shared Budgets:** Account-only collaborative budgets with member contributions, explicit membership authorization, and offline/sync reconciliation.
- **Cloud Push Notifications:** Opt-in push alerts for shared budgets and synced thresholds.

### 4.15 Research-Only Tracks
- **Bank Integrations (Open Banking / PSD2):** Research consented, read-only bank access, regional provider coverage, licensing, and regulatory/commercial constraints. Never promise screen scraping or unlicensed bank access; any runtime implementation remains cloud-blocked.
- **Post-Quantum Cloud Security:** Research standardized post-quantum algorithms and maintained libraries/provider support with an explicit threat model and compatibility analysis. Never invent custom cryptography or falsely claim standard provider TLS/E2EE is post-quantum.

## 5. Phased Delivery Roadmap

Delivery is organized into 8 dependency-ordered phases (`#8`–`#45`) indexed in [`docs/roadmap.md`](roadmap.md):
- **Phase 0 (Ready Now):** PR merge build validation across all 6 platforms (`#8`) and this documentation/cloud-guide package (`#9`).
- **Phase 1 (Research):** Syncthing storage, QR standards, settlement algorithm, Balkan localization, Open Banking feasibility, and post-quantum security (`#10`–`#15`).
- **Phase 2 (Core Foundation):** Theme tokens, adaptive navigation shell, currency-safe domain primitives, local storage core, localization foundation, and Syncthing-safe directory support (`#16`–`#21`).
- **Phase 3 (Core Finance):** Expenses, budgets, savings goals, manual investments, Profile/Settings, and floating `+` quick actions (`#22`–`#27`).
- **Phase 4 (Capture & Splits):** Serbian QR scanning, incremental Balkan/EU QR formats, shared expenses, and settlement engine (`#28`–`#31`).
- **Phase 5 (Analytics & Utility):** Financial summaries, performance heatmap, Home whiteboard, global search, offline/local notifications, CSV import, and full relational CSV export (`#32`–`#38`).
- **Phase 6 (Localization Rollout):** Incremental tested Balkan language packs (`#39`).
- **Phase 7 (Cloud-Gated & External Integrations):** Cloud auth, cloud sync, shared budgets, cloud push, live investment prices, and licensed Open Banking import (`#40`–`#45`).

## 6. Explicit Non-Goals

- **No live trading, brokerage, financial advice, or illegal activity:** Never implement live trading, live buying, or live selling of stocks or crypto, and never facilitate illegal activities. Investments remain strictly informational tracking and analytics.
- **No automatic payment execution:** QR scanning pre-fills draft entries for user confirmation; it never initiates transfers.
- **No screen scraping or unlicensed bank access:** Bank integrations require licensed, consented read-only Open Banking providers.
- **No custom cryptography:** Security relies strictly on vetted, standardized algorithms and maintained libraries.
- **No premature cloud provisioning:** Future missing cloud services will live on **Microsoft Azure**; design clean app-side contracts/adapters only, and do **not** provision Azure infrastructure or add cloud SDK lock-in until explicit owner confirmation.
- **No copied third-party visual assets or wallet/device features:** Design references inform layout and visual hierarchy only.

