import { SITE_ADS_MODE } from './siteAds'
import './SiteAd.css'

// Future Responsive Display integration point. No Google code, IDs or requests.
export default function SiteAd({ placement }: { placement: 'support-after-faq' | 'guide-end' }) {
  if (SITE_ADS_MODE === 'off') return null
  return <aside className="site-ad" aria-label="פרסומת לדוגמה" data-ad-placement={placement}>
    <p className="site-ad-label">פרסומת · תצוגה לדוגמה</p>
    <div className="site-ad-display">
      <span className="site-ad-art" aria-hidden="true"><span /><span /><span /></span>
      <div className="site-ad-copy"><strong>מקום לרעיונות חדשים</strong><p>כך ייראה אזור הפרסום באתר.</p><span className="site-ad-demo-action">למידע נוסף</span></div>
    </div>
  </aside>
}
