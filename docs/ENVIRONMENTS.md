# Environments and configuration catalog

Configuration names and contracts only, reviewed against repository code on 2026-12-11. No live values, accounts, credentials, policy amounts or deployment assertions are recorded here. Obtain values through the operator's approved secret/configuration store, not this document.

## Separation

`develop` is the development integration branch; `main` is the production promotion branch. A branch name alone does not prove a running service's environment. Backend inference requires `FCA_ENVIRONMENT` exactly `development` or `production`. Optional component identities use `dev` / `prod` and must agree with that explicit mapping. See `backend/environment.py`.

Android flavor (`dev` / `prod`) selects identity independently of debug/release. iOS environment requires agreement between compilation selection, bundle identity and plist configuration, not merely Debug/Release or a runtime override. Use checked-in flavor/environment definitions for compatible public endpoints and callbacks; do not copy values between environments. Actual cloud settings are external and must be checked separately.

## Backend runtime

| Names | Purpose / requirement | Source |
|---|---|---|
| `DATABASE_URL` | Secret connection string; required for configured DB access | `backend/database.py` |
| `SUPABASE_URL` | Environment's public service URL; must match trusted component identity | `backend/auth_service.py`, component validators |
| `SUPABASE_SERVICE_ROLE_KEY` | Server-only privileged key required for hard Auth deletion | `backend/account_deletion.py` |
| `FCA_ENVIRONMENT`, `OPENAI_API_KEY` | Explicit inference environment and server-only provider credential | `backend/environment.py`, `ai_service.py` |
| `FCA_BILLING_QUOTAS_ENABLED` | Optional backend gate. Off by default. Requires verified billing schema and separately enabled limits. | [Quota contract](../backend/AI_QUOTA_PRESENTATION.md) |
| `FCA_BILLING_ADS_ENABLED` | Optional backend gate. Only 1 enables suppression checks. Default off. Requires verified billing schema and a coordinated policy transition. | [Ad contract](../backend/CHAT_ADS.md) |
| `SMART_AGENT_ENABLED` | Structured-agent activation gate; do not infer live state | `backend/chat_service.py`, `agent_api.py` |
| `FCA_CHAT_RECOVERY_V2` | History/recovery/content cleanup activation; requires matching schema and clients | `backend/chat_recovery.py` |
| `DELETION_RECEIPTS_ENABLED` | Durable deletion receipt feature gate | `backend/deletion_receipts.py` |
| `RETURN_RECONCILIATION_ENABLED` | Current-state RETURN reconciliation gate | `backend/device_api.py` |
| `GOOGLE_MAPS_API_KEY` | Server-side geocoding credential; separate from restricted client keys | `backend/geocoding_service.py` |
| `CORS_ALLOWED_ORIGINS` | Exact comma-separated browser origins; no wildcard | `backend/main.py` |
| `RUN_DB_INIT` | Legacy/bootstrap initialization gate; false for existing managed environments | `backend/main.py` |

AI quota and monetary policies are DB-managed, not documented deployment defaults. Ad mode/frequency/version/effective time are also DB policy; missing/unavailable policy fails closed for advertising. AI consent is account state, not an environment grant. See [AI consent](../backend/AI_CONSENT.md) and [chat ads](../backend/CHAT_ADS.md).

### Native Push

Common names: `NATIVE_PUSH_ENABLED`, `NATIVE_PUSH_REMINDERS_ENABLED`, `NATIVE_PUSH_ENVIRONMENT`, `NATIVE_PUSH_ANDROID_PACKAGE`, and optional bounded cleanup setting `NATIVE_PUSH_CLEANUP_BATCH`.

