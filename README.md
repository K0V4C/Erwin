# Erwin

**Erwin** is a cross-platform personal finance app for tracking **investments**, **budgets**, **savings goals**, and **shared expenses with friends**.

Built with **Flutter** targeting **Android, iOS, macOS, Linux, Windows** (plus Web).

## Core Capabilities (Planned MVP)

- **Investments** — Track holdings, portfolio allocation, contributions, and performance over time.
- **Budgets** — Organize recurring and everyday spending by category with clear monthly limits and alerts.
- **Savings** — Set savings goals, track progress, and monitor emergency funds or target milestones.
- **Shared Expenses with Friends** — Split bills, track group trips or shared costs, and see clear who-owes-whom balances and settlements.

## Feature Tracking Board

*Snapshot as of `main` (`586cbdb`). For live status, see [GitHub Issues](https://github.com/K0V4C/Erwin/issues); for dependencies and per-issue unblocking criteria, see [`docs/roadmap.md`](docs/roadmap.md).*

### Done (Merged on `main`)

| Area | Issues | Repository Paths / Scope |
| :--- | :--- | :--- |
| **6-Platform CI/CD Build Matrix (PR build validation only)** | [#8](https://github.com/K0V4C/Erwin/issues/8) | [`.github/workflows/erwin-builds.yml`](.github/workflows/erwin-builds.yml), [`docs/ci.md`](docs/ci.md) |
| **Cloud Setup Guide, Product Spec & Roadmap** | [#9](https://github.com/K0V4C/Erwin/issues/9) | [`docs/cloud-setup.html`](docs/cloud-setup.html), [`docs/product-spec.md`](docs/product-spec.md), [`docs/roadmap.md`](docs/roadmap.md) |
| **Research Specifications** | [#11](https://github.com/K0V4C/Erwin/issues/11)–[#15](https://github.com/K0V4C/Erwin/issues/15), [#68](https://github.com/K0V4C/Erwin/issues/68) | [`docs/research/`](docs/research/): QR receipt/payment standards ([#11](https://github.com/K0V4C/Erwin/issues/11)), shared-expense settlement ([#12](https://github.com/K0V4C/Erwin/issues/12)), Balkan localization ([#13](https://github.com/K0V4C/Erwin/issues/13)), Open Banking feasibility ([#14](https://github.com/K0V4C/Erwin/issues/14)), post-quantum cloud security ([#15](https://github.com/K0V4C/Erwin/issues/15)), team/agent messaging board evaluation ([#68](https://github.com/K0V4C/Erwin/issues/68)) |
| **UI Foundation & Theme Catalog** | [#16](https://github.com/K0V4C/Erwin/issues/16) | [`app/lib/core/theme/app_theme.dart`](app/lib/core/theme/app_theme.dart), [`app/lib/core/widgets/`](app/lib/core/widgets/), [`app/lib/features/catalog/component_catalog_screen.dart`](app/lib/features/catalog/component_catalog_screen.dart) |
| **Adaptive 5-Destination Mobile & Desktop Shell** | [#17](https://github.com/K0V4C/Erwin/issues/17) | [`app/lib/core/navigation/`](app/lib/core/navigation/) |
| **Core Domain Primitives (Money, IDs, Periods)** | [#18](https://github.com/K0V4C/Erwin/issues/18) | [`app/lib/core/domain/`](app/lib/core/domain/) |
| **Factory Standards, UI Screenshots & 4-Model Review Panel** | [#46](https://github.com/K0V4C/Erwin/issues/46), [#49](https://github.com/K0V4C/Erwin/issues/49), [#71](https://github.com/K0V4C/Erwin/issues/71), [#78](https://github.com/K0V4C/Erwin/issues/78) | Ponytail YAGNI discipline ([#46](https://github.com/K0V4C/Erwin/issues/46)), readability/sharing/test-separation standards ([#49](https://github.com/K0V4C/Erwin/issues/49)), UI PR screenshots rule ([#71](https://github.com/K0V4C/Erwin/issues/71)), 4-slot review panel & Haiku intake routing ([#78](https://github.com/K0V4C/Erwin/issues/78)) |
| **Product & Legal Compliance Prohibition** | [#76](https://github.com/K0V4C/Erwin/issues/76) | Strict no-live-trading / no-illegal-activities boundary across [`AGENTS.md`](AGENTS.md), [`docs/product-spec.md`](docs/product-spec.md), [`.agents/architecture.md`](.agents/architecture.md), [`.agents/conventions.md`](.agents/conventions.md) |

### In Progress / Awaiting Review or Spec Approval

| Issue | Scope | Status / PR |
| :--- | :--- | :--- |
| [#10](https://github.com/K0V4C/Erwin/issues/10) | Syncthing-safe user-selected data directory storage research | [PR #54](https://github.com/K0V4C/Erwin/pull/54) |
| [#19](https://github.com/K0V4C/Erwin/issues/19) | Core Storage: offline-first local repository, schema migrations & atomic persistence | Spec awaiting human approval |
| [#20](https://github.com/K0V4C/Erwin/issues/20) | Localization Phase A: i18n framework, English baseline & locale formatting | Spec awaiting human approval |
| [#69](https://github.com/K0V4C/Erwin/issues/69) | Claim ownership research | Spec awaiting review |
| [#72](https://github.com/K0V4C/Erwin/issues/72) | Azure-ready app-side contracts | Spec awaiting human approval |
| [#74](https://github.com/K0V4C/Erwin/issues/74) | Security baseline & ongoing tracker | [PR #83](https://github.com/K0V4C/Erwin/pull/83) |
| [#77](https://github.com/K0V4C/Erwin/issues/77) | Cost tracking & cost-spike human review governance | [PR #80](https://github.com/K0V4C/Erwin/pull/80) |

### To-Do (Planned — Local-First Phases 2–6)

| Phase / Track | Issues | Scope | Dependencies |
| :--- | :--- | :--- | :--- |
| **Phase 2 (Core Foundation)** | [#21](https://github.com/K0V4C/Erwin/issues/21) | Optional user-selected data directory & Syncthing-safe sync *(Phase 2 slices `#16`–`#20` are listed in Done / In Progress above)* | Depends on [#10](https://github.com/K0V4C/Erwin/issues/10) and [#19](https://github.com/K0V4C/Erwin/issues/19) (`#17` merged) |
| **Phase 3 (Core Finance)** | [#22](https://github.com/K0V4C/Erwin/issues/22)–[#27](https://github.com/K0V4C/Erwin/issues/27) | Expenses ([#22](https://github.com/K0V4C/Erwin/issues/22)), Budgets ([#23](https://github.com/K0V4C/Erwin/issues/23)), Savings ([#24](https://github.com/K0V4C/Erwin/issues/24)), Manual Read-Only Investments ([#25](https://github.com/K0V4C/Erwin/issues/25)), Profile & Settings ([#26](https://github.com/K0V4C/Erwin/issues/26)), Floating `+` Quick Entry ([#27](https://github.com/K0V4C/Erwin/issues/27)) | Mostly unblocked once [#19](https://github.com/K0V4C/Erwin/issues/19) Core Storage merges (see intra-phase dependencies in [`docs/roadmap.md`](docs/roadmap.md)) |
| **Phase 4 (Capture & Shared Expenses)** | [#28](https://github.com/K0V4C/Erwin/issues/28)–[#31](https://github.com/K0V4C/Erwin/issues/31) | Serbian & Balkan/EU QR scanning ([#28](https://github.com/K0V4C/Erwin/issues/28)–[#29](https://github.com/K0V4C/Erwin/issues/29)), Offline shared expenses & settlement suggestions ([#30](https://github.com/K0V4C/Erwin/issues/30)–[#31](https://github.com/K0V4C/Erwin/issues/31)) | Research `#11`–`#12` merged; blocked on [#19](https://github.com/K0V4C/Erwin/issues/19) and prerequisite Phase 3 slices |
| **Phase 5 (Analytics, Dashboard, Search, Alerts & Data Portability)** | [#32](https://github.com/K0V4C/Erwin/issues/32)–[#38](https://github.com/K0V4C/Erwin/issues/38) | Summaries ([#32](https://github.com/K0V4C/Erwin/issues/32)), performance heatmap ([#33](https://github.com/K0V4C/Erwin/issues/33)), configurable Home whiteboard ([#34](https://github.com/K0V4C/Erwin/issues/34)), global Unicode search ([#35](https://github.com/K0V4C/Erwin/issues/35)), offline/local alerts ([#36](https://github.com/K0V4C/Erwin/issues/36)), CSV import & full relational CSV export ([#37](https://github.com/K0V4C/Erwin/issues/37)–[#38](https://github.com/K0V4C/Erwin/issues/38)) | Blocked on [#19](https://github.com/K0V4C/Erwin/issues/19) and prerequisite Phase 3–4 slices |
| **Phase 6 (Localization Rollout)** | [#39](https://github.com/K0V4C/Erwin/issues/39) | Incremental tested Balkan language packs | Depends on [#20](https://github.com/K0V4C/Erwin/issues/20), [#26](https://github.com/K0V4C/Erwin/issues/26), [#35](https://github.com/K0V4C/Erwin/issues/35) |
| **Additional Planned Local-First Track** | [#73](https://github.com/K0V4C/Erwin/issues/73) | Storage: Optimal background tracking persistence (local database / CSV / optimal format) | Depends on [#19](https://github.com/K0V4C/Erwin/issues/19) (`blocked:dependency`) |

### To-Do (Cloud-Blocked — Phase 7, `blocked:cloud`)

All Phase 7 issues (`#40`–`#45`) remain `blocked:cloud` until the owner explicitly confirms the target cloud provider and provisioning readiness (see [`docs/roadmap.md`](docs/roadmap.md) and [`docs/cloud-setup.html`](docs/cloud-setup.html), §9 "Non-Secret Readiness Handoff Template", which currently documents Supabase/Firebase readiness checks) **and** all per-issue prerequisites listed in the table below are met. Azure is the planned target direction associated with [#72](https://github.com/K0V4C/Erwin/issues/72), not a provisioning workflow documented in `docs/cloud-setup.html`.

| Issue | Scope | Prerequisite Slices |
| :--- | :--- | :--- |
| [#40](https://github.com/K0V4C/Erwin/issues/40) | Optional Cloud Auth (Google, Apple, Email) | `#9` (merged), [#26](https://github.com/K0V4C/Erwin/issues/26) |
| [#41](https://github.com/K0V4C/Erwin/issues/41) | Optional Cloud Sync & Backup | [#40](https://github.com/K0V4C/Erwin/issues/40), [#19](https://github.com/K0V4C/Erwin/issues/19) |
| [#42](https://github.com/K0V4C/Erwin/issues/42) | Shared Budgets (account-only collaborative budgets) | [#41](https://github.com/K0V4C/Erwin/issues/41), [#23](https://github.com/K0V4C/Erwin/issues/23) |
| [#43](https://github.com/K0V4C/Erwin/issues/43) | Opt-In Cloud Push Alerts | [#36](https://github.com/K0V4C/Erwin/issues/36), [#42](https://github.com/K0V4C/Erwin/issues/42) |
| [#44](https://github.com/K0V4C/Erwin/issues/44) | Optional Live Investment Prices (strictly informational/read-only) | [#25](https://github.com/K0V4C/Erwin/issues/25), `#9` (merged) |
| [#45](https://github.com/K0V4C/Erwin/issues/45) | Licensed Read-Only Open Banking Import | `#14` (merged), [#40](https://github.com/K0V4C/Erwin/issues/40), [#22](https://github.com/K0V4C/Erwin/issues/22) |

## Repository Structure

```text
app/              Flutter application (Android, iOS, macOS, Linux, Windows, Web)
docs/             Product specification (docs/product-spec.md) & decision log (docs/decisions.md)
factory/          Open Factory Spec blueprint, deterministic scripts, quality gates, dashboard & benchmarks
.agents/          Architecture, coding conventions, Material 3 design tokens & visual taste rules
.github/          Custom AI role agents & /factory skills
```

## Quick Start

### Prerequisites
- Flutter SDK (Dart 3.14+)
- Python 3 (stdlib only — no external Python dependencies)
- GitHub CLI (`gh`) for automated issue/PR operations

### Run the App Locally

```bash
cd app
flutter pub get
flutter run -d linux     # or -d chrome / -d macos / -d windows / -d android / -d ios
```

### Run Quality Gates & Tests

```bash
./factory/bin/setup-hooks   # Install pre-commit, pre-push, and git-pull prompt-guard hooks
./factory/checks.sh         # Dart format, flutter analyze --fatal-infos, Flutter + golden tests, factory tests
```

## Software Factory Workflow

Erwin's Open Factory Spec (`factory/factory.yaml`) defaults to **12 isolated Git worktrees** (`../Erwin-worktrees/<job-id>`) and **6 active jobs**. Paused jobs can keep their checkouts without using an active-job slot. The factory includes deterministic validation, behavioral test-diff checks, a pre-review critic, a mandatory 4-model parallel review panel, and a live local dashboard:

```bash
./factory/bin/dashboard             # Live Kanban + artifact viewer + token/spend tracker (http://127.0.0.1:8787)
./factory/bin/worktree slots        # Inspect worktree capacity (default: 12)
./factory/bin/job active-slots      # Inspect capacity after both limits are applied
./factory/bin/worktree conflicts    # Detect overlapping edited files across active parallel worktrees
./factory/bin/usage combined        # View project-wide token & USD spend across contributors
```

Personal machine overrides (such as custom model picks or lower concurrency) can be placed in gitignored `factory/config.local.json` (copied from `factory/config.local.example.json`).

When multiple factories share the issue queue, update **all** workers before
enabling dispatch. Each issue-backed job must own its remote Git claim before
intake. Claims survive approval waits and have no automatic expiry. To inspect
a blocked issue, run `./factory/bin/job claim-status <issue-number>`; see the
[operator recovery procedure](.github/skills/factory/SKILL.md#issue-claims-and-operator-recovery)
before attempting takeover. A `busy` issue is not an error; an unknown owner
or an unreachable GitHub service is not an empty queue.

## License

See [LICENSE](LICENSE).
