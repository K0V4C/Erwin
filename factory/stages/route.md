# Stage: Route (Deterministic Script)

Record routing via `./factory/bin/job set-routing <job-id> --intake-file factory/jobs/<job-id>/intake.md` and run `./factory/bin/route --intake-file factory/jobs/<job-id>/intake.md`.

## External-Contributor Guardrail (Check BEFORE Any Normal Route Verdict)

Check this guardrail **before** acting on `close_invalid_issue`, `request_info`, or `run_pipeline`. Whenever `intake.md` records an external-contributor risk flag, or an existing GitHub submission's Foreman-supplied author is not `@K0V4C` or `@TeodorDjelic` or cannot be verified (fail closed; does not apply to a direct local request marked `source: local` that has no GitHub issue or PR yet):

1. Persist `RISK: high` and the explicit external-contributor risk flag (`intake.md` + `./factory/bin/job set-routing <job-id> --intake-file factory/jobs/<job-id>/intake.md`).
2. Notify `@K0V4C` and `@TeodorDjelic`:
   - Issue-backed job: `./factory/bin/github escalate <job-id> --reason "External contributor requires manual human review"`.
   - PR-only submission without an issue number (since `./factory/bin/github escalate` without an issue only prints a dry run): `gh pr comment <pr> --body "Paging @K0V4C @TeodorDjelic — external contributor detected; parked for manual human review."`.
3. Transition `intake -> route -> needs-human` (`./factory/bin/job transition <job-id> route`, then `./factory/bin/job transition <job-id> needs-human`) and stop for manual human review. Do **not** auto-close, request more info, or advance to `spec`.

## Normal Route Verdict Actions (Apply ONLY When Guardrail Does Not Trigger)

- `close_invalid_issue`: explain and close via `./factory/bin/github close <issue> --job <job-id> --comment-file ...`, then transition to `rejected`.
- `request_info`: use the job-bound GitHub commands (`--job <job-id>`) to comment and add the configured needs-info label. Park the job, confirm the worker is stopped, and finish cleanup. Requeue explicitly with a fresh run when information arrives.
- `run_pipeline`: transition the accepted job to `spec`, then create its isolated worktree (`./factory/bin/worktree create <job-id>`).
