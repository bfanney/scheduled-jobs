import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from scheduled_jobs.appimage import APP_ID, install
from scheduled_jobs import access, runner


class AppImageTests(unittest.TestCase):
    def test_install_keeps_a_stable_runner_and_replaces_image(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            home = root / 'home with spaces'
            home.mkdir()
            image = root / 'downloaded.AppImage'
            image.write_bytes(b'first version')
            image.chmod(0o755)
            appdir = root / 'AppDir'
            icon = appdir / 'usr/share/icons/hicolor/scalable/apps' / f'{APP_ID}.svg'
            icon.parent.mkdir(parents=True)
            icon.write_text('<svg/>')

            target = install(image, appdir, home)
            runner = home / '.local/bin/scheduled-jobs-appimage-runner'
            desktop = home / '.local/share/applications' / f'{APP_ID}.desktop'
            self.assertEqual(target.read_bytes(), b'first version')
            self.assertTrue(os.access(target, os.X_OK))
            self.assertTrue(os.access(runner, os.X_OK))
            self.assertEqual(subprocess.run(['sh', '-n', str(runner)]).returncode, 0)
            self.assertIn("'" + str(target) + "' --runner", runner.read_text())
            self.assertIn('Exec="' + str(target) + '"', desktop.read_text())
            self.assertTrue((home / '.local/share/icons/hicolor/scalable/apps' / icon.name).is_file())

            image.write_bytes(b'updated version')
            self.assertEqual(install(image, appdir, home), target)
            self.assertEqual(target.read_bytes(), b'updated version')
            self.assertEqual(subprocess.run(['sh', '-n', str(runner)]).returncode, 0)

    def test_missing_runner_names_install_command(self):
        with patch.dict(os.environ, {'APPIMAGE': '/tmp/Scheduled Jobs.AppImage'}), \
                patch.object(access.os.path, 'exists', return_value=False), \
                patch.object(access.shutil, 'which', return_value='/usr/bin/crontab'), \
                patch.object(access, 'inspect_crond', return_value=None):
            issue = next(issue for issue in access.inspect('/missing/runner')
                         if issue.title == 'Scheduled logging runner is missing')
        self.assertIn('--install', issue.guidance)
        self.assertIn('Try again', issue.guidance)

    def test_manual_run_relaunches_appimage_outside_temporary_mount(self):
        with tempfile.TemporaryDirectory() as folder, \
                patch.dict(os.environ, {'APPIMAGE': '/tmp/ScheduledJobs.AppImage'}), \
                patch.object(runner, 'STATE', Path(folder) / 'state'), \
                patch.object(runner.subprocess, 'Popen') as popen:
            runner.request_run('123e4567-e89b-12d3-a456-426614174000',
                               {'kind': 'shell', 'command': 'true'})
        self.assertEqual(popen.call_args.args[0][:3],
                         ['/tmp/ScheduledJobs.AppImage', '--runner', '--request'])


if __name__ == '__main__':
    unittest.main()
