"""Only the current user's timer units created by Scheduled Jobs."""
from __future__ import annotations

from dataclasses import dataclass
import json
import os
from pathlib import Path
import re
import subprocess
import uuid

from .cron import CronError, _atomic_write

PREFIX = 'scheduled-jobs-'
LEGACY_PREFIX = 'cron-jobs-'
PREFIXES = (PREFIX, LEGACY_PREFIX)
HEADERS = {PREFIX: 'Scheduled Jobs', LEGACY_PREFIX: 'Cron Jobs'}
UNIT_NAME = re.compile(r'^(?:scheduled-jobs|cron-jobs)-([0-9a-f-]{36})\.timer$')
PRESETS = {
    'Hourly': 'hourly',
    'Daily': 'daily',
    'Weekly': 'weekly',
    'Monthly': 'monthly',
}


def user_unit_dir() -> Path:
    configured = Path(os.environ.get('XDG_CONFIG_HOME', str(Path.home() / '.config')))
    if not configured.is_absolute():
        configured = Path.home() / '.config'
    return configured / 'systemd/user'


def _uuid(value: str) -> str:
    try:
        result = str(uuid.UUID(value))
    except (ValueError, AttributeError) as exc:
        raise CronError('Invalid timer identifier.') from exc
    if result != value:
        raise CronError('Invalid timer identifier.')
    return value


def unit_names(job_id: str, prefix: str = PREFIX) -> tuple[str, str]:
    _uuid(job_id)
    if prefix not in PREFIXES:
        raise CronError('Unknown app timer prefix.')
    return f'{prefix}{job_id}.timer', f'{prefix}{job_id}.service'


def _run(args: list[str]) -> subprocess.CompletedProcess:
    try:
        result = subprocess.run(args, capture_output=True, text=True, timeout=8)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise CronError(f'Could not run {args[0]}: {exc}') from exc
    if result.returncode:
        raise CronError(result.stderr.strip() or result.stdout.strip() or f'{args[0]} failed.')
    return result


def calendar(expression: str, count: int = 2) -> list[str]:
    expression = expression.strip()
    if not expression or '\n' in expression or '\r' in expression or len(expression) > 240:
        raise CronError('Enter one systemd calendar expression.')
    output = _run(['systemd-analyze', 'calendar', f'--iterations={count}', expression]).stdout
    dates = []
    for line in output.splitlines():
        if line.strip().startswith(('Next elapse:', 'Iteration #', 'Iter. #')) and ':' in line:
            dates.append(line.split(':', 1)[1].strip())
    return dates


def _quoted(value: str) -> str:
    # systemd ExecStart has its own quoting rules, not shell quoting.
    return '"' + value.replace('\\', '\\\\').replace('"', '\\"').replace('%', '%%') + '"'


def render_units(job_id: str, revision: str, schedule: str, persistent: bool,
                 runner_path: str, prefix: str = PREFIX) -> tuple[str, str]:
    _uuid(job_id)
    _uuid(revision)
    unit_names(job_id, prefix)
    if not Path(runner_path).is_absolute() or any(c in runner_path for c in '\n\r'):
        raise CronError('The scheduled runner needs an absolute path.')
    if not schedule or any(c in schedule for c in '\n\r'):
        raise CronError('Enter one systemd calendar expression.')
    name = HEADERS[prefix]
    marker = f'# Managed by {name}: {job_id} {revision}\n'
    service = (marker + '[Unit]\nDescription=' + name + ' task ' + job_id + '\n\n'
               '[Service]\nType=oneshot\nExecStart=' + _quoted(runner_path) +
               f' --id {job_id} --revision {revision}\n')
    timer = (marker + '[Unit]\nDescription=' + name + ' timer ' + job_id + '\n\n'
             '[Timer]\nOnCalendar=' + schedule + '\nPersistent=' +
             ('true' if persistent else 'false') + '\nUnit=' + prefix + job_id +
             '.service\n\n[Install]\nWantedBy=timers.target\n')
    return service, timer


@dataclass(frozen=True)
class TimerJob:
    schedule: str
    enabled: bool
    managed_id: str
    revision: str
    persistent: bool
    original_service: str
    original_timer: str
    state_error: str | None = None
    active: bool | None = None
    prefix: str = PREFIX

    @property
    def identity(self) -> str:
        return self.managed_id


