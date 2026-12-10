"""Independent cron runner and private run history."""
from __future__ import annotations

from datetime import datetime, timezone
import heapq
import json
import os
from pathlib import Path
import re
import shlex
import subprocess
import sys
import uuid

from .cron import CronError, _atomic_write

STATE = Path(os.environ.get('XDG_STATE_HOME', str(Path.home() / '.local/state'))) / 'scheduled-jobs'
MAX_LOG_BYTES = 20 * 1024 * 1024
MAX_RUNS_PER_JOB = 30
MAX_TOTAL_LOG_BYTES = 500 * 1024 * 1024
RUN_ID = re.compile(r'^\d{8}T\d{12}Z-[0-9a-f]{8}$')


def new_run_id() -> str:
    return datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ') + '-' + uuid.uuid4().hex[:8]


def _check_id(value: str) -> str:
    if not re.fullmatch(r'[A-Za-z0-9_-]+', value):
        raise CronError('Invalid job identifier.')
    return value


def state_dir() -> Path:
    legacy = STATE.with_name('crond-gtk') if STATE.name == 'scheduled-jobs' else None
    if STATE.is_symlink() or (legacy and legacy.is_symlink()):
        raise CronError('Scheduled Jobs state directories cannot be symbolic links.')
    if legacy and legacy.exists() and STATE.exists():
        raise CronError(f'Both {legacy} and {STATE} exist. Move or merge the old state before continuing.')
    if legacy and legacy.exists():
        legacy.rename(STATE)
    STATE.mkdir(parents=True, exist_ok=True, mode=0o700)
    os.chmod(STATE, 0o700)
    return STATE


def spec_path(job_id: str, revision: str | None = None) -> Path:
    _check_id(job_id)
    if revision:
        uuid.UUID(revision)
    suffix = f'.{revision}' if revision else ''
    return state_dir() / 'jobs' / f'{job_id}{suffix}.json'


def save_spec(job_id: str, spec: dict, revision: str | None = None) -> None:
    folder = state_dir() / 'jobs'
    folder.mkdir(exist_ok=True, mode=0o700)
    os.chmod(folder, 0o700)
    path = spec_path(job_id, revision)
    if revision and path.exists():
        raise CronError('Job revision already exists.')
    _atomic_write(path, json.dumps(spec, indent=2) + '\n')


def load_spec(job_id: str, revision: str | None = None) -> dict:
    try:
        return json.loads(spec_path(job_id, revision).read_text())
    except (OSError, ValueError) as exc:
        raise CronError(f'Job settings are unavailable: {exc}') from exc


def delete_spec(job_id: str, revision: str | None = None) -> None:
    spec_path(job_id, revision).unlink(missing_ok=True)


def _command(spec: dict) -> tuple[list[str], dict]:
    env = os.environ.copy()
    env['PYTHONUNBUFFERED'] = '1'
    venv = spec.get('venv', '').strip()
    root = None
    if venv:
        root = Path(venv).expanduser().resolve()
        if not any((root / 'bin' / name).exists() for name in ('python', 'python3')):
            raise CronError(f'Python virtual environment not found: {root}')
        env['VIRTUAL_ENV'] = str(root)
        env['PATH'] = str(root / 'bin') + os.pathsep + env.get('PATH', '')
        env.pop('PYTHONHOME', None)
    if spec.get('kind') == 'shell':
        command = spec.get('command', '')
        if not command.strip():
            raise CronError('Enter a shell command.')
        return ['/bin/bash', '-c', command], env
    if spec.get('kind') == 'existing':
        if '%' in spec['command']:
            raise CronError('Commands containing % need cron stdin semantics and cannot be adopted or run here.')
        return [env.get('SHELL', '/bin/sh'), '-c', spec['command']], env
    if spec.get('kind') != 'new':
        raise CronError('Unknown job command type.')
    executable = spec.get('executable', '').strip()
    if not executable:
        raise CronError('Enter an executable.')
    if root and Path(executable).is_absolute() and Path(executable).name.startswith('python'):
        candidate = root / 'bin' / Path(executable).name
        executable = str(candidate if candidate.exists() else root / 'bin' / 'python')
    try:
        args = shlex.split(spec.get('arguments', ''))
    except ValueError as exc:
        raise CronError(f'Arguments are not valid shell quoting: {exc}') from exc
    return [executable, *args], env


