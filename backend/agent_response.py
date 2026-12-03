"""Deterministic rendering of authoritative reads, without model success claims."""
from datetime import datetime
from agent_time import ZONE
LABELS={'name':'שם','vehicle':'רכב','vehicle_name':'רכב','display_name':'רכב','member':'בן משפחה','member_name':'בן משפחה','description':'תיאור','scheduled_date':'תאריך טיפול','status':'מצב','current_driver':'מחזיק כעת','start_time':'התחלה','end_time':'סיום','started_at':'לקיחה רשומה','ended_at':'סיום החזקה','occurred_at':'מועד האירוע','event_type':'אירוע','possession_seconds':'משך החזקה רשום בשניות','usage_count':'מספר החזקות רשומות','completed':'בוצע','home_address':'כתובת הבית','role':'תפקיד','permissions':'הרשאות','reservation_available':'פנוי להזמנה','suggested_intervals':'זמנים חלופיים','free_intervals':'טווחים פנויים'}
LABELS.update({'category':'סוג רכב','manufacturer':'יצרן','model':'דגם','license_plate':'מספר רישוי','period':'תקופה','average_completed_seconds':'ממוצע החזקות שהסתיימו בשניות','open_count':'החזקות פתוחות','provisional_seconds':'משך זמני בשניות','end_reason':'סיבת סיום','usage_count_rank':'דירוג מספר החזקות','possession_seconds_rank':'דירוג משך החזקה'})

def render(action,result):
    if result.get('complete') is False:return 'לא ניתן להציג תוצאה מלאה ואמינה בגלל נתונים חסרים או לא תקינים. לא מוצגת תוצאה חלקית.'
    def value(x):
        if isinstance(x,datetime):return x.astimezone(ZONE).strftime('%d/%m/%Y %H:%M')
        if isinstance(x,bool):return 'כן' if x else 'לא'
        if x is None:return 'אין'
        if isinstance(x,list):return ', '.join(value(y) for y in x)
        return str(x)
    rows=result.get('items',result.get('members',[result.get('item',result)]))
    lines=[]
    if action=='family':
        lines.extend(LABELS[k]+': '+value(result[k]) for k in ('name','home_address') if k in result)
    for row in rows:
        if row:
            line=' · '.join(LABELS[k]+': '+value(v) for k,v in row.items() if k in LABELS)
            if line:lines.append(line)
    if not lines:lines=['לא נמצאו רשומות בטווח המבוקש.']
    if result.get('has_more'):lines.append('יש רשומות נוספות. אפשר לבקש המשך.')
    if action in ('history','statistics'):lines.append('הנתונים מתארים החזקה רשומה, לא נסיעות או זמן נהיגה. רשומות חסרות או שנמחקו אינן ניתנות לשחזור.')
    if action=='maintenance':lines.append('תאריך ביצוע בפועל אינו נשמר; רשומות שנמחקו אינן זמינות.')
    if action=='availability':lines.append('זמינות לפי הזמנות בלבד; אינה תחזית להחזרת הרכב בפועל.')
    text='\n'.join(lines)
    if len(text)>16000:raise ValueError('COMPLETE_DATASET_LIMIT_EXCEEDED')
    return text
