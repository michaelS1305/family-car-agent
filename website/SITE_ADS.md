# Website display ad preview

This phase contains local mock artwork only, not an AdSense integration. There
are no publisher/slot IDs, third-party requests, scripts, refresh timers or ads
persisted in storage. Existing ads.txt is unchanged.

The central gate is `src/siteAds.ts`. Default: off. To preview locally in PowerShell:

```powershell
$env:VITE_SITE_ADS_MODE = 'mock'
pnpm dev
```

Use `off` or remove the variable to disable. Restart Vite after changing it.
Vite production builds always disable the component, even with `mock` configured.
Enabling real AdSense requires a separately approved implementation and consent
review; this switch cannot enable real advertising.

Placements: after the whole FAQ on /support, and after all content/notes in each
guide, before the separated return link. Account deletion and category listings
are excluded. Disabled slots return null and reserve no space.

Display region: maximum width 728 CSS px; minimum height 180px desktop, 220px
at <=680px. Label adds 28px. Outer vertical separation is 40px desktop / 32px
mobile. Content can grow with text enlargement. No fixed overlay or animation.
The existing website has a light palette only; the preview uses its ink/paper/blue
variables rather than introducing an independent dark theme. The illustrative CTA
is intentionally non-interactive, with no fake link or keyboard focus stop.

These are mock design dimensions, not a guarantee of future AdSense creative size.
Real responsive units must be tested separately for sizing and layout shift.

Validation: `pnpm test` includes production absence and development route coverage.
