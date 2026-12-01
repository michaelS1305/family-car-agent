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
    def __init__(self, code='TEMPORAL_CLARIFICATION_REQUIRED', clarification=None):
        super().__init__(code)
        self.code = code
        self.clarification = clarification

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
         'שמונה':8, 'תשע':9, 'עשר':10, 'אחת עשרה':11, 'שתים עשרה':12,
         'שתיים עשרה':12, 'שתים':2}
# A bounded number grammar, shared by standalone clocks and range endpoints.
for _word,_number in tuple(HOURS.items()):
    if re.fullmatch(r'[\u0590-\u05ff]+',_word) and 3<=_number<=9:
        HOURS[_word+' עשרה']=10+_number
    if re.fullmatch(r'[\u0590-\u05ff]+',_word) and 1<=_number<=3:
        HOURS['עשרים ו'+_word]=20+_number
HOURS.update({'עשרים':20,'אחד':1,'שניים':2,'אחד עשר':11,'שנים עשר':12})

HEBREW_WEEKDAYS = ('יום שני', 'יום שלישי', 'יום רביעי', 'יום חמישי', 'יום שישי', 'יום שבת', 'יום ראשון')
HEBREW_MONTHS = ('ינואר','פברואר','מרץ','אפריל','מאי','יוני','יולי','אוגוסט','ספטמבר','אוקטובר','נובמבר','דצמבר')


def display_day(day):
    return HEBREW_WEEKDAYS[day.weekday()] + ', ' + day.strftime('%d/%m/%Y')


def weekday_name(expression):
    text=re.sub(r'^(?:on |יום |ביום )', '', normalized(expression))
    return re.sub(r' (?:הקרוב|הבאה|הבא)$', '', text)

def resolve_day(expression, reference):
    text = normalized(expression)
    text = re.sub(r'^(?:בתאריך|לתאריך|on|for)\s+','',text)
    text = re.sub(r'^[בל]-?(?=\d)','',text)
    text = re.sub(r'^ל(?=מחר|היום|יום )','',text)
    local = reference.astimezone(ZONE)
    if text in DAYS:
        return local.date() + timedelta(days=DAYS[text])
    named = re.fullmatch(r'(\d{1,2}) ב?('+'|'.join(HEBREW_MONTHS)+r')(?: (\d{4}))?', text)
    if named:
        try:
            return date(int(named[3] or local.year), HEBREW_MONTHS.index(named[2])+1, int(named[1]))
        except ValueError:
            raise TemporalClarification() from None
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
    text = weekday_name(text)
    if text.startswith('next ') and text[5:] in WEEKDAYS:
        return local.date()+timedelta(days=(WEEKDAYS[text[5:]]-local.weekday())%7 or 7)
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
                          (' בלילה','night'),(' at night','night'),(' am','am'),(' pm','pm')):
        if text.endswith(suffix):
            text, period = text[:-len(suffix)], value
            break
    if text.startswith('בשעה '): text = text[5:]
    if text.startswith('at '): text = text[3:]
    if text.startswith('מ') and (text[1:] in HOURS or re.fullmatch(r'\d{1,2}(?::\d{2})?',text[1:])): text=text[1:]
    if text.startswith('ל') and (text[1:] in HOURS or re.fullmatch(r'\d{1,2}(?::\d{2})?',text[1:])): text=text[1:]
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
        if period == 'night':
            if hour == 12: hour=0
            elif 1<=hour<=5: pass
            elif 9<=hour<=11: hour+=12
            else: raise TemporalClarification('INVALID_TIME_RANGE')
        elif period:
            if 13<=hour<=23 and period=='pm': pass
            else:
                if not 1 <= hour <= 12: raise ValueError()
                hour = hour % 12 + (12 if period == 'pm' else 0)
        elif not explicit_24 and not 13<=hour<=23:
            raise TemporalClarification()
        return time(hour, minute)
    except (ValueError, KeyError):
        raise TemporalClarification() from None

