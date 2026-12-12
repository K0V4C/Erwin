# Architecture

## Overview

Erwin is a Flutter application under `app/` built with an AI-first Software Factory spine under `factory/`.

## App Layout (`app/lib/`)

```
lib/
  main.dart                 Entrypoint (calls runApp(const ErwinApp()))
  app.dart                  Root MaterialApp shell and routing setup
  core/
    navigation/             Adaptive 5-destination mobile & desktop shell + master/detail layout
    theme/app_theme.dart    Centralized light/dark ThemeData and design tokens
    widgets/                Reusable Material 3 UI primitives (cards, headers, state views)
  features/                 Feature modules (to be added per product spec)
```

## Boundaries

- Keep feature code isolated under `app/lib/features/<feature>/` (data, domain, presentation).
- Shared UI tokens and reusable primitives live under `app/lib/core/`.
- Do not mix UI widgets with direct I/O or persistence calls; inject repositories/services so logic is unit-testable.
