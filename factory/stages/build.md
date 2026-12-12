# Stage: Build

Dispatch `builder` (`.github/agents/builder.md`) with `steps.builder` (`gemini-4-neon`, `medium`) inside the isolated worktree.

Implement `spec.md`, write unit and widget tests, address any prior `round-N/` gate or 3-panel reviewer comments, commit on `factory/<job-id>`, open/update the GitHub PR with `./factory/bin/github create-pr`, and write `factory/jobs/<job-id>/build.md`.

For any `ui`-surface or visual/layout change in `app/`, also generate up-to-date rendered screenshots of Erwin's changed UI (light/dark themes and/or affected viewports, from Flutter goldens / `./factory/bin/ui-preview` or rendered app previews) and embed them in the PR description via `github-pr-media` or Markdown PR image embeds (refreshed on visual rework rounds, without committing stray temporary capture files), while keeping user-supplied external design references under `/.local/design-references/` strictly local-only and gitignored (never committed or uploaded/embedded in GitHub PRs, comments, or issues).