def exact_span(message, span):
    if not isinstance(span, str) or not span or span not in message:
        raise TemporalClarification('TEMPORAL_SOURCE_MISMATCH')
    return span


def validate_calendar_claims(message, reference):
    """Check adjacent weekday/date claims even if a tool selects only one span."""
    weekdays = '|'.join(WEEKDAYS)
    dates = r'(?:\d{1,2}[./]\d{1,2}[./]\d{4}|\d{4}-\d{2}-\d{2}|\d{1,2} ב?(?:'+'|'.join(HEBREW_MONTHS)+r')(?: \d{4})?|'+ '|'.join(sorted(DAYS,key=len,reverse=True))+r')'
    text=normalized(message)
    # Connectors express apposition, not replacement. Deliberately exclude
    # from/to, מתאריך/לתאריך, instead/in place of: those bind different roles.
    bridge=r'[\s,():–—-]+(?:(?:בתאריך|בתאריך של|on|dated|the date|which is|שהוא|שחל ב)\s+)?'
    claims=[(match[1],match[2]) for match in re.finditer(r'(?<!\w)('+weekdays+r')'+bridge+r'('+dates+r')(?!\w)',text)]
    claims += [(match[2],match[1]) for match in re.finditer(r'(?<!\w)('+dates+r')'+bridge+r'(?:(?:ב?יום|on) )?('+weekdays+r')(?!\w)',text)]
    for weekday,expression in claims:
        if '/' in expression and re.search(r'[\u0590-\u05ff]',message): expression=expression.replace('/','.')
        actual=resolve_day(expression,reference)
        expected=WEEKDAYS[weekday]
        if actual.weekday()!=expected:
            delta=(expected-actual.weekday()+3)%7-3
            alternative=actual+timedelta(days=delta)
            def label(value):
                return f'{value.day} ב{HEBREW_MONTHS[value.month-1]}'
            question=(f'{label(actual)} חל ב{HEBREW_WEEKDAYS[actual.weekday()]}. '
                      f'התכוונת ל{HEBREW_WEEKDAYS[alternative.weekday()]}, {label(alternative)}, '
                      f'או ל{HEBREW_WEEKDAYS[actual.weekday()]}, {label(actual)}?')
            error=TemporalClarification('WEEKDAY_DATE_CONFLICT',question)
            # Alternatives are choices, never an authoritative selected date.
            error.alternatives=[actual.isoformat(),alternative.isoformat()]
            raise error

def validate_operation_calendar(message, reference, action):
    """Check all calendar mentions, retaining explicit target/replacement roles.

    Adjacent appositions get precise alternatives. Multiple dates with no safe
    role boundary get a clarification, never an arbitrary winning model span.
    """
    validate_calendar_claims(message,reference)
    text=normalized(message)
    dates=r'\d{4}-\d{2}-\d{2}|\d{1,2}[./]\d{1,2}[./]\d{4}|'+ '|'.join(sorted(DAYS,key=len,reverse=True))
    weekdays=r'(?:(?:ב|ל|מ)?יום\s+(?:ראשון|שני|שלישי|רביעי|חמישי|שישי|שבת)|monday|tuesday|wednesday|thursday|friday|saturday|sunday)'
    mentions=[]
    for m in re.finditer(r'(?<!\w)(?:'+dates+'|'+weekdays+r')(?!\w)',text):
        value=m[0];weekday=weekday_name(re.sub(r'^מיום ','יום ',value))
        if weekday in WEEKDAYS: parsed=('weekday',WEEKDAYS[weekday])
        else:
            try: parsed=('date',resolve_day(value.replace('/','.') if re.search(r'[\u0590-\u05ff]',message) else value,reference))
            except TemporalClarification: continue
        mentions.append((m.start(),m.end(),parsed))
    for left,right in zip(mentions,mentions[1:]):
        gap=text[left[1]:right[0]]
        replacement=action.startswith('update_') and bool(re.search(r'לתאריך|ליום|\bto\b|במקום|instead|ל-?\s*$',gap+text[right[0]:right[0]+4]))
        ending='reservation' in action and bool(re.search(r'תאריך הסיום|\bעד\b|end(?:ing)? (?:on|date)|until|through',gap))
        if replacement or ending: continue
        a,b=left[2],right[2]
        consistent=(a==b or a[0]=='weekday' and b[0]=='date' and a[1]==b[1].weekday()
                    or b[0]=='weekday' and a[0]=='date' and b[1]==a[1].weekday())
        if not consistent:
            raise TemporalClarification('TEMPORAL_CLARIFICATION_REQUIRED',
                'יש כמה פרטי תאריך שלא ברור כיצד הם קשורים. מה תאריך הפריט הקיים ומה התאריך הרצוי?' if re.search(r'[\u0590-\u05ff]',message)
                else 'The date references need clarification. Which identifies the existing item and which is the requested date?')


