# Stage: Approve & Merge / Escalate

Dispatch `approver` (`.github/agents/approver.md`) with `steps.approver` (`gemini-4-neon`, `high`) to write `factory/jobs/<job-id>/decision.md`.

- `APPROVE`: sync branch with `main`, re-run `./factory/bin/gate <job-id>`, and merge PR via `./factory/bin/github merge-pr`.
- `ESCALATE`: trigger the `human_escalation` gate via `./factory/bin/github escalate` pinging `@K0V4C` and `@TeodorDjelic` with `decision.md`.
