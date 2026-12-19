# Technical documentation index

Reviewed against the repository on 2026-12-11. This index describes documentation scope, not live deployment state. The root [README](../README.md) is the public product introduction.

Start with [DEVELOPMENT](DEVELOPMENT.md), [RELEASE](RELEASE.md) and [ENVIRONMENTS](ENVIRONMENTS.md). Detailed protocols stay beside their components. The [migration index](../supabase/manual_migrations/README.md) distinguishes schema artifacts from verification and historical snapshots; it never authorizes replay of applied SQL.

## Entry points and work rules

- [PROJECT_STATUS](../PROJECT_STATUS.md): public architecture and capability overview.
- [AGENTS](../AGENTS.md): repository-wide development and documentation-maintenance rules.
- The root work record is local, ignored and not a public documentation dependency.

## Reading conventions

- **Current contract**: behavior/configuration to verify against the named code. Embedded dated test totals and initial cutover steps remain historical evidence, not live readiness claims.
- **Historical reference**: design/snapshot/approval record, not current setup instructions. Retired contracts must not be reintroduced by following an old checklist.
- Operator execution records, credentials, incident evidence and live resource inventories belong outside this public repository. Removing them from current Markdown does not erase Git history.
- Update the relevant component contract when behavior changes; update central guides only for setup/release/environment changes. Avoid duplicating run IDs, version lists and execution logs.

## Documents reviewed

