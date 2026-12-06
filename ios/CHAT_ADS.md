# iOS chat Native Ads — local implementation

No commercial activation, backend change, migration, subscription, or deployment is part of this change.
`ChatAdsConfiguration.ADS_COMMERCIAL_ENABLED` is **false**. This is independent of the server policy.
The backend contract remains `backend/CHAT_ADS.md`.

## Runtime boundaries

- `ChatModel` emits an ephemeral start only for a newly persisted user message and a ready event for its
  completed answer. Decision requests do not emit these events. Restored history does not emit starts.
- `ChatAdsController` accepts display events only for starts/answers from its current screen session.
  The view anchors the single card after the answer's proposal views. No placeholder takes space when
  no ad is available. Ads never enter `messages`, durable recovery, storage, or the AI context.
- Policy is read at screen entry and before each claim. There is no periodic refresh. An observed off,
  unavailable policy, changed version, consent change, identity change, screen exit or background removes
  the current card. An unobserved server kill switch remains bounded by the issued permit (maximum 300s).
- A displayed answer arriving while policy/claim/load work is active stays in the current session's
  memory until the work completes. Its deadline is checked again before claiming. The consumed set
  prevents repeated claims during render/recovery. All pending events are discarded at session exit;
  there is no persisted backlog, retry, or historical replay.
- Claims use the existing authenticated transport through a dedicated single-attempt EntryModel method.
  An uncertain claim, including HTTP 401, is not retried. Normal chat authentication/recovery is unchanged.
- The screen-entry timestamp is aligned to the policy server clock using elapsed time. Granted duration
  subtracts the full claim roundtrip and uses a monotonic deadline. Clock changes cannot extend a permit.
- `GoogleChatAdSource` is a process-wide single loader. Cancellation invalidates late callbacks rather
  than starting a concurrent SDK load. One visible resource plus one replacement load is allowed.
  No-fill keeps the old resource until its original expiry; successful replacement releases it.

## SDK and build configuration

Pinned SPM packages, in both `Package.swift` and `Checks/app-intents-poc.py`:

| SDK | Exact version | Product |
| --- | --- | --- |
| Google Mobile Ads | 13.13.0 | GoogleMobileAds |
| UMP | 3.1.0 | GoogleUserMessagingPlatform |

GMA 13.13.0 is the verified stable release and includes the coarse-location switch introduced in 13.12.0.
Its official package accepts UMP versions below 4.0.0; UMP 3.1.0 is pinned explicitly. iOS remains 17.
The existing Xcode selections (26.3 checks, 26.6 app builds) exceed GMA's documented 26.2 minimum.
The intent probe stays isolated and links neither advertising package.

| Identifier | Development | Production bundle |
| --- | --- | --- |
| App ID in plist | ca-app-pub-3940256099942544~1458002511 | ca-app-pub-4255505944686587~9440329489 |
| Unit when server mode is test | ca-app-pub-3940256099942544/3986624511 | ca-app-pub-3940256099942544/3986624511 |
| Commercial unit (blocked) | never selected | ca-app-pub-4255505944686587/8998697549 |

The App ID identifies the bundle/UMP configuration; test ad requests always select Google's test unit,
including a Production/TestFlight build in server test mode. TestFlight itself is not a test-ad signal.
Commercial mode is rejected locally in both builds while the compile-time guard is false.

`GADDelayAppMeasurementInit` is enabled. Google's `cstr6suwn9.skadnetwork` entry is included; additional
buyer attribution IDs can be evaluated before commercial activation, without adding mediation.
The SDK binary archives were downloaded only for local inspection and matched their official SHA-256
SPM checksums. Both contain vendor privacy manifests. Cryptographic code-signature validation, linking,
embedding and the final combined privacy report still require Xcode/archive validation.
The app's new `PrivacyInfo.xcprivacy` declares system-boot-time reasons 35F9.1 and 8FFB.1 for permit
intervals/timers and the server-aligned in-app entry timestamp. Raw uptime is not transmitted.
This narrow declaration does not replace a complete App Store privacy disclosure review.

## Consent and privacy

`AdConsent` requests UMP consent information once per process launch and presents any required form.
The rest of FCA does not await this task. Privacy options appear in Settings only when UMP requires them;
form failure has a local retry message. A consent transition invalidates existing ad sessions/resources.
Both UMP `canRequestAds` and the server policy must permit loading.

Before SDK initialization, configuration explicitly disables coarse-location collection and publisher
first-party ID, applies Publisher Privacy Treatment `.disabled`, and caps content rating at T.
Video uses `VideoOptions.shouldStartMuted = true`. There is no ATT request/usage-description,
IDFA access by FCA, custom targeting, mediation, extra analytics, or transfer of FCA messages,
internal identities, family/vehicle data or coordinates to the SDK.
UMP's regional consent signals are left intact for RDP; no hardcoded global RDP override is applied.
FCA's existing business location permissions and handlers are unchanged.

Unknown age remains unknown. No child/adult age flag is asserted. Content rating and nonpersonalization
are not proof of compliance with all minors requirements. Commercial eligibility/legal review remains
required before a future activation; it does not block this test-only implementation.

Disabling OS location collection does not suppress IP-based geographic inference. Google documents
possible SDK collection of diagnostics/performance, advertising interactions and device/app identifiers.
No ATT request does not mean the SDK collects no data. Review the aggregate privacy report, legal text
and App Store Connect disclosures before distribution/activation; none were changed in this task.
UMP messages and regional opt-out/RDP behavior require device verification against the owner's settings.

## Card and accessibility

