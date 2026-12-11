# Stage: Validate (Deterministic Gate + Multi-Platform Builds)

Run `./factory/bin/gate <job-id>`, which executes:
1. Protected-path enforcement (blocks edits to `factory/checks.sh`, `factory/config.json`, `factory/bin/`, `.githooks/`).
2. `./factory/checks.sh` (Dart format, `flutter analyze --fatal-infos`, `flutter test`, Python factory tests).
3. `./factory/bin/validate-builds` across all 5 supported platforms (`android`, `ios`, `macos`, `linux`, `windows`).

Records `round-N/checks.md`, `round-N/builds.json`, and `round-N/diff.patch`.
