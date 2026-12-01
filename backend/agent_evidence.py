"""Bounded, deterministic verification of model representations against source.

Returns original source spans, never model-authored replacements. Identity and
permission resolution remain in the transaction-bound business workflow.
"""
import re
from agent_time import normalized, resolve, resolve_business_time, TemporalClarification


def tokens(value):
    return re.findall(r'\w+', normalized(value))


def word_equal(left, right):
    # A single definite article is accepted only relative to an actual other
    # spelling, not by stripping every Hebrew word beginning with he.
    return left == right or any(left == prefix + right or right == prefix + left
                                for prefix in ('ה','ל','ב'))


def selector_span(message, value):
    wanted = tokens(value)
    found = list(re.finditer(r'\w+', message))
    if not wanted or len(wanted) > 32:
        return None
    for i in range(len(found) - len(wanted) + 1):
        part = found[i:i + len(wanted)]
        if all(word_equal(a, normalized(b[0])) for a, b in zip(wanted, part)):
            return message[part[0].start():part[-1].end()]
    return None


def spans(message):
    # No unbounded extraction or fuzzy search. Longer unsupported expressions
    # produce explicit failure rather than an incomplete business decision.
    parts = list(re.finditer(r'\S+', message))
    if len(parts) > 128:
        return
    for i in range(len(parts)):
        for n in range(1, min(12, len(parts)-i)+1):
            yield message[parts[i].start():parts[i+n-1].end()].strip(',.!?')


def date_span(message, value, reference):
    try:
        expected = resolve(message + '\n' + value, reference, day=value)['date']
    except TemporalClarification:
        return None
    matches = []
    for source in spans(message):
        try:
            if resolve(message, reference, day=source)['date'] == expected:
                matches.append(source)
        except TemporalClarification:
            pass
    return max(matches, key=len) if matches else None


def time_span(message, value, reference):
    # Compare clocks using one fixed local day, without accepting the model's
    # date as evidence. The final workflow revalidates DST on the real day.
    retained = {'date': reference.astimezone(__import__('agent_time').ZONE).date().isoformat()}
    try:
        expected = resolve_business_time(value, reference, time_expression=value, retained=retained)
    except TemporalClarification:
        return None
    choices = {}
    for source in spans(message):
        try:
            actual = resolve_business_time(message, reference, time_expression=source, retained=retained)
            key = (actual['start_time'], actual['end_time'])
            choices.setdefault(key, []).append(source)
        except TemporalClarification:
            pass
    key = (expected['start_time'], expected['end_time'])
    # Multiple independently parsed, conflicting intervals require clarification.
    if len(choices) != 1 or key not in choices:
        return None
    return max(choices[key], key=len)


GENERIC = frozenset(('טיפול','הטיפול','הזמנה','ההזמנה','רכב','הרכב','של','שלי','את',
                     'the','my','reservation','maintenance','car','vehicle','it'))


def matches(selector, label):
    selected = [w for w in tokens(selector) if w not in GENERIC]
    actual = tokens(label)
    return all(any(word_equal(w, candidate) for candidate in actual) for w in selected)


def generic_vehicle(message):
    # Only an explicit generic slot followed by a temporal clause/end. A phrase
    # such as "הרכב מאזדה" is not permission to substitute the sole Hyundai.
    return bool(re.search(r'(?<!\w)(?:ה?רכב|my car|the car|the vehicle)(?=\s+(?:ל?מחר|היום|בתאריך|בין|לשעה|לשעתיים|tomorrow|today|on|between)\b|\s*$)', normalized(message)))
