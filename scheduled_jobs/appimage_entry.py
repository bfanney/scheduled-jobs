"""One entry point for the AppImage GUI, installer, and scheduled runner."""
from __future__ import annotations

import os
from pathlib import Path
import sys


def main() -> int:
    os.environ['SCHEDULED_JOBS_RUNNER'] = str(
        Path.home() / '.local/bin/scheduled-jobs-appimage-runner')
    if len(sys.argv) > 1 and sys.argv[1] == '--runner':
        from .runner import main as run
        sys.argv.pop(1)
        return run()
    if len(sys.argv) > 1 and sys.argv[1] == '--install':
        from .appimage import main as install
        return install()
    if len(sys.argv) > 1 and sys.argv[1] == '--check':
        import gi
        gi.require_version('Gtk', '4.0')
        gi.require_version('Adw', '1')
        gi.require_version('GdkPixbuf', '2.0')
        from gi.repository import Gtk, Adw, GdkPixbuf  # noqa: F401
        from . import app  # noqa: F401
        appdir = Path(os.environ['APPDIR'])
        icon = appdir / 'usr/share/icons/Adwaita/symbolic/ui/window-close-symbolic.svg'
        GdkPixbuf.Pixbuf.new_from_file(str(icon))
        print('Scheduled Jobs AppImage runtime is ready')
        return 0
    from .app import main as gui
    return gui()


if __name__ == '__main__':
    raise SystemExit(main())
