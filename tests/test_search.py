"""The stored flow search engine: the walk, its tests, its cursor and its plan.
"""

import datetime
import math
import os
import re
import sqlite3
import tempfile

from harness import check, finish

from nettail import search, store

A, B, C = "192.0.2.7", "198.51.100.9", "203.0.113.20"

work = tempfile.mkdtemp(prefix="nettail-search-")
target = os.path.join(work, "flows.sqlite3")
writer = store.FlowStore(target, retention_days=7)


def put(db, src, dst, sport, dport, received):
    return db.write({
        "_received": received, "_timestamp": received, "_exporter": "10.0.0.1",
        "_version": 5, "src_addr": src, "dst_addr": dst, "src_port": sport,
        "dst_port": dport, "proto": 6, "octets": 100, "packets": 1,
    })


def seed(db):
    """Returns the ingest ids by group."""
    ids = {"ab": [], "ba": [], "ac": [], "zero": [], "none": []}
    n = 0
    for _ in range(40):
        n += 1
        ids["ab"].append(put(db, A, B, 40000 + n, 443, 1000.0 + n))
    for _ in range(40):
        n += 1
        ids["ba"].append(put(db, B, A, 443, 41000 + n, 1000.0 + n))
    for _ in range(10):
        n += 1
        ids["ac"].append(put(db, A, C, 42000 + n, 53, 1000.0 + n))
    n += 1
    ids["zero"].append(put(db, A, B, 5000, 0, 1000.0 + n))
    n += 1
    ids["none"].append(put(db, A, B, None, None, 1000.0 + n))
    return ids


ids = seed(writer)
writer.flush()
Q = search.Query(None, None, None, 0.0, 9e12, True)


def q(**kw):
    return Q._replace(**kw)


def found(query, **kw):
    result = search.run(target, query, **kw)
    return [r["_ingest_id"] for r in result.records]


def newest_first(*groups):
    return sorted((i for g in groups for i in ids[g]), reverse=True)


# --- address and port selection ---------------------------------------------
all_a = newest_first("ab", "ac", "zero", "none")
check("source A returns only flows from A, newest first",
      found(q(src=A)) == all_a, str(found(q(src=A))))
check("oldest first returns the same set reversed",
      found(q(src=A, newest=False)) == all_a[::-1])
check("a source is never matched against a destination",
      not set(found(q(src=A))) & set(ids["ba"]))
check("destination A returns only flows to A",
      found(q(dst=A)) == newest_first("ba"))
check("source A with destination C",
      found(q(src=A, dst=C)) == newest_first("ac"))
check("source A with destination B excludes C",
      found(q(src=A, dst=B)) == newest_first("ab", "zero", "none"))
check("no address with port 53",
      found(q(port=53)) == newest_first("ac"))
check("port matches either port column",
      found(q(port=443)) == newest_first("ab", "ba"))
check("no address and no port returns everything",
      found(q()) == newest_first("ab", "ba", "ac", "zero", "none"))
check("port 0 returns exactly the one flow with port 0",
      found(q(port=0)) == ids["zero"], str(found(q(port=0))))
check("a search with no port returns more than port 0 does",
      len(found(q(src=A, dst=B))) > len(found(q(port=0))))
check("a row with NULL ports is passed by a port search without raising",
      ids["none"][0] not in found(q(port=443)))
check("records carry _ingest_id and the stored fields",
      search.run(target, q(port=0)).records[0]["src_port"] == 5000)

# --- timeframe is inclusive -------------------------------------------------
check("lo and hi are inclusive",
      found(q(lo=1001.0, hi=1003.0, newest=False)) == ids["ab"][0:3])
check("a millisecond outside each bound is excluded",
      found(q(lo=1001.001, hi=1002.999, newest=False)) == [ids["ab"][1]])

# --- paging -----------------------------------------------------------------
whole = found(q(src=A))
pages, after, guard = [], None, 0
while True:
    r = search.run(target, q(src=A), after=after, limit=7)
    pages.extend(x["_ingest_id"] for x in r.records)
    after = r.position
    guard += 1
    if r.exhausted or guard > 50:
        break
check("paging with limit 7 equals one unlimited run, no repeats",
      pages == whole and len(set(pages)) == len(pages), str(pages))
