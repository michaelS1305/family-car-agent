"""Render action/support/availability evidence without model-authored status claims."""
import re
from datetime import datetime
from agent_time import ZONE, display_day


def plain(text):
    # No HTML execution; remove presentation delimiters, not substantive content.
    return re.sub(r'[*`#]+','',text).strip()


def grounded(tools,reply):
    if tools.proposals:
        return 'אפשר לאשר בכרטיס.'
    if tools.outcomes and tools.outcomes[-1][1].get('clarification'):
        return tools.outcomes[-1][1]['clarification']
    if any(result.get('code') in ('INVALID_MODEL_ARGUMENTS','INVALID_TOOL_ARGUMENTS')
           for name,result in tools.outcomes if name.startswith('prepare_')):
        from agent_workflow import question
        return question('INVALID_MODEL_ARGUMENTS',tools.message)
    support=next((result for name,result in reversed(tools.outcomes) if name=='lookup_support'),None)
    if support:
        if support.get('topic')=='automatic_connection':
            return support['answer']+'\n[מרכז התמיכה]('+support['support_url']+')'
        links=[]
        answers=[]
        for item in support.get('items',[]):
            if item.get('answer') and not item.get('requires_support'):
                answers.append(plain(item['answer']))
            if item.get('url') and not item.get('requires_support'):
                links.append('['+plain(item['title']).replace('[','').replace(']','')+']('+item['url']+')')
        if not links: links=['[מרכז התמיכה]('+support['support_url']+')','[יצירת קשר]('+support['fallback_url']+')']
        return '\n'.join(answers+['מרכז התמיכה הרשמי של Family Car Agent:']+list(dict.fromkeys(links)))
    if re.search(r'carplay|bluetooth|shortcut|אוטומצי|קיצור דרך|קיצורי דרך|בלוטות|קארפליי|\bAUX\b|\bUSB\b|\bWaze\b',reply,re.I):
        # No model-authored connection instructions, including when it ignored
        # the catalog tool. These destinations are catalog-owned, not generated.
        from agent_support import lookup
        destinations=lookup('חיבור',platform=None)
        return 'מרכז התמיכה הרשמי של Family Car Agent:\n[מרכז התמיכה]('+destinations['support_url']+')\n[יצירת קשר]('+destinations['fallback_url']+')'
    availability=next((result for name,result in reversed(tools.outcomes) if name=='check_reservation_availability'),None)
    if availability:
        if not availability.get('complete'): return 'לא ניתן לקבוע זמינות מלאה מהנתונים שהתקבלו.'
        lines=[]
        for item in availability['items']:
            lines.append(plain(item['name'])+(': פנוי להזמנה בטווח שנבדק.' if item['reservation_available'] else ': קיימת הזמנה חופפת בטווח שנבדק.'))
            for first,last in item.get('suggested_intervals',item['free_intervals']):
                a,b=datetime.fromisoformat(first).astimezone(ZONE),datetime.fromisoformat(last).astimezone(ZONE)
                lines.append(display_day(a.date())+' '+a.strftime('%H:%M')+'–'+(display_day(b.date())+' ' if b.date()!=a.date() else '')+b.strftime('%H:%M'))
            if item['alternatives_has_more']: lines.append('קיימים חלונות נוספים; אפשר לצמצם את טווח החיפוש.')
        return '\n'.join(lines) or 'לא נמצא רכב פעיל לבדיקת זמינות.'
    if re.search(r'פנוי|פנויה|זמין|זמינה|\bavailable\b',reply,re.I):
        vehicles=next((result for name,result in reversed(tools.outcomes) if name=='list_vehicles'),None)
        if vehicles and 'items' in vehicles:
            return '\n'.join(plain(item.get('display_name') or 'הרכב')+(': פנוי כרגע.' if item['status']=='available' else ': נמצא בשימוש כרגע.')
                             for item in vehicles['items'])+'\nזמינות להזמנה עתידית לא נבדקה.'
        return 'זמינות להזמנה לא אומתה. לא ניתן לקבוע שהרכב פנוי ללא בדיקת ההזמנות.'
    # A generated link is never an approved support destination. Only the branch
    # above emits catalog-owned links. Preserve visible titles as plain text.
    reply=re.sub(r'\[([^\]]+)\]\(https?://[^)]+\)',r'\1',reply)
    reply=re.sub(r'https?://\S+','',reply)
    reply=reply.replace('can_manage_maintenance','הרשאה לניהול טיפולים')
    from agent_diagnostics import TOOLS
    for name in TOOLS: reply=reply.replace(name,'הבדיקה')
    reply=re.sub(r'\b[A-Z][A-Z0-9]+(?:_[A-Z0-9]+)+\b','פרטי הבדיקה',reply)
    reply=re.sub(r'\b[a-z][a-z0-9]*(?:_[a-z0-9]+)+\b','פרטי הבדיקה',reply)
    reply=re.sub(r'\(?\b[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}\b\)?','',reply)
    reply=reply.replace('(פרט פנימי)','').replace('(פרטי הבדיקה)','')
    from agent_time import validate_calendar_claims,TemporalClarification
    try:
        validate_calendar_claims(reply,tools.reference)
    except AttributeError:
        pass  # Standalone evidence-rendering fixtures have no request clock.
    except TemporalClarification:
        temporal=next((result for name,result in reversed(tools.outcomes)
                       if name.startswith('resolve_temporal') and result.get('display_date')),None)
        if temporal:
            reply=temporal['display_date']
            if temporal.get('start_time'):
                reply+=' '+temporal['start_time'][11:16]+'–'+temporal['end_time'][11:16]
        else:
            reply='יש אי־התאמה בין התאריך ליום בשבוע. מה התאריך הרצוי?'
    return plain(reply)


def unsupported_action_claim(reply):
    """Reject common fabricated action/card claims; never use this to authorize."""
    return bool(re.search(r'(?:הכנתי|הוכנה|נוצרה|יצרתי|ביצעתי|בוטלה|עודכנה|נוספה|קבעתי|שמרתי|הזמנתי|הושלמה|prepared|created|booked|cancelled|updated|completed)\b|הצעה.{0,30}מוכנה|(?:אשרו|לאשר|אישור).{0,40}(?:בכרטיס|בממשק)|proposal.{0,30}ready',reply,re.I))
