# Stage: Route (Deterministic Script)

Run `./factory/bin/route --intake-file factory/jobs/<job-id>/intake.md` and record routing via `./factory/bin/job set-routing <job-id> --intake-file factory/jobs/<job-id>/intake.md`.

- `close_invalid_issue`: post explanation comment and close the GitHub issue via `./factory/bin/github close <issue> --comment-file ...`, then transition job to `rejected`.
- `request_info`: post clarifying questions via `./factory/bin/github comment`, label `factory:needs-info`, and pause in `needs-info`.
- `run_pipeline`: create isolated worktree (`./factory/bin/worktree create <job-id>`) and transition to `spec`.
