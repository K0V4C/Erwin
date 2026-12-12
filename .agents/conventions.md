# Conventions

## Dart & Flutter

- Enforce `dart format` and `flutter analyze --fatal-infos`.
- Keep changes simple; do not overcomplicate code or control flow.
- Code must be easily human-readable — if a function, widget, or flow is hard to read, refactor it cleanly.
- Keep variable names human-readable and simple, not overly verbose.
- Prioritize early returns (guard clauses) over nested `if` statements.
- Write comments **only** when the code itself does not thoroughly explain what it does (and why).
- Treat unnecessary code duplication as an anti-pattern — reuse shared logic whenever duplication is not genuinely justified, and maximize shared Flutter logic across all target platforms (`android`, `ios`, `macos`, `linux`, `windows`, `web`).
- Prefer `const` constructors, `final` local variables, single quotes, and explicit types on public APIs.
- Avoid `print()` in application code.
- Keep widgets small and composable; extract reusable components when a build method grows past ~80 lines.

## Testing

- Always place test cases in separate test files (e.g., under `app/test/` or `factory/tests/`); never mix tests into application logic files.
- Unit tests (`app/test/...`) cover pure logic, models, and repositories.
- Widget tests verify rendered output, callbacks, error/empty states, and user interactions.
- Test real behavior, never source-string grepping.

## Domain, Security & Cost Guardrails

- **No live trading or illegal activities:** Never add live trading, live buying, or live selling of crypto or stocks, or any illegal functionality.
- **Background tracking storage:** Use whichever local persistence format is optimal (local database, CSV, or hybrid) for background tracking logic.
- **Azure-ready app boundaries:** Design app-side service contracts and adapters so future **Azure** cloud services can plug in cleanly, without setting up or provisioning Azure infrastructure in this repository.
- **Security & zero-knowledge user data:** Harden against common and uncommon attacks (strict parameterized SQL queries against SQLi, input validation, path/CSV/auth/access-control safety) and run periodic security audits. Use salted memory-hard password hashing (Argon2id) and vetted encryption algorithms so operators (`@K0V4C`, `@TeodorDjelic`) can never read user financial data or obtain passwords, while supporting secure password reset and email change flows.
- **Cost tracking & cost-spike human review:** Document expected runtime/cloud/API/CI cost impact in PRs; any change that could cause app operating or cloud costs to spike **MUST** require explicit human review (`ESCALATE`, never auto-merge).

## Git & Branches

- Factory jobs run in isolated worktrees under `../Erwin-worktrees/<job-id>` on `factory/<job-id>` branches.
- Conventional commit messages: `type(scope): concise summary`.
- All commits and pushes must pass `./factory/checks.sh`.
