# Stage: Route (Deterministic Script)

Run `./factory/bin/route --intake-file factory/jobs/<job-id>/intake.md` and record routing via `./factory/bin/job set-routing <job-id> --intake-file factory/jobs/<job-id>/intake.md`.

- `close_invalid_issue`: explain and close via `./factory/bin/github close <issue> --job <job-id> --comment-file ...`, then transition to `rejected`.
- `request_info`: use the job-bound GitHub commands (`--job <job-id>`) to comment and add the configured needs-info label. Park the job, confirm the worker is stopped, and finish cleanup. Requeue explicitly with a fresh run when information arrives.
- `run_pipeline`: transition the accepted job to `spec`, then create its isolated worktree (`./factory/bin/worktree create <job-id>`).
