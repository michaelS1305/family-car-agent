import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync, readdirSync } from 'node:fs'
import { createHash } from 'node:crypto'
import React from 'react'
import { renderToStaticMarkup } from 'react-dom/server'
import App, { pages, pageMetadata } from '../node_modules/.cache/website-tests/App.js'
const render = pathname => renderToStaticMarkup(React.createElement(App, { pathname }))
const decode = text => text.replace(/<[^>]*>/g, '').replace(/&#x27;/g, "'").replace(/&quot;/g, '"').replace(/&amp;/g, '&').replace(/&lt;/g, '<').replace(/&gt;/g, '>')

for (const [name, count, sections, digest] of [
  ['terms', 99, 22, '0deb4171feb07da060fb84db8c5e32c7af0e76e04c297162d209cc9a82af452c'],
  ['privacy', 97, 20, '4ca31ea3fabfe08496f1bccf728c27dc52a385ba79b390ccf29f4700d663f68e'],
]) test(`${name}: all final v2.0 paragraphs render exactly in source order`, () => {
  const data = JSON.parse(readFileSync(`src/legal/${name}.json`, 'utf8'))
  assert.equal(data.version, '2.0')
  assert.equal(data.effectiveDate, '2026-12-09')
  assert.equal(data.updatedDate, '2026-12-09')
  assert.equal(data.source, `${name}.txt`)
  const source = readFileSync(`src/legal/${data.source}`)
  assert.equal(createHash('sha256').update(source).digest('hex'), data.sourceSha256)
  assert.deepEqual(source.toString('utf8').trim().split(/\n\s*\n/), data.blocks.map(b => b.text))
  assert.equal(data.textSha256, digest)
  assert.doesNotMatch(source.toString('utf8'), /טיוטה|TODO|original_evidence|legal-drafts|ממתין לאישור|ייקבע בעת|Commit|מיגרצי/)
  assert.equal(data.blocks.length, count)
  assert.equal(createHash('sha256').update(data.blocks.map(b => b.text).join('\n')).digest('hex'), digest)
  const html = render('/' + name)
  const article = html.match(/<div class="legal-document">([\s\S]*?)<\/div>/)[1]
  const paragraphs = [...article.matchAll(/<(?:h1|h2|p)\b[^>]*>([\s\S]*?)<\/(?:h1|h2|p)>/g)].map(m => decode(m[1]))
  assert.deepEqual(paragraphs, data.blocks.map(b => b.text))
  assert.equal((article.match(/<h1 /g) || []).length, 1)
  assert.equal((article.match(/<h2>/g) || []).length, sections)
  assert.deepEqual(data.blocks.filter(b => b.kind === 'heading').map(b => Number(b.text.split('.')[0])), Array.from({length: sections}, (_, i) => i + 1))
  assert.match(html, /dir="rtl" aria-labelledby="legal-title"/)
  assert.doesNotMatch(html, /המסמך טרם פורסם|id="not-found-title"/)
  assert.equal(render('/' + name + '/'), html)
  assert.equal(pageMetadata('/' + name).robots, 'index,follow')
  const built = readFileSync(`dist/${name}/index.html`, 'utf8')
  assert.ok(built.includes(pageMetadata('/' + name).title))
  assert.ok(built.includes(`content="https://familycaragent.com/${name}"`))
  assert.ok(readFileSync('dist/sitemap.xml', 'utf8').includes(`<loc>https://familycaragent.com/${name}</loc>`))
})

test('v2.0 disclosures, supplier links and publication assets are complete', () => {
  const privacy = render('/privacy')
  const terms = render('/terms')
  assert.match(privacy, /href="https:\/\/developers.openai.com\/api\/docs\/guides\/your-data"/)
  assert.match(privacy, /href="https:\/\/policies.google.com\/technologies\/partner-sites"/)
  for (const text of [privacy, terms]) {
    assert.match(text, /9 בדצמבר 2026/)
    assert.match(text, /אינו מסיר אוטומטית|אינו מסיר אותו אוטומטית/)
    assert.match(text, /הפרסום המסחרי[\s\S]*כבוי/)
    assert.match(text, /אישור מחדש/)
    assert.doesNotMatch(text, /טיוטה|original_evidence|TODO|גרסה: 1\.2/)
  }
  assert.match(privacy, /store=false/)
  assert.match(privacy, /Zero Data Retention/)
  assert.match(privacy, /שבעת הימים האחרונים/)
  assert.match(privacy, /30 ימים ללא עדכון/)
  for (const path of readdirSync('dist', {recursive: true})) {
    assert.doesNotMatch(path, /legal-drafts|DRAFT|REVIEW|\.docx$/i)
    if (/\.(js|html)$/.test(path)) {
      assert.doesNotMatch(readFileSync(`dist/${path}`, 'utf8'), /legal-drafts\/|PRIVACY_2\.0_DRAFT|TERMS_2\.0_DRAFT|FCA_LEGAL_2\.0_REVIEW/)
    }
  }
})

test('onboarding legal versions match publication across all supported clients', () => {
  const backend = readFileSync('../backend/legal_acceptance.py', 'utf8')
  for (const field of ['terms_version', 'privacy_version']) {
    assert.ok(backend.includes(`${field}: Literal["2.0"]`))
    for (const path of ['../android/app/src/main/java/il/fca/companion/ui/OnboardingModel.kt', '../ios/Sources/FamilyCarAgent/Auth/EntryModel.swift']) {
      const source = readFileSync(path, 'utf8')
      const pattern = new RegExp(`"${field}"[^\\n]*?"2\\.0"`, 'g')
      assert.equal([...source.matchAll(pattern)].length, 2, `${path}: create and join`)
    }
  }
  assert.match(readFileSync('../backend/ai_consent.py', 'utf8'), /VERSION = 'openai-1'/)
})

test('every page has active legal footer links; contact has a notice without new consent', () => {
  for (const path of [...Object.keys(pages), '/missing']) {
    const footer = render(path).match(/<footer[\s\S]*?<\/footer>/)[0]
    assert.match(footer, /href="\/terms">תנאי שימוש<\/a>/)
    assert.match(footer, /href="\/privacy">מדיניות פרטיות<\/a>/)
    assert.doesNotMatch(footer, /disabled|המסמך טרם פורסם/)
  }
  const contact = render('/contact')
  assert.match(contact, /הפרטים והקבצים המצורפים שתשלחו יעובדו לצורך טיפול בפנייתכם/)
  assert.match(contact, /class="contact-privacy"[\s\S]*?href="\/privacy"/)
  assert.doesNotMatch(contact, /type="checkbox"/)
  const guide = render('/support/settings/delete-account')
  assert.match(guide, /הגשת בקשה אינה אישור להשלמת המחיקה/)
  assert.match(guide, /href="\/contact">יצירת קשר/)
  assert.match(guide, /ויש בני משפחה נוספים/)
})
