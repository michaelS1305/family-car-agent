"""Israeli plate syntax only; no registration/ownership lookup."""
import re


def normalize(value):
    if not isinstance(value, str) or re.fullmatch(r'[0-9 -]*', value) is None:
        raise ValueError('INVALID_VEHICLE_LICENSE_PLATE')
    raw = value.replace(' ', '').replace('-', '')
    if re.fullmatch(r'[0-9]{7,8}', raw) is None:
        raise ValueError('INVALID_VEHICLE_LICENSE_PLATE')
    return raw


def display(value):
    # Do not invent or truncate legacy values while a deployment is in progress.
    if value is None:
        return None
    try:
        raw = normalize(value)
    except ValueError:
        return value
    return (raw[:2] + '-' + raw[2:5] + '-' + raw[5:] if len(raw) == 7
            else raw[:3] + '-' + raw[3:5] + '-' + raw[5:])