check("a full page is neither exhausted nor timed out",
      not (search.run(target, q(src=A), limit=7).exhausted
           or search.run(target, q(src=A), limit=7).timed_out))
check("an empty continuation keeps the cursor it was given",
      search.run(target, q(src=A), after=after).position == after)

# --- the budget -------------------------------------------------------------
big = os.path.join(work, "big.sqlite3")
bigw = store.FlowStore(big, retention_days=7)
for n in range(30):
    put(bigw, A, B, 1, 53, 1000.0 + n)
for n in range(120):
    put(bigw, A, B, 1, 80, 2000.0 + n)
bigw.flush()
saved = search.CHECK_EVERY
search.CHECK_EVERY = 50
try:
    ticks = iter([0.0] + [99.0] * 1000)
    r = search.run(big, q(port=53), limit=1000, clock=lambda: next(ticks))
    check("a spent budget stops the walk inside a run of misses",
          r.timed_out and not r.exhausted and r.records == [],
          str(r[1:]))
    check("and leaves a position to continue from", r.position is not None)
    rest = search.run(big, q(port=53), after=r.position, limit=1000)
    whole = search.run(big, q(port=53), limit=1000)
    got = [x["_ingest_id"] for x in rest.records]
    check("continuing returns every remaining match exactly once",
          got == [x["_ingest_id"] for x in whole.records] and len(got) == 30
          and rest.exhausted, str(len(got)))
finally:
    search.CHECK_EVERY = saved
bigw.close()

# --- a cursor over rows that were pruned ------------------------------------
first = search.run(target, q(src=A), limit=7)
# A first page that found nothing would leave a cursor of None, and the
# continue below would then be a fresh search of an empty store, which
# passes whatever a cursor over pruned rows does.
check("the page before the prune found rows and left a cursor",
      len(first.records) == 7 and first.position is not None,
      str(first[1:]))
writer.prune(now=1e10)
writer.flush()
r = search.run(target, q(src=A), after=first.position)
check("a continue after a prune does not raise and is exhausted",
      r.exhausted and r.records == [] and not r.timed_out)

# --- a flow with only post-NAT addresses ------------------------------------
# Stored under the addresses its row draws, so either box finds it. In a
# store of its own, since the one above has been pruned and its groups are
# counted exactly.
nat_path = os.path.join(work, "nat.sqlite3")
nat_writer = store.FlowStore(nat_path, retention_days=7)
nat_id = nat_writer.write({
    "_received": 1000.0, "_timestamp": 1000.0, "_exporter": "192.0.2.254",
    "_version": 10, "post_nat_src_addr": A, "post_nat_dst_addr": B,
    "src_port": 40000, "dst_port": 443, "proto": 6, "octets": 100,
    "packets": 1})
nat_writer.flush()
for side, query in (("source", q(src=A)), ("destination", q(dst=B)),
                    ("source and destination", q(src=A, dst=B))):
    got = [x["_ingest_id"] for x in search.run(nat_path, query).records]
    check("a post-NAT-only flow is found by its %s" % side, got == [nat_id],
          str(got))
nat_writer.close()

# --- the plan ---------------------------------------------------------------
planning = [
    ("source", q(src=A), "flows_src_received"),
    ("destination", q(dst=A), "flows_dst_received"),
    ("neither", q(), "flows_received"),
    ("both", q(src=A, dst=B), "flows_src_received"),
]
db = search.connect(target)
for name, query, index in planning:
    for newest in (True, False):
        for after in (None, search.Position(1500.0, 7)):
            sql, params = search.walk_sql(query._replace(newest=newest), after)
            plan = " | ".join(row[3] for row in db.execute(
                "EXPLAIN QUERY PLAN " + sql, params))
            label = "%s newest=%s after=%s" % (name, newest, after is not None)
            check("plan uses " + index + " for " + label,
                  index in plan and "TEMP B-TREE" not in plan, plan)
db.close()

# --- the clamp --------------------------------------------------------------
cur = search.Position(1500.0, 7)
sql, params = search.walk_sql(q(lo=0.0, hi=9e12, newest=True), cur)
check("newest first clamps the upper bound to the cursor",
      1500.0 in params and 9e12 not in params, str(params))
