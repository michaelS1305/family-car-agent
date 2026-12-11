# Android Production readiness checklist

Repository requirements, not a live readiness assertion. Use [RELEASE](../docs/RELEASE.md) for CI/signing and [ENVIRONMENTS](../docs/ENVIRONMENTS.md) for configuration names.

## Identity and inputs

Production uses `com.familycaragent.app`; Development remains `il.fca.companion.dev`, with Kotlin namespace `il.fca.companion`. Match the selected flavor's public runtime/Firebase configuration and OAuth callback to its source validators. Never package a service account or service-role key.

The original switch from the companion package to the Production package was a new installation. Future updates to that Production package must preserve its signing identity and monotonically valid version code. Do not copy private data, queues or FCM registrations between packages/environments.

## Push and authentication

Production Android and iOS now use the same Production Firebase cohort. The historical `NATIVE_PUSH_IOS_PROD_*` names gate both; Development retains its own cohort. API and worker validators reject mismatches. Old registrations from another project are not automatically adopted or rewritten. Verify native registration/challenge/refresh and OAuth on an authorized test device.

## Build and acceptance

Regular CI validates both flavors. Production release signing is independently gated by trusted event/ref, release scope, repository opt-in and protected inputs; it is not manual-dispatch-only. Inspect the actual run and signed APK/AAB reports. No store publishing is implied.

Verify installation/update, OAuth, permissions, native vehicle events, offline recovery, notifications, AI consent, chat retry, test ads and legal pages on physical devices when their inputs change. Prior acceptance is not proof that a new signing/Firebase configuration works. Do not click commercial ads or use live AI without authorization.

## Branding

The old launcher inset retained only 42% of the adaptive canvas, compounded by artwork padding.
The approved PNG is copied byte-for-byte, without changing the logo. The launcher uses an 8%
inset on each side (84% canvas); tests measure the opaque navy artwork within the 66dp safe
circle on the 108dp adaptive canvas. The cream tile may be masked; the family/car must not be.
Splash artwork is unchanged. Both flavors share the launcher. There was no monochrome layer;
none has been invented. Verify circle, squircle and themed launchers on a physical device.
Only the Settings back image is mirrored; its right alignment, target and action are unchanged.
