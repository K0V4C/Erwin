# Architecture

## Overview

Erwin is a Flutter application under `app/` built with an AI-first Software Factory spine under `factory/`.

## App Layout (`app/lib/`)

```
lib/
  main.dart                 Entrypoint (initializes AppStorage.platformDefault(), awaits tryOpen(), calls runApp(ErwinApp(storage: storage)))
  app.dart                  Root MaterialApp shell and routing setup
  core/
    cloud/                  Provider-neutral cloud service contracts, DTOs, client boundary, offline adapters & registry
    domain/                 Immutable pure-Dart financial primitives (Money, CurrencyCode, EntityId, LocalDate, PeriodInterval)
    navigation/             Adaptive 5-destination mobile & desktop shell + master/detail layout
    storage/                Offline-first versioned LocalStore, migrations, atomic StorageBackend adapters, repositories, and AppStorage/StorageScope DI
    theme/app_theme.dart    Centralized light/dark ThemeData and design tokens
    widgets/                Reusable Material 3 UI primitives (cards, headers, state views)
  features/                 Feature modules (to be added per product spec)
```

## Boundaries

- Keep feature code isolated under `app/lib/features/<feature>/` (data, domain, presentation).
- Shared UI tokens and reusable primitives live under `app/lib/core/`.
- Do not mix UI widgets with direct I/O or persistence calls; inject repositories/services through `StorageScope` / `AppStorage` (`app/lib/core/storage/`) so logic is unit-testable with `InMemoryStorageBackend`, and keep platform I/O isolated to thin `StorageBackend` adapters (`app/lib/core/storage/backends/`).
- Feature code consumes optional cloud capabilities exclusively through injected `app/lib/core/cloud/` interfaces (`CloudAuthService`, `CloudSyncService`, `CloudSharedBudgetService`, `CloudPushService`, `CloudMarketProxyService`, `CloudBankingProxyService`) rather than direct cloud SDKs or network sockets.
- **Compliance boundary (no live trading / no illegal facilitation):** Never implement live trading, live buying, or live selling of stocks or cryptocurrencies — whether directly or through external integrations (for example, brokerage, exchange, wallet-execution, or order-routing APIs) — and never implement capabilities that facilitate illegal activities. Investment modules under `app/lib/features/` remain strictly informational/read-only tracking and analytics (optional user-configured read-only market-data feeds only, per `docs/product-spec.md` Section 4.7).

## Cross-Platform Sharing, Simplicity & Test Separation

- Treat unnecessary code duplication as an anti-pattern and maximize shared cross-platform Flutter logic across `android`, `ios`, `macos`, `linux`, `windows`, and `web`, confining platform-specific adapters or conditional imports to minimal thin boundaries under `app/lib/core/` or feature data adapters only when required.
- Keep modules and implementations simple, straightforward, and easily human-readable: do not overcomplicate changes, refactor touched code cleanly when readability suffers (within task scope), use simple non-verbose variable names, prioritize guard clauses and early returns over deeply nested `if` blocks, and add comments only when the code itself does not already explain what it does very thoroughly.
- Maintain strict physical separation between application logic (`app/lib/`, `factory/bin/`) and test files (`app/test/`, `factory/tests/`); never place test cases in the same files as application logic.
