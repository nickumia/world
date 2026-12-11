"""One-offs with an optional due date (saving and sharing them: test_checklist_sharing.py): python3 -m unittest discover -p 'test_*.py' (in infra/lifegrowth)"""
import unittest

from test_nutrition_storage import lf


class DueDateTest(unittest.TestCase):
    def test_plain_one_off_stays_plain(self):
        self.assertEqual(lf.clean_recurrence({'type': 'once'}), {'type': 'once'})
        self.assertEqual(lf.clean_recurrence({'type': 'once', 'due': ''}), {'type': 'once'})
        self.assertEqual(lf.clean_recurrence({'type': 'once', 'due': None, 'remind_days': 3}), {'type': 'once'})

    def test_due_date_gets_a_default_reminder(self):
        self.assertEqual(lf.clean_recurrence({'type': 'once', 'due': '2026-12-18'}),
                         {'type': 'once', 'due': '2026-12-18', 'remind_days': lf.DEFAULT_REMIND_DAYS})

    def test_reminder_days_are_kept(self):
        self.assertEqual(lf.clean_recurrence({'type': 'once', 'due': '2027-01-04', 'remind_days': 0}),
                         {'type': 'once', 'due': '2027-01-04', 'remind_days': 0})

    def test_bad_values_are_refused(self):
        for rec in ({'type': 'once', 'due': '12/18/2026'},
                    {'type': 'once', 'due': '2026-02-30'},
                    {'type': 'once', 'due': '2026-12-18', 'remind_days': -1},
                    {'type': 'once', 'due': '2026-12-18', 'remind_days': 400},
                    {'type': 'once', 'due': '2026-12-18', 'remind_days': '7'}):
            with self.assertRaises(ValueError, msg=rec):
                lf.clean_recurrence(rec)


if __name__ == '__main__':
    unittest.main()
