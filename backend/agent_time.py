"""Deterministic local-calendar resolution; unsupported expressions fail closed.

The model supplies exact spans, not authoritative dates. Reference instants are
server-owned. Repeated/nonexistent wall times never enter naive reservation data.
"""
from datetime import date, datetime, time, timedelta, timezone
import re
import unicodedata
from zoneinfo import ZoneInfo

ZONE = ZoneInfo('Asia/Jerusalem')

class TemporalClarification(ValueError):
    def __init__(self, code='TEMPORAL_CLARIFICATION_REQUIRED'):
        super().__init__(code)
        self.code = code

def normalized(text):
    return ' '.join(unicodedata.normalize('NFKC', text).lower().strip().split())

def wall_instant(day, clock):
    naive = datetime.combine(day, clock)
    options = set()
    for fold in (0, 1):
        aware = naive.replace(tzinfo=ZONE, fold=fold)
        instant = aware.astimezone(timezone.utc)
        if instant.astimezone(ZONE).replace(tzinfo=None) == naive:
            options.add(instant)
    if len(options) != 1:
        raise TemporalClarification('NONEXISTENT_LOCAL_TIME' if not options else 'AMBIGUOUS_LOCAL_TIME')
    return next(iter(options))

DAYS = {'today': 0, 'היום': 0, 'tomorrow': 1, 'מחר': 1, 'yesterday': -1, 'אתמול': -1,
        'מחרתיים': 2, 'day after tomorrow': 2}
WEEKDAYS = {'monday': 0, 'שני': 0, 'tuesday': 1, 'שלישי': 1, 'wednesday': 2, 'רביעי': 2,
            'thursday': 3, 'חמישי': 3, 'friday': 4, 'שישי': 4, 'saturday': 5, 'שבת': 5,
            'sunday': 6, 'ראשון': 6}
HOURS = {'one':1, 'two':2, 'three':3, 'four':4, 'five':5, 'six':6, 'seven':7,
         'eight':8, 'nine':9, 'ten':10, 'eleven':11, 'twelve':12,
         'אחת':1, 'שתיים':2, 'שלוש':3, 'ארבע':4, 'חמש':5, 'שש':6, 'שבע':7,
         'שמונה':8, 'תשע':9, 'עשר':10, 'אחת עשרה':11, 'שתים עשרה':12}

def resolve_day(expression, reference):
    text = normalized(expression)
    local = reference.astimezone(ZONE)
    if text in DAYS:
        return local.date() + timedelta(days=DAYS[text])
    try:
        if re.fullmatch(r'\d{4}-\d{2}-\d{2}', text):
            return date.fromisoformat(text)
        if re.fullmatch(r'\d{1,2}[./]\d{1,2}[./]\d{4}', text):
            # Locale-independent: slash forms are ambiguous across supported languages.
            if '/' in text:
                raise TemporalClarification()
            d, m, y = map(int, text.split('.'))
            return date(y, m, d)
    except ValueError:
        raise TemporalClarification() from None
    delta = re.fullmatch(r'(?:in (\d+) days?|בעוד (\d+) ימים)', text)
    if delta:
        try:
            return local.date() + timedelta(days=int(delta[1] or delta[2]))
        except (OverflowError, ValueError):
            raise TemporalClarification() from None
    text = re.sub(r'^(?:on |יום |ביום )', '', text)
    if text in WEEKDAYS:
        return local.date() + timedelta(days=(WEEKDAYS[text] - local.weekday()) % 7)
    raise TemporalClarification()

