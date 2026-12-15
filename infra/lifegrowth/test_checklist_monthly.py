"""Monthly items: a due day with a lead-in, and the older window shape: python3 -m unittest discover -p 'test_*.py' (in infra/lifegrowth)"""
import unittest

from test_nutrition_storage import lf


class MonthlyTest(unittest.TestCase):
    def test_due_day_and_lead_in_are_kept(self):
        self.assertEqual(lf.clean_recurrence({'type': 'monthly', 'due': 5, 'lead_days': 3}),
                         {'type': 'monthly', 'due': 5, 'lead_days': 3})
        self.assertEqual(lf.clean_recurrence({'type': 'monthly', 'due': 31, 'lead_days': 0}),
                         {'type': 'monthly', 'due': 31, 'lead_days': 0})

    def test_due_day_can_count_from_the_end_of_the_month(self):
        self.assertEqual(lf.clean_recurrence({'type': 'monthly', 'due': -1, 'lead_days': 2}),
                         {'type': 'monthly', 'due': -1, 'lead_days': 2})

    def test_lead_in_has_a_default(self):
        self.assertEqual(lf.clean_recurrence({'type': 'monthly', 'due': 15}),
                         {'type': 'monthly', 'due': 15, 'lead_days': lf.DEFAULT_LEAD_DAYS})

    def test_bad_values_are_refused(self):
        for rec in ({'type': 'monthly'},
                    {'type': 'monthly', 'due': 0},
                    {'type': 'monthly', 'due': 32},
                    {'type': 'monthly', 'due': -8},
                    {'type': 'monthly', 'due': '5'},
                    {'type': 'monthly', 'due': 5, 'lead_days': -1},
                    {'type': 'monthly', 'due': 5, 'lead_days': 28},
                    {'type': 'monthly', 'due': 5, 'lead_days': True}):
            with self.assertRaises(ValueError, msg=rec):
                lf.clean_recurrence(rec)

    def test_older_window_items_still_save(self):
        self.assertEqual(lf.clean_recurrence({'type': 'window', 'from': -1, 'to': 2}),
                         {'type': 'window', 'from': -1, 'to': 2})
        self.assertEqual(lf.clean_recurrence({'type': 'window', 'from': 25, 'to': 5}),
                         {'type': 'window', 'from': 25, 'to': 5})
        with self.assertRaises(ValueError):
            lf.clean_recurrence({'type': 'window', 'from': 0, 'to': 5})


if __name__ == '__main__':
    unittest.main()
