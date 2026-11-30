"""Local approved catalog only; no network, arbitrary URL, or executable content."""
import json,re
from pathlib import Path

def lookup(query,platform=None):
    if not isinstance(query,str) or not query.strip() or len(query)>4000:
        raise ValueError('INVALID_SUPPORT_QUERY')
    if platform not in (None,'ios','android'): raise ValueError('INVALID_PLATFORM')
    catalog=json.loads(Path(__file__).with_name('agent_support_catalog.json').read_text(encoding='utf-8'))
    words=set(re.findall(r'[\w]+',query.lower()))
    matches=[]
    for row in catalog['items']:
        score=len(words & set(re.findall(r'[\w]+',row['title'].lower())))
        if not score or platform and row['platform'] not in ('any',platform): continue
        matches.append((score,row))
    matches.sort(key=lambda pair:(-pair[0],pair[1]['id']))
    results=[]
    for _,row in matches[:3]:
        if row['excluded']:
            results.append({'title':row['title'],'answer':None,'url':catalog['origin']+'/contact','requires_support':True})
        elif row['platform']!='any' and platform is None:
            results.append({'title':row['title'],'clarify_platform':True})
        else:
            results.append({'title':row['title'],'answer':row['answer'],'url':catalog['origin']+row['path']})
    return {'items':results,'fallback_url':catalog['origin']+'/contact',
            'support_url':catalog['origin']+'/support','grounding':'approved_website_snapshot',
            'instruction':'No instructions beyond supplied answer. Links-only entries are not evidence for invented steps.'}
