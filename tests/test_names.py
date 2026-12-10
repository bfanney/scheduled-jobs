from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from scheduled_jobs import names, runner
from scheduled_jobs.cron import CronError, parse, render


class TaskNameTests(unittest.TestCase):
    def test_name_is_private_and_survives_an_edit(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(runner, 'STATE', Path(tmp)):
            old = parse('0 3 * * * /bin/true\n')[0]
            new = parse(render('30 3 * * *', '/bin/true', True) + '\n')[0]
            self.assertEqual(names.get_name(old.identity), '')
            names.set_name(None, old.identity, 'Morning report')
            self.assertEqual(names.get_name(old.identity), 'Morning report')
            self.assertEqual((Path(tmp) / 'names.json').stat().st_mode & 0o777, 0o600)
            names.set_name(old.identity, new.identity, names.get_name(old.identity))
            self.assertEqual(names.get_name(old.identity), '')
            self.assertEqual(names.get_name(new.identity), 'Morning report')

    def test_rollback_and_clear(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(runner, 'STATE', Path(tmp)):
            names.set_name(None, 'job-id', 'Initial')
            previous = names.set_name('job-id', 'job-id', 'Changed')
            names.restore(previous)
            self.assertEqual(names.get_name('job-id'), 'Initial')
            names.set_name('job-id', None, '')
            self.assertEqual(names.get_name('job-id'), '')

    def test_rejects_multiline_or_too_long_name(self):
        with self.assertRaises(CronError):
            names.validate_name('a\nb')
        with self.assertRaises(CronError):
            names.validate_name('x' * 121)


if __name__ == '__main__':
    unittest.main()
