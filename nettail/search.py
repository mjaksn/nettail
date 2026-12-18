"""Searching the stored flows by address, port and time.

The search walks the flow store through a read-only connection of its own and
never touches the collector's: that connection is the receive thread's, and a
search is run from a request thread. The module imports nothing of the
collector's state and prints nothing, for the same reason.

SQL does one thing and Python does the rest. SQL walks one index in order,
from the cursor, bounded by the timeframe and by at most one address, so that
every row it hands back is already in the order the page shows. Everything
else is tested in Python as the rows pass: the second address and the port.
The port is not in the SQL because no index answers "either port column", and
an `OR` across two columns would make SQLite give up the ordered walk for a
temporary b-tree sort of everything the timeframe holds. A walk that tests in
Python can be stopped by the clock between rows. One that sorts inside SQLite
cannot be stopped at all until it finishes.

The cursor is the last row passed, matched or not, and it always advances. A
search that stops on a budget in the middle of a run of misses therefore
resumes after them instead of reading them again, and a cursor naming rows
that have since been pruned still works, since it is compared as a value and
not looked up as a row.
"""

import json
import os
import pathlib
import sqlite3
import time
from collections import namedtuple

Query = namedtuple("Query", "src dst port lo hi newest")
Position = namedtuple("Position", "received ingest_id")
Result = namedtuple("Result", "records position exhausted timed_out")

# Rows between looks at the clock. A look is cheap but not free, and the walk
# is the hot loop, so it is made once per this many rows passed.
CHECK_EVERY = 2000

# How many ingest ids one fetch of records asks for, kept under SQLite's
# limit on bound variables in older builds.
FETCH_CHUNK = 500


def connect(path):
    """A read-only connection to the store at `path`.

    Opened from a URI so that `mode=ro` can be said: a search can then never
    create a file where a typo pointed, and never write to the real one. The
    path is made absolute first, since a URI has no working directory.
    """
    uri = pathlib.Path(os.path.abspath(path)).as_uri() + "?mode=ro"
    return sqlite3.connect(uri, uri=True)


def walk_sql(query, after=None):
    """The one SELECT that walks the store, as (sql, params).

    The bound on the cursor's side is clamped to the cursor in Python, and
    that is not tidiness. The row value comparison alone is enough to be
    correct, but SQLite then starts the scan at the timeframe's edge and skips
    forward to the cursor inside the engine, where the budget cannot stop it:
    31.7 ms against 0.002 ms on 600,000 rows, measured. `EXPLAIN QUERY PLAN`
    prints the same line either way, so no test of the plan can see it. The
    row value stays for the rows that share the cursor's `received`.
    """
    lo, hi = query.lo, query.hi
    where = []
    params = []
    if query.src is not None:
        where.append("src_addr = ?")
        params.append(query.src)
    elif query.dst is not None:
        where.append("dst_addr = ?")
        params.append(query.dst)
    if after is not None:
        if query.newest:
            hi = min(hi, after.received)
        else:
            lo = max(lo, after.received)
    where.append("received >= ? AND received <= ?")
    params.extend((lo, hi))
    if after is not None:
        where.append("(received, ingest_id) %s (?, ?)"
                     % ("<" if query.newest else ">"))
        params.extend((after.received, after.ingest_id))
    direction = " DESC" if query.newest else ""
    sql = ("SELECT received, ingest_id, src_addr, dst_addr, src_port, dst_port "
           "FROM flows WHERE " + " AND ".join(where)
           + " ORDER BY received%s, ingest_id%s" % (direction, direction))
    return sql, params


def _matches(query, src_addr, dst_addr, src_port, dst_port):
    """The tests SQL leaves to Python. A NULL column matches nothing."""
    # With both addresses given, SQL took the source and this takes the
    # destination. With only a destination, SQL took it already.
    if query.src is not None and query.dst is not None:
        if dst_addr != query.dst:
            return False
    # Compared with `is not None`: port 0 is a port.
    if query.port is not None:
        if src_port != query.port and dst_port != query.port:
            return False
    return True


def _fetch(db, ids):
    """The records for these ingest ids, parsed, in the order given."""
    found = {}
    for start in range(0, len(ids), FETCH_CHUNK):
        chunk = ids[start:start + FETCH_CHUNK]
        marks = ",".join("?" * len(chunk))
        for ingest_id, text in db.execute(
                "SELECT ingest_id, record_json FROM flows "
                "WHERE ingest_id IN (%s)" % marks, chunk):
            found[ingest_id] = text
    records = []
    for ingest_id in ids:
        # A row pruned between the walk and this fetch is simply not there.
        text = found.get(ingest_id)
        if text is None:
            continue
        record = json.loads(text)
        record["_ingest_id"] = ingest_id
        records.append(record)
    return records


def run(path, query, after=None, limit=500, budget=5.0, clock=time.monotonic):
    """Walk the store from `after`, answering up to `limit` matches.

    Stops at `limit` matches, at the end of the rows, or when `clock()` passes
    `budget` seconds after the start, looked at every `CHECK_EVERY` rows. The
    position in the answer is the last row passed whether or not it matched,
    so continuing from it never reads a row twice. A full page sets neither
    `exhausted` nor `timed_out`. `sqlite3.Error` is the caller's to answer: a
    store that cannot be read is a failure, not an empty result.
    """
    db = connect(path)
    try:
        sql, params = walk_sql(query, after)
        started = clock()
        position = after
        ids = []
        passed = 0
        exhausted = True
        timed_out = False
        for received, ingest_id, src_addr, dst_addr, sport, dport in \
                db.execute(sql, params):
            position = Position(received, ingest_id)
            if _matches(query, src_addr, dst_addr, sport, dport):
                ids.append(ingest_id)
                if len(ids) >= limit:
                    exhausted = False
                    break
            passed += 1
            if passed % CHECK_EVERY == 0 and clock() - started > budget:
                exhausted = False
                timed_out = True
                break
        return Result(_fetch(db, ids), position, exhausted, timed_out)
    finally:
        db.close()
