# Conventions

## Dart & Flutter

- Enforce `dart format` and `flutter analyze --fatal-infos`.
- Prefer `const` constructors, `final` local variables, single quotes, and explicit types on public APIs.
- Avoid `print()` in application code.
- Keep widgets small and composable; extract reusable components when a build method grows past ~80 lines.
- Keep changes simple and straightforward; do not overcomplicate implementations.
- Write easily human-readable code; refactor touched code cleanly when it is not yet easy to read (within task scope).
- Use simple, clear, human-readable variable names; avoid overly verbose or cryptic identifiers.
- Add comments only when the code itself does not already explain what it does very thoroughly (minimal, high-signal comments only).
- Prioritize guard clauses and early returns instead of deeply nested `if` blocks.
- Treat unnecessary code duplication as an anti-pattern and maximize shared cross-platform Flutter logic across `android`, `ios`, `macos`, `linux`, `windows`, and `web` (isolating platform-specific behavior to minimal thin boundaries only when required).

## Testing

- Unit tests (`app/test/...`) cover pure logic, models, and repositories.
- Widget tests verify rendered output, callbacks, error/empty states, and user interactions.
- Test real behavior, never source-string grepping.
- Always keep test cases strictly in dedicated test files (`app/test/`, `factory/tests/`); never place tests in the same files as application logic (`app/lib/`, `factory/bin/`).
- Security-sensitive code (SQL, file paths, CSV, QR, deep links, auth, crypto, network) must include behavioral security regression tests in separate test files under `app/test/` aligned with [docs/security.md](../docs/security.md).

## Git & Branches

- Factory jobs run in isolated worktrees under `../Erwin-worktrees/<job-id>` on `factory/<job-id>` branches.
- Conventional commit messages: `type(scope): concise summary`.
- All commits and pushes must pass `./factory/checks.sh`.

## Compliance

- Erwin must **never** implement live trading, live buying, or live selling of stocks or cryptocurrencies.
- Erwin must **never** facilitate illegal activities.
- Investment features remain strictly informational/read-only tracking and analytics (no brokerage/exchange order-execution or trade-placement APIs).

## Cost Impact & PR Governance

- Every job's `build.md` and published PR description MUST include a `## Cost Impact` section alongside Erwin's automatic AI factory token/USD spend tracking (`./factory/bin/usage` and the PR `Token & Spend Summary` footer):
  - `Cost-Spike Risk`: `none` | `low` | `spike-risk`
  - Nonblank, diff-accurate entries for all six operational dimensions: `Runtime / Compute`, `Azure / Cloud`, `Third-Party APIs`, `Database / Storage`, `Egress / Bandwidth`, and `CI / Runners` (state `None` with brief rationale for zero-cost PRs; never omit the section), plus `AI Factory Spend` (noting automatic `./factory/bin/usage` PR footer attribution).
- On rework rounds that change cost posture or fix cost disclosures (including combined visual + cost rework, superseding earlier "refresh only `## UI Screenshots`" mirror wording), update `build.md` and refresh **only** the `## Cost Impact` and/or `## UI Screenshots` section(s) in the existing PR body via `gh pr view` / `gh pr edit --body-file` while preserving all other body content, `Closes #<N>`, the exact job claim marker `<!-- erwin-claim:<claim-sha> -->`, and the `Token & Spend Summary` footer.
- **Cost-safe defaults:** Prefer offline-first/local execution, bounded pagination and query caps, debouncing, response caching, explicit timeouts and rate limits, and bounded exponential backoff with jitter and safe max-retry caps.
- **Canonical Cost-Spike Trigger Set (Mandatory Human Review — `ESCALATE`, NEVER auto-merge):** Every factory stage (`intake`, `builder`, `GOALS.md` `G7`, `reviewer-code`, `reviewer-security`, and `approver`) MUST enforce this exact trigger set for any change that introduces, expands, or risks recurring running costs (not documentation-only edits that merely describe the triggers). **A quantified or bounded cost is NOT an exemption from any listed trigger.** Any matching PR MUST be marked `Cost-Spike Risk: spike-risk` and escalated (`VERDICT: ESCALATE`) for explicit human review and sign-off from `@K0V4C` or `@TeodorDjelic`:
  1. **Metered or paid third-party APIs:** new integrations, expanded quotas or call volume, or removed caching/rate limits.
  2. **Billable Azure or non-Azure cloud resources:** new or upgraded SKUs, paid tiers, or billable cloud services.
  3. **Unbounded or high-volume database, storage, or egress:** unbounded OR high-volume cloud DB reads/writes, storage growth, or network egress (including missing pagination, missing caps, N+1 cloud queries, or unthrottled sync; quantified or bounded high-volume operations are NOT exempt).
  4. **High-frequency polling, background sync storms, or aggressive/unbounded retry loops:** including capped retry loops lacking exponential backoff, jitter, or safe max-retry bounds.
  5. **Push notification, email, or SMS fan-out.**
  6. **Paid CI runners, expanded hosted minutes, or CI add-ons:** paid runners, expanded hosted macOS/Windows runner minutes (even quantified increases on an existing plan), or paid CI/artifact add-ons.
  7. **Ambiguous or unquantified recurring runtime/cloud/API/CI cost impact:** fail closed — if spike risk cannot be ruled out, treat as `spike-risk`.
