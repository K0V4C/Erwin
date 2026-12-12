# Stage: Approve & Merge / Escalate

Dispatch `approver` (`.github/agents/approver.md`) with `steps.approver` (`gemini-4-neon`, `high`) to write `factory/jobs/<job-id>/decision.md`.

## Approval Guardrails

- **Owner-only auto-accept (hard block):** ONLY auto-accept / auto-merge PRs authored by `@K0V4C` or `@TeodorDjelic`.
- **External-contributor risk & escalation:** If anyone else opens a PR, issue, or contribution (or the author cannot be verified as `@K0V4C` or `@TeodorDjelic`), immediately mark it as a risk factor (external-contributor risk flag), never auto-accept / never auto-merge, and return `VERDICT: ESCALATE` for manual human review by `@K0V4C` and `@TeodorDjelic`.

## Outcomes

- `APPROVE`: sync with `main` and re-run the gate. Transition `approve -> merging`, then use `./factory/bin/github merge-pr <job-id>`. Confirm the PR's remote merge and the issue disposition before `merging -> merged`; retry terminal cleanup, never a blind second merge.
- `ESCALATE`: trigger the `human_escalation` gate via `./factory/bin/github escalate` pinging `@K0V4C` and `@TeodorDjelic` with `decision.md`.
