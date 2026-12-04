"""Deterministic possession analytics. These are sessions, never driving/trips."""
from collections import defaultdict
import time as monotonic_time
from datetime import datetime, time, timedelta
from agent_time import ZONE, wall_instant


def validate_horizon(start, end, *, days=None):
    if start.utcoffset() is None or end.utcoffset() is None or start >= end:
        raise ValueError('INVALID_INTERVAL')
    if days is not None:
        if end - start > timedelta(days=days): raise ValueError('SEARCH_RANGE_EXCEEDED')
    else:
        local = start.astimezone(ZONE)
        try: anniversary = local.replace(year=local.year+1)
        except ValueError: anniversary = local.replace(year=local.year+1, day=28)
        if end > anniversary: raise ValueError('ANALYTICS_RANGE_EXCEEDED')


def bucket_start(day, bucket):
    if bucket == 'week': return day - timedelta(days=(day.weekday()+1) % 7)
    if bucket == 'month': return day.replace(day=1)
    return day


def next_bucket(day, bucket):
    if bucket == 'week': return day+timedelta(days=7)
    if bucket == 'month': return (day.replace(day=28)+timedelta(days=4)).replace(day=1)
    return day+timedelta(days=1)


class AnalyticsLimit(ValueError):
    code = 'COMPLETE_DATASET_LIMIT_EXCEEDED'


class ProcessingBudget:
    """Whole read-operation wall-clock budget; SQL statement timeout is separate."""
    def __init__(self):
        self.deadline = monotonic_time.monotonic() + 3

    def check(self):
        if monotonic_time.monotonic() >= self.deadline:
            raise AnalyticsLimit()


def summarize(rows, start, end, as_of, group_by='member', bucket=None, *, budget=None):
    validate_horizon(start,end)
    budget = budget or ProcessingBudget()
    budget.check()
    groups = {}
    incomplete = 0
    def item(key, label, period):
        budget.check()
        if (key,period) not in groups and len(groups) >= 500: raise AnalyticsLimit()
        return groups.setdefault((key,period), {'ref':key,'name':label,'period':period,
            'usage_count':0,'completed_count':0,'completed_duration_seconds':0,
            'possession_seconds':0,'open_count':0,'provisional_seconds':0,'closure_reasons':{}})
    for index,row in enumerate(rows):
        budget.check()
        if index>=50000: raise AnalyticsLimit()
        began, ended = row['started_at'], row['ended_at']
        if not began or began.utcoffset() is None or (ended and (ended.utcoffset() is None or ended < began)):
            incomplete += 1
            continue
        key = str(row[group_by+'_ref']); label = row[group_by+'_name']
        effective_end = ended if ended else as_of
        if effective_end < began:
            incomplete += 1
            continue
        periods = [None]
        if bucket:
            periods = []
            day = bucket_start(start.astimezone(ZONE).date(),bucket)
            while wall_instant(day,time()) < end:
                budget.check()
                periods.append(day)
                day = next_bucket(day,bucket)
        for period in periods:
            budget.check()
            low = max(start,wall_instant(period,time())) if period else start
            high = min(end,wall_instant(next_bucket(period,bucket),time())) if period else end
            started_here = low <= began < high
            overlap = max(0,(min(effective_end,high)-max(began,low)).total_seconds())
            if not started_here and not overlap: continue
            out = item(key,label,period.isoformat() if period else None)
            if started_here:
                out['usage_count'] += 1
                if ended:
                    out['completed_count'] += 1
                    out['completed_duration_seconds'] += (ended-began).total_seconds()
            if ended:
                out['possession_seconds'] += overlap
                reason = row.get('end_reason') or 'unknown'
                out['closure_reasons'][reason] = out['closure_reasons'].get(reason,0)+1
            else:
                out['open_count'] += 1
                out['provisional_seconds'] += overlap
    if len(groups)>500: raise AnalyticsLimit()
    results = list(groups.values())
    for out in results:
        budget.check()
        count = out['completed_count']
        out['average_completed_seconds'] = out.pop('completed_duration_seconds')/count if count else None
    for period in {out['period'] for out in results}:
        budget.check()
        selected = [out for out in results if out['period']==period]
        for metric in ('usage_count','possession_seconds'):
            values = sorted({out[metric] for out in selected},reverse=True)
            for out in selected:
                budget.check()
                out[metric+'_rank'] = values.index(out[metric])+1
    result = {'items':sorted(results,key=lambda out:(out['period'] or '',out['ref'])),
            'as_of':as_of.isoformat(),'complete':incomplete==0,'invalid_sessions':incomplete,
            'measure':'recorded_possession_not_driving',
            'coverage':'Retained recorded sessions only; deleted or missing evidence cannot be reconstructed.'}
    budget.check()
    return result


def free_slots(start,end,intervals,duration, *, budget=None):
    budget = budget or ProcessingBudget()
    budget.check()
    validate_horizon(start,end,days=30)
    if duration <= timedelta() or duration > end-start: raise ValueError('INVALID_DURATION')
    occupied = []
    for index,(a,b) in enumerate(intervals):
        budget.check()
        if index >= 50000: raise AnalyticsLimit()
        if a < end and b > start: occupied.append((max(start,a),min(end,b)))
    occupied.sort()
    budget.check()
    free=[]; position=start
    for a,b in occupied:
        budget.check()
        if a > position and a-position >= duration: free.append((position,a))
        position=max(position,b)
    if end-position >= duration: free.append((position,end))
    budget.check()
    return free
