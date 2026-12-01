"""Versioned bounded preparation state and explicit candidate selection.

Stored only inside the existing scoped, revision-locked chat_context transaction.
An offered handle is a locator; current text, scope and fingerprint are authority.
"""
import re
from datetime import datetime, timedelta
from uuid import uuid4
from agent_time import normalized, resolve_clock, TemporalClarification
from agent_evidence import tokens, word_equal, GENERIC, spans
from agent_proposals import ProposalError

VERSION = 2
TTL_SECONDS = 48 * 60 * 60
CHOICE_TTL_SECONDS = 600
MAX_CHOICES = 5


def selection_like(message):
    text=normalized(message).strip(' .!?')
    return bool(re.fullmatch(r'[1-5]|הראשו(?:נה|ן)|השני(?:יה|ה)?|השלישי(?:ת)?|הרביעית|החמישית|(?:the )?(?:first|second|third|fourth|fifth)|(?:זאת|זו|ההזמנה|הטיפול|the one|the reservation) (?:של|at) .+',text))


def public_state(saved):
    """Model sees only bounded interpretation facts and offered locators."""
    return {key:value for key,value in saved.items() if key in
            ('version','kind','action','reference_at','expires_at','fields','evidence','missing','unresolved') } | {
                'candidates':[{'handle':x['handle'],'label':x['label']} for x in saved.get('candidates',[])],
                'calendar_choices':saved.get('calendar_conflict',{}).get('alternatives',[])}


def valid(saved, tools, action):
    try:
        return (saved['version'] == VERSION and saved['action'] == action
                and saved['owner'] == tools.user.user_id and saved['family'] == tools.user.family_id
                and saved['revision'] == tools.revision
                and datetime.fromisoformat(saved['reference_at']) <= tools.reference
                < datetime.fromisoformat(saved['expires_at']))
    except (KeyError, TypeError, ValueError):
        return False


def initialize(pending, tools, action):
    if 'version' not in pending:
        pending.update(version=VERSION, owner=tools.user.user_id, family=tools.user.family_id,
                       reference_at=tools.reference.isoformat(),
                       expires_at=(tools.reference + timedelta(seconds=TTL_SECONDS)).isoformat())
    pending['action'] = action


def stamp(pending, tools, code):
    pending['revision'] = tools.revision + 1
    pending['kind'] = {
        'AMBIGUOUS_TARGET': 'ambiguous_target', 'AMBIGUOUS_VEHICLE': 'ambiguous_target',
        'WEEKDAY_DATE_CONFLICT': 'temporal_conflict', 'TARGET_CHANGED': 'stale_target',
        'MISSING_DATE': 'missing_fields', 'MISSING_TIME_RANGE': 'missing_fields',
        'MISSING_DESCRIPTION': 'missing_fields', 'APPROXIMATE_TARGET': 'approximate_suggestion',
    }.get(code, 'unresolved_interpretation')
    pending['unresolved'] = [code]
    if pending.get('candidates') or pending.get('calendar_conflict'):
        # Short-lived choices do not extend the original non-executable draft.
        if 'choice_expires_at' not in pending:
            pending['choice_expires_at']=(tools.reference+timedelta(seconds=CHOICE_TTL_SECONDS)).isoformat()
        pending['expires_at']=min(datetime.fromisoformat(pending['expires_at']),
                                  datetime.fromisoformat(pending['choice_expires_at'])).isoformat()


def fingerprint(row):
    return [str(value) if value is not None else None for value in row]


def offer(pending, rows, names, action, approximate=False, hebrew=True):
    if len(rows) > MAX_CHOICES:
        pending.pop('candidates', None)
        return ('נמצאו יותר מחמש התאמות. ציינו רכב, תאריך או שעות כדי לצמצם.' if hebrew
                else 'More than five records match. Narrow by vehicle, date or time.')
    items = []
    labels = []
    for index, row in enumerate(rows, 1):
        label = names.get(row[1], '') or ('הזמנה כללית' if hebrew else 'General reservation')
        if 'reservation' in action:
            detail = str(row[3])[:10] + ' ' + str(row[3])[11:16] + '–' + str(row[4])[11:16]
        else:
            detail = str(row[2]) + ', ' + str(row[3])[:10]
        # Data only, never executable instructions; no internal references shown.
        label = ' '.join((label + ' — ' + detail).split())[:600]
        labels.append(str(index) + '. ' + label)
        items.append({'handle': str(uuid4()), 'fingerprint': fingerprint(row), 'label': label})
    pending['candidates'] = items
    pending['approximate'] = approximate
    prefix = ('האם התכוונת לאחד מהפריטים הבאים?' if approximate else 'נמצאו כמה פריטים מתאימים:') if hebrew else ('Did you mean one of these records?' if approximate else 'Matching records:')
    suffix = 'בחרו מספר או ציינו את הפריט. הפרטים שכבר ביקשתם נשמרו.' if hebrew else 'Choose a number or identify the record. Your requested changes are retained.'
    return prefix + '\n' + '\n'.join(labels) + '\n' + suffix


