# Manual migration index

This is an artifact/dependency index, not a command to replay SQL. SQL definitions and dedicated verification scripts remain authoritative. Existing Development and Production environments have an execution history; filenames alone do not establish whether a migration has run.

## Existing environments

The owner has reported the recent vehicle-license-plate, chat recovery, chat ads, safe retry, AI consent and RETURN evidence minimization migrations applied and verified in both environments. This documentation review did not connect to either database. Do not rerun these migrations. For any earlier artifact, consult the operator's private execution record and read-only schema verification before planning work; absence of a public status entry is not permission to apply it.

A safe rollout requires a reviewed prerequisite list, preflight, backup/recovery plan, operator execution in Development, postflight, compatible Backend validation, then separately approved Production execution. Coordinate old/new writers where the feature contract requires draining. Migration transaction success is not proof that clients or feature gates were deployed. Never infer a rollback by dropping evidence tables.

## Fresh environments and historical boundaries

- [2026-09-30 checkpoint](../bootstrap/2026-09-30/README.md): dated snapshot incorporating effects through `2026092701`; not a December schema or an upgrade for an existing DB.
- [Earlier baseline](../schema_baseline/README.md): historical reference, superseded by that checkpoint for its stated scope.
- A new empty environment needs an individually reviewed chain after the checkpoint, including provider-owned prerequisites. Do not blindly run every SQL file: verify scripts are not migrations, and older effects may already be included.
- Local fixture databases in tests deliberately use partial synthetic schemas; they are not instructions for bootstrapping Supabase.

## SQL inventory

