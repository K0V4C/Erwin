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
  config.json                     Shared factory config (steps, 3-agent review_panel, spec_gate, risk_policy, pricing, budgets)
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
- Keep code changes simple and straightforward — do not overcomplicate implementations.
- Keep code easily human-readable; if code is hard to follow, refactor it until it reads clearly.
- Keep variable names human-readable and simple, not overly verbose.
- Prioritize early returns (guard clauses) over nested `if` statements.
- Add comments **only** when the code itself does not already explain what it does thoroughly.
- Avoid unnecessary code duplication (duplication without a clear reason is an anti-pattern), and share as much Flutter logic as possible across all target platforms (`android`, `ios`, `macos`, `linux`, `windows`, `web`).
- Keep test cases in separate test files (e.g., under `app/test/` or `factory/tests/`); never place tests in the same files as application logic.
- Apply Ponytail smallest-complete-change / YAGNI discipline (see `/ponytail`, `/ponytail-review`, `/ponytail-audit`, `/ponytail-debt`, `/ponytail-help`): prefer the smallest complete diff and reuse existing codebase patterns without speculative abstractions, while never cutting `./factory/checks.sh`, behavioral tests, security, accessibility, isolated worktrees, `protected_paths`, or the mandatory 3-model review panel.
- **No live trading or illegal activity:** Erwin must never implement live trading, live buying, or live selling of crypto or stocks, and must never facilitate illegal activities. Investments remain strictly informational tracking and analytics.
- **Background tracking persistence:** Store background tracking data using whichever local persistence format is optimal for the task (local database, CSV, or an optimal hybrid).
- **Azure-ready app abstractions only:** Cloud services Erwin lacks will live on **Microsoft Azure**. Design clean app-side interfaces and communication boundaries so Azure backends can be plugged in later, without provisioning or setting up Azure infrastructure yourself.
- **Ongoing security, zero-knowledge DB storage & account flows:** Erwin must be resilient to common and uncommon attacks (including SQL injection via strict parameterized queries, input validation, path/CSV/XSS/CSRF/IDOR hardening) with ongoing periodic security audits throughout development. User accounts and synced financial data must follow database & cryptographic best practices (Argon2id salted unretrievable passwords, vetted AEAD client-side encryption) so neither `@K0V4C` nor `@TeodorDjelic` can ever read user data or obtain passwords, while still supporting secure **password reset** and **email change** flows (see `#74`).
- **App/infrastructure cost tracking & mandatory human review on cost-spike risk:** Track expected app/cloud/API/CI cost impact explicitly in `spec.md`, `build.md`, and PR descriptions (alongside factory AI token/USD spend via `./factory/bin/usage` and `factory/metrics/`). If **any** PR or change could cause the app's operating, cloud (Azure), third-party API, database/storage/egress, polling/fan-out, or CI/CD **price to spike**, the factory **MUST** flag the cost-spike risk on the PR, never auto-merge, and **require explicit human review and approval from `@K0V4C` / `@TeodorDjelic`**.
- Never weaken, skip, or delete tests to make checks pass.
- Do not modify `protected_paths` (`factory/checks.sh`, `factory/config.json`, `factory/bin/`, `.githooks/`) during feature jobs.
- Follow strict Dart analysis (`flutter analyze --fatal-infos`) and `dart format`.
- Add unit tests for business logic and widget tests for UI components and interactions.
- Use conventional commits (`feat`, `fix`, `refactor`, `test`, `docs`, `chore`).
- Never leave `TODO` comments in committed code; track follow-ups in `factory/backlog.md` or GitHub Issues.
- **Owner-only PR auto-accept & external-contributor governance:** ONLY auto-accept / auto-merge PRs authored by `@K0V4C` or `@TeodorDjelic`. If anyone else opens a PR, issue, or contribution, immediately mark it as a risk factor (`RISK: high` / explicit external-contributor risk flag), never auto-accept or auto-merge it, and escalate for manual human review by `@K0V4C` and `@TeodorDjelic`.
- **UI PR screenshots:** For any `ui`-surface or visual/layout change in `app/`, embed up-to-date rendered screenshots of Erwin's changed UI (covering light/dark themes and/or affected viewports, generated from Flutter goldens / `./factory/bin/ui-preview` or rendered app previews) in the PR description via `github-pr-media` or Markdown PR image embeds, refresh them on visual rework rounds, and never commit stray temporary capture files (canonical golden baselines under `app/test/golden/` remain managed by golden tests). Keep user-supplied external design references under `/.local/design-references/` strictly local-only and gitignored / locally excluded (e.g., via `.gitignore` or `.git/info/exclude`) — never commit or upload/embed them in GitHub PRs, comments, or issues.

## Knowledge Base

- Architecture: `.agents/architecture.md`
- Conventions: `.agents/conventions.md`
- Design tokens & UI rules: `.agents/design.md`
- Quality scorecard: `.agents/quality.md`
- Product specification: `docs/product-spec.md`
