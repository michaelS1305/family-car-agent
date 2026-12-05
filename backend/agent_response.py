"""Hebrew presentation of authoritative results; never interprets or changes data."""
from datetime import date, datetime
from agent_time import ZONE, display_day
from license_plates import display as display_plate

EVENTS = {'take': 'לקיחת רכב', 'return': 'החזרת רכב', 'handover': 'העברת רכב',
          'vehicle_switch': 'מעבר לרכב אחר', 'current_state_reconciliation': 'עדכון מצב ההחזקה'}
STATUSES = {'available': 'פנוי', 'in_use': 'בשימוש', 'active': 'פעילה', 'cancelled': 'מבוטלת'}
CATEGORIES = {'hatchback': 'האצ׳בק', 'sedan': 'סדאן', 'crossover': 'קרוסאובר', 'minivan': 'מיניוואן', 'suv': 'רכב פנאי ושטח'}
COMPLETIONS = {'create_reservation': 'ההזמנה נוצרה.', 'update_reservation': 'ההזמנה עודכנה.',
               'cancel_reservation': 'ההזמנה בוטלה.', 'create_maintenance': 'הטיפול נוסף.',
               'update_maintenance': 'הטיפול עודכן.', 'complete_maintenance': 'הטיפול סומן כבוצע.',
               'delete_maintenance': 'הטיפול נמחק.'}


def local_datetime(value):
    parsed = value if isinstance(value, datetime) else datetime.fromisoformat(value)
    # Naive reservation timestamps are already Jerusalem wall time.
    return parsed.astimezone(ZONE) if parsed.tzinfo is not None else parsed


def day(value, reference=None):
    if isinstance(value, datetime):
        value = local_datetime(value).date()
    elif not isinstance(value, date):
        value = date.fromisoformat(value)
    # Without a stable reference (e.g. an old approval card), keep the year.
    label = display_day(value)
    if reference is not None and value.year == local_datetime(reference).year:
        label = label.rsplit('/', 1)[0]
    return label


def moment(value, reference=None):
    parsed = local_datetime(value)
    return f'{day(parsed, reference)}, בשעה {parsed:%H:%M}'


def interval(first, last, reference=None):
    first, last = local_datetime(first), local_datetime(last)
    if first.date() == last.date():
        return f'{day(first, reference)}, בין {first:%H:%M} ל־{last:%H:%M}'
    # Keep both years across a year boundary.
    reference = reference if first.year == last.year else None
    return f'מ־{moment(first, reference)} עד {moment(last, reference)}'


def duration(seconds):
    if seconds is None: return 'לא ידוע'
    approximate = seconds != int(seconds)
    hours, rest = divmod(int(seconds), 3600)
    minutes, seconds = divmod(rest, 60)
    parts = []
    if hours: parts.append('שעה' if hours == 1 else f'{hours} שעות')
    if minutes: parts.append('דקה' if minutes == 1 else f'{minutes} דקות')
    if seconds or not parts: parts.append('שנייה' if seconds == 1 else f'{seconds} שניות')
    return ('כ־' if approximate else '') + ' ו־'.join(parts)


def completion(value):
    return 'בוצע' if value is True else 'טרם בוצע' if value is False else 'מצב הביצוע אינו ידוע'


def choice_label(action, row, vehicle, reference):
    if action.endswith('reservation'):
        details = interval(row[1], row[2], reference)
    else:
        details = f'{row[1]} — נקבע ל{day(row[2], reference)}, {completion(row[3])}'
    return f'{vehicle} — {details}'


def choice_question(action):
    return {'update_reservation': 'איזו הזמנה תרצה לערוך?', 'cancel_reservation': 'איזו הזמנה תרצה לבטל?',
            'update_maintenance': 'איזה טיפול תרצה לעדכן?', 'delete_maintenance': 'איזה טיפול תרצה למחוק?',
            'complete_maintenance': 'איזה טיפול בוצע?'}[action]


def vehicle_choice_text(choices, *, missing=False, replacement=False, changed=False):
    if not choices:
        return 'אין כרגע רכבים פעילים במשפחה, ולכן אין רכב שאפשר לבחור עבור הבקשה.'
    prefix = ('רשימת הרכבים השתנתה. יש לבחור שוב מהרשימה המעודכנת.\n' if changed else
              'לא מצאתי את הרכב המבוקש בין רכבי המשפחה הפעילים.\n' if missing else '')
    question = 'לאיזה רכב תרצה להעביר את ההזמנה?' if replacement else 'לאיזה רכב התכוונת?'
    return prefix + question + '\n' + '\n'.join(f'{i}. {item["label"]}' for i, item in enumerate(choices, 1))


def decision_text(state, success, presentation):
    if state == 'completed':
        return (presentation.get('completion_text') or 'הפעולה הושלמה.') if success else 'הפעולה כבר בוצעה. לא בוצע שינוי נוסף.'
    return {'cancelled': 'ההצעה בוטלה. לא בוצע שינוי.',
            'expired': 'תוקף ההצעה פג. אפשר לבקש להכין אותה מחדש.',
            'failed': 'לא ניתן היה להשלים את הפעולה. יש לבדוק את הפרטים מחדש.'}.get(
                state, 'הפעולה לא בוצעה. יש לבדוק את ההצעה מחדש.')


