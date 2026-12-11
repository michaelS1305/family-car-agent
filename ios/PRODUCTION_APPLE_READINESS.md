# iOS Production runtime and Apple readiness

Current implementation requirements and historical cutover notes. Live configuration, signing and deployment are not verified by this document. See [RELEASE](../docs/RELEASE.md) and the [migration index](../supabase/manual_migrations/README.md).

## Runtime and Release

`SessionComposition` is used by `VehicleSessionRuntime`: trusted compilation selection,
Bundle ID and `FCAEnvironment` must agree before constructing the vault/API/session.
Production is `FCA_PRODUCTION`, `com.familycaragent.app`, `production`; there is no Dev fallback.
Vehicle take/return App Intents and setup UI are available in Release. Diagnostic connection
and offline probe intents remain DEBUG-only. Production metadata verification requires both
product actions and rejects diagnostic actions. Synthetic metadata checks are not evidence
of an actual signed Xcode build; run the existing production wrapper verification on macOS.

## Backend configuration (API and deletion worker must agree)

| Variable | Production requirement |
| --- | --- |
| APPLE_CREDENTIAL_ENVIRONMENT | `prod` |
| APPLE_NATIVE_CLIENT_ID | `com.familycaragent.app` |
| APPLE_TEAM_ID | Owner-verified team matching the existing app/profile validators |
| APPLE_KEY_ID | Owner-verified 10-character Apple Sign in with Apple key ID |
| APPLE_PRIVATE_KEY_BASE64 | Base64 of the matching P-256 PEM private key, secret only |
| APPLE_CREDENTIAL_ACTIVE_KEY_ID | Existing identifier in the configured keyring |
| APPLE_CREDENTIAL_KEYS_JSON | JSON mapping 1–4 key identifiers to distinct base64 32-byte keys |
| SUPABASE_URL | Intended Production project URL, validated against the source configuration |
| SUPABASE_SERVICE_ROLE_KEY | Matching Production secret for existing Auth deletion |
| DATABASE_URL | Matching Production database, existing backend connection convention |

No Key ID or private key availability has been verified by this task. No secrets were generated.
Keep keys stable and backed up securely. Apple keys must differ from all four original and
iOS Production Native Push encryption/fingerprint keys. Separate deployments must use their
own Apple keyrings; code cannot prove cross-server secret uniqueness. Existing Dev ciphertext
format/AAD and key identifiers are unchanged. Do not remove keys while records still use them.

Apple Developer: owner must verify Sign in with Apple capability for the exact native App ID,
Team and provisioning entitlement, and a matching authorized signing key. Supabase Production
Auth must enable Apple with the native client ID as an accepted audience, matching provider
credentials and existing identity matching. Native authentication must not substitute an
unrelated web Services ID. Existing Supabase JWT verification requires ES256; confirm project
signing configuration separately. Google authentication/callback configuration is unchanged.
Canonical website/legal availability and privacy declarations still require release verification.

## Historical initial migration preconditions

Use `supabase/manual_migrations/2026111801_apple_production_credentials_revocation.sql`
only for a verified fresh target after separate approval. Never rerun it where applied. It is transactional and deliberately not repeatable. It expects
the four-column deletion foundation, all NOT NULL, with exactly the five named constraints
and definitions from `2026091603_account_deletion_jobs.sql`, phase default `draining`,
timestamp defaults `clock_timestamp()`. Owner confirmed names/types/phases, but live default,
nullability and full expression metadata still need confirmation. Any mismatch aborts.
It requires postgres execution, Supabase anon/authenticated roles, auth.users/auth.identities,
and absent Apple tables, identity sequence and manual-resolution function. Existing Dev Apple
schemas are intentionally rejected; do not apply this fresh-schema migration to Development.
The new identity constraint accepts only the exact Dev/client and Prod/client pairs.

The broader existing deletion dependencies (application tables, Auth identity columns, backend
DB role privileges) must already match the deployed deletion implementation; this migration
does not install or certify them. Do not use the old Dev migrations blindly in Production.
Use the adjacent `_verify.sql` file for read-only metadata, RLS, ACL and state verification.
No verification query prints credential ciphertext, tokens, owner identity or personal data.

Deployment order, after approval:
1. Back up schema/data and preserve encryption keys; inspect live prerequisite metadata.
2. Stop ALL old deletion workers, including embedded API workers and automatic restarts;
   stop deletion/credential writers. A rolling mixed-version deployment is unsafe.
3. Apply the single additive transaction, run verification, confirm pre-existing jobs survive.
4. Configure matching secrets on API/worker, deploy matching backend while workers remain stopped.
5. Validate configuration/schema, then start only updated API/workers; monitor safe categories.
6. Separately build/sign iOS Release and verify real device Apple capture, logout/relogin,
   Push, Shortcuts and explicit test-account deletion/revocation end to end with approval.

Rollback: transaction failures roll back atomically. After commit, do not drop new columns/tables,
erase credentials or restart old workers: that can skip revocation and lose durable state.
Stop processing and use a reviewed forward fix, or an approved backup recovery plan coordinated
with irreversible external Auth/Apple operations. There is no automatic down migration.

## Deletion semantics and limits

Existing preview/confirmation, ownership, generations, fencing, retries and non-Apple behavior
remain. Revocation and resumed finalization now require server-pinned Supabase/client/environment
identity. No credential is silently selected from another environment.

Authorization-code capture is still best effort. A missing credential cannot guarantee Apple
revocation; existing manual-required handling remains. Application data cleanup precedes Apple
revocation, and the existing manual-required terminal path can permit Auth deletion. A completed
account-deletion status is not proof that Apple revocation succeeded. Manual resolution requires
the existing explicit administrative procedure and arranged user instructions; no automatic
manual approval or new recovery guarantee was introduced.

## Validation

Use the offline Apple suite and existing iOS Apple/session checks described in [DEVELOPMENT](../docs/DEVELOPMENT.md). Mock revocation does not establish provider configuration. Real credential capture, account deletion and Apple revocation need explicit authorization and a dedicated test account; they are not harmless smoke tests.
