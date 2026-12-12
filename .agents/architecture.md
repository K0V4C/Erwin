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
- Do not mix UI widgets with direct I/O or persistence calls; inject repositories/services so logic is unit-testable.
- **Compliance boundary (no live trading / no illegal facilitation):** Never implement live trading, buying, or selling of stocks or cryptocurrencies — whether directly or through external integrations (for example, brokerage, exchange, wallet-execution, or order-routing APIs) — and never implement capabilities that facilitate illegal activities. Investment modules under `app/lib/features/` remain strictly informational/read-only tracking and analytics (optional user-configured read-only market-data feeds only, per `docs/product-spec.md` Section 4.7).
