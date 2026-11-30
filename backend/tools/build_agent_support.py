"""Generate a reviewable support catalog from website sources; never edits website.

No arbitrary fetching or JS execution. Unknown source syntax fails rather than
silently accepting incomplete content. Guide entries are links/titles, not copied
instructions. FAQ text is derived JSON. Exclusions remain until owner review.
"""
import hashlib,json,re
from pathlib import Path
ROOT=Path(__file__).resolve().parents[2]
DEST=ROOT/'backend/agent_support_catalog.json'
EXCLUDED_PATHS={'/support/settings/iphone','/support/bookings/chat'}

def normalize_source(raw):
    # Normalize transport line endings only. Preserve all other content bytes,
    # including BOM, spaces and trailing newlines, for meaningful drift detection.
    return raw.replace(b'\r\n', b'\n').replace(b'\r', b'\n')


def build():
    sources={};items=[]
    def read(name):
        raw=normalize_source((ROOT/'website/src'/name).read_bytes())
        sources[name]=hashlib.sha256(raw).hexdigest()
        return raw.decode('utf-8-sig')
    text=read('faqData.ts')
    match=re.fullmatch(r'\s*export const faqEntries = (\[.*\]) as const\s*',text,re.S)
    if not match: raise ValueError('FAQ_SOURCE_FORMAT_CHANGED')
    for index,row in enumerate(json.loads(match[1])):
        if set(row)!={'question','answer'}: raise ValueError('FAQ_SOURCE_FORMAT_CHANGED')
        excluded=('מזמינים רכב' in row['question'])
        items.append({'id':f'faq-{index}','title':row['question'],'answer':None if excluded else row['answer'],
                      'path':'/contact' if excluded else '/support#support-faq-title',
                      'platform':'any','excluded':excluded})
    for name in ('BookingGuides.tsx','SettingsGuides.tsx','VehicleGuides.tsx'):
        text=read(name)
        category=re.search(r"const categoryPath = '([^']+)'",text)
        if not category: raise ValueError('GUIDE_SOURCE_FORMAT_CHANGED')
        routes=re.findall(r"path:\s*`\$\{categoryPath\}(/[^`]+)`[^\n]*?title:\s*'([^']+)'",text)
        if not routes: raise ValueError('GUIDE_SOURCE_FORMAT_CHANGED')
        for suffix,title in routes:
            path=category[1]+suffix
            excluded=path in EXCLUDED_PATHS
            platform='ios' if ('iphone' in path or 'iPhone' in title) else 'android' if ('android' in path or 'Android' in title) else 'any'
            items.append({'id':path,'title':title,'answer':None,'path':'/contact' if excluded else path,
                          'platform':platform,'excluded':excluded})
    return {'version':1,'origin':'https://familycaragent.com','sources':sources,'items':items}

if __name__=='__main__':
    import sys
    result=json.dumps(build(),ensure_ascii=False,indent=2)+'\n'
    if '--check' in sys.argv:
        if DEST.read_text(encoding='utf-8')!=result: raise SystemExit('Support catalog must be regenerated/reviewed')
    else: DEST.write_text(result,encoding='utf-8')