def resolve(message, reference, *, day, start=None, end=None, end_day=None, duration=None):
    if reference.utcoffset() is None:
        raise ValueError('Reference must be an instant')
    validate_calendar_claims(message,reference)
    day = exact_span(message, day)
    # Slash dates are day/month only when the actual source is Hebrew; standalone
    # locale-ambiguous English dates remain a clarification, never a model guess.
    def source_day(span):
        if re.search(r'[\u0590-\u05ff]', message) and re.search(r'\d{1,2}/\d{1,2}/\d{4}$',span):
            return resolve_day(span.replace('/','.'),reference)
        return resolve_day(span,reference)
    resolved_day = source_day(day)
    result = {'reference_at': reference.isoformat(), 'timezone': ZONE.key,
              'date': resolved_day.isoformat(), 'weekday': resolved_day.weekday(),
              'display_date': display_day(resolved_day)}
    if duration is not None:
        expression=normalized(exact_span(message,duration))
        minutes={'לשעה':60,'שעה':60,'לשעתיים':120,'שעתיים':120,'לשלוש שעות':180,'שלוש שעות':180}.get(expression)
        match=re.fullmatch(r'(?:ל)?(\d+) (שעות|דקות|hours?|minutes?)',expression)
        if match: minutes=int(match[1])*(60 if match[2] in ('שעות','hour','hours') else 1)
        spoken=re.fullmatch(r'(?:for |למשך |ל)?(.+?) (שעות|דקות|hours?|minutes?)',expression)
        if spoken:
            number=HOURS.get(spoken[1],1 if spoken[1] in ('a','an') else None)
            if number:minutes=number*(60 if spoken[2] in ('שעות','hour','hours') else 1)
        if not minutes or start is None or end is not None or end_day is not None:
            raise TemporalClarification()
        first=wall_instant(resolved_day,resolve_clock(exact_span(message,start)))
        if weekday_name(day) in WEEKDAYS and first<reference:
            resolved_day+=timedelta(days=7)
            first=wall_instant(resolved_day,resolve_clock(start))
            result.update(date=resolved_day.isoformat(),weekday=resolved_day.weekday(),display_date=display_day(resolved_day))
        try:
            wall_end=first.astimezone(ZONE).replace(tzinfo=None)+timedelta(minutes=minutes)
        except (ValueError,OverflowError):
            raise TemporalClarification() from None
        last=wall_instant(wall_end.date(),wall_end.time())
        result.update(start=first.isoformat(),end=last.isoformat(),duration_minutes=minutes,
                      start_time=first.astimezone(ZONE).replace(tzinfo=None).isoformat(),end_time=wall_end.isoformat())
        return result
    if start is None and end is None:
        return result
    if start is None or end is None:
        raise TemporalClarification()
    start, end = exact_span(message,start), exact_span(message,end)
    # A trailing period applies to both ends of a single explicitly linked range.
    # It is not borrowed from an unrelated sentence or an earlier conversation.
    start_clock = start
    linked = re.search(re.escape(start)+r'\s*(?:(?:עד|until|to|and)\s*|ל\s*|[-–]\s*)'+re.escape(end),message)
    if linked and normalized(start) not in ('noon','midnight','צהריים','חצות','חצות היום') and not re.search(r'בבוקר|בערב|בצהריים|בלילה|אחר הצהריים|\bam\b|\bpm\b|at night',start):
        suffix = re.search(r'( בערב| בבוקר| בצהריים| בלילה| אחר הצהריים| am| pm| in the morning| in the evening| in the afternoon| at night)$',end)
        if suffix: start_clock += suffix[1]
    first = wall_instant(resolved_day, resolve_clock(start_clock))
    last_day = source_day(exact_span(message,end_day)) if end_day else resolved_day
    end_clock = resolve_clock(end)
    # Interpret a shared natural-language morning period as a complete range:
    # ten-to-twelve in the morning ends at noon, not an invented overnight date.
    # Explicit AM/midnight expressions are deliberately not rewritten.
    if (linked and not end_day and end_clock == time(0)
            and re.search(r'(?: בבוקר| in the morning)$', end)
            and 0 < resolve_clock(start_clock).hour < 12):
        end_clock = time(12)
    last = wall_instant(last_day, end_clock)
    if first >= last:
        raise TemporalClarification('OVERNIGHT_CLARIFICATION_REQUIRED')
    # Same-day weekday whose supplied time has passed means the next occurrence.
    weekday_text = weekday_name(day)
    if weekday_text in WEEKDAYS and first < reference:
        if end_day:
            raise TemporalClarification()
        resolved_day += timedelta(days=7)
        first = wall_instant(resolved_day, resolve_clock(start_clock))
        last = wall_instant(resolved_day, end_clock)
        result.update(date=resolved_day.isoformat(), weekday=resolved_day.weekday(),display_date=display_day(resolved_day))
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


