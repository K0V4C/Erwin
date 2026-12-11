# Stage: Intake

Check open untriaged issues in `K0V4C/Erwin` via `./factory/bin/github queue` (or use a local `request.md`) and dispatch the `intake` worker (`.github/agents/intake.md`).

Output `factory/jobs/<job-id>/intake.md` with exact headers:
- `VERDICT: ACCEPT | NEEDS-INFO | INVALID`
- `RISK: low | medium | high`
- `SURFACES: none | ui | security | ui,security`
