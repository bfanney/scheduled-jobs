from datetime import datetime
import unittest
from zoneinfo import ZoneInfo

from scheduled_jobs.next_run import job_zone, next_run, next_two_runs


EASTERN = ZoneInfo('America/New_York')


class NextRunTests(unittest.TestCase):
    def test_daily_hour_and_every_minute_in_hour(self):
        now = datetime(2026, 12, 9, 16, 11, tzinfo=EASTERN)
        self.assertEqual(next_run('* 3 * * *', now, EASTERN),
                         datetime(2026, 12, 10, 3, 0, tzinfo=EASTERN))
        self.assertEqual(next_run('* 3 * * *', datetime(2026, 12, 10, 3, 5, tzinfo=EASTERN), EASTERN),
                         datetime(2026, 12, 10, 3, 6, tzinfo=EASTERN))

    def test_following_run_is_the_immediately_next_matching_minute(self):
        now = datetime(2026, 12, 9, 16, 11, tzinfo=EASTERN)
        self.assertEqual(next_two_runs('* 3 * * 2,4', now, EASTERN), (
            datetime(2026, 12, 10, 3, 0, tzinfo=EASTERN),
            datetime(2026, 12, 10, 3, 1, tzinfo=EASTERN),
        ))

    def test_following_run_advances_to_next_scheduled_day(self):
        now = datetime(2026, 12, 10, 3, 58, tzinfo=EASTERN)
        self.assertEqual(next_two_runs('* 3 * * 2,4', now, EASTERN), (
            datetime(2026, 12, 10, 3, 59, tzinfo=EASTERN),
            datetime(2026, 12, 15, 3, 0, tzinfo=EASTERN),
        ))

    def test_ranges_steps_names_and_day_or(self):
        now = datetime(2026, 12, 9, 9, 0, tzinfo=EASTERN)
        self.assertEqual(next_run('*/15 9-10 13 jan,dec mon-fri', now, EASTERN),
                         datetime(2026, 12, 9, 9, 15, tzinfo=EASTERN))
        self.assertEqual(next_run('0 9 13 * mon', now, EASTERN),
                         datetime(2026, 12, 13, 9, 0, tzinfo=EASTERN))

    def test_macro_and_reboot(self):
        now = datetime(2026, 12, 9, 16, 0, tzinfo=EASTERN)
        self.assertEqual(next_run('@weekly', now, EASTERN),
                         datetime(2026, 12, 13, 0, 0, tzinfo=EASTERN))
        self.assertIsNone(next_run('@reboot', now, EASTERN))
        self.assertIsNone(next_run('0 0 L * *', now, EASTERN))

    def test_skips_nonexistent_spring_time(self):
        now = datetime(2026, 3, 7, 23, 0, tzinfo=EASTERN)
        self.assertEqual(next_run('30 2 * * *', now, EASTERN),
                         datetime(2026, 3, 9, 2, 30, tzinfo=EASTERN))

    def test_uses_cron_timezone_active_at_job(self):
        source = 'CRON_TZ=UTC\n0 3 * * * /bin/true\nCRON_TZ=America/Los_Angeles\n0 4 * * * /bin/true\n'
        self.assertEqual(job_zone(source, 1).key, 'UTC')
        self.assertEqual(job_zone(source, 3).key, 'America/Los_Angeles')


if __name__ == '__main__':
    unittest.main()
