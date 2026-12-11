# Family Car Agent public website

React/TypeScript/Vite website for the product, support, guides, contact and legal documents. It is separate from the native apps; it is not the retired authenticated PWA.

## Development and delivery

Use [DEVELOPMENT](../docs/DEVELOPMENT.md#website) for installation, local preview and tests. CI uses the pinned pnpm version and frozen lockfile. Keep both `pnpm-lock.yaml` and `package-lock.json`: the external hosting command must be verified before retiring either.

Vite copies `public/` to `dist/`. Static files, including `ads.txt`, `app-ads.txt` and the retirement `sw.js`, must be served before the SPA fallback. Hosting settings are not established by a successful local build. See [RELEASE](../docs/RELEASE.md#backend-and-website-deployment).

## Pages and shared components

`src/App.tsx` selects the current routes; `src/` contains the shared header/footer, FAQ, guide components and page content. Product/features, support categories and guides, contact, privacy, terms and not-found views are implemented. Use the route definitions and generated metadata/sitemap as the authoritative page inventory rather than copying it into a second list.

- [Contact](CONTACT.md): configured Turnstile and Backend submission, not the initial local-only prototype. Server validation remains authoritative.
- [Site advertising](SITE_ADS.md): shared responsive placements only in approved support/guide locations; local mock artwork, Production disabled, no real ad loader in this implementation.
- Legal version 2.0 is synchronized with native resources and Backend acceptance constants. The website displays the documents; it does not record app onboarding acceptance. See [legal acceptance](../backend/LEGAL_ACCEPTANCE.md).
- Shared branding lives under `public/assets/`; existing guide media was approved by the owner. Asset provenance and third-party notices must be retained.

## Historical implementation records

[Phase 5B](PHASE5B.md) records routing/SEO/media work; [Phase 5C](PHASE5C.md) records retirement of the former PWA and its ongoing compatibility obligations. Their historical test results are not current deployment evidence. [Guide media review](VEHICLE_GUIDE_MEDIA_REVIEW.md) retains the approval record; it does not authorize new media publication.

Review RTL, light/dark, keyboard navigation, mobile overflow and direct-route refresh when changing pages. No store download link should be invented before availability is confirmed.
