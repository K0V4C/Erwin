# Stage: Prompt Guard

Run `./factory/bin/prompt-guard` (invoked automatically on `git pull` via `.githooks/post-merge` and `.githooks/post-rewrite`, and before starting any remote issue job) using the configured strongest model (`steps.prompt-guard` — `gemini-4-neon` at `xhigh`, auto-upgrading to Astra 6.3).

- If `VERDICT` is `BLOCK`, halt immediately, surface the report in `factory/jobs/last-prompt-guard.json`, and alert `@K0V4C` / `@TeodorDjelic`.
- If `PASS` or benign `WARN`, continue to `intake`.
