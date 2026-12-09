// Design preview only. Production builds always fail closed, even if configured.
export function siteAdsMode(development: boolean, configured: unknown): 'off' | 'mock' {
  return development && configured === 'mock' ? 'mock' : 'off'
}

export const SITE_ADS_MODE = siteAdsMode(import.meta.env.DEV, import.meta.env.VITE_SITE_ADS_MODE)
