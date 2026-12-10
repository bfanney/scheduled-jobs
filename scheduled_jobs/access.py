"""Actionable checks for host services needed by Scheduled Jobs."""
from __future__ import annotations

from dataclasses import dataclass
import os
from pathlib import Path
import shlex
import shutil
import subprocess

from .systemd_user import user_unit_dir


@dataclass(frozen=True)
class AccessIssue:
    title: str
    guidance: str


def inspect(runner_path: str, crontab_error: str | None = None) -> list[AccessIssue]:
    issues = []
    sandboxed = os.path.exists('/.flatpak-info')
    if sandboxed:
        issues.append(AccessIssue(
            'Host integration is unavailable',
            'This Flatpak build cannot manage the host crontab or install a host runner. '
            'Install the native Scheduled Jobs RPM to manage scheduled jobs. A filesystem or '
            'D-Bus permission override alone will not make this build work.',
        ))
    elif crontab_error:
        lower = crontab_error.lower()
        if 'not found' in lower or 'no such file' in lower:
            action = 'Install cronie, then reopen Scheduled Jobs.'
        elif any(word in lower for word in ('permission', 'pam', 'not allowed', 'denied')):
            action = ('Your account cannot use crontab. Ask your system administrator to '
                      'check cron access and PAM policy, then verify `crontab -l` in a terminal.')
        else:
            action = 'Run `crontab -l` in a terminal to check cron access, then reload Scheduled Jobs.'
        issues.append(AccessIssue('Cannot access your crontab', f'{action}\n\nError: {crontab_error}'))
    elif shutil.which('crontab') is None:
        issues.append(AccessIssue('crontab is missing', 'Install cronie, then reopen Scheduled Jobs.'))

    if not sandboxed and (not Path(runner_path).is_file() or not os.access(runner_path, os.X_OK)):
        appimage = os.environ.get('APPIMAGE')
        guidance = (f'Run `{shlex.quote(appimage)} --install`, then click Try again. '
                    'Keep the installed AppImage at its fixed path so scheduled jobs can run.'
                    if appimage else
                    f'Scheduled Jobs cannot run newly created or adopted jobs on a schedule because '
                    f'{runner_path} is missing or not executable. Reinstall Scheduled Jobs with the '
                    'RPM or run ./install.sh from its source directory. Existing unmodified cron '
                    'entries are unaffected.')
        issues.append(AccessIssue(
            'Scheduled logging runner is missing',
            guidance,
        ))
    service_issue = inspect_crond(sandboxed)
    if service_issue:
        issues.append(service_issue)
    return issues


def inspect_crond(sandboxed: bool = False) -> AccessIssue | None:
    """Check the host's cronie unit without changing system state."""
    if sandboxed and shutil.which('flatpak-spawn') is None:
        return AccessIssue(
            'Cannot verify host crond',
            'This Flatpak cannot query host services. On the host, run '
            '`systemctl is-enabled crond.service` and `systemctl is-active crond.service`.',
        )
    if not sandboxed and shutil.which('systemctl') is None:
        return AccessIssue(
            'Cannot verify crond',
            'systemctl is unavailable. Check whether your system runs crond using its '
            'service manager; Scheduled Jobs cannot confirm that scheduled jobs will run.',
        )
    try:
        command = (['flatpak-spawn', '--host'] if sandboxed else []) + [
            'systemctl', 'show', 'crond.service', '--property=LoadState',
            '--property=UnitFileState', '--property=ActiveState',
        ]
        result = subprocess.run(
            command,
            capture_output=True, text=True, timeout=3,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return AccessIssue('Cannot verify crond', f'Could not query the system service: {exc}')
    if result.returncode:
        detail = result.stderr.strip() or 'systemctl returned an error.'
        return AccessIssue(
            'Cannot verify host crond' if sandboxed else 'Cannot verify crond',
            f'Check `systemctl status crond.service` in a host terminal. '
            f'Flatpak users may need host-spawn permission.\n\nError: {detail}' if sandboxed else
            f'Check `systemctl status crond.service` in a host terminal.\n\nError: {detail}',
        )
    state = dict(line.split('=', 1) for line in result.stdout.splitlines() if '=' in line)
    if state.get('LoadState') == 'not-found':
        return AccessIssue(
            'crond is not installed',
            'Install cronie (`sudo dnf install cronie` on Fedora), then enable and start '
            'the service with `sudo systemctl enable --now crond.service`.',
        )
    if state.get('UnitFileState') == 'masked':
        return AccessIssue(
            'crond is masked',
            'Ask your system administrator why crond is masked before changing it. '
            'Scheduled jobs will not run while the service is masked.',
        )
    if state.get('UnitFileState') == 'disabled':
        return AccessIssue(
            'crond is not enabled',
            'Run `sudo systemctl enable --now crond.service` on the host so scheduled '
            'jobs can run after a restart.',
        )
    if state.get('ActiveState') in {'inactive', 'failed'}:
        return AccessIssue(
            'crond is not running',
            'Check `systemctl status crond.service`, then run '
            '`sudo systemctl start crond.service` on the host if appropriate.',
        )
    if not state.get('UnitFileState') or not state.get('ActiveState'):
        return AccessIssue(
            'Cannot verify crond',
            'systemctl did not report the service state. Check '
            '`systemctl status crond.service` on the host.',
        )
    return None


def inspect_user_systemd(runner_path: str) -> list[AccessIssue]:
    """Check only the current user's service manager, independently of cron."""
    issues = []
    if os.path.exists('/.flatpak-info'):
        return [AccessIssue('Systemd user timers unavailable',
                            'Install the native Scheduled Jobs RPM or use the source installer. '
                            'This Flatpak cannot install host user units.')]
    if not Path(runner_path).is_file() or not os.access(runner_path, os.X_OK):
        appimage = os.environ.get('APPIMAGE')
        issues.append(AccessIssue('Scheduled logging runner is missing',
                                  (f'Run `{shlex.quote(appimage)} --install`, then click Try again.'
                                   if appimage else
                                   f'Reinstall Scheduled Jobs so {runner_path} is executable.')))
    if shutil.which('systemctl') is None or shutil.which('systemd-analyze') is None:
        issues.append(AccessIssue('Systemd user timers unavailable',
                                  'Install systemd and reopen Scheduled Jobs.'))
        return issues
    unit_dir = user_unit_dir()
    writable = unit_dir
    while not writable.exists() and writable != writable.parent:
        writable = writable.parent
    if not os.access(writable, os.W_OK | os.X_OK):
        issues.append(AccessIssue('Cannot write systemd user timers',
                                  f'Your account needs write access to {unit_dir}.'))
    try:
        result = subprocess.run(['systemctl', '--user', 'show-environment'],
                                capture_output=True, text=True, timeout=3)
    except (OSError, subprocess.TimeoutExpired) as exc:
        issues.append(AccessIssue('Cannot access your systemd user manager', str(exc)))
        return issues
    if result.returncode:
        issues.append(AccessIssue('Cannot access your systemd user manager',
                                  (result.stderr.strip() or 'systemctl --user failed.') +
                                  '\n\nSign in to a normal desktop session and try again.'))
    return issues
