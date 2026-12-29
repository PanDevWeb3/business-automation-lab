import json
from pathlib import Path
import sqlite3
import unittest
from unittest.mock import Mock

import demo
import operations as op


class BusinessTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        op.initialize(self.db)

    def test_fixture_matches_report(self):
        expected = json.loads(Path(__file__).with_name("report.json").read_text(encoding="utf8"))
        self.assertEqual(demo.run(), expected)

    def test_restart(self):
        r = demo.run()["orders"]
        self.assertEqual((r["orders"], r["cents"], r["additional_pages"]), (4, 8200, 0))
        self.assertEqual(r["reads"], [["start", 200], ["page-2", 429], ["page-2", 200], ["page-3", 200]])
        self.assertEqual(r["waits"], [3])

    def test_conflict_rolls_back_page(self):
        op.save_page(self.db, "start", {"orders": [{"id":"A","cents":2}], "next":"p2"})
        with self.assertRaises(ValueError):
            op.save_page(self.db, "p2", {"orders": [{"id":"B","cents":9},{"id":"A","cents":3}], "next":None})
        self.assertEqual(op.position(self.db), "p2")
        self.assertEqual(self.db.execute("SELECT * FROM orders").fetchall(), [("A",2)])

    def test_stale_checkpoint(self):
        with self.assertRaises(RuntimeError):
            op.save_page(self.db, "old", {"orders": [], "next":None})

    def test_cycle(self):
        pages = iter([{"orders":[], "next":"p2"}, {"orders":[], "next":"start"}])
        with self.assertRaisesRegex(ValueError, "cycle"):
            op.sync(self.db, lambda _:op.Reply(200,next(pages)))
        self.assertEqual(op.position(self.db), "p2")

    def test_bad_amount_and_schema(self):
        for doc in [{}, {"orders":[{"id":"X","cents":False}],"next":None}]:
            with self.assertRaises(ValueError):
                op.save_page(self.db, "start", doc)
            self.assertEqual(op.position(self.db), "start")

    def test_read_budget(self):
        for status, tries in [(401,1),(503,3)]:
            request = Mock(return_value=op.Reply(status,{}))
            with self.assertRaises(RuntimeError):
                op.sync(self.db,request,sleep=lambda _:None)
            self.assertEqual(request.call_count, tries)

    def test_rate_limit_above_budget(self):
        with self.assertRaises(RuntimeError):
            op.fetch_page(lambda _:op.Reply(429,{},61),"start",self.fail)

    def queue(self):
        op.observe(self.db, "X", 1, 7)
        op.observe(self.db, "X", 2, 5)

    def test_crossing(self):
        self.queue()
        self.assertEqual(op.observe(self.db, "X", 2, 5), "Replay")
        self.assertEqual(op.observe(self.db, "X", 3, 1), "Quiet")
        self.assertEqual(op.observe(self.db, "X", 4, 6), "Restocked")
        self.assertEqual(self.db.execute("SELECT count(*) FROM notices").fetchone()[0],2)

    def test_conflicting_updates(self):
        self.queue()
        for stamp in (1,2):
            with self.assertRaises(ValueError):
                op.observe(self.db, "X", stamp, 99)

    def test_single_attempt_on_timeout(self):
        self.queue()
        post = Mock(side_effect=TimeoutError())
        self.assertEqual(op.deliver(self.db, 1, "demo", post), "Review")
        self.assertEqual(op.deliver(self.db, 300, "demo", post), "Idle")
        post.assert_called_once_with({"chat_id":"demo","text":"Low stock | X | 5 units"})

    def test_delivery_backoff(self):
        self.queue()
        slow = op.Reply(429, {"parameters":{"retry_after":4}})
        post = Mock(side_effect=[slow, op.Reply(200, {"ok":True})])
        states = [op.deliver(self.db, t, "demo", post) for t in [0,3,4,5]]
        self.assertEqual(states, ["Queued","Idle","Confirmed","Idle"])

    def test_retry_limit(self):
        self.queue()
        post = Mock(return_value=op.Reply(429, {"parameters":{"retry_after":1}}))
        self.assertEqual([op.deliver(self.db, t, "demo", post) for t in range(4)],
                         ["Queued","Queued","Review","Idle"])

    def test_unsuccessful_ack(self):
        self.queue()
        self.assertEqual(op.deliver(self.db, 1, "demo", lambda _:op.Reply(200,{"ok":False})), "Review")
