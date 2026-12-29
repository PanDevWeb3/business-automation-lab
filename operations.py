"""Restartable order sync and a local Telegram notification queue.

Callers supply the page transport and the delivery adapter. The bundled demo
uses synthetic responses exclusively. Run one worker per database.
"""
from dataclasses import dataclass
import re
import time


@dataclass(frozen=True)
class Reply:
    status: int
    body: dict
    retry_after: int = 0


def initialize(db):
    db.executescript("""
    CREATE TABLE IF NOT EXISTS orders (
        order_id TEXT PRIMARY KEY,
        amount_cents INTEGER NOT NULL CHECK(amount_cents >= 0)
    );
    CREATE TABLE IF NOT EXISTS checkpoint (
        id INTEGER PRIMARY KEY CHECK(id = 1),
        cursor TEXT
    );
    INSERT OR IGNORE INTO checkpoint VALUES (1, 'start');
    CREATE TABLE IF NOT EXISTS availability (
        sku TEXT PRIMARY KEY, units INTEGER, observation INTEGER, threshold INTEGER
    );
    CREATE TABLE IF NOT EXISTS notices (
        sku TEXT, observation INTEGER, body TEXT NOT NULL,
        state TEXT NOT NULL, attempts INTEGER DEFAULT 0, due INTEGER DEFAULT 0,
        PRIMARY KEY(sku, observation)
    );
    """)


def position(db):
    return db.execute("SELECT cursor FROM checkpoint WHERE id=1").fetchone()[0]


def fetch_page(request, cursor, sleep=time.sleep):
    """Retry only transient reads. Pause for a long rate limit via a later run."""
    for attempt in range(3):
        reply = request(cursor)
        if reply.status == 200:
            return reply.body
        if reply.status not in (429, 502, 503, 504) or attempt == 2:
            raise RuntimeError(f"read failed with HTTP {reply.status}")
        delay = max(2**attempt, reply.retry_after)
        if delay > 60:
            raise RuntimeError("rate limit exceeds this run's wait budget")
        sleep(delay)


def save_page(db, cursor, page):
    if not isinstance(page, dict) or "next" not in page or not isinstance(page.get("orders"), list):
        raise ValueError("missing page fields")
    following = page["next"]
    if following is not None and (not isinstance(following, str) or not following or following == cursor):
        raise ValueError("invalid cursor")
    added = 0
    with db:
        changed = db.execute("UPDATE checkpoint SET cursor=? WHERE id=1 AND cursor=?",
                             (following, cursor))
        if changed.rowcount != 1:
            raise RuntimeError("checkpoint moved")
        for row in page["orders"]:
            if not isinstance(row, dict):
                raise ValueError("invalid order")
            key, cents = row.get("id"), row.get("cents")
            if not isinstance(key, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,48}", key):
                raise ValueError("invalid order ID")
            if type(cents) is not int or not 0 <= cents < 2**63:
                raise ValueError("invalid amount")
            result = db.execute("INSERT INTO orders VALUES (?,?) ON CONFLICT DO NOTHING", (key, cents))
            if result.rowcount:
                added += 1
            elif db.execute("SELECT amount_cents FROM orders WHERE order_id=?", (key,)).fetchone()[0] != cents:
                raise ValueError("existing order has a different amount")
    return added


def sync(db, request, sleep=time.sleep, max_pages=100):
    seen, history = set(), []
    for _ in range(max_pages):
        cursor = position(db)
        if cursor is None:
            break
        seen.add(cursor)
        page = fetch_page(request, cursor, sleep)
        if isinstance(page, dict) and isinstance(page.get("next"), str) and page["next"] in seen:
            raise ValueError("cursor cycle")
        added = save_page(db, cursor, page)
        history.append({"cursor": cursor, "added": added, "repeats": len(page["orders"])-added})
    return history


def observe(db, sku, when, units, threshold=5):
    """Queue only threshold crossings. Never send inside the database transaction."""
    if not isinstance(sku, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,48}", sku):
        raise ValueError("invalid SKU")
    if any(type(x) is not int or x < 0 for x in (when, units, threshold)):
        raise ValueError("invalid observation")
    with db:
        db.execute("BEGIN IMMEDIATE")
        previous = db.execute("SELECT units, observation, threshold FROM availability WHERE sku=?",
                              (sku,)).fetchone()
        if previous:
            old, last, limit = previous
            if last == when and old == units and limit == threshold:
                return "Replay"
            if when <= last or threshold != limit:
                raise ValueError("stale observation or changed threshold")
        db.execute("INSERT OR REPLACE INTO availability VALUES (?,?,?,?)",
                   (sku, units, when, threshold))
        if not previous:
            return "Baseline"
        if (old <= threshold) == (units <= threshold):
            return "Quiet"
        state = "Low stock" if units <= threshold else "Restocked"
        db.execute("INSERT INTO notices(sku,observation,body,state) VALUES (?,?,?,'Queued')",
                   (sku, when, f"{state} | {sku} | {units} units"))
        return state


def deliver(db, now, chat_id, post):
    """Single worker. A crash after claiming leaves the row in Review."""
    with db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("""SELECT sku,observation,body,attempts FROM notices
                            WHERE state='Queued' AND due<=? ORDER BY observation,sku LIMIT 1""",
                         (now,)).fetchone()
        if not row:
            return "Idle"
        sku, stamp, text, attempts = row
        db.execute("UPDATE notices SET state='Review',attempts=attempts+1 WHERE sku=? AND observation=?",
                   (sku, stamp))
    try:
        reply = post({"chat_id": chat_id, "text": text})
    except OSError:
        return "Review"
    state, due = "Review", now
    if reply.status == 200 and reply.body.get("ok") is True:
        state = "Confirmed"
    elif reply.status == 429 and attempts < 2:
        wait = reply.body.get("parameters", {}).get("retry_after")
        if type(wait) is int and 0 < wait <= 86400:
            state, due = "Queued", now + wait
    with db:
        db.execute("UPDATE notices SET state=?,due=? WHERE sku=? AND observation=?",
                   (state, due, sku, stamp))
    return state
