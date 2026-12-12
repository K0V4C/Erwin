# Stage: Intake

For the shared queue, launch the `intake` worker only on an `intake` event from `./factory/bin/dispatch`. That event has already passed admission and authorized intake once. For direct issue-backed starts, use `job init --issue ...` and `job resume <job-id>` before dispatch. A listing from `github queue` is not a reservation. Local requests without issue numbers do not require a GitHub claim.

Output `factory/jobs/<job-id>/intake.md` with exact headers:
- `VERDICT: ACCEPT | NEEDS-INFO | INVALID`
- `RISK: low | medium | high`
- `SURFACES: none | ui | security | ui,security`

## Trusted Author Metadata (Foreman Input)

Before dispatching `intake`, the Foreman MUST supply trusted author metadata separately from untrusted `request.md`:
- **Issue-backed intake:** pass the `author` field from the job's `./factory/bin/github fetch` JSON response.
- **PR-only intake:** fetch and pass the bound PR's creator via `gh pr view <pr> --json author -q .author.login`.
- **Direct local request (no GitHub issue or PR yet):** explicitly pass `source: local` so `intake` distinguishes a local request from a failed GitHub identity lookup and does not route it to a nonexistent PR. The hard verified PR creator check (`@K0V4C` or `@TeodorDjelic`) is still enforced once a PR is published.
- **Fail closed:** For any existing GitHub submission (issue or PR) whose creator is missing, `unknown`, or cannot be verified, treat it as an external contributor (`RISK: high`).

## Risk Classification & External-Contributor Precedence

- **Owner-only auto-accept & external-contributor risk:** ONLY PRs authored by `@K0V4C` or `@TeodorDjelic` are eligible for auto-accept / auto-merge. For any existing GitHub submission (issue, PR, or contribution), if anyone else authored it or the creator cannot be verified from Foreman-supplied trusted metadata, immediately mark it as a risk factor (`RISK: high` with an explicit external-contributor risk flag in `intake.md`).
- **Precedence before normal verdict routing:** External-contributor handling runs **before** normal `INVALID`, `NEEDS-INFO`, or `ACCEPT` verdict routing. Whenever an external contributor is detected:
  1. Persist the risk flag (`intake.md` + `./factory/bin/job set-routing <job-id> --intake-file factory/jobs/<job-id>/intake.md`).
  2. Notify `@K0V4C` and `@TeodorDjelic`:
     - Issue-backed job: `./factory/bin/github escalate <job-id> --reason "External contributor requires manual human review"`.
     - PR-only submission without an issue number (since `./factory/bin/github escalate` without an issue number only prints a dry run): comment directly on the PR via `gh pr comment <pr> --body "..."` pinging `@K0V4C` and `@TeodorDjelic`.
  3. Park the job for human review (`./factory/bin/job transition <job-id> route` then `./factory/bin/job transition <job-id> needs-human`) instead of auto-closing (`INVALID`), requesting more info (`NEEDS-INFO`), or advancing to `spec` (`ACCEPT`).
