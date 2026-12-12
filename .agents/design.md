# Design Guidelines & Visual Taste Rules

## Material 3 & Token Discipline
- Import `package:material_ui/material_ui.dart` for Flutter Material widgets in `app/`.
- Always consume `Theme.of(context).colorScheme` and `Theme.of(context).textTheme` from `app/lib/core/theme/app_theme.dart`.
- **Never** hardcode `Color(0x...)` hex literals or ad-hoc font sizes inside feature screens or widgets.
- Support both light (`AppTheme.light()`) and dark (`AppTheme.dark()`) themes cleanly.

## Spacing, Hierarchy & Accessibility
- Follow an **8dp spacing grid** (`4`, `8`, `12`, `16`, `24`, `32`) for margins, padding, and gaps.
- Maintain accessible contrast ratios (WCAG AA) and comfortable tap targets (minimum **48x48dp** for interactive controls).
- Handle **loading, empty, and error states** explicitly on every user-facing screen.
- Ensure responsive layouts work cleanly on narrow mobile viewports (360–420dp) as well as wide desktop/web viewports (1280dp+).

## Component Catalogue & Golden Screenshot Policy
- Register new reusable core components in `app/lib/features/catalog/component_catalog_screen.dart`.
- Every `ui`-surface feature must include widget tests and, when introducing or updating reusable components or screen layouts, golden tests under `app/test/golden/`.
- Run `./factory/bin/ui-preview --job-id <job-id>` during validation for `ui` PRs so reviewers inspect concrete golden verification artifacts alongside code diffs.
- **PR description screenshots (required for `ui` PRs):** Every `ui`-surface PR (or visual/layout change in `app/`) must embed up-to-date rendered screenshots of Erwin's changed UI in the PR description covering light/dark themes and/or affected viewports (e.g., narrow mobile and wide desktop/web layouts). Generate them from Flutter goldens (`app/test/golden/`, e.g., via `./factory/bin/ui-preview`) or rendered app previews, embed them via `github-pr-media` or Markdown PR description image embeds (`![...](...)`), refresh them on visual rework rounds, and never commit stray temporary capture files to git (canonical golden baseline PNGs under `app/test/golden/` remain managed by golden tests).
- **External design references (strictly local-only):** Rendered Erwin app UI screenshots are **required** in UI PR descriptions, whereas user-supplied external design reference screenshots under `/.local/design-references/` are **strictly local-only and gitignored / locally excluded (e.g., via `.gitignore` or `.git/info/exclude`)** and must **never** be committed to git or uploaded/embedded in GitHub PRs, comments, or issues.

### Component catalog reference environment

The unsuffixed `component_catalog_{light,dark}.png` (mobile 390 × 844 at DPR 1)
and `component_catalog_desktop_{light,dark}.png` (desktop 1280 × 800 at DPR 1)
files are the Linux references. Use Flutter 3.50.3 stable (framework
`493b58a7f9`, engine `9512202666`), Dart 3.14.3, the checked-in dependency
lockfile, the default `flutter test` widget renderer, and the Flutter SDK
`material_fonts` (`Roboto` Regular/Medium/Bold and `MaterialIcons`) loaded in
`app/test/golden/app_theme_golden_test.dart`. From `app/`, run
`flutter test test/golden/app_theme_golden_test.dart`.

Native Windows uses the matching `_windows.png` set
(`component_catalog_{light,dark}_windows.png` and
`component_catalog_desktop_{light,dark}_windows.png`) with the same test
settings. Even with bundled `Roboto` and `MaterialIcons` fonts loaded, native
Windows comparison against Linux in [#5](https://github.com/K0V4C/Erwin/issues/5)
differed by 18,556 mobile light (5.64%), 18,504 mobile dark (5.62%), 21,731
desktop light (2.12%), and 21,663 desktop dark (2.12%) pixels (earlier Ahem-font
catalog goldens differed by 5,521 light and 5,431 dark pixels). All observed
differences followed host glyph rasterization, not chip, button, card, or layout
geometry. The host renders the text, even though widget tests simulate the same
target platform. Both sets use the default exact pixel comparison.

For intentional visual changes, inspect the failure images first. Run the
same command with `--update-goldens` on Linux for the unsuffixed set and
on native Windows for the `_windows.png` set, review both, then rerun without
the flag. Other hosts still compare against the Linux set; do not use them
to refresh it.

