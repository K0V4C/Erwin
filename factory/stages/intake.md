# Stage: Intake

For the shared queue, launch the `intake` worker only on an `intake` event from `./factory/bin/dispatch`. That event has already passed admission and authorized intake once. For direct issue-backed starts, use `job init --issue ...` and `job resume <job-id>` before dispatch. A listing from `github queue` is not a reservation. Local requests without issue numbers do not require a GitHub claim.

Output `factory/jobs/<job-id>/intake.md` with exact headers:
- `VERDICT: ACCEPT | NEEDS-INFO | INVALID`
- `RISK: low | medium | high`
- `SURFACES: none | ui | security | ui,security`

## Risk Classification & External-Contributor Precedence

- **Owner-only auto-accept & external-contributor risk:** ONLY PRs authored by `@K0V4C` or `@TeodorDjelic` are eligible for auto-accept / auto-merge. If anyone else opens a PR, issue, or contribution (or the author cannot be verified), immediately mark it as a risk factor (`RISK: high` with an explicit external-contributor risk flag in `intake.md`).
- **Precedence before normal verdict routing:** External-contributor handling runs **before** normal `INVALID`, `NEEDS-INFO`, or `ACCEPT` verdict routing. Whenever an external contributor is detected:
  1. Persist the risk flag (`intake.md` + `./factory/bin/job set-routing <job-id> --intake-file factory/jobs/<job-id>/intake.md`).
  2. Notify `@K0V4C` and `@TeodorDjelic`:
     - Issue-backed job: `./factory/bin/github escalate <job-id> --reason "External contributor requires manual human review"`.
     - PR-only submission without an issue number (since `./factory/bin/github escalate` without an issue number only prints a dry run): comment directly on the PR via `gh pr comment <pr> --body "..."` pinging `@K0V4C` and `@TeodorDjelic`.
  3. Park the job for human review (`./factory/bin/job transition <job-id> route` then `./factory/bin/job transition <job-id> needs-human`) instead of auto-closing (`INVALID`), requesting more info (`NEEDS-INFO`), or advancing to `spec` (`ACCEPT`).