def run(job_id: str, spec: dict, *, source: str = 'manual', on_started=None,
        run_id: str | None = None) -> dict:
    _check_id(job_id)
    command, env = _command(spec)
    cwd = spec.get('cwd', '').strip()
    if cwd:
        cwd = str(Path(cwd).expanduser().resolve())
        if not Path(cwd).is_dir():
            raise CronError(f'Working directory not found: {cwd}')
    else:
        cwd = str(Path.home())
    folder = state_dir() / 'runs' / job_id
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    os.chmod(folder.parent, 0o700)
    os.chmod(folder, 0o700)
    run_id = run_id or new_run_id()
    if not RUN_ID.fullmatch(run_id):
        raise CronError('Invalid run identifier.')
    output_path = folder / f'{run_id}.log'
    meta_path = folder / f'{run_id}.json'
    meta = {'id': run_id, 'job_id': job_id, 'source': source,
            'started': datetime.now(timezone.utc).isoformat(), 'finished': None,
            'exit_code': None, 'output': str(output_path), 'truncated': False}
    _atomic_write(meta_path, json.dumps(meta) + '\n')
    process = None
    output_created = False
    try:
        fd = os.open(output_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        output_created = True
        with os.fdopen(fd, 'wb', buffering=0) as output:
            if on_started:
                on_started(meta.copy())
            process = subprocess.Popen(command, cwd=cwd, env=env, stdin=subprocess.DEVNULL,
                                       stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
            written = 0
            assert process.stdout is not None
            for chunk in iter(lambda: os.read(process.stdout.fileno(), 64 * 1024), b''):
                remaining = MAX_LOG_BYTES - written
                if remaining > 0:
                    part = chunk[:remaining]
                    output.write(part)
                    written += len(part)
                if len(chunk) > max(remaining, 0):
                    meta['truncated'] = True
            process.stdout.close()
            meta['exit_code'] = process.wait()
            if meta['truncated']:
                output.write(b'\n[Scheduled Jobs: output limit reached; remaining output discarded]\n')
    except OSError as exc:
        if output_created:
            with output_path.open('ab') as output:
                output.write(f'Failed to start: {exc}\n'.encode())
        meta['exit_code'] = 127
    finally:
        if process is not None and process.poll() is None:
            process.wait()
        meta['finished'] = datetime.now(timezone.utc).isoformat()
        _atomic_write(meta_path, json.dumps(meta) + '\n')
        try:
            prune_runs(job_id)
            prune_global_runs()
        except OSError:
            pass  # A cleanup failure must not change the command's exit status.
    return meta


def prune_runs(job_id: str) -> None:
    folder = state_dir() / 'runs' / _check_id(job_id)
    if not folder.exists():
        return
    finished = 0
    for path in sorted(folder.glob('*.json'), reverse=True):
        try:
            if json.loads(path.read_text()).get('finished') is None:
                continue
        except (OSError, ValueError):
            continue
        finished += 1
        if finished > MAX_RUNS_PER_JOB:
            path.unlink(missing_ok=True)
            path.with_suffix('.log').unlink(missing_ok=True)


def prune_global_runs() -> None:
    root = state_dir() / 'runs'
    if not root.exists():
        return
    records = []
    total = 0
    for folder in root.iterdir():
        if not folder.is_dir():
            continue
        for meta_path in folder.glob('*.json'):
            try:
                if json.loads(meta_path.read_text()).get('finished') is None:
                    continue
                log_path = meta_path.with_suffix('.log')
                size = log_path.stat().st_size
            except (OSError, ValueError):
                continue
            total += size
            records.append((meta_path.name, meta_path, log_path, size))
    for _, meta_path, log_path, size in sorted(records):
        if total <= MAX_TOTAL_LOG_BYTES:
            break
        meta_path.unlink(missing_ok=True)
        log_path.unlink(missing_ok=True)
        total -= size


def list_runs(job_id: str) -> list[dict]:
    folder = state_dir() / 'runs' / _check_id(job_id)
    if not folder.exists():
        return []
    result = []
    for path in heapq.nlargest(20, folder.glob('*.json')):
        try:
            result.append(json.loads(path.read_text()))
        except (OSError, ValueError):
            continue
    return result


def request_run(job_id: str, spec: dict) -> tuple[dict, subprocess.Popen]:
    """Launch a detached runner so closing the GUI does not interrupt bookkeeping."""
    _check_id(job_id)
    run_id = new_run_id()
    folder = state_dir() / 'requests'
    folder.mkdir(exist_ok=True, mode=0o700)
    os.chmod(folder, 0o700)
    request = folder / f'{run_id}.json'
    _atomic_write(request, json.dumps({'job_id': job_id, 'spec': spec}) + '\n')
    try:
        appimage = os.environ.get('APPIMAGE')
        child_command = ([appimage, '--runner', '--request', run_id] if appimage else
                         [sys.executable, '-m', 'scheduled_jobs.runner', '--request', run_id])
        child = subprocess.Popen(child_command,
                                 stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                 stderr=subprocess.DEVNULL, start_new_session=True, close_fds=True)
    except OSError:
        request.unlink(missing_ok=True)
        raise
    output_path = state_dir() / 'runs' / job_id / f'{run_id}.log'
    meta = {'id': run_id, 'job_id': job_id, 'source': 'manual', 'output': str(output_path),
            'started': datetime.now(timezone.utc).isoformat(), 'finished': None, 'exit_code': None}
    return meta, child


def main() -> int:
    try:
        if len(sys.argv) == 3 and sys.argv[1] == '--request':
            run_id = sys.argv[2]
            if not RUN_ID.fullmatch(run_id):
                raise CronError('Invalid run identifier.')
            request = state_dir() / 'requests' / f'{run_id}.json'
            try:
                data = json.loads(request.read_text())
            finally:
                request.unlink(missing_ok=True)
            meta = run(data['job_id'], data['spec'], source='manual', run_id=run_id)
        elif len(sys.argv) in (3, 5) and sys.argv[1] == '--id':
            job_id = sys.argv[2]
            uuid.UUID(job_id)
            revision = None
            if len(sys.argv) == 5:
                if sys.argv[3] != '--revision':
                    raise CronError('Invalid runner arguments.')
                revision = sys.argv[4]
                uuid.UUID(revision)
            meta = run(job_id, load_spec(job_id, revision), source='scheduled')
        else:
            raise CronError('Usage: scheduled-jobs-runner --id JOB_ID [--revision REVISION]')
        return int(meta['exit_code'])
    except (OSError, ValueError, KeyError, CronError) as exc:
        print(exc, file=sys.stderr)
        return 2


if __name__ == '__main__':
    raise SystemExit(main())
