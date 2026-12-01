"""Scoped calendar clarification evidence, not model conversation authority."""
import re
from datetime import datetime, date
from agent_time import resolve, TemporalClarification, WEEKDAYS, weekday_name
from agent_evidence import spans

TEMPORAL_FIELDS = frozenset(('date_expression','target_date_expression','end_date_expression'))


def state(tools, action, error):
    return {'action':action,'user_id':tools.user.user_id,'family_id':tools.user.family_id,
            'reference_at':tools.reference.isoformat(),'alternatives':getattr(error,'alternatives',[]),
            'code':error.code}


def reference(tools, action, saved):
    evidence=saved.get('calendar_conflict',{})
    try:
        ref=datetime.fromisoformat(evidence['reference_at'])
        age=(tools.reference-ref).total_seconds()
        if (evidence['action']!=action or saved.get('action')!=action
                or evidence['user_id']!=tools.user.user_id or evidence['family_id']!=tools.user.family_id
                or not 0<=age<=600):
            return None
        return ref
    except (KeyError,TypeError,ValueError):
        return None


def choice(tools, saved, ref):
    """Derive one date from actual user text. Weekday-only selects an offered date.

    Inference is limited to explicit choice language or a date-only reply. A
    model's continuation flag cannot turn unrelated prose into a date choice.
    """
    text=tools.message
    choices={}
    recognized=[]
    offered=saved['calendar_conflict'].get('alternatives',[])
    for span in spans(text):
        try:
            day=resolve(text,ref,day=span)['date']
            weekday=weekday_name(span)
            if weekday in WEEKDAYS:
                candidates=[d for d in offered if date.fromisoformat(d).weekday()==WEEKDAYS[weekday]]
                if len(candidates)==1: day=candidates[0]
            choices[day]=span
            recognized.append(span)
        except (TemporalClarification,ValueError):
            pass
    if len(choices)!=1:
        return None
    remaining=text
    for span in sorted(recognized,key=len,reverse=True): remaining=remaining.replace(span,' ')
    explicit=re.match(r'^\s*(?:בחרתי|אבחר|אני בוחר|התכוונתי|התאריך הוא|I choose|I meant|choose)\b',text,re.I)
    if not explicit and remaining.strip(' ,.!?:'):
        return None
    return next(iter(choices))
