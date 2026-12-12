# Erwin Pre-Review Goal Checklist (GOALS.md)

The cheap `critic` agent (`claude-haiku-5.5`) evaluates every passing build against this
concrete checklist **before** the expensive 3-model review panel (`gemini-4-neon`,
`claude-opus-5.5`, `gpt-6.2-sol`) is invoked.

## Mandatory Goals

- [ ] **G1 — Scope Fidelity:** Diff only touches files justified by `spec.md` (no stray refactors, no unrelated edits, no protected-path touches).
- [ ] **G2 — Acceptance Criteria Coverage:** Every numbered acceptance criterion in `spec.md` has matching implementation code AND at least one concrete test assertion.
- [ ] **G3 — Behavioral Regression Guard:** `round-N/test-diff.json` does not report `NOOP_TEST` or `FAIL_ON_HEAD`; production edits include meaningful tests.
- [ ] **G4 — Design Token & Visual Hygiene (if `ui` surface):** Uses `Theme.of(context).colorScheme` / `textTheme` and `package:material_ui/material_ui.dart` with zero hardcoded colors or raw hex literals, golden tests pass, the PR description embeds up-to-date rendered screenshots of Erwin's changed UI (light/dark themes and/or affected viewports, via `github-pr-media` or Markdown PR image embeds) with no stray temp capture files committed, and external design references under `/.local/design-references/` remain strictly local-only and gitignored (never committed or uploaded to GitHub; missing/stale UI screenshots or exposed references are blocking -> `REVISE`).
- [ ] **G5 — Autonomous Decision Traceability:** Any non-trivial architectural/data/UX choice not explicitly fixed in `spec.md` is recorded in `docs/decisions.md` via `./factory/bin/decisions add`.
- [ ] **G6 — Code Cleanliness:** Zero `TODO` / `FIXME` comments, zero commented-out debug prints, zero skipped tests.
