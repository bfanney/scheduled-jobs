import subprocess
import shutil
import tempfile
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

from scheduled_jobs import migration, names, runner, systemd_user
from scheduled_jobs.cron import CronError, parse, render


JOB_ID = 'c17c7a6e-7924-4a92-9748-c7054846fcbc'
REVISION = 'e55b6713-dca9-4dc7-bae8-714c8ebadff7'


class FakeTimerStore(systemd_user.UserTimerStore):
    def __init__(self, directory):
        super().__init__(directory)
        self.enabled = set()
        self.fail_on = None

    def _ctl(self, *args):
        if self.fail_on == args[0]:
            raise CronError('simulated systemctl failure')
        if args[0] == 'enable':
            self.enabled.add(args[-1])
        elif args[0] == 'disable':
            self.enabled.discard(args[-1])
        elif args[0] == 'is-enabled':
            if args[-1] not in self.enabled:
                raise CronError('disabled')
            return 'enabled\n'
        return ''

    def _enabled(self, job_id, prefix=systemd_user.PREFIX):
        timer_name, _ = systemd_user.unit_names(job_id, prefix)
        return timer_name in self.enabled, None

    def _active(self, job_id, prefix=systemd_user.PREFIX):
        timer_name, _ = systemd_user.unit_names(job_id, prefix)
        return timer_name in self.enabled, None


class FakeCronStore:
    def __init__(self, source=''):
        self.source = source
        self.fail_on_save = None

    def save(self, original, updated, _backup):
        if self.source != original:
            raise CronError('The crontab changed in another application.')
        if self.fail_on_save == updated:
            raise CronError('simulated crontab failure')
        self.source = updated


class TimerStoreTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = FakeTimerStore(Path(self.tmp.name) / 'units')

    def save(self, *, enabled=True, persistent=True):
        with patch.object(systemd_user, 'calendar', return_value=['tomorrow']):
            self.store.save(JOB_ID, REVISION, 'daily', persistent, enabled, '/usr/bin/true')

    def test_create_read_and_delete_only_own_timer(self):
        foreign = self.store.directory / 'other.timer'
        self.save()
        foreign.write_text('leave me alone')
        jobs, issues = self.store.read()
        self.assertEqual(issues, [])
        self.assertEqual(len(jobs), 1)
        self.assertEqual((jobs[0].managed_id, jobs[0].revision, jobs[0].persistent,
                          jobs[0].enabled), (JOB_ID, REVISION, True, True))
        self.store.delete(jobs[0])
        self.assertFalse((self.store.directory / f'scheduled-jobs-{JOB_ID}.timer').exists())
        self.assertEqual(foreign.read_text(), 'leave me alone')

    def test_disabled_and_catchup_off(self):
        self.save(enabled=False, persistent=False)
        job = self.store.read()[0][0]
        self.assertFalse(job.enabled)
        self.assertFalse(job.persistent)
        self.assertIn('Persistent=false', job.original_timer)

    def test_previous_release_timer_is_still_managed(self):
        service, timer = systemd_user.render_units(
            JOB_ID, REVISION, 'daily', True, '/usr/libexec/cron-jobs-runner',
            systemd_user.LEGACY_PREFIX)
        self.store.directory.mkdir()
        timer_name, service_name = systemd_user.unit_names(JOB_ID, systemd_user.LEGACY_PREFIX)
        (self.store.directory / timer_name).write_text(timer)
        (self.store.directory / service_name).write_text(service)
        self.store.enabled.add(timer_name)
        jobs, issues = self.store.read()
        self.assertEqual(issues, [])
        self.assertEqual(len(jobs), 1)
        self.assertEqual(jobs[0].prefix, systemd_user.LEGACY_PREFIX)
        with patch.object(systemd_user, 'calendar', return_value=['tomorrow']):
            self.store.save(JOB_ID, str(uuid.uuid4()), 'weekly', True, True,
                            '/usr/libexec/scheduled-jobs-runner', jobs[0])
        self.assertTrue((self.store.directory / timer_name).exists())
        self.assertFalse((self.store.directory / f'scheduled-jobs-{JOB_ID}.timer').exists())

    def test_external_edit_blocks_change(self):
        self.save()
        job = self.store.read()[0][0]
        path = self.store.directory / f'scheduled-jobs-{JOB_ID}.timer'
        path.write_text(path.read_text() + '# edited outside the app\n')
        with self.assertRaisesRegex(CronError, 'changed outside'):
            self.store.delete(job)
        self.assertTrue(path.exists())
        self.assertEqual(self.store.read()[0], [])

    def test_enable_failure_restores_prior_units(self):
        self.save()
        old = self.store.read()[0][0]
        new_revision = str(uuid.uuid4())
        self.store.fail_on = 'enable'
        with patch.object(systemd_user, 'calendar', return_value=['tomorrow']):
            with self.assertRaises(CronError):
                self.store.save(JOB_ID, new_revision, 'weekly', True, True,
                                '/usr/bin/true', old)
        self.assertEqual(self.store._snapshot(JOB_ID),
                         (old.original_timer, old.original_service))

    def test_refuses_collision_and_symlink(self):
        self.save()
        with patch.object(systemd_user, 'calendar', return_value=['tomorrow']):
            with self.assertRaisesRegex(CronError, 'already exists'):
                self.store.save(JOB_ID, str(uuid.uuid4()), 'daily', True, True,
                                '/usr/bin/true')
        path = self.store.directory / f'scheduled-jobs-{JOB_ID}.timer'
        path.unlink()
        path.symlink_to('/etc/passwd')
        self.assertTrue(self.store.read()[1])

    def test_unit_files_pass_systemd_verify(self):
        if shutil.which('systemd-analyze') is None:
            self.skipTest('systemd-analyze is not installed in this build environment')
        service, timer = systemd_user.render_units(JOB_ID, REVISION, 'daily', True,
                                                   '/usr/bin/true')
        service_path = Path(self.tmp.name) / f'scheduled-jobs-{JOB_ID}.service'
        timer_path = Path(self.tmp.name) / f'scheduled-jobs-{JOB_ID}.timer'
        service_path.write_text(service)
        timer_path.write_text(timer)
        result = subprocess.run(['systemd-analyze', 'verify', str(timer_path),
                                 str(service_path)], capture_output=True, text=True)
        if result.returncode and 'Operation not permitted' in result.stderr and not any(
                name in result.stderr for name in ('scheduled-jobs-', 'Unknown key', 'Failed to parse')):
            self.skipTest('systemd-analyze verify is restricted by this execution sandbox')
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_calendar_preview_parses_two_upcoming_runs(self):
        output = subprocess.CompletedProcess([], 0,
            'Next elapse: Fri 2026-12-11 00:00:00 EST\n'
            'Iteration #2: Sat 2026-12-12 00:00:00 EST\n', '')
        with patch.object(systemd_user, '_run', return_value=output):
            values = systemd_user.calendar('daily')
        self.assertEqual(len(values), 2)
        self.assertNotEqual(values[0], values[1])


class MigrationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.state = patch.object(runner, 'STATE', self.root / 'state')
        self.state.start()
        self.addCleanup(self.state.stop)
        runner.save_spec(JOB_ID, {'kind': 'shell', 'command': 'true'}, REVISION)
        self.timer_store = FakeTimerStore(self.root / 'units')
        self.line = render('0 3 * * *',
                           f'/usr/bin/true --id {JOB_ID} --revision {REVISION}',
                           True, JOB_ID)
        self.cron = FakeCronStore(self.line + '\n')

    def _save_timer(self, enabled=True):
        with patch.object(systemd_user, 'calendar', return_value=['tomorrow']):
            self.timer_store.save(JOB_ID, REVISION, 'daily', True, enabled,
                                  '/usr/bin/true')

    def test_round_trip_preserves_identity_and_spec(self):
        names.set_name(None, JOB_ID, 'Morning report')
        history = runner.run(JOB_ID, runner.load_spec(JOB_ID, REVISION))
        job = parse(self.cron.source)[0]
        with patch.object(systemd_user, 'calendar', return_value=['tomorrow']):
            migration.move_cron_to_timer(self.cron, self.timer_store,
                                         self.cron.source, job, 'daily', True,
                                         '/usr/bin/true')
        self.assertEqual(self.cron.source, '')
        timer = self.timer_store.read()[0][0]
        self.assertEqual(timer.identity, JOB_ID)
        migration.move_timer_to_cron(self.cron, self.timer_store, self.cron.source,
                                     timer, '0 3 * * *', '/usr/bin/true')
        self.assertEqual(parse(self.cron.source)[0].identity, JOB_ID)
        self.assertEqual(runner.load_spec(JOB_ID, REVISION)['command'], 'true')
        self.assertEqual(names.get_name(JOB_ID), 'Morning report')
        self.assertEqual(runner.list_runs(JOB_ID)[0]['id'], history['id'])
        self.assertEqual(self.timer_store.read()[0], [])

    def test_disabled_job_stays_disabled(self):
        self.cron.source = '# ' + self.line + '\n'
        job = parse(self.cron.source)[0]
        with patch.object(systemd_user, 'calendar', return_value=['tomorrow']):
            migration.move_cron_to_timer(self.cron, self.timer_store,
                                         self.cron.source, job, 'daily', False,
                                         '/usr/bin/true')
        timer = self.timer_store.read()[0][0]
        self.assertFalse(timer.enabled)
        migration.move_timer_to_cron(self.cron, self.timer_store, self.cron.source,
                                     timer, '0 3 * * *', '/usr/bin/true')
        self.assertFalse(parse(self.cron.source)[0].enabled)

    def test_old_managed_cron_job_without_revision_can_move(self):
        legacy = render('0 3 * * *', f'/usr/bin/true --id {JOB_ID}', True, JOB_ID) + '\n'
        runner.save_spec(JOB_ID, {'kind': 'shell', 'command': 'true'})
        self.cron.source = legacy
        with patch.object(systemd_user, 'calendar', return_value=['tomorrow']):
            migration.move_cron_to_timer(self.cron, self.timer_store,
                                         self.cron.source, parse(self.cron.source)[0],
                                         'daily', True, '/usr/bin/true')
        timer = self.timer_store.read()[0][0]
        self.assertEqual(runner.load_spec(JOB_ID, timer.revision)['command'], 'true')

    def test_cron_to_timer_failure_restores_cron(self):
        self.timer_store.fail_on = 'enable'
        with patch.object(systemd_user, 'calendar', return_value=['tomorrow']):
            with self.assertRaises(CronError):
                migration.move_cron_to_timer(self.cron, self.timer_store,
                                             self.cron.source, parse(self.cron.source)[0],
                                             'daily', True, '/usr/bin/true')
        self.assertEqual(self.cron.source, self.line + '\n')
        self.assertEqual(self.timer_store.read()[0], [])

    def test_final_cron_removal_failure_removes_timer_and_restores_cron(self):
        self.cron.fail_on_save = ''
        with patch.object(systemd_user, 'calendar', return_value=['tomorrow']):
            with self.assertRaises(CronError):
                migration.move_cron_to_timer(self.cron, self.timer_store,
                                             self.cron.source, parse(self.cron.source)[0],
                                             'daily', True, '/usr/bin/true')
        self.assertEqual(self.cron.source, self.line + '\n')
        self.assertEqual(self.timer_store.read()[0], [])

    def test_timer_to_cron_failure_restores_timer(self):
        self._save_timer()
        self.cron.source = ''
        self.cron.fail_on_save = render('0 0 * * *',
                                        f'/usr/bin/true --id {JOB_ID} --revision {REVISION}',
                                        True, JOB_ID) + '\n'
        timer = self.timer_store.read()[0][0]
        with self.assertRaises(CronError):
            migration.move_timer_to_cron(self.cron, self.timer_store, '', timer,
                                         '0 0 * * *', '/usr/bin/true')
        self.assertEqual(self.cron.source, '')
        self.assertTrue(self.timer_store.read()[0][0].enabled)

    def test_timer_delete_failure_removes_cron_and_restores_timer(self):
        self._save_timer()
        self.cron.source = ''
        timer = self.timer_store.read()[0][0]
        with patch.object(self.timer_store, 'delete', side_effect=CronError('delete failed')):
            with self.assertRaisesRegex(CronError, 'delete failed'):
                migration.move_timer_to_cron(self.cron, self.timer_store, '', timer,
                                             '0 3 * * *', '/usr/bin/true')
        self.assertEqual(self.cron.source, '')
        self.assertTrue(self.timer_store.read()[0][0].enabled)

    def test_conversion_is_conservative(self):
        self.assertEqual(migration.cron_to_calendar('@weekly'),
                         'Sun *-*-* 00:00:00')
        self.assertIsNone(migration.cron_to_calendar('*/15 * * * *'))
        self.assertEqual(migration.calendar_to_cron('weekly'), '0 0 * * 1')
        self.assertIsNone(migration.calendar_to_cron('Mon..Fri *-*-* 09:00:00'))
