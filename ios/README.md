# Family Car Agent for iOS

The canonical iOS app is the Swift package in this directory. It includes account/family onboarding, the dashboard, vehicles and reservations, maintenance, chat with explicit AI consent and recovery, native vehicle detection/return recovery, notifications and test-gated native advertising.

## Development

See [local development](../docs/DEVELOPMENT.md) for toolchains and commands, [CI](CI.md) for Apple-runtime coverage, and [release](../docs/RELEASE.md) for signed builds. Dependencies and resources are declared in `Package.swift`; use its pinned versions. The minimum deployment target is iOS 17. Do not treat a portable Swift check as an iPhone build.

Development and Production are separate configurations. See [environment catalog](../docs/ENVIRONMENTS.md) and [authentication](AUTHENTICATION.md). Never copy credentials, queue databases or device registrations between environments.

## Component references

- [Chat and recovery](CHAT.md), [AI consent](../backend/AI_CONSENT.md), [native advertising](CHAT_ADS.md).
- [Native device setup](NATIVE_DEVICE_SETUP.md), [durable event queue](OFFLINE_EVENT_QUEUE.md), [return location](NATIVE_RETURN_LOCATION.md).
- [Assets](README_ASSETS.md), [entry UI](ENTRY_UI.md), [dashboard](DASHBOARD.md).
- [Apple readiness](PRODUCTION_APPLE_READINESS.md), [native Push](NATIVE_PUSH_PRODUCTION.md), [TestFlight](TESTFLIGHT.md).

These references describe repository behavior. Runtime enablement, provisioning, store settings and physical acceptance are separate operator checks.
