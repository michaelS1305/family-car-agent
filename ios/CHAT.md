# Native iOS chat

`AuthenticatedAppShell` owns the chat/dashboard experience; `Chat/ChatModel.swift` and the authenticated gateway own request state. Identity/generation checks discard stale results after account changes. Chat content and ad resources have separate lifecycles.

## Current contracts

- [History/recovery](../backend/CHAT_HISTORY_RECOVERY.md): weekly keyset pagination, durable pending requests, server-time recovery window and content retention.
- [Safe retry](../backend/CHAT_SAFE_RETRY.md): server-proven eligibility, original request/fingerprint, no duplicate bubble or action. The existing long-press menu adds Retry only when allowed.
- [AI consent](../backend/AI_CONSENT.md): stable explicit presentation and server-confirmed decisions. History/result lookup and non-AI proposal decisions remain available without new inference consent.
- [Quotas](../backend/AI_QUOTA_PRESENTATION.md): server-derived state and a controlled reset scheduler in tests.
- [Ads](CHAT_ADS.md): ephemeral native card, separate UMP/privacy gates and no ad content in history.

After three automatic transport retries, automation stops; manual Retry remains eligible within the original hour. Exhaustion alone must not trigger absent-ID status closure. Lookup-only historical/expired requests retain their separate path. Retry-After, original IDs/start time, concurrency fences and the Backend's processing-attempt cap remain authoritative. Known offline state prevents new submission while preserving the draft; it must not disable recovery of an existing request.

## UI and verification

The header uses an alpha gradient mask on scrolling content, not a Material surface.
This is a clean fade, NOT a variable blur; empty header pixels retain the Chat background.
The viewport extends behind the top safe area while an equal
content inset keeps the first message below the unchanged wordmark at rest.
The floating icon-only mode bar uses interactive native Liquid Glass on iOS 26+, with ultraThinMaterial
on iOS 17–18. One capsule does not require GlassEffectContainer. SF Symbol
`arrow.up.circle` replaces the Android send drawable. The current app supports light/dark themes; validate contrast in both.

Navigation PNGs under `icons/navigation` are lossless crops of the original archive
artwork, excluding the separate Hebrew lettering band. Two transparent pixels border
the exact original RGBA pixels. `check-navigation-assets.py` verifies this without
external dependencies; `--create` writes only these derivatives and rejects unrelated artwork.
At a 34-point frame, artwork widths are about 33.4 points. The control row retains
50-point touch height and reserves 60 points below content when visible. Glass over
a uniform light background is inherently subtle; verify selection contrast on device.


Use [DEVELOPMENT](../docs/DEVELOPMENT.md) for current checks and Xcode builds. Portable checks do not execute SwiftUI. Validate changed keyboard, scrolling, menu, accessibility and consent behavior on an authorized physical build; do not infer it from static resource checks.
