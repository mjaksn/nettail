"""The stored flow search engine: the walk, its tests, its cursor and its plan.
"""

import os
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
writer.prune(now=1e10)
writer.flush()
r = search.run(target, q(src=A), after=first.position)
check("a continue after a prune does not raise and is exhausted",
      r.exhausted and r.records == [] and not r.timed_out)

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

finish("search")
