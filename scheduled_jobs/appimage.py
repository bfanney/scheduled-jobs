"""Install an AppImage at a stable user path for cron and systemd runners."""
from __future__ import annotations

import os
from pathlib import Path
import shlex
import shutil
import sys
import tempfile

APP_ID = 'io.github.bfanney.ScheduledJobs'
IMAGE_NAME = 'ScheduledJobs.AppImage'


def _write(path: Path, content: str, mode: int) -> None:
    fd, temp = tempfile.mkstemp(prefix='.' + path.name + '-', dir=path.parent)
    try:
        with os.fdopen(fd, 'w') as output:
            output.write(content)
        os.chmod(temp, mode)
        os.replace(temp, path)
    finally:
        Path(temp).unlink(missing_ok=True)


def install(image: Path, appdir: Path, home: Path | None = None) -> Path:
    home = home or Path.home()
    if not image.is_file() or not os.access(image, os.X_OK):
        raise ValueError('Run --install from an executable Scheduled Jobs AppImage.')
    icon = appdir / 'usr/share/icons/hicolor/scalable/apps' / f'{APP_ID}.svg'
    if not icon.is_file():
        raise ValueError('The AppImage is missing its application icon.')
    target_dir = home / '.local/opt/scheduled-jobs'
    target_dir.mkdir(parents=True, exist_ok=True)
    target = target_dir / IMAGE_NAME
    if image.resolve() != target.resolve():
        fd, temp = tempfile.mkstemp(prefix='.ScheduledJobs-', suffix='.AppImage', dir=target_dir)
        try:
            with os.fdopen(fd, 'wb') as output, image.open('rb') as source:
                shutil.copyfileobj(source, output)
            os.chmod(temp, 0o755)
            os.replace(temp, target)
        finally:
            Path(temp).unlink(missing_ok=True)
    bin_dir = home / '.local/bin'
    bin_dir.mkdir(parents=True, exist_ok=True)
    runner = bin_dir / 'scheduled-jobs-appimage-runner'
    _write(runner, '#!/bin/sh\nexec ' + shlex.quote(str(target)) + ' --runner "$@"\n', 0o755)
    icons = home / '.local/share/icons/hicolor/scalable/apps'
    icons.mkdir(parents=True, exist_ok=True)
    installed_icon = icons / icon.name
    shutil.copyfile(icon, installed_icon)
    apps = home / '.local/share/applications'
    apps.mkdir(parents=True, exist_ok=True)
    desktop = apps / f'{APP_ID}.desktop'
    desktop_exec = '"' + str(target).replace('\\', '\\\\').replace('"', '\\"').replace('%', '%%') + '"'
    _write(desktop, '[Desktop Entry]\nType=Application\nName=Scheduled Jobs\n'
           'Comment=Manage cron jobs and systemd user timers\n'
           f'Exec={desktop_exec}\nIcon={installed_icon}\nTerminal=false\n'
           'Categories=Utility;\nKeywords=cron;systemd;timers;schedule;tasks;jobs;\n'
           'StartupNotify=true\n', 0o644)
    return target


def main() -> int:
    image = os.environ.get('APPIMAGE')
    appdir = os.environ.get('APPDIR')
    if not image or not appdir:
        print('Run --install from the AppImage, not from the source checkout.', file=sys.stderr)
        return 1
    try:
        target = install(Path(image), Path(appdir))
    except (OSError, ValueError) as exc:
        print(f'Could not install Scheduled Jobs: {exc}', file=sys.stderr)
        return 1
    print(f'Installed Scheduled Jobs at {target}. Open it from GNOME or run {target}.')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
