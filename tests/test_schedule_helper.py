import unittest

from scheduled_jobs.cron import CronError
from scheduled_jobs.schedule_helper import OPTIONS, parse_simple, render_selected


class ScheduleHelperTests(unittest.TestCase):
    def test_simple_expression_round_trip(self):
        selections = parse_simple('0,30 3,15 1-3 1,12 2,4')
        self.assertEqual(selections['minutes'], {0, 30})
        self.assertEqual(selections['days'], {1, 2, 3})
        self.assertEqual(render_selected(selections), '0,30 3,15 1,2,3 1,12 2,4')

    def test_names_and_sunday_seven(self):
        selections = parse_simple('0 3 * JAN,MAR MON,7')
        self.assertEqual(selections['months'], {1, 3})
        self.assertEqual(selections['weekdays'], {0, 1})
        self.assertEqual(parse_simple('0 3 * * 0-7')['weekdays'], set(OPTIONS['weekdays']))
        self.assertEqual(parse_simple('0 3 * * MON-SUN')['weekdays'], set(OPTIONS['weekdays']))

    def test_advanced_expression_is_not_approximated(self):
        for expression in ('*/5 * * * *', '@daily', '0 3 L * *', '0 3 * * MON/2'):
            self.assertIsNone(parse_simple(expression))

    def test_no_empty_selection_can_be_saved(self):
        selections = parse_simple('* * * * *')
        selections['months'].clear()
        with self.assertRaisesRegex(CronError, 'months'):
            render_selected(selections)


if __name__ == '__main__':
    unittest.main()
