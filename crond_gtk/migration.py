"""Move app-managed jobs between the current user's schedulers."""
from __future__ import annotations

from dataclasses import replace
import re
import shlex
import uuid

from .cron import CronError, Job, append_line, parse, render, replace_line, validate_schedule
from .systemd_user import TimerJob, UserTimerStore, calendar
from . import runner


def cron_to_calendar(schedule: str) -> str | None:
    macros = {'@hourly': 'hourly', '@daily': 'daily', '@monthly': 'monthly',
              '@weekly': 'Sun *-*-* 00:00:00', '@yearly': 'yearly',
              '@annually': 'yearly', '@midnight': 'daily'}
    if schedule.lower() in macros:
        return macros[schedule.lower()]
    parts = schedule.split()
    if len(parts) != 5:
        return None
    minute, hour, day, month, weekday = parts
    if not (minute.isdecimal() and hour.isdecimal()):
        return None
    if not (0 <= int(minute) <= 59 and 0 <= int(hour) <= 23):
        return None
    time = f'{int(hour):02d}:{int(minute):02d}:00'
    if (day, month, weekday) == ('*', '*', '*'):
        return f'*-*-* {time}'
    if day == month == '*' and weekday in {'0', '1', '2', '3', '4', '5', '6', '7'}:
        day_name = ('Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun')[int(weekday)]
        return f'{day_name} *-*-* {time}'
    if month == weekday == '*' and day.isdecimal() and 1 <= int(day) <= 28:
        return f'*-*-{int(day):02d} {time}'
    return None


def calendar_to_cron(schedule: str) -> str | None:
    aliases = {'hourly': '0 * * * *', 'daily': '0 0 * * *',
               'weekly': '0 0 * * 1', 'monthly': '0 0 1 * *',
               'yearly': '0 0 1 1 *'}
    if schedule.lower() in aliases:
        return aliases[schedule.lower()]
    match = re.fullmatch(r'\*-\*-\* (\d\d):(\d\d):00', schedule)
    if match:
        return f'{int(match[2])} {int(match[1])} * * *'
    match = re.fullmatch(r'(Sun|Mon|Tue|Wed|Thu|Fri|Sat) \*-\*-\* (\d\d):(\d\d):00', schedule)
    if match:
        weekday = {'Sun': 0, 'Mon': 1, 'Tue': 2, 'Wed': 3, 'Thu': 4, 'Fri': 5, 'Sat': 6}[match[1]]
        return f'{int(match[3])} {int(match[2])} * * {weekday}'
    match = re.fullmatch(r'\*-\*-(\d\d) (\d\d):(\d\d):00', schedule)
    if match and 1 <= int(match[1]) <= 28:
        return f'{int(match[3])} {int(match[2])} {int(match[1])} * *'
    return None


def _runner_line(job_id: str, revision: str, runner_path: str) -> str:
    return f'{shlex.quote(runner_path)} --id {job_id} --revision {revision}'


def _recover_cron(store, expected: str, original: str, failures: list[str]) -> None:
    try:
        store.save(expected, original, runner.state_dir())
    except (CronError, OSError) as exc:
        failures.append(f'Cron recovery failed: {exc}')


def move_cron_to_timer(cron_store, timer_store: UserTimerStore, source: str, job: Job,
                       schedule: str, persistent: bool, runner_path: str) -> None:
    if not job.managed_id:
        raise CronError('Adopt this cron job before moving it.')
    calendar(schedule)
    spec = runner.load_spec(job.managed_id, job.revision)
    existing_timer, existing_service = timer_store._snapshot(job.managed_id)
    if existing_timer is not None or existing_service is not None:
        raise CronError('A timer with this job ID already exists. No move was started.')
    revision = job.revision or str(uuid.uuid4())
    new_spec = job.revision is None
    if new_spec:
        runner.save_spec(job.managed_id, spec, revision)
    paused = replace_line(source, job.line, render(job.schedule, job.command, False, job.managed_id))
    removed = replace_line(paused, job.line, None)
    try:
        cron_store.save(source, paused, runner.state_dir())
    except Exception:
        if new_spec:
            runner.delete_spec(job.managed_id, revision)
        raise
    created = False
    try:
        timer_store.save(job.managed_id, revision, schedule, persistent,
                         job.enabled, runner_path)
        created = True
        cron_store.save(paused, removed, runner.state_dir())
    except (CronError, OSError) as exc:
        failures = []
        try:
            remaining_timer, remaining_service = timer_store._snapshot(job.managed_id)
            if remaining_timer is not None or remaining_service is not None:
                if created:
                    jobs, _ = timer_store.read()
                    target = next((item for item in jobs if item.managed_id == job.managed_id), None)
                    if target:
                        timer_store.delete(target)
                    else:
                        raise CronError('Could not identify the new timer for recovery.')
                else:
                    timer_store._ctl('disable', '--now', timer_store._paths(job.managed_id)[0].name)
                    timer_store._write(job.managed_id, None, None)
        except (CronError, OSError) as cleanup:
            failures.append(f'Timer recovery failed: {cleanup}; the cron job remains disabled')
        if not failures:
            _recover_cron(cron_store, paused, source, failures)
        if new_spec and not failures:
            runner.delete_spec(job.managed_id, revision)
        detail = f' {"; ".join(failures)}' if failures else ''
        raise CronError(f'Move to systemd user timer failed: {exc}.{detail}') from exc


def move_timer_to_cron(cron_store, timer_store: UserTimerStore, source: str,
                       job: TimerJob, schedule: str, runner_path: str) -> None:
    schedule = validate_schedule(schedule)
    runner.load_spec(job.managed_id, job.revision)
    if any(item.managed_id == job.managed_id for item in parse(source)):
        raise CronError('A cron job with this ID already exists. No move was started.')
    line = render(schedule, _runner_line(job.managed_id, job.revision, runner_path),
                  job.enabled, job.managed_id)
    updated = append_line(source, line)
    timer_store.set_enabled(job, False)
    paused_job = replace(job, enabled=False)
    added = False
    try:
        cron_store.save(source, updated, runner.state_dir())
        added = True
        timer_store.delete(paused_job)
    except (CronError, OSError) as exc:
        failures = []
        if added:
            _recover_cron(cron_store, updated, source, failures)
        if not failures:
            try:
                timer_store.set_enabled(paused_job, job.enabled)
            except (CronError, OSError) as restore:
                failures.append(f'Timer recovery failed: {restore}')
        else:
            failures.append('The timer remains disabled to avoid two enabled schedules')
        detail = f' {"; ".join(failures)}' if failures else ''
        raise CronError(f'Move to cron failed: {exc}.{detail}') from exc
