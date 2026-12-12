# Continuous Integration & Branch Protection

Erwin validates cross-platform Flutter compilation on every pull request targeting `main` via `.github/workflows/erwin-builds.yml` (`Erwin Platform Builds`).

## Workflow Triggers & Scope

- **Triggers:** `pull_request` (targeting `branches: [main]`) and `workflow_dispatch`.
- **No path filters:** The workflow intentionally omits `paths` and `paths-ignore` filters so the required status check runs on every PR targeting `main` and avoids skipped or pending required checks caused by path filtering.
- **Concurrency:** Uses `group: ${{ github.workflow }}-${{ github.ref }}` with `cancel-in-progress: ${{ github.event_name == 'pull_request' }}` to cancel superseded PR runs automatically.
- **Build-only CI vs. local quality gate:** GitHub Actions is strictly **build-only** — it compiles all 6 targets and verifies each expected output on disk. It does **not** run `dart format`, `flutter analyze`, `flutter test`, factory Python tests, security scanners, deployments, releases, or code signing. Local formatting, strict analysis (`flutter analyze --fatal-infos`), Flutter widget/unit tests, and factory unit tests remain enforced locally by `./factory/checks.sh`.

## 6-Output Platform Build Matrix

All 6 matrix entries run with `fail-fast: false`, `timeout-minutes: 45`, and Flutter `3.50.3` (`stable`, bundling Dart `3.14.3` to satisfy `app/pubspec.yaml` `sdk: ^3.14.3`). Every build runs inside `working-directory: app` after `flutter pub get`.

| Target | Runner OS | Build Command | Verified Output (under `app/`) | Prerequisites |
| --- | --- | --- | --- | --- |
| Android APK (debug) | `ubuntu-latest` | `flutter build apk --debug` | `build/app/outputs/flutter-apk/app-debug.apk` | Temurin Java 17 (`actions/setup-java`) |
| Linux (release) | `ubuntu-latest` | `flutter build linux --release` | `build/linux/x64/release/bundle/erwin` | `clang`, `cmake`, `ninja-build`, `pkg-config`, `libgtk-3-dev`, `liblzma-dev` |
| Web (release) | `ubuntu-latest` | `flutter build web --release` | `build/web/index.html`, `build/web/flutter_bootstrap.js` | Flutter SDK |
| iOS (release, no-codesign) | `macos-latest` | `flutter build ios --release --no-codesign` | `build/ios/iphoneos/Runner.app` | Xcode (runner-preinstalled) |
| macOS (release) | `macos-latest` | `flutter build macos --release` | `build/macos/Build/Products/Release/erwin.app` | Xcode (runner-preinstalled) |
| Windows (release) | `windows-latest` | `flutter build windows --release` | `build/windows/x64/runner/Release/erwin.exe` | Visual Studio C++ toolchain (runner-preinstalled); `choco install unzip` (works around missing `unzip` on `windows-latest` for `subosito/flutter-action`, see `subosito/flutter-action#408`) |

## Aggregate Required Status Check (`All platform builds`)

The `all-platform-builds` job exposes a single stable required status check named **`All platform builds`**:

- Runs on `ubuntu-latest` with `timeout-minutes: 5`, `needs: [build]`, and `if: always()`.
- Reads `needs.build.result` via a step `env:` variable (`BUILD_RESULT`) and exits non-zero unless `BUILD_RESULT` is strictly `success`.
- Any `failure`, `cancelled`, or `skipped` matrix result causes `All platform builds` to fail.

## Security Posture

- **Least privilege:** Top-level `permissions: { contents: read }` with no elevated job permissions.
- **No unsafe PR triggers or secrets:** Zero `pull_request_target` triggers, zero `secrets.` references, and no deployment environments.
- **No persisted credentials:** `actions/checkout` runs with `persist-credentials: false`.
- **Immutable SHA pinning:** Every `uses:` action is pinned to a verified 40-character commit SHA with an inline version tag comment (`actions/checkout`, `actions/setup-java`, `subosito/flutter-action`).
- **Injection-safe scripts:** No `${{ ... }}` expressions are interpolated directly inside `run:` shell commands; dynamic values are passed strictly via step `env:`.

## Local vs. Remote Compilation Proof

- **Local verification** (`./factory/checks.sh`, `./factory/bin/validate-builds`, and host-supported `flutter build` commands) verifies code quality, tests, and compilation only for targets supported by the developer's host OS.
- **Scaffold verification is not compilation:** Checking that `app/ios/`, `app/macos/`, `app/windows/`, `app/android/`, and `app/linux/` project files exist does not prove those targets compile.
- **Authoritative cross-platform proof:** Remote GitHub Actions PR execution on `ubuntu-latest`, `macos-latest`, and `windows-latest` is the authoritative proof that all 6 platform targets compile cleanly.

## `main` Branch Protection Policy

Once `.github/workflows/erwin-builds.yml` is merged into `main`, repository administrators / foreman apply the following owner-authorized branch protection rules on `main` (not configured by the workflow file itself):

- **Require a pull request before merging** with **1 approval**.
- **Dismiss stale pull request approvals** when new commits are pushed.
- **Require status checks to pass before merging** with **strict up-to-date branches**, requiring the exact status check **`All platform builds`**.
- **Enforce for administrators** (no admin bypass).
- **Block force pushes** and **block branch deletion**.
- **No bypass and no auto-merge** are authorized.

> **Note on existing open PRs:** Any pull request already open against `main` when this workflow merges may need to be updated with `main` (e.g., rebase or merge `main`) so that `All platform builds` runs on its head commit and satisfies the required status check.
