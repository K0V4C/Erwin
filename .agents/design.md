# Design Guidelines

- Use `Theme.of(context).colorScheme` and `Theme.of(context).textTheme` from `app/lib/core/theme/app_theme.dart`; avoid hardcoded colors or ad-hoc font sizes.
- Support both light and dark themes cleanly.
- Maintain clear visual hierarchy, accessible contrast, and comfortable tap targets (minimum 48x48dp for interactive controls).
- Handle loading, empty, and error states explicitly on every screen.

*(Expand with product-specific typography, palette, spacing, and component guidelines once the app spec is defined.)*
