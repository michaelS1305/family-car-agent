# iOS entry and consent UI

Current implementation references: `Sources/FamilyCarAgent/EntryScreens.swift`, `Auth/EntryModel.swift`, the theme components and packaged EntryAssets. [Authentication](AUTHENTICATION.md) describes the identity contract; [assets](README_ASSETS.md) describes resource ownership.

The entry flow includes sign-in, family onboarding and legal acceptance. App navigation and authenticated state are owned by the existing model, not by asset-loading or animation callbacks. Preserve RTL, Dynamic Type, accessibility labels and light/dark variants when updating these screens.

AI consent is a separate account-level decision from onboarding legal acceptance and advertising privacy. See [AI_CONSENT](../backend/AI_CONSENT.md) for the exact server contract and mobile behavior. Consent presentation must remain stable across chat/history refreshes, and dismissal must never imply agreement. Settings reflects the server-confirmed decision, not an optimistic toggle value.

Use existing checks under `Checks/` plus Apple compilation and appropriate physical acceptance. Historical prototype commands, temporary build paths and earlier redirect hypotheses are not current setup instructions; use [DEVELOPMENT](../docs/DEVELOPMENT.md) and [RELEASE](../docs/RELEASE.md).
