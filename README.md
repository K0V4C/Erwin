# Erwin

**Erwin** is a cross-platform personal finance app for tracking **investments**, **budgets**, **savings goals**, and **shared expenses with friends**.

Built with **Flutter** targeting **Android, iOS, macOS, Linux, Windows** (plus Web).

## Core Capabilities (Planned MVP)

- **Investments** — Track holdings, portfolio allocation, contributions, and performance over time.
- **Budgets** — Organize recurring and everyday spending by category with clear monthly limits and alerts.
- **Savings** — Set savings goals, track progress, and monitor emergency funds or target milestones.
- **Shared Expenses with Friends** — Split bills, track group trips or shared costs, and see clear who-owes-whom balances and settlements.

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

Erwin includes an Open Factory Spec (`factory/factory.yaml`) AI software factory supporting up to **6 parallel isolated git worktrees** (`../Erwin-worktrees/<job-id>`), deterministic validation + behavioral test-diff checks, a cheap pre-review critic, a mandatory 3-model parallel review panel, and a live local dashboard:

```bash
./factory/bin/dashboard             # Live Kanban + artifact viewer + token/spend tracker (http://127.0.0.1:8787)
./factory/bin/worktree slots        # Inspect parallel worktree capacity (default: 6)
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
