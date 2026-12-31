# Family Car Agent — system overview

Last reviewed: 2026-12-11. Sources: the existing develop working tree, source/configuration/tests and the linked component documents. This is an implementation overview, not a live deployment inventory. Uncommitted documentation/cleanup can differ from published branches; verify Git before acting. See [README](README.md) for the product introduction and [documentation index](docs/README.md) for detailed guides.

## Product and architecture

Family Car Agent helps families coordinate shared vehicles, reservations, usage and maintenance through native apps and an optional AI assistant. Hebrew RTL, light/dark themes and accessibility are part of the native experience.

Android and iOS authenticate through Supabase and call the FastAPI Backend. PostgreSQL holds authoritative family permissions, business state and durable request/effect evidence. The Backend invokes OpenAI for structured interpretation; validation, target resolution, proposal confirmation and execution remain server-owned. Device queues preserve vehicle events across interrupted connectivity. Native Push uses FCM, including APNs delivery for iOS. Its Supervisor keeps one deadline-bounded child and one lazy DB connection across healthy passes; provider/configuration resources remain per-pass. Commit hints request full passes while a durable queue and reminder check covers missed hints. See [Native Push](backend/NATIVE_PUSH.md#dispatcher) for lifecycle and safety boundaries.

The public React/Vite website provides product information, support, guides, contact and legal documents. It is separate from the retired authenticated browser application. Contact uses the Backend with Turnstile and SMTP; it is not app authentication.

## Repository map

| Location | Responsibility and starting reference |
|---|---|
| `backend/` | Python/FastAPI APIs, business rules, workers and tests; [agent](backend/SMART_AGENT_UPGRADE.md), [Push](backend/NATIVE_PUSH.md) |
| `android/` | Kotlin/Compose native app, Gradle flavors and tests; [Android guide](android/README.md) |
| `ios/` | Swift/SwiftUI/UIKit app, SwiftPM dependencies, checks and signing helpers; [iOS guide](ios/README.md) |
| `website/` | React/TypeScript/Vite public site and static verification files; [website guide](website/README.md) |
| `supabase/` | Versioned manual migrations, verification SQL and historical snapshots; [migration index](supabase/manual_migrations/README.md) |
| `assets/` | Shared retained artwork; [iOS resource ownership](ios/README_ASSETS.md) |
| `tools/` | Focused operator/development helpers; [contact tooling](tools/contact/README.md) |
| `.github/`, `codemagic.yaml` | CI, scope checks, build/sign/upload routes; [release guide](docs/RELEASE.md) |
| `docs/` | Central development, release and environment documentation |

Local environments, generated output, signing material and private working files are not source-of-truth inputs to publish. Retired tracked assets/browser files are not current build dependencies; compatibility mechanisms must still be preserved.

## Environments and services

Development and Production have separate runtime identities, configuration and data. A branch or Debug/Release label alone does not establish an environment. Backend inference uses explicit environment validation; Android flavors and iOS compilation/bundle/plist checks prevent accidental cross-environment fallback.

Repository integrations include Supabase/PostgreSQL/Auth, OpenAI, Firebase/FCM/APNs, Apple and Google sign-in, Google Maps/geocoding, AdMob/UMP, Turnstile/SMTP, Render hosting and GitHub Actions/Codemagic builds. This list describes integrations, not verified account configuration or availability. Versions and required setting names belong in [DEVELOPMENT](docs/DEVELOPMENT.md) and [ENVIRONMENTS](docs/ENVIRONMENTS.md), not a duplicate inventory here.

## Capability state in source

The [billing storage contract](backend/BILLING_SCHEMA.md) defines an additive, disabled schema and backward-compatible advertising epochs. It does not activate purchases or change Free access. Deployment requires separate verification. The [internal ledger](backend/billing_ledger.py) supports on-demand billing identities and versioned store histories without a public endpoint. The [local resolver](backend/billing_entitlements.py) evaluates verified access and ad holds independently. [Family commands](backend/billing_family.py) manage allocation periods, payer approval and verified transitions. [Personal AI limits](backend/AI_QUOTA_PRESENTATION.md) support optional entitlement-aware admission and display, disabled by default. [Ad suppression](backend/CHAT_ADS.md) has a separate default-off gate and uses per-user generations. The [billing lifecycle guards](backend/BILLING_SCHEMA.md#membership-and-deletion) integrate membership and deletion at the database boundary. [Personal notifications](backend/NATIVE_PUSH.md#personal-billing-notifications) use the existing queue behind independent opt-ins.

The [private Billing API](backend/BILLING_API.md) provides shared Android and iOS contracts for status, catalog, SDK identity, purchase intent, restore, payer decisions and family seats. Registration and sales are separate opt-ins. The internal [RevenueCat V2 reader](backend/BILLING_SCHEMA.md#revenuecat-v2-evidence-boundary) matches subscription history to existing billing identities and independently verified transaction evidence outside request transactions. The reader cannot grant access. [Store recovery](backend/BILLING_SCHEMA.md#recovery-of-store-operations) reuses scheduled processing for interrupted purchases and retains unresolved evidence for review.

The [RevenueCat webhook receiver](backend/BILLING_SCHEMA.md#revenuecat-webhook-receipt) is separately disabled by default. It authenticates and persists receipts without performing business processing or calling providers.
The independently gated [event processor](backend/BILLING_SCHEMA.md#event-processing-and-reconciliation) uses the existing recovery cycle. It validates local evidence or consults RevenueCat outside the database before committing Ledger, family and notification changes together.

The [StoreKit sandbox probe](tools/rc_probe/README.md) and [Android billing probe](tools/rc_probe/android/README.md) are standalone Development tools outside the shipping apps and Backend. The receiver can route signed Sandbox events from both stores into separate evidence databases. Observations grant no FCA permissions or benefits.

The probe distinguishes device entitlement state from webhook delivery. Its standalone receiver checks authorization, the signature over the timestamp and raw body, and the sandbox app context. It keeps filtered observations keyed by pseudonymous event ID and records authenticated deliveries separately. A renewal can establish continuity with other observed renewals even when the initial purchase notification is missing. A device entitlement alone cannot establish webhook coverage.

| Capability | Implementation state and boundary |
|---|---|
| Accounts, families and vehicles | Implemented with authenticated family scope, onboarding legal acceptance, vehicle metadata and lifecycle controls |
| Reservations, maintenance and usage history | Implemented; Backend owns validation, authorization and effect consistency |
| Vehicle connection/disconnection | Native platform-specific Bluetooth and iPhone Shortcuts/CarPlay paths, durable queues, RETURN recovery/reconciliation; permissions and OS delivery require device verification |
| AI assistant | Implemented with OpenAI, structured proposals, account-level consent, server quotas/accounting and durable recovery; runtime policy/credentials still govern admission |
| AI consent | Implemented across Backend/DB/mobile, including revocation and provider-dispatch fencing; absent consent is not permission |
| Native Push and reminders | Implemented; environment gates, provider configuration and device state determine delivery |
| Native advertising | AdMob/UMP integration and server opportunities implemented; both apps' commercial compile-time gates are false in the reviewed code. Test mode still requires server policy and privacy gates |
| Website advertising | Local mock placements implemented. Production builds force them off; no live AdSense script/request integration is implemented |
| Privacy/retention/deletion | Legal version 2.0, consent records, chat content retention and account deletion implemented. RETURN candidate raw evidence is minimized while fingerprints remain |
| Public store links | To be added when destinations are available and approved; current source does not establish store availability |

No live flag, migration state, consent-provider setting, installed binary or deployment SHA was inspected for this overview. Do not infer live enablement from implementation. Internal proposals and unapproved commercial roadmap items are not public capability commitments.

## Project roadmap

The sequence below describes work areas and release gates. Local verification
does not establish store availability or production readiness.

1. Advertising infrastructure
2. Resource and cost optimization
3. Performance and user experience
4. FCA Plus subscriptions and cross-platform integration
5. Monitoring and operations, including billing recovery and reconciliation
6. Project-wide review, cleanup and simplification after dependency checks
7. CI/CD, build and release workflows, with component-aware validation, manual Intel experiments, main-only Production signing and guarded automatic/manual TestFlight delivery — develop implementation pending mobile CI acceptance. Local Android CI candidate verifies SDK and native artifacts with SHA-256 and SHA-512 and supports a narrowly scoped cache transition
8. Security and privacy
9. Store preparation
10. Final acceptance across devices, services and website download links

## Decisions and invariants to preserve

- Server-authenticated identity and family authorization remain authoritative. Client IDs, model output and cached device state do not grant permissions.
- Keep business actions deterministic and confirmation-gated where required; do not bypass scope/validation because the model selected a tool. [Agent contract](backend/SMART_AGENT_UPGRADE.md).
- Preserve logical request IDs, fingerprints, context revisions, leases and durable effect evidence. Transport retry exhaustion is not proof of terminal execution. Safe Retry requires server evidence and existing limits; do not recreate bubbles/actions to recover. [Chat recovery](backend/CHAT_HISTORY_RECOVERY.md), [safe retry](backend/CHAT_SAFE_RETRY.md).
- AI consent, onboarding legal acceptance and ad privacy are distinct decisions. Revocation is synchronized at the provider boundary; existing results/non-AI decisions remain accessible. [AI consent](backend/AI_CONSENT.md), [legal acceptance](backend/LEGAL_ACCEPTANCE.md).
- Quotas, accounting and ad opportunities have different purposes. Preserve their idempotency and failure semantics; unknown provider outcomes cannot be treated as free or unexecuted. [OpenAI/accounting](backend/OPENAI_MIGRATION.md), [quotas](backend/AI_QUOTA_PRESENTATION.md), [ads](backend/CHAT_ADS.md).
- Ads are ephemeral, not conversation history or AI input. Policy/load failure must not fail chat; no historical replay or implicit commercial activation.
- Preserve original vehicle-event identity and local evidence, immutable server fingerprints and causal ordering. Do not manufacture RETURN events or rewrite timestamps to unblock a queue. [Recovery](backend/RETURN_RECOVERY.md), [reconciliation](backend/RETURN_RECONCILIATION.md), [minimization](backend/RETURN_EVIDENCE_MINIMIZATION.md).
- Content deletion is not deletion of all operational evidence. Applied migrations, old/new worker compatibility and deletion fences require coordinated handling; no automatic replay of SQL or reset of counters. [Account deletion](ACCOUNT_DELETION.md), [release coordination](docs/RELEASE.md).
- Non-urgent financial retention and deletion-receipt cleanup have independent idle deadlines within the existing maintenance loop; full batches and failures remain due on fast passes. Deletion/recovery cadence and retention thresholds are unchanged. [Accounting retention](backend/OPENAI_MIGRATION.md#atomic-accounting-and-retention), [deletion receipts](backend/ACCOUNT_DELETION_RECEIPTS.md#security-and-database).

## Continuing work

Read [AGENTS.md](AGENTS.md), the local work record if present, and the relevant depth documents. Use [DEVELOPMENT](docs/DEVELOPMENT.md) for test levels and [RELEASE](docs/RELEASE.md) for separate build, signing, upload and deployment authorization. Keep daily progress and private operational decisions out of this public overview. Update it when architecture, capabilities or documented invariants change, with the source and review date.
