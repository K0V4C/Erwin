# Stage: Intake

For the shared queue, launch the `intake` worker only on an `intake` event from `./factory/bin/dispatch`. That event has already passed admission and authorized intake once. For direct issue-backed starts, use `job init --issue ...` and `job resume <job-id>` before dispatch. A listing from `github queue` is not a reservation. Local requests without issue numbers do not require a GitHub claim.

Output `factory/jobs/<job-id>/intake.md` with exact headers:
- `VERDICT: ACCEPT | NEEDS-INFO | INVALID`
- `RISK: low | medium | high`
- `SURFACES: none | ui | security | ui,security`

## Risk Classification Rules

- **Owner-only auto-accept & external-contributor risk:** ONLY PRs authored by `@K0V4C` or `@TeodorDjelic` are eligible for auto-accept / auto-merge. If anyone else opens a PR, issue, or contribution, immediately mark it as a risk factor (`RISK: high` with an explicit external-contributor risk flag), never auto-accept / never auto-merge, and escalate for manual human review by `@K0V4C` and `@TeodorDjelic`.
