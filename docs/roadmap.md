# Erwin Roadmap Index

This document is the dependency-ordered index of Erwin's planned work (`#8`–`#45`), grounded in [`docs/product-spec.md`](product-spec.md) and paired with the provider-neutral cloud onboarding guide in [`docs/cloud-setup.html`](cloud-setup.html).

## Execution Rules & Queue Safety

- **Authorized now (Phase 0 only):** Only [#8](https://github.com/K0V4C/Erwin/issues/8) (CI PR merge build validation, documenting `docs/ci.md` in its own PR) and [#9](https://github.com/K0V4C/Erwin/issues/9) (this docs and cloud setup guide PR) are marked `status:ready` for immediate execution.
- **Queue protection (`factory:needs-info`):** The factory's default queue scans all open issues and excludes only `factory:in-progress`, `factory:needs-info`, and `factory:needs-human`. Every deferred, research-pending, dependency-blocked, or cloud-blocked roadmap issue (`#10`–`#45`) therefore carries `factory:needs-info` alongside descriptive `status:planned`, `blocked:dependency`, `blocked:research`, or `blocked:cloud` labels. **Keep `factory:needs-info` on an issue until ALL per-issue dependencies (merged code/research PRs) AND owner prerequisites are satisfied**; only then remove `factory:needs-info` together with the applicable `blocked:cloud`, `blocked:dependency`, and `blocked:research` (for example, `#45`) labels.
- **Cloud gate:** No cloud provider selection, provisioning, SDK dependency in `app/pubspec.yaml`, or live external API integration may be implemented before explicit owner setup confirmation via [`docs/cloud-setup.html`](cloud-setup.html).
- **Single-feature PR discipline:** Each issue ships in its own isolated git worktree and dedicated PR; no direct pushes to `main`.
- **Separate tracks (excluded here):** Unrelated existing factory/Windows issues (`#1`, `#2`, `#5`, `#6`), PRs (`#3`, `#4`), and standalone workflow improvements (such as open issue [#46](https://github.com/K0V4C/Erwin/issues/46), *Workflow: Add Ponytail skills and YAGNI workflow discipline*) are independent of this 38-issue product/CI/cloud roadmap.

---

## Phase 0 — Ready Now (`status:ready`)

| Issue | Title | Labels | Dependencies | Unblocking / Status |
| :--- | :--- | :--- | :--- | :--- |
| [#8](https://github.com/K0V4C/Erwin/issues/8) | CI: Add PR merge build validation across all 6 platforms and enable main branch protection | `factory`, `status:ready`, `area:ci`, `surface:core` | None | **Ready now** — isolated worktree PR (adds workflow + `docs/ci.md`), plus main branch protection configuration. |
| [#9](https://github.com/K0V4C/Erwin/issues/9) | Docs: Create provider-neutral self-contained HTML cloud setup guide, product spec, and roadmap index | `factory`, `status:ready`, `documentation`, `area:cloud` | None | **Ready now** — isolated worktree PR (docs-only, zero cloud SDK dependencies). |

## Phase 1 — Research (`type:research`)

Research issues produce concrete specifications, threat models, or test fixtures with zero speculative runtime implementation.

| Issue | Title | Labels | Dependencies | Unblocking Criteria |
| :--- | :--- | :--- | :--- | :--- |
| [#10](https://github.com/K0V4C/Erwin/issues/10) | Research: Cross-platform user-selected data directory & Syncthing-safe storage architecture | `factory`, `factory:needs-info`, `status:planned`, `type:research`, `surface:core` | None | Remove `factory:needs-info` and `status:planned` once the owner activates Phase 1 Research. |
| [#11](https://github.com/K0V4C/Erwin/issues/11) | Research: Serbian, Balkan, and European QR receipt & payment standards and fixture spec | `factory`, `factory:needs-info`, `status:planned`, `type:research`, `surface:core` | None | Remove `factory:needs-info` and `status:planned` once the owner activates Phase 1 Research. |
| [#12](https://github.com/K0V4C/Erwin/issues/12) | Research: Shared expense exact zero-sum balances & minimum-transfer settlement algorithm | `factory`, `factory:needs-info`, `status:planned`, `type:research`, `surface:core` | None | Remove `factory:needs-info` and `status:planned` once the owner activates Phase 1 Research. |
| [#13](https://github.com/K0V4C/Erwin/issues/13) | Research: English & Balkan locales, scripts, formatting rules, and Unicode search specification | `factory`, `factory:needs-info`, `status:planned`, `type:research`, `surface:core` | None | Remove `factory:needs-info` and `status:planned` once the owner activates Phase 1 Research. |
| [#14](https://github.com/K0V4C/Erwin/issues/14) | Research: Consented read-only Open Banking / PSD2 feasibility, coverage, and constraints | `factory`, `factory:needs-info`, `status:planned`, `type:research`, `area:cloud`, `surface:security` | None | Remove `factory:needs-info` and `status:planned` once the owner activates Phase 1 Research (downstream implementation `#45` remains `blocked:cloud`). |
| [#15](https://github.com/K0V4C/Erwin/issues/15) | Research: Post-quantum cloud security threat model and standardized algorithm feasibility | `factory`, `factory:needs-info`, `status:planned`, `type:research`, `area:cloud`, `surface:security` | None | Remove `factory:needs-info` and `status:planned` once the owner activates Phase 1 Research. |

## Phase 2 — Core Foundation

| Issue | Title | Labels | Dependencies | Unblocking Criteria |
| :--- | :--- | :--- | :--- | :--- |
| [#16](https://github.com/K0V4C/Erwin/issues/16) | UI Foundation: Erwin theme tokens (warm orange, pastel cards, rounded panels, light/dark) & catalog | `factory`, `factory:needs-info`, `status:planned`, `surface:ui` | None | Remove `factory:needs-info` and `status:planned` once the owner activates Phase 2 Foundation. |
| [#17](https://github.com/K0V4C/Erwin/issues/17) | UI Shell: 5-destination mobile nav & Trezor Suite-inspired adaptive desktop shell | `factory`, `factory:needs-info`, `status:planned`, `blocked:dependency`, `surface:ui` | `#16` | Merge `#16` and activate Phase 2 Foundation; remove `factory:needs-info`, `status:planned`, `blocked:dependency`. |
| [#18](https://github.com/K0V4C/Erwin/issues/18) | Core Domain: Currency-safe money arithmetic, stable IDs, and calendar period boundaries | `factory`, `factory:needs-info`, `status:planned`, `surface:core` | None | Remove `factory:needs-info` and `status:planned` once the owner activates Phase 2 Foundation. |
| [#19](https://github.com/K0V4C/Erwin/issues/19) | Core Storage: Offline-first local repository, schema migrations, and atomic persistence | `factory`, `factory:needs-info`, `status:planned`, `blocked:dependency`, `surface:core` | `#18` | Merge `#18` and activate Phase 2 Foundation; remove `factory:needs-info`, `status:planned`, `blocked:dependency`. |
| [#20](https://github.com/K0V4C/Erwin/issues/20) | Localization: i18n framework, English baseline, locale formatting & first Balkan pack | `factory`, `factory:needs-info`, `status:planned`, `blocked:dependency`, `blocked:research`, `surface:core`, `surface:ui` | `#13`, `#17` | Merge `#13` and `#17` and approve the locale rollout order; remove `factory:needs-info`, `status:planned`, `blocked:dependency`, `blocked:research`. |
| [#21](https://github.com/K0V4C/Erwin/issues/21) | Storage: Optional user-selected data directory & Syncthing-safe conflict-aware sync | `factory`, `factory:needs-info`, `status:planned`, `blocked:dependency`, `blocked:research`, `surface:core`, `surface:ui` | `#10`, `#19`, `#17` | Merge `#10`, `#19`, `#17` and approve the storage spec; remove `factory:needs-info`, `status:planned`, `blocked:dependency`, `blocked:research`. |

## Phase 3 — Core Finance

| Issue | Title | Labels | Dependencies | Unblocking Criteria |
| :--- | :--- | :--- | :--- | :--- |
| [#22](https://github.com/K0V4C/Erwin/issues/22) | Expenses: Manual transaction CRUD, mobile list & Trezor-inspired dense desktop table | `factory`, `factory:needs-info`, `status:planned`, `blocked:dependency`, `surface:core`, `surface:ui` | `#17`, `#19` | Merge `#17`, `#19` and activate Phase 3 Core Finance; remove `factory:needs-info`, `status:planned`, `blocked:dependency`. |
| [#23](https://github.com/K0V4C/Erwin/issues/23) | Budgets: Monthly, yearly & custom-interval budgets with carry-over and attribution | `factory`, `factory:needs-info`, `status:planned`, `blocked:dependency`, `surface:core`, `surface:ui` | `#22`, `#18` | Merge `#22`, `#18` and activate Phase 3 Core Finance; remove `factory:needs-info`, `status:planned`, `blocked:dependency`. |
| [#24](https://github.com/K0V4C/Erwin/issues/24) | Savings: Goal targets, periodic contribution schedules & progress tracking | `factory`, `factory:needs-info`, `status:planned`, `blocked:dependency`, `surface:core`, `surface:ui` | `#22`, `#18` | Merge `#22`, `#18` and activate Phase 3 Core Finance; remove `factory:needs-info`, `status:planned`, `blocked:dependency`. |
| [#25](https://github.com/K0V4C/Erwin/issues/25) | Investments: Manual stock/crypto holdings, transaction history, cost basis & performance | `factory`, `factory:needs-info`, `status:planned`, `blocked:dependency`, `surface:core`, `surface:ui` | `#17`, `#19` | Merge `#17`, `#19` and activate Phase 3 Core Finance; remove `factory:needs-info`, `status:planned`, `blocked:dependency`. |
| [#26](https://github.com/K0V4C/Erwin/issues/26) | Profile & Settings: Appearance, currency/locale, storage, preferences & local-first status | `factory`, `factory:needs-info`, `status:planned`, `blocked:dependency`, `surface:core`, `surface:ui` | `#17`, `#19` | Merge `#17`, `#19` and activate Phase 3 Core Finance; remove `factory:needs-info`, `status:planned`, `blocked:dependency`. |
| [#27](https://github.com/K0V4C/Erwin/issues/27) | Quick Entry: Floating + menu above mobile nav & editable user-owned quick action templates | `factory`, `factory:needs-info`, `status:planned`, `blocked:dependency`, `surface:core`, `surface:ui` | `#22`, `#23`, `#24`, `#25`, `#26` | Merge `#22`–`#26` and activate Phase 3 Core Finance; remove `factory:needs-info`, `status:planned`, `blocked:dependency`. |

## Phase 4 — Capture & Shared Expenses

| Issue | Title | Labels | Dependencies | Unblocking Criteria |
| :--- | :--- | :--- | :--- | :--- |
| [#28](https://github.com/K0V4C/Erwin/issues/28) | QR Scanning: Serbian IPS payment & eFiskalizacija receipt parser with review-before-save | `factory`, `factory:needs-info`, `status:planned`, `blocked:dependency`, `blocked:research`, `surface:core`, `surface:ui`, `surface:security` | `#11`, `#22`, `#23` | Merge `#11`, `#22`, `#23` and activate Phase 4; remove `factory:needs-info`, `status:planned`, `blocked:dependency`, `blocked:research`. |
| [#29](https://github.com/K0V4C/Erwin/issues/29) | QR Scanning: Incremental Balkan & European receipt/payment format parsers with fixtures | `factory`, `factory:needs-info`, `status:planned`, `blocked:dependency`, `blocked:research`, `surface:core`, `surface:security` | `#11`, `#28` | Merge `#11`, `#28` and activate Phase 4; remove `factory:needs-info`, `status:planned`, `blocked:dependency`, `blocked:research`. |
| [#30](https://github.com/K0V4C/Erwin/issues/30) | Shared Expenses: Offline Splitwise-style groups, unequal splits & exact zero-sum balances | `factory`, `factory:needs-info`, `status:planned`, `blocked:dependency`, `surface:core`, `surface:ui` | `#22`, `#23`, `#18` | Merge `#22`, `#23`, `#18` and activate Phase 4; remove `factory:needs-info`, `status:planned`, `blocked:dependency`. |
| [#31](https://github.com/K0V4C/Erwin/issues/31) | Shared Expenses: Exact small-group / bounded large-group settlement suggestions & settle-up | `factory`, `factory:needs-info`, `status:planned`, `blocked:dependency`, `blocked:research`, `surface:core`, `surface:ui` | `#12`, `#30` | Merge `#12`, `#30` and activate Phase 4; remove `factory:needs-info`, `status:planned`, `blocked:dependency`, `blocked:research`. |

## Phase 5 — Analytics, Dashboard, Search, Alerts & Data Portability

| Issue | Title | Labels | Dependencies | Unblocking Criteria |
| :--- | :--- | :--- | :--- | :--- |
| [#32](https://github.com/K0V4C/Erwin/issues/32) | Analytics: Daily, monthly, yearly & multi-year financial summaries and accessible charts | `factory`, `factory:needs-info`, `status:planned`, `blocked:dependency`, `surface:core`, `surface:ui` | `#22`, `#23`, `#24`, `#25` | Merge `#22`–`#25` and activate Phase 5; remove `factory:needs-info`, `status:planned`, `blocked:dependency`. |
| [#33](https://github.com/K0V4C/Erwin/issues/33) | Analytics: Month-by-year green/red performance heatmap with period filters & non-color cues | `factory`, `factory:needs-info`, `status:planned`, `blocked:dependency`, `surface:core`, `surface:ui` | `#32`, `#16` | Merge `#32`, `#16` and activate Phase 5; remove `factory:needs-info`, `status:planned`, `blocked:dependency`. |
| [#34](https://github.com/K0V4C/Erwin/issues/34) | Home Dashboard: Configurable widget whiteboard with add/remove/reorder/resize & persistence | `factory`, `factory:needs-info`, `status:planned`, `blocked:dependency`, `surface:core`, `surface:ui` | `#17`, `#19`, `#32`, `#33` | Merge `#17`, `#19`, `#32`, `#33` and activate Phase 5; remove `factory:needs-info`, `status:planned`, `blocked:dependency`. |
| [#35](https://github.com/K0V4C/Erwin/issues/35) | Search: Global Unicode-aware search & filtering across transactions, budgets, savings, investments & splits | `factory`, `factory:needs-info`, `status:planned`, `blocked:dependency`, `blocked:research`, `surface:core`, `surface:ui` | `#13`, `#22`, `#23`, `#24`, `#25`, `#30` | Merge `#13` and all 5 entity slices and activate Phase 5; remove `factory:needs-info`, `status:planned`, `blocked:dependency`, `blocked:research`. |
| [#36](https://github.com/K0V4C/Erwin/issues/36) | Alerts: Spending/budget/goal threshold rules, in-app warnings, local notifications & dedupe | `factory`, `factory:needs-info`, `status:planned`, `blocked:dependency`, `surface:core`, `surface:ui` | `#23`, `#24`, `#26` | Merge `#23`, `#24`, `#26` and activate Phase 5; remove `factory:needs-info`, `status:planned`, `blocked:dependency`. |
| [#37](https://github.com/K0V4C/Erwin/issues/37) | Data Portability: CSV import with column mapping, preview, validation, duplicate handling & atomic commit | `factory`, `factory:needs-info`, `status:planned`, `blocked:dependency`, `surface:core`, `surface:ui`, `surface:security` | `#22`, `#19` | Merge `#22`, `#19` and activate Phase 5; remove `factory:needs-info`, `status:planned`, `blocked:dependency`. |
| [#38](https://github.com/K0V4C/Erwin/issues/38) | Data Portability: Full relational CSV export bundle with formula-safe escaping & faithful re-import | `factory`, `factory:needs-info`, `status:planned`, `blocked:dependency`, `surface:core`, `surface:ui`, `surface:security` | `#37`, `#23`, `#24`, `#25`, `#27`, `#30`, `#34` | Merge all 7 prerequisite slices and activate Phase 5; remove `factory:needs-info`, `status:planned`, `blocked:dependency`. |

## Phase 6 — Localization Rollout

| Issue | Title | Labels | Dependencies | Unblocking Criteria |
| :--- | :--- | :--- | :--- | :--- |
| [#39](https://github.com/K0V4C/Erwin/issues/39) | Localization: Incremental tested Balkan language packs & script/search verification | `factory`, `factory:needs-info`, `status:planned`, `blocked:dependency`, `surface:core`, `surface:ui` | `#20`, `#26`, `#35` | Merge `#20`, `#26`, `#35` and approve target Balkan locale batch; remove `factory:needs-info`, `status:planned`, `blocked:dependency`. |

## Phase 7 — Cloud-Gated & External Integrations (`blocked:cloud`)

Every issue below requires explicit manual owner confirmation (using the non-secret readiness handoff in [`docs/cloud-setup.html`](cloud-setup.html)) **in addition to** all of its code and research dependencies. Keep `factory:needs-info` on each issue until **all** per-issue dependencies AND owner prerequisites are satisfied; only then remove `factory:needs-info` along with the applicable `blocked:cloud`, `blocked:dependency`, and `blocked:research` (for `#45`) labels.

| Issue | Title | Labels | Dependencies | Unblocking Criteria |
| :--- | :--- | :--- | :--- | :--- |
| [#40](https://github.com/K0V4C/Erwin/issues/40) | Cloud Auth: Optional Google, Apple & Email sign-in, linking, recovery & account deletion | `factory`, `factory:needs-info`, `blocked:cloud`, `blocked:dependency`, `area:cloud`, `surface:core`, `surface:ui`, `surface:security` | `#9`, `#26` | Merge `#9`, `#26` **AND** explicit owner confirmation of provider (Supabase/Firebase), enabled OAuth/email methods, and local emulator/dev config. |
| [#41](https://github.com/K0V4C/Erwin/issues/41) | Cloud Sync: Optional authenticated cloud backup/sync with access controls & conflict handling | `factory`, `factory:needs-info`, `blocked:cloud`, `blocked:dependency`, `area:cloud`, `surface:core`, `surface:security` | `#40`, `#19` | Merge `#40`, `#19` **AND** explicit owner confirmation of cloud database & deny-by-default RLS/Security Rules setup. |
| [#42](https://github.com/K0V4C/Erwin/issues/42) | Cloud Collaboration: Shared budgets with member contributions, authorization & offline sync | `factory`, `factory:needs-info`, `blocked:cloud`, `blocked:dependency`, `area:cloud`, `surface:core`, `surface:ui`, `surface:security` | `#41`, `#23` | Merge `#41`, `#23` **AND** explicit owner confirmation of shared-budget schema & membership access rules. |
| [#43](https://github.com/K0V4C/Erwin/issues/43) | Cloud Alerts: Opt-in cloud push notifications for shared budgets & synced thresholds | `factory`, `factory:needs-info`, `blocked:cloud`, `blocked:dependency`, `area:cloud`, `surface:core`, `surface:security` | `#36`, `#42` | Merge `#36`, `#42` **AND** explicit owner confirmation of push messaging setup (FCM/APNs/cloud function credentials). |
| [#44](https://github.com/K0V4C/Erwin/issues/44) | Investments: Live stock/crypto price tracking via confirmed API/proxy with stale indicators | `factory`, `factory:needs-info`, `blocked:cloud`, `blocked:dependency`, `area:cloud`, `surface:core`, `surface:ui`, `surface:security` | `#25`, `#9` | Merge `#25`, `#9` **AND** explicit owner confirmation of market-data provider, licensing/rate-limit terms, and backend proxy or BYOK architecture. |
| [#45](https://github.com/K0V4C/Erwin/issues/45) | Open Banking: Consented read-only PSD2/bank transaction import via licensed provider proxy | `factory`, `factory:needs-info`, `blocked:cloud`, `blocked:dependency`, `blocked:research`, `area:cloud`, `surface:core`, `surface:ui`, `surface:security` | `#14`, `#40`, `#22` | Merge `#14`, `#40`, `#22` **AND** explicit owner confirmation of licensed Open Banking provider contract, regulatory compliance, and backend token-exchange proxy. |
