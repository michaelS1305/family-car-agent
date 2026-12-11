# iOS validation and signed builds

Current workflow implementation; reviewed 2026-12-11. This is not a record of a new CI run.

The regular workflow is `../.github/workflows/ios.yml`. Its component-scope job decides validation and release separately; `iOS required` evaluates the expected jobs, including permitted unaffected skips. Branch rules themselves are external settings.

## Validation levels

- macOS 15 / Xcode 26.3: resolve pinned Swift packages, run host checks and compile for generic iOS Simulator without signing. Host checks scope SDKROOT to macOS; device compilation must use the iOS SDK.
- Portable executables exercise synthetic authentication, chat, quota, recovery, consent and advertising contracts. Apple-only crypto/keychain checks require macOS. Static asset/legal checks do not measure UIKit layout.
- The package includes Firebase, Google Mobile Ads and UMP dependencies and a `ChatNativeAdCardTests` target. Dependency resolution and simulator compilation alone do not execute that target.
- The separate Intel workflow executes all eight native-ad UIKit tests on an iPhone Simulator. `Checks/run-native-ad-ui-checks.sh` rejects missing/skipped tests and preserves xcresult plus a summary. The IPA job depends on this test job; failures must not be bypassed.
- Codemagic is an independent manual Development route with its own preflight and the same UIKit runner. It does not change GitHub's required checks.

## Signed artifacts

Regular signed jobs use macOS 26 / Xcode 26.6; the separate Development experiment uses macOS 26 Intel / Xcode 26.6. Both produce an ARM64 device app, regardless of host architecture. Existing signing scripts check certificate/profile, entitlements and configuration before exporting an IPA. A signed Development IPA can only be installed on devices allowed by its profile.

See [RELEASE](../docs/RELEASE.md) for event gates, artifact verification, manual TestFlight upload and deployment boundaries, and [ENVIRONMENTS](../docs/ENVIRONMENTS.md) for input names. Do not copy old run IDs, profiles or resource identifiers from historical reports.

## Local verification

Follow [DEVELOPMENT](../docs/DEVELOPMENT.md). Run host scripts with the selected Swift compiler and scoped macOS SDK. UIKit tests require a real Apple simulator runtime. Windows/WSL checks cannot establish Xcode compilation, simulator execution, signing or physical-device behavior. Inspect executed/skipped counts and xcresult rather than inferring success from compilation.
