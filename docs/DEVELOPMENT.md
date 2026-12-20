# Local development and verification

Apply [proportionate design](../AGENTS.md#proportionate-design) throughout development and the [project-wide verification criteria](../AGENTS.md#verification) before declaring any component complete.

Scope: repository implementation reviewed on 2026-12-11. This is not evidence of live configuration or a release authorization. Start from the repository root. Keep credentials, device exports and legal working drafts outside Git.

## Prerequisites and component entry points

| Component | Checked-in source of truth | Toolchain |
|---|---|---|
| Backend | `backend/.python-version`, `requirements.txt` | Python 3.13 in CI |
| Android | Gradle wrapper, `build.gradle.kts`, daemon criteria | Gradle 9.3.1, AGP 9.1.1, JDK 25 daemon/CI; app JVM target 17; SDK 36 and Build Tools 36.0.0 |
| iOS | `ios/Package.swift`, existing workflows | Swift tools 6.0; iOS 17 minimum; validation Xcode 26.3, signed pipelines Xcode 26.6 |
| Website | `website/package.json`, `pnpm-lock.yaml` | Node 24 in CI, pnpm 11.24.0 |

Do not replace versions to make a local build pass. Windows/WSL portable Swift checks do not replace Apple compilation, UIKit execution or signing. See [environments](ENVIRONMENTS.md) before supplying configuration.

## Backend

Create an ignored virtual environment with Python 3.13 and install `backend/requirements.txt`. On PowerShell, from the root:

```powershell
py -3.13 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r backend/requirements.txt
```

For the ordinary CI-style unit suite, use a clean process without live credentials or a live `.env`. From `backend/`, using that interpreter:

```text
python -m unittest discover -s tests -v
```

The Backend workflow sets `AI_TEST_DATABASE_URL` and legacy `GEMINI_TEST_DATABASE_URL` empty and `RUN_DB_INIT=false`; it neither starts the app nor supplies an integration DB. Some tests explicitly skip without their own opt-in. A green discovery run does not prove PostgreSQL concurrency or migrations ran.

For focused offline Push and Apple suites, the checked-in `tests/run_native_push_offline.py` and `tests/run_apple_offline.py` install explicit I/O guards. They are not live service checks.

Running `uvicorn main:app --host 127.0.0.1 --port 8000` from `backend/` starts application lifespans and can contact the configured database/services. Use it only with an approved isolated configuration. `RUN_DB_INIT` is not a replacement for migrations and must not be enabled on existing environments.

### Disposable PostgreSQL tests

Read each suite's connection guard before provisioning an empty local database. Never substitute a Supabase DSN. There is no universal DSN or opt-in for every suite:

- Older suites use `GEMINI_TEST_DATABASE_URL` with their own loopback/database guards; some support `AI_TEST_DATABASE_URL`.
- `test_ai_budget_postgres.py` uses `FCA_AI_LOCAL_POSTGRES=1` and an exact guarded PostgreSQL 17 target.
- `test_ai_consent.py` has its own explicit opt-in and fixed local connection checks.
- Chat recovery/ads/safe-retry and vehicle suites have independent fixture requirements. Inspect the test module rather than inheriting another suite's environment.

These tests create/drop synthetic objects and may require disposable roles. Their local account assumptions are not portable setup instructions; never create production-equivalent credentials to satisfy them. Record executed versus skipped tests separately. See the [migration index](../supabase/manual_migrations/README.md).

## Android

Use the wrapper under `android/`. Supply ignored flavor properties from the checked-in examples and the matching local Firebase file. Only public client configuration belongs in the app; server/admin keys never do. CI fixtures are not physical acceptance credentials.

From `android/` in PowerShell:

```powershell
.\gradlew.bat :app:testEnvironmentConfiguration
.\gradlew.bat :app:testDevDebugUnitTest :app:lintDevDebug :app:assembleDevDebug
.\gradlew.bat :app:testProdDebugUnitTest :app:lintProdDebug :app:assembleProdDebug
```

Use `./gradlew` on Unix. A production-flavor debug APK is not a signed store release. The verified Robolectric cache/init script is a CI mechanism; do not create a parallel local cache workaround. See [Android](../android/README.md) and [CI details](../.github/CI.md).

## iOS

`ios/` is canonical. Resolve its pinned Swift packages with `swift package resolve`. On macOS, select the toolchain used by the pipeline being verified. From `ios/`, set `SWIFT_BIN` to `xcrun --find swiftc` and scope `SDKROOT` to the macOS SDK for the portable host checks only:

```bash
SDKROOT="$(xcrun --sdk macosx --show-sdk-path)" SWIFT_BIN="$(xcrun --find swiftc)" bash Checks/run-ci-checks.sh
```

The regular workflow also runs `run-native-push-checks.sh`, `run-vehicle-queue-checks.sh`, `run-return-location-checks.sh`, `run-native-return-location-checks.sh`, `run-vehicle-sync-checks.sh` and `run-native-device-setup-checks.sh` with that host-check environment. Do not export the macOS SDK into an iPhone build.

Real UIKit execution uses `bash ios/Checks/run-native-ad-ui-checks.sh` from the root on macOS. Set `RUNNER_TEMP` to a fresh scratch directory outside the repository and provide an installed iPhone Simulator. The runner requires all eight tests to pass without skips and retains an xcresult/summary; an existing result path is rejected. This is distinct from static resource checks and simulator compilation. See [iOS CI](../ios/CI.md).

## Website

From `website/`:

```text
pnpm install --frozen-lockfile
pnpm dev
pnpm test
```

`pnpm test` already runs TypeScript checking, the production build, an SSR test build and Node tests. `pnpm typecheck`, `pnpm build` and `pnpm preview` remain available separately. Preview binds to loopback. Preserve both lockfiles: pnpm is used in CI; the npm lockfile supports a separately configured hosting build.

For local ad artwork only, set `VITE_SITE_ADS_MODE=mock` before `pnpm dev`. Production builds disable it. Contact configuration may load Turnstile/send a request; use test mocks rather than real service credentials for offline checks.

## What each validation level proves

| Level | Scope | Does not establish |
|---|---|---|
| Ordinary CI/static checks | Unit contracts, resources, compilation/build where configured | Live settings, delivery, all optional DB suites |
| Disposable PostgreSQL | Actual SQL, transactions and synthetic concurrency | Live migration execution or production data |
| Simulator/UIKit | Measured layout and Apple runtime behavior covered by tests | Physical push, Bluetooth or background behavior |
| Physical acceptance | Signed app, permissions, lifecycle and integrations | Unrelated scenarios not exercised |
| Live provider checks | Explicitly approved external integration only | Permission for paid AI calls, commercial ads or destructive actions |

No command in this guide authorizes paid AI calls, commercial ads, production DB access or deployment. Run `git diff --check` and review exact staged paths before an authorized commit.
