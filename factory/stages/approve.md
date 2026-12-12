# Stage: Approve & Merge / Escalate

Before dispatching `approver` (`.github/agents/approver.md`) with `steps.approver` (`gemini-4-neon`, `high`), the Foreman MUST fetch the verified creator login from GitHub metadata for the bound PR (e.g., `gh pr view <pr> --json author -q .author.login`) and supply it to `approver` to write `factory/jobs/<job-id>/decision.md`.

## Approval Guardrails

- **Verified PR metadata requirement:** Pass the bound PR's verified GitHub creator login (`gh pr view <pr> --json author -q .author.login`) explicitly to `approver`. Do NOT infer ownership from issue text, commit authors, or the account running the factory.
- **Owner-only auto-accept (hard block):** ONLY auto-accept / auto-merge PRs whose verified GitHub PR creator login is `@K0V4C` or `@TeodorDjelic`. Missing or unverifiable metadata is a hard block (`ESCALATE`).
- **External-contributor risk & escalation (preserved across PR ownership):** If anyone else opens a PR, issue, or contribution (or the author cannot be verified as `@K0V4C` or `@TeodorDjelic`), OR if any prior stage (such as `intake.md`) recorded an external-contributor risk flag — even if `@K0V4C` or `@TeodorDjelic` later opens the PR carrying an external contribution — preserve the external-contributor risk flag, never auto-accept / never auto-merge, and return `VERDICT: ESCALATE` for manual human review by `@K0V4C` and `@TeodorDjelic`.

## Outcomes

- `APPROVE`: sync with `main` and re-run the gate. Transition `approve -> merging`, then use `./factory/bin/github merge-pr <job-id>`. Confirm the PR's remote merge and the issue disposition before `merging -> merged`; retry terminal cleanup, never a blind second merge.
- `ESCALATE`: trigger the `human_escalation` gate via `./factory/bin/github escalate` pinging `@K0V4C` and `@TeodorDjelic` with `decision.md` (for PR-only submissions without an issue number, `github escalate` only prints a dry run — comment directly on the PR via `gh pr comment <pr>` pinging `@K0V4C` and `@TeodorDjelic` with the escalation summary).
