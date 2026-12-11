# Stage: Build

Dispatch `builder` (`.github/agents/builder.md`) with `steps.builder` (`gemini-4-neon`, `medium`) inside the isolated worktree.

Implement `spec.md`, write unit and widget tests, address any prior `round-N/` gate or 3-panel reviewer comments, commit on `factory/<job-id>`, open/update the GitHub PR with `./factory/bin/github create-pr`, and write `factory/jobs/<job-id>/build.md`.
