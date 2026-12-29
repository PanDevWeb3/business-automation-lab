"""Verify in one private temporary table. A PostgreSQL DSN is required."""
import json
import os
from pathlib import Path
from io import StringIO

from demo import csv_replay
from import_daily import ingest


def verify(conn):
    conn.execute("""CREATE TEMP TABLE example_events(
        event_id TEXT PRIMARY KEY, event_date DATE NOT NULL,
        amount_cents BIGINT NOT NULL CHECK (amount_cents >= 0)
    ) ON COMMIT PRESERVE ROWS""")
    conn.execute("SET search_path TO pg_temp")
    expected = json.loads(Path(__file__).with_name("report.json").read_text(encoding="utf8"))
    if csv_replay(conn, postgres=True) != expected["csv"]:
        raise RuntimeError("unexpected replay")
    collision = StringIO("event_id,event_date,amount_cents\nA-01,2026-12-27,900\n")
    reject = ingest(conn, collision, postgres=True)
    if reject["rejected"] != [{"line": 2, "reason": "conflict with stored row"}]:
        raise RuntimeError("collision handling changed")
    if conn.execute("SELECT count(*),sum(amount_cents) FROM example_events").fetchone() != (2,7500):
        raise RuntimeError("totals changed")
    print("PASS  PostgreSQL first import, replay, stored conflict and totals")


if __name__ == "__main__":
    import psycopg
    with psycopg.connect(os.environ["PG_DSN"]) as db:
        verify(db)
