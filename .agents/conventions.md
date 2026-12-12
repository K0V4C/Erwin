# Conventions

## Dart & Flutter

- Enforce `dart format` and `flutter analyze --fatal-infos`.
- Prefer `const` constructors, `final` local variables, single quotes, and explicit types on public APIs.
- Avoid `print()` in application code.
- Keep widgets small and composable; extract reusable components when a build method grows past ~80 lines.

## Testing

- Unit tests (`app/test/...`) cover pure logic, models, and repositories.
- Widget tests verify rendered output, callbacks, error/empty states, and user interactions.
- Test real behavior, never source-string grepping.

## Git & Branches

- Factory jobs run in isolated worktrees under `../Erwin-worktrees/<job-id>` on `factory/<job-id>` branches.
- Conventional commit messages: `type(scope): concise summary`.
- All commits and pushes must pass `./factory/checks.sh`.

## Cost Impact & PR Governance

- Every job's `build.md` and published PR description MUST include a `## Cost Impact` section alongside Erwin's automatic AI factory token/USD spend tracking (`./factory/bin/usage` and the PR `Token & Spend Summary` footer):
  - `Cost-Spike Risk`: `none` | `low` | `spike-risk`
  - Explicit entries for all six operational dimensions: `Runtime / Compute`, `Azure / Cloud`, `Third-Party APIs`, `Database / Storage`, `Egress / Bandwidth`, and `CI / Runners` (state `None` with brief rationale for zero-cost PRs; never omit the section), plus `AI Factory Spend` (noting automatic `./factory/bin/usage` PR footer attribution).
- On rework rounds that change cost posture or fix cost disclosures, update `build.md` and refresh **only** the `## Cost Impact` section (plus `## UI Screenshots` if applicable) in the existing PR body via `gh pr view` / `gh pr edit` while preserving `Closes #<N>`, `<!-- erwin-claim:<sha> -->`, and the `Token & Spend Summary` footer.
- **Cost-safe defaults:** Prefer offline-first/local execution, bounded pagination and query caps, response caching, explicit timeouts and rate limits, and bounded exponential backoff with jitter and max-retry caps.
- **Mandatory cost-spike guardrail (`ESCALATE`, NEVER auto-merge):** Any change introducing or risking metered/paid third-party APIs, billable Azure resources/tiers, unbounded cloud DB reads/writes/storage/egress, high-frequency polling/unbounded retries, push/email/SMS fan-out, paid CI runners/add-ons, or uncertain recurring costs (fail closed) MUST be marked `Cost-Spike Risk: spike-risk` and escalated for explicit human review and sign-off from `@K0V4C` or `@TeodorDjelic`.
