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

## Compliance

- Erwin must **never** implement live trading, live buying, or live selling of stocks or cryptocurrencies.
- Erwin must **never** facilitate illegal activities.
- Investment features remain strictly informational/read-only tracking and analytics (no brokerage/exchange order-execution or trade-placement APIs).
