"""Simple systemd calendar schedules for the timer editor's visual controls."""
from __future__ import annotations

from dataclasses import dataclass
import re

from .cron import CronError

FREQUENCIES = ('Hourly', 'Daily', 'Weekly', 'Monthly')
WEEKDAYS = ('Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun')


@dataclass(frozen=True)
class TimerSelection:
    frequency: str
    hour: int = 0
    minute: int = 0
    weekday: int = 0
    month_day: int = 1


def parse_simple_calendar(expression: str) -> TimerSelection | None:
    """Read only schedules the controls can represent without changing meaning."""
    value = expression.strip()
    aliases = {
        'hourly': TimerSelection('Hourly'),
        'daily': TimerSelection('Daily'),
        'weekly': TimerSelection('Weekly'),
        'monthly': TimerSelection('Monthly'),
    }
    if value in aliases:
        return aliases[value]
    patterns = (
        (r'\*-\*-\* \*:(\d{2}):00', 'Hourly'),
        (r'\*-\*-\* (\d{2}):(\d{2}):00', 'Daily'),
        (r'(Mon|Tue|Wed|Thu|Fri|Sat|Sun) \*-\*-\* (\d{2}):(\d{2}):00', 'Weekly'),
        (r'\*-\*-(\d{2}) (\d{2}):(\d{2}):00', 'Monthly'),
    )
    for pattern, frequency in patterns:
        match = re.fullmatch(pattern, value)
        if not match:
            continue
        fields = match.groups()
        if frequency == 'Hourly':
            selection = TimerSelection(frequency, minute=int(fields[0]))
        elif frequency == 'Daily':
            selection = TimerSelection(frequency, hour=int(fields[0]), minute=int(fields[1]))
        elif frequency == 'Weekly':
            selection = TimerSelection(frequency, hour=int(fields[1]), minute=int(fields[2]),
                                       weekday=WEEKDAYS.index(fields[0]))
        else:
            selection = TimerSelection(frequency, hour=int(fields[1]), minute=int(fields[2]),
                                       month_day=int(fields[0]))
        try:
            render_calendar(selection)
        except CronError:
            return None
        return selection
    return None


def render_calendar(selection: TimerSelection) -> str:
    if selection.frequency not in FREQUENCIES:
        raise CronError('Choose a timer frequency.')
    if not 0 <= selection.hour <= 23 or not 0 <= selection.minute <= 59:
        raise CronError('Choose a valid hour and minute.')
    if not 0 <= selection.weekday < len(WEEKDAYS):
        raise CronError('Choose a valid weekday.')
    if not 1 <= selection.month_day <= 31:
        raise CronError('Choose a valid day of month.')
    time = f'{selection.hour:02d}:{selection.minute:02d}:00'
    if selection.frequency == 'Hourly':
        return f'*-*-* *:{selection.minute:02d}:00'
    if selection.frequency == 'Daily':
        return f'*-*-* {time}'
    if selection.frequency == 'Weekly':
        return f'{WEEKDAYS[selection.weekday]} *-*-* {time}'
    return f'*-*-{selection.month_day:02d} {time}'
