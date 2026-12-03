"""Structured calendar arithmetic. No natural-language parsing or grounding."""
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo
from typing import Literal
from pydantic import BaseModel, ConfigDict, Field, model_validator
ZONE = ZoneInfo('Asia/Jerusalem')
class TemporalClarification(ValueError):
    def __init__(self, code='DATE_CLARIFICATION_REQUIRED'):
        self.code=code; super().__init__(code)
class CalendarInput(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    date: str | None = Field(default=None,description='YYYY-MM-DD, optional weekday; no offset_days, anchor or occurrence.')
    offset_days: int | None = Field(default=None,ge=-3660,le=3660,description='Requires anchor; no date or occurrence. Optional weekday checks result.')
    anchor: Literal['today','selected'] | None = None
    weekday: int | None = Field(default=None,ge=0,le=6,description='Monday=0..Sunday=6. Alone requires occurrence; never combine occurrence with date/offset_days.')
    occurrence: Literal['next','this_week','next_week'] | None = None
    @model_validator(mode='after')
    def shape(self):
        if self.date is not None:
            if self.offset_days is not None or self.anchor or self.occurrence:raise ValueError('CONFLICTING_DATE_FIELDS')
        elif self.offset_days is not None:
            if not self.anchor or self.occurrence:raise ValueError('DATE_ANCHOR_REQUIRED')
        elif self.weekday is None or self.occurrence is None or self.anchor:raise ValueError('DATE_REQUIRED')
        return self

def resolve_date(value, reference, selected=None):
    q=CalendarInput.model_validate(value)
    today=reference.astimezone(ZONE).date()
    if q.date is not None:
        result=date.fromisoformat(q.date)
        if result.isoformat()!=q.date:raise TemporalClarification('INVALID_DATE')
    elif q.offset_days is not None:
        if q.anchor=='selected' and selected is None:raise TemporalClarification('SELECT_TARGET_FIRST')
        result=(selected if q.anchor=='selected' else today)+timedelta(days=q.offset_days)
    else:
        if q.occurrence=='next':result=today+timedelta(days=(q.weekday-today.weekday())%7 or 7)
        else:
            sunday=today-timedelta(days=(today.weekday()+1)%7)
            result=sunday+timedelta(days=(q.weekday+1)%7+(7 if q.occurrence=='next_week' else 0))
    if q.weekday is not None and result.weekday()!=q.weekday:raise TemporalClarification('WEEKDAY_DATE_CONFLICT')
    return result

def wall_instant(day, clock):
    naive=datetime.combine(day,clock);options=set()
    for fold in (0,1):
        instant=naive.replace(tzinfo=ZONE,fold=fold).astimezone(timezone.utc)
        if instant.astimezone(ZONE).replace(tzinfo=None)==naive:options.add(instant)
    if len(options)!=1:raise TemporalClarification('NONEXISTENT_LOCAL_TIME' if not options else 'AMBIGUOUS_LOCAL_TIME')
    return next(iter(options))

def parse_clock(value):
    if not isinstance(value,str) or len(value)!=5:raise TemporalClarification('TIME_REQUIRED')
    parsed=time.fromisoformat(value)
    if parsed.isoformat(timespec='minutes')!=value:raise TemporalClarification('INVALID_TIME')
    return parsed

def display_day(day):
    return ('יום שני','יום שלישי','יום רביעי','יום חמישי','יום שישי','יום שבת','יום ראשון')[day.weekday()]+', '+day.strftime('%d/%m/%Y')
