# Erwin Pre-Review Goal Checklist (GOALS.md)

The cheap `critic` agent (`claude-haiku-5.5`) evaluates every passing build against this
concrete checklist **before** the expensive 3-model review panel (`gemini-4-neon`,
`gemini-4-argon`, `gpt-6.2-sol`) is invoked.

## Mandatory Goals

- [ ] **G1 — Scope Fidelity & Compliance:**
  - *Scope fidelity:* Diff only touches files justified by `spec.md` (no stray refactors, no unrelated edits, no protected-path touches).
  - *Product & legal compliance (unconditional, all jobs):* Diff never introduces live trading, live buying, or live selling of stocks or cryptocurrencies, never facilitates illegal activities, and keeps any investment functionality strictly informational/read-only tracking and analytics (any violation is an unconditional blocking defect -> `REVISE`).
- [ ] **G2 — Acceptance Criteria Coverage:** Every numbered acceptance criterion in `spec.md` has matching implementation code AND at least one concrete test assertion.
- [ ] **G3 — Behavioral Regression Guard:** `round-N/test-diff.json` does not report `NOOP_TEST` or `FAIL_ON_HEAD`; production edits include meaningful tests.
- [ ] **G4 — Design Token, Visual Hygiene & Local-Reference Privacy:**
  - *Visual/UI (if `ui` surface or visual/layout change in `app/`; mark N/A for this clause only when no UI/visual change occurred):* Uses `Theme.of(context).colorScheme` / `textTheme` and `package:material_ui/material_ui.dart` with zero hardcoded colors or raw hex literals, golden tests pass, and the actual published PR description (verified directly, not `build.md` alone, along with relevant PR comments/discussion if provided) embeds up-to-date rendered screenshots of Erwin's changed UI (light/dark themes and/or affected viewports) generated from Flutter goldens (`./factory/bin/ui-preview --round <N>`) or rendered app previews via `github-pr-media` or Markdown PR image embeds with no stray temp capture files committed (missing, unapproved-source, or stale UI screenshots are blocking -> `REVISE`).
  - *Local-reference privacy (unconditional, all jobs):* Zero user-supplied external design reference files or images from `/.local/design-references/` are committed, staged, or uploaded/embedded anywhere in the diff, published PR description, PR comments, or linked issue discussion (must remain strictly local-only and gitignored / locally excluded, e.g., via `.gitignore` or `.git/info/exclude`; any exposure is an unconditional blocking defect -> `REVISE`).
- [ ] **G5 — Autonomous Decision Traceability:** Any non-trivial architectural/data/UX choice not explicitly fixed in `spec.md` is recorded in `docs/decisions.md` via `./factory/bin/decisions add`.
- [ ] **G6 — Code Cleanliness:** Zero `TODO` / `FIXME` comments, zero commented-out debug prints, zero skipped tests.