def resolve_business_time(message, reference, day=None, time_expression=None, retained=None, date_only=False,retained_end_date=None):
    """Source-grounded expressions; retained evidence is server-owned only."""
    validate_calendar_claims(message, reference)
    if day:
        base = resolve(message, reference, day=day)
    elif retained:
        base = dict(retained)
    else:
        raise TemporalClarification('MISSING_DATE')
    if date_only:
        return {k:v for k,v in base.items() if k in ('date','weekday','display_date','reference_at','timezone')}
    if not time_expression:
        if all(k in base for k in ('start_time','end_time')): return base
        raise TemporalClarification('MISSING_TIME_RANGE')
    expression = normalized(exact_span(message, time_expression)).replace('־', '').replace('—', '–')
    # Parsing normalization must also be present in the evidence handed to the
    # strict lower-level resolver; it changes separators, never measurements.
    message = normalized(message).replace('־', '').replace('—', '–')
    duration = re.fullmatch(r'(.+?) (?:החל מ|starting at )(.+)', expression)
    if duration:
        return resolve(message+'\n'+base['date'],reference,day=base['date'],start=duration[2],duration=duration[1])
    duration=re.fullmatch(r'(?:from |מ)?(.+?) (?:for |למשך )(.+)',expression)
    if duration:
        return resolve(message+'\n'+base['date'],reference,day=base['date'],start=duration[1],duration=duration[2])
    match = re.fullmatch(r'(?:בין |between |from )?(.+?)\s+(?:עד|until|to|and)\s*(.+)', expression)
    if not match:
        match = re.fullmatch(r'(?:בין )?(.+?)\s+ל\s*(.+)', expression)
    if not match:
        match = re.fullmatch(r'(.+?)\s*[-–]\s*(.+)',expression)
    if match:
        first,last=match.groups()
        source=message+'\n'+base['date']+('\n'+retained_end_date if retained_end_date else '')
        return resolve(source, reference,day=base['date'],start=first,end=last,end_day=retained_end_date)
    raise TemporalClarification('INVALID_TIME_RANGE')
