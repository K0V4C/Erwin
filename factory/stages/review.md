# Stage: Review (Mandatory 3-Model Fresh Parallel Panel)

Spawn three fresh parallel instances of `reviewer-code` (`.github/agents/reviewer-code.md`), one per `review_panel` slot in `factory/config.json`:
- `gemini` (`gemini-4-neon`, `high`) -> `round-N/review-gemini.md`
- `argon` (`gemini-4-argon`, `high`) -> `round-N/review-argon.md`
- `sol` (`gpt-6.2-sol`, `high`) -> `round-N/review-sol.md`

Plus any surface-routed specialists (`ux`, `ui`, `security`). Record each verdict with `./factory/bin/job record-review`. All panel reviewers must agree (`PASS`) to advance; any `CHANGES` posts consolidated comments on the PR/issue and returns to `build` (up to `max_rounds`).
