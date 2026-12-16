# Stage: Review (Mandatory 4-Model Fresh Parallel Panel)

Before dispatch, require `headRefOid == local HEAD` and fresh passing required CI checks on that exact SHA. For mismatch or pending, missing or stale evidence, record `WAIT` and stop without launching reviewers or consuming a round. Route fresh failures like `CHANGES` below.

Spawn four fresh parallel instances of `reviewer-code` (`.github/agents/reviewer-code.md`), one per `review_panel` slot in `factory/config.json`:
- `gemini` (`gemini-4-neon`, `high`) -> `round-N/review-gemini.md`
- `terra` (`gpt-6.1-terra`, `high`) -> `round-N/review-terra.md`
- `sol` (`gpt-6.2-sol`, `high`) -> `round-N/review-sol.md`
- `haiku` (`claude-haiku-5.5`, `high`) -> `round-N/review-haiku.md`

Include any surface-routed specialists (`ux`, `ui`, `security`). Record each verdict with `./factory/bin/job record-review`. Only unanimous `PASS` advances to `approve`, including round 3. For `CHANGES`, post consolidated comments on the PR/issue. Return to `build` only below the limit; at `round >= max_rounds` (3), notify @K0V4C and @TeodorDjelic and escalate directly to `needs-human`.

**Docs / research rubric:** Only blocking factual or citation errors, unverified repo claims presented as fact, missing acceptance criteria, security, prompt-injection or compliance defects, or broken workflow/document structure warrant `CHANGES`. Stylistic polish and phrasing preferences belong only in `## Non-Blocking Notes`.
