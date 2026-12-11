# Quality Scorecard

Tracks current verification health and recurring areas to improve.

| Domain | Status | Notes |
| --- | --- | --- |
| App shell & theme | Green | Baseline `ErwinApp`, `AppTheme`, unit + widget tests passing |
| Factory spine (`factory/bin/`) | Green | `worktree`, `route`, `job`, `gate` covered by unit tests |
| CI/CD pipeline | Deferred | Intentionally deferred; local git hooks enforce `./factory/checks.sh` |
