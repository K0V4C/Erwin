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