def offer_vehicles(pending, rows, hebrew=True):
    if len(rows)>MAX_CHOICES:
        pending.pop('candidates',None)
        return 'ציינו את שם הרכב כדי לצמצם את הבחירה.' if hebrew else 'Specify a vehicle name to narrow the choice.'
    pending['candidates']=[{'handle':str(uuid4()),'fingerprint':fingerprint(row),
                            'label':' '.join(row[1].split())[:500],'kind':'vehicle'} for row in rows]
    heading='לאיזה רכב התכוונת?' if hebrew else 'Which vehicle do you mean?'
    return heading+'\n'+'\n'.join(str(i)+'. '+x['label'] for i,x in enumerate(pending['candidates'],1))


def choose(saved, message, handle=None):
    """No model-only choice. Accept an explicit ordinal or unique offered clock."""
    items = saved.get('candidates', [])
    if not items:
        if handle: raise ProposalError('INVALID_CONTINUATION', 422)
        return None
    text = normalized(message).strip(' .!?')
    ordinals = {'הראשונה':1, 'הראשון':1, 'first':1, 'the first':1,
                'השנייה':2, 'השניה':2, 'השני':2, 'second':2, 'the second':2,
                'השלישית':3, 'השלישי':3, 'third':3, 'הרביעית':4, 'fourth':4,
                'החמישית':5, 'fifth':5}
    text = re.sub(r'^(?:בחרתי|אני בוחר|אני בוחרת|choose|I choose)\s+', '', text, flags=re.I)
    index = int(text) if re.fullmatch(r'[1-5]', text) else ordinals.get(text)
    selected = items[index-1] if index and index <= len(items) else None
    if not index and re.fullmatch(r'(?:זאת|זו|ההזמנה|הטיפול|the one|the reservation) (?:של|at) .+', text):
        expression = re.split(r' (?:של|at) ', text, maxsplit=1)[1]
        try:
            clock = resolve_clock(expression).strftime('%H:%M')
            matches = [x for x in items if len(x['fingerprint'])>3 and x['fingerprint'][3][11:16] == clock]
        except TemporalClarification:
            # A periodless hour can only select within the offered set; if both
            # AM and PM occur, it remains ambiguous rather than guessing.
            from agent_time import HOURS
            hour = HOURS.get(expression)
            matches = [x for x in items if hour and len(x['fingerprint'])>3 and len(x['fingerprint'][3])>15
                       and int(x['fingerprint'][3][11:13]) % 12 == hour % 12]
        if len(matches) == 1: selected = matches[0]
    if handle and (not selected or selected['handle'] != handle):
        raise ProposalError('INVALID_CONTINUATION', 422)
    return selected


def distance(a, b, bound):
    if len(a)>64 or len(b)>64 or abs(len(a)-len(b))>bound: return bound+1
    previous = list(range(len(b)+1))
    for i, x in enumerate(a, 1):
        current = [i]
        for j, y in enumerate(b, 1):
            current.append(min(current[-1]+1, previous[j]+1, previous[j-1]+(x!=y)))
        if min(current)>bound: return bound+1
        previous = current
    return previous[-1]


def approximate(selector, label):
    wanted = [x for x in tokens(selector) if x not in GENERIC]
    actual = tokens(label)
    if not wanted or len(wanted)>16 or len(actual)>64: return False
    return all(any(word_equal(x,y) or (len(x)>=3 and distance(x,y,1 if len(x)<=5 else 2)<= (1 if len(x)<=5 else 2))
                   for y in actual) for x in wanted)


def approximate_source(message, claim):
    """Recover source typo, not a corrected new description or identity."""
    wanted=tokens(claim)
    def same_order(source):
        actual=tokens(source)
        return len(actual)==len(wanted) and all(word_equal(a,b) or
            (len(a)>=3 and distance(a,b,1 if len(a)<=5 else 2)<=(1 if len(a)<=5 else 2))
            for a,b in zip(actual,wanted))
    found = [s for s in spans(message) if same_order(s)]
    return found[0] if len(set(found)) == 1 else None
