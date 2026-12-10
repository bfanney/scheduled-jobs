import os
import json
import threading
import time
import sys
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from scheduled_jobs.cron import CronError, CrontabStore, append_line, parse, render, replace_line, validate_schedule
from scheduled_jobs import runner


class CronTests(unittest.TestCase):
    def test_preserves_unrelated_lines(self):
        source = 'MAILTO=me@example.com\n# important\n15 3 * * 2 /bin/true\n@daily /bin/echo hello\n'
        jobs = parse(source)
        self.assertEqual(len(jobs), 2)
        changed = replace_line(source, jobs[0].line, render('30 4 * * 2', '/bin/true', False))
        self.assertEqual(changed, 'MAILTO=me@example.com\n# important\n# 30 4 * * 2 /bin/true\n@daily /bin/echo hello\n')
        self.assertEqual(replace_line(changed, 2, None), 'MAILTO=me@example.com\n# important\n@daily /bin/echo hello\n')

    def test_managed_marker_and_macro(self):
        uid = 'c17c7a6e-7924-4a92-9748-c7054846fcbc'
        job = parse(render('@hourly', '/tmp/a', True, uid) + '\n')[0]
        self.assertEqual((job.schedule, job.command, job.managed_id), ('@hourly', '/tmp/a', uid))

    def test_previous_release_marker_keeps_job_managed(self):
        uid = 'c17c7a6e-7924-4a92-9748-c7054846fcbc'
        job = parse(f'@daily /usr/libexec/cron-jobs-runner --id {uid} # crond-gtk:{uid}\n')[0]
        self.assertEqual(job.managed_id, uid)

    def test_revision_is_parsed_without_changing_job_identity(self):
        uid = 'c17c7a6e-7924-4a92-9748-c7054846fcbc'
        revision = 'e55b6713-dca9-4dc7-bae8-714c8ebadff7'
        job = parse(render('@daily', f'/usr/libexec/scheduled-jobs-runner --id {uid} --revision {revision}', True, uid) + '\n')[0]
        self.assertEqual(job.identity, uid)
        self.assertEqual(job.revision, revision)

    def test_validates_schedule_and_command(self):
        self.assertEqual(validate_schedule('*/15  3 * * 1-5'), '*/15 3 * * 1-5')
        for schedule in ('60 * * * *', '* * *', 'foo'):
            with self.assertRaises(CronError):
                validate_schedule(schedule)
        with self.assertRaises(CronError):
            render('* * * * *', 'x\ny', True)

    def test_rejects_concurrent_crontab_change(self):
        store = CrontabStore()
        with tempfile.TemporaryDirectory() as tmp, patch.object(store, 'read', return_value='newer\n'):
            with self.assertRaisesRegex(CronError, 'changed'):
                store.save('older\n', 'edit\n', Path(tmp))
            self.assertFalse((Path(tmp) / 'crontab-before-last-save.txt').exists())

    def test_save_uses_temp_file_and_keeps_backup(self):
        store = CrontabStore()
        with tempfile.TemporaryDirectory() as tmp, patch.object(store, 'read', return_value='old\n'), patch('scheduled_jobs.cron.subprocess.run') as call:
            call.return_value.returncode = 0
            store.save('old\n', 'new\n', Path(tmp))
            self.assertEqual((Path(tmp) / 'crontab-before-last-save.txt').read_text(), 'old\n')
            self.assertEqual(call.call_args.args[0][0], 'crontab')

    def test_existing_command_adoption_retains_command_in_spec(self):
        source = '0 3 * * 2,4 /bin/sh -c "echo hello world"\n'
        job = parse(source)[0]
        uid = 'c17c7a6e-7924-4a92-9748-c7054846fcbc'
        line = render(job.schedule, f'/home/user/.local/bin/scheduled-jobs-runner --id {uid}', job.enabled, uid)
        updated = replace_line(source, job.line, line)
        self.assertEqual(parse(updated)[0].managed_id, uid)
        self.assertEqual(job.command, '/bin/sh -c "echo hello world"')


