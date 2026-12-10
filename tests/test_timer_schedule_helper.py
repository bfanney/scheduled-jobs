import unittest

from scheduled_jobs.cron import CronError
from scheduled_jobs.timer_schedule_helper import TimerSelection, parse_simple_calendar, render_calendar


class TimerScheduleHelperTests(unittest.TestCase):
    def test_presets_show_their_actual_default_time(self):
        for frequency, expression in (
            ('Hourly', 'hourly'), ('Daily', 'daily'),
            ('Weekly', 'weekly'), ('Monthly', 'monthly'),
        ):
            self.assertEqual(parse_simple_calendar(expression), TimerSelection(frequency))

    def test_time_and_day_selections_round_trip(self):
        for selection, expression in (
            (TimerSelection('Hourly', minute=15), '*-*-* *:15:00'),
            (TimerSelection('Daily', hour=14, minute=30), '*-*-* 14:30:00'),
            (TimerSelection('Weekly', hour=9, weekday=4), 'Fri *-*-* 09:00:00'),
            (TimerSelection('Monthly', hour=8, month_day=15), '*-*-15 08:00:00'),
        ):
            self.assertEqual(render_calendar(selection), expression)
            self.assertEqual(parse_simple_calendar(expression), selection)

    def test_advanced_and_invalid_calendars_stay_custom(self):
        for expression in (
            'Mon..Fri *-*-* 09:00:00', '*-*-* 09:00:30',
            '*-*-* 25:00:00', '*-*-* *:60:00', '*-*-00 09:00:00',
        ):
            self.assertIsNone(parse_simple_calendar(expression))
        with self.assertRaises(CronError):
            render_calendar(TimerSelection('Daily', hour=25))


if __name__ == '__main__':
    unittest.main()
