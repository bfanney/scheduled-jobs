import tempfile
import subprocess
import unittest
from pathlib import Path
from unittest.mock import patch

from scheduled_jobs import access
from scheduled_jobs.cron import CronError, CrontabStore


class AccessTests(unittest.TestCase):
    def test_permission_error_gives_account_guidance(self):
        with tempfile.TemporaryDirectory() as folder, \
                patch.object(access.os.path, 'exists', return_value=False), \
                patch.object(access, 'inspect_crond', return_value=None):
            runner = Path(folder) / 'runner'
            runner.write_text('#!/bin/sh\n')
            runner.chmod(0o700)
            issues = access.inspect(str(runner), 'PAM: Permission denied')
        self.assertEqual(len(issues), 1)
        self.assertIn('PAM policy', issues[0].guidance)
        self.assertIn('Permission denied', issues[0].guidance)

    def test_missing_runner_gives_reinstall_guidance(self):
        with patch.object(access.os.path, 'exists', return_value=False), \
                patch.object(access.shutil, 'which', return_value='/usr/bin/crontab'), \
                patch.object(access, 'inspect_crond', return_value=None):
            issues = access.inspect('/does/not/exist')
        self.assertEqual(len(issues), 1)
        self.assertIn('Reinstall Scheduled Jobs', issues[0].guidance)

    def test_flatpak_does_not_suggest_permission_override_as_complete_fix(self):
        with patch.object(access.os.path, 'exists', return_value=True), \
                patch.object(access, 'inspect_crond', return_value=None):
            issues = access.inspect('/does/not/exist', 'crontab: command not found')
        self.assertEqual(len(issues), 1)
        self.assertIn('native Scheduled Jobs RPM', issues[0].guidance)
        self.assertIn('alone will not make this build work', issues[0].guidance)

    def test_flatpak_queries_host_or_reports_why_it_cannot(self):
        result = subprocess.CompletedProcess([], 0, 'LoadState=loaded\nUnitFileState=disabled\nActiveState=inactive\n', '')
        with patch.object(access.shutil, 'which', return_value='/usr/bin/flatpak-spawn'), \
                patch.object(access.subprocess, 'run', return_value=result) as run:
            issue = access.inspect_crond(sandboxed=True)
        self.assertEqual(issue.title, 'crond is not enabled')
        self.assertEqual(run.call_args.args[0][:2], ['flatpak-spawn', '--host'])

        with patch.object(access.shutil, 'which', return_value=None):
            issue = access.inspect_crond(sandboxed=True)
        self.assertEqual(issue.title, 'Cannot verify host crond')

    def test_crond_missing(self):
        result = subprocess.CompletedProcess([], 0, 'LoadState=not-found\nUnitFileState=\nActiveState=inactive\n', '')
        with patch.object(access.shutil, 'which', return_value='/usr/bin/systemctl'), \
                patch.object(access.subprocess, 'run', return_value=result):
            issue = access.inspect_crond()
        self.assertEqual(issue.title, 'crond is not installed')

    def test_crond_disabled(self):
        result = subprocess.CompletedProcess([], 0, 'LoadState=loaded\nUnitFileState=disabled\nActiveState=active\n', '')
        with patch.object(access.shutil, 'which', return_value='/usr/bin/systemctl'), \
                patch.object(access.subprocess, 'run', return_value=result):
            issue = access.inspect_crond()
        self.assertEqual(issue.title, 'crond is not enabled')
        self.assertIn('enable --now', issue.guidance)

    def test_crond_enabled_and_active(self):
        result = subprocess.CompletedProcess([], 0, 'LoadState=loaded\nUnitFileState=enabled\nActiveState=active\n', '')
        with patch.object(access.shutil, 'which', return_value='/usr/bin/systemctl'), \
                patch.object(access.subprocess, 'run', return_value=result):
            self.assertIsNone(access.inspect_crond())

    def test_crond_unverifiable_does_not_claim_missing(self):
        result = subprocess.CompletedProcess([], 1, '', 'Failed to connect to bus')
        with patch.object(access.shutil, 'which', return_value='/usr/bin/systemctl'), \
                patch.object(access.subprocess, 'run', return_value=result):
            issue = access.inspect_crond()
        self.assertEqual(issue.title, 'Cannot verify crond')

    def test_missing_crontab_becomes_displayable_error(self):
        with patch('scheduled_jobs.cron.subprocess.run', side_effect=FileNotFoundError('crontab')):
            with self.assertRaisesRegex(CronError, 'Could not run crontab'):
                CrontabStore().read()

    def test_user_manager_check_is_independent_of_crond(self):
        result = subprocess.CompletedProcess([], 0, 'PATH=/usr/bin\n', '')
        with tempfile.TemporaryDirectory() as folder, \
                patch.object(access.os.path, 'exists', return_value=False), \
                patch.object(access.os, 'access', return_value=True), \
                patch.object(access, 'user_unit_dir', return_value=Path(folder)), \
                patch.object(access.shutil, 'which', return_value='/usr/bin/tool'), \
                patch.object(access.subprocess, 'run', return_value=result) as run:
            runner = Path(folder) / 'runner'
            runner.write_text('#!/bin/sh\n')
            runner.chmod(0o700)
            self.assertEqual(access.inspect_user_systemd(str(runner)), [])
        self.assertEqual(run.call_args.args[0], ['systemctl', '--user', 'show-environment'])

    def test_user_manager_failure_does_not_require_cron(self):
        result = subprocess.CompletedProcess([], 1, '', 'Failed to connect to bus')
        with tempfile.TemporaryDirectory() as folder, \
                patch.object(access.os.path, 'exists', return_value=False), \
                patch.object(access.os, 'access', return_value=True), \
                patch.object(access, 'user_unit_dir', return_value=Path(folder)), \
                patch.object(access.shutil, 'which', return_value='/usr/bin/tool'), \
                patch.object(access.subprocess, 'run', return_value=result):
            runner = Path(folder) / 'runner'
            runner.write_text('#!/bin/sh\n')
            runner.chmod(0o700)
            issues = access.inspect_user_systemd(str(runner))
        self.assertEqual(len(issues), 1)
        self.assertIn('user manager', issues[0].title)


if __name__ == '__main__':
    unittest.main()
