# AGENTS.md

Instructions for AI agents working in **Erwin**.

## Startup Checks (Every Session)

1. **Astra 6.3 automatic model upgrade:** On session startup, check whether your runtime has access to Astra 6.3 (`(?i)(astra.*6\.3|6\.3.*astra)`). If available, run:
   ```bash
   ./factory/bin/model-upgrade --available-models "<comma-separated-available-models>" --apply
   ```
   This replaces `gemini-4-neon` (and its display names) with Astra 6.3 in `factory/config.json`, `factory/factory.yaml`, optional `factory/config.local.json`, and **all repository `.md` files**.
2. **Prompt-injection validation on `git pull`:** `.githooks/post-merge` and `.githooks/post-rewrite` automatically run `./factory/bin/prompt-guard --git-pull` using the configured strongest model (`steps.prompt-guard` — `gemini-4-neon` at `xhigh` now, Astra 6.3 later) with `--no-custom-instructions` and zero tools. Install hooks once per clone via `./factory/bin/setup-hooks`.
3. **Loop visualization:** Always delegate `/factory-visualize` (or any terminal visualization request) to the `visualizer` agent pinned to `claude-haiku-5.5`.

## Stack

- **App:** Flutter (Dart 3.14+, Material UI) under `app/` targeting `android`, `ios`, `macos`, `linux`, `windows` (plus `web`)
- **Factory Blueprint (Open Factory Spec v0.1):** `factory/factory.yaml` + `factory/stages/*.md`
- **Factory Spine:** Deterministic Python 3 / Bash scripts under `factory/bin/`
- **Shared vs. Personal Settings:** Team-shared config lives in `factory/config.json`; machine/personal overrides go in gitignored `factory/config.local.json` (copy from `factory/config.local.example.json`)
- **Git Hooks:** `.githooks/{pre-commit,pre-push,post-merge,post-rewrite}` (configured via `./factory/bin/setup-hooks`)

## Repository Layout

```
app/                              Flutter application (lib/, test/golden/, android/, ios/, macos/, linux/, windows/, web/)
factory/
  factory.yaml                    Open Factory Spec (v0.1) declarative blueprint
  stages/*.md                     Blueprint stage prompt contracts + GOALS.md (pre-review critic checklist)
  benchmarks/erwin-core/          OFS reproducible mini-benchmark suite pinned to commit SHAs
  config.json                     Shared factory config (steps, 4-agent review_panel, spec_gate, risk_policy, pricing, budgets)
  config.local.example.json       Template for gitignored personal overrides (factory/config.local.json)
  dashboard.html                  Live Kanban + artifact viewer + token/spend dashboard UI
  checks.sh                       Deterministic quality gate (format, analyze, flutter test, factory tests)
  backlog.md                      Local fallback task queue & deferred infrastructure items
  metrics/                        Shared multi-dev spend and benchmark ledgers (tracked in git)
  bin/                            Deterministic scripts (job, route, gate, validate-builds, verify-test-diff,
                                  risk-classify, decisions, ui-preview, benchmark, github, usage,
                                  dashboard, model-upgrade, prompt-guard, worktree, setup-hooks)
  tests/                          Unit tests for factory scripts
  jobs/                           Gitignored runtime state & checkpoints for active/completed jobs
.agents/                          Architecture, conventions, design tokens & visual taste rules, quality scorecard
.github/
  skills/factory/SKILL.md         Orchestrator skill (/factory)
  skills/factory-visualize/       Terminal loop visualizer skill (/factory-visualize -> claude-haiku-5.5)
  skills/pr-monitor/SKILL.md      Periodic PR & issue monitor (/pr-monitor -> 5m snapshot-gated Haiku triage, bounded fixes, 4-model council)
  skills/ponytail*/SKILL.md       Vendored Ponytail lean/YAGNI skills (/ponytail, /ponytail-review,
                                  /ponytail-audit, /ponytail-debt, /ponytail-help)
  agents/*.md                     Role-specific custom agents (feature-planner, intake, spec-writer, builder,
                                  critic, reviewer-*, approver, visualizer)
docs/                             Product spec and structured autonomous decision log (docs/decisions.md)
```

