"""Energy running totals kept on each check-in: python3 -m unittest discover -p 'test_*.py' (in infra/lifegrowth)"""
import json
import unittest
from unittest import mock

from test_nutrition_storage import FakeS3, lf

HEADERS = {}


class EnergyTotalsTest(unittest.TestCase):
    def setUp(self):
        self.s3 = FakeS3()
        p = mock.patch.object(lf, 's3', self.s3)
        p.start()
        self.addCleanup(p.stop)

    def call(self, method, body=None, query=None):
        res = lf.handle_energy({'httpMethod': method, 'body': json.dumps(body) if body else None,
                                'queryStringParameters': query}, HEADERS)
        self.assertEqual(res['statusCode'], 200, res['body'])
        return json.loads(res['body'])

    def checkin(self, step):
        return self.call('POST', {'action': 'checkin', 'step': step})

    def test_each_checkin_carries_the_running_total(self):
        self.checkin(2)                     # the anchor: stored as 0
        self.checkin(2)
        self.checkin(-1)
        doc = self.checkin(1)
        self.assertEqual([c['total'] for c in doc['checkins']], [0, 2, 1, 2])
        self.assertEqual(doc['total'], 2)

    def test_delete_fixes_the_totals_after_it(self):
        for s in (0, 2, -1, 1):
            doc = self.checkin(s)
        doc = self.call('POST', {'action': 'delete', 'id': doc['checkins'][1]['id']})
        self.assertEqual([c['total'] for c in doc['checkins']], [0, -1, 0])
        self.assertEqual(doc['total'], 0)
        for c in list(doc['checkins']):
            doc = self.call('POST', {'action': 'delete', 'id': c['id']})
        self.assertIsNone(doc['total'])

    def test_old_files_get_totals_on_read(self):
        self.s3.objects[lf.ENERGY_FILE] = json.dumps({'checkins': [
            {'id': 'a', 'at': '2026-12-01T00:00:00Z', 'step': 0, 'anchor': True},
            {'id': 'b', 'at': '2026-12-02T00:00:00Z', 'step': -2},
            {'id': 'c', 'at': '2026-12-03T00:00:00Z', 'step': 1}]}).encode()
        doc = self.call('GET')
        self.assertEqual([c['total'] for c in doc['checkins']], [0, -2, -1])
        self.assertEqual(self.checkin(2)['total'], 1)

    def test_summary_is_just_the_total_and_last(self):
        self.assertEqual(self.call('GET', query={'view': 'summary'}), {'total': None, 'last': None, 'count': 0})
        self.checkin(0)
        self.checkin(-2)
        summary = self.call('GET', query={'view': 'summary'})
        self.assertEqual((summary['total'], summary['last']['step'], summary['count']), (-2, -2, 2))
        self.assertNotIn('checkins', summary)


if __name__ == '__main__':
    unittest.main()
