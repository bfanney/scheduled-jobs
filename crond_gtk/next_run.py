"""Calculate the next matching minute for common Cronie schedules."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import calendar
import os
from pathlib import Path
import re
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


MACROS = {
    '@yearly': '0 0 1 1 *', '@annually': '0 0 1 1 *',
    '@monthly': '0 0 1 * *', '@weekly': '0 0 * * 0',
    '@daily': '0 0 * * *', '@midnight': '0 0 * * *',
    '@hourly': '0 * * * *',
}
MONTHS = {name.lower(): i for i, name in enumerate(calendar.month_abbr) if name}
WEEKDAYS = {name.lower(): (i + 1) % 7 for i, name in enumerate(calendar.day_abbr)}
TZ_LINE = re.compile(r'^\s*CRON_TZ\s*=\s*(.*?)\s*$')


def local_zone():
    """Use the system's named zone so daylight saving transitions remain correct."""
    name = os.environ.get('TZ')
    if not name:
        path = str(Path('/etc/localtime').resolve())
        if '/zoneinfo/' in path:
            name = path.split('/zoneinfo/', 1)[1]
    try:
        return ZoneInfo(name) if name else datetime.now().astimezone().tzinfo
    except (ZoneInfoNotFoundError, ValueError):
        return datetime.now().astimezone().tzinfo


def job_zone(source: str, line: int):
    """Return the zone active at a job's line, including earlier CRON_TZ entries."""
    name = None
    for text in source.splitlines()[:line]:
        match = TZ_LINE.match(text)
        if match:
            name = match.group(1).strip('"\'')
    if name:
        try:
            return ZoneInfo(name)
        except (ZoneInfoNotFoundError, ValueError):
            return None
    return local_zone()


def _field(expression: str, first: int, last: int, names: dict[str, int] | None = None) -> set[int] | None:
    names = names or {}

    def value(part: str) -> int | None:
        if part.lower() in names:
            return names[part.lower()]
        return int(part) if part.isascii() and part.isdigit() else None

    selected: set[int] = set()
    for item in expression.split(','):
        if item.count('/') > 1:
            return None
        base, slash, step_text = item.partition('/')
        step = value(step_text) if slash else 1
        if step is None or step < 1:
            return None
        if base == '*':
            start, end = first, last
        elif '-' in base:
            start_text, separator, end_text = base.partition('-')
            if not separator:
                return None
            start, end = value(start_text), value(end_text)
        else:
            start = end = value(base)
            if slash:
                return None
        if start is None or end is None or not first <= start <= end <= last:
            return None
        selected.update(range(start, end + 1, step))
    return selected or None


def next_run(schedule: str, now: datetime, zone=None) -> datetime | None:
    """Return the next matching instant, or None for unsupported expressions.

    Cronie matches day of month OR weekday when both fields are restricted.
    The result is a prediction; cron daemon availability is not known here.
    """
    if schedule.lower() == '@reboot':
        return None
    schedule = MACROS.get(schedule.lower(), schedule)
    parts = schedule.split()
    if len(parts) != 5:
        return None
    minute, hour, day, month, weekday = parts
    minutes = _field(minute, 0, 59)
    hours = _field(hour, 0, 23)
    days = _field(day, 1, 31)
    months = _field(month, 1, 12, MONTHS)
    weekdays = _field(weekday, 0, 7, WEEKDAYS)
    if any(field is None for field in (minutes, hours, days, months, weekdays)):
        return None
    weekdays = {value % 7 for value in weekdays}
    if now.tzinfo is None:
        raise ValueError('now must have a time zone')
    zone = zone or local_zone()
    local_now = now.astimezone(zone)
    start = local_now.date()
    # Eight years covers every possible leap-day occurrence.
    for offset in range(366 * 8):
        date = start + timedelta(days=offset)
        if date.month not in months:
            continue
        dom_match = date.day in days
        dow_match = (date.weekday() + 1) % 7 in weekdays
        if '*' not in day and '*' not in weekday:
            matches = dom_match or dow_match
        elif '*' not in day:
            matches = dom_match
        elif '*' not in weekday:
            matches = dow_match
        else:
            matches = True
        if not matches:
            continue
        best = None
        for h in sorted(hours):
            for m in sorted(minutes):
                naive = datetime(date.year, date.month, date.day, h, m)
                for fold in (0, 1):
                    candidate = naive.replace(tzinfo=zone, fold=fold)
                    # A round trip rejects local times skipped by a DST change.
                    instant = candidate.astimezone(timezone.utc)
                    if instant <= now.astimezone(timezone.utc):
                        continue
                    if instant.astimezone(zone).replace(tzinfo=None) == naive:
                        if best is None or instant < best.astimezone(timezone.utc):
                            best = candidate
        if best is not None:
            return best
    return None


def next_two_runs(schedule: str, now: datetime, zone=None) -> tuple[datetime | None, datetime | None]:
    """Return the next two matching instants in chronological order."""
    first = next_run(schedule, now, zone)
    return first, next_run(schedule, first, zone) if first else None
