"""Lossless, optimistic-concurrency editing of the current user's crontab."""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import os
from pathlib import Path
import re
import subprocess
import tempfile

MARKER = re.compile(r"\s+# (?:scheduled-jobs|crond-gtk):([0-9a-f-]{36})\s*$")
REVISION = re.compile(r"(?:^|\s)--revision\s+([0-9a-f-]{36})(?:\s|$)")
ENV = re.compile(r"^\s*[A-Za-z_][A-Za-z0-9_]*\s*=")
MACROS = {"@reboot", "@yearly", "@annually", "@monthly", "@weekly", "@daily", "@midnight", "@hourly"}
FIELD = re.compile(r"^[A-Za-z0-9*/?,LW#-]+$", re.I)


class CronError(Exception):
    pass


@dataclass(frozen=True)
class Job:
    line: int
    schedule: str
    command: str
    enabled: bool
    managed_id: str | None
    original: str

    @property
    def identity(self) -> str:
        return self.managed_id or "legacy-" + hashlib.sha256(self.original.encode()).hexdigest()[:20]

    @property
    def revision(self) -> str | None:
        if not self.managed_id:
            return None
        match = REVISION.search(self.command)
        return match.group(1) if match else None


def split_job(line: str, index: int) -> Job | None:
    enabled = True
    text = line.strip()
    if text.startswith('#'):
        enabled = False
        text = text[1:].strip()
    if not text or ENV.match(text):
        return None
    marker = MARKER.search(text)
    managed_id = marker.group(1) if marker else None
    if marker:
        text = text[:marker.start()].rstrip()
    parts = text.split(None, 1)
    if parts and parts[0].lower() in MACROS and len(parts) == 2:
        return Job(index, parts[0], parts[1], enabled, managed_id, line)
    parts = text.split(None, 5)
    if len(parts) != 6 or any(not FIELD.fullmatch(f) for f in parts[:5]):
        return None
    return Job(index, ' '.join(parts[:5]), parts[5], enabled, managed_id, line)


def parse(text: str) -> list[Job]:
    return [job for i, line in enumerate(text.splitlines()) if (job := split_job(line, i))]


def validate_schedule(schedule: str) -> str:
    schedule = ' '.join(schedule.split())
    if schedule.lower() in MACROS:
        return schedule.lower()
    parts = schedule.split()
    if len(parts) != 5 or any(not FIELD.fullmatch(f) for f in parts):
        raise CronError('Enter five cron fields or a supported @ schedule.')
    for value, limit in zip(parts, (59, 23, 31, 12, 7)):
        for number in re.findall(r'(?<![A-Za-z])\d+', value):
            if int(number) > limit:
                raise CronError(f'Cron field value {number} exceeds {limit}.')
    return schedule


def render(schedule: str, command: str, enabled: bool, managed_id: str | None = None) -> str:
    schedule = validate_schedule(schedule)
    if not command.strip() or '\n' in command or '\r' in command:
        raise CronError('The command must be a single nonempty line.')
    line = f'{schedule} {command}'
    if managed_id:
        line += f' # scheduled-jobs:{managed_id}'
    return line if enabled else '# ' + line


def replace_line(text: str, index: int, replacement: str | None) -> str:
    lines = text.splitlines()
    if index < 0 or index >= len(lines):
        raise CronError('This job has changed. Reload the crontab.')
    if replacement is None:
        del lines[index]
    else:
        lines[index] = replacement
    return '\n'.join(lines) + ('\n' if lines else '')


def append_line(text: str, line: str) -> str:
    return text.rstrip('\n') + ('\n' if text else '') + line + '\n'


class CrontabStore:
    def read(self) -> str:
        try:
            p = subprocess.run(['crontab', '-l'], capture_output=True, text=True)
        except OSError as exc:
            raise CronError(f'Could not run crontab: {exc}') from exc
        if p.returncode == 0:
            return p.stdout
        if 'no crontab for' in p.stderr.lower():
            return ''
        raise CronError(p.stderr.strip() or 'Could not read your crontab.')

    def save(self, original: str, updated: str, backup_dir: Path) -> None:
        if self.read() != original:
            raise CronError('The crontab changed in another application. Reload before saving.')
        if updated == original:
            return
        backup_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        os.chmod(backup_dir, 0o700)
        backup = backup_dir / 'crontab-before-last-save.txt'
        _atomic_write(backup, original)
        fd, path = tempfile.mkstemp(prefix='scheduled-jobs-', dir=str(backup_dir), text=True)
        try:
            with os.fdopen(fd, 'w') as out:
                out.write(updated)
            os.chmod(path, 0o600)
            try:
                p = subprocess.run(['crontab', path], capture_output=True, text=True)
            except OSError as exc:
                raise CronError(f'Could not run crontab: {exc}') from exc
            if p.returncode:
                raise CronError(p.stderr.strip() or 'Could not save your crontab.')
        finally:
            Path(path).unlink(missing_ok=True)


def _atomic_write(path: Path, value: str) -> None:
    fd, temp = tempfile.mkstemp(prefix='.tmp-', dir=str(path.parent), text=True)
    try:
        with os.fdopen(fd, 'w') as out:
            out.write(value)
        os.chmod(temp, 0o600)
        os.replace(temp, path)
    finally:
        Path(temp).unlink(missing_ok=True)