sql, params = search.walk_sql(q(lo=0.0, hi=9e12, newest=False), cur)
check("oldest first clamps the lower bound to the cursor",
      1500.0 in params and 0.0 not in params, str(params))
sql, params = search.walk_sql(q(lo=0.0, hi=1200.0, newest=True), cur)
check("a cursor outside the timeframe leaves the upper bound alone",
      1200.0 in params and params.count(1200.0) == 1, str(params))
sql, params = search.walk_sql(q(lo=1800.0, hi=9e12, newest=False), cur)
check("a cursor before the timeframe leaves the lower bound alone",
      1800.0 in params, str(params))

# --- the writer's open transaction ------------------------------------------
fresh = os.path.join(work, "fresh.sqlite3")
fw = store.FlowStore(fresh, retention_days=7)
put(fw, A, B, 1, 2, 3000.0)
check("an unflushed write is not returned and does not block",
      search.run(fresh, q()).records == [])
fw.flush()
check("after the flush it is", len(search.run(fresh, q()).records) == 1)
fw.close()

# --- a store that cannot be read --------------------------------------------
try:
    search.run(os.path.join(work, "absent.sqlite3"), q())
    raised = False
except sqlite3.Error:
    raised = True
check("a missing file raises sqlite3.Error", raised)
check("and is not created by the attempt",
      not os.path.exists(os.path.join(work, "absent.sqlite3")))

# --- a relative path --------------------------------------------------------
writer.close()
here = os.getcwd()
os.chdir(work)
try:
    check("a relative path works",
          len(search.run("fresh.sqlite3", q()).records) == 1)
finally:
    os.chdir(here)

# --- the times and the words -------------------------------------------------


def local(text):
    return datetime.datetime.fromisoformat(text).timestamp()


NOW = local("2026-12-18T12:00")


def refused(*args):
    try:
        search.timeframe(*args)
    except ValueError as e:
        return str(e)
    return None


check("a malformed time is refused",
      refused("2026-12-18 12:00", None, None, NOW)
      == "a time is written YYYY-MM-DDTHH:MM")
check("a malformed To is refused",
      refused(None, "yesterday", None, NOW)
      == "a time is written YYYY-MM-DDTHH:MM")
for edge in ("0001-01-01T00:00", "1970-12-31T23:59", "3000-01-01T00:00"):
    check("%s is refused as a From" % edge,
          refused(edge, None, None, NOW)
          == "a time is written YYYY-MM-DDTHH:MM")
    check("%s is refused as a To" % edge,
          refused(None, edge, None, NOW)
          == "a time is written YYYY-MM-DDTHH:MM")
for edge in ("1971-01-01T00:00", "2999-12-31T23:59"):
    check("%s is accepted as a From" % edge,
          refused(edge, None, None, NOW) is None)
    check("%s is accepted as a To" % edge,
          refused(None, edge, None, NOW) is None)
check("a span with a From is refused",
      refused("2026-12-18T11:00", None, 60, NOW)
      == "a span and a From or To cannot both be given")
check("a span with a To is refused",
      refused(None, "2026-12-18T11:00", 60, NOW)
      == "a span and a From or To cannot both be given")
for bad in (0, -5, 1.5, "60", True):
    check("a span of %r is refused" % (bad,),
          refused(None, None, bad, NOW)
          == "a span is a whole number of seconds, at least 1")
check("From after To is refused",
      refused("2026-12-18T11:00", "2026-12-18T10:00", None, NOW)
      == "From is after To")
check("From equal to To is allowed",
      refused("2026-12-18T11:00", "2026-12-18T11:00", None, NOW) is None)
check("no bounds gives zero and now",
      search.timeframe(None, None, None, NOW) == (0.0, NOW))
check("a span of an hour ends now",
      search.timeframe(None, None, 3600, NOW) == (NOW - 3600, NOW))
check("a From and To are read as local time, To through its minute",
      search.timeframe("2026-12-18T10:00", "2026-12-18T11:30", None, NOW)
      == (local("2026-12-18T10:00"),
          math.nextafter(local("2026-12-18T11:30") + 60.0, 0.0)))

