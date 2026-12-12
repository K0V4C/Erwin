# Stage: Approve & Merge / Escalate

Dispatch `approver` (`.github/agents/approver.md`) with `steps.approver` (`gemini-4-neon`, `high`) to write `factory/jobs/<job-id>/decision.md`.

- `APPROVE`: sync with `main` and re-run the gate. Transition `approve -> merging`, then use `./factory/bin/github merge-pr <job-id>`. Confirm the PR's remote merge and the issue disposition before `merging -> merged`; retry terminal cleanup, never a blind second merge.
- `ESCALATE`: trigger the `human_escalation` gate via `./factory/bin/github escalate` pinging `@K0V4C` and `@TeodorDjelic` with `decision.md`.
