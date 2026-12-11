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