def _row(action, row, reference):
    if action == 'vehicles':
        text = f"{row.get('display_name') or 'רכב ללא שם'} — {STATUSES.get(row.get('status'), 'המצב אינו ידוע')}"
        if row.get('current_driver'): text += f"; אצל {row['current_driver']}"
        details = [str(row[k]) for k in ('manufacturer', 'model') if row.get(k)]
        if row.get('license_plate'): details.append('מספר רישוי ' + display_plate(row['license_plate']))
        if row.get('category'): details.append(CATEGORIES.get(row['category'], 'סוג רכב לא ידוע'))
        return text + ('\n' + ' · '.join(details) if details else '')
    if action == 'reservations':
        text = f"{row.get('vehicle') or 'הזמנה כללית'} — {interval(row['start_time'], row['end_time'], reference)}"
        if row.get('member'): text += f"\nעבור {row['member']}"
        if 'status' in row: text += ' · הזמנה ' + STATUSES.get(row['status'], 'שמצבה אינו ידוע')
        return text
    if action == 'maintenance':
        return f"{row['description']} — נקבע ל{day(row['scheduled_date'], reference)}. {completion(row.get('completed'))}."
    if action == 'family':
        text = str(row.get('name') or 'שם לא זמין')
        if row.get('is_current_user'): text += ' (את/ה)'
        if row.get('role'): text += ' — ' + str(row['role'])
        if row.get('permissions'): text += '\nאפשרויות: ' + '; '.join(row['permissions'])
        return text
    if action == 'history':
        text = f"{row['vehicle_name']} — {row['member_name']}\nתחילת ההחזקה: {moment(row['started_at'], reference)}"
        if row.get('ended_at'):
            text += f"\nסיום: {moment(row['ended_at'], reference)} · {EVENTS.get(row.get('end_reason'), 'סיבת הסיום אינה ידועה')}"
        else: text += '\nטרם נרשם סיום להחזקה.'
        return text
    if action == 'latest_event':
        return f"{EVENTS.get(row.get('event_type'), 'אירוע מסוג לא ידוע')} — {row['vehicle']}, {row['member']}\n{moment(row['occurred_at'], reference)}"
    if action == 'availability':
        available = row.get('reservation_available')
        text = f"{row['name']} — " + ('אין הזמנות בטווח שביקשת.' if available is True else 'לא פנוי להזמנה לאורך כל הטווח שביקשת.' if available is False else 'הזמינות אינה ידועה.')
        displayed = set()
        for key, title in (('free_intervals', 'טווחים פנויים'), ('suggested_intervals', 'אפשרויות להזמנה')):
            ranges = []
            for a, b in row.get(key, []):
                identity = (local_datetime(a), local_datetime(b))
                if identity not in displayed:
                    ranges.append(interval(a, b, reference))
                    displayed.add(identity)
            if ranges: text += '\n' + title + ':\n' + '\n'.join(ranges)
        if row.get('alternatives_has_more'): text += '\nיש טווחים נוספים שלא מוצגים כאן.'
        return text
    if action == 'statistics':
        text = str(row['name'])
        if row.get('period'): text += ' — תקופה המתחילה ב־' + day(row['period'], reference)
        count = row.get('usage_count', 0)
        text += '\n' + ('החזקה רשומה אחת' if count == 1 else f'{count} החזקות רשומות')
        text += ' · משך החזקות שהסתיימו בטווח: ' + duration(row.get('possession_seconds'))
        if row.get('average_completed_seconds') is not None: text += '\nמשך ממוצע להחזקה שהסתיימה: ' + duration(row['average_completed_seconds'])
        if row.get('open_count'): text += f"\nהחזקות שטרם הסתיימו: {row['open_count']} · משך זמני בטווח: {duration(row.get('provisional_seconds'))}"
        for key, label in (('usage_count_rank', 'דירוג לפי מספר החזקות'), ('possession_seconds_rank', 'דירוג לפי משך החזקות')):
            if key in row: text += f"\n{label}: {row[key]}"
        return text
    return ''


def render(action, result, reference=None):
    if result.get('complete') is False:
        return 'חלק מהנתונים חסרים או אינם תקינים, ולכן אי אפשר להציג תשובה מלאה ואמינה.'
    rows = [r for r in result.get('items', result.get('members', [result.get('item', result)])) if r]
    empty = {'vehicles': 'אין כרגע רכבים במשפחה.', 'reservations': 'לא נמצאו הזמנות בהתאם לבקשה.',
             'maintenance': 'לא נמצאו טיפולים בהתאם לבקשה.', 'history': 'לא נמצאו החזקות רשומות בטווח שביקשת.',
             'statistics': 'אין נתוני החזקה רשומים בטווח שביקשת.', 'latest_event': 'לא נמצא אירוע רכב בהתאם לבקשה.',
             'availability': 'לא נמצאו רכבים לבדיקת הזמינות.', 'family': 'לא נמצאו בני משפחה.'}
    lines = []
    if action == 'family':
        if result.get('name'): lines.append('המשפחה: ' + result['name'])
        if result.get('home_address'): lines.append('כתובת הבית: ' + result['home_address'])
    if not rows: lines.append(empty.get(action, 'לא נמצא מידע בהתאם לבקשה.'))
    for index, row in enumerate(rows, 1):
        text = _row(action, row, reference)
        if text: lines.append((f'{index}. ' if len(rows) > 1 else '') + text)
    if result.get('has_more'): lines.append('אפשר לבקש להציג עוד.')
    if rows and action in ('history', 'statistics'): lines.append('הסיכום מבוסס על רישומי ההחזקה הזמינים, ולא על זמן נהיגה בפועל.')
    if rows and action == 'availability': lines.append('הבדיקה מבוססת על הזמנות, ולא על מועד החזרת הרכב בפועל.')
    text = '\n'.join(lines)
    if len(text) > 16000: raise ValueError('COMPLETE_DATASET_LIMIT_EXCEEDED')
    return text