# A To box means through the end of the minute it names, since a time written
# to the minute means the whole minute to anybody reading it. Read as its
# first second, a To written back by an answer left out every flow that
# arrived in the rest of that minute, which on a page just opened was every
# flow the reader had just seen.
minute = "2026-12-18T11:30"
start = local(minute)
_lo, through = search.timeframe(None, minute, None, NOW)
check("a typed To is the last instant of its minute",
      start + 59.999 <= through < start + 60.0, repr(through - start))
check("and reads back as the minute that was typed",
      search.box_text(through) == minute, search.box_text(through))
check("a typed From is still the start of its minute",
      search.timeframe(minute, None, None, NOW)[0] == start)
same = search.timeframe(minute, minute, None, NOW)
check("the same minute in From and To is a window just under a minute wide",
      59.999 <= same[1] - same[0] < 60.0, repr(same))
minute_store = os.path.join(work, "minute.sqlite3")
mw = store.FlowStore(minute_store, retention_days=7)
inside = put(mw, A, B, 1, 2, start + 30.0)
outside = put(mw, A, B, 1, 2, start + 60.0)
mw.flush()
mw.close()
lo, hi = search.timeframe(None, minute, None, NOW)
got = [r["_ingest_id"] for r in search.run(
    minute_store, q(lo=lo, hi=hi)).records]
check("a To of a minute finds a flow that arrived halfway through it",
      inside in got, repr(got))
check("and not one that arrived at the start of the next",
      outside not in got, repr(got))
future = search.timeframe("2027-06-01T00:00", None, None, NOW)
check("a From in the future returns without raising", future[0] > NOW)
check("and a search over it finds nothing",
      search.run(target, q(lo=future[0], hi=future[1])).records == [])
check("a time that may not exist on a clock change night parses",
      refused("2026-03-29T02:30", None, None, NOW) is None)
sample = "2026-12-17T09:45"
check("box_text reads back what timeframe was given",
      search.box_text(search.timeframe(sample, None, None, NOW)[0]) == sample)
check("zone_text names the collector's time and an offset",
      re.fullmatch(r"collector time, UTC[+-]\d\d:\d\d", search.zone_text(NOW))
      is not None, search.zone_text(NOW))
ahead = datetime.datetime.fromtimestamp(NOW).astimezone().utcoffset()
check("zone_text agrees with the clock's own offset",
      search.zone_text(NOW)[-6:]
      == ("-" if ahead < datetime.timedelta(0) else "+")
      + "%02d:%02d" % divmod(abs(ahead) // datetime.timedelta(minutes=1), 60))
check("day_of is the local date", search.day_of(local("2026-12-17T23:59"))
      == "2026-12-17")
check("day_text spells a day out, weekday first",
      search.day_text("2026-12-17") == "Thursday 17 December 2026")
check("day_text holds the year and month of day_of",
      all(w in search.day_text(search.day_of(local("2026-03-05T08:00")))
          for w in ("2026", "March")))
check("day_text does not pad the day",
      search.day_text("2026-01-02") == "Friday 2 January 2026")

REACHED = local("2026-12-17T09:05")
S = search.summary
check("none shown and exhausted", S(0, True, False, True, None, REACHED)
      == ("No flows match.", None))
check("one shown and exhausted", S(1, True, False, True, "x", REACHED)
      == ("1 flow. That is every match.", None))
check("n shown and exhausted", S(1234, True, False, False, "x", REACHED)
      == ("1,234 flows. That is every match.", None))
check("timed out, newest first", S(3, False, True, True, "x", REACHED)
      == ("3 flows so far. Searched back to those that arrived by 09:05 "
          "on 17 December.", "Keep searching"))
check("timed out, oldest first", S(2000, False, True, False, "x", REACHED)
      == ("2,000 flows so far. Searched on to those that arrived by 09:05 "
          "on 17 December.", "Keep searching"))
check("timed out with one says 1 flow", S(1, False, True, True, "x", REACHED)[0]
      .startswith("1 flow so far."))
check("page full, newest first", S(500, False, False, True, "12:01:02", REACHED)
      == ("500 flows shown, the oldest at 12:01:02.", "Older"))
check("page full, oldest first", S(500, False, False, False, "12:01:02", REACHED)
      == ("500 flows shown, the newest at 12:01:02.", "Newer"))
check("page full with one says 1 flow", S(1, False, False, True, "t", REACHED)[0]
      == "1 flow shown, the oldest at t.")

finish("search")
