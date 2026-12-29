"""Reproduce all three cases with synthetic records and simulated transports."""
from contextlib import closing
from pathlib import Path
import json
import sqlite3
import tempfile

import operations as ops
from import_daily import ingest

HERE = Path(__file__).resolve().parent


def csv_replay(db, postgres=False):
    result = []
    for _ in range(2):
        with (HERE / "sample.csv").open(encoding="utf-8", newline="") as f:
            report = ingest(db, f, postgres)
        total = db.execute("SELECT count(*),sum(amount_cents) FROM example_events").fetchone()
        result.append(dict(report, stored=total[0], cents=int(total[1])))
    return result


def order_replay(path):
    reads, waits = [], []
    replies = iter([
        ops.Reply(200, {"orders": [{"id": "A", "cents": 2400}, {"id": "B", "cents": 1600}], "next": "page-2"}),
        ops.Reply(429, {}, 3),
        ops.Reply(200, {"orders": [{"id": "B", "cents": 1600}, {"id": "C", "cents": 800}], "next": "page-3"}),
        ops.Reply(200, {"orders": [{"id": "D", "cents": 3400}], "next": None})
    ])

    def request(cursor):
        response = next(replies)
        reads.append([cursor, response.status])
        return response

    with closing(sqlite3.connect(path)) as db:
        ops.initialize(db)
        pages = ops.sync(db, request, waits.append, max_pages=1)
    with closing(sqlite3.connect(path)) as db:
        resume = ops.position(db)
        pages.extend(ops.sync(db, request, waits.append))
        repeat = ops.sync(db, request, waits.append)
        count, cents = db.execute("SELECT count(*), sum(amount_cents) FROM orders").fetchone()
    return dict(reads=reads, resume=resume, waits=waits, pages=pages,
                orders=count, cents=cents, additional_pages=len(repeat))


def stock_replay(db):
    ops.initialize(db)
    updates = []
    for stamp, quantity in [(1, 9), (2, 4), (2, 4), (3, 2), (4, 11)]:
        updates.append([stamp, quantity, ops.observe(db, "P-17", stamp, quantity)])
    payloads = []

    def post(payload):
        payloads.append(payload)
        if len(payloads) == 1:
            raise TimeoutError("unknown delivery outcome")
        return ops.Reply(200, {"ok": True})

    states = [ops.deliver(db, 5, "demo", post) for _ in range(3)]
    return dict(updates=updates, messages=payloads, outcomes=states)


def run():
    with tempfile.TemporaryDirectory() as tmp, closing(sqlite3.connect(":memory:")) as db:
        return {"csv": csv_replay(db), "orders": order_replay(Path(tmp) / "sync.db"),
                "stock": stock_replay(db)}


if __name__ == "__main__":
    print(json.dumps(run(), indent=2))