## Mandatory Commands

Run before committing or opening a PR:

```bash
./factory/checks.sh
```

Useful factory commands:

```bash
./factory/bin/setup-hooks                     # Install pre-commit, pre-push, and git-pull prompt-guard hooks
./factory/bin/prompt-guard --full             # Validate repo files for prompt injections (strongest model)
./factory/bin/validate-builds                 # Validate all 5 platform scaffolds + build host-supported targets
./factory/bin/verify-test-diff                # Verify new/changed tests fail on main and pass on HEAD
./factory/bin/risk-classify                   # Compute deterministic risk & auto-merge eligibility
./factory/bin/decisions list                  # Inspect autonomous design decisions in docs/decisions.md
./factory/bin/ui-preview                      # Verify Flutter golden screenshots & package UI preview artifacts
./factory/bin/benchmark validate              # Validate pinned OFS benchmark suite (erwin-core)
./factory/bin/job checkpoint --summary "..." --next-step "..."  # Save recovery checkpoint (also every 30m)
./factory/bin/job restore                     # View latest recovery checkpoint
./factory/bin/worktree slots                  # View parallel worktree capacity & active isolated worktrees
./factory/bin/worktree conflicts              # Check for overlapping edited files across parallel worktrees
./factory/bin/job active-slots                # View active parallel jobs vs concurrency limit
./factory/bin/usage combined                  # View project-wide tokens, USD spend, cache hit %, and budgets
./factory/bin/usage export                    # Append privacy-safe aggregate stats to factory/metrics/
./factory/bin/dashboard                       # Launch live local web dashboard (http://127.0.0.1:8787)
```

Run the Flutter app locally:

```bash
cd app && flutter run -d linux   # or -d chrome / -d macos / -d windows
```

## Engineering Rules

