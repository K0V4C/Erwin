# Architecture

## Overview

Erwin is a Flutter application under `app/` built with an AI-first Software Factory spine under `factory/`.

## App Layout (`app/lib/`)

```
lib/
  main.dart                 Entrypoint (calls runApp(const ErwinApp()))
  app.dart                  Root MaterialApp shell and routing setup
  core/
    theme/app_theme.dart    Centralized light/dark ThemeData and design tokens
  features/                 Feature modules (to be added per product spec)
```

## Boundaries

- Keep feature code isolated under `app/lib/features/<feature>/` (data, domain, presentation).
- Shared UI tokens and reusable primitives live under `app/lib/core/`.
- Maximize shared cross-platform Flutter logic across `android`, `ios`, `macos`, `linux`, `windows`, and `web`; isolate OS-specific details behind thin adapters instead of duplicating business logic per platform.
- Do not mix UI widgets with direct I/O or persistence calls; inject repositories/services so logic is unit-testable in separate files under `app/test/`.
- **Background tracking storage:** Persist background tracking data using whichever local format is optimal for the use case (local SQLite database, CSV, or hybrid) behind repository abstractions.
- **Azure-ready cloud boundaries (app-side only):** Missing cloud services will live on **Microsoft Azure**. Design app-side service interfaces, DTOs, and client adapters cleanly so Azure backends can be plugged in later without rewriting domain/UI logic; do **not** provision or set up Azure infrastructure in this repository.
- **Compliance boundary:** Never implement live trading, live buying/selling of crypto or stocks, or any illegal functionality.
