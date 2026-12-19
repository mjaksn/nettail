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

The second half of the file is the words. A reader types times into boxes and
is told, in sentences, what a search found and why it stopped. Both are worked
out here, in plain functions that take what they need as arguments, so that
the request thread can call them without reading any collector state and the
page needs no time arithmetic and no sentence of its own. Every time is in the
collector's local time zone, which is the zone the stored flows were stamped
in and the one the page says it is using.
"""

import datetime
import json
import math
import os
import pathlib
import re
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


# --- times and words ---------------------------------------------------------

TIME_SHAPE = re.compile(r"\d{4}-\d\d-\d\dT\d\d:\d\d")

# English names written out, so that no sentence depends on the locale the
# machine runs in. `%B` and `%A` follow it, and `%-d` and `%#d` are each one
# platform's.
MONTHS = ("January", "February", "March", "April", "May", "June", "July",
          "August", "September", "October", "November", "December")
WEEKDAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday",
            "Saturday", "Sunday")


# The years a time box may name. Windows cannot convert a local time before
# 1970, or one near the epoch in some zones, and its clock ends in the year
# 3000, while Linux converts both without complaint. A range inside both is the
# one that reads the same on every platform this runs on, and it is checked
# before the conversion so that the refusal never depends on what the platform
# raises. The handler below stays as the backstop for anything that slips by.
FIRST_YEAR = 1971
LAST_YEAR = 2999


def _local_time(text):
    """Seconds since the epoch for a `YYYY-MM-DDTHH:MM` read as local time.

    The shape is checked first because `fromisoformat` takes far more than a
    time box sends, and a date with no time or a zone suffix would otherwise
    be read as something the reader did not write. A time that does not exist
    on a clock change night is not an error: reading it as naive local time
    gives it the nearest answer the clock has.
    """
    if not isinstance(text, str) or not TIME_SHAPE.fullmatch(text):
        raise ValueError("a time is written YYYY-MM-DDTHH:MM")
    try:
        parsed = datetime.datetime.fromisoformat(text)
        if not FIRST_YEAR <= parsed.year <= LAST_YEAR:
            raise ValueError(text)
        return parsed.timestamp()
    except (ValueError, OverflowError, OSError):
        raise ValueError("a time is written YYYY-MM-DDTHH:MM") from None


def timeframe(frm, to, last, now):
    """The (lo, hi) arrival times a search covers, or ValueError with a
    sentence fit to show.

    A missing From is the beginning of time and a missing To is now. A span
    is the other way of saying it, the last so many seconds, and is refused
    beside either box rather than quietly beating it. A From in the future
    with no To is not an error: it asks a question whose answer is none, and
    gets a range that holds nothing. Only two times the reader typed can
    disagree.

    A From is the start of the minute it names and a To is the end of its
    minute, the last instant before the next one begins, since the upper
    bound is inclusive. A time written to the minute means the whole minute
    to anybody reading it, and read as its first second a To left out every
    flow that arrived in the rest of that minute: a page that wrote the To it
    resolved back into its box, and was searched again from the boxes, then
    missed everything the reader had just seen arrive. Read this way the box
    round-trips, since `box_text` of the instant is the minute that was
    typed, and the same minute in both boxes is that minute rather than a
    window holding nothing.
    """
    lo = hi = None
    if frm is not None:
        lo = _local_time(frm)
    if to is not None:
        hi = math.nextafter(_local_time(to) + 60.0, 0.0)
    if last is not None:
        if frm is not None or to is not None:
            raise ValueError("a span and a From or To cannot both be given")
        if isinstance(last, bool) or not isinstance(last, int) or last < 1:
            raise ValueError("a span is a whole number of seconds, at least 1")
        return (now - last, now)
    lo = 0.0 if lo is None else lo
    if hi is None:
        return (lo, now)
    if lo > hi:
        raise ValueError("From is after To")
    return (lo, hi)


def box_text(when):
    """`when` as a `datetime-local` input writes it, in local time.

    Floored to the second before it is converted, because `fromtimestamp`
    rounds to the nearest microsecond, and the last instant of a minute,
    which is what a To resolves to, would otherwise round up into the next
    minute and come back in the box a minute later than it was typed.
    """
    whole = datetime.datetime.fromtimestamp(math.floor(when))
    return whole.strftime("%Y-%m-%dT%H:%M")


def zone_text(now):
    """The words beside the timeframe, with the offset in force at `now`."""
    offset = datetime.datetime.fromtimestamp(now).astimezone().utcoffset()
    minutes = int(offset.total_seconds() // 60)
    sign = "-" if minutes < 0 else "+"
    hours, minutes = divmod(abs(minutes), 60)
    return "collector time, UTC%s%02d:%02d" % (sign, hours, minutes)


def day_of(when):
    """The local date of `when` as `YYYY-MM-DD`."""
    return datetime.datetime.fromtimestamp(when).strftime("%Y-%m-%d")


def day_text(day):
    """A `YYYY-MM-DD` day spelled out, weekday first."""
    d = datetime.date.fromisoformat(day)
    return "%s %d %s %d" % (WEEKDAYS[d.weekday()], d.day, MONTHS[d.month - 1],
                            d.year)


def _flows(n):
    return "1 flow" if n == 1 else "%s flows" % format(n, ",")


def summary(shown, exhausted, timed_out, newest, edge, reached):
    """What a search found, as (sentence, button).

    The button is the name of the one thing to do next, or None when there is
    nothing to do. `edge` is the TIME cell of the last row shown and
    `reached` is the arrival time the walk got to, which is further than the
    last row when a run of misses came after it.
    """
    if exhausted:
        if shown == 0:
            return ("No flows match.", None)
        return ("%s. That is every match." % _flows(shown), None)
    if timed_out:
        when = datetime.datetime.fromtimestamp(reached)
        return ("%s so far. Searched %s to those that arrived by %s on %d %s."
                % (_flows(shown), "back" if newest else "on",
                   when.strftime("%H:%M"), when.day, MONTHS[when.month - 1]),
                "Keep searching")
    if newest:
        return ("%s shown, the oldest at %s." % (_flows(shown), edge), "Older")
    return ("%s shown, the newest at %s." % (_flows(shown), edge), "Newer")
