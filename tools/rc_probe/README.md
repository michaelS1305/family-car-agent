# Development-only StoreKit probe

Standalone Debug iPhone target. No linkage from the FCA app, backend or release workflows.
Run portable checks from this directory with `python -B -m unittest -v test_receiver` and
`swiftc Catalog.swift checks/main.swift -o /tmp/rc-check && /tmp/rc-check`.
On a Mac resolve the pinned RevenueCat product and validate with
`xcodebuild -project SandboxProbe.xcodeproj -target SandboxProbe -configuration Debug -sdk iphoneos CODE_SIGNING_ALLOWED=NO build`.
This check does not sign or authorize device tests.

## Isolated Codemagic build

After separate publication and build approval, select `ios-revenuecat-probe` manually on
`develop`. Verify at least 20 unused M2 minutes immediately before starting. No triggers,
publishing or store credentials are configured for this job. Codemagic reports both
UI and API starts as `api`. The guard also requires an identified initiator and rejects
tags and pull requests. Restrict build access and review the selected commit first.

The job reuses the existing Development signing group and profile checks. It needs
the Development P12, password and matching profile. The public SDK key is entered
only on device. No Firebase file is generated. Only the probe target consumes
the manual signing settings. Keep the resulting IPA private, as its embedded profile
contains device information. Compare the IPA digest and source commit with the
verification report before installation. The VM must be disposable even on cancellation.

Run `python -B -m unittest test_build_probe test_receiver` here for offline safety checks.
These cannot establish Apple signing or device compatibility.

## Device gate

After approval only, use an isolated test iPhone and a matching Apple Development identity, explicit Development App ID with In-App Purchase, and a development profile covering that device. Select no StoreKit configuration file. Installing replaces any existing app with the same bundle ID. Avoid a device with pending work. Do not change the shipping project's signing settings.

Use only the Development Apple public SDK key from the correct RevenueCat app. Its prefix cannot prove project ownership. Never enter a private API key. Supply a random UUID for the experiment, reused privately across test devices for the same synthetic cohort. A/B/C switch RevenueCat identities, independently of the Apple sandbox tester. Relaunch and reconnect with the same UUID. No logout to anonymous IDs.

Start with Fetch products and CustomerInfo. Confirm all three IDs and localized prices. Stop on unexpected products, environment or ownership. Only after explicit purchase approval use a Sandbox Apple Account. Purchase requires a verified sandbox AppTransaction. If unavailable, diagnose on device without bypassing the guard. Restore can affect attribution. Record only case label, synthetic account letter, expected and observed flags, error code and times. Never export raw receipts or SDK logs.

## Isolated webhook receiver

Use existing Uvicorn in an isolated environment. Supply through a private environment injector:

- PROBE_RC_APP_ID matches the RevenueCat **app** ID, distinct from project and bundle IDs.
- PROBE_AUTHORIZATION matches the entire configured header, including any prefix.
- PROBE_HMAC is the signing secret exactly as issued.
- PROBE_EVIDENCE_KEY is an independent stable random key for pseudonymous correlation.
- PROBE_PRIVATE_DIR is an existing owner-only encrypted directory outside the repository.

Each secret must be distinct with at least 32 ASCII characters. Keep the evidence key stable across restarts.
After separate approval, run locally from this directory with
`uvicorn receiver:create --factory --interface asgi3 --lifespan off --host 127.0.0.1 --no-access-log`.
No public route is provisioned. Before external delivery require approved HTTPS ingress, timeouts, rate and body limits, clock sync and no request/header logging. Route only POST /sandbox. Select only the Development Apple app and Sandbox in RevenueCat. Enable both Authorization and HMAC. Test invalid requests before any purchase.

The probe verifies the [RevenueCat signature](https://www.revenuecat.com/docs/integrations/webhooks) over the unmodified bytes with ±300 seconds of clock tolerance. Signed retries with the same event ID return success after durable deduplication. Missing environment or app scope is rejected even for TEST or TRANSFER. Check actual provider fields before relying on those cases. Never relax isolation to accept a dashboard test. Acknowledgement is observation only. No entitlement decisions, reconciliation or FCA database access.

Review only allowlisted observations in private storage. HMAC tags are pseudonymous, not anonymous. Match a synthetic user locally with the same HMAC-SHA256 evidence key over the UTF-8 Catalog.user value. Never share the key or unfiltered payloads. Retain only necessary findings and clear private probe storage after owner review.