Personal [billing notifications](../backend/NATIVE_PUSH.md#personal-billing-notifications) require `FCA_BILLING_NOTIFICATIONS_ENABLED=1` on API and worker at startup and `billing_plus_limits.notifications_enabled` in the same environment. Both default off. Verify the notification migration before activation.

Development credential cohort: `NATIVE_PUSH_PROJECT`, `NATIVE_PUSH_CREDENTIALS_FILE`, `NATIVE_PUSH_KEY_ID`, `NATIVE_PUSH_ENCRYPTION_KEY`, `NATIVE_PUSH_FINGERPRINT_KEY`.

Production uses `NATIVE_PUSH_IOS_PROD_ENABLED` and the corresponding `NATIVE_PUSH_IOS_PROD_PROJECT`, `NATIVE_PUSH_IOS_PROD_CREDENTIALS_FILE`, `NATIVE_PUSH_IOS_PROD_KEY_ID`, `NATIVE_PUSH_IOS_PROD_ENCRYPTION_KEY`, `NATIVE_PUSH_IOS_PROD_FINGERPRINT_KEY`. Despite the historical IOS prefix, this cohort is used for both native Production platforms. Do not rename it operationally. Encryption/fingerprint keys must satisfy the exact validator and be distinct; credentials stay outside Git. Source: `backend/native_push_security.py`.

API and worker configuration must agree. The current process reuses one connection per child pass, preserving individual transactions and closing resources before the next pass; this is not a general connection pool or a configuration change. See [NATIVE_PUSH.md](../backend/NATIVE_PUSH.md).

### Apple credentials and revocation

`APPLE_CREDENTIAL_ENVIRONMENT`, `APPLE_CREDENTIAL_KEYS_JSON`, `APPLE_CREDENTIAL_ACTIVE_KEY_ID`, `APPLE_TEAM_ID`, `APPLE_KEY_ID`, `APPLE_PRIVATE_KEY_BASE64`, `APPLE_NATIVE_CLIENT_ID` are validated by `backend/apple_credentials_security.py`. Treat key material and the keyring as secrets; identifiers still belong in approved operator configuration rather than copied account inventories. API and deletion workers must use compatible keyrings. See the [Apple credential contract](../backend/APPLE_CREDENTIALS.md).

### Contact and legacy Web Push

Contact: `CONTACT_ENABLED`, `CONTACT_TURNSTILE_SECRET`, `CONTACT_TURNSTILE_HOSTNAME`, `CONTACT_SMTP_HOST`, `CONTACT_SMTP_PORT`, `CONTACT_SMTP_USERNAME`, `CONTACT_SMTP_PASSWORD`, `CONTACT_SMTP_TIMEOUT`, `CONTACT_FROM_EMAIL`, `CONTACT_TO_EMAIL`. SMTP/Turnstile credentials are server-only. Source: `backend/contact_mail.py`; details: [CONTACT.md](../backend/CONTACT.md).

Legacy Web Push: `WEB_PUSH_ENABLED`, `VAPID_PUBLIC_KEY`, `VAPID_PRIVATE_KEY`, `VAPID_SUBJECT`. This compatibility path is distinct from native Push and is not required just to serve the public website. Private VAPID material remains server-only.

`FCA_JOIN_ADDRESS_DIAGNOSTICS` and hosting-provided `RENDER_EXTERNAL_HOSTNAME` participate in guarded diagnostics. Do not enable diagnostics or copy their output into public docs as part of normal setup. Benchmark-provider keys used by `geocoding_benchmark.py` are not core app prerequisites.

The optional [RevenueCat V2 reader](../backend/BILLING_SCHEMA.md#revenuecat-v2-evidence-boundary) uses deployment-specific project, product and server secret settings only when explicitly constructed. Never reuse probe credentials or include a V2 secret in a client.

The [RevenueCat receipt endpoint](../backend/BILLING_SCHEMA.md#revenuecat-webhook-receipt)
defaults off. Only `FCA_BILLING_WEBHOOKS_ENABLED=1` registers it at startup.
Under the deployment's RevenueCat prefix set `PROJECT_ID`, `APP_STORE_APP_ID`
and/or `PLAY_STORE_APP_ID`, `WEBHOOK_AUTHORIZATION` (complete header value)
and `WEBHOOK_SIGNING_SECRET`. Use separate random server credentials for each
integration, independent of the REST key. Verify the project/app mapping in
the provider dashboard before activation. Do not enable until storage,
downstream processing and recovery are ready.

The existing backend recovery cycle picks up [Billing events and due sources](../backend/BILLING_SCHEMA.md#event-processing-and-reconciliation)
only with `FCA_BILLING_PROCESSING_ENABLED=1` at startup. Default off.
Keep disabled until the scoped V2 catalog, credentials, trusted purchase
operations, subscription mappings and lifecycle integrations have been verified.
The receipt flag controls ingestion independently. Disabling processing on
restart retains pending receipts and source schedules. No separate worker.

Register the [private Billing API](../backend/BILLING_API.md) only with
`FCA_BILLING_API_ENABLED=1` at startup. Sales additionally require
`FCA_BILLING_SALES_ENABLED=1`, the webhook and processing flags and an
enabled product. Default off. Stop sales independently of account management,
receipt processing, entitlement enforcement and deletion. Never disable those
obligations merely because new purchases are closed.

## Mobile public runtime configuration

Android ignored `fca.dev.properties` / `fca.prod.properties` follow their `.example` files: `FCA_BASE_URL`, `SUPABASE_URL`, `OAUTH_CALLBACK_URI`, `SUPABASE_PUBLISHABLE_KEY`, and applicable `MAPS_API_KEY`. Process overrides are `FCA_ANDROID_DEV_MAPS_API_KEY` / `FCA_ANDROID_PROD_MAPS_API_KEY`. Firebase configuration is flavor-specific `google-services.json`. These are client configuration, not permission to embed server credentials.

iOS plist/environment values and Firebase configuration follow `Config/` and `AppEnvironment.swift`. Public configuration can be packaged, but publishing whole console exports or signing profiles is unnecessary. `ADS_COMMERCIAL_ENABLED` is a local compile-time gate in both apps; changing server ad policy alone does not override it. The reviewed implementation keeps commercial advertising disabled; this is not a claim about an installed artifact without verifying its build.

## CI signing inputs (names only)

| Route | Inputs referenced by the workflow |
|---|---|
| Android Dev | `FCA_FIREBASE_DEV_GOOGLE_SERVICES_JSON`, `FCA_ANDROID_DEV_SUPABASE_PUBLISHABLE_KEY` |
| Android Production | `FCA_ANDROID_UPLOAD_KEYSTORE_B64`, `FCA_ANDROID_KEYSTORE_PASSWORD`, `FCA_ANDROID_KEY_ALIAS`, `FCA_ANDROID_KEY_PASSWORD`, `FCA_ANDROID_PROD_MAPS_API_KEY`, `FCA_ANDROID_PROD_SUPABASE_PUBLISHABLE_KEY`, `FIREBASE_PROD_GOOGLE_SERVICES_JSON_B64` |
| iOS Dev / Intel / Codemagic | `FCA_IOS_DEV_CERT_P12_BASE64`, `FCA_IOS_DEV_CERT_P12_PASSWORD`, `FCA_DEV_PROFILE_BASE64`, `FCA_IOS_DEV_GOOGLE_SERVICE_INFO_BASE64` |
| iOS Production | `FCA_IOS_PROD_CERT_P12_BASE64`, `FCA_IOS_PROD_CERT_P12_PASSWORD`, `FCA_IOS_PROD_PROFILE_BASE64`, `FCA_IOS_PROD_GOOGLE_SERVICE_INFO_BASE64`, `FCA_IOS_PROD_SUPABASE_PUBLISHABLE_KEY` |
| TestFlight upload | `FCA_ASC_API_KEY_BASE64`, `FCA_ASC_KEY_ID`, `FCA_ASC_ISSUER_ID` |

Signing/upload controls include `FCA_DEV_SIGN_ENABLED`, `FCA_PROD_SIGN_ENABLED`, `FCA_TESTFLIGHT_UPLOAD_ENABLED`. Read the workflow's exact `secrets` versus `vars` scope and environment before configuring them. Base64 is an encoding, not encryption. Codemagic's checked-in environment group supplies the four Dev inputs and its preflight validates them before compilation. No production Codemagic route is declared.

## Website

Public build-time values: `VITE_CONTACT_API_BASE_URL`, `VITE_TURNSTILE_SITE_KEY`, `VITE_SITE_ADS_MODE`. Never place server secrets in `VITE_*`. Mock ads are local Development artwork; production builds force them off. `ads.txt` and `app-ads.txt` are public publisher verification files, not ad activation switches.

## Local tests and operator tools

Test-only opt-ins/DSNs vary by suite; see [DEVELOPMENT.md](DEVELOPMENT.md). Never alias them to a live DSN. The separate reconciliation CLI uses `FCA_RECONCILIATION_DSN` and intentionally ignores the ordinary application DSN; its preview and approved execution are described in [AI_BUDGET_RECONCILIATION.md](../backend/AI_BUDGET_RECONCILIATION.md).

No values in this catalog establish live deployment, provider consent configuration, store readiness or budget availability. Validate those externally without publishing their contents.
