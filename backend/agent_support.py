"""Local approved catalog only; no network, arbitrary URL, or executable content."""
import json,re
from pathlib import Path

def lookup(query,platform=None,previous_topic=None):
    if not isinstance(query,str) or not query.strip() or len(query)>4000:
        raise ValueError('INVALID_SUPPORT_QUERY')
    if platform not in (None,'ios','android'): raise ValueError('INVALID_PLATFORM')
    catalog=json.loads(Path(__file__).with_name('agent_support_catalog.json').read_text(encoding='utf-8'))
    prior=previous_topic if isinstance(previous_topic,dict) else {'topic':previous_topic}
    explicit='android' if re.search(r'android|אנדרואיד',query,re.I) else 'ios' if re.search(r'iphone|ios|אייפון',query,re.I) else None
    platform=explicit or prior.get('platform') or platform
    automatic=bool(re.search(r'carplay|bluetooth|קארפליי|בלוטות|זיהוי אוטומטי|automatic (?:identification|detection|connection)',query,re.I))
    followup=prior.get('topic')=='automatic_connection' and bool(re.search(r'אין לי|בלי|without|what if|ואיך|ומה|how|android|אנדרואיד|iphone|אייפון',query,re.I))
    if automatic or followup:
        # No inferred guide from overlapping generic words. The temporarily
        # excluded instructions remain excluded; this approved capability is not
        # a claim about a specific car's Bluetooth compatibility.
        carplay=bool(re.search(r'carplay|קארפליי',query,re.I))
        bluetooth=bool(re.search(r'bluetooth|בלוטות',query,re.I))
        without=bool(re.search(r'אין לי|בלי|ללא|without|don.t have|no carplay',query,re.I))
        kind='without_carplay' if without and (carplay or prior.get('kind')=='carplay') else 'carplay' if carplay else 'bluetooth' if bluetooth else 'general'
        he=bool(re.search(r'[\u0590-\u05ff]',query))
        if platform=='android':
            answer='ב־Android זיהוי הרכב משתמש בחיבור Bluetooth; CarPlay מיועד ל־iPhone.' if he else 'Android vehicle detection uses Bluetooth; CarPlay is for iPhone.'
        elif kind=='without_carplay':
            answer='בלי CarPlay, אפשר להגדיר באייפון אוטומציות Bluetooth נפרדות ל־TAKE ול־RETURN.' if he else 'Without CarPlay, iPhone can use separate Bluetooth TAKE and RETURN automations.'
        elif kind=='carplay':
            answer='ב־iPhone אפשר להשתמש באוטומציות CarPlay נפרדות ל־TAKE בחיבור ול־RETURN בניתוק.' if he else 'On iPhone, separate CarPlay automations support TAKE on connection and RETURN on disconnection.'
        elif kind=='bluetooth':
            answer='זיהוי באמצעות Bluetooth תלוי בחיבור ובהתנתקות מהתקן הרכב. באייפון משתמשים באוטומציות TAKE ו־RETURN.' if he else 'Bluetooth detection uses connection and disconnection from the vehicle device. iPhone uses TAKE and RETURN automations.'
        elif platform=='ios':
            answer='באייפון זיהוי אוטומטי מוגדר באמצעות קיצורי TAKE ו־RETURN ואוטומציות CarPlay או Bluetooth.' if he else 'iPhone automatic detection uses TAKE and RETURN shortcuts with CarPlay or Bluetooth automations.'
        else:
            answer='ההגדרה שונה בין iPhone ל־Android. באיזה מכשיר משתמשים?' if he else 'Setup differs between iPhone and Android. Which do you use?'
        answer+=(' מדריך ההגדרה המפורט אינו זמין בקטלוג המאומת כרגע; יש לבדוק במרכז התמיכה הרשמי או לפנות לתמיכה.' if he else 'Detailed setup instructions are currently unavailable in the verified catalog; consult the official Support Center or contact support.')
        return {'items':[], 'topic':'automatic_connection','platform':platform,'kind':kind,
                'answer':answer,
                'fallback_url':catalog['origin']+'/contact','support_url':catalog['origin']+'/support',
                'grounding':'approved_product_capability_and_catalog'}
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
