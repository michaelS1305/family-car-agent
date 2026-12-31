# Build, release and deployment

Repository workflow behavior, reviewed 2026-12-11. Environment configuration and deployment status must be checked by the operator; this document does not assert that any live service or gate is enabled.

## Boundaries

Building an artifact, signing it, uploading it to a store and deploying a service are separate operations. Obtain authorization for the intended operation. Do not infer it from a successful CI run. Record source SHA, workflow/run, artifact ID, checksum, environment and version/build outside public operational logs when appropriate. Never include credentials, profiles or private account identifiers in documentation.

## GitHub Actions

| Workflow | Role |
|---|---|
| `backend.yml` | Scope/policy checks, Python unit discovery, aggregate `backend` gate; no DB integration service or deployment job |
| `web.yml` | Website frozen install and tests/build, aggregate `web` gate; no Render deployment job |
| `android.yml` | Both flavors' tests/lint/build; separately gated Production signing; `Android required` aggregate |
| `ios.yml` | Portable checks and simulator compilation, separately gated Dev/Prod IPA, optional automatic upload; `iOS required` aggregate |
| `ios-dev-intel-experiment.yml` | Development-only Intel alternative; real eight-test UIKit gate before signed IPA |
| `robolectric-cache.yml` | Manual preparation of the same verified dependency cache |
| `ios-testflight-manual.yml` | Manual upload of an existing, dynamically selected and verified Production IPA |

The four principal workflows run on pushes/PRs for develop/main and support their defined manual inputs. Component scope controls validation and release separately. Unaffected jobs can skip only through the aggregate gate's explicit handling. Draft PR and signing conditions are defined in YAML. Required branch checks are external settings, not a promise made by a job name. See [CI internals](../.github/CI.md).

## Android distribution

Confirm Android CI verified all pinned Robolectric artifacts before unit tests and lint. A cache hit alone is insufficient. Stop on rejected redirects, sustained throttling or a digest mismatch. See [cache policy](../.github/CI.md#integrity-verified-runtime-cache).

Android runs unit tests and lint for the target environment. Build Development APKs locally or by explicit develop dispatch. Production APK/AAB signing requires a release-relevant main push after validation.

Production signing requires the workflow's trusted event/ref, release scope, `FCA_PROD_SIGN_ENABLED` and signing environment inputs. It produces signed APK/AAB artifacts; it does not publish to Google Play. Verify package/environment, certificate, source SHA and artifacts. Never regenerate an upload key as a build workaround. Configuration names are cataloged in [ENVIRONMENTS.md](ENVIRONMENTS.md).

## iOS build routes

- Regular validation: macOS 15 / Xcode 26.3; unsigned Simulator compilation plus the listed host checks.
- Regular signed jobs: macOS 26 / Xcode 26.6. Dev and Production have separate configuration/signing inputs.
- Intel experiment: macOS 26 Intel / Xcode 26.6; manual dispatch only after the workflow is available on the default branch. Choose develop in Actions with FCA_DEV_SIGN_ENABLED enabled. No file change triggers it. native_ad_ui_tests must succeed before IPA creation.
- Codemagic: manual Development only, Apple Silicon M2 / Xcode 26.6, maximum duration 45 minutes. Preflight validates four signing/Firebase inputs before tests/compilation; real UIKit tests precede signing. No automatic triggers or publishing are declared in `codemagic.yaml`; verify service-side settings too.

Host CPU does not determine the installed app's architecture: the signed device artifact targets iPhone ARM64. Preserve signing reports, entitlement/profile checks and UIKit xcresult/summary artifacts. Read each workflow's upload/retention settings instead of relying on old artifact URLs.

## TestFlight: existing IPA, no rebuild

The primary route is the first trusted main push attempt with affected iOS code, successful validation, signing and aggregate gate, and FCA_TESTFLIGHT_UPLOAD_ENABLED=true. Keep it disabled until environment protection and delivery acceptance are authorized. Disable before future uploads if uncertain. Never cancel an in-flight upload as a rollback.

1. For fallback run `python3 .github/verify_delivery.py list` with authenticated read-only GitHub CLI. Shortlist covers the last 30 successful main push runs. Check the seven-day expiry, exact source SHA and artifact, version from the signed app Info.plist, and build. No candidate means stop.
2. Confirm automatic upload was skipped, no earlier attempt exists and App Store Connect has no such build or processing record. Uncertain delivery, missing history or expired artifacts require investigation.
3. Repository owner only, dispatch Manual TestFlight Upload from main with source_run, artifact (numeric ID), sha (full), build, version and confirm. No source edit. This consumes the single attempt even on cancellation. The same producer run ID serializes both routes. The source must already be complete with automatic upload skipped. History lookup fails closed above 100 matching-period runs.
4. Both routes validate the signed app, profile, build, report and digest before Apple credentials are used. Check upload receipt, processing and tester availability separately. Never retry an unknown result. No public distribution is requested.
5. For recovery disable future automatic uploads and review a revert of CI changes through normal checks. Preserve counters, reports and uploaded builds. Never restore a retired upload target.

## Backend and Website deployment

GitHub CI here does not deploy Render. An external auto-deploy setting could still react to a push; the operator must inspect it before promotion. Record the intended service/environment and approved SHA before deployment.

Backend runs from `backend/` with dependencies from `requirements.txt`; the established service entry point is `uvicorn main:app --host 0.0.0.0 --port $PORT`. Verify the actual hosting command rather than treating this as a settings change. Match API and worker environment identities. Schema prerequisites must already be satisfied; do not rerun applied migrations.

For worker-sensitive changes (recovery, retention, retry and schema cutovers), stop/drain old writers and confirm they cannot resume before starting incompatible new writers. Verify the hosting platform's actual deployment overlap behavior. A rolling deployment is not proof of safe exclusion. Keep the same database and preserve request/lease evidence; never reset pending work to force a rollout.

Website output is `website/dist`. Hosting build/publish settings are external. Keep both lockfiles until the selected host command has been verified. Serve actual `ads.txt`, `app-ads.txt`, `sw.js` and assets before SPA fallback; deep application routes need the intended HTML fallback. React's not-found screen is not proof of an HTTP 404. The retirement worker needs revalidation rather than immutable caching; see [PHASE5C.md](../website/PHASE5C.md).

## Acceptance and rollback

Verify service health, intended environment, authentication boundaries and non-mutating reads first. Then perform only approved physical/integration scenarios. Check static file MIME/status, deep links and legal pages on the website. Do not use paid AI, live notification sends or commercial ads as an unapproved smoke test.

Rollback must remain compatible with the installed schema and queued work. Do not roll back to workers that cannot enforce current retry/consent rules. Content erased by retention or evidence minimization is not restored by code rollback. Preserve financial/idempotency evidence; never undo migrations by deleting tables. Use the [migration index](../supabase/manual_migrations/README.md) and feature-specific cutover guidance.
