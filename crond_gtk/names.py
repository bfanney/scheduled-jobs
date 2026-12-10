"""Private display names for managed and existing crontab jobs."""
from __future__ import annotations

import json

from .cron import CronError, _atomic_write
from . import runner


def _path():
    return runner.state_dir() / 'names.json'


def _read() -> dict[str, str]:
    path = _path()
    try:
        value = json.loads(path.read_text()) if path.exists() else {}
    except (OSError, ValueError) as exc:
        raise CronError(f'Task names are unavailable: {exc}') from exc
    if not isinstance(value, dict) or any(not isinstance(k, str) or not isinstance(v, str)
                                           for k, v in value.items()):
        raise CronError('Task names file has an invalid format.')
    return value


def get_name(identity: str) -> str:
    return _read().get(identity, '')


def validate_name(name: str) -> str:
    name = name.strip()
    if len(name) > 120 or any(ord(char) < 32 for char in name):
        raise CronError('Use a single-line task name of 120 characters or fewer.')
    return name


def _write(value: dict[str, str]) -> None:
    _atomic_write(_path(), json.dumps(value, indent=2, sort_keys=True) + '\n')


def set_name(old_identity: str | None, new_identity: str | None, name: str) -> dict[str, str] | None:
    """Update a name and return the previous map for rollback, if changed."""
    name = validate_name(name)
    previous = _read()
    updated = previous.copy()
    if old_identity:
        updated.pop(old_identity, None)
    if new_identity and name:
        updated[new_identity] = name
    if updated == previous:
        return None
    _write(updated)
    return previous


def restore(previous: dict[str, str] | None) -> None:
    if previous is not None:
        _write(previous)
