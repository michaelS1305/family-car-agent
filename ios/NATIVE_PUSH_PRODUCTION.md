# Native Push Production integration

Current cross-platform cohort contract. Live delivery/settings are operator-verified, not established by this document.

Development Android/iOS share the Development Firebase cohort; Production Android/iOS share the separate Production cohort. Production does not alternate between an old Android project and a newer iOS project. The historical `NATIVE_PUSH_IOS_PROD_*` configuration names now cover both platforms; see [ENVIRONMENTS](../docs/ENVIRONMENTS.md#native-push).

## Runtime boundaries

The API chooses platform/environment/project from trusted configuration and owned installation state. The client cannot override them. Challenge/nonce confirmation proves receipt through the configured provider before activation; it is not device attestation. Unknown/mismatched installation identities fail closed without credential fallback.

The worker processes a bounded pass for its configured cohort. Leases, generation fencing and current identity checks still govern delivery; provider I/O is outside transactions. Reminder creation enqueues active recipient installations atomically with its event. See the [Backend protocol](../backend/NATIVE_PUSH.md) for timeout/retry semantics and connection reuse.

The iOS cancellation capability can cancel only; it cannot activate an installation or read data. Failed/offline cancellation remains durable for reconciliation. Keep encryption/fingerprint keys stable and distinct; key rotation is not accomplished by replacing an environment value in place.

## App build and acceptance

Development and Production must match their bundle, Firebase plist, APNs environment and signing profile. Release optimization alone does not select Production. Existing wrappers validate identity, capabilities and entitlements. Configuration names and release gates are documented centrally in [RELEASE](../docs/RELEASE.md); no account identifiers or credentials are repeated here.

Verify the already-applied Native Push foundation/reminder/iOS cancellation schema using the [migration index](../supabase/manual_migrations/README.md). Do not rerun applied migrations. Physical tests cover challenge activation, foreground/background delivery, permission denial, token rotation, logout/account switch, offline cancellation and relaunch. Simulator or mocked FCM tests cannot prove APNs delivery.

The offline Backend runner and `Checks/run-native-push-checks.sh` exercise protocol/state handling without live delivery. A separate approved signed-device test is needed for changed provider/signing settings. Commercial ads and AI processing are unrelated activation decisions.
