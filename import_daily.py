"""Small-batch, insert-only CSV loader. SQLite demo or explicit PostgreSQL target."""
import argparse
import csv
from datetime import date
import json
import os
from pathlib import Path
import re
import sqlite3
from contextlib import closing

FIELDS = ["event_id", "event_date", "amount_cents"]
TABLE = """CREATE TABLE IF NOT EXISTS example_events (
    event_id TEXT PRIMARY KEY,
    event_date DATE NOT NULL,
    amount_cents BIGINT NOT NULL CHECK (amount_cents >= 0)
)"""
INSERT = """INSERT INTO example_events (event_id,event_date,amount_cents)
            VALUES (?,?,?) ON CONFLICT(event_id) DO NOTHING"""
LOOKUP = "SELECT event_date,amount_cents FROM example_events WHERE event_id=?"


def parse(file):
    reader = csv.reader(file, strict=True)
    if next(reader, None) != FIELDS:
        raise ValueError("unexpected header")
    grouped, rejects = {}, []
    for row in reader:
        line = reader.line_num
        try:
            if len(row) != 3:
                raise ValueError("wrong column count")
            key, day, amount = (x.strip() for x in row)
            if not re.fullmatch(r"[A-Za-z0-9_-]{1,48}", key):
                raise ValueError("invalid event_id")
            try:
                if date.fromisoformat(day).isoformat() != day:
                    raise ValueError
            except ValueError:
                raise ValueError("invalid date") from None
            if not re.fullmatch(r"[0-9]{1,18}", amount):
                raise ValueError("invalid amount_cents")
            grouped.setdefault(key, []).append((line, day, int(amount)))
        except ValueError as exc:
            rejects.append({"line": line, "reason": str(exc)})
    return grouped, rejects


def ingest(db, file, postgres=False):
    grouped, rejected = parse(file)
    insert, lookup = [sql.replace("?", "%s") if postgres else sql for sql in (INSERT, LOOKUP)]
    inserted = duplicates = 0
    with closing(db.cursor()) as cur:
        try:
            cur.execute(TABLE)
            for key in sorted(grouped):
                rows = grouped[key]
                if len({(day, amount) for _, day, amount in rows}) != 1:
                    rejected.extend({"line": n, "reason": "conflict in batch"} for n, *_ in rows)
                    continue
                _, day, amount = rows[0]
                cur.execute(insert, (key, day, amount))
                if cur.rowcount == 1:
                    inserted += 1
                    duplicates += len(rows) - 1
                else:
                    cur.execute(lookup, (key,))
                    old_day, old_amount = cur.fetchone()
                    if (str(old_day), old_amount) == (day, amount):
                        duplicates += len(rows)
                    else:
                        rejected.extend({"line": n, "reason": "conflict with stored row"} for n, *_ in rows)
            db.commit()
        except Exception:
            db.rollback()
            raise
    return {"inserted": inserted, "duplicates": duplicates,
            "rejected": sorted(rejected, key=lambda r: r["line"])}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("file", type=Path)
    mode = p.add_mutually_exclusive_group(required=True)
    mode.add_argument("--demo-db", type=Path, help="local SQLite file")
    mode.add_argument("--postgres", action="store_true", help="requires psycopg 3 and PG_DSN")
    args = p.parse_args()
    if args.postgres:
        import psycopg
        db = psycopg.connect(os.environ["PG_DSN"])
    else:
        db = sqlite3.connect(args.demo_db)
    with closing(db), args.file.open(encoding="utf-8-sig", newline="") as f:
        report = ingest(db, f, args.postgres)
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