class RunnerTests(unittest.TestCase):
    def test_legacy_state_moves_with_names_and_job_settings(self):
        with tempfile.TemporaryDirectory() as tmp:
            old = Path(tmp) / 'crond-gtk'
            old.mkdir()
            (old / 'jobs').mkdir()
            (old / 'names.json').write_text('{"job": "Morning report"}')
            (old / 'jobs' / 'job.json').write_text('{"kind": "shell", "command": "true"}')
            new = Path(tmp) / 'scheduled-jobs'
            with patch.object(runner, 'STATE', new):
                self.assertEqual(runner.state_dir(), new)
                self.assertFalse(old.exists())
                self.assertEqual((new / 'names.json').read_text(), '{"job": "Morning report"}')
                self.assertEqual(runner.load_spec('job')['command'], 'true')

    def test_versioned_spec_preserves_previous_command(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(runner, 'STATE', Path(tmp)):
            job = 'c17c7a6e-7924-4a92-9748-c7054846fcbc'
            old = 'e55b6713-dca9-4dc7-bae8-714c8ebadff7'
            new = '05827297-5a34-4f05-afee-dd69fc9063a5'
            runner.save_spec(job, {'kind': 'shell', 'command': 'echo old'}, old)
            runner.save_spec(job, {'kind': 'shell', 'command': 'echo new'}, new)
            self.assertEqual(runner.load_spec(job, old)['command'], 'echo old')
            self.assertEqual(runner.load_spec(job, new)['command'], 'echo new')
            runner.delete_spec(job, new)
            self.assertEqual(runner.load_spec(job, old)['command'], 'echo old')

    def test_scheduled_runner_uses_requested_revision(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(runner, 'STATE', Path(tmp)):
            job = 'c17c7a6e-7924-4a92-9748-c7054846fcbc'
            old = 'e55b6713-dca9-4dc7-bae8-714c8ebadff7'
            new = '05827297-5a34-4f05-afee-dd69fc9063a5'
            runner.save_spec(job, {'kind': 'shell', 'command': 'printf old'}, old)
            runner.save_spec(job, {'kind': 'shell', 'command': 'printf new'}, new)
            with patch.object(sys, 'argv', ['scheduled-jobs-runner', '--id', job, '--revision', old]):
                self.assertEqual(runner.main(), 0)
            self.assertEqual(Path(runner.list_runs(job)[0]['output']).read_text(), 'old')

    def test_output_limit_and_retention(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(runner, 'STATE', Path(tmp)), \
                patch.object(runner, 'MAX_LOG_BYTES', 16), patch.object(runner, 'MAX_RUNS_PER_JOB', 2):
            spec = {'kind': 'new', 'executable': sys.executable,
                    'arguments': '-c "print(\'x\' * 100)"', 'cwd': tmp, 'venv': ''}
            for _ in range(4):
                meta = runner.run('bounded', spec)
            self.assertEqual(meta['exit_code'], 0)
            self.assertTrue(meta['truncated'])
            self.assertIn('output limit reached', Path(meta['output']).read_text())
            self.assertEqual(len(list((Path(tmp) / 'runs' / 'bounded').glob('*.json'))), 2)
            self.assertEqual(len(runner.list_runs('bounded')), 2)

    def test_global_history_quota_prunes_oldest_completed_run(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(runner, 'STATE', Path(tmp)), \
                patch.object(runner, 'MAX_TOTAL_LOG_BYTES', 20):
            spec = {'kind': 'new', 'executable': sys.executable,
                    'arguments': '-c "print(\'1234567890\')"', 'cwd': tmp, 'venv': ''}
            first = runner.run('one', spec)
            second = runner.run('two', spec)
            self.assertFalse(Path(first['output']).exists())
            self.assertTrue(Path(second['output']).exists())

    def test_detached_request_records_completion(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {'XDG_STATE_HOME': tmp}), \
                patch.object(runner, 'STATE', Path(tmp) / 'scheduled-jobs'):
            spec = {'kind': 'new', 'executable': sys.executable,
                    'arguments': '-c "print(123)"', 'cwd': tmp, 'venv': ''}
            meta, child = runner.request_run('manual-job', spec)
            self.assertEqual(child.wait(timeout=5), 0)
            stored = json.loads(Path(meta['output']).with_suffix('.json').read_text())
            self.assertEqual(stored['exit_code'], 0)
            self.assertIsNotNone(stored['finished'])
            self.assertEqual(Path(stored['output']).read_text(), '123\n')

    def test_rejects_unsafe_job_id(self):
        with self.assertRaises(CronError):
            runner.run('../other', {'kind': 'shell', 'command': 'true'})

    def test_manual_run_captures_output_and_status(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(runner, 'STATE', Path(tmp)):
            spec = {'kind': 'new', 'executable': '/usr/bin/python3',
                    'arguments': '-c "print(42)"', 'cwd': tmp, 'venv': ''}
            meta = runner.run('test-job', spec)
            self.assertEqual(meta['exit_code'], 0)
            self.assertEqual(Path(meta['output']).read_text(), '42\n')
            self.assertEqual(runner.list_runs('test-job')[0]['id'], meta['id'])
            self.assertEqual(Path(meta['output']).stat().st_mode & 0o777, 0o600)

    def test_virtual_environment_sets_path(self):
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / 'bin').mkdir()
            (Path(tmp) / 'bin' / 'python').touch()
            command, env = runner._command({'kind': 'new', 'executable': 'python', 'arguments': '', 'venv': tmp})
            self.assertEqual(command, ['python'])
            self.assertEqual(env['VIRTUAL_ENV'], tmp)
            self.assertTrue(env['PATH'].startswith(str(Path(tmp) / 'bin')))

    def test_absolute_python_uses_selected_venv(self):
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / 'bin').mkdir()
            (Path(tmp) / 'bin' / 'python').touch()
            command, _ = runner._command({'kind': 'new', 'executable': '/usr/bin/python3', 'arguments': '', 'venv': tmp})
            self.assertEqual(command, [str(Path(tmp) / 'bin' / 'python')])

    def test_existing_shell_command_records_output(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(runner, 'STATE', Path(tmp)):
            meta = runner.run('legacy', {'kind': 'existing', 'command': 'printf hello', 'cwd': '', 'venv': ''})
            self.assertEqual(meta['exit_code'], 0)
            self.assertEqual(Path(meta['output']).read_text(), 'hello')

    def test_pasted_bash_one_liner_with_spaces_and_source(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(runner, 'STATE', Path(tmp) / 'state'):
            work = Path(tmp) / 'example project'
            bin_dir = work / '.venv' / 'bin'
            bin_dir.mkdir(parents=True)
            (bin_dir / 'python').symlink_to(sys.executable)
            (bin_dir / 'activate').write_text('export PATH="' + str(bin_dir) + ':$PATH"\nexport TEST_VENV=active\n')
            (work / 'report.py').write_text('import os; print(os.path.basename(os.getcwd()), os.environ.get("TEST_VENV"))\n')
            command = f'cd "{work}" && source .venv/bin/activate && python report.py'
            meta = runner.run('shell-test', {'kind': 'shell', 'command': command, 'cwd': '', 'venv': ''})
            self.assertEqual(meta['exit_code'], 0)
            self.assertEqual(Path(meta['output']).read_text().strip(), 'example project active')

    def test_live_output_is_available_before_process_finishes(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(runner, 'STATE', Path(tmp) / 'state'):
            gate = Path(tmp) / 'continue'
            script = Path(tmp) / 'slow.py'
            script.write_text(
                'import pathlib, time\n'
                'print("first", flush=True)\n'
                f'while not pathlib.Path({str(gate)!r}).exists(): time.sleep(0.02)\n'
                'print("second")\n'
            )
            started = threading.Event()
            seen = {}
            spec = {'kind': 'new', 'executable': sys.executable,
                    'arguments': str(script), 'cwd': tmp, 'venv': ''}
            worker = threading.Thread(target=lambda: seen.update(
                result=runner.run('live-test', spec,
                                  on_started=lambda meta: (seen.update(meta=meta), started.set()))))
            worker.start()
            try:
                self.assertTrue(started.wait(2))
                output = Path(seen['meta']['output'])
                deadline = time.monotonic() + 2
                while time.monotonic() < deadline and 'first' not in output.read_text():
                    time.sleep(0.02)
                self.assertEqual(output.read_text(), 'first\n')
                self.assertTrue(worker.is_alive())
                self.assertIsNone(json.loads(output.with_suffix('.json').read_text())['finished'])
            finally:
                gate.touch()
                worker.join(2)
            self.assertFalse(worker.is_alive())
            self.assertEqual(Path(seen['result']['output']).read_text(), 'first\nsecond\n')
            self.assertEqual(seen['result']['exit_code'], 0)

    def test_cron_percent_is_refused(self):
        with self.assertRaises(CronError):
            runner._command({'kind': 'existing', 'command': 'date +%F'})


if __name__ == '__main__':
    unittest.main()
