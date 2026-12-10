"""Simple cron selections for the visual schedule helper.

Advanced expressions remain in the raw editor rather than being approximated.
"""
from __future__ import annotations

from .cron import CronError

CRON_ORDER = ('minutes', 'hours', 'days', 'months', 'weekdays')
OPTIONS = {
    'minutes': tuple(range(60)),
    'hours': tuple(range(24)),
    'days': tuple(range(1, 32)),
    'months': tuple(range(1, 13)),
    'weekdays': tuple(range(7)),
}
MONTH_NAMES = ('January', 'February', 'March', 'April', 'May', 'June',
               'July', 'August', 'September', 'October', 'November', 'December')
WEEKDAY_NAMES = ('Sunday', 'Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday')
NAMES = {
    'months': {name[:3].upper(): number for number, name in enumerate(MONTH_NAMES, 1)},
    'weekdays': {name[:3].upper(): number for number, name in enumerate(WEEKDAY_NAMES)},
}


def _number(value: str, key: str) -> int | None:
    number = NAMES.get(key, {}).get(value.upper())
    if number is None and value.isdecimal():
        number = int(value)
    if key == 'weekdays' and number == 7:
        number = 0
    return number if number in OPTIONS[key] else None


def _parse_field(value: str, key: str) -> set[int] | None:
    if value == '*':
        return set(OPTIONS[key])
    result: set[int] = set()
    for item in value.split(','):
        if '-' in item:
            endpoints = item.split('-')
            if len(endpoints) != 2:
                return None
            if key == 'weekdays' and endpoints[1].upper() in ('7', 'SUN'):
                start, end = _number(endpoints[0], key), 7
            else:
                start, end = (_number(part, key) for part in endpoints)
            if start is None or end is None or start > end:
                return None
            result.update(0 if key == 'weekdays' and value == 7 else value
                          for value in range(start, end + 1))
        else:
            number = _number(item, key)
            if number is None:
                return None
            result.add(number)
    return result or None


def parse_simple(schedule: str) -> dict[str, set[int]] | None:
    """Return selections only when every field has an exact visual equivalent."""
    fields = schedule.split()
    if len(fields) != 5:
        return None
    selected = {}
    for key, field in zip(CRON_ORDER, fields):
        values = _parse_field(field, key)
        if values is None:
            return None
        selected[key] = values
    return selected


def render_selected(selected: dict[str, set[int]]) -> str:
    fields = []
    for key in CRON_ORDER:
        values = selected[key]
        if not values:
            raise CronError(f'Choose at least one {key} value.')
        if values == set(OPTIONS[key]):
            fields.append('*')
        else:
            fields.append(','.join(str(value) for value in sorted(values)))
    return ' '.join(fields)