def _field(text: str, name: str) -> str:
    match = re.search(r'^' + re.escape(name) + r'=(.*)$', text, re.M)
    if not match:
        raise CronError(f'App timer is missing {name}.')
    return match.group(1)


class UserTimerStore:
    def __init__(self, directory: Path | None = None):
        self.directory = directory or user_unit_dir()

    def _paths(self, job_id: str, prefix: str = PREFIX) -> tuple[Path, Path]:
        timer_name, service_name = unit_names(job_id, prefix)
        return self.directory / timer_name, self.directory / service_name

    def _ctl(self, *args: str) -> str:
        return _run(['systemctl', '--user', *args]).stdout

    def _snapshot(self, job_id: str, prefix: str = PREFIX) -> tuple[str | None, str | None]:
        timer, service = self._paths(job_id, prefix)
        if timer.is_symlink() or service.is_symlink():
            raise CronError('App timer files cannot be symbolic links.')
        return (timer.read_text() if timer.exists() else None,
                service.read_text() if service.exists() else None)

    def _owned(self, job_id: str, timer: str, service: str, prefix: str = PREFIX) -> str:
        header = re.compile(r'^# Managed by ' + re.escape(HEADERS[prefix]) +
                            r': ([0-9a-f-]{36}) ([0-9a-f-]{36})$')
        headers = [header.fullmatch(value.splitlines()[0]) if value.splitlines() else None
                   for value in (timer, service)]
        if not all(headers) or any(match.group(1) != job_id for match in headers):
            raise CronError('The unit files are not a matching Scheduled Jobs timer.')
        if headers[0].group(2) != headers[1].group(2):
            raise CronError('The timer and service revisions differ.')
        revision = _uuid(headers[0].group(2))
        expected_service = f'{prefix}{job_id}.service'
        if _field(timer, 'Unit') != expected_service:
            raise CronError('The timer targets a different service.')
        line = _field(service, 'ExecStart')
        suffix = f' --id {job_id} --revision {revision}'
        if not line.endswith(suffix):
            raise CronError('The service command differs from an app-created unit.')
        try:
            runner_path = json.loads(line[:-len(suffix)]).replace('%%', '%')
        except (ValueError, TypeError) as exc:
            raise CronError('The service command cannot be read safely.') from exc
        persistent = _field(timer, 'Persistent').lower() == 'true'
        generated_service, generated_timer = render_units(
            job_id, revision, _field(timer, 'OnCalendar'), persistent, runner_path, prefix)
        if service != generated_service or timer != generated_timer:
            raise CronError('This unit differs from the files created by Scheduled Jobs.')
        return revision

    def _enabled(self, job_id: str, prefix: str = PREFIX) -> tuple[bool, str | None]:
        timer_name, _ = unit_names(job_id, prefix)
        try:
            result = subprocess.run(['systemctl', '--user', 'is-enabled', timer_name],
                                    capture_output=True, text=True, timeout=8)
        except (OSError, subprocess.TimeoutExpired) as exc:
            return False, str(exc)
        state = result.stdout.strip()
        if state in {'enabled', 'enabled-runtime'}:
            return True, None
        if state in {'disabled', 'masked', 'static', 'indirect', 'generated', 'linked'}:
            return False, None
        return False, result.stderr.strip() or 'Could not determine whether this timer is enabled.'

    def _active(self, job_id: str, prefix: str = PREFIX) -> tuple[bool | None, str | None]:
        timer_name, _ = unit_names(job_id, prefix)
        try:
            result = subprocess.run(['systemctl', '--user', 'is-active', timer_name],
                                    capture_output=True, text=True, timeout=8)
        except (OSError, subprocess.TimeoutExpired) as exc:
            return None, str(exc)
        state = result.stdout.strip()
        if state == 'active':
            return True, None
        if state in {'inactive', 'failed', 'deactivating', 'activating'}:
            return False, None
        return None, result.stderr.strip() or 'Could not determine whether this timer is active.'

    def read(self) -> tuple[list[TimerJob], list[str]]:
        jobs, issues = [], []
        if not self.directory.exists():
            return jobs, issues
        for prefix in PREFIXES:
            for path in sorted(self.directory.glob(prefix + '*.service')):
                match = re.fullmatch(re.escape(prefix) + r'([0-9a-f-]{36})\.service', path.name)
                if match and not (self.directory / f'{prefix}{match.group(1)}.timer').exists():
                    issues.append(f'{path.name}: The paired timer file is missing.')
            for path in sorted(self.directory.glob(prefix + '*.timer')):
                match = UNIT_NAME.fullmatch(path.name)
                if not match:
                    continue
                job_id = match.group(1)
                try:
                    _uuid(job_id)
                    timer, service = self._snapshot(job_id, prefix)
                    if timer is None or service is None:
                        raise CronError('The paired service file is missing.')
                    revision = self._owned(job_id, timer, service, prefix)
                    persistent = _field(timer, 'Persistent').lower() == 'true'
                    enabled, state_error = self._enabled(job_id, prefix)
                    active, active_error = self._active(job_id, prefix)
                    state_error = state_error or active_error
                    jobs.append(TimerJob(_field(timer, 'OnCalendar'), enabled,
                                         job_id, revision, persistent, service, timer,
                                         state_error, active, prefix))
                    if state_error:
                        issues.append(f'{path.name}: {state_error}')
                    elif enabled and not active:
                        issues.append(f'{path.name}: Enabled but not active. Run systemctl --user start {path.name}.')
                except (CronError, OSError) as exc:
                    issues.append(f'{path.name}: {exc}')
        return jobs, issues

    def assert_current(self, job: TimerJob) -> None:
        if job.state_error:
            raise CronError('Cannot determine this timer’s state. Resolve the user manager error and reload.')
        current_timer, current_service = self._snapshot(job.managed_id, job.prefix)
        if current_timer != job.original_timer or current_service != job.original_service:
            raise CronError('This systemd user timer changed outside Scheduled Jobs. Reload before editing.')
        enabled, state_error = self._enabled(job.managed_id, job.prefix)
        if state_error or enabled != job.enabled:
            raise CronError('This timer’s enabled state changed. Reload before editing.')

    def _write(self, job_id: str, timer: str | None, service: str | None,
               prefix: str = PREFIX) -> None:
        timer_path, service_path = self._paths(job_id, prefix)
        self.directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        for path, value in ((service_path, service), (timer_path, timer)):
            if value is None:
                path.unlink(missing_ok=True)
            else:
                _atomic_write(path, value)
        self._ctl('daemon-reload')

    def set_enabled(self, job: TimerJob, enabled: bool) -> None:
        self.assert_current(job)
        timer_name, _ = unit_names(job.managed_id, job.prefix)
        self._ctl('enable' if enabled else 'disable', '--now', timer_name)

    def save(self, job_id: str, revision: str, schedule: str, persistent: bool,
             enabled: bool, runner_path: str, previous: TimerJob | None = None) -> None:
        calendar(schedule)
        prefix = previous.prefix if previous else PREFIX
        timer_name, _ = unit_names(job_id, prefix)
        old_timer, old_service = self._snapshot(job_id, prefix)
        if previous:
            self.assert_current(previous)
        elif any(any(item is not None for item in self._snapshot(job_id, candidate))
                 for candidate in PREFIXES):
            raise CronError('An app-named timer already exists. No files were changed.')
        new_service, new_timer = render_units(job_id, revision, schedule, persistent, runner_path, prefix)
        old_enabled = previous.enabled if previous else False
        try:
            if previous and previous.enabled:
                self._ctl('disable', '--now', timer_name)
            self._write(job_id, new_timer, new_service, prefix)
            if enabled:
                self._ctl('enable', '--now', timer_name)
        except (CronError, OSError) as exc:
            try:
                self._ctl('disable', '--now', timer_name)
                self._write(job_id, old_timer, old_service, prefix)
                if old_enabled:
                    self._ctl('enable', '--now', timer_name)
            except (CronError, OSError) as rollback:
                raise CronError(f'{exc} Recovery also failed: {rollback}') from exc
            raise

    def delete(self, job: TimerJob) -> None:
        self.assert_current(job)
        timer_name, _ = unit_names(job.managed_id, job.prefix)
        try:
            self._ctl('disable', '--now', timer_name)
            try:
                self._ctl('clean', '--what=state', timer_name)
            except CronError:
                pass  # A missing timestamp must not prevent removing the timer.
            self._write(job.managed_id, None, None, job.prefix)
        except (CronError, OSError) as exc:
            try:
                self._write(job.managed_id, job.original_timer, job.original_service, job.prefix)
                if job.enabled:
                    self._ctl('enable', '--now', timer_name)
            except (CronError, OSError) as rollback:
                raise CronError(f'{exc} Recovery also failed: {rollback}') from exc
            raise