Official `NativeAdView` and `MediaView` own asset registration, AdChoices, clicks and impressions.
Only asset views are registered; no full-card tap gesture is added. The attribution header reserves the
official top-right AdChoices corner. Media has a minimum 120-point dimension. The card uses existing
FCA theme colors, natural text alignment, RTL semantics, Dynamic Type and semantic VoiceOver grouping.
It switches from horizontal to vertical below 360 points or in accessibility content-size categories.
No existing fade, keyboard/composer, message styling or dashboard layout is changed.

## Local checks and remaining acceptance

`Checks/run-chat-ads-checks.sh` compiles the pure Swift controller/contracts in development, production
and DEBUG configurations, with injected clocks/gateways/resources and no real SDK/network calls.
Tests cover malformed contracts, consent gates, IDs, duplicate events, policy/load races, replacement,
no-fill, expiry, late callbacks, identity/session changes, version changes and kill switch. Non-debug
binaries are checked for absence of the diagnostic marker. Debug logs use a closed event vocabulary.
`ChatChecks.swift` covers event emission, history exclusion, recovery and decision exclusion;
`ChatSessionChecks.swift` verifies a claim is not automatically retried after 401.
The existing wrapper tests cover both environment plists and exact SDK product dependencies.
`check-chat-ads-resources.py` checks privacy/lifecycle/placement wiring; it does not claim rendered UI testing.

The prior `one shot refresh confirms reset` assertion passed unchanged on the local baseline and
regression. It uses a real 50ms reset timer and a 120ms wait plus Task.yield scheduling. Timing sensitivity
is a plausible explanation, not a proven diagnosis of the old remote failure. No assertion was relaxed.

Before publishing: run full Xcode simulator compilation, signed Dev/Prod builds, SDK signature/privacy
aggregation checks, then physical test-ad acceptance (consent, regional opt-out, reentry, background,
identity switch, two live answer races, no-fill, replacement, expiry, RTL, Light/Dark, Dynamic Type,
VoiceOver, muted video and click/AdChoices behavior). No commercial ad request is needed for these tests.
SDK archive download sizes are not installed-app size: local inspected archives were 11,755,183 bytes
(GMA) and 188,674 bytes (UMP). IPA size, memory, launch and scroll performance remain unmeasured.

## Verification result (local, 2026-12-06)

- Full existing local CI scripts completed with exit 0, including native push, vehicle queue,
  return location, native return, sync and device setup. Windows CRLF was normalized only in the
  shell's in-memory script input for WSL execution; existing scripts were not rewritten for this.
- Final targeted checks: 113 chat assertions; 64 ads assertions in each of three build configurations.
  Authentication: 318 assertions. Dashboard: 413; family: 52; vehicles: 107; vehicle details: 63;
  history: 65; account deletion: 33. Existing validator equivalence exercised 1,568 cases.
- Wrapper Dev/Prod tests and static ad integration checks passed. Swift syntax-only parsing passed
  for the UIKit/SwiftUI integration files; this is explicitly not SDK type-checking or Xcode compilation.
- CryptoKit/Keychain/Apple signing runtime checks are unavailable on Windows/Linux. Existing scripts
  report these limitations. No remote CI, device ad request or live endpoint was invoked.
- Android reference/local-change files matched their pre-work SHA-256 hashes. No Git staging,
  commit, push, migration or live configuration change was performed.

## Changed files (iOS only)

New files:

- `Sources/FamilyCarAgent/Ads/ChatAdsCore.swift`
- `Sources/FamilyCarAgent/Ads/AdConsent.swift`
- `Sources/FamilyCarAgent/Ads/ChatNativeAdCard.swift`
- `Sources/FamilyCarAgent/PrivacyInfo.xcprivacy`
- `Checks/ChatAdsChecks.swift`
- `Checks/run-chat-ads-checks.sh`
- `Checks/check-chat-ads-resources.py`
- `CHAT_ADS.md`

Updated files:

- `Package.swift`
- `Config/Info.Dev.plist`
- `Sources/FamilyCarAgent/Auth/AuthAPI.swift`
- `Sources/FamilyCarAgent/Auth/EntryModel.swift`
- `Sources/FamilyCarAgent/AuthenticatedAppShell.swift`
- `Sources/FamilyCarAgent/Chat/ChatModel.swift`
- `Sources/FamilyCarAgent/Chat/ChatScreen.swift`
- `Sources/FamilyCarAgent/FamilyCarAgentApp.swift`
- `Sources/FamilyCarAgent/Settings/SettingsScreen.swift`
- `Checks/ChatChecks.swift`
- `Checks/ChatSessionChecks.swift`
- `Checks/app-intents-poc.py`
- `Checks/run-ci-checks.sh`
- `Checks/test-app-intents-poc.py`
- `Checks/test-production-push.py`

## Official references checked on 2026-12-06

- https://developers.google.com/admob/ios/rel-notes
- https://github.com/googleads/swift-package-manager-google-mobile-ads/blob/13.13.0/Package.swift
- https://github.com/googleads/swift-package-manager-google-user-messaging-platform/blob/3.1.0/Package.swift
- https://developers.google.com/admob/ios/targeting
- https://developers.google.com/admob/ios/privacy
- https://developers.google.com/admob/ios/privacy/strategies
- https://developers.google.com/admob/ios/privacy/data-disclosure
- https://developers.google.com/admob/ios/privacy/us-states
- https://developers.google.com/admob/ios/privacy/us-iab-support
- https://developers.google.com/admob/ios/native
- https://developers.google.com/admob/ios/native/advanced
- https://developers.google.com/admob/ios/native/options
- https://support.google.com/admanager/answer/7031536
- https://developer.apple.com/documentation/bundleresources/app-privacy-configuration/nsprivacyaccessedapitypes/nsprivacyaccessedapitype