def resolve_clock(expression):
    text = normalized(expression)
    if text in ('noon', 'צהריים', 'חצות היום'):
        return time(12)
    if text in ('midnight', 'חצות'):
        return time(0)
    period = None
    for suffix, value in ((' in the morning','am'),(' in the evening','pm'),(' in the afternoon','pm'),
                          (' בבוקר','am'),(' בערב','pm'),(' אחר הצהריים','pm'),(' בצהריים','pm'),
                          (' am','am'),(' pm','pm')):
        if text.endswith(suffix):
            text, period = text[:-len(suffix)], value
            break
    if text.startswith('בשעה '): text = text[5:]
    if text.startswith('at '): text = text[3:]
    if text.startswith('ב') and text[1:] in HOURS: text = text[1:]
    minute = 0
    for suffix, minutes in ((' וחצי',30),(' and a half',30),(' ורבע',15)):
        if text.endswith(suffix):
            text, minute = text[:-len(suffix)], minutes
            break
    if text.startswith('ב') and (text[1:] in HOURS or re.fullmatch(r'\d{1,2}(?::\d{2})?',text[1:])): text=text[1:]
    match = re.fullmatch(r'(\d{1,2}):(\d{2})', text)
    explicit_24 = match is not None
    try:
        if match:
            hour, minute = int(match[1]), int(match[2])
        else:
            hour = HOURS[text] if text in HOURS else int(text)
        if period:
            if not 1 <= hour <= 12: raise ValueError()
            hour = hour % 12 + (12 if period == 'pm' else 0)
        elif not explicit_24:
            raise TemporalClarification()
        return time(hour, minute)
    except (ValueError, KeyError):
        raise TemporalClarification() from None

def exact_span(message, span):
    if not isinstance(span, str) or not span or span not in message:
        raise TemporalClarification('TEMPORAL_SOURCE_MISMATCH')
    return span

def resolve(message, reference, *, day, start=None, end=None, end_day=None):
    if reference.utcoffset() is None:
        raise ValueError('Reference must be an instant')
    resolved_day = resolve_day(exact_span(message, day), reference)
    result = {'reference_at': reference.isoformat(), 'timezone': ZONE.key,
              'date': resolved_day.isoformat(), 'weekday': resolved_day.weekday()}
    if start is None and end is None:
        return result
    if start is None or end is None:
        raise TemporalClarification()
    first = wall_instant(resolved_day, resolve_clock(exact_span(message, start)))
    last_day = resolve_day(exact_span(message, end_day), reference) if end_day else resolved_day
    last = wall_instant(last_day, resolve_clock(exact_span(message, end)))
    if first >= last:
        raise TemporalClarification('OVERNIGHT_CLARIFICATION_REQUIRED')
    # Same-day weekday whose supplied time has passed means the next occurrence.
    weekday_text = re.sub(r'^(?:on |יום |ביום )', '', normalized(day))
    if weekday_text in WEEKDAYS and first < reference:
        if end_day:
            raise TemporalClarification()
        resolved_day += timedelta(days=7)
        first = wall_instant(resolved_day, resolve_clock(start))
        last = wall_instant(resolved_day, resolve_clock(end))
        result.update(date=resolved_day.isoformat(), weekday=resolved_day.weekday())
    result.update(start=first.isoformat(), end=last.isoformat(),
                  start_time=first.astimezone(ZONE).replace(tzinfo=None).isoformat(),
                  end_time=last.astimezone(ZONE).replace(tzinfo=None).isoformat())
    return result

def calendar_range(expression, reference):
    text = normalized(expression)
    today = reference.astimezone(ZONE).date()
    sunday = today - timedelta(days=(today.weekday() + 1) % 7)
    weeks = {'this week':0, 'השבוע':0, 'next week':1, 'שבוע הבא':1, 'last week':-1, 'שבוע שעבר':-1}
    if text in weeks:
        first = sunday + timedelta(weeks=weeks[text])
        last = first + timedelta(days=7)
    elif text in {'this month','החודש','next month','חודש הבא','last month','חודש שעבר'}:
        shift={'next month':1,'חודש הבא':1,'last month':-1,'חודש שעבר':-1}.get(text,0)
        index=today.year*12+today.month-1+shift
        first=date(index//12,index%12+1,1); index+=1
        last=date(index//12,index%12+1,1)
    elif text in {'this year','השנה','last year','שנה שעברה'}:
        year=today.year-(text in {'last year','שנה שעברה'})
        first=date(year,1,1);last=date(year+1,1,1)
    elif text in DAYS:
        first = today + timedelta(days=DAYS[text]); last = first + timedelta(days=1)
    else:
        raise TemporalClarification()
    return wall_instant(first, time()), wall_instant(last, time())