| File | Purpose | Topic |
|---|---|---|
| [2026090601_family_roles_expand.sql](2026090601_family_roles_expand.sql) | Schema/data migration | family roles expand |
| [2026090602_family_creator_contract.sql](2026090602_family_creator_contract.sql) | Schema/data migration | family creator contract |
| [2026090603_push_subscriptions.sql](2026090603_push_subscriptions.sql) | Schema/data migration | push subscriptions |
| [2026090801_revoke_browser_application_data_access.sql](2026090801_revoke_browser_application_data_access.sql) | Schema/data migration | revoke browser application data access |
| [2026090801_verify_browser_application_data_access.sql](2026090801_verify_browser_application_data_access.sql) | Read-only verification | verify browser application data access |
| [2026091401_gemini_capacity.sql](2026091401_gemini_capacity.sql) | Schema/data migration | gemini capacity |
| [2026091402_geocoding_capacity.sql](2026091402_geocoding_capacity.sql) | Schema/data migration | geocoding capacity |
| [2026091501_carplay_transition_rate_limit.sql](2026091501_carplay_transition_rate_limit.sql) | Schema/data migration | carplay transition rate limit |
| [2026091601_family_code_history.sql](2026091601_family_code_history.sql) | Schema/data migration | family code history |
| [2026091602_family_address_confirmations.sql](2026091602_family_address_confirmations.sql) | Schema/data migration | family address confirmations |
| [2026091603_account_deletion_jobs.sql](2026091603_account_deletion_jobs.sql) | Schema/data migration | account deletion jobs |
| [2026091701_revoke_browser_broadcast_execute.sql](2026091701_revoke_browser_broadcast_execute.sql) | Schema/data migration | revoke browser broadcast execute |
| [2026092001_vehicle_identity_foundation.sql](2026092001_vehicle_identity_foundation.sql) | Schema/data migration | vehicle identity foundation |
| [2026092301_vehicle_events_accepted_device_index.sql](2026092301_vehicle_events_accepted_device_index.sql) | Schema/data migration | vehicle events accepted device index |
| [2026092501_vehicle_creation_bounds.sql](2026092501_vehicle_creation_bounds.sql) | Schema/data migration | vehicle creation bounds |
| [2026092502_carplay_vehicle_authority.sql](2026092502_carplay_vehicle_authority.sql) | Schema/data migration | carplay vehicle authority |
| [2026092701_registered_device_vehicle_bindings.sql](2026092701_registered_device_vehicle_bindings.sql) | Schema/data migration | registered device vehicle bindings |
| [2026101301_vehicle_metadata_and_manufacturers.sql](2026101301_vehicle_metadata_and_manufacturers.sql) | Schema/data migration | vehicle metadata and manufacturers |
| [2026101401_vehicle_maintenance.sql](2026101401_vehicle_maintenance.sql) | Schema/data migration | vehicle maintenance |
| [2026101801_native_push_foundation.sql](2026101801_native_push_foundation.sql) | Schema/data migration | native push foundation |
| [2026101801_native_push_verify.sql](2026101801_native_push_verify.sql) | Read-only verification | native push verify |
| [2026101901_native_push_reminders.sql](2026101901_native_push_reminders.sql) | Schema/data migration | native push reminders |
| [2026101901_native_push_reminders_verify.sql](2026101901_native_push_reminders_verify.sql) | Read-only verification | native push reminders verify |
| [2026111201_native_push_ios_revocation.sql](2026111201_native_push_ios_revocation.sql) | Schema/data migration | native push ios revocation |
| [2026111401_apple_credentials.sql](2026111401_apple_credentials.sql) | Schema/data migration | apple credentials |
| [2026111501_apple_revocation.sql](2026111501_apple_revocation.sql) | Schema/data migration | apple revocation |
| [2026111801_apple_production_credentials_revocation.sql](2026111801_apple_production_credentials_revocation.sql) | Schema/data migration | apple production credentials revocation |
| [2026111801_apple_production_credentials_revocation_verify.sql](2026111801_apple_production_credentials_revocation_verify.sql) | Read-only verification | apple production credentials revocation verify |
| [2026111901_legal_acceptances.sql](2026111901_legal_acceptances.sql) | Schema/data migration | legal acceptances |
| [2026112201_return_recovery.sql](2026112201_return_recovery.sql) | Schema/data migration | return recovery |
| [2026112301_return_current_state_reconciliation.sql](2026112301_return_current_state_reconciliation.sql) | Schema/data migration | return current state reconciliation |
| [2026112401_take_session_metadata.sql](2026112401_take_session_metadata.sql) | Schema/data migration | take session metadata |
| [2026112601_join_location_verification.sql](2026112601_join_location_verification.sql) | Schema/data migration | join location verification |
| [2026112701_account_deletion_receipts.sql](2026112701_account_deletion_receipts.sql) | Schema/data migration | account deletion receipts |
| [2026112901_agent_proposals.sql](2026112901_agent_proposals.sql) | Schema/data migration | agent proposals |
| [2026120301_ai_provider_budget.sql](2026120301_ai_provider_budget.sql) | Schema/data migration | ai provider budget |
| [2026120301_ai_provider_budget_verify.sql](2026120301_ai_provider_budget_verify.sql) | Read-only verification | ai provider budget verify |
| [2026120401_vehicle_license_plates.sql](2026120401_vehicle_license_plates.sql) | Schema/data migration | vehicle license plates |
| [2026120501_chat_history_recovery.sql](2026120501_chat_history_recovery.sql) | Schema/data migration | chat history recovery |
| [2026120601_chat_ads.sql](2026120601_chat_ads.sql) | Schema/data migration | chat ads |
| [2026120701_chat_safe_retry.sql](2026120701_chat_safe_retry.sql) | Schema/data migration | chat safe retry |
| [2026120901_ai_consent.sql](2026120901_ai_consent.sql) | Schema/data migration | ai consent |
| [2026120902_return_evidence_minimization.sql](2026120902_return_evidence_minimization.sql) | Schema/data migration | return evidence minimization |
| [2026120902_return_evidence_minimization_verify.sql](2026120902_return_evidence_minimization_verify.sql) | Read-only verification | return evidence minimization verify |
| [2026121801_billing_preflight.sql](2026121801_billing_preflight.sql) | Read-only prerequisite checks | [Explicit session target required](../../backend/BILLING_SCHEMA.md) |
| [2026121801_billing.sql](2026121801_billing.sql) | Additive migration | Disabled billing storage and advertising epochs after chat ads |
| [2026121801_billing_postflight.sql](2026121801_billing_postflight.sql) | Read-only verification | Immediately after first application, before provisioning |
| [2026121802_billing_lifecycle.sql](2026121802_billing_lifecycle.sql) | Additive migration | After verified billing storage, before sales. Same explicit environment. [Lifecycle contract](../../backend/BILLING_SCHEMA.md) |
| [2026121803_billing_notifications.sql](2026121803_billing_notifications.sql) | Additive migration | Requires lifecycle and native push reminders. Verify environment and existing event constraint first. [Delivery contract](../../backend/NATIVE_PUSH.md#personal-billing-notifications) |

## Feature-specific procedures

- [Native Push foundation](2026101801_native_push_README.md)
- [Vehicle authority](../../CARPLAY_VEHICLE_AUTHORITY.md) and [creation](../../VEHICLE_CREATION.md)
- [Chat recovery](../../backend/CHAT_HISTORY_RECOVERY.md), [safe retry](../../backend/CHAT_SAFE_RETRY.md), [ads](../../backend/CHAT_ADS.md)
- [AI consent](../../backend/AI_CONSENT.md) and [legal acceptance](../../backend/LEGAL_ACCEPTANCE.md)
- [RETURN evidence minimization](../../backend/RETURN_EVIDENCE_MINIMIZATION.md)
- [Development tests](../../docs/DEVELOPMENT.md) and [release coordination](../../docs/RELEASE.md)

Keep the per-environment execution record, backup locations and live query results outside this public repository. Preserve historical SQL filenames and contents, ACL/RLS guards, fingerprints and idempotency evidence. Old `Gemini` names can be migration prerequisites rather than active provider selection. No SQL was changed during documentation maintenance.