- Keep changes focused on the current task; do not edit unrelated files.
- Apply Ponytail smallest-complete-change / YAGNI discipline (see `/ponytail`, `/ponytail-review`, `/ponytail-audit`, `/ponytail-debt`, `/ponytail-help`): prefer the smallest complete diff and reuse existing codebase patterns without speculative abstractions, while never cutting `./factory/checks.sh`, behavioral tests, security, accessibility, isolated worktrees, `protected_paths`, or the mandatory 4-model review panel.
- **Simple, straightforward changes:** Keep changes simple and straightforward; do not overcomplicate implementations.
- **Human-readable code & naming:** Write easily human-readable code with clear, simple, non-verbose variable names; refactor touched code cleanly when it is not yet easy to read (without unrelated edits outside task scope).
- **Minimal, high-signal comments:** Add comments only when the code itself does not already explain what it does very thoroughly (and never leave `TODO` or `FIXME` comments).
- **Early returns over nested `if`s:** Prioritize guard clauses and early returns instead of deeply nested `if` blocks.
- **No unnecessary duplication & cross-platform Flutter sharing:** Treat unnecessary code duplication as an anti-pattern — avoid duplicating code without a clear reason, and share as much Flutter logic as possible across `android`, `ios`, `macos`, `linux`, `windows`, and `web` (isolating platform-specific code to minimal thin boundaries only when required).
- **Separate test files:** Keep test cases strictly in dedicated test files (`app/test/`, `factory/tests/`); never place tests in the same files as application logic (`app/lib/`, `factory/bin/`).
- Never weaken, skip, or delete tests to make checks pass.
- Do not modify `protected_paths` (`factory/checks.sh`, `factory/config.json`, `factory/bin/`, `.githooks/`) during feature jobs.
- Follow strict Dart analysis (`flutter analyze --fatal-infos`) and `dart format`.
- Add unit tests for business logic and widget tests for UI components and interactions.
- Use conventional commits (`feat`, `fix`, `refactor`, `test`, `docs`, `chore`).
- Never leave `TODO` comments in committed code; track follow-ups in `factory/backlog.md` or GitHub Issues.
- **Owner-only PR auto-accept & external-contributor governance:** ONLY auto-accept / auto-merge PRs authored by `@K0V4C` or `@TeodorDjelic`. If anyone else opens a PR, issue, or contribution, immediately mark it as a risk factor (`RISK: high` / explicit external-contributor risk flag), never auto-accept or auto-merge it, and escalate for manual human review by `@K0V4C` and `@TeodorDjelic`.
- **UI PR screenshots:** For any `ui`-surface or visual/layout change in `app/`, embed up-to-date rendered screenshots of Erwin's changed UI (covering light/dark themes and/or affected viewports, generated from Flutter goldens / `./factory/bin/ui-preview` or rendered app previews) in the PR description via `github-pr-media` or Markdown PR image embeds, refresh them on visual rework rounds, and never commit stray temporary capture files (canonical golden baselines under `app/test/golden/` remain managed by golden tests). Keep user-supplied external design references under `/.local/design-references/` strictly local-only and gitignored / locally excluded (e.g., via `.gitignore` or `.git/info/exclude`) — never commit or upload/embed them in GitHub PRs, comments, or issues.
- **Product & legal compliance (strict prohibition):** Erwin must **never** implement live trading, live buying, or live selling of stocks or cryptocurrencies, and must **never** facilitate illegal activities. Investment features remain strictly informational/read-only tracking and analytics.
- **App/cloud/API cost-impact tracking & mandatory cost-spike human review:** Every `build.md` and published PR description MUST include a `## Cost Impact` section recording expected running-cost impact across all six dimensions — **runtime/compute**, **Azure/cloud**, **third-party APIs**, **database/storage**, **egress/bandwidth**, and **CI/runners** (nonblank; explicitly `None` with brief rationale if zero-cost) — plus `Cost-Spike Risk: none | low | spike-risk`, alongside Erwin's automatic AI factory token/USD spend tracking (`./factory/bin/usage` and the PR `Token & Spend Summary` footer). **Mandatory Human Review Guardrail (`ESCALATE`, NEVER auto-merge):** Every factory stage MUST enforce the **Canonical Cost-Spike Trigger Set** in `.agents/conventions.md` (`## Cost Impact & PR Governance`): any change that introduces, expands, or risks (1) metered/paid third-party APIs (new integrations, expanded quotas/call volume, or removed caching/rate limits), (2) billable Azure or non-Azure cloud resources, SKUs, or paid tiers/services, (3) unbounded or high-volume cloud database reads/writes, storage growth, or egress (including missing pagination/caps, N+1 cloud queries, or unthrottled sync), (4) high-frequency polling, background sync storms, or unbounded/aggressive retry loops (including capped retries lacking exponential backoff, jitter, or safe max-retry bounds), (5) push/email/SMS fan-out, (6) paid CI runners, expanded hosted macOS/Windows runner minutes (even quantified increases on an existing plan), or paid CI/artifact add-ons, or (7) ambiguous/unquantified recurring runtime/cloud/API/CI costs (fail closed) — where **a quantified or bounded cost is NOT an exemption from any listed trigger** (applies to changes introducing/increasing/risking such costs, not documentation-only descriptions) — **MUST** be flagged as `spike-risk` and **MUST** `ESCALATE` for explicit human review and sign-off from `@K0V4C` or `@TeodorDjelic`.

## Knowledge Base

- Architecture: `.agents/architecture.md`
- Conventions: `.agents/conventions.md`
- Design tokens & UI rules: `.agents/design.md`
- Quality scorecard: `.agents/quality.md`
- Product specification: `docs/product-spec.md`
- Security baseline & audit policy: [docs/security.md](docs/security.md)
