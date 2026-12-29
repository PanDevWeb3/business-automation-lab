from io import StringIO
from pathlib import Path
import sqlite3
import unittest

from import_daily import ingest

SAMPLE = Path(__file__).with_name('sample.csv').read_text(encoding='utf-8')
HEADER = SAMPLE.splitlines()[0] + '\n'


class ImportTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)

    def load(self, text):
        return ingest(self.db, StringIO(text))

    def test_first_pass(self):
        result = self.load(SAMPLE)
        self.assertEqual((result['inserted'],result['duplicates']), (2,1))
        self.assertEqual([x['line'] for x in result['rejected']], [5,6,7,8])

    def test_same_file_twice(self):
        self.load(SAMPLE)
        result = self.load(SAMPLE)
        self.assertEqual((result['inserted'],result['duplicates']), (0,3))
        self.assertEqual(self.db.execute('SELECT count(*), sum(amount_cents) FROM example_events').fetchone(), (2,7500))

    def test_conflicting_update(self):
        self.load(SAMPLE)
        r = self.load(HEADER+'A-01,2026-12-27,1\n')
        self.assertEqual(r['rejected'][0]['reason'], 'conflict with stored row')
        self.assertEqual(self.db.execute("SELECT amount_cents FROM example_events WHERE event_id='A-01'").fetchone()[0],7500)

    def test_wrong_header(self):
        with self.assertRaisesRegex(ValueError,'header'):
            self.load('foo,bar\n')

    def test_bad_rows(self):
        r = self.load(HEADER+',2026-12-01,2\nx,2026-12-01,10.5\ny,missing\n')
        self.assertEqual(len(r['rejected']),3)

    def test_rollback(self):
        self.load(HEADER)
        self.db.execute("CREATE TRIGGER fail BEFORE INSERT ON example_events WHEN NEW.event_id='B' BEGIN SELECT RAISE(ABORT,'test'); END")
        with self.assertRaises(sqlite3.IntegrityError):
            self.load(HEADER+'A,2026-12-01,1\nB,2026-12-02,2\n')
        self.assertEqual(self.db.execute("SELECT count(*) FROM example_events").fetchone()[0],0)


if __name__ == '__main__':
    unittest.main()
