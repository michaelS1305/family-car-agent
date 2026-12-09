import test from 'node:test'
import assert from 'node:assert/strict'
import React from 'react'
import { renderToStaticMarkup } from 'react-dom/server'
import { createServer } from 'vite'
import App, { pages } from '../node_modules/.cache/website-tests/App.js'

test('production renders no ad or reserved wrapper on any route', () => {
  for (const pathname of [...Object.keys(pages), '/missing']) {
    assert.doesNotMatch(renderToStaticMarkup(React.createElement(App, { pathname })), /data-ad-placement/)
  }
})

test('local mock appears once only on support and approved guides, after their content', async () => {
  const previous = process.env.VITE_SITE_ADS_MODE
  process.env.VITE_SITE_ADS_MODE = 'mock'
  const server = await createServer({ server: { middlewareMode: true }, appType: 'custom' })
  try {
    const { default: DevApp } = await server.ssrLoadModule('/src/App.tsx')
    const { siteAdsMode } = await server.ssrLoadModule('/src/siteAds.ts')
    assert.equal(siteAdsMode(false, 'mock'), 'off')
    assert.equal(siteAdsMode(true, undefined), 'off')
    assert.equal(siteAdsMode(true, 'commercial'), 'off')
    assert.equal(siteAdsMode(true, 'off'), 'off')
    assert.equal(siteAdsMode(true, 'mock'), 'mock')
    for (const pathname of [...Object.keys(pages), '/missing']) {
      const html = renderToStaticMarkup(React.createElement(DevApp, { pathname }))
      const eligible = pathname === '/support' || (pathname.split('/').length === 4 && pathname !== '/support/settings/delete-account')
      assert.equal((html.match(/data-ad-placement=/g) || []).length, eligible ? 1 : 0, pathname)
      assert.doesNotMatch(html, /adsbygoogle|googlesyndication|<iframe|<script/)
      if (pathname === '/support') {
        assert.ok(html.indexOf('data-ad-placement') > html.indexOf('faq-more'))
        assert.ok(html.indexOf('data-ad-placement') < html.indexOf('support-contact'))
      } else if (eligible) {
        assert.ok(html.indexOf('data-ad-placement') > html.indexOf('guide-steps'))
        assert.ok(html.indexOf('data-ad-placement') < html.indexOf('class="guide-back"'))
      }
    }
  } finally {
    await server.close()
    if (previous === undefined) delete process.env.VITE_SITE_ADS_MODE
    else process.env.VITE_SITE_ADS_MODE = previous
  }
})