| Document | Scope |
|---|---|
| [.github/CI.md](../.github/CI.md) | Current contract / component guide — CI implementation details |
| [ACCOUNT_DELETION.md](../ACCOUNT_DELETION.md) | Current contract / component guide — Account deletion |
| [android/ACCOUNT_SETTINGS.md](../android/ACCOUNT_SETTINGS.md) | Current contract / component guide — Android account actions and chat following |
| [android/ADDRESS_PREVIEW.md](../android/ADDRESS_PREVIEW.md) | Current contract / component guide — Dev address proposals and Lite Mode preview |
| [android/CHAT_ADS.md](../android/CHAT_ADS.md) | Current contract / component guide — Android chat native ads — Phase 2 |
| [android/NATIVE_PUSH.md](../android/NATIVE_PUSH.md) | Current contract / component guide — Android Native Push |
| [android/PRODUCTION_READINESS.md](../android/PRODUCTION_READINESS.md) | Current contract / component guide — Android Production readiness checklist |
| [android/README.md](../android/README.md) | Current contract / component guide — Family Car Agent for Android |
| [backend/ACCOUNT_DELETION_RECEIPTS.md](../backend/ACCOUNT_DELETION_RECEIPTS.md) | Current contract / component guide — Durable deletion confirmation and local cleanup |
| [backend/AGENT_SEMANTIC_RESOLUTION.md](../backend/AGENT_SEMANTIC_RESOLUTION.md) | Historical reference — Semantic preparation contract (Architecture C) |
| [backend/AI_BUDGET_RECONCILIATION.md](../backend/AI_BUDGET_RECONCILIATION.md) | Current contract / component guide — Owner-only AI budget reconciliation |
| [backend/AI_CONSENT.md](../backend/AI_CONSENT.md) | Current contract / component guide — Account-level AI consent |
| [backend/AI_QUOTA_PRESENTATION.md](../backend/AI_QUOTA_PRESENTATION.md) | Current contract / component guide — Personal AI quota presentation |
| [backend/APPLE_CREDENTIALS.md](../backend/APPLE_CREDENTIALS.md) | Current contract / component guide — Native Apple credential capture |
| [backend/APPLE_REVOCATION.md](../backend/APPLE_REVOCATION.md) | Current contract / component guide — Stage 2 — Development account deletion |
| [backend/BILLING_SCHEMA.md](../backend/BILLING_SCHEMA.md) | Storage contract and isolated verification — disabled billing foundation |
| [backend/BILLING_API.md](../backend/BILLING_API.md) | Authenticated Billing contract, store handoff, verification and mobile recovery |
| [backend/CHAT_ADS.md](../backend/CHAT_ADS.md) | Current contract / component guide — Chat ads control plane — phase 1 |
| [backend/CHAT_HISTORY_RECOVERY.md](../backend/CHAT_HISTORY_RECOVERY.md) | Current contract / component guide — Chat history, recovery and content retention |
| [backend/CHAT_SAFE_RETRY.md](../backend/CHAT_SAFE_RETRY.md) | Current contract / component guide — Explicit safe retry |
| [backend/CONTACT.md](../backend/CONTACT.md) | Current contract / component guide — Public contact endpoint |
| [backend/HISTORY_API.md](../backend/HISTORY_API.md) | Current contract / component guide — Shared vehicle usage History |
| [backend/LEGAL_ACCEPTANCE.md](../backend/LEGAL_ACCEPTANCE.md) | Current contract / component guide — Onboarding legal acceptance |
| [backend/NATIVE_PUSH.md](../backend/NATIVE_PUSH.md) | Current contract / component guide — Native Push Backend |
| [backend/OPENAI_MIGRATION.md](../backend/OPENAI_MIGRATION.md) | Current contract / component guide — OpenAI adapter and accounting contract |
| [backend/RETURN_EVIDENCE_MINIMIZATION.md](../backend/RETURN_EVIDENCE_MINIMIZATION.md) | Current contract / component guide — RETURN evidence minimization — manual rollout |
| [backend/RETURN_RECONCILIATION.md](../backend/RETURN_RECONCILIATION.md) | Current contract / component guide — Current-state RETURN reconciliation |
| [backend/RETURN_RECOVERY.md](../backend/RETURN_RECOVERY.md) | Current contract / component guide — RETURN recovery — Phase 1 |
| [backend/SHARED_FAMILY_ADDRESSES.md](../backend/SHARED_FAMILY_ADDRESSES.md) | Current contract / component guide — Shared family addresses and unambiguous joining |
| [backend/SMART_AGENT_UPGRADE.md](../backend/SMART_AGENT_UPGRADE.md) | Current contract / component guide — Smart agent implementation guide |
| [backend/TAKE_SESSION_METADATA.md](../backend/TAKE_SESSION_METADATA.md) | Current contract / component guide — TAKE session metadata — Current Snapshot policy |
| [CARPLAY_VEHICLE_AUTHORITY.md](../CARPLAY_VEHICLE_AUTHORITY.md) | Current contract / component guide — MC-SEC-003: one vehicle-state authority |
| [docs/DEVELOPMENT.md](DEVELOPMENT.md) | Central operating guide — Local development and verification |
| [docs/ENVIRONMENTS.md](ENVIRONMENTS.md) | Central operating guide — Environments and configuration catalog |
| [docs/RELEASE.md](RELEASE.md) | Central operating guide — Build, release and deployment |
| [ios/AUTHENTICATION.md](../ios/AUTHENTICATION.md) | Current contract / component guide — Dev authentication implementation and review |
| [ios/CHAT.md](../ios/CHAT.md) | Current contract / component guide — Native iOS chat |
| [ios/CHAT_ADS.md](../ios/CHAT_ADS.md) | Current contract / component guide — iOS chat Native Ads — local implementation |
| [ios/Checks/ACCOUNT_DELETION_KEYCHAIN.md](../ios/Checks/ACCOUNT_DELETION_KEYCHAIN.md) | Current contract / component guide — Persistent-reference deletion recovery regression |
| [ios/Checks/RETURN_RECOVERY.md](../ios/Checks/RETURN_RECOVERY.md) | Current contract / component guide — RETURN recovery verification |
| [ios/Checks/SHORTCUT_ENVIRONMENTS.md](../ios/Checks/SHORTCUT_ENVIRONMENTS.md) | Current contract / component guide — Environment-specific Shortcut templates |
| [ios/CI.md](../ios/CI.md) | Current contract / component guide — iOS validation and signed builds |
| [ios/DASHBOARD.md](../ios/DASHBOARD.md) | Current contract / component guide — Native iOS dashboard |
| [ios/ENTRY_UI.md](../ios/ENTRY_UI.md) | Current contract / component guide — iOS entry and consent UI |
| [ios/NATIVE_DEVICE_SETUP.md](../ios/NATIVE_DEVICE_SETUP.md) | Current contract / component guide — Native iOS device setup (Dev, Phase 6) |
| [ios/NATIVE_PUSH_PRODUCTION.md](../ios/NATIVE_PUSH_PRODUCTION.md) | Current contract / component guide — Native Push Production integration |
| [ios/NATIVE_RETURN_LOCATION.md](../ios/NATIVE_RETURN_LOCATION.md) | Current contract / component guide — Native RETURN location acquisition |
| [ios/OFFLINE_EVENT_QUEUE.md](../ios/OFFLINE_EVENT_QUEUE.md) | Current contract / component guide — Durable native vehicle queue — Phase 2 |
| [ios/PRODUCTION_APPLE_READINESS.md](../ios/PRODUCTION_APPLE_READINESS.md) | Current contract / component guide — iOS Production runtime and Apple readiness |
| [ios/README.md](../ios/README.md) | Current contract / component guide — Family Car Agent for iOS |
| [ios/README_ASSETS.md](../ios/README_ASSETS.md) | Current contract / component guide — iOS asset system |
| [ios/TESTFLIGHT.md](../ios/TESTFLIGHT.md) | Current contract / component guide — TestFlight upload paths |
| [README.md](../README.md) | Product overview — README |
| [SECURITY_HARDENING.md](../SECURITY_HARDENING.md) | Current contract / component guide — Implemented legacy Web Push and authentication boundaries |
| [supabase/bootstrap/2026-09-30/README.md](../supabase/bootstrap/2026-09-30/README.md) | Historical reference — FCA authoritative database checkpoint — 2026-09-30 |
| [supabase/manual_migrations/2026101801_native_push_README.md](../supabase/manual_migrations/2026101801_native_push_README.md) | Historical reference — Native Push foundation migration reference |
| [supabase/manual_migrations/README.md](../supabase/manual_migrations/README.md) | Current contract / component guide — Manual migration index |
| [supabase/schema_baseline/README.md](../supabase/schema_baseline/README.md) | Historical reference — FCA current production schema baseline |
| [tools/contact/README.md](../tools/contact/README.md) | Current contract / component guide — Local contact setup — PowerShell 7 |
| [VEHICLE_CREATION.md](../VEHICLE_CREATION.md) | Current contract / component guide — Vehicle/device creation bounds (MC-SEC-002) |
| [VEHICLE_RECONCILIATION.md](../VEHICLE_RECONCILIATION.md) | Current contract / component guide — Internal bounded Vehicle Identity admission (MC-SEC-001) |
| [website/CONTACT.md](../website/CONTACT.md) | Current contract / component guide — Contact form — frontend integration |
| [website/PHASE5B.md](../website/PHASE5B.md) | Historical reference — Phase 5B — local implementation |
| [website/PHASE5C.md](../website/PHASE5C.md) | Historical reference — Phase 5C — legacy frontend retirement |
| [website/README.md](../website/README.md) | Current contract / component guide — Family Car Agent public website |
| [website/SITE_ADS.md](../website/SITE_ADS.md) | Current contract / component guide — Website display ad preview |
| [website/VEHICLE_GUIDE_MEDIA_REVIEW.md](../website/VEHICLE_GUIDE_MEDIA_REVIEW.md) | Historical reference — Guide media approval record |
